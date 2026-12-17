"""Getting documents in: one set of checks for browser uploads and for the watched folder.

Checks (in order): size limit, empty file, the bytes really are an image (the name and the
client's content type are not trusted), an allowed format, and the whole image decodes (a
file cut off during copying passes a header check but fails a full decode).

The folder sync (Inbox sync) reads the watched folder, skips files whose sha256 is already
stored (or seen earlier in the same run), stores the rest as documents for the worker, and
records the run. By default it only reads the folder; with INTAKE_MOVE_FILES it moves each
file to processed/ or failed/ next to it, as the source application expects.
"""
from __future__ import annotations

import hashlib
import io
import logging
import re
import shutil
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from PIL import Image
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import Settings
from app.models import Document, DocumentStatus, IntakeRun

log = logging.getLogger(__name__)

ALLOWED_FORMATS = {"JPEG": "image/jpeg", "PNG": "image/png", "TIFF": "image/tiff", "BMP": "image/bmp", "WEBP": "image/webp"}
EXT = {"JPEG": ".jpg", "PNG": ".png", "TIFF": ".tif", "BMP": ".bmp", "WEBP": ".webp"}
FOLDER_SUFFIXES = {".jpg", ".jpeg", ".png", ".tif", ".tiff", ".bmp", ".webp", ".pdf"}
_COPY = re.compile(r" \(\d+\)$")  # "routing_48207 (1).jpg": a copy made by Windows


class IntakeError(ValueError):
    def __init__(self, status_code: int, message: str):
        super().__init__(message)
        self.status_code = status_code


@dataclass
class CheckedImage:
    data: bytes
    fmt: str
    width: int
    height: int
    sha256: str


def check_image(data: bytes, settings: Settings) -> CheckedImage:
    """Raise IntakeError (with the HTTP status an upload should get) if the file can't be used."""
    if len(data) > settings.max_upload_bytes:
        raise IntakeError(413, f"file exceeds {settings.max_upload_mb} MB")
    if not data:
        raise IntakeError(400, "empty file")
    Image.MAX_IMAGE_PIXELS = settings.max_image_pixels
    try:
        with Image.open(io.BytesIO(data)) as im:
            fmt, (width, height) = im.format, im.size
            im.verify()
    except Exception:
        raise IntakeError(415, "not a valid image") from None
    if fmt not in ALLOWED_FORMATS:
        raise IntakeError(415, f"unsupported format {fmt}")
    try:
        with Image.open(io.BytesIO(data)) as im:
            im.load()  # verify() reads headers only; a truncated file fails here
    except Exception:
        raise IntakeError(415, "image is damaged or incomplete (could not be decoded)") from None
    return CheckedImage(data, fmt, width, height, hashlib.sha256(data).hexdigest())


def store_document(db: Session, settings: Settings, filename: str, img: CheckedImage, engine: str,
                   model: str | None, source: str = "upload", document_type: str | None = None) -> Document:
    doc_id = uuid.uuid4()
    settings.upload_dir.mkdir(parents=True, exist_ok=True)
    path = settings.upload_dir / f"{doc_id}{EXT[img.fmt]}"
    path.write_bytes(img.data)
    doc = Document(
        id=doc_id, filename=Path(filename or "upload").name[:255], content_type=ALLOWED_FORMATS[img.fmt],
        storage_path=str(path), sha256=img.sha256, size_bytes=len(img.data), width=img.width, height=img.height,
        engine=engine, vlm_model=model, status=DocumentStatus.pending.value, source=source, document_type=document_type,
    )
    db.add(doc)
    try:
        db.commit()
    except Exception:
        path.unlink(missing_ok=True)
        raise
    return doc


# ---------------------------------------------------------------------------------------
# Watched folder
# ---------------------------------------------------------------------------------------
def folder_files(folder: Path) -> list[Path]:
    """Files waiting in the folder (top level only), oldest first, but every file named like a
    Windows copy ("name (1).jpg") after the originals, so when two files have the same bytes
    the copy is the one reported as the duplicate, whatever their timestamps say."""
    files = [p for p in folder.iterdir() if p.is_file() and p.suffix.lower() in FOLDER_SUFFIXES]
    return sorted(files, key=lambda p: (bool(_COPY.search(p.stem)), p.stat().st_mtime, p.name.lower()))


def known_hashes(db: Session) -> set[str]:
    return set(db.scalars(select(Document.sha256)))


def rejected_hashes(db: Session) -> set[str]:
    """Files an earlier sync rejected (same bytes would be rejected again)."""
    out = set()
    for results in db.scalars(select(IntakeRun.results)):
        out.update(r["sha256"] for r in results or [] if r.get("result") == "REJECT" and r.get("sha256"))
    return out


def waiting(db: Session, folder: Path) -> tuple[list[Path], list[Path]]:
    """(new files a sync would import, files an earlier sync already rejected)."""
    known, rejected = known_hashes(db), rejected_hashes(db)
    new, bad = [], []
    for p in folder_files(folder):
        try:
            sha = hashlib.sha256(p.read_bytes()).hexdigest()
        except OSError:
            continue
        if sha in rejected:
            bad.append(p)
        elif sha not in known:
            new.append(p)
    return new, bad


def _move(p: Path, sub: str) -> str | None:
    target_dir = p.parent / sub
    target_dir.mkdir(exist_ok=True)
    target = target_dir / p.name
    n = 1
    while target.exists():
        target = target_dir / f"{p.stem} ({n}){p.suffix}"
        n += 1
    try:
        shutil.move(str(p), target)
        return f"{sub}/{target.name}"
    except OSError:
        log.warning("could not move %s to %s", p, sub, exc_info=True)
        return None


def sync_folder(db: Session, settings: Settings, triggered_by: str, engine: str, model: str | None,
                folder: Path | None = None, kind: str = "routing_sheet", document_type: str | None = None) -> IntakeRun:
    """Read the watched folder. POC 1 uses INTAKE_DIR; POC 2 passes its own folder, kind and document type."""
    folder = folder if folder is not None else settings.intake_dir
    if folder is None or not folder.is_dir():
        raise IntakeError(409, f"watched folder not available: {folder or 'the folder is not set'}")
    run = IntakeRun(folder=str(folder), kind=kind, triggered_by=triggered_by, started_at=datetime.now(timezone.utc), results=[])
    known = known_hashes(db)
    results = []
    for p in folder_files(folder):
        st = p.stat()
        item = {"file": p.name, "size_bytes": st.st_size,
                "modified": datetime.fromtimestamp(st.st_mtime, timezone.utc).isoformat()}
        try:
            data = p.read_bytes()
            sha = hashlib.sha256(data).hexdigest()
            item["sha256"] = sha
            if sha in known:
                item.update(result="DUPLICATE", reason="same file already imported (sha256)")
            else:
                img = check_image(data, settings)
                doc = store_document(db, settings, p.name, img, engine, model, source="inbox", document_type=document_type)
                known.add(sha)
                item.update(result="ACCEPT", reason="queued for reading", document_id=str(doc.id))
        except IntakeError as e:
            item.update(result="REJECT", reason=str(e))
        except OSError as e:
            item.update(result="REJECT", reason=f"could not read the file: {e.strerror or e}")
        if settings.intake_move_files:
            moved = _move(p, "failed" if item["result"] == "REJECT" else "processed")
            if moved:
                item["moved_to"] = moved
        results.append(item)

    run.results = results
    run.found = len(results)
    run.new = sum(r["result"] == "ACCEPT" for r in results)
    run.duplicates = sum(r["result"] == "DUPLICATE" for r in results)
    run.rejected = sum(r["result"] == "REJECT" for r in results)
    run.finished_at = datetime.now(timezone.utc)
    db.add(run)
    db.commit()
    return run
