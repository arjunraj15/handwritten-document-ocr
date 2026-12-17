"""One clean record per routing sheet, built from its stored cells.

The cells hold what was read ("1:30", "12/14", "36"). The record holds what it means
(1.5 hours, 2026-12-14, 36) in the shape the job-data comparison needs: job header,
one entry per operation row, sign-off. Every value keeps its written text, confidence,
review state and the id of the cell it came from, so it links back to the scan.

Nothing here hides doubt: a value that cannot be parsed gets `value: null` and the
`unparsed` flag, and simple consistency checks on the sheet (row hours vs total, dates
outside the job's start/finish, more parts than ordered) are listed for the reviewer.
They are not exceptions against the job data; that comparison is Phase 4.

With a job data snapshot loaded (Phase 3), the record also checks the job number exists
(suggesting near matches such as 48210 -> 48201), that operators and inspectors are on the
staff list, and takes the year of undated dates ("12/14") from the job's open date. Operators
may write initials or their name, inspectors may stamp: with job data, a name ("D. Kowalski")
or stamp ("Q14") that matches one person becomes that person's initials, so the value is the
same however it was written; the written text is kept.
"""
from __future__ import annotations

import csv
import io
import re
from datetime import date, datetime, timedelta
from typing import TYPE_CHECKING, Any, Iterable

if TYPE_CHECKING:
    from app.connectors.jobdata.lookup import JobDataView

HEADER = ["job_no", "part_no", "rev", "customer", "qty_ordered", "description", "date_started", "due_date",
          "salesperson", "special_instructions"]
OPERATION = ["op_seq", "operation", "work_center", "date", "operator", "hours", "qty_good", "qty_scrap",
             "inspector", "notes"]
SIGNOFF = ["supervisor", "date_completed", "total_hours", "billing_reviewed_by"]
# Columns written by the shop floor: a row with none of these filled in was not worked.
WORKED = ("date", "operator", "hours", "qty_good", "qty_scrap", "inspector", "notes")

KIND = {
    "qty_ordered": "int", "op_seq": "int", "qty_good": "int", "qty_scrap": "int",
    "hours": "hours", "total_hours": "hours",
    "date_started": "date", "due_date": "date", "date": "date", "date_completed": "date",
    "operator": "person", "inspector": "inspector",
}
HOURS_TOLERANCE = 0.051  # the sheet total is often rounded to 0.1 h
# Year of an undated "12/14": the year that puts it closest to a reference date, on the
# expected side of it. Sheet dates fall before the sheet is received (a due date may be a
# few weeks after), and on or after the day the job was opened.
AFTER_RECEIVED_DAYS = 60
BEFORE_OPENED_DAYS = 30


# ---------------------------------------------------------------------------------------
# Value parsers: text as read -> typed value. Each returns None when the text does not parse.
# ---------------------------------------------------------------------------------------
def parse_int(text: str) -> int | None:
    t = text.replace(",", "").replace(" ", "")
    return int(t) if re.fullmatch(r"\d+", t) else None


def parse_hours(text: str) -> float | None:
    """'2.5', '.75', '1:30', '45 min', '3 hrs', '1.5h' -> hours."""
    t = text.strip().lower().replace(" ", "")
    if m := re.fullmatch(r"(\d{1,2}):(\d{2})", t):
        h, mins = int(m[1]), int(m[2])
        return round(h + mins / 60, 4) if mins < 60 else None
    if m := re.fullmatch(r"(\d*\.?\d+)(mins?|m)", t):
        return round(float(m[1]) / 60, 4)
    if m := re.fullmatch(r"(\d*\.?\d+)(h|hr|hrs|hours?)?", t):
        return float(m[1])
    return None


def parse_date(text: str, ref: date, after_ref: bool = False) -> date | None:
    """'12/14', '12/14/26', '12-14-2026'. Without a year, pick the year closest to `ref`:
    the date the sheet was received (dates fall before it), or with `after_ref` the date the
    job was opened (dates fall on or after it)."""
    m = re.fullmatch(r"(\d{1,2})[/.-](\d{1,2})(?:[/.-](\d{2}|\d{4}))?", text.strip())
    if not m:
        return None
    month, day = int(m[1]), int(m[2])
    if m[3]:
        year = int(m[3]) + (2000 if len(m[3]) == 2 else 0)
        try:
            return date(year, month, day)
        except ValueError:
            return None
    best: tuple[tuple[bool, int], date] | None = None
    for year in (ref.year - 1, ref.year, ref.year + 1):
        try:
            d = date(year, month, day)
        except ValueError:
            continue
        if after_ref:
            wrong_side = d < ref - timedelta(days=BEFORE_OPENED_DAYS)
        else:
            wrong_side = d > ref + timedelta(days=AFTER_RECEIVED_DAYS)
        key = (wrong_side, abs((d - ref).days))
        if best is None or key < best[0]:
            best = (key, d)
    return best[1] if best else None


def parse_initials(text: str) -> str | None:
    t = text.replace(".", "").replace(" ", "").upper()
    return t if re.fullmatch(r"[A-Z]{1,3}", t) else None


def parse_person(text: str) -> str | None:
    """Initials ("js" -> "JS") or a printed name, tidied ("D.Kowalski" -> "D. Kowalski")."""
    initials = parse_initials(text)
    if initials:
        return initials
    t = " ".join(text.replace(".", ". ").split()).replace(" -", "-").replace("- ", "-")
    if re.fullmatch(r"[A-Za-z][A-Za-z'.-]*( [A-Za-z][A-Za-z'.-]*)*", t) and re.search(r"[A-Za-z]{2}", t):
        return t
    return None


def parse_stamp(text: str) -> str | None:
    """An inspection stamp, with or without the printed word INSP: "INSP Q14" -> "Q14"."""
    t = text.replace(" ", "").replace(".", "").upper()
    if t.startswith("INSP"):
        t = t[4:]
    return t if re.fullmatch(r"[A-Z]{1,2}\d{1,3}", t) else None


def parse_inspector(text: str) -> str | None:
    return parse_stamp(text) or parse_person(text)


def parse(field: str, text: str, ref: date, after_ref: bool = False) -> Any:
    kind = KIND.get(field)
    if kind == "int":
        return parse_int(text)
    if kind == "hours":
        return parse_hours(text)
    if kind == "date":
        d = parse_date(text, ref, after_ref)
        return d.isoformat() if d else None
    if kind == "person":
        return parse_person(text)
    if kind == "inspector":
        return parse_inspector(text)
    return " ".join(text.split()) or None


# ---------------------------------------------------------------------------------------
# Record
# ---------------------------------------------------------------------------------------
def _value(cell, ref: date, after_ref: bool = False) -> dict:
    if cell is None:
        return {"value": None, "text": "", "blank": True, "confidence": None, "needs_review": False,
                "flags": [], "cell_id": None}
    text = (cell.text or "").strip()
    flags = [f for f in (cell.flags or []) if f != "blank"]
    needs_review = bool(cell.needs_review)
    value = parse(cell.field, text, ref, after_ref) if text else None
    if text and value is None:
        flags.append("unparsed")
        needs_review = True
    return {
        "value": value,
        "text": text,
        "blank": bool(cell.blank) or not text,
        "confidence": round(cell.confidence, 4) if cell.confidence is not None else None,
        "needs_review": needs_review,
        "flags": flags,
        "cell_id": str(cell.id),
    }


def _review(v: dict, flag: str) -> None:
    v["flags"].append(flag)
    v["needs_review"] = True


def _job_key(text: str) -> str:
    return "".join(text.split()).upper()


def build_sheet_record(doc, cells: Iterable, job_data: "JobDataView | None" = None) -> dict:
    """`doc` is a Document, `cells` its SheetCells (any object with the same attributes works).

    `job_data` is the current job data snapshot, if one has been imported.
    """
    by_key: dict[tuple[str, int | None], Any] = {}
    for c in cells:
        by_key.setdefault((c.field, c.row), c)

    job_cell = by_key.get(("job_no", None))
    job_no = _job_key(job_cell.text) if job_cell is not None and job_cell.text else ""
    job = job_data.jobs.get(job_no) if job_data and job_no else None
    if job and job.date_opened:
        ref, after_ref = job.date_opened, True
    else:
        ref, after_ref = (doc.created_at or datetime.now()).date(), False

    header = {f: _value(by_key.get((f, None)), ref, after_ref) for f in HEADER}
    signoff = {f: _value(by_key.get((f, None)), ref, after_ref) for f in SIGNOFF}
    rows = sorted({r for (_, r) in by_key if r is not None})
    operations = []
    for r in rows:
        op = {f: _value(by_key.get((f, r)), ref, after_ref) for f in OPERATION}
        worked = any(not op[f]["blank"] for f in WORKED)
        if not worked and op["op_seq"]["blank"]:
            continue  # empty ruled row
        operations.append({"row": r, "worked": worked, **op})

    if job_data is not None:
        jv = header["job_no"]
        if job_no and job is None:
            _review(jv, "job_not_found")
            jv["suggestions"] = job_data.suggest(job_no, header["part_no"]["value"], header["qty_ordered"]["value"])
        for op in operations:
            for f in ("operator", "inspector"):
                v = op[f]
                if not v["value"]:
                    continue
                who, how = job_data.match_person(v["value"])
                if who is None:
                    _review(v, "unknown_operator")
                    continue
                v["value"], v["person"] = who, job_data.operators.get(who) or who
                if how == "near":  # a name one or two letters off a staff name: probably a misread
                    _review(v, "operator_near_match")

    checks = _checks(header, operations, signoff)
    values = [*header.values(), *signoff.values(), *(v for op in operations for k, v in op.items() if isinstance(v, dict))]
    review = [v for v in values if v["needs_review"]]
    extraction = doc.extraction or {}
    return {
        "document_id": str(doc.id),
        "file": doc.filename,
        "document_type": doc.document_type,
        "form": extraction.get("form"),
        "engine": doc.engine,
        "model": doc.vlm_model,
        "received_at": doc.created_at.isoformat() if doc.created_at else None,
        "extracted_at": doc.completed_at.isoformat() if doc.completed_at else None,
        "job_data": None if job_data is None else {
            "batch_id": str(job_data.batch_id),
            "imported_at": job_data.imported_at,
            "job_found": job is not None,
            "date_opened": job.date_opened.isoformat() if job and job.date_opened else None,
        },
        "needs_review": bool(review or checks),
        "review_count": len(review),
        "job": header,
        "operations": operations,
        "signoff": signoff,
        "checks": checks,
    }


def _checks(header: dict, operations: list[dict], signoff: dict) -> list[dict]:
    out: list[dict] = []

    def add(code: str, message: str, *vals: dict) -> None:
        out.append({"code": code, "message": message, "cell_ids": [v["cell_id"] for v in vals if v["cell_id"]]})

    worked = [op for op in operations if op["worked"]]
    hours = [op["hours"] for op in worked if op["hours"]["value"] is not None]
    total = signoff["total_hours"]
    if hours and total["value"] is not None:
        s = round(sum(h["value"] for h in hours), 4)
        if abs(s - total["value"]) > HOURS_TOLERANCE:
            add("TOTAL_HOURS_MISMATCH", f"Rows add up to {s:g} h but the sheet total is {total['text']}.", total, *hours)

    started, completed = header["date_started"], signoff["date_completed"]
    for op in worked:
        d = op["date"]["value"]
        if d is None:
            continue
        if started["value"] and d < started["value"]:
            add("DATE_BEFORE_START", f"Row {op['row']} is dated {d}, before the job started ({started['value']}).",
                op["date"], started)
        if completed["value"] and d > completed["value"]:
            add("DATE_AFTER_COMPLETION", f"Row {op['row']} is dated {d}, after the job was completed ({completed['value']}).",
                op["date"], completed)

    ordered = header["qty_ordered"]
    if ordered["value"] is not None:
        for op in worked:
            good, scrap = op["qty_good"]["value"], op["qty_scrap"]["value"]
            if good is not None and good + (scrap or 0) > ordered["value"]:
                add("QTY_OVER_ORDERED", f"Row {op['row']}: {good} good + {scrap or 0} scrap is more than the "
                    f"{ordered['value']} ordered.", op["qty_good"], op["qty_scrap"], ordered)
    return out


# ---------------------------------------------------------------------------------------
# CSV: one line per operation row, job and sign-off fields repeated on each line
# ---------------------------------------------------------------------------------------
CSV_COLUMNS = [
    "document_id", "file", "engine", "model",
    "job_no", "job_in_job_data", "part_no", "rev", "customer", "qty_ordered", "date_started", "due_date",
    "row", "worked", "op_seq", "operation", "work_center", "date", "operator",
    "hours", "hours_written", "qty_good", "qty_scrap", "inspector", "notes",
    "supervisor", "date_completed", "total_hours",
    "row_needs_review", "review_fields", "sheet_needs_review", "sheet_checks",
]


def _csv_value(v: dict) -> Any:
    return "" if v["value"] is None else v["value"]


def record_csv_rows(record: dict) -> list[dict]:
    job, signoff = record["job"], record["signoff"]
    base = {
        "document_id": record["document_id"], "file": record["file"], "engine": record["engine"],
        "model": record["model"] or "",
        **{f: _csv_value(job[f]) for f in ("job_no", "part_no", "rev", "customer", "qty_ordered", "date_started", "due_date")},
        **{f: _csv_value(signoff[f]) for f in ("supervisor", "date_completed", "total_hours")},
        "job_in_job_data": "" if not record.get("job_data") else ("yes" if record["job_data"]["job_found"] else "no"),
        "sheet_needs_review": "yes" if record["needs_review"] else "no",
        "sheet_checks": "; ".join(c["code"] for c in record["checks"]),
    }
    head_review = [f for f, v in {**job, **signoff}.items() if v["needs_review"]]
    rows = []
    for op in record["operations"]:
        review = [f for f in OPERATION if op[f]["needs_review"]]
        rows.append({
            **base,
            "row": op["row"], "worked": "yes" if op["worked"] else "no",
            **{f: _csv_value(op[f]) for f in OPERATION},
            "hours_written": op["hours"]["text"],
            "row_needs_review": "yes" if review else "no",
            "review_fields": "; ".join(review + head_review),
        })
    if not rows:  # a sheet with no operations still gets a line, so it is not lost from the export
        rows.append({**base, "row": "", "worked": "no", "row_needs_review": "no", "review_fields": "; ".join(head_review)})
    return rows


def records_to_csv(records: Iterable[dict]) -> str:
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=CSV_COLUMNS, extrasaction="ignore", lineterminator="\r\n")
    w.writeheader()
    for rec in records:
        w.writerows(record_csv_rows(rec))
    return buf.getvalue()
