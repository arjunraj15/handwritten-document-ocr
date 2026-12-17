"""Per-sheet records of extracted routing-sheet data, as JSON or CSV.

Registered before the documents router so `/documents/records.csv` is not taken for a
document id.
"""
import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import Response
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.db import get_db
from app.models import Document, DocumentStatus
from app.connectors.jobdata.lookup import load_view
from app.routing.record import build_sheet_record, records_to_csv

router = APIRouter(prefix="/documents", tags=["exports"])

ROUTING = "routing_sheet"
MAX_EXPORT = 500


def _csv_response(text: str, filename: str) -> Response:
    # The BOM makes Excel read the file as UTF-8 (names, notes) instead of the local code page.
    return Response("﻿" + text, media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="{filename}"'})


def _load(db: Session, doc_id: uuid.UUID) -> Document:
    doc = db.scalars(select(Document).where(Document.id == doc_id).options(selectinload(Document.cells))).first()
    if doc is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "document not found")
    if doc.status != DocumentStatus.completed:
        raise HTTPException(status.HTTP_409_CONFLICT, "document has not finished processing")
    if doc.document_type != ROUTING:
        raise HTTPException(status.HTTP_409_CONFLICT, "document is not a routing sheet")
    return doc


@router.get("/records.csv")
def export_records_csv(
    ids: list[uuid.UUID] | None = Query(None, description="documents to export; default: every finished routing sheet"),
    db: Session = Depends(get_db),
):
    """All (or the chosen) routing sheets in one CSV, one line per operation row."""
    q = (select(Document)
         .where(Document.document_type == ROUTING, Document.status == DocumentStatus.completed.value)
         .options(selectinload(Document.cells))
         .order_by(Document.created_at))
    if ids:
        q = q.where(Document.id.in_(ids))
    docs = db.scalars(q.limit(MAX_EXPORT)).all()
    view = load_view(db)
    return _csv_response(records_to_csv(build_sheet_record(d, d.cells, view) for d in docs), "routing_records.csv")


@router.get("/{doc_id}/record")
def get_record(doc_id: uuid.UUID, db: Session = Depends(get_db)) -> dict:
    """One routing sheet as a clean record: typed values, each linked to its cell on the scan,
    checked against the current job data snapshot when one has been imported."""
    doc = _load(db, doc_id)
    return build_sheet_record(doc, doc.cells, load_view(db))


@router.get("/{doc_id}/record.csv")
def get_record_csv(doc_id: uuid.UUID, db: Session = Depends(get_db)):
    doc = _load(db, doc_id)
    record = build_sheet_record(doc, doc.cells, load_view(db))
    job = record["job"]["job_no"]["value"] or doc.filename.rsplit(".", 1)[0]
    return _csv_response(records_to_csv([record]), f"routing_{job}.csv")
