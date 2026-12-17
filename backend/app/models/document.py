import enum
import uuid
from datetime import datetime, timezone

from sqlalchemy import JSON, Boolean, DateTime, Float, ForeignKey, Index, Integer, String, Text, Uuid
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base

JsonType = JSON().with_variant(JSONB(), "postgresql")


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class DocumentStatus(str, enum.Enum):
    pending = "pending"
    processing = "processing"
    completed = "completed"
    failed = "failed"


class Document(Base):
    __tablename__ = "documents"
    __table_args__ = (Index("ix_documents_status_created", "status", "created_at"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    filename: Mapped[str] = mapped_column(String(255))
    content_type: Mapped[str] = mapped_column(String(100))
    storage_path: Mapped[str] = mapped_column(String(500))
    sha256: Mapped[str] = mapped_column(String(64), index=True)
    size_bytes: Mapped[int] = mapped_column(Integer)
    width: Mapped[int | None] = mapped_column(Integer)
    height: Mapped[int | None] = mapped_column(Integer)

    status: Mapped[DocumentStatus] = mapped_column(
        String(20), default=DocumentStatus.pending, nullable=False
    )
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    error: Mapped[str | None] = mapped_column(Text)
    locked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    line_count: Mapped[int] = mapped_column(Integer, default=0)
    review_count: Mapped[int] = mapped_column(Integer, default=0)
    writer_count: Mapped[int] = mapped_column(Integer, default=0)
    processing_ms: Mapped[int | None] = mapped_column(Integer)

    # Which extraction workflow reads this document: "ocr" (PaddleOCR) or "vlm" (local VLM).
    engine: Mapped[str] = mapped_column(String(10), default="ocr", nullable=False)
    vlm_model: Mapped[str | None] = mapped_column(String(80))  # which VLM, when engine == "vlm"
    # Set when the page is a known form (e.g. "routing_sheet"); null for free-form documents.
    document_type: Mapped[str | None] = mapped_column(String(40))
    # Form extraction summary: form id, table_rows, rotation_deg, warnings.
    extraction: Mapped[dict | None] = mapped_column(JsonType)

    # Phase 4: the job data snapshot this sheet was last reconciled against
    reconciled_batch_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    reconciled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    exception_count: Mapped[int | None] = mapped_column(Integer)
    # Phase 5: the job a reviewer says this sheet belongs to (sheet number not in the job data)
    job_no_override: Mapped[str | None] = mapped_column(String(20))
    quote_override: Mapped[str | None] = mapped_column(String(30))  # POC 2: quote a reviewer chose for a PO
    source: Mapped[str] = mapped_column(String(20), default="upload")  # upload | inbox

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, onupdate=_utcnow)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    lines: Mapped[list["OcrLine"]] = relationship(
        back_populates="document", cascade="all, delete-orphan", order_by="OcrLine.position"
    )
    cells: Mapped[list["SheetCell"]] = relationship(
        back_populates="document", cascade="all, delete-orphan", order_by="SheetCell.position"
    )


class OcrLine(Base):
    __tablename__ = "ocr_lines"
    __table_args__ = (Index("ix_ocr_lines_document_position", "document_id", "position"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    document_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"))
    position: Mapped[int] = mapped_column(Integer)  # reading order
    text: Mapped[str] = mapped_column(Text)
    confidence: Mapped[float] = mapped_column(Float)
    polygon: Mapped[list] = mapped_column(JsonType)  # [[x, y] * 4] in original-image pixels
    writer_id: Mapped[int | None] = mapped_column(Integer)
    needs_review: Mapped[bool] = mapped_column(Boolean, default=False)
    style: Mapped[dict | None] = mapped_column(JsonType)  # per-line style features

    document: Mapped[Document] = relationship(back_populates="lines")


class SheetCell(Base):
    """One field of a known form (routing sheet): where it is on the page and what it says."""

    __tablename__ = "sheet_cells"
    __table_args__ = (Index("ix_sheet_cells_document_position", "document_id", "position"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    document_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"))
    position: Mapped[int] = mapped_column(Integer)  # header, then table rows, then footer
    section: Mapped[str] = mapped_column(String(20))  # header | table | footer
    field: Mapped[str] = mapped_column(String(40))
    row: Mapped[int | None] = mapped_column(Integer)  # table data row, 1-based

    text: Mapped[str] = mapped_column(Text, default="")
    confidence: Mapped[float] = mapped_column(Float)
    needs_review: Mapped[bool] = mapped_column(Boolean, default=False)
    blank: Mapped[bool] = mapped_column(Boolean, default=False)
    flags: Mapped[list] = mapped_column(JsonType, default=list)
    polygon: Mapped[list] = mapped_column(JsonType)  # cell box, original-image px
    ink_polygon: Mapped[list | None] = mapped_column(JsonType)  # tight box around the writing
    writer_id: Mapped[int | None] = mapped_column(Integer)

    # Both readings are kept so a reviewer can see why a value was chosen.
    ocr_text: Mapped[str] = mapped_column(Text, default="")
    ocr_confidence: Mapped[float | None] = mapped_column(Float)
    reread_text: Mapped[str | None] = mapped_column(Text)
    reread_confidence: Mapped[float | None] = mapped_column(Float)
    line_positions: Mapped[list] = mapped_column(JsonType, default=list)  # OcrLine.position values
    metrics: Mapped[dict | None] = mapped_column(JsonType)

    document: Mapped[Document] = relationship(back_populates="cells")
