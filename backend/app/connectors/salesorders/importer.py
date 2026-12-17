"""Import the sales order CSV as one read-only snapshot (a batch).

One file with `quote_id, line_no, part_no, qty, unit_price, requested_date, terms`. Columns are matched by
name (case, spaces and punctuation ignored), every row is type-checked, and problems are listed with file,
line and column. A bad row is skipped and reported; it never stops the import. The batch is `ready` when at
least one line was loaded.
"""
from __future__ import annotations

import csv
import io
import re
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any, Callable

from sqlalchemy.orm import Session

from app.models import SalesOrderBatch, SoLine

MAX_ROWS_PER_FILE = 200_000
MAX_ISSUES = 500


def _str(v: str) -> str:
    return " ".join(v.split())


def _code(v: str) -> str:
    """Identifiers compared with what is written on a PO (quote id, part number)."""
    return v.strip().upper()


def _int(v: str) -> int:
    t = v.replace(",", "").strip()
    if re.fullmatch(r"-?\d+(\.0+)?", t):
        return int(float(t))
    raise ValueError(f"not a whole number: {v!r}")


def _price(v: str) -> float:
    try:
        x = float(v.replace(",", "").replace("$", "").strip())
    except ValueError:
        raise ValueError(f"not a number: {v!r}") from None
    if x < 0:
        raise ValueError(f"negative price: {v!r}")
    return x


def _date(v: str) -> date:
    t = v.strip()
    for fmt in ("%Y-%m-%d", "%m/%d/%Y", "%m/%d/%y", "%Y/%m/%d"):
        try:
            return datetime.strptime(t, fmt).date()
        except ValueError:
            continue
    raise ValueError(f"not a date: {v!r} (expected YYYY-MM-DD or M/D/YYYY)")


@dataclass(frozen=True)
class Col:
    name: str
    parse: Callable[[str], Any] = _str
    required: bool = False


COLUMNS: tuple[Col, ...] = (
    Col("quote_id", _code, True), Col("line_no", _int, True), Col("part_no", _code, True), Col("qty", _int, True),
    Col("unit_price", _price, True), Col("requested_date", _date), Col("terms"),
)
REQUIRED = [c.name for c in COLUMNS if c.required]


def layout() -> dict:
    """What the file needs, for the upload screen."""
    return {"table": "sales_orders", "required": REQUIRED, "all": [c.name for c in COLUMNS]}


def _norm_header(h: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", (h or "").strip().lower()).strip("_")


def _decode(data: bytes) -> str:
    for enc in ("utf-8-sig", "cp1252"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return data.decode("latin-1")


class _Report:
    def __init__(self):
        self.issues: list[dict] = []
        self.total = 0

    def add(self, file: str, message: str, line: int | None = None, column: str | None = None):
        self.total += 1
        if len(self.issues) < MAX_ISSUES:
            self.issues.append({"file": file, "line": line, "column": column, "message": message})


def parse_file(name: str, data: bytes, report: _Report) -> tuple[list[dict], int]:
    """(good rows, skipped row count). An unrecognised file gives no rows and one issue."""
    reader = csv.DictReader(io.StringIO(_decode(data)))
    if not reader.fieldnames:
        report.add(name, "empty file or no header row")
        return [], 0
    header_map = {_norm_header(h): h for h in reader.fieldnames}
    missing = [c for c in REQUIRED if c not in header_map]
    if missing:
        report.add(name, f"missing required column(s): {', '.join(missing)} (found: {', '.join(reader.fieldnames)})")
        return [], 0
    extra = [h for k, h in header_map.items() if k not in {c.name for c in COLUMNS}]
    if extra:
        report.add(name, f"extra columns ignored: {', '.join(extra)}")

    rows, skipped, seen = [], 0, {}
    for i, raw in enumerate(reader, start=2):  # line 1 is the header
        if i - 1 > MAX_ROWS_PER_FILE:
            report.add(name, f"more than {MAX_ROWS_PER_FILE} rows; the rest were not read", i)
            break
        if not any((v or "").strip() for v in raw.values() if isinstance(v, str)):
            continue
        row, ok = {}, True
        for col in COLUMNS:
            src = header_map.get(col.name)
            text = (raw.get(src) or "").strip() if src else ""
            if not text:
                if col.required:
                    report.add(name, f"{col.name} is empty", i, col.name)
                    ok = False
                row[col.name] = None
                continue
            try:
                row[col.name] = col.parse(text)
            except ValueError as e:
                report.add(name, str(e), i, col.name)
                ok = False
        if not ok:
            skipped += 1
            continue
        key = (row["quote_id"], row["line_no"])
        if key in seen:
            report.add(name, f"duplicate line {row['line_no']} on {row['quote_id']} (first seen on line {seen[key]}); skipped", i)
            skipped += 1
            continue
        seen[key] = i
        rows.append(row)
    return rows, skipped


def _consistency(name: str, rows: list[dict], report: _Report) -> None:
    """Things matching by part number depends on: a part twice on one quote, mixed terms on one quote."""
    by_quote: dict[str, list[dict]] = {}
    for r in rows:
        by_quote.setdefault(r["quote_id"], []).append(r)
    for q, lines in by_quote.items():
        parts: dict[str, int] = {}
        for r in lines:
            if r["part_no"] in parts:
                report.add(name, f"{q}: part {r['part_no']} is on lines {parts[r['part_no']]} and {r['line_no']}; "
                                 "PO lines for it are matched to the first", None, "part_no")
            parts.setdefault(r["part_no"], r["line_no"])
        terms = {r["terms"] for r in lines if r["terms"]}
        if len(terms) > 1:
            report.add(name, f"{q}: more than one payment term on the order ({', '.join(sorted(terms))})", None, "terms")


def import_batch(db: Session, files: list[tuple[str, bytes]], note: str | None = None) -> SalesOrderBatch:
    """Parse the files and store one batch. Only the first file with usable columns is loaded."""
    report = _Report()
    loaded: list[dict] | None = None
    file_info: list[dict] = []
    for name, data in files:
        rows, skipped = parse_file(name, data, report)
        if loaded is not None:
            report.add(name, "a second sales order file; it was not loaded (one file per import)")
            file_info.append({"name": name, "rows": 0, "skipped": 0})
            continue
        if rows or skipped:
            loaded = rows
            _consistency(name, rows, report)
        file_info.append({"name": name, "rows": len(rows), "skipped": skipped})
    loaded = loaded or []
    if not loaded:
        report.add("(batch)", "no sales order lines loaded; the comparison needs them")
    if report.total > MAX_ISSUES:
        report.issues.append({"file": "(batch)", "line": None, "column": None,
                              "message": f"{report.total - MAX_ISSUES} more issues not listed"})
    batch = SalesOrderBatch(
        status="ready" if loaded else "incomplete", files=file_info,
        counts={"lines": len(loaded), "quotes": len({r["quote_id"] for r in loaded})},
        issues=report.issues, note=note,
    )
    db.add(batch)
    db.flush()
    db.add_all(SoLine(batch_id=batch.id, **r) for r in loaded)
    db.commit()
    return batch
