from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from app.models.document import DocumentStatus


class OcrLineOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    position: int
    text: str
    confidence: float = Field(ge=0, le=1)
    polygon: list[list[float]]
    writer_id: int | None
    needs_review: bool


class DocumentOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    filename: str
    content_type: str
    size_bytes: int
    width: int | None
    height: int | None
    status: DocumentStatus
    attempts: int
    error: str | None
    line_count: int
    review_count: int
    writer_count: int
    processing_ms: int | None
    created_at: datetime
    completed_at: datetime | None


class DocumentDetail(DocumentOut):
    lines: list[OcrLineOut] = []


class DocumentPage(BaseModel):
    items: list[DocumentOut]
    total: int
    limit: int
    offset: int


class ErrorResponse(BaseModel):
    detail: str
