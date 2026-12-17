"""Sales order CSV import (POC 2). Read-only snapshots: import and look up, no edits."""
import uuid
from datetime import date, datetime

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile, status
from pydantic import BaseModel, ConfigDict
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import Settings, get_settings
from app.connectors.salesorders.importer import import_batch, layout
from app.connectors.salesorders.lookup import current_batch
from app.db import get_db
from app.models import SalesOrderBatch, SoLine
from app.models.job_data import as_utc

router = APIRouter(prefix="/sales-orders", tags=["sales orders"])

MAX_FILES = 5


class BatchSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    imported_at: datetime
    status: str
    counts: dict[str, int]
    files: list[dict]
    issue_count: int = 0
    current: bool = False
    note: str | None = None


class BatchDetail(BatchSummary):
    issues: list[dict]


class BatchList(BaseModel):
    current_id: uuid.UUID | None
    layout: dict  # what the file needs, for the upload screen
    items: list[BatchSummary]


class LineOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    quote_id: str
    line_no: int
    part_no: str
    qty: int
    unit_price: float
    requested_date: date | None
    terms: str | None


class QuoteOut(BaseModel):
    quote_id: str
    lines: int
    total: float
    terms: str | None
    first_date: date | None


class QuoteDetail(QuoteOut):
    batch_id: uuid.UUID
    items: list[LineOut]


def _summary(b: SalesOrderBatch, current_id, cls=BatchSummary):
    extra = {"issues": b.issues} if cls is BatchDetail else {}
    return cls(id=b.id, imported_at=as_utc(b.imported_at), status=b.status, counts=b.counts, files=b.files,
               issue_count=len(b.issues), current=b.id == current_id, note=b.note, **extra)


@router.post("/import", response_model=BatchDetail, status_code=status.HTTP_201_CREATED)
async def import_sales_orders(
    files: list[UploadFile] = File(..., description="the sales order CSV"),
    note: str | None = Form(None, max_length=500),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
):
    """Store the uploaded CSV as a new snapshot. Bad rows are reported and skipped."""
    if len(files) > MAX_FILES:
        raise HTTPException(422, f"at most {MAX_FILES} files per import")
    loaded = []
    for f in files:
        data = await f.read(settings.max_upload_bytes + 1)
        if len(data) > settings.max_upload_bytes:
            raise HTTPException(413, f"{f.filename} is larger than {settings.max_upload_bytes // (1024 * 1024)} MB")
        loaded.append((f.filename or "file.csv", data))
    batch = import_batch(db, loaded, note.strip() if note and note.strip() else None)
    cur = current_batch(db)
    return _summary(batch, cur.id if cur else None, BatchDetail)


@router.get("/batches", response_model=BatchList)
def list_batches(limit: int = Query(20, ge=1, le=100), db: Session = Depends(get_db)):
    cur = current_batch(db)
    cur_id = cur.id if cur else None
    rows = db.scalars(select(SalesOrderBatch).order_by(SalesOrderBatch.imported_at.desc()).limit(limit)).all()
    return BatchList(current_id=cur_id, layout=layout(), items=[_summary(b, cur_id) for b in rows])


@router.get("/batches/{batch_id}", response_model=BatchDetail)
def get_batch(batch_id: uuid.UUID, db: Session = Depends(get_db)):
    b = db.get(SalesOrderBatch, batch_id)
    if b is None:
        raise HTTPException(404, "batch not found")
    cur = current_batch(db)
    return _summary(b, cur.id if cur else None, BatchDetail)


def _lines(db: Session, batch_id) -> list[SoLine]:
    return list(db.scalars(select(SoLine).where(SoLine.batch_id == batch_id).order_by(SoLine.quote_id, SoLine.line_no)))


@router.get("/quotes", response_model=list[QuoteOut])
def list_quotes(db: Session = Depends(get_db)):
    """Every quote in the snapshot in use, with line count and order total."""
    cur = current_batch(db)
    if cur is None:
        return []
    out: dict[str, list[SoLine]] = {}
    for r in _lines(db, cur.id):
        out.setdefault(r.quote_id, []).append(r)
    return [QuoteOut(quote_id=q, lines=len(ls), total=round(sum(x.qty * x.unit_price for x in ls), 2),
                     terms=next((x.terms for x in ls if x.terms), None),
                     first_date=min((x.requested_date for x in ls if x.requested_date), default=None))
            for q, ls in out.items()]


@router.get("/quotes/{quote_id}", response_model=QuoteDetail)
def get_quote(quote_id: str, db: Session = Depends(get_db)):
    cur = current_batch(db)
    ls = [r for r in _lines(db, cur.id) if r.quote_id == quote_id.strip().upper()] if cur else []
    if not ls:
        raise HTTPException(404, "quote not in the sales orders in use")
    return QuoteDetail(batch_id=cur.id, quote_id=ls[0].quote_id, lines=len(ls),
                       total=round(sum(x.qty * x.unit_price for x in ls), 2), terms=next((x.terms for x in ls if x.terms), None),
                       first_date=min((x.requested_date for x in ls if x.requested_date), default=None),
                       items=[LineOut.model_validate(x) for x in ls])


@router.get("/lines", response_model=list[LineOut])
def list_lines(q: str | None = Query(None, description="quote id or part number contains"),
               limit: int = Query(500, ge=1, le=5000), db: Session = Depends(get_db)):
    cur = current_batch(db)
    if cur is None:
        return []
    needle = (q or "").strip().upper()
    rows = [r for r in _lines(db, cur.id) if not needle or needle in r.quote_id or needle in r.part_no]
    return [LineOut.model_validate(r) for r in rows[:limit]]
