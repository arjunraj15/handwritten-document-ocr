"""Read side of the job data snapshot: which batch is current, and lookups for one sheet."""
from __future__ import annotations

import re
import uuid
from dataclasses import dataclass, field
from datetime import date
from difflib import SequenceMatcher

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import JdJob, JdOperation, JdOperator, JobDataBatch
from app.models.job_data import as_utc


def current_batch(db: Session) -> JobDataBatch | None:
    """The newest batch that has every table the comparison needs."""
    return db.scalars(
        select(JobDataBatch).where(JobDataBatch.status == "ready").order_by(JobDataBatch.imported_at.desc()).limit(1)
    ).first()


@dataclass
class JobInfo:
    job_no: str
    customer_id: str | None
    part_no: str | None
    qty_ordered: int | None
    date_opened: date | None
    due_date: date | None
    status: str | None
    op_seqs: list[int] = field(default_factory=list)


_DIGIT_LOOKALIKES = str.maketrans({"O": "0", "D": "0", "Q": "0", "I": "1", "L": "1", "S": "5", "Z": "2", "B": "8"})


@dataclass
class JobDataView:
    """What the sheet record needs from one batch."""

    batch_id: uuid.UUID
    imported_at: str
    jobs: dict[str, JobInfo]
    operators: dict[str, str]  # initials -> name
    stamps: dict[str, str] = field(default_factory=dict)  # inspection stamp -> initials

    def match_person(self, written: str) -> tuple[str | None, str | None]:
        """Who wrote this: (initials, how) or (None, None).

        how: "initials" (already initials), "stamp" (an inspection stamp), "name" (the surname, and
        the first initial if written, match exactly one person), "near" (one person's surname is one
        or two letters off, e.g. a misread "Kowalskl"; the caller sends it to review).
        """
        w = (written or "").strip()
        up = w.replace(".", "").replace(" ", "").upper()
        if up in self.operators:
            return up, "initials"
        if up in self.stamps:
            return self.stamps[up], "stamp"
        if len(up) >= 2 and up[0].isalpha():  # a stamp with a look-alike digit: "QI4", "QO9"
            fixed = up[0] + up[1:].translate(_DIGIT_LOOKALIKES)
            if fixed != up and fixed in self.stamps:
                return self.stamps[fixed], "near"
        words = [x for x in re.split(r"[ .]+", w.lower()) if x]
        if not words or len(words[-1]) < 2:
            return None, None
        surname, first = words[-1], (words[0][0] if len(words) > 1 else None)
        people = [(ini, (name or "").lower().split()) for ini, name in self.operators.items()]
        people = [(ini, n) for ini, n in people if n and (first is None or n[0][0] == first)]
        full = [ini for ini, n in people if [x.strip(".") for x in n] == words]
        if len(full) == 1:
            return full[0], "name"
        exact = [ini for ini, n in people if n[-1] == surname]
        if len(exact) == 1:
            return exact[0], "name"
        if exact:
            return None, None  # two people fit: do not guess
        near = [ini for ini, n in people if SequenceMatcher(None, n[-1], surname).ratio() >= 0.8]
        return (near[0], "near") if len(near) == 1 else (None, None)

    def suggest(self, job_no: str, part_no: str | None = None, qty: int | None = None, limit: int = 3) -> list[dict]:
        """Jobs one slip away from `job_no` (one digit wrong, two swapped, one missing or extra).

        Ranked by how much else agrees with the sheet (part no., quantity ordered); open jobs first.
        """
        out = []
        for j in self.jobs.values():
            slip = _slip(job_no, j.job_no)
            if not slip:
                continue
            agree = [w for w, ok in (("part no.", part_no and j.part_no and part_no.upper() == j.part_no.upper()),
                                     ("qty ordered", qty is not None and qty == j.qty_ordered)) if ok]
            out.append((-len(agree), j.status == "Closed", j.job_no,
                        {"job_no": j.job_no, "reason": slip + (f"; same {' and '.join(agree)}" if agree else "")}))
        return [o[-1] for o in sorted(out)[:limit]]


def _slip(a: str, b: str) -> str | None:
    if a == b:
        return None
    if len(a) == len(b):
        diff = [i for i in range(len(a)) if a[i] != b[i]]
        if len(diff) == 1:
            return f"one digit differs ({a[diff[0]]} vs {b[diff[0]]})"
        if len(diff) == 2 and diff[1] == diff[0] + 1 and a[diff[0]] == b[diff[1]] and a[diff[1]] == b[diff[0]]:
            return "two digits swapped"
        return None
    if abs(len(a) - len(b)) == 1:
        short, long_ = sorted((a, b), key=len)
        if any(long_[:i] + long_[i + 1:] == short for i in range(len(long_))):
            return "one digit missing or extra"
    return None


def load_view(db: Session, batch: JobDataBatch | None = None) -> JobDataView | None:
    batch = batch or current_batch(db)
    if batch is None:
        return None
    jobs = {
        j.job_no: JobInfo(j.job_no, j.customer_id, j.part_no, j.qty_ordered, j.date_opened, j.due_date, j.status)
        for j in db.scalars(select(JdJob).where(JdJob.batch_id == batch.id))
    }
    for op in db.scalars(select(JdOperation).where(JdOperation.batch_id == batch.id).order_by(JdOperation.op_seq)):
        if op.job_no in jobs:
            jobs[op.job_no].op_seqs.append(op.op_seq)
    staff = list(db.scalars(select(JdOperator).where(JdOperator.batch_id == batch.id)))
    operators = {o.initials: o.name or "" for o in staff}
    stamps = {o.inspection_stamp: o.initials for o in staff if o.inspection_stamp}
    return JobDataView(batch.id, as_utc(batch.imported_at).isoformat(), jobs, operators, stamps)


def load_rates(db: Session, batch_id: uuid.UUID, on: date | None = None) -> dict[str, float]:
    """Hourly rate per work centre: the newest rate already in effect on `on` (default today)."""
    from app.models import JdRate

    on = on or date.today()
    best: dict[str, tuple[date, float]] = {}
    for r in db.scalars(select(JdRate).where(JdRate.batch_id == batch_id)):
        start = r.effective_from or date.min
        if r.rate_per_hour_usd is None or start > on:
            continue
        if r.work_center not in best or start >= best[r.work_center][0]:
            best[r.work_center] = (start, r.rate_per_hour_usd)
    return {wc: rate for wc, (_, rate) in best.items()}
