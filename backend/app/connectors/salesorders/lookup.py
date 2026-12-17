"""Read side of the sales order snapshot: which batch is current, and the order lines per quote."""
from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import SalesOrderBatch, SoLine
from app.models.job_data import as_utc


def current_batch(db: Session) -> SalesOrderBatch | None:
    """The newest batch that has order lines."""
    return db.scalars(
        select(SalesOrderBatch).where(SalesOrderBatch.status == "ready").order_by(SalesOrderBatch.imported_at.desc()).limit(1)
    ).first()


@dataclass(frozen=True)
class OrderLine:
    line_no: int
    part_no: str
    qty: int
    unit_price: float
    requested_date: date | None
    terms: str | None


@dataclass
class SalesOrderView:
    """The current snapshot as the matching engine reads it."""

    batch_id: uuid.UUID
    imported_at: str
    quotes: dict[str, list[OrderLine]] = field(default_factory=dict)  # quote_id -> lines in line order


def load_view(db: Session, batch: SalesOrderBatch | None = None) -> SalesOrderView | None:
    batch = batch or current_batch(db)
    if batch is None:
        return None
    view = SalesOrderView(batch_id=batch.id, imported_at=as_utc(batch.imported_at).isoformat())
    rows = db.scalars(select(SoLine).where(SoLine.batch_id == batch.id).order_by(SoLine.quote_id, SoLine.line_no)).all()
    for r in rows:
        view.quotes.setdefault(r.quote_id, []).append(
            OrderLine(r.line_no, r.part_no, r.qty, r.unit_price, r.requested_date, r.terms))
    return view
