"""POC 2: the result of comparing each purchase order with the sales order."""
import csv
import io
import uuid

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.connectors.salesorders.lookup import current_batch, load_view
from app.db import get_db
from app.match.service import ensure_all_matched, match_all, match_document
from app.models import Document, DocumentStatus, PoException, PoMatchRow
from app.po import PO_TYPE

router = APIRouter(tags=["po matching"])


def exception_out(e: PoException) -> dict:
    return {"id": str(e.id), "document_id": str(e.document_id), "po_id": e.po_id, "code": e.code, "severity": e.severity,
            "row": e.row, "so_line": e.so_line, "field": e.field, "po_value": e.po_value, "so_value": e.so_value,
            "message": e.message, "suggested_value": e.suggested_value}


def _doc(db: Session, doc_id: uuid.UUID) -> Document:
    doc = db.get(Document, doc_id)
    if doc is None or doc.document_type != PO_TYPE:
        raise HTTPException(404, "purchase order not found")
    return doc


@router.get("/purchase-orders/{doc_id}/matches")
def get_matches(doc_id: uuid.UUID, db: Session = Depends(get_db)) -> dict:
    """The PO's lines next to the order lines they were matched to, and every finding."""
    doc = _doc(db, doc_id)
    if doc.status != DocumentStatus.completed:
        raise HTTPException(409, f"purchase order is {doc.status}")
    batch = current_batch(db)
    m = db.get(PoMatchRow, doc.id)
    if batch is not None and (m is None or m.batch_id != batch.id):
        match_document(db, doc, batch)
        m = db.get(PoMatchRow, doc.id)
    if m is None:
        return {"matched": False, "reason": "no sales order data imported", "lines": [], "exceptions": []}
    view = load_view(db, batch) if batch else None
    order = [{"line_no": l.line_no, "part_no": l.part_no, "qty": l.qty, "unit_price": l.unit_price,
              "requested_date": l.requested_date.isoformat() if l.requested_date else None, "terms": l.terms}
             for l in (view.quotes.get(m.quote_id, []) if view and m.quote_id else [])]
    excs = db.scalars(select(PoException).where(PoException.document_id == doc.id).order_by(PoException.position)).all()
    return {"matched": True, "batch_id": str(m.batch_id), "po_id": m.po_id, "quote_id": m.quote_id, "blocked": m.blocked,
            "duplicate_of": str(m.duplicate_of) if m.duplicate_of else None, "lines": m.lines, "order_lines": order,
            "exceptions": [exception_out(e) for e in excs]}


@router.get("/po-exceptions")
def list_exceptions(severity: str | None = None, code: str | None = None, po_id: str | None = None,
                    db: Session = Depends(get_db)) -> list[dict]:
    ensure_all_matched(db)
    q = select(PoException).order_by(PoException.po_id, PoException.document_id, PoException.position)
    if severity:
        q = q.where(PoException.severity == severity.upper())
    if code:
        q = q.where(PoException.code == code.upper())
    if po_id:
        q = q.where(PoException.po_id == po_id)
    return [exception_out(e) for e in db.scalars(q)]


@router.get("/po-exceptions.csv")
def exceptions_csv(db: Session = Depends(get_db)) -> Response:
    ensure_all_matched(db)
    names = {d.id: d.filename for d in db.scalars(select(Document).where(Document.document_type == PO_TYPE))}
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["file", "po_id", "po_line", "so_line", "field", "po_value", "so_value", "exception_type", "severity"])
    for e in db.scalars(select(PoException).order_by(PoException.po_id, PoException.document_id, PoException.position)):
        w.writerow([names.get(e.document_id, ""), e.po_id or "", e.row or "", e.so_line or "", e.field, e.po_value, e.so_value, e.code, e.severity])
    return Response("﻿" + buf.getvalue(), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": 'attachment; filename="po_exceptions.csv"'})


@router.post("/matching/run")
def run_matching(db: Session = Depends(get_db)) -> dict:
    """Compare every read PO with the current sales order snapshot again."""
    return match_all(db)
