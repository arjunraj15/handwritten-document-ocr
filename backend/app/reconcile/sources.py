"""Building engine inputs: a sheet (from a sheet record or from ground truth) and job facts."""
from __future__ import annotations

import uuid
from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import JdJob, JdOperation, JdTimeScan
from app.reconcile.model import (
    AMBIGUOUS,
    CORRECTION,
    LOW_CONTRAST,
    SMUDGED,
    UNSURE,
    JobFacts,
    OpFact,
    RowIn,
    ScanFact,
    SheetIn,
    Val,
)
from app.routing.record import parse, parse_hours, parse_int

ROW_FIELDS = ("op_seq", "date", "operator", "hours", "qty_good", "qty_scrap")
WORKED_FIELDS = ("date", "operator", "hours", "qty_good", "qty_scrap")

# Cell / record flags -> the engine's reading doubts.
FLAG_DOUBT = {
    "lookalike_fixed": AMBIGUOUS,
    "vlm_unclear": AMBIGUOUS,
    "low_contrast": LOW_CONTRAST,
    "struck_through": CORRECTION,
    "correction": CORRECTION,
    "smudged": SMUDGED,
}


# ---------------------------------------------------------------------------------------
# From a sheet record (the normal path: OCR or VLM output)
# ---------------------------------------------------------------------------------------
def _val_from_record(v: dict | None) -> Val:
    if not v:
        return Val()
    doubts = {FLAG_DOUBT[f] for f in v.get("flags", []) if f in FLAG_DOUBT}
    if v.get("needs_review") and not doubts:
        doubts.add(UNSURE)
    return Val(v.get("value"), v.get("text") or "", doubts, v.get("cell_id"))


def sheet_from_record(record: dict) -> SheetIn:
    job = record["job"]
    jv = _val_from_record(job.get("job_no"))
    # "not in the job data" is the engine's own finding, not a reading doubt
    rows = []
    for op in record["operations"]:
        vals = {f: _val_from_record(op.get(f)) for f in ROW_FIELDS}
        rows.append(RowIn(op["row"], **vals, worked=bool(op.get("worked")),
                          work_center=_val_from_record(op.get("work_center"))))
    return SheetIn(record.get("file") or "", jv, job.get("part_no", {}).get("value"),
                   job.get("qty_ordered", {}).get("value"), rows)


# ---------------------------------------------------------------------------------------
# From ground truth (the answer-key test: what was really written, no OCR involved)
# ---------------------------------------------------------------------------------------
def _val_from_gt(f: dict | None, received: date) -> Val:
    if not f:
        return Val()
    text = str(f.get("written_as") if f.get("written_as") is not None else f.get("value") or "")
    doubts = {FLAG_DOUBT[x] for x in (f.get("flags") or []) if x in FLAG_DOUBT}
    value = f.get("value")
    name = f["field"]
    if name in ("hours", "qty_good", "qty_scrap") and value is not None:
        # written differently from what it means, and not just a unit ("12O" for 120, "l.7" for 1.7)
        read = parse_hours(text) if name == "hours" else parse_int(text)
        if read is None or abs(float(read) - float(value)) > 1e-9:
            doubts.add(AMBIGUOUS)
    if name in ("date",) and value is not None:
        value = parse(name, text, received) or value
    return Val(value, text, doubts)


def sheet_from_ground_truth(gt: dict, received: date) -> SheetIn:
    head = {f["field"]: f for f in gt["fields"] if f.get("row") is None}
    by_row: dict[int, dict[str, dict]] = {}
    for f in gt["fields"]:
        if f.get("row") is not None:
            by_row.setdefault(f["row"], {})[f["field"]] = f
    rows = []
    for r in sorted(by_row):
        fields = by_row[r]
        if "hours_struck" in fields and "hours" in fields:
            fields["hours"] = {**fields["hours"], "flags": list(fields["hours"].get("flags") or []) + ["correction"]}
        vals = {name: _val_from_gt(fields.get(name), received) for name in ROW_FIELDS}
        if vals["op_seq"].value is not None:
            vals["op_seq"].value = int(vals["op_seq"].value)
        worked = any(fields.get(name) and fields[name].get("source") == "handwritten" for name in WORKED_FIELDS)
        rows.append(RowIn(r, **vals, worked=worked, work_center=_val_from_gt(fields.get("work_center"), received)))
    qty = head.get("qty_ordered", {}).get("value")
    return SheetIn(gt["file"].split("/")[-1], _val_from_gt(head.get("job_no"), received),
                   head.get("part_no", {}).get("value"), int(qty) if qty not in (None, "") else None, rows)


# ---------------------------------------------------------------------------------------
# Job facts from the job data snapshot
# ---------------------------------------------------------------------------------------
class JobDataFinder:
    """Loads one job (with operations and time scans) from a snapshot, caching per job."""

    def __init__(self, db: Session, batch_id: uuid.UUID):
        self.db, self.batch_id = db, batch_id
        self._cache: dict[str, JobFacts | None] = {}

    def __call__(self, job_no: str) -> JobFacts | None:
        if job_no not in self._cache:
            self._cache[job_no] = self._load(job_no)
        return self._cache[job_no]

    def _load(self, job_no: str) -> JobFacts | None:
        b = self.batch_id
        job = self.db.scalars(select(JdJob).where(JdJob.batch_id == b, JdJob.job_no == job_no)).first()
        if job is None:
            return None
        ops = {o.op_seq: OpFact(o.op_seq, o.op_description, o.work_center, o.est_hours)
               for o in self.db.scalars(select(JdOperation).where(JdOperation.batch_id == b, JdOperation.job_no == job_no))}
        scans = [ScanFact(s.scan_id, s.op_seq, s.scan_date, s.operator, s.hours, s.qty_good, s.qty_scrap)
                 for s in self.db.scalars(select(JdTimeScan).where(JdTimeScan.batch_id == b, JdTimeScan.job_no == job_no)
                                          .order_by(JdTimeScan.op_seq, JdTimeScan.scan_date))]
        return JobFacts(job.job_no, job.part_no, job.qty_ordered, ops, scans)


__all__ = ["sheet_from_record", "sheet_from_ground_truth", "JobDataFinder", "SMUDGED", "UNSURE"]
