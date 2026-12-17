"""Import the job data CSVs as one read-only snapshot (a batch).

Each file is recognised by its columns (the file name does not matter), every row is
type-checked, and problems are listed with file, line and column. A bad row is skipped
and reported; it never stops the import. A file whose required columns are missing is
skipped as a whole. The batch is `ready` when the tables the comparison needs (jobs,
operations, time scans, operators) are all present, otherwise `incomplete`.

The job data can also come as one combined file: one row per time scan with the job,
operation, operator, customer and rate columns repeated on every row (an operation with
no scan has one row with the scan columns empty). It is split into the same tables;
repeated identical values are expected, a value that differs between rows for the same
key (e.g. two rates for one work centre) is reported and the first is kept.
"""
from __future__ import annotations

import csv
import io
import re
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any, Callable

from sqlalchemy.orm import Session

from app.models import JdCustomer, JdJob, JdOperation, JdOperator, JdRate, JdTimeScan, JobDataBatch

MAX_ROWS_PER_FILE = 200_000
MAX_ISSUES = 500  # keep the report readable; the count of skipped rows is always exact


def _str(v: str) -> str:
    return " ".join(v.split())


def _int(v: str) -> int:
    t = v.replace(",", "").strip()
    if re.fullmatch(r"-?\d+(\.0+)?", t):
        return int(float(t))
    raise ValueError(f"not a whole number: {v!r}")


def _float(v: str) -> float:
    try:
        return float(v.replace(",", "").strip())
    except ValueError:
        raise ValueError(f"not a number: {v!r}") from None


def _date(v: str) -> date:
    t = v.strip()
    for fmt in ("%Y-%m-%d", "%m/%d/%Y", "%m/%d/%y", "%Y/%m/%d"):
        try:
            return datetime.strptime(t, fmt).date()
        except ValueError:
            continue
    raise ValueError(f"not a date: {v!r} (expected YYYY-MM-DD or M/D/YYYY)")


def _bool(v: str) -> bool:
    t = v.strip().lower()
    if t in ("y", "yes", "true", "1"):
        return True
    if t in ("n", "no", "false", "0"):
        return False
    raise ValueError(f"not yes/no: {v!r}")


def _code(v: str) -> str:
    """Identifiers compared across files (job no., initials, work centre)."""
    return v.strip().upper()


@dataclass(frozen=True)
class Col:
    name: str
    parse: Callable[[str], Any] = _str
    required: bool = False  # the column must exist and the value must be present


@dataclass(frozen=True)
class TableSpec:
    table: str
    model: type
    columns: tuple[Col, ...]
    key: tuple[str, ...]  # a second row with the same key is a duplicate
    needed: bool  # the comparison cannot run without it


TABLES: tuple[TableSpec, ...] = (
    TableSpec("jobs", JdJob, (
        Col("job_no", _code, True), Col("customer_id", _code), Col("part_no"), Col("rev"), Col("description"),
        Col("qty_ordered", _int), Col("quote_no"), Col("date_opened", _date), Col("due_date", _date),
        Col("billing_type"), Col("status"), Col("salesperson"),
    ), ("job_no",), True),
    TableSpec("job_operations", JdOperation, (
        Col("job_no", _code, True), Col("op_seq", _int, True), Col("op_description"), Col("work_center", _code),
        Col("est_hours", _float),
    ), ("job_no", "op_seq"), True),
    TableSpec("time_scans", JdTimeScan, (
        Col("scan_id", _str, True), Col("job_no", _code, True), Col("op_seq", _int, True), Col("scan_date", _date),
        Col("operator", _code), Col("hours", _float), Col("qty_good", _int), Col("qty_scrap", _int), Col("source"),
    ), ("scan_id",), True),
    TableSpec("operators", JdOperator, (
        Col("initials", _code, True), Col("name"), Col("department"), Col("inspection_stamp", _code),
    ), ("initials",), True),
    TableSpec("customers", JdCustomer, (
        Col("customer_id", _code, True), Col("customer_name"), Col("priority_customer", _bool), Col("billing_terms"),
        Col("salesperson"),
    ), ("customer_id",), False),
    TableSpec("rate_card", JdRate, (
        Col("work_center", _code, True), Col("description"), Col("rate_per_hour_usd", _float),
        Col("effective_from", _date), Col("approved_by"),
    ), ("work_center", "effective_from"), False),
)


def _norm_header(h: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", (h or "").strip().lower()).strip("_")


def identify(headers: list[str]) -> TableSpec | None:
    """The table whose required columns are all present; the best column overlap wins."""
    cols = {_norm_header(h) for h in headers}
    best, best_score = None, 0
    for spec in TABLES:
        required = {c.name for c in spec.columns if c.required}
        if not required <= cols:
            continue
        score = len(cols & {c.name for c in spec.columns})
        if score > best_score:
            best, best_score = spec, score
    return best


# Combined single file: table column -> combined column, where the names differ.
COMBINED_ALIASES: dict[str, dict[str, str]] = {
    "operators": {"initials": "operator", "name": "operator_name", "department": "operator_department"},
    "rate_card": {"description": "work_center_name", "effective_from": "rate_effective_from",
                  "approved_by": "rate_approved_by"},
}
COMBINED_REQUIRED = ("job_no", "op_seq", "scan_id")
_JOB_ONLY = {"customer_id", "part_no", "qty_ordered", "date_opened", "due_date"}


def combined_columns(spec: TableSpec) -> dict[str, str]:
    alias = COMBINED_ALIASES.get(spec.table, {})
    return {c.name: alias.get(c.name, c.name) for c in spec.columns}


def is_combined(headers: list[str]) -> bool:
    """One file holding every table: it has the scan key plus job-header columns."""
    cols = {_norm_header(h) for h in headers}
    return set(COMBINED_REQUIRED) <= cols and bool(cols & _JOB_ONLY)


def combined_layout() -> dict:
    """Column list of the combined file, for the upload screen."""
    cols: list[str] = []
    for spec in TABLES:
        for c in combined_columns(spec).values():
            if c not in cols:
                cols.append(c)
    return {"table": "single file (all tables)", "needed": False, "required_columns": list(COMBINED_REQUIRED),
            "columns": cols}


def _decode(data: bytes) -> str:
    for enc in ("utf-8-sig", "cp1252"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return data.decode("latin-1")


class _Report:
    def __init__(self) -> None:
        self.issues: list[dict] = []
        self.total = 0

    def add(self, file: str, message: str, line: int | None = None, column: str | None = None) -> None:
        self.total += 1
        if len(self.issues) < MAX_ISSUES:
            self.issues.append({"file": file, "line": line, "column": column, "message": message})


def _parse_rows(name: str, spec: TableSpec, header_map: dict[str, str], records, report: _Report,
                columns: dict[str, str] | None = None) -> tuple[list[dict], int]:
    """Type-check one table's rows. `columns` (combined file) maps table column -> file column;
    a row whose key columns are all empty has no record for this table and is passed over, and
    a repeat of an identical record is not a duplicate."""
    combined = columns is not None
    columns = columns or {c.name: c.name for c in spec.columns}
    rows, seen, skipped = [], {}, 0
    for i, raw in records:
        if combined and not any((raw.get(header_map.get(columns[k], "")) or "").strip() for k in spec.key):
            continue
        row, ok = {}, True
        for col in spec.columns:
            src = header_map.get(columns[col.name])
            value = (raw.get(src) or "").strip() if src else ""
            if not value:
                if col.required:
                    report.add(name, f"required value is empty ({spec.table})" if combined else "required value is empty",
                               i, columns[col.name])
                    ok = False
                row[col.name] = None
                continue
            try:
                row[col.name] = col.parse(value)
            except ValueError as e:
                report.add(name, str(e), i, columns[col.name])
                ok = False
        if ok:
            key = tuple(row[k] for k in spec.key)
            if key in seen:
                first, first_line = seen[key]
                keytxt = f"{'/'.join(spec.key)} {'/'.join(str(k) for k in key)}"
                if not combined:
                    report.add(name, f"duplicate {keytxt}; kept the first", i)
                    skipped += 1
                elif first != row:  # the same record repeated on many lines is normal in a combined file
                    report.add(name, f"{spec.table} {keytxt}: values differ from line {first_line}; kept the first", i)
                continue
            seen[key] = (row, i)
            rows.append(row)
        else:
            skipped += 1
    return rows, skipped


def _records(name: str, reader: csv.DictReader, report: _Report):
    out = []
    for i, raw in enumerate(reader, start=2):  # line 1 is the header
        if i - 1 > MAX_ROWS_PER_FILE:
            report.add(name, f"more than {MAX_ROWS_PER_FILE} rows; the rest were not read", i)
            break
        if not any((v or "").strip() for v in raw.values() if isinstance(v, str)):
            continue  # blank line
        out.append((i, raw))
    return out


def parse_file(name: str, data: bytes, report: _Report) -> list[tuple[TableSpec, list[dict], int]]:
    """Return (table, good rows, skipped row count) per table in the file: one for a table
    file, one per table for a combined file, none if the columns are not recognised."""
    text = _decode(data)
    reader = csv.DictReader(io.StringIO(text))
    if not reader.fieldnames:
        report.add(name, "empty file or no header row")
        return []
    header_map = {_norm_header(h): h for h in reader.fieldnames}

    if is_combined(reader.fieldnames):
        known = {c for spec in TABLES for c in combined_columns(spec).values()}
        extra = [h for k, h in header_map.items() if k not in known]
        if extra:
            report.add(name, f"extra columns ignored: {', '.join(extra)}")
        records = _records(name, reader, report)
        out = []
        for spec in TABLES:
            cols = combined_columns(spec)
            if not all(cols[c.name] in header_map for c in spec.columns if c.required):
                continue  # e.g. no operator column: that table is not in this file
            if not spec.needed and not any(cols[c.name] in header_map for c in spec.columns if not c.required):
                continue  # customer_id alone (a job column) does not make a customers table
            rows, skipped = _parse_rows(name, spec, header_map, records, report, cols)
            out.append((spec, rows, skipped))
        return out

    spec = identify(reader.fieldnames)
    if spec is None:
        want = "; ".join(f"{s.table}: {', '.join(c.name for c in s.columns if c.required)}" for s in TABLES)
        report.add(name, f"columns not recognised ({', '.join(reader.fieldnames)}). Required per table: {want}; "
                         f"or one combined file with {', '.join(COMBINED_REQUIRED)} and the job columns")
        return []
    known = {c.name for c in spec.columns}
    extra = [h for k, h in header_map.items() if k not in known]
    if extra:
        report.add(name, f"extra columns ignored: {', '.join(extra)}")
    rows, skipped = _parse_rows(name, spec, header_map, _records(name, reader, report), report)
    return [(spec, rows, skipped)]


def import_batch(db: Session, files: list[tuple[str, bytes]], note: str | None = None) -> JobDataBatch:
    """Parse every file and store one batch. Two files for the same table: the first is used."""
    report = _Report()
    loaded: dict[str, list[dict]] = {}
    file_info: list[dict] = []
    for name, data in files:
        parsed = parse_file(name, data, report)
        if not parsed:
            file_info.append({"name": name, "table": None, "rows": 0, "skipped": 0})
        for spec, rows, skipped in parsed:
            info = {"name": name, "table": spec.table, "rows": len(rows), "skipped": skipped}
            if spec.table in loaded:
                report.add(name, f"a second {spec.table} file; it was not loaded (one file per table per import)")
                info["rows"], info["table"] = 0, None
            else:
                loaded[spec.table] = rows
            file_info.append(info)

    missing = [s.table for s in TABLES if s.needed and s.table not in loaded]
    for t in missing:
        report.add("(batch)", f"no {t} file; the comparison needs it")
    if report.total > MAX_ISSUES:
        report.issues.append({"file": "(batch)", "line": None, "column": None,
                              "message": f"{report.total - MAX_ISSUES} more issues not listed"})

    batch = JobDataBatch(
        status="incomplete" if missing else "ready",
        files=file_info,
        counts={t: len(r) for t, r in loaded.items()},
        issues=report.issues,
        note=note,
    )
    db.add(batch)
    db.flush()
    by_table = {s.table: s for s in TABLES}
    for table, rows in loaded.items():
        model = by_table[table].model
        db.add_all(model(batch_id=batch.id, **r) for r in rows)
    db.commit()
    return batch
