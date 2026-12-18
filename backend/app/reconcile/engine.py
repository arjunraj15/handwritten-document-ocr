"""Phase 4 rules engine: one routing sheet against one job from the job data.

Order of work:
1. Find the job. Not found -> JOB_NOT_FOUND with near matches, and the rows are not
   reconciled (they would be compared with the wrong job). Found but the number was hard
   to read -> JOB_REF_UNCLEAR, and reconciling continues.
2. Per row: reading doubts (AMBIGUOUS_CHARACTER, LOW_CONTRAST_INK, CORRECTION_ON_SHEET),
   UNIT_NORMALIZED, MISSING_VALUE. Repeated rows -> DUPLICATE_ENTRY (billed once, left out
   of the totals below).
3. Per operation (rows grouped by op seq): MISSING_IN_JOB_DATA, MISSED_SCAN, HOURS_MISMATCH
   and QTY_MISMATCH against the summed time scans, IMPLAUSIBLE_HOURS, MULTI_DAY_SPLIT.
4. Operations with time scans but no filled-in row -> MISSING_ON_ROUTING.
Jobs in the job data without a sheet are never looked at, so they raise nothing.

Each rule is a small function so it can be tested and changed on its own once the Phase 0
rules are signed off. Tolerances are module constants for the same reason.
"""
from __future__ import annotations

import re
from collections import OrderedDict
from typing import Callable

from app.reconcile.model import (
    AMBIGUOUS,
    CORRECTION,
    LOW_CONTRAST,
    SMUDGED,
    UNSURE,
    Finding,
    JobFacts,
    RowIn,
    SheetIn,
    Val,
)

HOURS_TOLERANCE = 0.05  # sheet vs summed scans, per operation (Phase 0 to confirm)
MAX_HOURS_PER_DAY = 12.0  # one row, one operation, one day
EST_LOW, EST_HIGH = 0.25, 3.0  # operation total outside this share of the estimate is implausible
CHECKED_FIELDS = ("hours", "qty_good", "qty_scrap")  # numeric fields where a misread costs money
REQUIRED_FIELDS = ("date", "operator", "hours", "qty_good")  # a worked row must have these

JobFinder = Callable[[str], JobFacts | None]
Suggester = Callable[[str, str | None, int | None], list[dict]]


def _fmt(v: object) -> str:
    if v is None:
        return ""
    if isinstance(v, float):
        return f"{v:g}"
    return str(v)


def _sum(values: list) -> float:
    return round(sum(values), 4)


def reconcile(sheet: SheetIn, find_job: JobFinder, suggest: Suggester | None = None,
              job_override: str | None = None) -> list[Finding]:
    """`job_override`: the job a reviewer decided this sheet belongs to. The job-number
    finding is still raised (it is the record of why), and the rows are reconciled against
    that job instead of the number on the sheet."""
    out: list[Finding] = []
    job_text = (sheet.job_no.text or _fmt(sheet.job_no.value)).strip()
    job_no = "".join(job_text.split()).upper()
    job = find_job(job_no) if job_no else None

    if job is None:
        out += rule_job_not_found(sheet, job_no, suggest)
        job = find_job(job_override.strip().upper()) if job_override else None
        if job is None:
            return out
    elif sheet.job_no.doubts:
        out.append(Finding("JOB_REF_UNCLEAR", job.job_no, None, None, "job_no", job_text, job.job_no,
                           f"Job number was hard to read ({', '.join(sorted(sheet.job_no.doubts))}). It matches job "
                           f"{job.job_no}; confirm from the part no. and customer.", job.job_no,
                           _ids(sheet.job_no)))

    worked = [r for r in sheet.rows if r.worked]
    for r in worked:
        out += rule_reading_doubts(job.job_no, r)
        out += rule_unit_normalized(job.job_no, r)
        out += rule_missing_value(job.job_no, r, job)
    kept, dupes = split_duplicates(worked)
    for r, first in dupes:
        out.append(Finding("DUPLICATE_ENTRY", job.job_no, r.row, _op(r), "hours", _fmt(r.hours.value), _fmt(r.hours.value),
                           f"Same operation, date, operator, hours and quantity as row {first.row}. Bill it once.",
                           "0", _ids(r.hours)))

    by_op: OrderedDict[int, list[RowIn]] = OrderedDict()
    for r in kept:
        if _op(r) is not None:
            by_op.setdefault(_op(r), []).append(r)
    for op_seq, rows in by_op.items():
        out += rule_operation(job, op_seq, rows)
    out += rule_missing_on_routing(job, sheet, set(by_op))
    out += rule_uncertain_readings(job.job_no, sheet, out)
    return out


# ---------------------------------------------------------------------------------------
# Rules
# ---------------------------------------------------------------------------------------
def rule_job_not_found(sheet: SheetIn, job_no: str, suggest: Suggester | None) -> list[Finding]:
    if not job_no:
        return [Finding("JOB_REF_UNCLEAR", None, None, None, "job_no", "(unreadable)", "",
                        "The job number could not be read, so the rows were not reconciled. Enter it to continue.",
                        None, _ids(sheet.job_no))]
    hints = suggest(job_no, sheet.part_no, sheet.qty_ordered) if suggest else []
    best = hints[0]["job_no"] if hints else None
    msg = f"Job {job_no} is not in the job data, so the rows were not reconciled."
    if hints:
        msg += " Possible match: " + "; ".join(f"{h['job_no']} ({h['reason']})" for h in hints) + ". Reviewer confirms."
    return [Finding("JOB_NOT_FOUND", job_no, None, None, "job_no", job_no, f"(no job {job_no})", msg, best,
                    _ids(sheet.job_no))]


def rule_reading_doubts(job_no: str, r: RowIn) -> list[Finding]:
    out = []
    if CORRECTION in r.hours.doubts:
        out.append(Finding("CORRECTION_ON_SHEET", job_no, r.row, _op(r), "hours", r.hours.text, "",
                           f"A value was crossed out and {r.hours.text or 'another'} written instead. Check which one counts; "
                           "the hours for this operation are not compared with the time scans until then.",
                           _fmt(r.hours.value), _ids(r.hours)))
    faint = [f for f, v in r.vals().items() if LOW_CONTRAST in v.doubts]
    if faint:
        field = "hours" if "hours" in faint else faint[0]
        v = r.vals()[field]
        out.append(Finding("LOW_CONTRAST_INK", job_no, r.row, _op(r), field, v.text, "",
                           f"Row {r.row} is written in faint ink ({', '.join(faint)}). Check the values against the scan.",
                           _fmt(v.value), [i for f in faint for i in _ids(r.vals()[f])]))
    for f in CHECKED_FIELDS:
        v = r.vals()[f]
        if AMBIGUOUS in v.doubts:
            out.append(Finding("AMBIGUOUS_CHARACTER", job_no, r.row, _op(r), f, v.text, "",
                               f"'{v.text}' has a character that can be read two ways; read as {_fmt(v.value)}.",
                               _fmt(v.value), _ids(v)))
    return out


def rule_unit_normalized(job_no: str, r: RowIn) -> list[Finding]:
    t = (r.hours.text or "").strip().lower()
    if r.hours.value is None or not (re.fullmatch(r"\d{1,2}:\d{2}", t) or re.search(r"\d\s*m(in)?s?$", t)):
        return []
    return [Finding("UNIT_NORMALIZED", job_no, r.row, _op(r), "hours", r.hours.text, "",
                    f"'{r.hours.text}' converted to {_fmt(r.hours.value)} h.", _fmt(r.hours.value), _ids(r.hours))]


def rule_missing_value(job_no: str, r: RowIn, job: JobFacts) -> list[Finding]:
    out = []
    for f in REQUIRED_FIELDS:
        v = r.vals()[f]
        if CORRECTION in v.doubts:
            continue  # CORRECTION_ON_SHEET already asks a person which number counts
        if v.value is None and v.text:  # written, but not readable as a number / date / initials
            out.append(Finding("UNCERTAIN_READING", job_no, r.row, _op(r), f, v.text, "",
                               f"The {f.replace('_', ' ')} '{v.text}' could not be read as a valid value. "
                               "Enter it from the scan.", None, _ids(v)))
            continue
        if v.value is None:
            hint = ""
            if f == "hours" and _op(r) is not None:
                scans = job.scans_for(_op(r))
                if scans:
                    hint = _fmt(_sum([s.hours or 0 for s in scans]))
            out.append(Finding("MISSING_VALUE", job_no, r.row, _op(r), f, "(blank)" if v.blank else v.text, hint,
                               f"{f.replace('_', ' ').capitalize()} is empty on a filled-in row"
                               + (f"; the time scans have {hint} h." if hint else "."), hint or None, _ids(v)))
    return out


def split_duplicates(rows: list[RowIn]) -> tuple[list[RowIn], list[tuple[RowIn, RowIn]]]:
    """Rows repeating an earlier row's op, date, operator, hours and qty are duplicates."""
    seen: dict[tuple, RowIn] = {}
    kept, dupes = [], []
    for r in rows:
        key = (_op(r), r.date.value, r.operator.value, r.hours.value, r.qty_good.value)
        if None not in key and key in seen:
            dupes.append((r, seen[key]))
            continue
        seen.setdefault(key, r)
        kept.append(r)
    return kept, dupes


def rule_operation(job: JobFacts, op_seq: int, rows: list[RowIn]) -> list[Finding]:
    out: list[Finding] = []
    first = rows[0]
    hours = [_hours(r) for r in rows]
    have_hours = all(h is not None for h in hours)
    sheet_h = _sum(hours) if have_hours else None
    hour_ids = [i for r in rows for i in _ids(r.hours)]

    if op_seq not in job.ops:
        return [Finding("MISSING_IN_JOB_DATA", job.job_no, first.row, op_seq, "hours", _fmt(sheet_h), "(op not in job data)",
                        f"OP {op_seq} is not in job {job.job_no}'s operation list (e.g. rework added by hand). "
                        "Reviewer decides whether it is billable.", None, hour_ids)]

    scans = job.scans_for(op_seq)
    scan_h = _sum([s.hours or 0 for s in scans]) if scans else None
    if not scans:
        if sheet_h:
            out.append(Finding("MISSED_SCAN", job.job_no, first.row, op_seq, "hours", _fmt(sheet_h), "(no scan)",
                               f"{_fmt(sheet_h)} h on the sheet but no time scan for OP {op_seq}. Confirm with the operator.",
                               _fmt(sheet_h), hour_ids))
    else:
        if have_hours and abs(sheet_h - scan_h) > HOURS_TOLERANCE:
            out.append(Finding("HOURS_MISMATCH", job.job_no, first.row, op_seq, "hours", _fmt(sheet_h), _fmt(scan_h),
                               f"Sheet {_fmt(sheet_h)} h vs time scans {_fmt(scan_h)} h for OP {op_seq}.", None, hour_ids))
        goods = [r.qty_good.value for r in rows]
        scan_goods = [s.qty_good for s in scans]
        if all(g is not None for g in goods) and all(g is not None for g in scan_goods):
            sheet_q, scan_q = sum(goods), sum(scan_goods)
            if sheet_q != scan_q:
                out.append(Finding("QTY_MISMATCH", job.job_no, first.row, op_seq, "qty_good", str(sheet_q), str(scan_q),
                                   f"Sheet {sheet_q} good vs time scans {scan_q} good for OP {op_seq}.", None,
                                   [i for r in rows for i in _ids(r.qty_good)]))

    out += rule_implausible(job, op_seq, rows, sheet_h)
    dates = {r.date.value for r in rows if r.date.value}
    if len(rows) > 1 and len(dates) > 1:
        parts = " + ".join(_fmt(h) if h is not None else "?" for h in hours)
        out.append(Finding("MULTI_DAY_SPLIT", job.job_no, first.row, op_seq, "hours", parts,
                           " + ".join(_fmt(s.hours) for s in scans) if scans else "",
                           f"OP {op_seq} was worked on {len(dates)} days ({parts} h). Not a duplicate.",
                           _fmt(sheet_h), hour_ids))
    return out


def rule_implausible(job: JobFacts, op_seq: int, rows: list[RowIn], sheet_h: float | None) -> list[Finding]:
    out = []
    flagged = set()
    for r in rows:
        h = _hours(r)
        if h is not None and h > MAX_HOURS_PER_DAY:
            flagged.add(r.row)
            out.append(Finding("IMPLAUSIBLE_HOURS", job.job_no, r.row, op_seq, "hours", _fmt(h), "",
                               f"{_fmt(h)} h on one operation in one day is more than a shift "
                               f"({MAX_HOURS_PER_DAY:g} h). A missed decimal point?", None, _ids(r.hours)))
    est = job.ops[op_seq].est_hours
    if est and sheet_h is not None and rows[0].row not in flagged:
        if sheet_h < EST_LOW * est or sheet_h > EST_HIGH * est:
            qty = rows[0].qty_good.value
            per = f" for {qty} pcs" if qty else ""
            out.append(Finding("IMPLAUSIBLE_HOURS", job.job_no, rows[0].row, op_seq, "hours", _fmt(sheet_h), _fmt(est),
                               f"{_fmt(sheet_h)} h{per} vs an estimate of {_fmt(est)} h (outside "
                               f"{EST_LOW:g}x-{EST_HIGH:g}x). Check with the shop even if the scan agrees.", None,
                               [i for r in rows for i in _ids(r.hours)]))
    return out


def rule_missing_on_routing(job: JobFacts, sheet: SheetIn, worked_ops: set[int]) -> list[Finding]:
    out = []
    printed = {_op(r): r for r in sheet.rows if not r.worked and _op(r) is not None}
    for op_seq in sorted({s.op_seq for s in job.scans}):
        if op_seq in worked_ops:
            continue
        scans = job.scans_for(op_seq)
        h = _sum([s.hours or 0 for s in scans])
        row = printed.get(op_seq)
        where = f"Row {row.row} (OP {op_seq}) is empty" if row else f"OP {op_seq} is not on the sheet"
        out.append(Finding("MISSING_ON_ROUTING", job.job_no, row.row if row else None, op_seq, "hours", "(row empty)",
                           _fmt(h), f"{where} but the job data has {_fmt(h)} h of time scans. Confirm with the shop.",
                           _fmt(h), _ids(row.op_seq) if row else []))
    return out


def rule_uncertain_readings(job_no: str, sheet: SheetIn, found: list[Finding]) -> list[Finding]:
    """Any other value the reader was unsure of, so nothing doubtful passes unseen."""
    covered = {(f.row, f.field) for f in found}
    out = []
    for r in sheet.rows:
        if not r.worked:
            continue
        for f, v in r.vals().items():
            if UNSURE in v.doubts and (r.row, f) not in covered:
                # A lone "0" in a quantity cell (usually scrap) is the common case and is read
                # correctly; low confidence alone is not worth a reviewer's time there.
                if f in ("qty_scrap", "qty_good") and v.text.strip() == "0" and v.value == 0 \
                        and v.doubts <= {UNSURE}:
                    continue
                out.append(Finding("UNCERTAIN_READING", job_no, r.row, _op(r), f, v.text, "",
                                   f"The {f.replace('_', ' ')} '{v.text}' was read with low confidence. Check it against the scan.",
                                   _fmt(v.value), _ids(v)))
    return out


def _hours(r: RowIn) -> float | None:
    """Hours to compare. A crossed-out-and-rewritten cell is left out until a person confirms
    which number counts (OCR may read both numbers as one, e.g. 4.5 + 5.0 -> "455")."""
    return None if CORRECTION in r.hours.doubts else r.hours.value


def _op(r: RowIn) -> int | None:
    return r.op_seq.value if isinstance(r.op_seq.value, int) else None


def _ids(v: Val) -> list[str]:
    return [v.cell_id] if v.cell_id else []


__all__ = ["reconcile", "SMUDGED"]
