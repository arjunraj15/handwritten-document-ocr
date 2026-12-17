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

from app.config import Settings, get_settings
from app.logging_setup import configure_logging
from app.db import SessionLocal
from app.models import Document, DocumentStatus, OcrLine, SheetCell
from app.ocr import OcrPipeline
from app.ocr.engine import PaddleEngine
from app.match.service import match_document
from app.po import PO_TYPE
from app.reconcile.service import reconcile_document
from app.vlm import VlmPipeline, build_vlm_pipeline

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
        .execution_options(populate_existing=True)  # never act on a stale cached row (e.g. engine)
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


class EngineUnavailable(ValueError):
    """The document asks for a workflow this worker cannot run (permanent failure)."""


def process_document(
    db: Session,
    doc: Document,
    pipeline: OcrPipeline,
    settings: Settings,
    vlm_pipeline: VlmPipeline | None = None,
) -> None:
    extra = {"document_id": str(doc.id), "engine": doc.engine}
    try:
        if doc.engine == "vlm":
            if vlm_pipeline is None:
                raise EngineUnavailable("VLM workflow is not configured on this worker")
            if doc.document_type == PO_TYPE:
                raise EngineUnavailable("reading purchase orders with the VLM is not built yet; use the OCR engine")
            runner = vlm_pipeline
        else:
            runner = pipeline
        data = Path(doc.storage_path).read_bytes()
        result = runner.run(data, doc.vlm_model) if doc.engine == "vlm" else runner.run(data, doc.document_type)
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
    doc.cells.clear()
    rt = result.routing
    if rt is not None:
        doc.document_type = PO_TYPE if doc.document_type == PO_TYPE else "routing_sheet"
        doc.extraction = {
            "engine": doc.engine,
            **rt.meta,
            "form": rt.form,
            "table_rows": rt.table_rows,
            "rotation_deg": rt.rotation_deg,
            "warnings": rt.warnings,
            "cell_count": len(rt.cells),
            "review_count": sum(1 for c in rt.cells if c.needs_review),
        }
        doc.cells.extend(
            SheetCell(
                position=i, section=c.section, field=c.field, row=c.row, text=c.text,
                confidence=c.confidence, needs_review=c.needs_review, blank=c.blank, flags=c.flags,
                polygon=c.polygon, ink_polygon=c.ink_polygon, writer_id=c.writer_id,
                ocr_text=c.ocr_text, ocr_confidence=c.ocr_confidence, reread_text=c.reread_text,
                reread_confidence=c.reread_confidence, line_positions=c.line_positions, metrics=c.metrics,
            )
            for i, c in enumerate(rt.cells)
        )
    else:
        doc.document_type, doc.extraction = (PO_TYPE if doc.document_type == PO_TYPE else None), None
    doc.width, doc.height = result.width, result.height
    doc.line_count, doc.review_count = len(result.lines), result.review_count
    doc.writer_count, doc.processing_ms = result.writer_count, result.duration_ms
    doc.status, doc.error, doc.locked_at = DocumentStatus.completed.value, None, None
    doc.completed_at = datetime.now(timezone.utc)
    doc.reconciled_batch_id = doc.exception_count = None  # the sheet changed: compare it again
    db.commit()
    if doc.document_type == "routing_sheet":
        try:
            reconcile_document(db, doc)
        except Exception:  # the extraction is saved; reconciliation is retried when the sheet is viewed
            db.rollback()
            log.exception("reconciliation failed", extra={"document_id": str(doc.id)})
    elif doc.document_type == PO_TYPE:
        try:
            match_document(db, doc)
        except Exception:  # the reading is saved; matching is retried when the PO is viewed
            db.rollback()
            log.exception("PO matching failed", extra={"document_id": str(doc.id)})


def main() -> None:
    settings = get_settings()
    configure_logging(settings.log_level)
    stop = threading.Event()
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: stop.set())

    engine = PaddleEngine(settings)
    t0 = time.perf_counter()
    engine.warmup()  # load all models + one practice read, so the first document is not slow
    log.info("models ready", extra={"duration_ms": int((time.perf_counter() - t0) * 1000)})
    pipeline = OcrPipeline(engine, settings)
    vlm_pipeline = build_vlm_pipeline(settings)
    if settings.extraction_engine == "vlm":
        vlm_pipeline.warmup()  # only preload the VLM when it is the default; it needs most of an 8 GB GPU
    log.info("worker started")

    while not stop.is_set():
        with SessionLocal() as db:
            doc = claim_next(db, settings)
            if doc is None:
                stop.wait(settings.worker_poll_interval)
                continue
            process_document(db, doc, pipeline, settings, vlm_pipeline)
    log.info("worker stopped")


if __name__ == "__main__":
    main()
