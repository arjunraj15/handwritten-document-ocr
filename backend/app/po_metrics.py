"""POC 2: dashboard numbers, metrics and the audit log. Computed from what is stored; the manual baseline
(BASELINE_MINUTES_PER_PO) is a placeholder until the client's measured baseline is agreed."""
from __future__ import annotations

from collections import Counter
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import Settings
from app.connectors.salesorders.lookup import current_batch
from app.match.review import _utc, exc_states, latest_decisions
from app.metrics import MIN_SAMPLE, _review_minutes
from app.models import Document, DocumentStatus, IntakeRun, PoApproval, PoDecision, PoException, PoMatchRow, SalesOrderBatch, SheetCell
from app.po import PO_TYPE

CHECKED = ("part_no", "qty", "unit_price", "requested_date")  # handwritten line values that are compared


def poc2_metrics(db: Session, settings: Settings) -> dict:
    from app.match.service import ensure_all_matched

    now = datetime.now(timezone.utc)
    today = now.replace(hour=0, minute=0, second=0, microsecond=0)
    ensure_all_matched(db)
    docs = db.scalars(select(Document).where(Document.document_type == PO_TYPE)).all()
    completed = [d for d in docs if d.status == DocumentStatus.completed]
    status_counts = Counter(d.status for d in docs)
    batch = current_batch(db)
    matches = {m.document_id: m for m in db.scalars(select(PoMatchRow))}
    excs = list(db.scalars(select(PoException).where(PoException.batch_id == batch.id))) if batch else []
    decisions = latest_decisions(db, [d.id for d in completed])

    by_doc: dict = {}
    for d in completed:
        if d.id in matches:
            by_doc[d.id] = exc_states(db, d, decisions)
    open_actionable = {did for did, st in by_doc.items() if any(s.open and s.severity != "INFO" for s in st)}
    held = {did for did, st in by_doc.items() if any(s.action == "hold" for s in st)}
    approvals = {}
    for a in db.scalars(select(PoApproval).order_by(PoApproval.approved_at)):
        approvals[a.document_id] = a
    approved = {did for did, a in approvals.items() if did in by_doc and did not in open_actionable and did not in held
                and not matches[did].blocked and _utc(a.approved_at) >= max([_utc(matches[did].matched_at),
                                                                              *[_utc(d.decided_at) for k, d in decisions.items() if k[0] == did]])}

    flagged = {(e.document_id, e.row, e.field) for e in excs}
    total_values = auto = 0
    cells = db.scalars(select(SheetCell).where(SheetCell.document_id.in_([d.id for d in completed]),
                                               SheetCell.field.in_(CHECKED), SheetCell.blank.is_(False))).all()
    for c in cells:
        total_values += 1
        if not c.needs_review and (c.document_id, c.row, c.field) not in flagged:
            auto += 1

    events: dict = {}
    for d in db.scalars(select(PoDecision)):
        events.setdefault(d.document_id, []).append(_utc(d.decided_at))
    for did, a in approvals.items():
        events.setdefault(did, []).append(_utc(a.approved_at))
    minutes = [m for did, v in events.items() if did in approved if (m := _review_minutes(v)) is not None]
    avg_review = sum(minutes) / len(minutes) if len(minutes) >= MIN_SAMPLE else None
    base = settings.baseline_minutes_per_po
    decided = sum(1 for e in excs if (dd := decisions.get((e.document_id, e.code, e.row, e.field))) is not None and dd.action != "reopen")
    last = db.scalars(select(IntakeRun).where(IntakeRun.kind == "purchase_order").order_by(IntakeRun.started_at.desc()).limit(1)).first()
    so = db.scalars(select(SalesOrderBatch).where(SalesOrderBatch.id == batch.id)).first() if batch else None
    return {
        "purchase_orders": {
            "total": len(docs), "today": sum(1 for d in docs if _utc(d.created_at) >= today), "completed": len(completed),
            "matched": len(by_doc), "approved": len(approved), "blocked": sum(1 for m in matches.values() if m.blocked),
        },
        "queue": {s: status_counts.get(s, 0) for s in ("pending", "processing", "completed", "failed")},
        "awaiting_review": {"pos": len(open_actionable | held)},
        "exceptions": {
            "total": len(excs), "open": sum(1 for e in excs if any(s.open and s.severity != "INFO" and s.code == e.code and s.row == e.row
                                                                  and s.field == e.field for s in by_doc.get(e.document_id, []))),
            "decided": decided, "by_type": dict(Counter(e.code for e in excs).most_common()),
            "by_severity": dict(Counter(e.severity for e in excs)),
        },
        "values": {"checked": total_values, "auto_matched": auto, "auto_matched_share": auto / total_values if total_values else None},
        "review": {"pos_reviewed": len(minutes), "min_sample": MIN_SAMPLE, "avg_minutes_per_po": avg_review, "target_minutes": 3.0,
                   "active_reviewers_28d": len({d.reviewer for d in db.scalars(select(PoDecision).where(PoDecision.decided_at >= now - timedelta(days=28)))})},
        "hours_saved": {"baseline_minutes_per_po": base, "baseline_is_assumption": True,
                        "share": (1 - avg_review / base) if avg_review is not None and base else None},
        "writes_to_business_system": 0,
        "sales_orders": {"batch_id": str(batch.id) if batch else None, "imported_at": _utc(batch.imported_at).isoformat() if batch else None,
                         "quotes": (so.counts or {}).get("quotes") if so else None},
        "last_sync": None if last is None else {"at": _utc(last.started_at).isoformat(), "by": last.triggered_by, "found": last.found,
                                                "new": last.new, "duplicates": last.duplicates, "rejected": last.rejected},
    }


def po_audit_log(db: Session, limit: int = 200) -> list[dict]:
    files = dict(db.execute(select(Document.id, Document.filename)).all())
    out = []
    what = {"use_po": "Used the PO value", "keep_order": "Kept the order value", "enter": "Entered a value", "reject_line": "Rejected the line",
            "hold": "Put on hold", "accept_sheet": "Accepted the reading", "reopen": "Reopened"}
    for d in db.scalars(select(PoDecision).order_by(PoDecision.decided_at.desc()).limit(limit)):
        value = f"{d.field.replace('_', ' ').capitalize()} {d.old_value or '-'}"
        if d.new_value is not None and d.new_value != d.old_value:
            value += f" -> {d.new_value}"
        out.append({"at": _utc(d.decided_at).isoformat(), "user": d.reviewer, "kind": "decision", "action": what[d.action], "value": value,
                    "source": f"{files.get(d.document_id, '?')} · " + (f"line {d.row}" if d.row else "header"), "code": d.code,
                    "note": d.comment, "document_id": str(d.document_id)})
    for a in db.scalars(select(PoApproval).order_by(PoApproval.approved_at.desc()).limit(limit)):
        out.append({"at": _utc(a.approved_at).isoformat(), "user": a.reviewer, "kind": "approval", "action": "Approved purchase order",
                    "value": "", "source": files.get(a.document_id, "?"), "code": None, "note": a.comment, "document_id": str(a.document_id)})
    for b in db.scalars(select(SalesOrderBatch).order_by(SalesOrderBatch.imported_at.desc()).limit(limit)):
        out.append({"at": _utc(b.imported_at).isoformat(), "user": None, "kind": "sales_orders", "action": f"Imported sales orders ({b.status})",
                    "value": f"{(b.counts or {}).get('lines', 0)} lines, {len(b.issues or [])} issues",
                    "source": ", ".join(f["name"] for f in b.files or [])[:200], "code": None, "note": b.note, "document_id": None})
    for r in db.scalars(select(IntakeRun).where(IntakeRun.kind == "purchase_order").order_by(IntakeRun.started_at.desc()).limit(limit)):
        out.append({"at": _utc(r.started_at).isoformat(), "user": r.triggered_by, "kind": "sync", "action": "Fetched new purchase orders",
                    "value": f"{r.found} found, {r.new} new, {r.duplicates} duplicate, {r.rejected} rejected", "source": r.folder,
                    "code": None, "note": None, "document_id": None})
    out.sort(key=lambda e: e["at"], reverse=True)
    return out[:limit]
