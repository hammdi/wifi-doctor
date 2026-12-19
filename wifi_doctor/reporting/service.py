"""Generate, store and regenerate PDF reports (no Streamlit; used by the dashboard and the CLI).

A saved report keeps its spec (which runs, which comparison, privacy options), so it
can be regenerated later from the same stored measurements. Previous files are never
overwritten: regeneration creates a new report number that points to the original.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path

from ..core.config import reports_dir
from ..core.prefs import load_prefs
from ..storage import Database
from .analytics import NoData, ReportData, ReportSpec, build_report_data
from .pdf import render_pdf

__all__ = ["NoData", "SavedReport", "generate", "regenerate", "pdf_dir", "runs_for_period", "page_count"]


@dataclass
class SavedReport:
    id: int
    report_no: str
    path: Path
    pages: int
    size_bytes: int
    sha256: str
    data: ReportData


def pdf_dir() -> Path:
    return reports_dir() / "pdf"


def page_count(pdf: bytes) -> int:
    return len(re.findall(rb"/Type\s*/Page[^s]", pdf))


def runs_for_period(db: Database, start: date | None, end: date | None, labels: list[str] | None = None) -> list[int]:
    """Run ids whose start falls within [start, end] (local dates, inclusive), optionally filtered by label."""
    def iso(d: date) -> str:
        return datetime.combine(d, time.min).astimezone().astimezone(timezone.utc).isoformat()
    ids = db.runs_between(iso(start) if start else None, iso(end + timedelta(days=1)) if end else None)
    if labels:
        keep = set(labels)
        ids = [i for i in ids if (r := db.load_run(i)) is not None and r.label in keep]
    return ids


def generate(db: Database, spec: ReportSpec, *, generated_at: datetime | None = None,
             regenerated_from: int | None = None) -> SavedReport:
    """Build the PDF from stored data, write it under reports/pdf/ and record it. Raises NoData."""
    generated_at = generated_at or datetime.now(timezone.utc)
    data = build_report_data(db, spec, generated_at=generated_at, prefs=load_prefs())
    report_no = db.next_report_no(generated_at.astimezone().year)
    pdf = render_pdf(data, report_no)
    out = pdf_dir()
    out.mkdir(parents=True, exist_ok=True)
    path = out / f"{report_no}.pdf"
    path.write_bytes(pdf)
    sha = hashlib.sha256(pdf).hexdigest()
    rid = db.save_report(report_no=report_no, title=spec.title, created_at=generated_at.isoformat(),
                         spec=spec.to_dict(), summary=data.summary(), file_name=path.name, sha256=sha,
                         pages=page_count(pdf), size_bytes=len(pdf), regenerated_from=regenerated_from)
    return SavedReport(rid, report_no, path, page_count(pdf), len(pdf), sha, data)


def regenerate(db: Database, report_id: int, *, generated_at: datetime | None = None) -> SavedReport:
    """Rebuild a saved report from its stored spec. The original file is kept."""
    row = db.get_report(report_id)
    if row is None:
        raise KeyError(f"report {report_id} not found")
    spec = ReportSpec.from_dict(json.loads(row["spec_json"]))
    return generate(db, spec, generated_at=generated_at, regenerated_from=report_id)


def report_path(row: dict) -> Path:
    return pdf_dir() / row["file_name"]
