"""SQLite persistence: runs, per-module results, measurements with raw samples, issues,
devices and optimisation experiments. All timestamps are UTC ISO-8601."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable

from .. import __version__
from ..core.models import (Confidence, Dimension, Evidence, Issue, Measurement, ModuleResult, NetworkContext,
                           RunResult, Severity, Status, utcnow)

SCHEMA_VERSION = 1

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS runs (
    id INTEGER PRIMARY KEY,
    label TEXT NOT NULL,
    profile TEXT NOT NULL,
    started_at TEXT NOT NULL,
    finished_at TEXT,
    app_version TEXT NOT NULL,
    context_json TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS module_results (
    id INTEGER PRIMARY KEY,
    run_id INTEGER NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
    module TEXT NOT NULL,
    started_at TEXT NOT NULL,
    finished_at TEXT,
    facts_json TEXT NOT NULL,
    notes_json TEXT NOT NULL,
    errors_json TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS measurements (
    id INTEGER PRIMARY KEY,
    run_id INTEGER NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
    module TEXT NOT NULL,
    metric TEXT NOT NULL,
    target TEXT NOT NULL DEFAULT '',
    value_num REAL,
    value_text TEXT,
    unit TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL,
    source TEXT NOT NULL DEFAULT '',
    detail TEXT NOT NULL DEFAULT '',
    n INTEGER,
    measured_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS samples (
    measurement_id INTEGER NOT NULL REFERENCES measurements(id) ON DELETE CASCADE,
    idx INTEGER NOT NULL,
    value REAL NOT NULL,
    PRIMARY KEY (measurement_id, idx)
);
CREATE TABLE IF NOT EXISTS issues (
    id INTEGER PRIMARY KEY,
    run_id INTEGER NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
    code TEXT NOT NULL,
    title TEXT NOT NULL,
    dimension TEXT NOT NULL,
    severity INTEGER NOT NULL,
    confidence TEXT NOT NULL,
    evidence_json TEXT NOT NULL,
    probable_cause TEXT NOT NULL,
    recommendation TEXT NOT NULL,
    expected_benefit TEXT NOT NULL,
    verify_with TEXT NOT NULL,
    params_json TEXT NOT NULL DEFAULT '{}'
);
CREATE TABLE IF NOT EXISTS devices (
    run_id INTEGER NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
    ip TEXT NOT NULL,
    mac_hash TEXT,
    randomized_mac INTEGER,
    icmp INTEGER NOT NULL,
    arp INTEGER NOT NULL,
    is_gateway INTEGER NOT NULL,
    is_self INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS experiments (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    change_description TEXT NOT NULL,
    baseline_label TEXT NOT NULL,
    after_label TEXT NOT NULL,
    created_at TEXT NOT NULL,
    result_json TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS device_labels (
    device_id TEXT PRIMARY KEY,          -- salted MAC hash, or "ip:<address>" when no MAC was seen
    nickname TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS reports (
    id INTEGER PRIMARY KEY,
    report_no TEXT NOT NULL UNIQUE,
    title TEXT NOT NULL,
    created_at TEXT NOT NULL,
    spec_json TEXT NOT NULL,             -- everything needed to regenerate the report from stored data
    summary_json TEXT NOT NULL,          -- key figures, for tracking reports over time
    file_name TEXT NOT NULL,
    sha256 TEXT NOT NULL,
    pages INTEGER NOT NULL,
    size_bytes INTEGER NOT NULL,
    regenerated_from INTEGER REFERENCES reports(id)
);
CREATE INDEX IF NOT EXISTS idx_meas_lookup ON measurements(module, metric, target);
CREATE INDEX IF NOT EXISTS idx_meas_run ON measurements(run_id);
CREATE INDEX IF NOT EXISTS idx_runs_label ON runs(label);
"""


_ISSUE_SQL = ("INSERT INTO issues(run_id, code, title, dimension, severity, confidence, evidence_json, "
              "probable_cause, recommendation, expected_benefit, verify_with, params_json) "
              "VALUES (?,?,?,?,?,?,?,?,?,?,?,?)")


def _issue_row(run_id: int, i: Issue) -> tuple:
    return (run_id, i.code, i.title, str(i.dimension), int(i.severity), str(i.confidence),
            json.dumps([{**e.__dict__, "status": str(e.status)} for e in i.evidence]),
            i.probable_cause, i.recommendation, i.expected_benefit, i.verify_with,
            json.dumps(i.params, default=str))


def _iso(dt: datetime | None) -> str | None:
    return dt.isoformat() if dt else None


def _dt(s: str | None) -> datetime | None:
    return datetime.fromisoformat(s) if s else None


class Database:
    def __init__(self, path: Path | str):
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(path))
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys = ON")
        self.conn.executescript(SCHEMA)
        self._migrate()
        self.conn.execute("INSERT OR IGNORE INTO meta(key, value) VALUES ('schema_version', ?)", (str(SCHEMA_VERSION),))
        self.conn.commit()

    def _migrate(self) -> None:
        """Additive, idempotent migrations for databases created by older versions (data is kept)."""
        cols = {r["name"] for r in self.conn.execute("PRAGMA table_info(issues)")}
        if "params_json" not in cols:
            self.conn.execute("ALTER TABLE issues ADD COLUMN params_json TEXT NOT NULL DEFAULT '{}'")

    def close(self) -> None:
        self.conn.close()

    # --- write ---------------------------------------------------------------

    def save_run(self, run: RunResult) -> int:
        c = self.conn
        with c:
            cur = c.execute("INSERT INTO runs(label, profile, started_at, finished_at, app_version, context_json) "
                            "VALUES (?,?,?,?,?,?)", (run.label, run.profile, _iso(run.started_at),
                                                     _iso(run.finished_at), __version__,
                                                     json.dumps(run.context.to_dict())))
            run_id = cur.lastrowid
            for mod in run.modules.values():
                self._save_module(run_id, mod)
            for i in run.issues:
                c.execute(_ISSUE_SQL, _issue_row(run_id, i))
        run.run_id = run_id
        return run_id

    def _save_module(self, run_id: int, mod: ModuleResult) -> None:
        c = self.conn
        c.execute("INSERT INTO module_results(run_id, module, started_at, finished_at, facts_json, notes_json, "
                  "errors_json) VALUES (?,?,?,?,?,?,?)",
                  (run_id, mod.module, _iso(mod.started_at), _iso(mod.finished_at), json.dumps(mod.facts, default=str),
                   json.dumps(mod.notes), json.dumps(mod.errors)))
        ts = _iso(mod.finished_at or mod.started_at)
        for m in mod.measurements:
            num = m.numeric
            text = None if num is not None or m.value is None else str(m.value)
            cur = c.execute("INSERT INTO measurements(run_id, module, metric, target, value_num, value_text, unit, "
                            "status, source, detail, n, measured_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                            (run_id, mod.module, m.metric, m.target, num, text, m.unit, str(m.status), m.source,
                             m.detail, m.n, ts))
            if m.samples:
                c.executemany("INSERT INTO samples(measurement_id, idx, value) VALUES (?,?,?)",
                              [(cur.lastrowid, i, float(s)) for i, s in enumerate(m.samples)])
        for d in mod.facts.get("devices", []) if mod.module == "devices" else []:
            c.execute("INSERT INTO devices(run_id, ip, mac_hash, randomized_mac, icmp, arp, is_gateway, is_self) "
                      "VALUES (?,?,?,?,?,?,?,?)", (run_id, d["ip"], d.get("mac_hash"), d.get("randomized_mac"),
                                                   int(d["icmp"]), int(d["arp"]), int(d["is_gateway"]),
                                                   int(d["is_self"])))

    def replace_issues(self, run_id: int, issues: list[Issue]) -> None:
        """Re-store the issues of a run (after re-applying updated analysis rules to its measurements)."""
        with self.conn:
            self.conn.execute("DELETE FROM issues WHERE run_id = ?", (run_id,))
            for i in issues:
                self.conn.execute(_ISSUE_SQL, _issue_row(run_id, i))

    def save_experiment(self, name: str, change: str, baseline: str, after: str, result: Any) -> int:
        with self.conn:
            cur = self.conn.execute("INSERT INTO experiments(name, change_description, baseline_label, after_label, "
                                    "created_at, result_json) VALUES (?,?,?,?,?,?)",
                                    (name, change, baseline, after, datetime.now().astimezone().isoformat(),
                                     json.dumps(result, default=str)))
        return cur.lastrowid

    # --- read ----------------------------------------------------------------

    def load_run(self, run_id: int) -> RunResult | None:
        r = self.conn.execute("SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone()
        if r is None:
            return None
        run = RunResult(r["label"], r["profile"], NetworkContext.from_dict(json.loads(r["context_json"])),
                        _dt(r["started_at"]), _dt(r["finished_at"]), run_id=run_id)
        for mr in self.conn.execute("SELECT * FROM module_results WHERE run_id = ? ORDER BY id", (run_id,)):
            run.modules[mr["module"]] = ModuleResult(mr["module"], _dt(mr["started_at"]), _dt(mr["finished_at"]),
                                                     [], json.loads(mr["facts_json"]), json.loads(mr["notes_json"]),
                                                     json.loads(mr["errors_json"]))
        for m in self.conn.execute("SELECT * FROM measurements WHERE run_id = ? ORDER BY id", (run_id,)):
            samples = [s["value"] for s in self.conn.execute(
                "SELECT value FROM samples WHERE measurement_id = ? ORDER BY idx", (m["id"],))]
            value = m["value_num"] if m["value_num"] is not None else m["value_text"]
            mod = run.modules.setdefault(m["module"], ModuleResult(m["module"]))
            mod.measurements.append(Measurement(m["metric"], value, m["unit"], Status(m["status"]), m["source"],
                                                m["target"], m["detail"], samples, m["n"]))
        for i in self.conn.execute("SELECT * FROM issues WHERE run_id = ? ORDER BY id", (run_id,)):
            ev = [Evidence(**{**e, "status": Status(e["status"])}) for e in json.loads(i["evidence_json"])]
            run.issues.append(Issue(i["code"], i["title"], Dimension(i["dimension"]), Severity(i["severity"]), ev,
                                    i["probable_cause"], Confidence(i["confidence"]), i["recommendation"],
                                    i["expected_benefit"], i["verify_with"], json.loads(i["params_json"] or "{}")))
        return run

    def latest_run_id(self, label: str | None = None) -> int | None:
        q = "SELECT id FROM runs" + (" WHERE label = ?" if label else "") + " ORDER BY id DESC LIMIT 1"
        row = self.conn.execute(q, (label,) if label else ()).fetchone()
        return row["id"] if row else None

    def list_runs(self, limit: int = 50) -> list[dict[str, Any]]:
        rows = self.conn.execute(
            "SELECT r.id, r.label, r.profile, r.started_at, r.finished_at, "
            "(SELECT group_concat(module) FROM module_results m WHERE m.run_id = r.id) AS modules, "
            "(SELECT count(*) FROM issues i WHERE i.run_id = r.id) AS issues "
            "FROM runs r ORDER BY r.id DESC LIMIT ?", (limit,))
        return [dict(r) for r in rows]

    def run_ids_for(self, selector: str) -> list[int]:
        """`selector` is a label, or comma-separated run ids / ranges like '3,5-7'."""
        if all(part.strip().replace("-", "").isdigit() for part in selector.split(",") if part.strip()):
            ids: list[int] = []
            for part in selector.split(","):
                part = part.strip()
                if "-" in part:
                    a, b = part.split("-")
                    ids.extend(range(int(a), int(b) + 1))
                elif part:
                    ids.append(int(part))
            return ids
        return [r["id"] for r in self.conn.execute("SELECT id FROM runs WHERE label = ? ORDER BY id", (selector,))]

    def values(self, run_ids: Iterable[int], module: str, metric: str, target: str = "") -> list[float]:
        """Pooled observations across runs: raw samples when stored, otherwise the value itself."""
        out: list[float] = []
        for rid in run_ids:
            for m in self.conn.execute(
                    "SELECT id, value_num FROM measurements WHERE run_id = ? AND module = ? AND metric = ? "
                    "AND target = ? AND status != 'unavailable'", (rid, module, metric, target)):
                s = [x["value"] for x in self.conn.execute(
                    "SELECT value FROM samples WHERE measurement_id = ? ORDER BY idx", (m["id"],))]
                if s:
                    out.extend(s)
                elif m["value_num"] is not None:
                    out.append(m["value_num"])
        return out

    def run_values(self, run_ids: Iterable[int], module: str, metric: str, target: str = "") -> list[float]:
        """One value per run (the run's own aggregate, e.g. its median): the unit of comparison,
        because pings or rounds inside one run are not independent observations."""
        out: list[float] = []
        for rid in run_ids:
            row = self.conn.execute(
                "SELECT value_num FROM measurements WHERE run_id = ? AND module = ? AND metric = ? "
                "AND target = ? AND status != 'unavailable' AND value_num IS NOT NULL", (rid, module, metric, target)
            ).fetchone()
            if row is not None:
                out.append(row["value_num"])
        return out

    def context_for(self, run_id: int) -> NetworkContext | None:
        r = self.conn.execute("SELECT context_json FROM runs WHERE id = ?", (run_id,)).fetchone()
        return NetworkContext.from_dict(json.loads(r["context_json"])) if r else None

    def latest_run_id_with_module(self, module: str | None = None) -> int | None:
        """Most recent run that contains `module` (default: any diagnostic module, i.e. not a wdutil import)."""
        if module:
            row = self.conn.execute("SELECT max(run_id) AS id FROM module_results WHERE module = ?",
                                    (module,)).fetchone()
        else:
            row = self.conn.execute("SELECT max(run_id) AS id FROM module_results WHERE module != 'wifi_privileged'"
                                    ).fetchone()
        return row["id"] if row and row["id"] is not None else None

    def run_ids_with_module(self, module: str) -> list[int]:
        return [r["run_id"] for r in self.conn.execute(
            "SELECT DISTINCT run_id FROM module_results WHERE module = ? ORDER BY run_id DESC", (module,))]

    def wdutil_imports(self) -> list[RunResult]:
        """Manual `wdutil info` captures, oldest first (stored apart from diagnostic runs)."""
        runs = [self.load_run(i) for i in reversed(self.run_ids_with_module("wifi_privileged"))]
        return [r for r in runs if r is not None]

    def list_experiments(self) -> list[dict[str, Any]]:
        return [dict(r) for r in self.conn.execute("SELECT * FROM experiments ORDER BY id DESC")]

    def device_sightings(self) -> list[dict[str, Any]]:
        rows = self.conn.execute(
            "SELECT d.run_id, r.started_at, d.ip, d.mac_hash, d.icmp, d.arp, d.is_gateway, d.is_self "
            "FROM devices d JOIN runs r ON r.id = d.run_id ORDER BY d.run_id")
        return [dict(r) for r in rows]

    # --- devices: nicknames and forgetting (local records only) -------------------

    def device_nicknames(self) -> dict[str, str]:
        return {r["device_id"]: r["nickname"] for r in self.conn.execute("SELECT * FROM device_labels")}

    def set_device_nickname(self, device_id: str, nickname: str) -> None:
        nickname = nickname.strip()[:40]
        with self.conn:
            if nickname:
                self.conn.execute("INSERT INTO device_labels(device_id, nickname, updated_at) VALUES (?, ?, ?) "
                                  "ON CONFLICT(device_id) DO UPDATE SET nickname = excluded.nickname, "
                                  "updated_at = excluded.updated_at", (device_id, nickname, _iso(utcnow())))
            else:
                self.conn.execute("DELETE FROM device_labels WHERE device_id = ?", (device_id,))

    def forget_device(self, device_id: str) -> int:
        """Delete every stored sighting of one device (and its nickname). Returns rows removed.
        Run-level counts already measured (e.g. devices_total) are history and stay unchanged."""
        with self.conn:
            if device_id.startswith("ip:"):
                cur = self.conn.execute("DELETE FROM devices WHERE mac_hash IS NULL AND ip = ?", (device_id[3:],))
            else:
                cur = self.conn.execute("DELETE FROM devices WHERE mac_hash = ?", (device_id,))
            self.conn.execute("DELETE FROM device_labels WHERE device_id = ?", (device_id,))
        return cur.rowcount

    # --- PDF report history ---------------------------------------------------------

    def next_report_no(self, year: int) -> str:
        row = self.conn.execute("SELECT count(*) FROM reports WHERE report_no LIKE ?", (f"WD-{year}-%",)).fetchone()
        n = row[0] + 1
        while self.conn.execute("SELECT 1 FROM reports WHERE report_no = ?", (f"WD-{year}-{n:04d}",)).fetchone():
            n += 1
        return f"WD-{year}-{n:04d}"

    def save_report(self, *, report_no: str, title: str, created_at: str, spec: dict, summary: dict,
                    file_name: str, sha256: str, pages: int, size_bytes: int,
                    regenerated_from: int | None = None) -> int:
        with self.conn:
            cur = self.conn.execute(
                "INSERT INTO reports(report_no, title, created_at, spec_json, summary_json, file_name, sha256, pages, "
                "size_bytes, regenerated_from) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (report_no, title, created_at, json.dumps(spec), json.dumps(summary), file_name, sha256, pages,
                 size_bytes, regenerated_from))
        return int(cur.lastrowid)

    def list_reports(self) -> list[dict[str, Any]]:
        return [dict(r) for r in self.conn.execute("SELECT * FROM reports ORDER BY id DESC")]

    def get_report(self, report_id: int) -> dict[str, Any] | None:
        r = self.conn.execute("SELECT * FROM reports WHERE id = ?", (report_id,)).fetchone()
        return dict(r) if r else None

    def runs_between(self, start_iso: str | None, end_iso: str | None) -> list[int]:
        q, args = "SELECT id FROM runs WHERE 1=1", []
        if start_iso:
            q += " AND started_at >= ?"
            args.append(start_iso)
        if end_iso:
            q += " AND started_at < ?"
            args.append(end_iso)
        return [r[0] for r in self.conn.execute(q + " ORDER BY id", args)]

    def measurement_rows(self, module: str, metric: str) -> list[dict[str, Any]]:
        """All stored values of a metric (every target), joined with run metadata."""
        rows = self.conn.execute(
            "SELECT r.id AS run_id, r.label, r.started_at, r.context_json, m.target, m.value_num AS value, "
            "m.unit, m.status, m.n FROM measurements m JOIN runs r ON r.id = m.run_id "
            "WHERE m.module = ? AND m.metric = ? ORDER BY r.id", (module, metric))
        return [dict(r) for r in rows]

    def metric_history(self, module: str, metric: str, target: str = "") -> list[dict[str, Any]]:
        rows = self.conn.execute(
            "SELECT r.id AS run_id, r.label, r.started_at, m.value_num AS value, m.unit FROM measurements m "
            "JOIN runs r ON r.id = m.run_id WHERE m.module = ? AND m.metric = ? AND m.target = ? "
            "AND m.status != 'unavailable' ORDER BY r.id", (module, metric, target))
        return [dict(r) for r in rows]
