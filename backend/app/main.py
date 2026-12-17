import logging
import time
import uuid

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware

from app.routers import documents, exports, health, job_data, operations, reconciliation, review, sales_orders, purchase_orders, po_matching, po_review
from app.config import get_settings
from app.logging_setup import configure_logging

settings = get_settings()
configure_logging(settings.log_level)
log = logging.getLogger("app.http")

app = FastAPI(title="POC API", version="0.1.0", docs_url="/docs" if settings.env != "production" else None)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["X-Request-ID"],
)


@app.middleware("http")
async def request_context(request: Request, call_next):
    request_id = request.headers.get("X-Request-ID") or uuid.uuid4().hex
    start = time.perf_counter()
    response = await call_next(request)
    response.headers["X-Request-ID"] = request_id
    log.info(
        "%s %s -> %d", request.method, request.url.path, response.status_code,
        extra={"request_id": request_id, "duration_ms": int((time.perf_counter() - start) * 1000)},
    )
    return response


app.include_router(health.router)
app.include_router(exports.router, prefix="/api/v1")  # before documents: /documents/records.csv
app.include_router(documents.router, prefix="/api/v1")
app.include_router(documents.engines_router, prefix="/api/v1")
app.include_router(job_data.router, prefix="/api/v1")
app.include_router(reconciliation.router, prefix="/api/v1")
app.include_router(review.router, prefix="/api/v1")
app.include_router(operations.router, prefix="/api/v1")
app.include_router(sales_orders.router, prefix="/api/v1")  # POC 2
app.include_router(purchase_orders.router, prefix="/api/v1")
app.include_router(po_matching.router, prefix="/api/v1")
app.include_router(po_review.router, prefix="/api/v1")
