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


class SheetCellOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    position: int
    section: str
    field: str
    row: int | None
    text: str
    confidence: float
    needs_review: bool
    blank: bool
    flags: list[str]
    polygon: list[list[float]]
    ink_polygon: list[list[float]] | None
    writer_id: int | None
    ocr_text: str
    ocr_confidence: float | None
    reread_text: str | None
    reread_confidence: float | None
    line_positions: list[int]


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
    engine: str = "ocr"
    vlm_model: str | None = None
    document_type: str | None = None
    extraction: dict | None = None
    created_at: datetime
    completed_at: datetime | None


class DocumentDetail(DocumentOut):
    lines: list[OcrLineOut] = []


class SheetCells(BaseModel):
    document_id: UUID
    document_type: str | None
    extraction: dict | None
    cells: list[SheetCellOut]


class DocumentPage(BaseModel):
    items: list[DocumentOut]
    total: int
    limit: int
    offset: int


class EngineOut(BaseModel):
    id: str  # ocr | vlm
    model: str | None = None  # VLM model name (engine = vlm)
    label: str
    available: bool
    detail: str


class EnginesOut(BaseModel):
    default: str
    engines: list[EngineOut]


class ErrorResponse(BaseModel):
    detail: str
