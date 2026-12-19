"""Command-line interface.

  wifi-doctor diagnose [--quick] [--label L] [--modules a,b] [--no-report]
  wifi-doctor report [RUN_ID]
  wifi-doctor history [--limit N]
  wifi-doctor compare --baseline L|IDS --after L|IDS [--name N --change "..."]
  wifi-doctor wdutil-import FILE|-   (sudo wdutil info | wifi-doctor wdutil-import -)
  wifi-doctor wdutil-explain
  wifi-doctor context
  wifi-doctor modules
  wifi-doctor pdf [--runs L|IDS | --from DATE --to DATE] [--baseline L|IDS --after L|IDS] [--show-ssid]
                  [--lang fr|en|ar]
  wifi-doctor pdf --list | --regenerate REPORT_ID
"""

from __future__ import annotations

import argparse
import sys
from datetime import datetime
from pathlib import Path

from .core.config import PROFILES, db_path, reports_dir, salt_path, setup_logging
from .core.models import RunResult, utcnow
from .core.privacy import load_or_create_salt
from .core.runner import Runner
from .diagnostics import MODULE_ORDER, build_modules
from .diagnostics.context import context_summary, discover_context
from .diagnostics.privileged import EXPLANATION
from .engine import run_diagnostics
from .optimization.compare import compare_runs
from .reporting.markdown import SEV_ICON, fmt, render_report
from .storage import Database


def _err(msg: str) -> None:
    print(msg, file=sys.stderr)


def _write_report(run: RunResult, comparisons=None, name: str | None = None, consistency=None,
                  show_ssid: bool = False) -> Path:
    out = reports_dir()
    out.mkdir(parents=True, exist_ok=True)
    stamp = run.started_at.astimezone().strftime("%Y%m%d-%H%M")
    path = out / (name or f"diagnostic-run{run.run_id}-{stamp}.md")
    path.write_text(render_report(run, comparisons, consistency, show_ssid=show_ssid))
    return path


def cmd_diagnose(args) -> int:
    profile = PROFILES["quick" if args.quick else "full"]
    if args.speed_rounds:
        from dataclasses import replace
        profile = replace(profile, speed_rounds=args.speed_rounds)
    modules = [m.strip() for m in args.modules.split(",")] if args.modules else None
    salt = load_or_create_salt(salt_path())
    started = datetime.now()

    def progress(name: str, desc: str) -> None:
        _err(f"[{(datetime.now() - started).seconds:>4}s] {name:<11} {desc}")

    try:
        run = run_diagnostics(Runner(), profile, salt, label=args.label, modules=modules, progress=progress)
    except ValueError as e:
        _err(str(e))
        return 2
    db = Database(db_path())
    run_id = db.save_run(run)
    db.close()
    _err(f"Saved run #{run_id} ({(datetime.now() - started).seconds}s) to {db_path()}")
    if run.issues:
        print("\nDetected issues:")
        for i in run.issues:
            print(f"  {SEV_ICON[i.severity]:<12} {i.title}  [confidence: {i.confidence}]")
    else:
        print("\nNo issues detected.")
    if not args.no_report:
        print(f"\nReport: {_write_report(run, show_ssid=args.show_ssid)}")
    return 0


def cmd_report(args) -> int:
    db = Database(db_path())
    rid = args.run_id or db.latest_run_id(args.across)
    run = db.load_run(rid) if rid else None
    across = [db.load_run(i) for i in db.run_ids_for(args.across)] if args.across else None
    db.close()
    if run is None:
        _err("No run found.")
        return 1
    if args.reanalyze:  # re-apply the current rules to stored measurements
        from .analysis import analyze
        run.issues = analyze(run)
    name = f"diagnostic-{args.across}-consolidated.md" if args.across else None
    print(_write_report(run, consistency=[r for r in across if r] if across else None, name=name,
                        show_ssid=args.show_ssid))
    return 0


def cmd_history(args) -> int:
    db = Database(db_path())
    rows = db.list_runs(args.limit)
    db.close()
    print(f"{'id':>4}  {'started (local)':<19}  {'label':<20} {'profile':<7} {'issues':>6}  modules")
    for r in rows:
        ts = datetime.fromisoformat(r["started_at"]).astimezone().strftime("%Y-%m-%d %H:%M:%S")
        print(f"{r['id']:>4}  {ts:<19}  {r['label']:<20} {r['profile']:<7} {r['issues']:>6}  {r['modules'] or ''}")
    return 0


def cmd_compare(args) -> int:
    db = Database(db_path())
    base, after = db.run_ids_for(args.baseline), db.run_ids_for(args.after)
    if not base or not after:
        _err(f"No runs found for baseline={args.baseline!r} ({len(base)}) or after={args.after!r} ({len(after)}).")
        db.close()
        return 1
    comps = compare_runs(db, base, after)
    print(f"Baseline runs: {base}\nAfter runs:    {after}\n")
    print(f"{'metric':<34} {'baseline':>14} {'after':>14} {'change':>12} {'p':>7} {'p adj':>7}  verdict")
    for c in comps:
        print(f"{c.label:<34} {fmt(c.baseline_median, c.unit):>14} {fmt(c.after_median, c.unit):>14} "
              f"{fmt(c.change, c.unit):>12} {fmt(c.p_value):>7} {fmt(c.p_adjusted):>7}  {c.verdict} (n={c.baseline_n}/{c.after_n})")
    print("\nOnly 'improved' / 'worse' are statistically supported (Mann-Whitney U, Holm-adjusted p<0.05 "
          "across all metrics compared, above a practical minimum). Speed rounds give few observations: run several diagnostics per side.")
    if args.name:
        db.save_experiment(args.name, args.change or "", args.baseline, args.after, [c.to_dict() for c in comps])
        print(f"Experiment '{args.name}' saved.")
    db.close()
    return 0


def cmd_wdutil_import(args) -> int:
    """Import a capture the user made. Nothing is stored when the text holds no Wi-Fi data."""
    from .core.prefs import load_prefs
    from .dashboard.actions import import_wdutil_text  # shared with the dashboard (no Streamlit import)
    from .i18n import t
    lang = load_prefs().lang
    try:
        raw = sys.stdin.buffer.read() if args.file == "-" else Path(args.file).expanduser().read_bytes()
    except OSError as e:
        _err(f"cannot read {args.file}: {e.strerror}")
        return 1
    rid, run = import_wdutil_text(raw)
    mod = run.modules["wifi_privileged"]
    if rid < 0:
        _err(t(f"wifi.err.{mod.facts.get('problem', 'no_section')}", lang))
        return 1
    for m in mod.measurements:
        print(f"  {m.metric:<20} {fmt(m.value, m.unit):<16} {m.status}{'  ' + m.detail if m.detail else ''}")
    print(f"Saved as run #{rid}.")
    return 0


def cmd_context(args) -> int:
    print(context_summary(discover_context(Runner())))
    return 0


def cmd_reanalyze(args) -> int:
    """Re-apply the current analysis rules to stored measurements (no new measurement)."""
    from .analysis import analyze
    db = Database(db_path())
    ids = [r["id"] for r in db.list_runs(100_000)] if args.all else args.run_ids
    if not ids:
        _err("Give run ids or --all.")
        db.close()
        return 1
    for rid in ids:
        run = db.load_run(rid)
        if run is None or set(run.modules) == {"wifi_privileged"}:
            continue
        issues = analyze(run)
        db.replace_issues(rid, issues)
        print(f"run #{rid}: {len(issues)} issue(s)")
    db.close()
    return 0


DASHBOARD_APP = Path(__file__).resolve().parent / "dashboard" / "app.py"


def dashboard_command(port: int) -> list[str]:
    """Streamlit bound to localhost only, telemetry off (same as .streamlit/config.toml)."""
    return [sys.executable, "-m", "streamlit", "run", str(DASHBOARD_APP), "--server.address", "localhost",
            "--server.port", str(port), "--server.headless", "true", "--browser.gatherUsageStats", "false"]


def _pid_file() -> Path:
    from .core.config import data_dir
    return data_dir() / "dashboard.pid"


def cmd_ask(args) -> int:
    """WiFi Doctor Assistant in the terminal: answers from stored measurements only.
    No measurement is started; nothing is changed; an optional local Ollama model only rephrases."""
    from .assistant import ask, build_facts
    from .core.prefs import load_prefs
    from .i18n import t as tr
    from .reporting.analytics import NoData, ReportSpec, build_report_data

    prefs = load_prefs()
    lang = args.lang or prefs.lang
    db = Database(db_path())
    try:
        ids = db.run_ids_for(args.runs) if args.runs else [r["id"] for r in db.list_runs(limit=100_000)
                                                             if r["profile"] != "manual"]
        try:
            data = build_report_data(db, ReportSpec(run_ids=ids, lang=lang), generated_at=utcnow(), prefs=prefs)
        except NoData:
            _err("No stored measurement: run `wifi-doctor diagnose` first.")
            return 1
    finally:
        db.close()
    sheet = build_facts(data)
    backend = args.backend or prefs.assistant_backend
    ans = ask(args.question, sheet, backend=backend, model=args.model or prefs.ollama_model)
    print(ans.markdown(lang))
    print()
    src = (tr("asp.source_llm", lang, model=ans.backend.split(":", 1)[1]) if ans.backend.startswith("ollama:")
           else tr("asp.source_det", lang))
    print(src)
    if ans.backend.startswith("ollama:"):
        print(tr("asp.disclaimer", lang))
    if ans.warning:
        print(f"! {ans.warning}")
    if args.facts:
        print()
        for f in sheet.facts:
            if f.id in ans.cited:
                print(f.line(lang))
    return 0


def cmd_pdf(args) -> int:
    """Analytical PDF report from stored measurements (no new measurement is started)."""
    from datetime import date

    from .reporting import service
    from .reporting.analytics import NoData, ReportSpec

    db = Database(db_path())
    try:
        if args.list:
            rows = db.list_reports()
            if not rows:
                print("No report yet.")
            for r in rows:
                ts = datetime.fromisoformat(r["created_at"]).astimezone().strftime("%Y-%m-%d %H:%M")
                regen = f"  (regenerated from #{r['regenerated_from']})" if r["regenerated_from"] else ""
                print(f"{r['id']:>4}  {r['report_no']}  {ts}  {r['pages']:>3} p  {r['title']}{regen}")
            return 0
        if args.regenerate is not None:
            saved = service.regenerate(db, args.regenerate)
        else:
            try:
                start = date.fromisoformat(args.date_from) if args.date_from else None
                end = date.fromisoformat(args.date_to) if args.date_to else None
            except ValueError:
                _err("Dates must be YYYY-MM-DD.")
                return 2
            if args.runs:
                ids = db.run_ids_for(args.runs)
                desc = args.runs  # the user's own label or id list: language-neutral
            else:
                ids = service.runs_for_period(db, start, end)
                desc = ""  # the period dates are printed by the report itself, in its language
            base = db.run_ids_for(args.baseline) if args.baseline else []
            after = db.run_ids_for(args.after) if args.after else []
            if bool(args.baseline) != bool(args.after):
                _err("Use --baseline and --after together.")
                return 2
            if args.baseline and (not base or not after):
                _err(f"No runs for baseline={args.baseline!r} ({len(base)}) or after={args.after!r} ({len(after)}).")
                return 1
            ids = sorted(set(ids) | set(base) | set(after))
            from .core.prefs import load_prefs
            from .i18n import t
            lang = args.lang or load_prefs().lang
            spec = ReportSpec(run_ids=ids, title=args.title or t("pdf.default_title", lang), period_label=desc,
                              baseline_ids=base, after_ids=after, show_ssid=args.show_ssid, lang=lang)
            saved = service.generate(db, spec)
    except NoData as e:
        _err(f"Nothing to report: {e}")
        return 1
    except KeyError as e:
        _err(str(e).strip("'\""))
        return 1
    finally:
        db.close()
    print(f"Report {saved.report_no}: {saved.path}  ({saved.pages} pages, {saved.size_bytes // 1024} KB)")
    return 0


def cmd_dashboard(args) -> int:
    import os
    import signal
    import subprocess
    pid_file = _pid_file()
    if args.stop:
        if not pid_file.exists():
            _err("No background dashboard recorded (data/dashboard.pid missing).")
            return 1
        pid = int(pid_file.read_text().split()[0])
        try:
            os.kill(pid, signal.SIGTERM)
            print(f"Stopped dashboard (pid {pid}).")
        except ProcessLookupError:
            print(f"Dashboard (pid {pid}) was not running.")
        pid_file.unlink(missing_ok=True)
        return 0
    cmd = dashboard_command(args.port)
    url = f"http://localhost:{args.port}"
    from .core.config import PROJECT_ROOT
    if args.background:
        pid_file.parent.mkdir(parents=True, exist_ok=True)
        log = open(pid_file.parent / "logs" / "dashboard.out", "a")
        proc = subprocess.Popen(cmd, cwd=PROJECT_ROOT, stdout=log, stderr=subprocess.STDOUT,
                                stdin=subprocess.DEVNULL, start_new_session=True)
        pid_file.write_text(f"{proc.pid} {args.port}\n")
        print(f"Dashboard running in background at {url} (pid {proc.pid}). Stop: wifi-doctor dashboard --stop")
        return 0
    print(f"Dashboard at {url} — press Ctrl+C to stop.")
    try:
        return subprocess.call(cmd, cwd=PROJECT_ROOT)
    except KeyboardInterrupt:
        return 0


def cmd_modules(args) -> int:
    mods = build_modules(b"")
    for name in MODULE_ORDER:
        print(f"  {name:<11} {mods[name].description}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="wifi-doctor", description="Read-only macOS Wi-Fi & Internet diagnostics")
    p.add_argument("-v", "--verbose", action="store_true")
    sub = p.add_subparsers(dest="cmd", required=True)
    d = sub.add_parser("diagnose", help="run diagnostics, store results, write a report")
    d.add_argument("--quick", action="store_true", help="fewer repetitions (~1 min)")
    d.add_argument("--label", default="baseline", help="label for grouping runs (e.g. baseline, after-channel-149)")
    d.add_argument("--modules", help=f"comma-separated subset of: {','.join(MODULE_ORDER)}")
    d.add_argument("--speed-rounds", type=int, help="override number of speed-test rounds")
    d.add_argument("--no-report", action="store_true")
    d.add_argument("--show-ssid", action="store_true", help="include the network name in the report")
    d.set_defaults(func=cmd_diagnose)
    r = sub.add_parser("report", help="(re)generate the Markdown report for a run")
    r.add_argument("run_id", nargs="?", type=int)
    r.add_argument("--across", metavar="LABEL", help="add a consistency table over all runs with this label")
    r.add_argument("--reanalyze", action="store_true", help="re-apply current analysis rules to stored data")
    r.add_argument("--show-ssid", action="store_true", help="include the network name in the report")
    r.set_defaults(func=cmd_report)
    h = sub.add_parser("history", help="list stored runs")
    h.add_argument("--limit", type=int, default=30)
    h.set_defaults(func=cmd_history)
    c = sub.add_parser("compare", help="compare baseline vs after runs (labels or ids like 3,5-7)")
    c.add_argument("--baseline", required=True)
    c.add_argument("--after", required=True)
    c.add_argument("--name", help="save as a named experiment")
    c.add_argument("--change", help="description of the change you made manually")
    c.set_defaults(func=cmd_compare)
    w = sub.add_parser("wdutil-import", help="import `sudo wdutil info` output you captured yourself")
    w.add_argument("file", help="path, or - for stdin")
    w.set_defaults(func=cmd_wdutil_import)
    sub.add_parser("wdutil-explain", help="what the optional wdutil diagnostic adds").set_defaults(
        func=lambda a: print(EXPLANATION) or 0)
    sub.add_parser("context", help="show detected network context").set_defaults(func=cmd_context)
    sub.add_parser("modules", help="list diagnostic modules").set_defaults(func=cmd_modules)
    ra = sub.add_parser("reanalyze", help="re-apply current analysis rules to stored runs (no new measurement)")
    ra.add_argument("run_ids", nargs="*", type=int)
    ra.add_argument("--all", action="store_true")
    ra.set_defaults(func=cmd_reanalyze)
    pdf = sub.add_parser("pdf", help="analytical PDF report from stored measurements (no new measurement)")
    pdf.add_argument("--runs", metavar="L|IDS", help="label or run ids (e.g. baseline, 1-3,5); default: all runs")
    pdf.add_argument("--from", dest="date_from", metavar="YYYY-MM-DD", help="first local date to include")
    pdf.add_argument("--to", dest="date_to", metavar="YYYY-MM-DD", help="last local date to include")
    pdf.add_argument("--baseline", metavar="L|IDS", help="add a before/after comparison: baseline runs")
    pdf.add_argument("--after", metavar="L|IDS", help="after-change runs (with --baseline)")
    pdf.add_argument("--title", default=None, help="report title (default: translated 'Network analysis report')")
    pdf.add_argument("--lang", choices=("fr", "en", "ar"), default=None,
                     help="report language (default: the dashboard language, French unless changed)")
    pdf.add_argument("--show-ssid", action="store_true", help="print the network name (hidden by default)")
    pdf.add_argument("--list", action="store_true", help="list saved reports")
    pdf.add_argument("--regenerate", type=int, metavar="REPORT_ID",
                     help="rebuild a saved report from the same stored data (the original is kept)")
    pdf.set_defaults(func=cmd_pdf)
    ak = sub.add_parser("ask", help="ask WiFi Doctor Assistant about the stored measurements (read-only)")
    ak.add_argument("question")
    ak.add_argument("--lang", choices=("fr", "en", "ar"), default=None, help="answer language (default: dashboard)")
    ak.add_argument("--backend", choices=("auto", "deterministic", "ollama"), default=None,
                    help="auto = local model if available, else built-in explanations (default: Settings)")
    ak.add_argument("--model", default="", help="an already installed Ollama model (never downloaded)")
    ak.add_argument("--runs", metavar="L|IDS", help="label or run ids; default: all diagnostic runs")
    ak.add_argument("--facts", action="store_true", help="also print the cited facts")
    ak.set_defaults(func=cmd_ask)
    ds = sub.add_parser("dashboard", help="launch the local Streamlit dashboard (localhost only)")
    ds.add_argument("--port", type=int, default=8501)
    ds.add_argument("--background", action="store_true", help="run detached; stop with --stop")
    ds.add_argument("--stop", action="store_true", help="stop a dashboard started with --background")
    ds.set_defaults(func=cmd_dashboard)
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    setup_logging(args.verbose)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
