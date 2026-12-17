"""What the matching engine reads and writes: plain data, no database, no images."""
from __future__ import annotations

from dataclasses import dataclass, field

SEVERITY = {
    "QUOTE_NOT_FOUND": "ERROR", "QUOTE_NOT_REFERENCED": "ERROR", "DUPLICATE_PO": "ERROR",
    "QTY_CHANGED": "ERROR", "PRICE_CHANGED": "ERROR", "PART_NOT_ON_ORDER": "ERROR", "PART_NO_NEAR_MATCH": "ERROR",
    "DATE_CHANGED": "WARN", "TERMS_CHANGED": "WARN", "SO_LINE_NOT_ORDERED": "WARN",
    "AMBIGUOUS_CHARACTER": "WARN", "CORRECTION_ON_PO": "WARN", "DITTO_MARK": "WARN", "UNCERTAIN_READING": "WARN",
    "SPLIT": "INFO", "REORDERED": "INFO", "VALUE_NORMALIZED": "INFO",
}
RANK = {"INFO": 0, "WARN": 1, "ERROR": 2}
# Codes that describe how the line compares with the order (the `results` of a line), as opposed to
# reading doubts and information.
LINE_RESULT_CODES = ("PART_NOT_ON_ORDER", "PART_NO_NEAR_MATCH", "QTY_CHANGED", "PRICE_CHANGED", "DATE_CHANGED")
BLOCKING = ("QUOTE_NOT_FOUND", "QUOTE_NOT_REFERENCED", "DUPLICATE_PO")


@dataclass
class Val:
    """One value read from the PO: what it means, how it was written, and what the reader doubted."""

    value: object = None            # parsed: "PN-44", 10, 1250.0, "2026-12-22", "Net 30"
    text: str = ""                  # as read (after the field's format check)
    raw: str = ""                   # the reader's first reading, before the format check
    flags: tuple = ()
    needs_review: bool = False
    cell_id: str | None = None

    @property
    def blank(self) -> bool:
        return self.value is None and not self.text

    def has(self, flag: str) -> bool:
        return flag in self.flags


@dataclass
class PoLineIn:
    row: int
    part_no: Val
    qty: Val
    unit_price: Val
    requested_date: Val


@dataclass
class PoIn:
    file: str
    po_no: Val
    quote_no: Val
    terms: Val
    lines: list[PoLineIn] = field(default_factory=list)


@dataclass
class OrderLineIn:
    line_no: int
    part_no: str
    qty: int
    unit_price: float
    requested_date: str | None  # ISO
    terms: str | None


@dataclass
class Finding:
    code: str
    row: int | None           # PO line (None: the PO as a whole)
    so_line: int | None
    field: str
    po_value: str
    so_value: str
    message: str = ""
    suggested_value: str | None = None

    @property
    def severity(self) -> str:
        return SEVERITY[self.code]


@dataclass
class LineResult:
    row: int
    so_line: int | None
    part_no: str
    results: list[str] = field(default_factory=list)   # LINE_RESULT_CODES, or NOT_MATCHED
    flags: list[str] = field(default_factory=list)     # SPLIT, REORDERED
    qty: int | None = None
    unit_price: float | None = None
    requested_date: str | None = None


@dataclass
class PoMatch:
    quote_id: str | None                 # the quote the lines were compared with (None: nothing compared)
    lines: list[LineResult]
    findings: list[Finding]
    blocked: bool = False                # nothing could be compared (duplicate, unknown or missing quote)
