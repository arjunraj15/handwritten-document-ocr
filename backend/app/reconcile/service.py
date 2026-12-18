"""Run the rules engine for stored documents and keep the results in `exceptions`.

A sheet is reconciled when it finishes processing (if job data exists), and again lazily
whenever it is looked at after a newer job data snapshot became current, so results always
name the snapshot they were compared with.
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone

from sqlalchemy import delete, select
from sqlalchemy.orm import Session, selectinload

from app.config import get_settings
from app.models import Document, DocumentStatus, JobDataBatch, ReconException
from app.models.document import SheetCell
from app.connectors.jobdata.lookup import current_batch, load_view
from app.reconcile.engine import reconcile
from app.reconcile.model import SEVERITY_ORDER
from app.reconcile.sources import JobDataFinder, sheet_from_record
from app.routing.record import build_sheet_record

log = logging.getLogger(__name__)
ROUTING = "routing_sheet"


def _cells(db: Session, doc: Document) -> list[SheetCell]:
    return list(db.scalars(select(SheetCell).where(SheetCell.document_id == doc.id)))


def reconcile_document(db: Session, doc: Document, batch: JobDataBatch | None = None) -> list[ReconException] | None:
    """Compare one finished routing sheet with the job data. None when there is nothing to
    compare (not a finished routing sheet, or no job data imported yet)."""
    if doc.document_type != ROUTING or doc.status != DocumentStatus.completed:
        return None
    batch = batch or current_batch(db)
    if batch is None:
        return None
    view = load_view(db, batch)
    record = build_sheet_record(doc, _cells(db, doc), view)
    findings = reconcile(sheet_from_record(record), JobDataFinder(db, batch.id), view.suggest, doc.job_no_override)
    if not get_settings().ambiguous_character_review_enabled:
        findings = [f for f in findings if f.code != "AMBIGUOUS_CHARACTER"]
    findings.sort(key=lambda f: (f.row is not None, f.row or 0, SEVERITY_ORDER[f.severity], f.code))

    db.execute(delete(ReconException).where(ReconException.document_id == doc.id))
    rows = [
        ReconException(
            document_id=doc.id, batch_id=batch.id, position=i, code=f.code, severity=f.severity, job_no=f.job_no,
            row=f.row, op_seq=f.op_seq, field=f.field, sheet_value=f.sheet_value or "",
            job_data_value=f.job_data_value or "", message=f.message, suggested_value=f.suggested_value,
            cell_ids=f.cell_ids,
        )
        for i, f in enumerate(findings)
    ]
    db.add_all(rows)
    doc.reconciled_batch_id, doc.reconciled_at, doc.exception_count = batch.id, datetime.now(timezone.utc), len(rows)
    db.commit()
    return rows


def ensure_reconciled(db: Session, doc: Document) -> None:
    """Reconcile again if the sheet was never compared, or compared with an older snapshot."""
    batch = current_batch(db)
    if batch is not None and doc.reconciled_batch_id != batch.id:
        reconcile_document(db, doc, batch)


def reconcile_all(db: Session) -> dict:
    batch = current_batch(db)
    if batch is None:
        return {"batch_id": None, "documents": 0, "exceptions": 0}
    docs = db.scalars(select(Document).where(Document.document_type == ROUTING,
                                             Document.status == DocumentStatus.completed.value)).all()
    total = 0
    for doc in docs:
        total += len(reconcile_document(db, doc, batch) or [])
    return {"batch_id": batch.id, "documents": len(docs), "exceptions": total}


def ensure_all_reconciled(db: Session) -> None:
    batch = current_batch(db)
    if batch is None:
        return
    stale = db.scalars(select(Document).where(
        Document.document_type == ROUTING, Document.status == DocumentStatus.completed.value,
        (Document.reconciled_batch_id.is_(None)) | (Document.reconciled_batch_id != batch.id),
    )).all()
    for doc in stale:
        reconcile_document(db, doc, batch)
