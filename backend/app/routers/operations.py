"""Phase 6: watched-folder intake, POC 1 metrics and the audit log."""
import csv
import io
import mimetypes
import uuid
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import Settings, get_settings
from app.db import get_db
from app.models import IntakeRun
from app.models.job_data import as_utc
from app.connectors.intake import IntakeError, sync_folder, waiting
from app.metrics import audit_log, poc1_metrics

router = APIRouter(tags=["operations"])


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


@router.get("/intake/status")
def intake_status(db: Session = Depends(get_db), settings: Settings = Depends(get_settings)) -> dict:
    """The watched folder, how many files in it are new, and the last sync."""
    folder = settings.intake_dir
    ok = folder is not None and folder.is_dir()
    files, rejected = waiting(db, folder) if ok else ([], [])
    last = db.scalars(select(IntakeRun).where(IntakeRun.kind == "routing_sheet").order_by(IntakeRun.started_at.desc()).limit(1)).first()
    return {
        "folder": str(folder) if folder else None,
        "available": ok,
        "reason": None if ok else ("INTAKE_DIR is not set" if folder is None else "folder not found"),
        "move_files": settings.intake_move_files,
        "waiting": [{"file": p.name, "size_bytes": p.stat().st_size} for p in files],
        "rejected_earlier": [p.name for p in rejected],
        "last_run": _run_out(last) if last else None,
    }


@router.post("/intake/sync", response_model=RunOut, status_code=status.HTTP_201_CREATED)
def intake_sync(body: SyncIn, db: Session = Depends(get_db), settings: Settings = Depends(get_settings)):
    """Fetch new documents from the watched folder (skips duplicates, rejects broken files)."""
    if body.triggered_by not in settings.reviewers:
        raise HTTPException(422, f"unknown user {body.triggered_by!r}")
    try:
        run = sync_folder(db, settings, body.triggered_by, settings.extraction_engine,
                          settings.vlm_model if settings.extraction_engine == "vlm" else None)
    except IntakeError as e:
        raise HTTPException(e.status_code, str(e)) from None
    return _run_out(run)


@router.get("/intake/file")
def intake_file(name: str = Query(..., max_length=300), settings: Settings = Depends(get_settings)):
    """The raw file from the watched folder (name or `processed/name`), for the preview panel.
    Served as-is, so a damaged file can be inspected too. Never leaves the folder."""
    folder = settings.intake_dir
    if folder is None or not folder.is_dir():
        raise HTTPException(404, "watched folder not available")
    root = folder.resolve()
    path = (root / name).resolve()
    if root != path.parent and root not in path.parents or not path.is_file():
        raise HTTPException(404, "file not found in the watched folder")
    media = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
    return FileResponse(path, media_type=media)


@router.get("/intake/runs", response_model=list[RunOut])
def intake_runs(limit: int = Query(20, ge=1, le=100), db: Session = Depends(get_db)):
    return [_run_out(r) for r in db.scalars(select(IntakeRun).where(IntakeRun.kind == "routing_sheet").order_by(IntakeRun.started_at.desc()).limit(limit))]


@router.get("/metrics/poc1")
def metrics(db: Session = Depends(get_db), settings: Settings = Depends(get_settings)) -> dict:
    return poc1_metrics(db, settings)


@router.get("/audit")
def audit(limit: int = Query(200, ge=1, le=2000), db: Session = Depends(get_db)) -> list[dict]:
    return audit_log(db, limit)


AUDIT_COLUMNS = ["at", "user", "kind", "action", "value", "source", "code", "note", "document_id"]


@router.get("/audit.csv")
def audit_csv(db: Session = Depends(get_db)):
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=AUDIT_COLUMNS, extrasaction="ignore", lineterminator="\r\n")
    w.writeheader()
    w.writerows({k: ("" if v is None else v) for k, v in e.items()} for e in audit_log(db, 2000))
    return Response("\ufeff" + buf.getvalue(), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": 'attachment; filename="audit_log.csv"'})
