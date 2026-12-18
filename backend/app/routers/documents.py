import logging
import uuid
from pathlib import Path

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile, status
from fastapi.responses import FileResponse
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session, selectinload

from app.config import Settings, get_settings
from app.db import get_db
from app.models import Document, DocumentStatus
from app.schemas.document import DocumentDetail, DocumentOut, DocumentPage, EngineOut, EnginesOut, SheetCells
from app.connectors.intake import IntakeError, check_image, store_document
from app.po import PO_TYPE
from app.vlm.client import OllamaClient

log = logging.getLogger(__name__)
router = APIRouter(prefix="/documents", tags=["documents"])
engines_router = APIRouter(tags=["documents"])

ENGINES = ("ocr", "vlm")
EngineParam = Query(None, pattern="^(ocr|vlm)$", description="Extraction workflow; default from settings")


ModelParam = Query(None, max_length=80, description="VLM model (engine=vlm); default from settings")


def vlm_label(model: str) -> str:
    """'qwen3-vl:4b-instruct-q4_K_M' -> 'Qwen3-VL-4B Instruct (Q4)'."""
    name, _, tag = model.partition(":")
    parts = tag.split("-")
    size = parts[0].upper() if parts and parts[0] else ""
    kind = " Instruct" if "instruct" in parts else (" Thinking" if "thinking" in parts else "")
    quant = next((p.split("_")[0].upper() for p in parts if p.lower().startswith("q")), "")
    base = name.replace("qwen", "Qwen").replace("-vl", "-VL")
    return f"{base}-{size}{kind}" + (f" ({quant})" if quant else "") if size else model


def resolve_engine(engine: str | None, model: str | None, settings: Settings) -> tuple[str, str | None]:
    engine = engine or settings.extraction_engine
    if engine != "vlm":
        if model:
            raise HTTPException(422, "model only applies to engine=vlm")
        return engine, None
    model = model or settings.vlm_model
    if model not in settings.vlm_choices:
        raise HTTPException(422, f"unknown VLM model {model}")
    return engine, model


@engines_router.get("/engines", response_model=EnginesOut)
def list_engines(settings: Settings = Depends(get_settings)):
    """Extraction workflows (and VLM models) the user can switch between, and whether each can run now."""
    client = OllamaClient(settings.vlm_base_url, settings.vlm_model, timeout_s=settings.vlm_timeout_s,
                          num_ctx=settings.vlm_num_ctx, keep_alive=settings.vlm_keep_alive)
    names = client.installed()
    engines = [EngineOut(id="ocr", label="OCR (PaddleOCR)", available=True, detail="ok")]
    for model in settings.vlm_choices:
        if names is None:
            ok, why = False, f"VLM server not reachable at {settings.vlm_base_url}"
        else:
            ok, why = (True, "ok") if model in names else (False, f"model {model} is not pulled on the VLM server")
        engines.append(EngineOut(id="vlm", model=model, label=vlm_label(model), available=ok, detail=why))
    return EnginesOut(default=settings.extraction_engine, engines=engines)



def _get_or_404(db: Session, doc_id: uuid.UUID) -> Document:
    doc = db.get(Document, doc_id)
    if doc is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "document not found")
    return doc


@router.post("", response_model=DocumentOut, status_code=status.HTTP_202_ACCEPTED)
async def upload_document(
    file: UploadFile = File(...),
    engine: str | None = EngineParam,
    model: str | None = ModelParam,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
):
    """Store the image and queue it for OCR. Poll GET /documents/{id} for the result."""
    engine, model = resolve_engine(engine, model, settings)
    # Read at most limit+1 bytes so oversized uploads are rejected without buffering them all.
    data = await file.read(settings.max_upload_bytes + 1)
    try:
        img = check_image(data, settings)  # same checks as the watched-folder sync
    except IntakeError as e:
        raise HTTPException(e.status_code, str(e)) from None
    same = db.scalars(select(Document).where(Document.sha256 == img.sha256).order_by(Document.created_at).limit(1)).first()
    if same is not None:  # same bytes as a scan already stored: billing it twice would double the amount
        raise HTTPException(status.HTTP_409_CONFLICT, f"already uploaded as {same.filename} (same file contents)")
    doc = store_document(db, settings, file.filename or "upload", img, engine, model)
    doc_id = doc.id
    log.info("document queued", extra={"document_id": str(doc_id)})
    return doc


@router.get("", response_model=DocumentPage)
def list_documents(
    limit: int = Query(20, ge=1, le=100),
    offset: int = Query(0, ge=0),
    status_filter: DocumentStatus | None = Query(None, alias="status"),
    document_type: str | None = Query(None, max_length=40),
    db: Session = Depends(get_db),
):
    q = select(Document)
    count_q = select(func.count()).select_from(Document)
    if document_type:
        q = q.where(Document.document_type == document_type)
        count_q = count_q.where(Document.document_type == document_type)
    else:  # purchase orders (POC 2) have their own list: /purchase-orders
        not_po = or_(Document.document_type.is_(None), Document.document_type != PO_TYPE)
        q, count_q = q.where(not_po), count_q.where(not_po)
    if status_filter:
        q = q.where(Document.status == status_filter.value)
        count_q = count_q.where(Document.status == status_filter.value)
    items = db.scalars(q.order_by(Document.created_at.desc()).limit(limit).offset(offset)).all()
    return DocumentPage(items=items, total=db.scalar(count_q) or 0, limit=limit, offset=offset)


@router.get("/{doc_id}", response_model=DocumentDetail)
def get_document(doc_id: uuid.UUID, db: Session = Depends(get_db)):
    doc = db.scalars(
        select(Document).where(Document.id == doc_id).options(selectinload(Document.lines))
    ).first()
    if doc is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "document not found")
    return doc


@router.get("/{doc_id}/cells", response_model=SheetCells)
def get_document_cells(doc_id: uuid.UUID, db: Session = Depends(get_db)):
    """Form fields extracted from a routing sheet (empty list for other documents)."""
    doc = db.scalars(
        select(Document).where(Document.id == doc_id).options(selectinload(Document.cells))
    ).first()
    if doc is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "document not found")
    return SheetCells(document_id=doc.id, document_type=doc.document_type, extraction=doc.extraction, cells=doc.cells)


@router.get("/{doc_id}/image")
def get_document_image(doc_id: uuid.UUID, db: Session = Depends(get_db)):
    doc = _get_or_404(db, doc_id)
    path = Path(doc.storage_path)
    if not path.is_file():
        raise HTTPException(status.HTTP_404_NOT_FOUND, "image file missing")
    return FileResponse(path, media_type=doc.content_type)


@router.post("/{doc_id}/retry", response_model=DocumentOut, status_code=status.HTTP_202_ACCEPTED)
def retry_document(doc_id: uuid.UUID, db: Session = Depends(get_db)):
    doc = _get_or_404(db, doc_id)
    if doc.status != DocumentStatus.failed:
        raise HTTPException(status.HTTP_409_CONFLICT, "only failed documents can be retried")
    doc.status, doc.attempts, doc.error, doc.locked_at = DocumentStatus.pending.value, 0, None, None
    db.commit()
    return doc


@router.post("/{doc_id}/reprocess", response_model=DocumentOut, status_code=status.HTTP_202_ACCEPTED)
def reprocess_document(
    doc_id: uuid.UUID,
    engine: str | None = EngineParam,
    model: str | None = ModelParam,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
):
    """Queue a finished document again, optionally with another workflow or VLM (to compare them)."""
    doc = _get_or_404(db, doc_id)
    if doc.status not in (DocumentStatus.completed, DocumentStatus.failed):
        raise HTTPException(status.HTTP_409_CONFLICT, "document is still being processed")
    if engine or model:
        doc.engine, doc.vlm_model = resolve_engine(engine or doc.engine, model, settings)
    doc.status, doc.attempts, doc.error, doc.locked_at = DocumentStatus.pending.value, 0, None, None
    db.commit()
    return doc


@router.delete("/{doc_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_document(doc_id: uuid.UUID, db: Session = Depends(get_db)):
    doc = _get_or_404(db, doc_id)
    path = Path(doc.storage_path)
    db.delete(doc)
    db.commit()
    path.unlink(missing_ok=True)
