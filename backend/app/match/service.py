"""Run the matching engine for stored POs and keep the results.

A PO is matched when it finishes reading (if a sales order snapshot exists), and again lazily whenever it is
looked at after a newer snapshot became current, so every result names the snapshot it was compared with.
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone

from sqlalchemy import delete, select
from sqlalchemy.orm import Session, selectinload

from app.config import get_settings
from app.connectors.salesorders.lookup import current_batch, load_view
from app.match.engine import match_po
from app.match.model import RANK
from app.match.sources import order_lines, po_from_record
from app.models import Document, DocumentStatus, PoException, PoMatchRow
from app.po import PO_TYPE
from app.po.record import build_po_record

log = logging.getLogger(__name__)


def _earlier_copy(db: Session, doc: Document, po_id: str | None) -> Document | None:
    """An earlier PO with the same PO number that is not itself a duplicate."""
    if not po_id:
        return None
    rows = db.execute(
        select(Document, PoMatchRow).join(PoMatchRow, PoMatchRow.document_id == Document.id)
        .where(PoMatchRow.po_id == po_id, Document.id != doc.id, PoMatchRow.duplicate_of.is_(None))
        .order_by(Document.created_at)).all()
    for other, _m in rows:
        if (other.created_at, str(other.id)) < (doc.created_at, str(doc.id)):
            return other
    return None


def match_document(db: Session, doc: Document, batch=None, quote_override: str | None = None):
    """Compare one finished PO with the sales order. None when it cannot be done yet."""
    if doc.document_type != PO_TYPE or doc.status != DocumentStatus.completed:
        return None
    batch = batch or current_batch(db)
    if batch is None:
        return None
    view = load_view(db, batch)
    record = build_po_record(doc, doc.cells)
    po = po_from_record(record)
    po_id = po.po_no.value
    earlier = _earlier_copy(db, doc, po_id)
    m = match_po(po, order_lines(view.quotes), earlier.filename if earlier else None, quote_override or doc.quote_override)
    kept = m.findings
    if not get_settings().ambiguous_character_review_enabled:
        kept = [f for f in kept if f.code != "AMBIGUOUS_CHARACTER"]
    findings = sorted(kept, key=lambda f: (f.row is not None, f.row or 0, -RANK[f.severity], f.code))

    db.execute(delete(PoException).where(PoException.document_id == doc.id))
    db.execute(delete(PoMatchRow).where(PoMatchRow.document_id == doc.id))
    db.flush()
    db.add(PoMatchRow(
        document_id=doc.id, batch_id=batch.id, po_id=po_id, quote_id=m.quote_id, terms=po.terms.value, blocked=m.blocked,
        duplicate_of=earlier.id if earlier else None, matched_at=datetime.now(timezone.utc),
        lines=[{"row": l.row, "so_line": l.so_line, "part_no": l.part_no, "results": l.results, "flags": l.flags,
                "qty": l.qty, "unit_price": l.unit_price, "requested_date": l.requested_date} for l in m.lines]))
    rows = [PoException(document_id=doc.id, batch_id=batch.id, position=i, code=f.code, severity=f.severity,
                        po_id=po_id, row=f.row, so_line=f.so_line, field=f.field, po_value=f.po_value or "",
                        so_value=f.so_value or "", message=f.message, suggested_value=f.suggested_value)
            for i, f in enumerate(findings)]
    db.add_all(rows)
    db.commit()
    return m


def _pos(db: Session):
    return db.scalars(select(Document).where(Document.document_type == PO_TYPE,
                                             Document.status == DocumentStatus.completed.value)
                      .options(selectinload(Document.cells)).order_by(Document.created_at, Document.id)).all()


def match_all(db: Session) -> dict:
    batch = current_batch(db)
    if batch is None:
        return {"batch_id": None, "documents": 0, "exceptions": 0}
    docs = _pos(db)
    for doc in docs:  # oldest first, so a later copy of a PO number is the duplicate
        match_document(db, doc, batch)
    n = len(db.scalars(select(PoException.id)).all())
    return {"batch_id": batch.id, "documents": len(docs), "exceptions": n}


def ensure_all_matched(db: Session) -> None:
    """Match again every PO that was never matched or was matched with an older snapshot."""
    batch = current_batch(db)
    if batch is None:
        return
    have = {r.document_id: r.batch_id for r in db.scalars(select(PoMatchRow))}
    stale = [d for d in _pos(db) if have.get(d.id) != batch.id]
    for doc in stale:
        match_document(db, doc, batch)
