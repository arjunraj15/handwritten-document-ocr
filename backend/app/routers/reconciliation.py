"""Phase 4: exceptions from comparing routing sheets with the job data."""
import csv
import io
import uuid
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import get_db
from app.models import Document, ReconException
from app.models.job_data import as_utc
from app.connectors.jobdata.lookup import current_batch
from app.reconcile.model import SEVERITY_ORDER
from app.reconcile.review import key_of, latest_decisions
from app.reconcile.service import ensure_all_reconciled, ensure_reconciled, reconcile_all

router = APIRouter(tags=["reconciliation"])


class ExceptionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    document_id: uuid.UUID
    batch_id: uuid.UUID
    code: str
    severity: str
    job_no: str | None
    row: int | None
    op_seq: int | None
    field: str
    sheet_value: str
    job_data_value: str
    message: str
    suggested_value: str | None
    cell_ids: list[str]
    status: str  # open | accepted | corrected | held (the reviewer's decision in force)
    decided_by: str | None = None


class ReportItem(ExceptionOut):
    file: str


class DocumentExceptions(BaseModel):
    document_id: uuid.UUID
    reconciled: bool
    reason: str | None  # why not reconciled
    batch_id: uuid.UUID | None
    reconciled_at: datetime | None
    counts: dict[str, int]
    items: list[ExceptionOut]


def _counts(items) -> dict[str, int]:
    out = {"ERROR": 0, "WARN": 0, "INFO": 0}
    for e in items:
        out[e.severity] = out.get(e.severity, 0) + 1
    return out


@router.get("/documents/{doc_id}/exceptions", response_model=DocumentExceptions)
def document_exceptions(doc_id: uuid.UUID, db: Session = Depends(get_db)):
    """The sheet's exceptions against the current job data (re-checked if that data changed)."""
    doc = db.get(Document, doc_id)
    if doc is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "document not found")
    reason = None
    if doc.document_type != "routing_sheet":
        reason = "not a routing sheet"
    elif doc.status != "completed":
        reason = "still being processed"
    elif current_batch(db) is None:
        reason = "no job data imported yet"
    else:
        ensure_reconciled(db, doc)
    items = db.scalars(select(ReconException).where(ReconException.document_id == doc.id)
                       .order_by(ReconException.position)).all() if reason is None else []
    decisions = latest_decisions(db, [doc.id])
    outs = []
    for e in items:
        d = decisions.get((doc.id, *key_of(e)))
        o = ExceptionOut.model_validate(e)
        if d is not None and d.action != "reopen":
            o.status = {"hold": "held", "correct": "corrected"}.get(d.action, "accepted")
            o.decided_by = d.reviewer
        outs.append(o)
    return DocumentExceptions(
        document_id=doc.id, reconciled=reason is None, reason=reason, batch_id=doc.reconciled_batch_id,
        reconciled_at=as_utc(doc.reconciled_at) if doc.reconciled_at else None, counts=_counts(items),
        items=outs,
    )


def _report(db: Session, severity: str | None, code: str | None, job_no: str | None) -> list[ReportItem]:
    ensure_all_reconciled(db)
    batch = current_batch(db)
    if batch is None:
        return []
    q = (select(ReconException, Document.filename).join(Document, Document.id == ReconException.document_id)
         .where(ReconException.batch_id == batch.id))
    if severity:
        q = q.where(ReconException.severity == severity.upper())
    if code:
        q = q.where(ReconException.code == code.upper())
    if job_no:
        q = q.where(ReconException.job_no == job_no.strip().upper())
    rows = db.execute(q).all()
    rows.sort(key=lambda r: (r[1], r[0].position))
    return [ReportItem(**ExceptionOut.model_validate(e).model_dump(), file=name) for e, name in rows]


@router.get("/exceptions", response_model=list[ReportItem])
def list_exceptions(
    severity: str | None = Query(None, pattern="(?i)^(error|warn|info)$"),
    code: str | None = Query(None, max_length=40),
    job_no: str | None = Query(None, max_length=20),
    db: Session = Depends(get_db),
):
    """The exception report: every finished routing sheet against the current job data."""
    return _report(db, severity, code, job_no)


REPORT_COLUMNS = ["exception_id", "file", "job_no", "row", "op_seq", "field", "sheet_value", "job_data_value",
                  "exception_type", "severity", "message", "suggested_value", "status", "document_id"]


@router.get("/exceptions.csv")
def exceptions_csv(db: Session = Depends(get_db)):
    """The exception report as CSV, same columns as the answer key plus links back."""
    items = _report(db, None, None, None)
    items.sort(key=lambda e: (e.file, e.row is not None, e.row or 0, SEVERITY_ORDER[e.severity]))
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\r\n")
    w.writerow(REPORT_COLUMNS)
    for i, e in enumerate(items, 1):
        w.writerow([f"A-{i:03d}", e.file, e.job_no or "", e.row or "", e.op_seq or "", e.field, e.sheet_value,
                    e.job_data_value, e.code, e.severity, e.message, e.suggested_value or "", e.status, e.document_id])
    return Response("﻿" + buf.getvalue(), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": 'attachment; filename="exception_report.csv"'})


@router.post("/reconciliation/run")
def run_reconciliation(db: Session = Depends(get_db)) -> dict:
    """Compare every finished routing sheet with the current job data again."""
    return reconcile_all(db)
