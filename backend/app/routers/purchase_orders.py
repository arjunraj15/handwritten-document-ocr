"""Customer purchase orders (POC 2): upload, the shared-folder sync, and the list. Reading, matching and
review are in the routers that follow; this one only gets POs in and shows them."""
import csv
import io
import mimetypes
import uuid
from datetime import datetime

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile, status
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from app.config import Settings, get_settings
from app.connectors.intake import IntakeError, check_image, store_document, sync_folder, waiting
from app.db import get_db
from app.models import Document, DocumentStatus, IntakeRun
from app.models.job_data import as_utc
from app.po import PO_TYPE
from app.po.record import CSV_HEADER, build_po_record, record_rows
from app.routers.documents import EngineParam, ModelParam, resolve_engine
from app.schemas.document import DocumentOut, DocumentPage

router = APIRouter(prefix="/purchase-orders", tags=["purchase orders"])
KIND = "purchase_order"


class SyncIn(BaseModel):
    triggered_by: str = Field(..., max_length=80)


class RunOut(BaseModel):
    id: uuid.UUID
    folder: str
    triggered_by: str
    started_at: datetime
    finished_at: datetime | None
    found: int
    new: int
    duplicates: int
    rejected: int
    results: list[dict]


def _run_out(r: IntakeRun) -> RunOut:
    return RunOut(id=r.id, folder=r.folder, triggered_by=r.triggered_by, started_at=as_utc(r.started_at),
                  finished_at=as_utc(r.finished_at) if r.finished_at else None, found=r.found, new=r.new,
                  duplicates=r.duplicates, rejected=r.rejected, results=r.results)


# The folder routes come first so "intake" is never read as a document id.
@router.get("/intake/status")
def intake_status(db: Session = Depends(get_db), settings: Settings = Depends(get_settings)) -> dict:
    """The PO folder, how many files in it are new, and the last sync."""
    folder = settings.po_intake_dir
    ok = folder is not None and folder.is_dir()
    files, rejected = waiting(db, folder) if ok else ([], [])
    last = db.scalars(select(IntakeRun).where(IntakeRun.kind == KIND).order_by(IntakeRun.started_at.desc()).limit(1)).first()
    return {
        "folder": str(folder) if folder else None,
        "available": ok,
        "reason": None if ok else ("PO_INTAKE_DIR is not set" if folder is None else "folder not found"),
        "move_files": settings.intake_move_files,
        "waiting": [{"file": p.name, "size_bytes": p.stat().st_size} for p in files],
        "rejected_earlier": [p.name for p in rejected],
        "last_run": _run_out(last) if last else None,
    }


@router.post("/intake/sync", response_model=RunOut, status_code=status.HTTP_201_CREATED)
def intake_sync(body: SyncIn, db: Session = Depends(get_db), settings: Settings = Depends(get_settings)):
    """Fetch new purchase orders from the PO folder (skips duplicates, rejects broken files)."""
    if body.triggered_by not in settings.po_reviewers:
        raise HTTPException(422, f"unknown user {body.triggered_by!r}")
    try:
        run = sync_folder(db, settings, body.triggered_by, settings.extraction_engine,
                          settings.vlm_model if settings.extraction_engine == "vlm" else None,
                          folder=settings.po_intake_dir, kind=KIND, document_type=PO_TYPE)
    except IntakeError as e:
        raise HTTPException(e.status_code, str(e)) from None
    return _run_out(run)


@router.get("/intake/file")
def intake_file(name: str = Query(..., max_length=300), settings: Settings = Depends(get_settings)):
    """The raw file from the PO folder (name or `processed/name`), for the preview panel. Never leaves the folder."""
    folder = settings.po_intake_dir
    if folder is None or not folder.is_dir():
        raise HTTPException(404, "PO folder not available")
    root = folder.resolve()
    path = (root / name).resolve()
    if root != path.parent and root not in path.parents or not path.is_file():
        raise HTTPException(404, "file not found in the PO folder")
    return FileResponse(path, media_type=mimetypes.guess_type(path.name)[0] or "application/octet-stream")


@router.get("/intake/runs", response_model=list[RunOut])
def intake_runs(limit: int = Query(20, ge=1, le=100), db: Session = Depends(get_db)):
    return [_run_out(r) for r in db.scalars(
        select(IntakeRun).where(IntakeRun.kind == KIND).order_by(IntakeRun.started_at.desc()).limit(limit))]


@router.get("/records.csv")
def all_records_csv(db: Session = Depends(get_db)):
    """One line per PO line, for every PO that has been read."""
    docs = db.scalars(select(Document).where(Document.document_type == PO_TYPE, Document.status == "completed")
                      .options(selectinload(Document.cells)).order_by(Document.created_at)).all()
    return _csv([r for d in docs for r in record_rows(build_po_record(d, d.cells))])


@router.post("", response_model=DocumentOut, status_code=status.HTTP_202_ACCEPTED)
async def upload_po(
    file: UploadFile = File(...),
    engine: str | None = EngineParam,
    model: str | None = ModelParam,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
):
    """Store a PO scan and queue it for reading. Poll GET /purchase-orders/{id}."""
    engine, model = resolve_engine(engine, model, settings)
    data = await file.read(settings.max_upload_bytes + 1)
    try:
        img = check_image(data, settings)
    except IntakeError as e:
        raise HTTPException(e.status_code, str(e)) from None
    return store_document(db, settings, file.filename or "upload", img, engine, model, document_type=PO_TYPE)


@router.get("", response_model=DocumentPage)
def list_pos(limit: int = Query(50, ge=1, le=200), offset: int = Query(0, ge=0), db: Session = Depends(get_db)):
    where = Document.document_type == PO_TYPE
    items = db.scalars(select(Document).where(where).order_by(Document.created_at.desc()).limit(limit).offset(offset)).all()
    total = db.scalar(select(func.count()).select_from(Document).where(where)) or 0
    return DocumentPage(items=items, total=total, limit=limit, offset=offset)


def _get_po(db: Session, doc_id: uuid.UUID) -> Document:
    doc = db.get(Document, doc_id)
    if doc is None or doc.document_type != PO_TYPE:
        raise HTTPException(404, "purchase order not found")
    return doc


@router.get("/{doc_id}", response_model=DocumentOut)
def get_po(doc_id: uuid.UUID, db: Session = Depends(get_db)):
    return _get_po(db, doc_id)


# ---------------------------------------------------------------------------------------
# What was read
# ---------------------------------------------------------------------------------------

def _record(db: Session, doc_id: uuid.UUID) -> dict:
    doc = db.scalars(select(Document).where(Document.id == doc_id).options(selectinload(Document.cells))).first()
    if doc is None or doc.document_type != PO_TYPE:
        raise HTTPException(404, "purchase order not found")
    if doc.status != DocumentStatus.completed:
        raise HTTPException(409, f"purchase order is {doc.status}")
    return build_po_record(doc, doc.cells)


@router.get("/{doc_id}/record")
def get_record(doc_id: uuid.UUID, db: Session = Depends(get_db)) -> dict:
    """The PO as data: header and lines, each value with confidence, review flags and its source cell."""
    return _record(db, doc_id)


def _csv(rows: list[list]) -> Response:
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(CSV_HEADER)
    w.writerows(rows)
    return Response("﻿" + buf.getvalue(), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": 'attachment; filename="po_lines.csv"'})


@router.get("/{doc_id}/record.csv")
def get_record_csv(doc_id: uuid.UUID, db: Session = Depends(get_db)):
    return _csv(record_rows(_record(db, doc_id)))
