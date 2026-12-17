"""Phase 6: the dashboard numbers, metrics and the audit log for POC 1.

All figures are computed from what the app stores; nothing is estimated except the manual
baseline (BASELINE_MINUTES_PER_SHEET), which is a placeholder until the client's measured
baseline is agreed, and is labelled as such wherever it is shown.
"""
from __future__ import annotations

from collections import Counter
from datetime import datetime, timedelta, timezone

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.config import Settings
from app.po import PO_TYPE
from app.models import (
    Decision,
    Document,
    DocumentStatus,
    IntakeRun,
    JobDataBatch,
    ReconException,
    SheetApproval,
    SheetCell,
)
from app.models.job_data import as_utc
from app.connectors.jobdata.lookup import current_batch
from app.reconcile.review import key_of, latest_decisions

ROUTING = "routing_sheet"
CHECKED = ("date", "operator", "hours", "qty_good", "qty_scrap")  # handwritten values that feed billing
REVIEW_GAP = timedelta(minutes=10)  # a pause longer than this between a reviewer's actions is not review time
MIN_SAMPLE = 5  # approved sheets needed before review time and hours saved are shown


def _utc(dt):
    return as_utc(dt) if dt else None


def _review_minutes(events: list[datetime]) -> float | None:
    """Active review time on one sheet: time between consecutive decisions, pauses capped,
    plus one minute for the first look. None when nobody has decided anything yet."""
    if not events:
        return None
    events = sorted(events)
    total = timedelta(minutes=1)
    for a, b in zip(events, events[1:]):
        total += min(b - a, REVIEW_GAP)
    return total.total_seconds() / 60


def poc1_metrics(db: Session, settings: Settings) -> dict:
    now = datetime.now(timezone.utc)
    today = now.replace(hour=0, minute=0, second=0, microsecond=0)
    docs = db.scalars(select(Document).where(Document.document_type == ROUTING)).all()
    all_docs = db.scalars(select(Document).where(or_(Document.document_type.is_(None), Document.document_type != PO_TYPE))).all()
    status_counts = Counter(d.status for d in all_docs)
    completed = [d for d in docs if d.status == DocumentStatus.completed]

    batch = current_batch(db)
    excs = db.scalars(select(ReconException).where(ReconException.batch_id == batch.id)).all() if batch else []
    decisions = latest_decisions(db, [d.id for d in completed])
    open_excs = [e for e in excs if (d := decisions.get((e.document_id, *key_of(e)))) is None or d.action == "reopen"]
    open_actionable = [e for e in open_excs if e.severity != "INFO"]
    awaiting = {e.document_id for e in open_actionable}
    by_doc = {d.id: d for d in completed}
    old_awaiting = sum(1 for i in awaiting if by_doc.get(i) and _utc(by_doc[i].created_at) < now - timedelta(days=1))

    # values that went straight through: no exception and no review flag on that cell
    flagged_keys = {(e.document_id, e.row, e.field) for e in excs}
    total_values = auto = 0
    cells = db.scalars(select(SheetCell).where(SheetCell.document_id.in_([d.id for d in completed]),
                                               SheetCell.field.in_(CHECKED), SheetCell.blank.is_(False))).all()
    for c in cells:
        total_values += 1
        if not c.needs_review and (c.document_id, c.row, c.field) not in flagged_keys:
            auto += 1

    # review time per sheet, from the decision log, over sheets that were fully reviewed
    # (approved for billing); a half-reviewed sheet would make review look faster than it is
    approved_docs = {a.document_id for a in db.scalars(select(SheetApproval))}
    events: dict = {}
    for d in db.scalars(select(Decision)):
        events.setdefault(d.document_id, []).append(_utc(d.decided_at))
    for a in db.scalars(select(SheetApproval)):
        events.setdefault(a.document_id, []).append(_utc(a.approved_at))
    minutes = [m for doc_id, v in events.items() if doc_id in approved_docs
               if (m := _review_minutes(v)) is not None]
    avg_review = sum(minutes) / len(minutes) if len(minutes) >= MIN_SAMPLE else None
    baseline = settings.baseline_minutes_per_sheet
    saved = (1 - avg_review / baseline) if avg_review is not None and baseline else None

    decided = len(excs) - len(open_excs)
    reviewers_28d = {d.reviewer for d in db.scalars(select(Decision).where(Decision.decided_at >= now - timedelta(days=28)))}
    last_run = db.scalars(select(IntakeRun).where(IntakeRun.kind == "routing_sheet").order_by(IntakeRun.started_at.desc()).limit(1)).first()
    return {
        "routing_sheets": {
            "total": len(docs),
            "today": sum(1 for d in docs if _utc(d.created_at) >= today),
            "yesterday": sum(1 for d in docs if today - timedelta(days=1) <= _utc(d.created_at) < today),
            "completed": len(completed),
            "approved": len(approved_docs & set(by_doc)),
        },
        "queue": {s: status_counts.get(s, 0) for s in ("pending", "processing", "completed", "failed")},
        "awaiting_review": {"sheets": len(awaiting), "older_than_1_day": old_awaiting},
        "exceptions": {
            "total": len(excs), "open": len(open_actionable), "decided": decided,
            "reviewed_share": decided / len(excs) if excs else None,
            "by_type": dict(Counter(e.code for e in excs).most_common()),
            "by_severity": dict(Counter(e.severity for e in excs)),
        },
        "values": {"checked": total_values, "auto_matched": auto,
                   "auto_matched_share": auto / total_values if total_values else None},
        "review": {"sheets_reviewed": len(minutes), "min_sample": MIN_SAMPLE, "avg_minutes_per_sheet": avg_review,
                   "target_minutes": 3.0, "active_reviewers_28d": len(reviewers_28d)},
        "hours_saved": {"baseline_minutes_per_sheet": baseline, "baseline_is_assumption": True, "share": saved},
        "writes_to_business_system": 0,  # this POC is read-only: nothing is ever written back
        "job_data": {"batch_id": str(batch.id) if batch else None,
                     "imported_at": _utc(batch.imported_at).isoformat() if batch else None},
        "last_sync": None if last_run is None else {
            "at": _utc(last_run.started_at).isoformat(), "by": last_run.triggered_by, "found": last_run.found,
            "new": last_run.new, "duplicates": last_run.duplicates, "rejected": last_run.rejected},
    }


def audit_log(db: Session, limit: int = 200) -> list[dict]:
    """Everything a person did, newest first: decisions, approvals, job data imports, syncs."""
    files = dict(db.execute(select(Document.id, Document.filename)).all())
    out = []
    for d in db.scalars(select(Decision).order_by(Decision.decided_at.desc()).limit(limit)):
        what = {"accept_sheet": "Accepted sheet value", "accept_job_data": "Accepted job data value",
                "correct": "Corrected", "hold": "Put on hold", "reopen": "Reopened"}[d.action]
        value = f"{d.field.replace('_', ' ').capitalize()} {d.old_value or '—'}"
        if d.new_value is not None and d.new_value != d.old_value:
            value += f" → {d.new_value}"
        where = f"row {d.row}" if d.row else "header"
        out.append({"at": _utc(d.decided_at).isoformat(), "user": d.reviewer, "kind": "decision", "action": what,
                    "value": value, "source": f"{files.get(d.document_id, '?')} · {where}" + (f" · OP {d.op_seq}" if d.op_seq else ""),
                    "code": d.code, "note": d.comment, "document_id": str(d.document_id)})
    for a in db.scalars(select(SheetApproval).order_by(SheetApproval.approved_at.desc()).limit(limit)):
        out.append({"at": _utc(a.approved_at).isoformat(), "user": a.reviewer, "kind": "approval",
                    "action": "Approved sheet for billing", "value": "", "source": files.get(a.document_id, "?"),
                    "code": None, "note": a.comment, "document_id": str(a.document_id)})
    for b in db.scalars(select(JobDataBatch).order_by(JobDataBatch.imported_at.desc()).limit(limit)):
        rows = sum((b.counts or {}).values())
        out.append({"at": _utc(b.imported_at).isoformat(), "user": None, "kind": "job_data",
                    "action": f"Imported job data ({b.status})", "value": f"{rows} rows, {len(b.issues or [])} issues",
                    "source": ", ".join(f["name"] for f in b.files or [])[:200], "code": None, "note": b.note,
                    "document_id": None})
    for r in db.scalars(select(IntakeRun).where(IntakeRun.kind == "routing_sheet").order_by(IntakeRun.started_at.desc()).limit(limit)):
        out.append({"at": _utc(r.started_at).isoformat(), "user": r.triggered_by, "kind": "sync",
                    "action": "Fetched new documents", "value": f"{r.found} found, {r.new} new, {r.duplicates} duplicate, {r.rejected} rejected",
                    "source": r.folder, "code": None, "note": None, "document_id": None})
    out.sort(key=lambda e: e["at"], reverse=True)
    return out[:limit]

