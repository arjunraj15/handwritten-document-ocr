"""Job data CSV import (POC 1, Phase 3). Read-only snapshots: import and look up, no edits."""
import uuid
from datetime import date, datetime

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile, status
from pydantic import BaseModel, ConfigDict
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import Settings, get_settings
from app.db import get_db
from app.models import JdCustomer, JdJob, JdOperation, JdTimeScan, JobDataBatch
from app.models.job_data import as_utc
from app.connectors.jobdata.importer import TABLES, combined_layout, import_batch
from app.connectors.jobdata.lookup import current_batch, load_rates

router = APIRouter(prefix="/job-data", tags=["job data"])

MAX_FILES = 20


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
    tables: list[dict]  # what each table needs, for the upload screen
    items: list[BatchSummary]


class OperationOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    op_seq: int
    op_description: str | None
    work_center: str | None
    est_hours: float | None
    rate_per_hour: float | None = None  # from the rate card, for this op's work centre


class ScanOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    scan_id: str
    op_seq: int
    scan_date: date | None
    operator: str | None
    hours: float | None
    qty_good: int | None
    qty_scrap: int | None
    source: str | None


class JobOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    batch_id: uuid.UUID
    job_no: str
    customer_id: str | None
    part_no: str | None
    rev: str | None
    description: str | None
    qty_ordered: int | None
    quote_no: str | None
    date_opened: date | None
    due_date: date | None
    billing_type: str | None
    status: str | None
    salesperson: str | None
    customer_name: str | None = None
    priority_customer: bool | None = None
    billing_terms: str | None = None
    operations: list[OperationOut] = []
    time_scans: list[ScanOut] = []


def _summary(b: JobDataBatch, current_id: uuid.UUID | None, cls=BatchSummary):
    extra = {"issues": b.issues} if cls is BatchDetail else {}
    return cls(id=b.id, imported_at=as_utc(b.imported_at), status=b.status, counts=b.counts, files=b.files,
               issue_count=len(b.issues), current=b.id == current_id, note=b.note, **extra)


@router.post("/import", response_model=BatchDetail, status_code=status.HTTP_201_CREATED)
async def import_job_data(
    files: list[UploadFile] = File(..., description="the job data CSVs, all in one import"),
    note: str | None = Form(None, max_length=500),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
):
    """Store the uploaded CSVs as a new snapshot. Bad rows are reported and skipped."""
    if len(files) > MAX_FILES:
        raise HTTPException(422, f"at most {MAX_FILES} files per import")
    loaded = []
    for f in files:
        data = await f.read(settings.max_upload_bytes + 1)
        if len(data) > settings.max_upload_bytes:
            raise HTTPException(413, f"{f.filename} exceeds {settings.max_upload_mb} MB")
        loaded.append(((f.filename or "upload.csv")[:255], data))
    batch = import_batch(db, loaded, note)
    return _summary(batch, getattr(current_batch(db), "id", None), BatchDetail)


@router.get("/batches", response_model=BatchList)
def list_batches(limit: int = Query(20, ge=1, le=100), db: Session = Depends(get_db)):
    cur = current_batch(db)
    cur_id = cur.id if cur else None
    items = db.scalars(select(JobDataBatch).order_by(JobDataBatch.imported_at.desc()).limit(limit)).all()
    tables = [{"table": t.table, "needed": t.needed, "required_columns": [c.name for c in t.columns if c.required],
               "columns": [c.name for c in t.columns]} for t in TABLES] + [combined_layout()]
    return BatchList(current_id=cur_id, tables=tables, items=[_summary(b, cur_id) for b in items])


@router.get("/batches/{batch_id}", response_model=BatchDetail)
def get_batch(batch_id: uuid.UUID, db: Session = Depends(get_db)):
    b = db.get(JobDataBatch, batch_id)
    if b is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "batch not found")
    return _summary(b, getattr(current_batch(db), "id", None), BatchDetail)


@router.get("/jobs/{job_no}", response_model=JobOut)
def get_job(job_no: str, batch: uuid.UUID | None = Query(None, description="default: the current snapshot"),
            db: Session = Depends(get_db)):
    """One job with its operations and time scans, as the snapshot has it."""
    batch_id = batch or getattr(current_batch(db), "id", None)
    if batch_id is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "no job data has been imported")
    key = job_no.strip().upper()
    job = db.scalars(select(JdJob).where(JdJob.batch_id == batch_id, JdJob.job_no == key)).first()
    if job is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"job {key} is not in this snapshot")
    ops = db.scalars(select(JdOperation).where(JdOperation.batch_id == batch_id, JdOperation.job_no == key)
                     .order_by(JdOperation.op_seq)).all()
    scans = db.scalars(select(JdTimeScan).where(JdTimeScan.batch_id == batch_id, JdTimeScan.job_no == key)
                       .order_by(JdTimeScan.op_seq, JdTimeScan.scan_date)).all()
    out = JobOut.model_validate(job)
    cust = db.scalars(select(JdCustomer).where(JdCustomer.batch_id == batch_id,
                                               JdCustomer.customer_id == job.customer_id)).first()
    if cust is not None:
        out.customer_name, out.priority_customer, out.billing_terms = (cust.customer_name, cust.priority_customer,
                                                                       cust.billing_terms)
    rates = load_rates(db, batch_id)
    out.operations = [OperationOut.model_validate(o).model_copy(update={"rate_per_hour": rates.get(o.work_center or "")})
                      for o in ops]
    out.time_scans = [ScanOut.model_validate(s) for s in scans]
    return out


# ---------------------------------------------------------------------------------------
# Browsing the snapshot in use: every job, operator, customer and rate
# ---------------------------------------------------------------------------------------
class JobRow(BaseModel):
    job_no: str
    customer_id: str | None
    customer_name: str | None
    priority_customer: bool | None
    part_no: str | None
    rev: str | None
    description: str | None
    qty_ordered: int | None
    date_opened: date | None
    due_date: date | None
    status: str | None
    billing_type: str | None
    operations: int
    est_hours: float
    time_scans: int
    scan_hours: float
    sheets: int  # routing sheets received for this job (by the number on the sheet, or the reviewer's pick)


def _batch_or_404(db: Session, batch: uuid.UUID | None) -> uuid.UUID:
    batch_id = batch or getattr(current_batch(db), "id", None)
    if batch_id is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "no job data has been imported")
    return batch_id


@router.get("/jobs", response_model=list[JobRow])
def list_jobs(batch: uuid.UUID | None = Query(None, description="default: the current snapshot"),
              db: Session = Depends(get_db)):
    """Every job in the snapshot, with totals from its operations and time scans."""
    from app.models import Document, SheetCell

    batch_id = _batch_or_404(db, batch)
    customers = {c.customer_id: c for c in db.scalars(select(JdCustomer).where(JdCustomer.batch_id == batch_id))}
    ops: dict[str, list] = {}
    for o in db.scalars(select(JdOperation).where(JdOperation.batch_id == batch_id)):
        ops.setdefault(o.job_no, []).append(o)
    scans: dict[str, list] = {}
    for s in db.scalars(select(JdTimeScan).where(JdTimeScan.batch_id == batch_id)):
        scans.setdefault(s.job_no, []).append(s)
    sheets: dict[str, int] = {}
    rows = db.execute(select(Document.id, Document.job_no_override, SheetCell.text)
                      .join(SheetCell, (SheetCell.document_id == Document.id) & (SheetCell.field == "job_no"))
                      .where(Document.document_type == "routing_sheet")).all()
    for _, override, text in rows:
        key = (override or "".join((text or "").split())).upper()
        if key:
            sheets[key] = sheets.get(key, 0) + 1
    out = []
    for j in db.scalars(select(JdJob).where(JdJob.batch_id == batch_id).order_by(JdJob.job_no)):
        c = customers.get(j.customer_id or "")
        jo, js = ops.get(j.job_no, []), scans.get(j.job_no, [])
        out.append(JobRow(
            job_no=j.job_no, customer_id=j.customer_id, customer_name=c.customer_name if c else None,
            priority_customer=c.priority_customer if c else None, part_no=j.part_no, rev=j.rev,
            description=j.description, qty_ordered=j.qty_ordered, date_opened=j.date_opened, due_date=j.due_date,
            status=j.status, billing_type=j.billing_type, operations=len(jo),
            est_hours=round(sum(o.est_hours or 0 for o in jo), 2), time_scans=len(js),
            scan_hours=round(sum(s.hours or 0 for s in js), 2), sheets=sheets.get(j.job_no, 0)))
    return out


@router.get("/operators")
def list_operators(batch: uuid.UUID | None = None, db: Session = Depends(get_db)) -> list[dict]:
    from app.models import JdOperator

    batch_id = _batch_or_404(db, batch)
    return [{"initials": o.initials, "name": o.name, "department": o.department, "inspection_stamp": o.inspection_stamp}
            for o in db.scalars(select(JdOperator).where(JdOperator.batch_id == batch_id).order_by(JdOperator.initials))]


@router.get("/customers")
def list_customers(batch: uuid.UUID | None = None, db: Session = Depends(get_db)) -> list[dict]:
    batch_id = _batch_or_404(db, batch)
    return [{"customer_id": c.customer_id, "customer_name": c.customer_name, "priority_customer": c.priority_customer,
             "billing_terms": c.billing_terms, "salesperson": c.salesperson}
            for c in db.scalars(select(JdCustomer).where(JdCustomer.batch_id == batch_id).order_by(JdCustomer.customer_id))]


@router.get("/rates")
def list_rates(batch: uuid.UUID | None = None, db: Session = Depends(get_db)) -> list[dict]:
    from app.models import JdRate

    batch_id = _batch_or_404(db, batch)
    return [{"work_center": r.work_center, "description": r.description, "rate_per_hour_usd": r.rate_per_hour_usd,
             "effective_from": r.effective_from, "approved_by": r.approved_by}
            for r in db.scalars(select(JdRate).where(JdRate.batch_id == batch_id)
                                .order_by(JdRate.work_center, JdRate.effective_from))]
