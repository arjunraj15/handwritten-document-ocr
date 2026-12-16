import hashlib
import io
import logging
import uuid
from pathlib import Path

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile, status
from fastapi.responses import FileResponse
from PIL import Image
from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from app.core.config import Settings, get_settings
from app.db.session import get_db
from app.models import Document, DocumentStatus
from app.schemas.document import DocumentDetail, DocumentOut, DocumentPage

log = logging.getLogger(__name__)
router = APIRouter(prefix="/documents", tags=["documents"])

ALLOWED_FORMATS = {"JPEG": "image/jpeg", "PNG": "image/png", "TIFF": "image/tiff", "BMP": "image/bmp", "WEBP": "image/webp"}
_EXT = {"JPEG": ".jpg", "PNG": ".png", "TIFF": ".tif", "BMP": ".bmp", "WEBP": ".webp"}


def _get_or_404(db: Session, doc_id: uuid.UUID) -> Document:
    doc = db.get(Document, doc_id)
    if doc is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "document not found")
    return doc


@router.post("", response_model=DocumentOut, status_code=status.HTTP_202_ACCEPTED)
async def upload_document(
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
):
    """Store the image and queue it for OCR. Poll GET /documents/{id} for the result."""
    # Read at most limit+1 bytes so oversized uploads are rejected without buffering them all.
    data = await file.read(settings.max_upload_bytes + 1)
    if len(data) > settings.max_upload_bytes:
        raise HTTPException(413, f"file exceeds {settings.max_upload_mb} MB")
    if not data:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "empty file")

    # Trust the bytes, not the client-supplied content type.
    try:
        Image.MAX_IMAGE_PIXELS = settings.max_image_pixels
        with Image.open(io.BytesIO(data)) as im:
            fmt, (width, height) = im.format, im.size
            im.verify()
    except Exception:
        raise HTTPException(status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, "not a valid image") from None
    if fmt not in ALLOWED_FORMATS:
        raise HTTPException(status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, f"unsupported format {fmt}")

    doc_id = uuid.uuid4()
    settings.upload_dir.mkdir(parents=True, exist_ok=True)
    path = settings.upload_dir / f"{doc_id}{_EXT[fmt]}"
    path.write_bytes(data)

    doc = Document(
        id=doc_id,
        filename=Path(file.filename or "upload").name[:255],
        content_type=ALLOWED_FORMATS[fmt],
        storage_path=str(path),
        sha256=hashlib.sha256(data).hexdigest(),
        size_bytes=len(data),
        width=width,
        height=height,
        status=DocumentStatus.pending.value,
    )
    db.add(doc)
    try:
        db.commit()
    except Exception:
        path.unlink(missing_ok=True)
        raise
    log.info("document queued", extra={"document_id": str(doc_id)})
    return doc


@router.get("", response_model=DocumentPage)
def list_documents(
    limit: int = Query(20, ge=1, le=100),
    offset: int = Query(0, ge=0),
    status_filter: DocumentStatus | None = Query(None, alias="status"),
    db: Session = Depends(get_db),
):
    q = select(Document)
    count_q = select(func.count()).select_from(Document)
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


@router.delete("/{doc_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_document(doc_id: uuid.UUID, db: Session = Depends(get_db)):
    doc = _get_or_404(db, doc_id)
    path = Path(doc.storage_path)
    db.delete(doc)
    db.commit()
    path.unlink(missing_ok=True)
