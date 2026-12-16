# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Context

`AI_Enablement_POC.docx` is the scoping "Document of Understanding" for Chouffani Air (luxury aerospace; quoting/jobs/orders/billing run on a partner-maintained **FileMaker** system). Read it with `pandoc AI_Enablement_POC.docx -t plain`. It is the source of truth for scope. Phase 1 is two read-only pilots: **A** billing reconciliation (handwritten routing sheets vs FileMaker job data) and **B** PO-to-quote matching.

Constraints from the document that code must respect: read-only against FileMaker until acceptance; a named human approves every extracted value; low-confidence values surface as exceptions (never silently accepted); every value links to its source document; customer data stays in tenant-controlled systems (no consumer AI services). The OCR here runs fully local (PaddleOCR), so documents never leave the stack.

Not a git repository. The `poc2_*.svg` files in the root are mockups, not code.

## Stack and commands

Docker Compose runs four services: `db` (PostgreSQL 16), `backend` (FastAPI), `worker` (PaddleOCR consumer, same image as backend), `frontend` (React + Vite dev server). Copy `.env.example` to `.env` first (optional; defaults work for dev).

```bash
docker compose up --build                      # everything; UI :5173, API :8000 (/docs), Postgres 127.0.0.1:5440
docker compose run --rm backend pytest         # backend tests (in-container; uses SQLite, no Postgres/Paddle models needed)
docker compose run --rm backend pytest tests/test_ocr.py::test_two_writers_separated   # single test
docker compose exec backend alembic revision --autogenerate -m "msg"                   # new migration
cd frontend && npm install && npm run build    # type-check + production build (tsc --noEmit && vite build)
```

The backend container runs `alembic upgrade head` before starting uvicorn. `./backend/app` is bind-mounted into backend and worker, but the worker does not auto-reload; restart it (`docker compose restart worker`) after changing OCR code. First worker start downloads PaddleOCR models into the `paddle_models` volume (needs internet once).

## Architecture

**Async job queue in Postgres, no broker.** `POST /api/v1/documents` validates the image by decoding the bytes (not the client content-type), writes it to the `uploads` volume, inserts a `documents` row with `status=pending`, and returns 202. The **worker** (`app/worker.py`) claims rows with `SELECT ... FOR UPDATE SKIP LOCKED`, runs the pipeline, writes `ocr_lines`, and sets `completed`/`failed`. Stale `processing` rows (crashed worker) are re-claimed after `WORKER_STALE_LOCK_SECONDS`, up to `WORKER_MAX_ATTEMPTS`; undecodable images fail immediately. The API process never imports Paddle (`PaddleEngine` imports it lazily), so API startup stays fast and light. The frontend polls `GET /documents` while anything is pending/processing.

**OCR pipeline** (`backend/app/services/ocr/`), orchestrated by `pipeline.py`:
1. `preprocess.py`: EXIF rotate, downscale to `OCR_MAX_SIDE`, deskew (text-blob angle, ±15°), CLAHE on luminance. Returns a `Preprocessed` holding the affine `forward` transform; all detected polygons are mapped **back to original-image pixels** via `to_original`, so stored coordinates always overlay the uploaded file.
2. `engine.py`: thread-locked PaddleOCR 3.x wrapper (`PP-OCRv5` det+rec, detection thresholds loosened for handwriting, `text_rec_score_thresh=0` so nothing is dropped; we flag instead). The `OcrEngine` protocol lets tests inject a fake.
3. Reading order (rows by centre-y tolerance, then x).
4. `writers.py`: **multiple handwriting on one page**. Per line, from the original colour pixels: stroke width (distance-transform ridge, height-normalised), slant (shear projection search), pen colour (saturation-weighted hue), darkness, height, density. Features are standardised and weighted, then KMeans with k chosen by silhouette (k=1 if silhouette < `OCR_WRITER_SILHOUETTE_MIN` or any cluster has <2 lines). `writer_id` is numbered by first appearance. This groups lines by *style on this page*; it does not identify people across documents.
5. `needs_review = confidence < OCR_MIN_CONFIDENCE`.

Frontend (`frontend/src`): Redux Toolkit slice `store/documentsSlice.ts` (async thunks), axios instance in `api/client.ts` with request interceptor (X-Request-ID, bearer token from localStorage) and response interceptor (normalises errors into `ApiError`, 401 handler injected from the store to avoid a circular import). Vite proxies `/api` to `VITE_PROXY_TARGET`. Backend has no auth yet.

Settings live in `backend/app/core/config.py` (env-driven, pydantic-settings); the compose `x-backend-env` block is where env vars are passed to backend and worker.

## Gotchas learned from running it

- Paddle 3.x CPU inference crashes with oneDNN on (`ConvertPirAttribute2RuntimeAttribute not support`); `OCR_ENABLE_MKLDNN` defaults to false. Don't flip it without testing.
- The `paddle_models` volume must be app-owned (Dockerfile creates `/home/app/.paddlex` after the pip layer so the volume inherits ownership); otherwise the worker dies with PermissionError.
- Host ports: DB publishes on `DB_PORT` (default 5440) and API on `BACKEND_PORT` (default 8000). On this dev machine other projects hold 5432/5433/8000, so a git-ignored `.env` sets `BACKEND_PORT=8010`.
- CPU speed is slow with the server models (about 16 s for 8 lines, about 106 s for a 65-line page on 16 cores). Use the mobile PP-OCRv5 models (`OCR_DET_MODEL`/`OCR_REC_MODEL`) or a GPU for throughput.
- Writer clustering over-splits printed documents (it found 2 "writers" on a typed PO); it is meant for pages that really contain several hands.

