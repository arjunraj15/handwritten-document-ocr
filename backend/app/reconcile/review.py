"""Phase 5 review: named decisions on exceptions, sheet approval, and the billing summary.

Rules (from the scope document: a named human approves every value; nothing doubtful is
accepted silently; every value links to its source):
- Every decision names a reviewer from the configured list and needs a comment.
- Decisions are append-only. The newest one for an exception is in force; `reopen` undoes it.
- Deciding the job number (JOB_NOT_FOUND / JOB_REF_UNCLEAR) re-reconciles the sheet against
  the chosen job.
- A sheet can only be approved for billing once nothing on it is open or on hold, and the
  approval lapses if anything changes afterwards (a new decision, a re-read, new job data).
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Decision, Document, ReconException, SheetApproval
from app.models.document import SheetCell
from app.models.job_data import as_utc
from app.connectors.jobdata.lookup import JobDataView, current_batch, load_rates, load_view
from app.reconcile.billing import ExcState, BillingLine, billing_lines
from app.reconcile.service import ensure_reconciled, reconcile_document
from app.reconcile.sources import JobDataFinder, sheet_from_record
from app.routing.record import build_sheet_record, parse_hours, parse_int

ACTIONS = ("accept_sheet", "accept_job_data", "correct", "hold", "reopen")
JOB_CODES = ("JOB_NOT_FOUND", "JOB_REF_UNCLEAR")
NUMERIC = {"hours": parse_hours, "qty_good": parse_int, "qty_scrap": parse_int}


class ReviewError(ValueError):
    """A decision or approval that is not allowed (shown to the reviewer as is)."""


def key_of(e) -> tuple:
    return (e.code, e.row, e.op_seq, e.field)


def latest_decisions(db: Session, doc_ids: list[uuid.UUID]) -> dict[tuple, Decision]:
    """(document_id, code, row, op_seq, field) -> newest decision."""
    out: dict[tuple, Decision] = {}
    if not doc_ids:
        return out
    for d in db.scalars(select(Decision).where(Decision.document_id.in_(doc_ids)).order_by(Decision.decided_at)):
        out[(d.document_id, *key_of(d))] = d
    return out


def _utc(dt: datetime | None) -> datetime | None:
    return as_utc(dt) if dt else None


def decide(db: Session, exc: ReconException, *, reviewer: str, action: str, value: str | None, comment: str,
           reviewers: list[str]) -> Decision:
    if reviewer not in reviewers:
        raise ReviewError(f"unknown reviewer {reviewer!r}")
    if not comment or not comment.strip():
        raise ReviewError("a comment is required for every decision")
    if action not in ACTIONS:
        raise ReviewError(f"action must be one of {', '.join(ACTIONS)}")

    new: str | None = None
    if action == "accept_sheet":
        if exc.code == "JOB_NOT_FOUND":
            raise ReviewError("the job number on the sheet is not in the job data; choose a job (correct) instead")
        new = exc.sheet_value
    elif action == "accept_job_data":
        new = exc.suggested_value if exc.code in JOB_CODES else exc.job_data_value
        if not new or new.startswith("("):
            raise ReviewError("the job data has no value to accept here; enter a corrected value instead")
    elif action == "correct":
        new = (value or "").strip()
        if not new:
            raise ReviewError("enter the corrected value")
    if new is not None and exc.field in NUMERIC and NUMERIC[exc.field](new) is None:
        raise ReviewError(f"{new!r} is not a valid {exc.field.replace('_', ' ')}")

    doc = db.get(Document, exc.document_id)
    if exc.code in JOB_CODES and new is not None:
        job_no = "".join(new.split()).upper()
        view = load_view(db)
        if view is None or job_no not in view.jobs:
            raise ReviewError(f"job {job_no} is not in the current job data")
        new = job_no

    d = Decision(document_id=exc.document_id, code=exc.code, row=exc.row, op_seq=exc.op_seq, field=exc.field,
                 action=action, old_value=exc.sheet_value or "", new_value=new, reviewer=reviewer,
                 comment=comment.strip(), batch_id=exc.batch_id)
    db.add(d)
    db.commit()

    if exc.code in JOB_CODES:  # the sheet now belongs to another job (or back to its own)
        override = new if action in ("accept_job_data", "correct") and exc.code == "JOB_NOT_FOUND" else None
        if override != doc.job_no_override:
            doc.job_no_override = override
            db.commit()
            reconcile_document(db, doc)
    return d


def history(db: Session, exc: ReconException) -> list[Decision]:
    return list(db.scalars(
        select(Decision).where(Decision.document_id == exc.document_id, Decision.code == exc.code,
                               Decision.row.is_(exc.row) if exc.row is None else Decision.row == exc.row,
                               Decision.op_seq.is_(exc.op_seq) if exc.op_seq is None else Decision.op_seq == exc.op_seq,
                               Decision.field == exc.field)
        .order_by(Decision.decided_at.desc())))


# ---------------------------------------------------------------------------------------
# Sheet state, approval and billing
# ---------------------------------------------------------------------------------------
@dataclass
class SheetReview:
    document_id: uuid.UUID
    file: str
    job: str
    job_no: str | None
    customer_id: str | None
    open: int  # undecided WARN / ERROR exceptions
    held: int
    lines: list[BillingLine]
    approved_by: str | None
    approved_at: datetime | None
    approval_comment: str | None
    duplicate_of: str | None = None  # file name of the earlier upload of the same scan (never billed twice)
    unpriced: list[str] = field(default_factory=list)  # work centres with hours to bill but no rate

    @property
    def can_approve(self) -> bool:
        return (self.open == 0 and self.held == 0 and self.job_no is not None
                and self.duplicate_of is None and not self.unpriced)


def _states(db: Session, doc: Document, decisions: dict[tuple, Decision]) -> list[ExcState]:
    out = []
    for e in db.scalars(select(ReconException).where(ReconException.document_id == doc.id)
                        .order_by(ReconException.position)):
        d = decisions.get((doc.id, *key_of(e)))
        out.append(ExcState(e.code, e.severity, e.row, e.op_seq, e.field,
                            d.action if d else None, d.new_value if d else None, _utc(d.decided_at) if d else None,
                            d.reviewer if d else None))
    return out


def sheet_review(db: Session, doc: Document, view: JobDataView, rates: dict[str, float],
                 decisions: dict[tuple, Decision] | None = None) -> SheetReview:
    ensure_reconciled(db, doc)
    decisions = decisions if decisions is not None else latest_decisions(db, [doc.id])
    cells = list(db.scalars(select(SheetCell).where(SheetCell.document_id == doc.id)))
    record = build_sheet_record(doc, cells, view)
    sheet = sheet_from_record(record)
    sheet_no = "".join((sheet.job_no.text or "").split()).upper()
    finder = JobDataFinder(db, view.batch_id)
    wanted = doc.job_no_override or sheet_no
    job = finder(wanted) if wanted else None
    states = _states(db, doc, decisions)
    lines = billing_lines(sheet, job, states, rates, sheet_no, doc.job_no_override)

    open_ = sum(1 for s in states if s.open and s.severity != "INFO")
    held = sum(1 for s in states if s.action == "hold")
    approval = db.scalars(select(SheetApproval).where(SheetApproval.document_id == doc.id)
                          .order_by(SheetApproval.approved_at.desc()).limit(1)).first()
    times = [t for t in [_utc(doc.reconciled_at), *(s.decided_at for s in states)] if t]
    last_change = max(times) if times else None
    dup = _earlier_copy(db, doc)
    if dup is not None:  # the same scan uploaded again: bills nothing, so it can't be billed twice
        for ln in lines:
            ln.approved_hours, ln.amount, ln.status = 0.0, None, "HOLD"
            ln.codes = ["DUPLICATE_SHEET", *ln.codes]
    unpriced: list[str] = []
    if dup is None:
        for ln in lines:  # hours to bill but no rate card entry: would go out unpriced
            if ln.rate is None and ln.approved_hours > 0:
                unpriced.append(ln.work_center or f"OP {ln.op_seq}")
                if ln.status == "READY":
                    ln.status = "REVIEW"
                ln.codes = [*ln.codes, "NO_RATE"]
        unpriced = list(dict.fromkeys(unpriced))
    valid = approval is not None and (last_change is None or _utc(approval.approved_at) >= last_change) \
        and open_ == 0 and held == 0 and dup is None and not unpriced
    info = view.jobs.get(job.job_no) if job else None
    return SheetReview(doc.id, doc.filename, lines[0].job if lines else (sheet_no or "?"), job.job_no if job else None,
                       info.customer_id if info else None, open_, held, lines,
                       approval.reviewer if valid else None, _utc(approval.approved_at) if valid else None,
                       approval.comment if valid else None, dup.filename if dup else None, unpriced)


def _earlier_copy(db: Session, doc: Document) -> Document | None:
    """The first routing sheet with exactly the same bytes (the original), unless `doc` is it."""
    same = list(db.scalars(select(Document).where(Document.sha256 == doc.sha256, Document.document_type == doc.document_type)
                           .order_by(Document.created_at, Document.id)))
    return same[0] if same and same[0].id != doc.id else None


def approve_sheet(db: Session, doc: Document, *, reviewer: str, comment: str, reviewers: list[str]) -> SheetApproval:
    if reviewer not in reviewers:
        raise ReviewError(f"unknown reviewer {reviewer!r}")
    batch = current_batch(db)
    if batch is None:
        raise ReviewError("no job data imported yet")
    state = sheet_review(db, doc, load_view(db, batch), load_rates(db, batch.id))
    if not state.can_approve:
        why = (f"this is a duplicate of {state.duplicate_of}" if state.duplicate_of else
               f"{state.open} exception(s) still open" if state.open else
               f"{state.held} on hold" if state.held else
               f"no rate on the rate card for {', '.join(state.unpriced)}" if state.unpriced else
               "the job is not resolved")
        raise ReviewError(f"cannot approve yet: {why}")
    a = SheetApproval(document_id=doc.id, reviewer=reviewer, comment=(comment or "").strip(), batch_id=batch.id,
                      approved_at=datetime.now(timezone.utc))
    db.add(a)
    db.commit()
    return a
