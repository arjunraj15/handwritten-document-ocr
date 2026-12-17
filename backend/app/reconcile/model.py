"""What the rules engine reads and writes.

The engine never looks at images, cells or the database directly. It reads a `SheetIn`
(built from a sheet record, or from ground truth in the answer-key test) and `JobFacts`
(one job from the job data snapshot), and returns `Finding`s.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date

# Severities follow the answer key (synthetic_data/.../expected/expected_exceptions.csv).
SEVERITY = {
    "JOB_NOT_FOUND": "ERROR",
    "HOURS_MISMATCH": "ERROR",
    "QTY_MISMATCH": "ERROR",
    "MISSING_IN_JOB_DATA": "ERROR",
    "DUPLICATE_ENTRY": "ERROR",
    "IMPLAUSIBLE_HOURS": "ERROR",
    "MISSING_VALUE": "ERROR",
    "MISSED_SCAN": "WARN",
    "MISSING_ON_ROUTING": "WARN",
    "AMBIGUOUS_CHARACTER": "WARN",
    "LOW_CONTRAST_INK": "WARN",
    "CORRECTION_ON_SHEET": "WARN",
    "JOB_REF_UNCLEAR": "WARN",
    "UNCERTAIN_READING": "WARN",  # OCR/VLM doubt not covered by a more specific code
    "UNIT_NORMALIZED": "INFO",
    "MULTI_DAY_SPLIT": "INFO",
}
SEVERITY_ORDER = {"ERROR": 0, "WARN": 1, "INFO": 2}

# Reading doubts the engine understands. Sheet records and ground truth are mapped onto these.
AMBIGUOUS = "ambiguous"  # a character could be read two ways (12O, l.7)
LOW_CONTRAST = "low_contrast"  # faint ink
CORRECTION = "correction"  # a value crossed out and rewritten
SMUDGED = "smudged"
UNSURE = "unsure"  # any other reason the value was sent to review


@dataclass
class Val:
    value: object = None
    text: str = ""
    doubts: set[str] = field(default_factory=set)
    cell_id: str | None = None

    @property
    def blank(self) -> bool:
        return self.value is None and not self.text


@dataclass
class RowIn:
    row: int
    op_seq: Val
    date: Val
    operator: Val
    hours: Val
    qty_good: Val
    qty_scrap: Val
    worked: bool  # anything handwritten in the shop-floor columns
    work_center: Val = field(default_factory=Val)  # as on the sheet (used when the op is not in the job data)

    def vals(self) -> dict[str, Val]:
        return {"op_seq": self.op_seq, "date": self.date, "operator": self.operator, "hours": self.hours,
                "qty_good": self.qty_good, "qty_scrap": self.qty_scrap}


@dataclass
class SheetIn:
    file: str
    job_no: Val
    part_no: str | None
    qty_ordered: int | None
    rows: list[RowIn]


@dataclass
class ScanFact:
    scan_id: str
    op_seq: int
    scan_date: date | None
    operator: str | None
    hours: float | None
    qty_good: int | None
    qty_scrap: int | None


@dataclass
class OpFact:
    op_seq: int
    description: str | None
    work_center: str | None
    est_hours: float | None


@dataclass
class JobFacts:
    job_no: str
    part_no: str | None
    qty_ordered: int | None
    ops: dict[int, OpFact]
    scans: list[ScanFact]

    def scans_for(self, op_seq: int) -> list[ScanFact]:
        return [s for s in self.scans if s.op_seq == op_seq]


@dataclass
class Finding:
    code: str
    job_no: str | None
    row: int | None
    op_seq: int | None
    field: str
    sheet_value: str
    job_data_value: str
    message: str
    suggested_value: str | None = None
    cell_ids: list[str] = field(default_factory=list)

    @property
    def severity(self) -> str:
        return SEVERITY[self.code]

    def key(self) -> tuple:
        return (self.job_no, self.row, self.op_seq, self.field, self.code)
