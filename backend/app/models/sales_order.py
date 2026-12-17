"""Sales order CSV snapshots (POC 2): what the business system says each quote's order contains.

Same idea as the job data batches: every import is a batch, rows are never edited, and a
match result can name the exact snapshot it was compared with.
"""
import uuid
from datetime import date, datetime

from sqlalchemy import Date, DateTime, Float, ForeignKey, Index, Integer, String, Text, Uuid
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base
from app.models.document import JsonType, _utcnow


class SalesOrderBatch(Base):
    __tablename__ = "sales_order_batches"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    imported_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, index=True)
    status: Mapped[str] = mapped_column(String(20))  # ready | incomplete (no usable lines)
    files: Mapped[list] = mapped_column(JsonType, default=list)  # [{name, rows, skipped}]
    counts: Mapped[dict] = mapped_column(JsonType, default=dict)  # {lines, quotes}
    issues: Mapped[list] = mapped_column(JsonType, default=list)  # [{file, line, column, message}]
    note: Mapped[str | None] = mapped_column(Text)


class SoLine(Base):
    __tablename__ = "so_lines"
    __table_args__ = (Index("ix_so_lines_batch_quote", "batch_id", "quote_id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    batch_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("sales_order_batches.id", ondelete="CASCADE"), index=True)
    quote_id: Mapped[str] = mapped_column(String(30))
    line_no: Mapped[int] = mapped_column(Integer)
    part_no: Mapped[str] = mapped_column(String(60))
    qty: Mapped[int] = mapped_column(Integer)
    unit_price: Mapped[float] = mapped_column(Float)
    requested_date: Mapped[date | None] = mapped_column(Date)
    terms: Mapped[str | None] = mapped_column(String(40))
