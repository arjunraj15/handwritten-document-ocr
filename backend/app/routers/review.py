"""Phase 5: review queue, named decisions, sheet approval and the billing summary."""
import csv
import io
import uuid
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import Settings, get_settings
from app.db import get_db
from app.models import Document, DocumentStatus, JdCustomer, ReconException
from app.models.job_data import as_utc
from app.connectors.jobdata.lookup import current_batch, load_rates, load_view
from app.reconcile.model import SEVERITY_ORDER
from app.reconcile.review import (
    ReviewError,
    approve_sheet,
    decide,
    history,
    key_of,
    latest_decisions,
    sheet_review,
)
from app.reconcile.service import ensure_all_reconciled

router = APIRouter(tags=["review"])
ROUTING = "routing_sheet"


class DecisionIn(BaseModel):
    reviewer: str = Field(..., max_length=80)
    action: str = Field(..., pattern="^(accept_sheet|accept_job_data|correct|hold|reopen)$")
    value: str | None = Field(None, max_length=80)
    comment: str = Field(..., max_length=1000)


class ApprovalIn(BaseModel):
    reviewer: str = Field(..., max_length=80)
    comment: str = Field("", max_length=1000)


class DecisionOut(BaseModel):
    id: uuid.UUID
    action: str
    old_value: str
    new_value: str | None
    reviewer: str
    comment: str
    decided_at: datetime


class QueueItem(BaseModel):
    id: uuid.UUID
    document_id: uuid.UUID
    file: str
    job_no: str | None
    priority_customer: bool
    code: str
    severity: str
    row: int | None
    op_seq: int | None
    field: str
    sheet_value: str
    job_data_value: str
    suggested_value: str | None
    message: str
    cell_ids: list[str]
    state: str  # open | accepted | corrected | held
    decision: DecisionOut | None


class LineOut(BaseModel):
    document_id: uuid.UUID
    file: str
    job: str
    op_seq: int
    work_center: str
    sheet_hours: float
    job_data_hours: float | None
    approved_hours: float
    rate: float | None
    amount: float | None
    status: str
    exception_codes: list[str]
    sheet_approved_by: str | None
    billable: bool  # READY and the sheet approved by a named reviewer


class SheetOut(BaseModel):
    document_id: uuid.UUID
    file: str
    job: str
    open: int
    held: int
    can_approve: bool
    approved_by: str | None
    approved_at: datetime | None
    approval_comment: str | None
    duplicate_of: str | None = None
    unpriced: list[str] = []
    lines: list[LineOut]


def _decision_out(d) -> DecisionOut | None:
    if d is None:
        return None
    return DecisionOut(id=d.id, action=d.action, old_value=d.old_value, new_value=d.new_value, reviewer=d.reviewer,
                       comment=d.comment, decided_at=as_utc(d.decided_at))


def _state(d) -> str:
    if d is None or d.action == "reopen":
        return "open"
    return {"hold": "held", "correct": "corrected"}.get(d.action, "accepted")


def _context(db: Session):
    batch = current_batch(db)
    if batch is None:
        raise HTTPException(status.HTTP_409_CONFLICT, "no job data imported yet")
    return batch, load_view(db, batch), load_rates(db, batch.id)


def _priority(db: Session, batch_id) -> dict[str, bool]:
    customers = {c.customer_id: bool(c.priority_customer)
                 for c in db.scalars(select(JdCustomer).where(JdCustomer.batch_id == batch_id))}
    return customers


@router.get("/reviewers")
def list_reviewers(settings: Settings = Depends(get_settings)) -> list[str]:
    """Who can decide (a named list until SSO is agreed in Phase 0)."""
    return settings.reviewers


@router.get("/review/queue", response_model=list[QueueItem])
def review_queue(
    state: str = Query("open", pattern="^(open|decided|all)$"),
    severity: str | None = Query(None, pattern="(?i)^(error|warn|info)$"),
    code: str | None = Query(None, max_length=40),
    job_no: str | None = Query(None, max_length=20),
    db: Session = Depends(get_db),
):
    """Exceptions to decide: errors first, then priority customers, then by job and row."""
    ensure_all_reconciled(db)
    batch, view, _ = _context(db)
    prio = _priority(db, batch.id)
    rows = db.execute(select(ReconException, Document.filename).join(Document, Document.id == ReconException.document_id)
                      .where(ReconException.batch_id == batch.id)).all()
    decisions = latest_decisions(db, list({e.document_id for e, _ in rows}))
    items = []
    for e, file in rows:
        d = decisions.get((e.document_id, *key_of(e)))
        st = _state(d)
        if state == "open" and st != "open" or state == "decided" and st == "open":
            continue
        if severity and e.severity != severity.upper() or code and e.code != code.upper():
            continue
        if job_no and (e.job_no or "") != job_no.strip().upper():
            continue
        job = view.jobs.get(e.job_no or "")
        items.append(QueueItem(
            id=e.id, document_id=e.document_id, file=file, job_no=e.job_no,
            priority_customer=bool(job and prio.get(job.customer_id or "")), code=e.code, severity=e.severity,
            row=e.row, op_seq=e.op_seq, field=e.field, sheet_value=e.sheet_value, job_data_value=e.job_data_value,
            suggested_value=e.suggested_value, message=e.message, cell_ids=e.cell_ids, state=st,
            decision=_decision_out(d)))
    items.sort(key=lambda i: (i.state != "open", SEVERITY_ORDER[i.severity], not i.priority_customer,
                              i.job_no or "", i.file, i.row or 0))
    return items


@router.post("/exceptions/{exc_id}/decision", response_model=DecisionOut, status_code=status.HTTP_201_CREATED)
def post_decision(exc_id: uuid.UUID, body: DecisionIn, db: Session = Depends(get_db),
                  settings: Settings = Depends(get_settings)):
    exc = db.get(ReconException, exc_id)
    if exc is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "exception not found (the sheet may have been re-checked)")
    try:
        d = decide(db, exc, reviewer=body.reviewer, action=body.action, value=body.value, comment=body.comment,
                   reviewers=settings.reviewers)
    except ReviewError as err:
        raise HTTPException(422, str(err)) from None
    return _decision_out(d)


@router.get("/exceptions/{exc_id}/history", response_model=list[DecisionOut])
def decision_history(exc_id: uuid.UUID, db: Session = Depends(get_db)):
    exc = db.get(ReconException, exc_id)
    if exc is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "exception not found")
    return [_decision_out(d) for d in history(db, exc)]


def _sheet_out(s, approved_lines=True) -> SheetOut:
    return SheetOut(
        document_id=s.document_id, file=s.file, job=s.job, open=s.open, held=s.held, can_approve=s.can_approve,
        approved_by=s.approved_by, approved_at=s.approved_at, approval_comment=s.approval_comment,
        duplicate_of=s.duplicate_of, unpriced=s.unpriced,
        lines=[LineOut(document_id=s.document_id, file=s.file, job=ln.job, op_seq=ln.op_seq,
                       work_center=ln.work_center, sheet_hours=ln.sheet_hours, job_data_hours=ln.job_data_hours,
                       approved_hours=ln.approved_hours, rate=ln.rate, amount=ln.amount, status=ln.status,
                       exception_codes=ln.codes, sheet_approved_by=s.approved_by,
                       billable=ln.status == "READY" and s.approved_by is not None) for ln in s.lines])


def _doc(db: Session, doc_id: uuid.UUID) -> Document:
    doc = db.get(Document, doc_id)
    if doc is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "document not found")
    if doc.document_type != ROUTING or doc.status != DocumentStatus.completed:
        raise HTTPException(status.HTTP_409_CONFLICT, "not a finished routing sheet")
    return doc


@router.get("/documents/{doc_id}/review", response_model=SheetOut)
def get_sheet_review(doc_id: uuid.UUID, db: Session = Depends(get_db)):
    doc = _doc(db, doc_id)
    _, view, rates = _context(db)
    return _sheet_out(sheet_review(db, doc, view, rates))


@router.post("/documents/{doc_id}/approve", response_model=SheetOut, status_code=status.HTTP_201_CREATED)
def post_approval(doc_id: uuid.UUID, body: ApprovalIn, db: Session = Depends(get_db),
                  settings: Settings = Depends(get_settings)):
    """A named reviewer releases the sheet to billing (only when nothing is open or held)."""
    doc = _doc(db, doc_id)
    try:
        approve_sheet(db, doc, reviewer=body.reviewer, comment=body.comment, reviewers=settings.reviewers)
    except ReviewError as err:
        raise HTTPException(409, str(err)) from None
    _, view, rates = _context(db)
    return _sheet_out(sheet_review(db, doc, view, rates))


def _all_sheets(db: Session) -> list[SheetOut]:
    ensure_all_reconciled(db)
    batch, view, rates = _context(db)
    docs = db.scalars(select(Document).where(Document.document_type == ROUTING,
                                             Document.status == DocumentStatus.completed.value)
                      .order_by(Document.created_at)).all()
    decisions = latest_decisions(db, [d.id for d in docs])
    return [_sheet_out(sheet_review(db, d, view, rates, decisions)) for d in docs]


@router.get("/billing", response_model=list[SheetOut])
def billing_summary(db: Session = Depends(get_db)):
    """Billing summary per sheet, one line per job + operation."""
    return _all_sheets(db)


BILLING_COLUMNS = ["job_no", "op_seq", "work_center", "sheet_hours", "job_data_hours", "approved_hours",
                   "rate_per_hour", "amount_usd", "status", "exception_codes", "sheet_approved_by", "billable", "file",
                   "document_id"]


def _billing_rows(sheets: list[SheetOut]) -> list[list]:
    rows = []
    for s in sheets:
        for ln in s.lines:
            rows.append([ln.job, ln.op_seq, ln.work_center, ln.sheet_hours, ln.job_data_hours, ln.approved_hours,
                         ln.rate, ln.amount, ln.status, "; ".join(ln.exception_codes), ln.sheet_approved_by or "",
                         "yes" if ln.billable else "no", ln.file, str(ln.document_id)])
    return rows


def _csv(header: list[str], rows: list[list], filename: str) -> Response:
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\r\n")
    w.writerow(header)
    for r in rows:
        w.writerow(["" if v is None else f"{v:.2f}" if h == "amount_usd" else v for h, v in zip(header, r)])
    return Response("﻿" + buf.getvalue(), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="{filename}"'})


def _xlsx(sheets: dict[str, tuple[list[str], list[list]]], filename: str) -> Response:
    from openpyxl import Workbook
    from openpyxl.styles import Font

    wb = Workbook()
    wb.remove(wb.active)
    for title, (header, rows) in sheets.items():
        ws = wb.create_sheet(title)
        ws.append(header)
        for c in ws[1]:
            c.font = Font(bold=True)
        for r in rows:
            ws.append(list(r))
        ws.freeze_panes = "A2"
        for col in ws.columns:
            width = max(len(str(c.value or "")) for c in col)
            ws.column_dimensions[col[0].column_letter].width = min(max(10, width + 2), 60)
    buf = io.BytesIO()
    wb.save(buf)
    return Response(buf.getvalue(), media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f'attachment; filename="{filename}"'})


@router.get("/billing.csv")
def billing_csv(db: Session = Depends(get_db)):
    return _csv(BILLING_COLUMNS, _billing_rows(_all_sheets(db)), "billing_summary.csv")


EXCEPTION_COLUMNS = ["file", "job_no", "row", "op_seq", "field", "sheet_value", "job_data_value", "exception_type",
                     "severity", "message", "state", "decision", "approved_value", "reviewer", "decided_at", "comment",
                     "document_id"]


def _exception_rows(db: Session) -> list[list]:
    items = review_queue(state="all", severity=None, code=None, job_no=None, db=db)
    rows = []
    for i in items:
        d = i.decision
        rows.append([i.file, i.job_no or "", i.row or "", i.op_seq or "", i.field, i.sheet_value, i.job_data_value,
                     i.code, i.severity, i.message, i.state, d.action if d else "", (d.new_value or "") if d else "",
                     d.reviewer if d else "", d.decided_at.isoformat() if d else "", d.comment if d else "",
                     str(i.document_id)])
    return rows


@router.get("/review/report.xlsx")
def review_report_xlsx(db: Session = Depends(get_db)):
    """Exception report (with decisions) and billing summary in one Excel workbook."""
    return _xlsx({"Exceptions": (EXCEPTION_COLUMNS, _exception_rows(db)),
                  "Billing": (BILLING_COLUMNS, _billing_rows(_all_sheets(db)))}, "billing_reconciliation.xlsx")


@router.get("/review/exceptions.csv")
def review_exceptions_csv(db: Session = Depends(get_db)):
    """Exception report with each decision (who, when, what, why)."""
    return _csv(EXCEPTION_COLUMNS, _exception_rows(db), "exception_report_with_decisions.csv")
