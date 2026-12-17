"""POC 2: match results, reviewer decisions and approvals for purchase orders."""
import uuid
from datetime import datetime

from sqlalchemy import Boolean, DateTime, ForeignKey, Index, Integer, String, Text, Uuid
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base
from app.models.document import JsonType, _utcnow


class PoMatchRow(Base):
    """The newest comparison of one PO with the sales order: which quote, and each line's result."""

    __tablename__ = "po_matches"

    document_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"), primary_key=True)
    batch_id: Mapped[uuid.UUID] = mapped_column(Uuid)  # sales order snapshot compared with
    po_id: Mapped[str | None] = mapped_column(String(40), index=True)
    quote_id: Mapped[str | None] = mapped_column(String(30))
    terms: Mapped[str | None] = mapped_column(String(40))  # as read from the PO
    blocked: Mapped[bool] = mapped_column(Boolean, default=False)
    duplicate_of: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    lines: Mapped[list] = mapped_column(JsonType, default=list)
    matched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


class PoException(Base):
    __tablename__ = "po_exceptions"
    __table_args__ = (Index("ix_po_exceptions_document", "document_id"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    document_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"))
    batch_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    position: Mapped[int] = mapped_column(Integer)
    code: Mapped[str] = mapped_column(String(40))
    severity: Mapped[str] = mapped_column(String(10))
    po_id: Mapped[str | None] = mapped_column(String(40))
    row: Mapped[int | None] = mapped_column(Integer)  # PO line
    so_line: Mapped[int | None] = mapped_column(Integer)
    field: Mapped[str] = mapped_column(String(40))
    po_value: Mapped[str] = mapped_column(Text, default="")
    so_value: Mapped[str] = mapped_column(Text, default="")
    message: Mapped[str] = mapped_column(Text, default="")
    suggested_value: Mapped[str | None] = mapped_column(String(80))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


class PoDecision(Base):
    """Append-only. Keyed by (document, code, row, field), not by exception id: exceptions are recomputed."""

    __tablename__ = "po_decisions"
    __table_args__ = (Index("ix_po_decisions_document", "document_id"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    document_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"))
    code: Mapped[str] = mapped_column(String(40))
    row: Mapped[int | None] = mapped_column(Integer)
    field: Mapped[str] = mapped_column(String(40))
    action: Mapped[str] = mapped_column(String(20))  # use_po | keep_order | enter | reject_line | hold | accept_sheet | reopen
    old_value: Mapped[str] = mapped_column(Text, default="")
    new_value: Mapped[str | None] = mapped_column(Text)
    reviewer: Mapped[str] = mapped_column(String(80))
    comment: Mapped[str] = mapped_column(Text)
    batch_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    decided_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


class PoApproval(Base):
    __tablename__ = "po_approvals"
    __table_args__ = (Index("ix_po_approvals_document", "document_id"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    document_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"))
    reviewer: Mapped[str] = mapped_column(String(80))
    comment: Mapped[str] = mapped_column(Text, default="")
    batch_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    approved_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
