"""OCR worker: claims pending documents from Postgres and runs the pipeline.

Run with ``python -m app.worker``. Multiple workers are safe: claiming uses
``SELECT ... FOR UPDATE SKIP LOCKED``. Documents stuck in ``processing`` past the stale-lock
window (crashed worker) are re-claimed, up to ``worker_max_attempts``.
"""
from __future__ import annotations

import logging
import signal
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.core.logging import configure_logging
from app.db.session import SessionLocal
from app.models import Document, DocumentStatus, OcrLine
from app.services.ocr import OcrPipeline
from app.services.ocr.engine import PaddleEngine

log = logging.getLogger("app.worker")


def claim_next(db: Session, settings: Settings) -> Document | None:
    now = datetime.now(timezone.utc)
    stale = now - timedelta(seconds=settings.worker_stale_lock_seconds)
    doc = db.scalars(
        select(Document)
        .where(
            or_(
                Document.status == DocumentStatus.pending.value,
                (Document.status == DocumentStatus.processing.value) & (Document.locked_at < stale),
            )
        )
        .order_by(Document.created_at)
        .with_for_update(skip_locked=True)
        .limit(1)
    ).first()
    if doc is None:
        return None
    if doc.attempts >= settings.worker_max_attempts:
        doc.status, doc.error, doc.locked_at = DocumentStatus.failed.value, "max attempts exceeded", None
        db.commit()
        return None
    doc.status, doc.locked_at, doc.attempts = DocumentStatus.processing.value, now, doc.attempts + 1
    db.commit()
    return doc


def process_document(db: Session, doc: Document, pipeline: OcrPipeline, settings: Settings) -> None:
    extra = {"document_id": str(doc.id)}
    try:
        result = pipeline.run(Path(doc.storage_path).read_bytes())
    except Exception as exc:
        log.exception("ocr failed", extra=extra)
        db.rollback()
        doc = db.get(Document, doc.id)
        permanent = doc.attempts >= settings.worker_max_attempts or isinstance(exc, (ValueError, FileNotFoundError))
        doc.status = DocumentStatus.failed.value if permanent else DocumentStatus.pending.value
        doc.error, doc.locked_at = f"{type(exc).__name__}: {exc}"[:1000], None
        db.commit()
        return

    doc.lines.clear()
    doc.lines.extend(
        OcrLine(
            position=ln.position, text=ln.text, confidence=ln.confidence, polygon=ln.polygon,
            writer_id=ln.writer_id, needs_review=ln.needs_review, style=ln.style,
        )
        for ln in result.lines
    )
    doc.width, doc.height = result.width, result.height
    doc.line_count, doc.review_count = len(result.lines), result.review_count
    doc.writer_count, doc.processing_ms = result.writer_count, result.duration_ms
    doc.status, doc.error, doc.locked_at = DocumentStatus.completed.value, None, None
    doc.completed_at = datetime.now(timezone.utc)
    db.commit()


def main() -> None:
    settings = get_settings()
    configure_logging(settings.log_level)
    stop = threading.Event()
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: stop.set())

    engine = PaddleEngine(settings)
    engine.warmup()  # fail fast and download models before accepting work
    pipeline = OcrPipeline(engine, settings)
    log.info("worker started")

    while not stop.is_set():
        with SessionLocal() as db:
            doc = claim_next(db, settings)
            if doc is None:
                stop.wait(settings.worker_poll_interval)
                continue
            process_document(db, doc, pipeline, settings)
    log.info("worker stopped")


if __name__ == "__main__":
    main()
