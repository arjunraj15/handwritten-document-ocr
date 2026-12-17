"""Phase 5 billing summary: one line per job + operation, after the reviewer's decisions.

    sheet hours     everything written on the sheet for the op (duplicates included)
    job data hours  the op's summed time scans (blank when there are none)
    approved hours  the sheet's hours, row by row (a duplicate row counts 0), replaced where a
                    reviewer decided a value: per row (MISSING_VALUE, CORRECTION_ON_SHEET, ...)
                    or for the whole op (HOURS_MISMATCH, MISSED_SCAN, MULTI_DAY_SPLIT, ...).
                    An op that is only in the job data (MISSING_ON_ROUTING), and a crossed-out and
                    rewritten cell (OCR may read "4.5 5.0" as 455), bill 0 until decided.
    status          HOLD if a reviewer put an exception on it on hold; REVIEW while any WARN or
                    ERROR exception on the op (or on the whole job) is undecided; READY otherwise.

Pure functions: no database, so the answer-key test can drive them directly.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime

from app.reconcile.engine import split_duplicates
from app.reconcile.model import CORRECTION, JobFacts, SheetIn
from app.routing.record import parse_hours

# Exceptions whose decided value is the hours for the whole operation (the rest are per row).
OP_LEVEL = {"HOURS_MISMATCH", "MISSED_SCAN", "MISSING_IN_JOB_DATA", "MISSING_ON_ROUTING", "MULTI_DAY_SPLIT",
            "IMPLAUSIBLE_HOURS"}
OPEN_ACTIONS = (None, "reopen")
VALUE_ACTIONS = ("accept_sheet", "accept_job_data", "correct")


@dataclass
class ExcState:
    """An exception and the decision in force on it (if any)."""

    code: str
    severity: str
    row: int | None
    op_seq: int | None
    field: str
    action: str | None = None
    value: str | None = None
    decided_at: datetime | None = None
    reviewer: str | None = None

    @property
    def open(self) -> bool:
        return self.action in OPEN_ACTIONS

    @property
    def job_level(self) -> bool:
        return self.row is None and self.op_seq is None


@dataclass
class BillingLine:
    job: str  # "48213", or "48201 (sheet says 48210)", or "48210 (not in job data)"
    job_no: str | None  # the job billed (None when not resolved yet)
    op_seq: int
    work_center: str
    sheet_hours: float
    job_data_hours: float | None
    approved_hours: float
    rate: float | None
    amount: float | None
    status: str
    codes: list[str] = field(default_factory=list)
    first_row: int | None = None


def _hours(value: str | None) -> float | None:
    if value is None:
        return None
    return parse_hours(str(value))


def _decided_value(states: list[ExcState]) -> float | None:
    decided = [s for s in states if s.action in VALUE_ACTIONS and _hours(s.value) is not None]
    if not decided:
        return None
    latest = max(decided, key=lambda s: s.decided_at or datetime.min)
    return _hours(latest.value)


def billing_lines(sheet: SheetIn, job: JobFacts | None, exceptions: list[ExcState], rates: dict[str, float],
                  sheet_job_no: str, override: str | None = None) -> list[BillingLine]:
    if job is None:
        label, billed = f"{sheet_job_no or '?'} (not in job data)", None
    elif job.job_no != sheet_job_no:
        label, billed = f"{job.job_no} (sheet says {sheet_job_no})", job.job_no
    else:
        label, billed = job.job_no, job.job_no

    worked = [r for r in sheet.rows if r.worked and isinstance(r.op_seq.value, int)]
    _, dupes = split_duplicates(worked)
    dupe_rows = {r.row for r, _ in dupes}
    ops: dict[int, list] = {}
    for r in worked:
        ops.setdefault(r.op_seq.value, []).append(r)
    first_row = {op: rows[0].row for op, rows in ops.items()}
    for e in exceptions:  # ops only the job data has (MISSING_ON_ROUTING)
        if e.op_seq is not None and e.op_seq not in ops and e.field == "hours":
            ops[e.op_seq] = []
            first_row[e.op_seq] = e.row if e.row is not None else 10_000 + e.op_seq
    job_level = [e for e in exceptions if e.job_level]

    lines = []
    for op in sorted(ops, key=lambda o: first_row[o]):
        rows = ops[op]
        mine = [e for e in exceptions if e.op_seq == op]
        sheet_h = round(sum(r.hours.value or 0 for r in rows), 4)
        scans = job.scans_for(op) if job else []
        jd_h = round(sum(s.hours or 0 for s in scans), 4) if scans else None

        approved = 0.0
        for r in rows:
            row_states = [e for e in mine if e.row == r.row and e.field == "hours" and e.code not in OP_LEVEL]
            v = _decided_value(row_states)
            if v is None:
                v = 0.0 if r.row in dupe_rows or CORRECTION in r.hours.doubts else (r.hours.value or 0.0)
            approved += v
        op_value = _decided_value([e for e in mine if e.field == "hours" and e.code in OP_LEVEL])
        if op_value is not None:
            approved = op_value
        approved = round(approved, 4)

        wc = ""
        if job and op in job.ops and job.ops[op].work_center:
            wc = job.ops[op].work_center
        elif rows and rows[0].work_center.value:
            wc = str(rows[0].work_center.value).strip().upper()
        rate = rates.get(wc)
        relevant = mine + job_level
        if any(e.action == "hold" for e in relevant):
            status = "HOLD"
        elif any(e.open and e.severity != "INFO" for e in relevant):
            status = "REVIEW"
        else:
            status = "READY"
        codes = list(dict.fromkeys(e.code for e in relevant))
        lines.append(BillingLine(label, billed, op, wc, sheet_h, jd_h, approved, rate,
                                 round(approved * rate, 2) if rate is not None else None, status, codes,
                                 first_row[op] if first_row[op] < 10_000 else None))
    return lines
