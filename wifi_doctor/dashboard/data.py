"""Read-only data access for the dashboard (no Streamlit imports, unit-testable).

Everything here reads the SQLite store written by the diagnostic engine. The
dashboard never measures or analyses on its own: it presents stored measurements,
the engine's issues and the comparison module's verdicts.
"""

from __future__ import annotations

import json
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from typing import Iterator

import pandas as pd

from ..analysis.cca import NOT_IMPORTED, CcaState, cca_state
from ..core.config import db_path
from ..core.models import Measurement, RunResult
from ..i18n import t
from ..optimization.compare import DEFAULT_SPECS, SYSTEM_DNS, Comparison, MetricSpec, compare_runs, values_for
from ..storage import Database


@contextmanager
def open_db() -> Iterator[Database]:
    db = Database(db_path())
    try:
        yield db
    finally:
        db.close()


def db_exists() -> bool:
    return db_path().exists()


def _local(ts: str | None) -> datetime | None:
    return datetime.fromisoformat(ts).astimezone() if ts else None


# --- metric catalogue (labels + tooltips; presentation only) ----------------------

@dataclass(frozen=True)
class MetricInfo:
    key: str
    module: str
    metric: str
    target: str
    unit: str
    better: str  # "higher" | "lower" | ""

    @property
    def label(self) -> str:
        return t(f"km.{self.key}")

    @property
    def help(self) -> str:
        return t(f"help.{self.key}")


CATALOG: list[MetricInfo] = [
    MetricInfo("dl_apple", "speed", "download_mbps", "", "Mbps", "higher"),
    MetricInfo("dl_cf", "speed", "cf_single_stream_mbps", "", "Mbps", ""),
    MetricInfo("ul_apple", "speed", "upload_mbps", "", "Mbps", "higher"),
    MetricInfo("rtt_inet", "latency", "rtt_median_ms", "1.1.1.1", "ms", "lower"),
    MetricInfo("jit_inet", "latency", "jitter_ms", "1.1.1.1", "ms", "lower"),
    MetricInfo("loss_inet", "latency", "loss_pct", "1.1.1.1", "%", "lower"),
    MetricInfo("rtt_gw", "gateway", "rtt_median_ms", "gateway", "ms", "lower"),
    MetricInfo("jit_gw", "gateway", "jitter_ms", "gateway", "ms", "lower"),
    MetricInfo("loss_gw", "gateway", "loss_pct", "gateway", "%", "lower"),
    MetricInfo("queue_dl", "speed", "network_increase_dl_ms", "", "ms", "lower"),
    MetricInfo("queue_ul", "speed", "network_increase_ul_ms", "", "ms", "lower"),
    MetricInfo("rpm_dl", "speed", "dl_responsiveness_rpm", "", "RPM", "higher"),
    MetricInfo("rpm_ul", "speed", "ul_responsiveness_rpm", "", "RPM", "higher"),
    MetricInfo("rssi", "wifi", "rssi_dbm", "", "dBm", "higher"),
    MetricInfo("snr", "wifi", "snr_db", "", "dB", "higher"),
    MetricInfo("phy", "wifi", "tx_rate_mbps", "", "Mbps", "higher"),
    MetricInfo("dns_sys_c", "dns", "dns_cached_median_ms", SYSTEM_DNS, "ms", "lower"),
    MetricInfo("dns_sys_u", "dns", "dns_uncached_median_ms", SYSTEM_DNS, "ms", "lower"),
    MetricInfo("devices", "devices", "devices_total", "", "devices", ""),
]
CATALOG_BY_KEY = {m.key: m for m in CATALOG}


def help_for(module: str, metric: str) -> str | None:
    for m in CATALOG:
        if m.module == module and m.metric == metric:
            return m.help
    return None


# --- runs ---------------------------------------------------------------------------

def runs_df() -> pd.DataFrame:
    cols = ["run_id", "label", "profile", "started", "duration_s", "modules", "issues"]
    if not db_exists():
        return pd.DataFrame(columns=cols)
    with open_db() as db:
        rows = db.list_runs(10_000)
    out = []
    for r in rows:
        st, fin = _local(r["started_at"]), _local(r["finished_at"])
        out.append({"run_id": r["id"], "label": r["label"], "profile": r["profile"], "started": st,
                    "duration_s": (fin - st).total_seconds() if st and fin else None,
                    "modules": (r["modules"] or "").split(",") if r["modules"] else [], "issues": r["issues"]})
    return pd.DataFrame(out, columns=cols)


def run_label(row) -> str:
    st = row["started"].strftime("%Y-%m-%d %H:%M") if row["started"] is not None else "?"
    return f"#{row['run_id']} · {st} · {row['label']}"


def all_runs(ids: list[int] | None = None) -> list[RunResult]:
    """Every stored diagnostic run (wdutil imports excluded), oldest first."""
    if not db_exists():
        return []
    with open_db() as db:
        ids = ids if ids is not None else [r["id"] for r in db.list_runs(10_000)]
        runs = [r for r in (db.load_run(i) for i in ids) if r is not None]
    runs = [r for r in runs if set(r.modules) != {"wifi_privileged"}]
    return sorted(runs, key=lambda r: r.started_at)


def run_ids_with(module: str) -> list[int]:
    if not db_exists():
        return []
    with open_db() as db:
        return db.run_ids_with_module(module)


def latest_run_id(module: str | None = None) -> int | None:
    if not db_exists():
        return None
    with open_db() as db:
        return db.latest_run_id_with_module(module)


def load_run(run_id: int | None) -> RunResult | None:
    if run_id is None or not db_exists():
        return None
    with open_db() as db:
        return db.load_run(run_id)


def latest_run(module: str | None = None) -> RunResult | None:
    return load_run(latest_run_id(module))


def get(run: RunResult | None, module: str, metric: str, target: str | None = None) -> Measurement | None:
    if run is None or run.module(module) is None:
        return None
    return run.module(module).get(metric, target)


def measurements_df(run: RunResult, module: str) -> pd.DataFrame:
    mod = run.module(module)
    rows = [] if mod is None else [
        {"metric": m.metric, "target": m.target, "value": m.value, "unit": m.unit, "status": str(m.status),
         "n": m.n, "source": m.source, "detail": m.detail}
        for m in mod.measurements if m.metric != "module_status"]
    return pd.DataFrame(rows, columns=["metric", "target", "value", "unit", "status", "n", "source", "detail"])


# --- history -------------------------------------------------------------------------

def history_df(module: str, metric: str, target: str = "") -> pd.DataFrame:
    """One row per run that stored this metric. `target` may be '@system_dns'."""
    cols = ["run_id", "label", "started", "target", "value", "unit", "status", "n"]
    if not db_exists():
        return pd.DataFrame(columns=cols)
    with open_db() as db:
        rows = db.measurement_rows(module, metric)
    out = []
    for r in rows:
        if target == SYSTEM_DNS:
            ctx = json.loads(r["context_json"])
            dns = ctx.get("dns_servers") or []
            if not dns or r["target"] != dns[0]:
                continue
        elif target is not None and target != "*" and r["target"] != target:
            continue
        out.append({"run_id": r["run_id"], "label": r["label"], "started": _local(r["started_at"]),
                    "target": r["target"], "value": r["value"], "unit": r["unit"], "status": r["status"],
                    "n": r["n"]})
    return pd.DataFrame(out, columns=cols)


def device_sightings_df() -> pd.DataFrame:
    cols = ["run_id", "started", "ip", "mac_hash", "icmp", "arp", "is_gateway", "is_self"]
    if not db_exists():
        return pd.DataFrame(columns=cols)
    with open_db() as db:
        rows = db.device_sightings()
    for r in rows:
        r["started"] = _local(r["started_at"])
    return pd.DataFrame(rows, columns=cols)


def device_presence(df: pd.DataFrame) -> pd.DataFrame:
    """First/last seen and number of runs per device (identified by MAC hash, else IP)."""
    if df.empty:
        return pd.DataFrame(columns=["device_id", "first_seen", "last_seen", "runs_seen"])
    d = df.assign(device_id=df["mac_hash"].fillna("ip:" + df["ip"]))
    g = d.groupby("device_id").agg(first_seen=("started", "min"), last_seen=("started", "max"),
                                   runs_seen=("run_id", "nunique")).reset_index()
    return g


# --- experiments ---------------------------------------------------------------------

def compare(baseline_ids: list[int], after_ids: list[int],
            specs: list[MetricSpec] | None = None) -> list[Comparison]:
    if not baseline_ids or not after_ids:
        return []
    with open_db() as db:
        return compare_runs(db, baseline_ids, after_ids, specs)


def samples_for(run_ids: list[int], spec: MetricSpec) -> list[float]:
    with open_db() as db:
        return values_for(db, run_ids, spec)


def spec_by_label(label: str) -> MetricSpec | None:
    return next((s for s in DEFAULT_SPECS if s.label == label), None)


def experiments_df() -> pd.DataFrame:
    cols = ["id", "name", "change_description", "baseline_label", "after_label", "created_at", "result_json"]
    if not db_exists():
        return pd.DataFrame(columns=cols)
    with open_db() as db:
        return pd.DataFrame(db.list_experiments(), columns=cols)


def save_experiment(name: str, change: str, baseline: str, after: str, comps: list[Comparison]) -> int:
    with open_db() as db:
        return db.save_experiment(name, change, baseline, after, [c.to_dict() for c in comps])


def cca(runs: list[RunResult] | None = None) -> CcaState:
    """Channel utilisation state from the manual captures (optionally around the given runs)."""
    if not db_exists():
        return NOT_IMPORTED
    with open_db() as db:
        return cca_state(db.wdutil_imports(), runs)


def wdutil_latest() -> RunResult | None:
    return latest_run("wifi_privileged")


# --- overview helpers ------------------------------------------------------------------------

def latest_run_meta() -> dict | None:
    runs = runs_df()
    runs = runs[runs["modules"].apply(lambda m: m != ["wifi_privileged"])] if not runs.empty else runs
    if runs.empty:
        return None
    r = runs.sort_values("run_id").iloc[-1]
    return {"run_id": int(r["run_id"]), "started": r["started"], "label": r["label"]}


def previous_value(run: RunResult, module: str, metric: str, target: str = "") -> float | None:
    """The same metric in the most recent earlier run that measured it (for 'vs previous run')."""
    h = history_df(module, metric, target)
    h = h[(h["run_id"] < (run.run_id or 0)) & (h["status"] != "unavailable") & h["value"].notna()]
    return float(h.iloc[-1]["value"]) if not h.empty else None


def trend(module: str, metric: str, target: str = "", n: int = 12) -> list[float]:
    h = history_df(module, metric, target)
    h = h[(h["status"] != "unavailable") & h["value"].notna()]
    return [float(v) for v in h["value"].tolist()[-n:]]


# --- devices: presence table, nicknames, forgetting ---------------------------------------------

ONLINE = "online"      # answered ping in this run: discovered, confirmed
ARP_ONLY = "arp_only"  # only in this Mac's ARP cache: inferred, not confirmed
DEVICE_COLS = ["device_id", "name", "nickname", "ip", "status", "kind", "presence_pct", "recent", "first_seen",
               "last_seen", "runs_seen", "anon_id"]


def _kind(row) -> str:
    """Kind code (translated by the page): router | self | private | fixed | unknown."""
    if row.get("is_gateway"):
        return "router"
    if row.get("is_self"):
        return "self"
    if row.get("randomized_mac") is None:
        return "unknown"
    return "private" if row["randomized_mac"] else "fixed"


def devices_table(run: RunResult, recent_runs: int = 10) -> pd.DataFrame:
    """Devices seen in ``run`` with presence history, estimated kind and the user's nickname.
    Status is factual: ONLINE answered ping in this run (confirmed); ARP_ONLY was only in the ARP cache
    (observed, not confirmed: asleep, firewalled or a stale entry)."""
    mod = run.module("devices")
    devices = mod.facts.get("devices", []) if mod else []
    if not devices:
        return pd.DataFrame(columns=DEVICE_COLS)
    sightings = device_sightings_df()
    with open_db() as db:
        names = db.device_nicknames()
    run_ids = sorted(sightings["run_id"].unique().tolist()) if not sightings.empty else []
    last = run_ids[-recent_runs:]
    total = len(run_ids)
    sightings = sightings.assign(device_id=sightings["mac_hash"].fillna("ip:" + sightings["ip"]))
    out = []
    for d in devices:
        did = d.get("mac_hash") or f"ip:{d['ip']}"
        mine = sightings[sightings["device_id"] == did]
        seen = set(mine["run_id"].tolist())
        kind = _kind(d)
        default = t(f"dev.kind.{kind}") if kind in ("router", "self") else \
            t("dev.default_name", id=(d.get("mac_hash") or d["ip"])[:4])
        out.append({
            "device_id": did, "name": names.get(did) or default, "nickname": names.get(did, ""), "ip": d["ip"],
            "status": ONLINE if d["icmp"] else ARP_ONLY, "kind": kind,
            "presence_pct": 100.0 * len(seen) / total if total else None,
            "recent": [1 if r in seen else 0 for r in last],
            "first_seen": mine["started"].min() if not mine.empty else None,
            "last_seen": mine["started"].max() if not mine.empty else None,
            "runs_seen": len(seen), "anon_id": (d.get("mac_hash") or "")[:8] or "—"})
    df = pd.DataFrame(out, columns=DEVICE_COLS)
    order = {"router": 0, "self": 1}
    return df.sort_values(by=["kind", "ip"], key=lambda c: c.map(lambda k: order.get(k, 2)) if c.name == "kind"
                          else c.map(lambda ip: tuple(int(x) for x in str(ip).split(".") if x.isdigit())))


def set_nickname(device_id: str, nickname: str) -> None:
    with open_db() as db:
        db.set_device_nickname(device_id, nickname)


def forget_device(device_id: str) -> int:
    with open_db() as db:
        return db.forget_device(device_id)


# --- reports -------------------------------------------------------------------------------------

REPORT_COLS = ["id", "report_no", "title", "created", "period", "runs", "health", "lang", "dl_apple", "ul_apple",
               "rtt_inet", "dns_sys_u", "pages", "size_kb", "regenerated_from", "file_name", "spec", "summary"]


def reports_df() -> pd.DataFrame:
    if not db_exists():
        return pd.DataFrame(columns=REPORT_COLS)
    with open_db() as db:
        rows = db.list_reports()
    out = []
    for r in rows:
        summ, spec = json.loads(r["summary_json"]), json.loads(r["spec_json"])
        start, end = _local(summ.get("period_start")), _local(summ.get("period_end"))
        out.append({"id": r["id"], "report_no": r["report_no"], "title": r["title"], "created": _local(r["created_at"]),
                    "period": f"{start:%Y-%m-%d} → {end:%Y-%m-%d}" if start and end else "—",
                    "runs": summ.get("runs"), "health": t(f"health.{summ['health']}.title")
                    if summ.get("health") else summ.get("health_title"), "lang": spec.get("lang", "en"),
                    "dl_apple": summ.get("dl_apple"),
                    "ul_apple": summ.get("ul_apple"), "rtt_inet": summ.get("rtt_inet"),
                    "dns_sys_u": summ.get("dns_sys_u"), "pages": r["pages"], "size_kb": round(r["size_bytes"] / 1024),
                    "regenerated_from": r["regenerated_from"], "file_name": r["file_name"], "spec": spec,
                    "summary": summ})
    return pd.DataFrame(out, columns=REPORT_COLS)


def report_bytes(file_name: str) -> bytes | None:
    from ..reporting.service import pdf_dir
    p = pdf_dir() / file_name
    return p.read_bytes() if p.exists() else None


def run_ids_in_period(start, end, labels: list[str] | None = None) -> list[int]:
    if not db_exists():
        return []
    from ..reporting.service import runs_for_period
    with open_db() as db:
        return runs_for_period(db, start, end, labels)


def generate_report(spec):
    """Build and save a PDF report from stored runs (see reporting.service). Raises NoData."""
    from ..reporting import service
    with open_db() as db:
        return service.generate(db, spec)


def regenerate_report(report_id: int):
    from ..reporting import service
    with open_db() as db:
        return service.regenerate(db, report_id)
