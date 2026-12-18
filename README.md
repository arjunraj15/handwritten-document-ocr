# Handwriting OCR POC: Billing Reconciliation and PO Matching

A local-first document-AI proof of concept with two read-only pilots that share one backend, database, worker and frontend:

- **POC 1: Billing reconciliation.** Handwritten routing sheets are read with OCR, matched against the job data CSV, and any differences are raised as exceptions for a named reviewer to approve.
- **POC 2: PO matching.** Scanned customer purchase orders are read and matched against sales order data (`sales_data` CSV).

OCR runs fully locally (PaddleOCR), so documents never leave your machine. An optional local VLM workflow uses Ollama.

## Architecture

Docker Compose runs four services:

| Service | Tech | Port | Purpose |
|---|---|---|---|
| `db` | PostgreSQL 16 | `127.0.0.1:5440` | Data store and job queue |
| `backend` | FastAPI (Python 3.11) | `8000` | REST API (Swagger at `/docs`) |
| `worker` | PaddleOCR, same image as backend | none | Picks up pending documents and runs OCR |
| `frontend` | React + Vite + TypeScript | `5173` | Web UI |

---

## 1. System prerequisites

### Required

| Tool | Version | Notes |
|---|---|---|
| **Git** | any recent | To clone the repo |
| **Docker Desktop** (Windows/macOS) or **Docker Engine + Compose v2** (Linux) | Compose v2 (`docker compose`) | On Windows, use the WSL 2 backend |
| **Free disk space** | about 10 GB | Docker images (PaddlePaddle, CUDA wheels) and OCR models |
| **Internet access** | first run only | To pull images and download PaddleOCR models (about a few hundred MB) once |
| **Free ports** | 5173, 8000, 5440 | Configurable in `.env` |

Recommended: 8 GB RAM or more allocated to Docker.

### Optional

| Tool | When you need it |
|---|---|
| **NVIDIA GPU + recent NVIDIA driver** (CUDA 12.6 compatible) and the **NVIDIA Container Toolkit** | Fast OCR. The default build uses the GPU wheel. On Windows, Docker Desktop with WSL 2 plus the NVIDIA Windows driver is enough. |
| **Ollama** | Only for the VLM extraction workflow (`EXTRACTION_ENGINE=vlm`). |
| **Node.js 20+** | Only if you want to run the frontend outside Docker or run `npm run build`. |
| **Python 3.11+** | Only if you want to run the synthetic data generators outside Docker. |

> **No NVIDIA GPU?** The stack still works on CPU. See [Running on CPU only](#running-on-cpu-only) below. You must do this, otherwise the worker will fail to start because the compose file reserves a GPU.

Check your setup:

```powershell
git --version
docker --version
docker compose version
nvidia-smi          # optional: confirms the GPU driver
```

---

## 2. Clone the repository

```powershell
git clone https://github.com/arjunraj15/poc-handwriting-ocr.git
cd poc-handwriting-ocr
```

## 3. Configure the environment

Copy the example env file. Defaults work for local development, but change the database password.

```powershell
Copy-Item .env.example .env      # Windows PowerShell
```

```bash
cp .env.example .env             # macOS / Linux / Git Bash
```

Key settings in `.env`:

| Variable | Default | Meaning |
|---|---|---|
| `POSTGRES_USER` / `POSTGRES_PASSWORD` / `POSTGRES_DB` | `poc` / `change-me` / `poc` | Database credentials. Set your own password. |
| `DB_PORT` | `5440` | Host port for Postgres |
| `BACKEND_PORT` / `FRONTEND_PORT` | `8000` / `5173` | Host ports for the API and UI |
| `OCR_DEVICE` | `gpu:0` | `gpu:0` or `cpu` |
| `OCR_MIN_CONFIDENCE` | `0.80` | Lines below this are flagged for review |
| `EXTRACTION_ENGINE` | `ocr` | `ocr` or `vlm` (can also be chosen per upload in the UI) |
| `VLM_BASE_URL` / `VLM_MODEL` | `http://host.docker.internal:11434` / `qwen3-vl:4b-instruct-q4_K_M` | Local Ollama server and model |
| `INTAKE_HOST_DIR` | `./inbox` | Host folder watched by POC 1 "Fetch new documents" |
| `PO_INTAKE_HOST_DIR` | `./inbox-po` | Host folder watched by POC 2 "Fetch new documents" |
| `INTAKE_MOVE_FILES` | `false` | `true` moves files to `processed/` or `failed/` after a sync |
| `REVIEWERS` / `PO_REVIEWERS` | `Billing Reviewer` / `Order Reviewer` | Comma-separated reviewer names |

## 4. Build and run

```powershell
docker compose up --build
```

The first build is slow (large Python/Paddle dependencies). On the **first worker start**, PaddleOCR downloads its models into a Docker volume, so internet is needed once. Wait until the worker logs show it is ready.

Run in the background instead with `docker compose up --build -d` and follow logs with `docker compose logs -f worker`.

When it is up:

| What | URL |
|---|---|
| Web UI | http://localhost:5173 |
| API docs (Swagger) | http://localhost:8000/docs |
| Health check | http://localhost:8000/health |
| Postgres | `127.0.0.1:5440` (user/password from `.env`) |

Database migrations run automatically when the backend starts (`alembic upgrade head`).

### Running on CPU only

1. In `.env` set:
   ```
   OCR_DEVICE=cpu
   ```
2. Rebuild with the CPU PaddlePaddle wheel:
   ```powershell
   docker compose build --build-arg PADDLE_PKG=paddlepaddle==3.3.1 --build-arg PADDLE_INDEX=https://pypi.org/simple
   ```
3. Remove the `deploy:` GPU reservation block from the `worker` service in `docker-compose.yml` (otherwise Docker fails with "could not select device driver nvidia"). Then run `docker compose up`.

CPU OCR works but is noticeably slower.

### Optional: VLM workflow with Ollama

1. Install [Ollama](https://ollama.com) on the host.
2. Pull the model once:
   ```powershell
   ollama pull qwen3-vl:4b-instruct-q4_K_M
   ```
3. Keep Ollama running. The containers reach it at `host.docker.internal:11434`. Select the VLM engine per upload in the UI, or set `EXTRACTION_ENGINE=vlm`.

---

## 5. Try it with sample data

Everything is synthetic; every company, person and number is made up.

- **POC 1:** `synthetic_data/poc1_billing_reconciliation/`
  - `routing_sheets/`: handwritten sheets to upload
  - `job_data/`: the job data CSV exports to import
  - `expected/`: answer keys
- **POC 2:** `synthetic_data/poc2_po_matching/`
  - `purchase_orders/`: PO scans to upload
  - `sales_data/`: the sales data CSV exports to import
  - `expected/`: answer keys

Typical flow in the UI (http://localhost:5173):

1. Import the job data CSV files (POC 1) or sales data CSV files (POC 2).
2. Upload scans, or copy them into `inbox/` (POC 1) or `inbox-po/` (POC 2) and click **Fetch new documents**.
3. Wait for the worker to finish OCR.
4. Review the exceptions, then approve or correct each value as a named reviewer.
5. Export the exception report or billing summary (Excel).

Each `synthetic_data/**/SCENARIOS.md` describes what every sample document tests. To regenerate the data (optional, needs Python 3.11+):

```powershell
python -m pip install Pillow
python synthetic_data/generate.py
```

---

## 6. Common commands

```powershell
docker compose up -d                 # start in background
docker compose down                  # stop (data is kept)
docker compose down -v               # stop and DELETE all data (DB, uploads, OCR models)
docker compose restart worker        # needed after changing OCR code (worker does not auto-reload)
docker compose logs -f backend       # follow logs
docker compose run --rm backend pytest   # backend tests (uses SQLite; no Postgres or models needed)
```

Frontend without Docker (optional, needs Node 20+; the backend must be running on port 8000):

```powershell
cd frontend
npm install
npm run dev        # http://localhost:5173
npm run build      # type-check and production build
```

## 7. Troubleshooting

| Problem | Fix |
|---|---|
| `could not select device driver "nvidia"` | No GPU runtime. Follow [Running on CPU only](#running-on-cpu-only), or install the NVIDIA driver and Container Toolkit. |
| Port already in use | Change `BACKEND_PORT`, `FRONTEND_PORT` or `DB_PORT` in `.env`, then restart. |
| Documents stay `pending` | The worker is down or still downloading models. Check `docker compose logs -f worker`. |
| First run seems stuck | Model and image downloads are large; wait and check the logs. |
| Database password change has no effect | Postgres keeps the old password in its volume. Run `docker compose down -v` (deletes data) and start again. |
| VLM workflow errors | Make sure Ollama is running and the model is pulled. |
| Slow file watching on Windows | Keep the project inside the WSL 2 filesystem or accept slower hot reload. |

## 8. Project layout

```
backend/            FastAPI app, worker, alembic migrations, tests, evaluation scripts
frontend/           React + Vite UI
synthetic_data/     Generated sample documents, CSV exports and answer keys
inbox/              POC 1 watched folder (created on first run if missing)
inbox-po/           POC 2 watched folder (sample PO scans included)
docker-compose.yml  The four-service stack
.env.example        Copy to .env
CLAUDE.md           Detailed architecture and developer notes
```

For deeper architecture and pipeline details, see [CLAUDE.md](CLAUDE.md).
