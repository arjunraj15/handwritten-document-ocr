"""Routing sheet (form QA-RT-07, and the newer QF-8.5-02 traveler) layout: which detected cell holds which field.

Two sources of evidence, used together:
1. Structure: the operations table is the biggest block of cells sharing the same column
   edges; its first row is the column header. Header boxes above and footer boxes below are
   taken in reading order.
2. Printed labels read by OCR ("JOB NO.", "HOURS", ...). When a label is found, it wins over
   the structural guess, so a form with an extra or missing box still maps correctly.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from difflib import SequenceMatcher

import numpy as np

from app.routing.grid import Cell

# Table columns, left to right: (field name, printed header label). A field may have several
# labels, "A|B" (QF-8.5-02 prints OPERATION where QA-RT-07 prints DESCRIPTION); an exact label
# beats one that is only the start of the text, so "OPERATION" is not taken for "OP".
TABLE_COLUMNS: list[tuple[str, str]] = [
    ("op_seq", "OP"),
    ("operation", "DESCRIPTION|OPERATION"),
    ("work_center", "WORK CTR"),
    ("date", "DATE"),
    ("operator", "OPERATOR"),
    ("hours", "HOURS"),
    ("qty_good", "QTY GOOD"),
    ("qty_scrap", "QTY SCRAP"),
    ("inspector", "INSP."),
    ("notes", "NOTES"),
]
# Boxes above the table, in reading order (row by row), and below it.
HEADER_FIELDS: list[tuple[str, str]] = [
    ("job_no", "JOB NO."),
    ("part_no", "PART NO."),
    ("rev", "REV"),
    ("customer", "CUSTOMER"),
    ("qty_ordered", "QTY ORDERED"),
    ("description", "DESCRIPTION"),
    ("date_started", "DATE STARTED"),
    ("due_date", "DUE DATE"),
    ("salesperson", "SALES"),
    ("special_instructions", "SPECIAL INSTRUCTIONS|QUALITY REQUIREMENTS / SPECIAL INSTRUCTIONS"),
]
# Boxes only some forms have: matched by label alone, never by position, never reported missing.
OPTIONAL_HEADER_FIELDS: list[tuple[str, str]] = [
    ("drawing_no", "DRAWING NO."),
    ("customer_po", "CUSTOMER PO"),
    ("customer_id", "CUSTOMER ID"),
    ("material", "MATERIAL"),
    ("uom", "UOM"),
    ("quote_no", "QUOTE NO."),
    ("date_released", "DATE RELEASED"),
    ("planner", "PLANNER"),
    ("priority", "PRIORITY"),
]
FOOTER_FIELDS: list[tuple[str, str]] = [
    ("supervisor", "SUPERVISOR SIGN-OFF|PRODUCTION SUPERVISOR SIGN-OFF"),
    ("date_completed", "DATE COMPLETED"),
    ("total_hours", "TOTAL HOURS"),
    ("billing_reviewed_by", "BILLING REVIEWED BY (office use)"),
]
OPTIONAL_FOOTER_FIELDS: list[tuple[str, str]] = [
    ("coc_no", "QA RELEASE / C of C NO."),
]
# Words only printed on this form; two or more found means "this is a routing sheet".
FORM_MARKERS = ("SHOP ROUTING", "JOB TRAVELER", "QA-RT-07", "SUPERVISOR SIGN-OFF", "QTY SCRAP", "WORK CTR")

LABEL_MATCH_MIN = 0.8


@dataclass(frozen=True)
class FormSpec:
    """What one printed form looks like: its table columns, the boxes above and below it, and marker words."""

    name: str
    table_columns: list[tuple[str, str]]
    header_fields: list[tuple[str, str]]
    footer_fields: list[tuple[str, str]]
    markers: tuple[str, ...]
    optional_header: list[tuple[str, str]] = field(default_factory=list)
    optional_footer: list[tuple[str, str]] = field(default_factory=list)
    table_label: str = "operations table"
    key: str = "routing"  # which form's field formats apply (formats.format_of)


ROUTING = FormSpec("QA-RT-07", TABLE_COLUMNS, HEADER_FIELDS, FOOTER_FIELDS, FORM_MARKERS, OPTIONAL_HEADER_FIELDS,
                   OPTIONAL_FOOTER_FIELDS)


@dataclass
class TextBox:
    """An OCR line in layout-space pixels."""

    index: int  # position in the pipeline's line list
    text: str
    x0: float
    y0: float
    x1: float
    y1: float

    @property
    def cx(self) -> float:
        return (self.x0 + self.x1) / 2

    @property
    def cy(self) -> float:
        return (self.y0 + self.y1) / 2

    @property
    def area(self) -> float:
        return max(self.x1 - self.x0, 1) * max(self.y1 - self.y0, 1)


@dataclass
class FieldCell:
    section: str  # header | table | footer
    field: str
    cell: Cell
    row: int | None = None  # table data row, 1-based, top to bottom
    label: TextBox | None = None  # printed label inside the box (excluded from the value)


@dataclass
class Layout:
    fields: list[FieldCell] = field(default_factory=list)
    table_rows: int = 0
    warnings: list[str] = field(default_factory=list)
    form: str = "routing"  # which form's field formats apply (see formats.format_of)


def norm(text: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", text.upper())


# Printed labels are letters; OCR often swaps in look-alike digits ("JOB N0.").
_LOOKALIKE = str.maketrans({"0": "O", "1": "I", "5": "S", "8": "B"})


def label_score(text: str, label: str) -> float:
    """How well an OCR line matches a printed label ("A|B": the best of the alternatives)."""
    if "|" in label:
        return max(label_score(text, alt) for alt in label.split("|"))
    a, b = norm(text).translate(_LOOKALIKE), norm(label).translate(_LOOKALIKE)
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0
    # A label is short; allow it to be the start of a longer OCR line ("JOB NO. 48213").
    if len(a) > len(b) and a.startswith(b):
        return 0.95
    return SequenceMatcher(None, a, b).ratio()


def is_form(texts: list[str], markers: tuple[str, ...]) -> bool:
    joined = " " + " ".join(norm(t) for t in texts) + " "
    return sum(1 for m in markers if norm(m) in joined) >= 2


def is_routing_sheet(texts: list[str]) -> bool:
    return is_form(texts, FORM_MARKERS)


def _cell_of(box: TextBox, cells: list[Cell]) -> Cell | None:
    best, best_ov = None, 0.0
    for c in cells:
        ov = c.overlap(box.x0, box.y0, box.x1, box.y1)
        if ov > best_ov:
            best, best_ov = c, ov
    return best if best_ov >= 0.5 * box.area else None


def _x_iou(a: Cell, b: Cell) -> float:
    inter = min(a.x1, b.x1) - max(a.x0, b.x0)
    union = max(a.x1, b.x1) - min(a.x0, b.x0)
    return max(inter, 0) / union if union else 0.0


def _rows(cells: list[Cell], tol: float) -> list[list[Cell]]:
    """Group cells whose vertical centres are within tol, each row sorted left to right."""
    rows: list[list[Cell]] = []
    for c in sorted(cells, key=lambda c: c.cy):
        if rows and abs(c.cy - np.mean([r.cy for r in rows[-1]])) <= tol:
            rows[-1].append(c)
        else:
            rows.append([c])
    return [sorted(r, key=lambda c: c.x0) for r in rows]


def _find_table(rows: list[list[Cell]]) -> tuple[int, int] | None:
    """Longest run of consecutive rows with the same column edges (>= 5 columns)."""
    best: tuple[int, int] | None = None
    i = 0
    while i < len(rows):
        ref = rows[i]
        if len(ref) < 5:
            i += 1
            continue
        j = i + 1
        while j < len(rows) and len(rows[j]) == len(ref) and all(
            _x_iou(a, b) > 0.8 for a, b in zip(ref, rows[j])
        ):
            j += 1
        if best is None or (j - i) > (best[1] - best[0]):
            best = (i, j)
        i = j
    if best is None or best[1] - best[0] < 3:
        return None
    return best


def build_layout(cells: list[Cell], boxes: list[TextBox], spec: FormSpec = ROUTING) -> Layout:
    TABLE_COLUMNS = spec.table_columns  # noqa: N806  (the spec's, not the routing sheet's)
    out = Layout(form=spec.key)
    if not cells:
        out.warnings.append("no ruled boxes found")
        return out

    tol = float(np.median([c.h for c in cells])) * 0.35
    rows = _rows(cells, tol)
    span = _find_table(rows)
    if span is None:
        out.warnings.append(f"{spec.table_label} not found")
        return out
    head_i, end_i = span
    header_row, data_rows = rows[head_i], rows[head_i + 1 : end_i]

    # Columns: printed labels first, then position for anything the OCR missed.
    col_names: list[str | None] = [None] * len(header_row)
    for b in boxes:
        c = _cell_of(b, header_row)
        if c is None:
            continue
        name, score = max(((f, label_score(b.text, lbl)) for f, lbl in TABLE_COLUMNS), key=lambda t: t[1])
        if score >= LABEL_MATCH_MIN:
            col_names[header_row.index(c)] = name
    if len(header_row) == len(TABLE_COLUMNS):
        col_names = [n or TABLE_COLUMNS[k][0] for k, n in enumerate(col_names)]
    else:
        out.warnings.append(f"table has {len(header_row)} columns, expected {len(TABLE_COLUMNS)}")

    for r, row in enumerate(data_rows, start=1):
        for k, c in enumerate(row):
            if col_names[k]:
                out.fields.append(FieldCell("table", col_names[k], c, row=r))
    out.table_rows = len(data_rows)

    table_top = min(c.y0 for c in header_row)
    table_bottom = max(c.y1 for c in data_rows[-1]) if data_rows else max(c.y1 for c in header_row)
    above = [c for row in rows[:head_i] for c in row if c.y1 <= table_top + tol]
    below = [c for row in rows[end_i:] for c in row if c.y0 >= table_bottom - tol]
    out.fields += _label_boxes("header", above, spec.header_fields, boxes, out.warnings, spec.optional_header)
    out.fields += _label_boxes("footer", below, spec.footer_fields, boxes, out.warnings, spec.optional_footer)
    return out


def _label_boxes(
    section: str, cells: list[Cell], expected: list[tuple[str, str]], boxes: list[TextBox], warnings: list[str],
    optional: list[tuple[str, str]] = (),
) -> list[FieldCell]:
    """Name each box by the printed label inside it; fall back to reading order (expected fields only)."""
    if not cells:
        return []
    ordered = [c for row in _rows(cells, float(np.median([c.h for c in cells])) * 0.35) for c in row]
    named: dict[int, FieldCell] = {}
    used: set[str] = set()
    for b in sorted(boxes, key=lambda b: (b.cy, b.cx)):
        c = _cell_of(b, ordered)
        if c is None or id(c) in named:
            continue
        # A label sits in the top part of its box.
        if b.cy > c.y0 + c.h * 0.5:
            continue
        name, score = max(((f, label_score(b.text, lbl)) for f, lbl in [*expected, *optional]), key=lambda t: t[1])
        if score >= LABEL_MATCH_MIN and name not in used:
            named[id(c)] = FieldCell(section, name, c, label=b)
            used.add(name)

    if len(ordered) == len(expected):
        for c, (name, _) in zip(ordered, expected):
            if id(c) not in named and name not in used:
                named[id(c)] = FieldCell(section, name, c)
                used.add(name)
    missing = [n for n, _ in expected if n not in used]
    if missing:
        warnings.append(f"{section} boxes not found: {', '.join(missing)}")
    return [named[id(c)] for c in ordered if id(c) in named]
