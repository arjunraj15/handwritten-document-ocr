"""Job data CSV snapshots (POC 1): what the business system says about each job.

Every import is a batch. Rows are never edited or deleted one by one: a new export is a
new batch, so any reconciliation result can name the exact snapshot it was compared with.
"""
import uuid
from datetime import date, datetime, timezone

from sqlalchemy import Boolean, Date, DateTime, Float, ForeignKey, Index, Integer, String, Text, Uuid
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base
from app.models.document import JsonType, _utcnow


def as_utc(dt: datetime) -> datetime:
    """SQLite returns stored times without their zone; they were written in UTC."""
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt


class JobDataBatch(Base):
    __tablename__ = "job_data_batches"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    imported_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, index=True)
    status: Mapped[str] = mapped_column(String(20))  # ready | incomplete (a required table is missing)
    files: Mapped[list] = mapped_column(JsonType, default=list)  # [{name, table, rows, skipped}]
    counts: Mapped[dict] = mapped_column(JsonType, default=dict)  # table -> rows loaded
    issues: Mapped[list] = mapped_column(JsonType, default=list)  # [{file, line, column, message}]
    note: Mapped[str | None] = mapped_column(Text)


def _batch_fk() -> Mapped[uuid.UUID]:
    return mapped_column(ForeignKey("job_data_batches.id", ondelete="CASCADE"), index=True)


class JdJob(Base):
    __tablename__ = "jd_jobs"
    __table_args__ = (Index("ix_jd_jobs_batch_job", "batch_id", "job_no"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    batch_id: Mapped[uuid.UUID] = _batch_fk()
    job_no: Mapped[str] = mapped_column(String(20))
    customer_id: Mapped[str | None] = mapped_column(String(20))
    part_no: Mapped[str | None] = mapped_column(String(60))
    rev: Mapped[str | None] = mapped_column(String(10))
    description: Mapped[str | None] = mapped_column(Text)
    qty_ordered: Mapped[int | None] = mapped_column(Integer)
    quote_no: Mapped[str | None] = mapped_column(String(30))
    date_opened: Mapped[date | None] = mapped_column(Date)
    due_date: Mapped[date | None] = mapped_column(Date)
    billing_type: Mapped[str | None] = mapped_column(String(20))
    status: Mapped[str | None] = mapped_column(String(30))
    salesperson: Mapped[str | None] = mapped_column(String(60))


class JdOperation(Base):
    __tablename__ = "jd_operations"
    __table_args__ = (Index("ix_jd_operations_batch_job", "batch_id", "job_no"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    batch_id: Mapped[uuid.UUID] = _batch_fk()
    job_no: Mapped[str] = mapped_column(String(20))
    op_seq: Mapped[int] = mapped_column(Integer)
    op_description: Mapped[str | None] = mapped_column(String(120))
    work_center: Mapped[str | None] = mapped_column(String(20))
    est_hours: Mapped[float | None] = mapped_column(Float)


class JdTimeScan(Base):
    __tablename__ = "jd_time_scans"
    __table_args__ = (Index("ix_jd_time_scans_batch_job", "batch_id", "job_no"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    batch_id: Mapped[uuid.UUID] = _batch_fk()
    scan_id: Mapped[str] = mapped_column(String(30))
    job_no: Mapped[str] = mapped_column(String(20))
    op_seq: Mapped[int] = mapped_column(Integer)
    scan_date: Mapped[date | None] = mapped_column(Date)
    operator: Mapped[str | None] = mapped_column(String(10))
    hours: Mapped[float | None] = mapped_column(Float)
    qty_good: Mapped[int | None] = mapped_column(Integer)
    qty_scrap: Mapped[int | None] = mapped_column(Integer)
    source: Mapped[str | None] = mapped_column(String(60))


class JdOperator(Base):
    __tablename__ = "jd_operators"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    batch_id: Mapped[uuid.UUID] = _batch_fk()
    initials: Mapped[str] = mapped_column(String(10))
    name: Mapped[str | None] = mapped_column(String(80))
    department: Mapped[str | None] = mapped_column(String(60))
    inspection_stamp: Mapped[str | None] = mapped_column(String(10))  # e.g. "Q14", for inspectors


class JdCustomer(Base):
    __tablename__ = "jd_customers"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    batch_id: Mapped[uuid.UUID] = _batch_fk()
    customer_id: Mapped[str] = mapped_column(String(20))
    customer_name: Mapped[str | None] = mapped_column(String(120))
    priority_customer: Mapped[bool | None] = mapped_column(Boolean)
    billing_terms: Mapped[str | None] = mapped_column(String(40))
    salesperson: Mapped[str | None] = mapped_column(String(60))


class JdRate(Base):
    __tablename__ = "jd_rates"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    batch_id: Mapped[uuid.UUID] = _batch_fk()
    work_center: Mapped[str] = mapped_column(String(20))
    description: Mapped[str | None] = mapped_column(String(120))
    rate_per_hour_usd: Mapped[float | None] = mapped_column(Float)
    effective_from: Mapped[date | None] = mapped_column(Date)
    approved_by: Mapped[str | None] = mapped_column(String(120))


class ReconException(Base):
    """One billing exception: a sheet value that disagrees with the job data or needs a person.

    Recomputed whenever the sheet is reconciled again (new job data, re-read sheet); the
    review decision on it is Phase 5.
    """

    __tablename__ = "exceptions"
    __table_args__ = (Index("ix_exceptions_document", "document_id"), Index("ix_exceptions_severity", "severity"))

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    document_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"))
    batch_id: Mapped[uuid.UUID] = mapped_column(Uuid)  # the job data snapshot it was compared with
    position: Mapped[int] = mapped_column(Integer)
    code: Mapped[str] = mapped_column(String(40))
    severity: Mapped[str] = mapped_column(String(10))
    job_no: Mapped[str | None] = mapped_column(String(20))
    row: Mapped[int | None] = mapped_column(Integer)
    op_seq: Mapped[int | None] = mapped_column(Integer)
    field: Mapped[str] = mapped_column(String(40))
    sheet_value: Mapped[str] = mapped_column(Text, default="")
    job_data_value: Mapped[str] = mapped_column(Text, default="")
    message: Mapped[str] = mapped_column(Text)
    suggested_value: Mapped[str | None] = mapped_column(String(80))
    cell_ids: Mapped[list] = mapped_column(JsonType, default=list)
    status: Mapped[str] = mapped_column(String(20), default="open")  # open until Phase 5 review
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


class Decision(Base):
    """A named reviewer's decision on one exception. Append-only: the newest row for an
    exception's key is the one in force; older rows are the audit trail.

    Keyed by what the exception is about (document, code, row, op, field), not by the
    exception row's id, because exceptions are recomputed when a sheet is reconciled again.
    """

    __tablename__ = "decisions"
    __table_args__ = (Index("ix_decisions_document", "document_id"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    document_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"))
    code: Mapped[str] = mapped_column(String(40))
    row: Mapped[int | None] = mapped_column(Integer)
    op_seq: Mapped[int | None] = mapped_column(Integer)
    field: Mapped[str] = mapped_column(String(40))
    action: Mapped[str] = mapped_column(String(20))  # accept_sheet | accept_job_data | correct | hold | reopen
    old_value: Mapped[str] = mapped_column(Text, default="")  # sheet value when decided
    new_value: Mapped[str | None] = mapped_column(Text)  # value approved (None for hold / reopen)
    reviewer: Mapped[str] = mapped_column(String(80))
    comment: Mapped[str] = mapped_column(Text)
    batch_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)  # job data snapshot at the time
    decided_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


class SheetApproval(Base):
    """A named reviewer releasing a whole sheet to billing. Only valid while the sheet has no
    open exceptions and has not been reconciled again since."""

    __tablename__ = "sheet_approvals"
    __table_args__ = (Index("ix_sheet_approvals_document", "document_id"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    document_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"))
    reviewer: Mapped[str] = mapped_column(String(80))
    comment: Mapped[str] = mapped_column(Text, default="")
    batch_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    approved_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


class IntakeRun(Base):
    """One "Fetch new documents" run over the watched folder, with a result per file."""

    __tablename__ = "intake_runs"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    folder: Mapped[str] = mapped_column(String(500))
    kind: Mapped[str] = mapped_column(String(30), default="routing_sheet")  # routing_sheet | purchase_order
    triggered_by: Mapped[str] = mapped_column(String(80))
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, index=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    found: Mapped[int] = mapped_column(Integer, default=0)
    new: Mapped[int] = mapped_column(Integer, default=0)
    duplicates: Mapped[int] = mapped_column(Integer, default=0)
    rejected: Mapped[int] = mapped_column(Integer, default=0)
    results: Mapped[list] = mapped_column(JsonType, default=list)  # [{file, size_bytes, modified, sha256, result, reason, ...}]
