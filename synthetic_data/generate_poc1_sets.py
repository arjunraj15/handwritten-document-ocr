#!/usr/bin/env python3
"""
POC 1 test data in a realistic shop-floor style, as two separate sets.

    python generate_poc1_sets.py

writes
    poc1_set1_correct/   5 routing sheets that agree with the job data exactly (expect no exceptions)
    poc1_set2_errors/   10 routing sheets, each with one or two known problems (answer key included)

Each set has routing_sheets/, ground_truth/, job_data/job_data.csv (all job data in one CSV),
expected/ and SCENARIOS.md.
Operators print their name on the sheet, work centres are machine-level codes, inspectors stamp,
and time scans carry clock-in/out, setup/run and the terminal. Operations are kept in plain words.
Every company, person, part and number is made up. Fixed seed: a re-run gives the same files.
"""
from __future__ import annotations

import random
import sys
from dataclasses import dataclass, field
from pathlib import Path

from PIL import Image, ImageDraw

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import generate as g  # noqa: E402

SEED = 4825

# --------------------------------------------------------------------------------------
# Reference data
# --------------------------------------------------------------------------------------
# initials, employee_no, first, last, job title, department, shift, inspection stamp, hand
OPERATORS = [
    ("RM", "E1013", "Ryan", "Mills", "Production Supervisor", "Production", "1st", "", "B"),
    ("OW", "E1103", "Owen", "Whitaker", "Material Handler / Saw Operator", "Machining", "1st", "", "B"),
    ("DK", "E1042", "Daniel", "Kowalski", "CNC Machinist II", "Machining", "1st", "", "A"),
    ("JS", "E1057", "Jasmine", "Soto", "CNC Machinist I", "Machining", "2nd", "", "C"),
    ("MA", "E1066", "Marco", "Alvarez", "Bench Technician", "Machining", "1st", "", "B"),
    ("HB", "E1110", "Hannah", "Brooks", "CMM Programmer / Inspector", "Quality", "1st", "Q09", "D"),
    ("TP", "E1088", "Thanh", "Pham", "Finishing Technician", "Finishing", "1st", "", "B"),
    ("PN", "E1095", "Priya", "Nair", "Paint Technician", "Finishing", "1st", "", "A"),
    ("LB", "E1031", "Lucie", "Baptiste", "Senior Quality Inspector", "Quality", "1st", "Q14", "D"),
    ("CV", "E1074", "Carla", "Vance", "Assembly Technician", "Assembly", "1st", "", "C"),
]
OPER = {o[0]: o for o in OPERATORS}
STAMP = {o[0]: o[7] for o in OPERATORS}


def short_name(ini):
    o = OPER[ini]
    return f"{o[2][0]}. {o[3]}"


# code, description, machine / asset, department, rate
WORK_CENTERS = [
    ("SAW-01", "Saw / cut-off", "Kasto Win A 4.6 band saw", "Machining", 85),
    ("5AX-02", "CNC machining - 5-axis mill", "DMG Mori DMU 65 monoBLOCK", "Machining", 165),
    ("VMC-03", "CNC machining - 3-axis mill", "Haas VF-4SS", "Machining", 135),
    ("LTH-01", "CNC machining - lathe", "Okuma LB3000 EX II", "Machining", 135),
    ("DEB-01", "Deburr & edge break", "Bench cell 1", "Machining", 78),
    ("CMM-01", "In-process inspection (CMM)", "Zeiss Contura G2", "Quality", 120),
    ("FIN-01", "Chemical conversion coating", "Chem film line", "Finishing", 96),
    ("PNT-02", "Prime & paint", "Paint booth 2 (downdraft)", "Finishing", 104),
    ("MRK-01", "Part marking", "Fiber laser marker", "Finishing", 72),
    ("QC-FI", "Final inspection", "Final inspection bench", "Quality", 110),
    ("ASY-01", "Assembly", "Assembly cell 1", "Assembly", 98),
    ("PKG-01", "Pack & label", "Shipping", "Logistics", 65),
]
WC = {w[0]: w for w in WORK_CENTERS}

CUSTOMERS = [
    ("C100", "Meridian Jet Services", "Y", "Net 30", "Diana Reyes", "Wichita, KS"),
    ("C101", "Halcyon Aviation", "N", "Net 45", "Michael Okafor", "Teterboro, NJ"),
    ("C102", "Aurelia Private Air", "N", "Net 30", "Diana Reyes", "Van Nuys, CA"),
]
CUST = {c[0]: c for c in CUSTOMERS}
REP_SHORT = {"Diana Reyes": "D. Reyes", "Michael Okafor": "M. Okafor"}

# Plain-language operation templates: title, instruction, work centre
T = {
    "cut": ("Cut material", "Cut material into {q} pieces.", "SAW-01"),
    "mill5": ("Machine bracket", "Machine to drawing. Check first part.", "5AX-02"),
    "mill3": ("Machine part", "Machine to drawing. Check first part.", "VMC-03"),
    "turn": ("Turn part", "Turn to drawing. Check first part.", "LTH-01"),
    "deburr": ("Remove sharp edges", "Smooth all edges by hand.", "DEB-01"),
    "cmm": ("Check measurements", "Measure holes and size against drawing.", "CMM-01"),
    "coat": ("Coat parts", "Apply protective coating. Cover the holes.", "FIN-01"),
    "paint": ("Paint", "Prime, then paint as on drawing.", "PNT-02"),
    "mark": ("Mark part number", "Mark part number on each part.", "MRK-01"),
    "assy": ("Assemble", "Assemble to drawing. Check it works.", "ASY-01"),
    "final": ("Final inspection", "Check all parts. Sign off for shipping.", "QC-FI"),
    "pack": ("Pack & label", "Bag, box and label each part.", "PKG-01"),
}


def _dur(a, b):
    ha, ma = map(int, a.split(":"))
    hb, mb = map(int, b.split(":"))
    return round(((hb * 60 + mb) - (ha * 60 + ma)) / 60, 2)


@dataclass
class Op:
    seq: int
    key: str
    date: str                 # M/D as written
    oper: str                 # initials
    scans: list               # "07:00-08:24" (run) or "S06:48-08:00" (setup)
    good: int | None = None   # defaults to the job qty
    scrap: int = 0
    note: str = ""
    est: float | None = None
    instr: str | None = None
    # how the sheet differs from the job data (error cases)
    sheet_hours: float | None = None   # value written on the sheet, if not the scan total
    w_hours: str | None = None         # exact text written for hours (look-alikes)
    sheet_good: int | None = None
    w_good: str | None = None
    struck: str | None = None          # hours value crossed out, correct value written beside it
    faint: bool = False                # light pencil
    blank_hours: bool = False
    empty: bool = False                # pre-printed row nobody filled in
    planned: bool = True               # False: hand-added line (not pre-printed)
    in_plan: bool = True               # in job_operations.csv
    scanned: bool = True               # has time scans in the job data
    dup: bool = False                  # the same line written again at the bottom
    title: str = field(init=False)
    wc: str = field(init=False)

    def __post_init__(self):
        self.title, instr, self.wc = T[self.key]
        self.instr = self.instr or instr

    @property
    def scan_hours(self):
        return round(sum(_dur(*s.lstrip("S").split("-")) for s in self.scans), 2)

    @property
    def hours_on_sheet(self):
        return self.sheet_hours if self.sheet_hours is not None else round(self.scan_hours, 1)


@dataclass
class Job:
    job_no: str
    cust: str
    part: str
    rev: str
    desc: str
    material: str
    qty: int
    po: str
    quote: str
    released: str
    due: str
    ops: list
    scenario: str
    priority: str = "Standard"
    sheet_no: str | None = None        # job number as written on the sheet, if different
    exceptions: list = field(default_factory=list)

    def __post_init__(self):
        for o in self.ops:
            if o.good is None:
                o.good = self.qty
            o.instr = o.instr.format(q=self.qty)

    @property
    def written_no(self):
        return self.sheet_no or self.job_no


def X(op, field_, code, sheet_value, job_value, resolution, resolved, dup=False, severity=None):
    return dict(op=op, field=field_, code=code, sheet_value=sheet_value, job_value=job_value,
                resolution=resolution, resolved=resolved, dup=dup, severity=severity)


# --------------------------------------------------------------------------------------
# Set 1: correct jobs
# --------------------------------------------------------------------------------------
SET1 = [
    Job("48250", "C100", "CAB-2216", "C", "Bracket, galley monument hinge", "AL 7075-T7351 plate", 40,
        "MJS-PO-2026-1187", "Q-19861", "12/8", "12/22", [
            Op(10, "cut", "12/9", "OW", ["07:00-08:24"], note="Lot 23817", est=1.5),
            Op(20, "mill5", "12/10", "DK", ["S06:48-08:00", "08:00-15:24"], est=9.0),
            Op(30, "deburr", "12/11", "MA", ["07:12-09:30"], est=2.5),
            Op(40, "cmm", "12/11", "HB", ["10:00-11:36"], est=1.5),
            Op(50, "coat", "12/12", "TP", ["08:30-10:18"], note="Batch 1212", est=2.0),
            Op(60, "paint", "12/14", "PN", ["S07:00-07:30", "07:30-09:42"], est=3.0),
            Op(70, "mark", "12/14", "TP", ["13:00-13:42"], est=0.75),
            Op(80, "final", "12/15", "LB", ["08:00-09:30"], note="All OK", est=1.5),
        ], "Eight operations, four hands, two inspection stamps. Everything matches the job data."),
    Job("48251", "C101", "SCV-0418", "B", "Cover, seat track", "AL 6061-T6 sheet, 0.063 in", 24,
        "HA-77412", "Q-19864", "12/7", "12/18", [
            Op(10, "cut", "12/7", "OW", ["07:00-07:54"], est=1.0),
            Op(20, "mill3", "12/8", "JS", ["S06:30-07:18", "07:18-11:30"], est=5.0),
            Op(30, "deburr", "12/8", "MA", ["12:30-13:48"], est=1.5),
            Op(40, "paint", "12/9", "PN", ["08:00-10:06"], est=2.0, instr="Paint black, satin finish."),
            Op(50, "final", "12/10", "LB", ["09:00-09:48"], est=1.0),
        ], "Short five-step job with a pencil hand (J. Soto). Everything matches the job data."),
    Job("48252", "C102", "PIN-0730", "A", "Pin, cabinet door hinge", "Stainless steel 303 bar, 0.375 in", 100,
        "APA-3310", "Q-19870", "12/9", "12/21", [
            Op(10, "cut", "12/9", "OW", ["13:00-14:12"], est=1.0, instr="Cut bar into {q} pieces."),
            Op(20, "turn", "12/10", "DK", ["S06:42-07:30", "07:30-13:30"], est=7.0),
            Op(30, "deburr", "12/11", "MA", ["07:00-08:00"], est=1.0, instr="Tumble parts to remove burrs."),
            Op(40, "cmm", "12/11", "HB", ["09:00-09:42"], est=0.75, instr="Check diameter and length on 10 parts."),
            Op(50, "mark", "12/12", "TP", ["08:00-09:30"], est=1.5),
            Op(60, "final", "12/14", "LB", ["10:00-10:48"], est=1.0),
        ], "Turned part, qty 100 (three-digit quantities). Everything matches the job data."),
    Job("48253", "C100", "DRW-2290", "A", "Drawer, galley, soft-close", "AL 6061-T6 sheet + slide kit SK-12", 12,
        "MJS-PO-2026-1203", "Q-19873", "12/10", "12/23", [
            Op(10, "mill3", "12/10", "JS", ["S13:00-13:36", "13:36-18:00"], est=5.0,
               instr="Machine drawer front and sides."),
            Op(20, "deburr", "12/11", "MA", ["10:00-11:12"], est=1.0),
            Op(30, "assy", "12/14", "CV", ["07:00-11:00"], est=4.0,
               instr="Fit slides and front. Check it opens smoothly."),
            Op(40, "final", "12/15", "HB", ["13:00-14:00"], est=1.0),
            Op(50, "pack", "12/15", "CV", ["14:30-15:18"], est=1.0, note="12 boxes"),
        ], "Assembly job ending in pack & label. Everything matches the job data.", priority="Expedite"),
    Job("48254", "C101", "ARM-1502", "D", "Bracket, seat armrest", "AL 7075-T7351 plate", 30,
        "HA-77430", "Q-19876", "12/10", "12/22", [
            Op(10, "cut", "12/11", "OW", ["07:00-08:12"], note="Lot 24102", est=1.0),
            Op(20, "mill5", "12/11", "DK", ["S08:30-09:30", "09:30-15:00"], est=6.5),
            Op(30, "deburr", "12/14", "MA", ["07:00-08:48"], est=2.0),
            Op(40, "cmm", "12/14", "HB", ["10:00-11:12"], est=1.0),
            Op(50, "coat", "12/15", "TP", ["08:00-09:30"], note="Batch 1215", est=1.5),
            Op(60, "final", "12/16", "LB", ["08:00-09:00"], est=1.0),
        ], "Six operations, two inspection stamps. Everything matches the job data."),
]

# --------------------------------------------------------------------------------------
# Set 2: error cases
# --------------------------------------------------------------------------------------
SET2 = [
    Job("48260", "C100", "LAT-0415", "C", "Latch, galley door", "AL 6061-T6 bar", 50,
        "MJS-PO-2026-1190", "Q-19880", "12/8", "12/18", [
            Op(10, "cut", "12/9", "OW", ["07:00-07:48"], est=1.0),
            Op(20, "mill3", "12/9", "JS", ["S08:00-08:30", "08:30-11:30"], est=3.5, sheet_hours=7.0),
            Op(30, "deburr", "12/10", "MA", ["07:00-08:00"], est=1.0),
            Op(40, "final", "12/10", "LB", ["13:00-13:42"], est=1.0),
        ], "Hours on the sheet do not match the time scans: OP 20 says 7.0 h, scans add up to 3.5 h.",
        exceptions=[X(20, "hours", "HOURS_MISMATCH", "7.0", "3.5",
                      "Sheet 7.0 h vs job data 3.5 h. Reviewer corrects to 3.5.", 3.5)]),
    Job("48261", "C102", "HNG-0332", "A", "Hinge, cabinet door, stainless", "Stainless steel 304 sheet", 100,
        "APA-3318", "Q-19882", "12/8", "12/19", [
            Op(10, "cut", "12/9", "OW", ["07:00-08:00"], est=1.0),
            Op(20, "mill3", "12/10", "DK", ["S06:30-07:18", "07:18-12:30"], est=6.0),
            Op(30, "deburr", "12/11", "MA", ["07:00-08:30"], est=1.5, sheet_good=95, scrap=5),
            Op(40, "final", "12/11", "LB", ["14:00-14:54"], est=1.0, good=95),
        ], "Quantity mismatch: OP 30 says 95 good + 5 scrap, the time scan says 100 good.",
        exceptions=[X(30, "qty_good", "QTY_MISMATCH", "95", "100",
                      "Sheet 95 good + 5 scrap; time scan 100 good. Final inspection also counted 95. "
                      "Reviewer accepts 95.", 95)]),
    Job("48262", "C101", "PNL-3305", "B", "Panel, bulkhead trim", "AL honeycomb panel, 0.5 in", 8,
        "HA-77418", "Q-19884", "12/9", "12/21", [
            Op(10, "cut", "12/10", "OW", ["07:00-07:42"], est=1.0),
            Op(20, "mill3", "12/10", "JS", ["S08:00-09:00", "09:00-13:00"], est=5.0),
            Op(30, "deburr", "12/11", "MA", ["07:00-09:00"], est=2.0, dup=True),
            Op(40, "paint", "12/11", "PN", ["10:00-13:00"], est=3.0),
            Op(50, "final", "12/14", "LB", ["08:00-08:48"], est=1.0),
        ], "OP 30 written twice (same date, operator, hours and qty). Bill 2.0 h, not 4.0 h.",
        exceptions=[X(30, "hours", "DUPLICATE_ENTRY", "2.0 (repeat of row 3; sheet total for OP 30 = 4.0)", "2.0",
                      "Same op, date, operator, hours and qty as row 3. Bill once.", 0.0, dup=True)]),
    Job("48263", "C100", "BRK-0955", "A", "Bracket, mounting", "AL 6061-T6 plate", 60,
        "MJS-PO-2026-1195", "Q-19886", "12/9", "12/18", [
            Op(10, "cut", "12/10", "OW", ["07:00-08:00"], est=1.0),
            Op(20, "mill5", "12/11", "DK", ["S06:30-07:06", "07:06-09:06"], est=3.0, sheet_hours=26.0),
            Op(30, "deburr", "12/11", "MA", ["10:00-11:30"], est=1.5),
            Op(40, "final", "12/14", "LB", ["08:00-08:48"], est=1.0),
        ], "26.0 h written for one operation on one day (scans say 2.6 h): decimal point missed.",
        exceptions=[X(20, "hours", "IMPLAUSIBLE_HOURS", "26.0", "2.6",
                      "26 h on one operation in one day is more than a shift; decimal point likely missed.", 2.6),
                    X(20, "hours", "HOURS_MISMATCH", "26.0", "2.6", "Reviewer corrects to time scan 2.6 h.", 2.6)]),
    Job("48264", "C102", "CAB-1145", "A", "Door, galley cabinet", "AL 6061-T6 sheet + veneer", 10,
        "APA-3322", "Q-19888", "12/9", "12/22", [
            Op(10, "cut", "12/10", "OW", ["07:00-07:36"], est=0.5),
            Op(20, "mill3", "12/10", "JS", ["S08:00-08:30", "08:30-12:00"], est=4.0),
            Op(30, "deburr", "12/11", "MA", ["07:00-08:12"], est=1.0),
            Op(40, "paint", "12/14", "PN", [], est=2.0, sheet_hours=1.8, scanned=False),
            Op(50, "final", "12/15", "LB", ["08:00-08:42"], est=1.0),
            Op(35, "deburr", "12/11", "MA", [], sheet_hours=1.0, good=2, note="Redo 2 doors",
               planned=False, in_plan=False, scanned=False),
        ], "Hand-added rework line (OP 35) that is not in the job data, and no time scan for OP 40.",
        exceptions=[X(40, "hours", "MISSED_SCAN", "1.8", "(no scan)",
                      "No time scan for OP 40. Accept the sheet value after confirming with the operator.", 1.8),
                    X(35, "hours", "MISSING_IN_JOB_DATA", "1.0", "(op not in job data)",
                      "OP 35 is not in the job's operation list. Reviewer decides; suggested: do not bill "
                      "internal rework.", 0.0)]),
    Job("48265", "C101", "SEAT-2210", "A", "Frame, seat swivel base", "AL 7075-T7351 plate", 6,
        "HA-77425", "Q-19890", "12/10", "12/23", [
            Op(10, "cut", "12/11", "OW", ["07:00-07:48"], est=1.0),
            Op(20, "mill5", "12/11", "DK", ["S08:00-09:00", "09:00-14:12"], est=6.0),
            Op(30, "deburr", "12/14", "MA", ["07:00-08:24"], est=1.5),
            Op(40, "paint", "12/14", "PN", ["10:00-12:30"], est=2.5, empty=True),
            Op(50, "final", "12/15", "LB", ["08:00-09:00"], est=1.0),
        ], "OP 40 (Paint) printed on the sheet but left empty; the job data has a 2.5 h scan for it.",
        exceptions=[X(40, "hours", "MISSING_ON_ROUTING", "(row empty)", "2.5",
                      "Pre-printed OP 40 row left empty but the job data has a 2.5 h scan. Confirm with shop.", 2.5)]),
    Job("48266", "C100", "TRAY-0620", "B", "Tray table, folding", "AL 6061-T6 sheet", 20,
        "MJS-PO-2026-1199", "Q-19892", "12/10", "12/22", [
            Op(10, "cut", "12/11", "OW", ["08:30-09:18"], est=1.0),
            Op(20, "mill3", "12/11", "JS", ["S10:00-10:30", "10:30-14:30"], est=4.5),
            Op(30, "deburr", "12/14", "MA", ["09:00-10:06"], est=1.0),
            Op(40, "final", "12/14", "LB", ["13:00-13:48"], est=1.0),
        ], "Job number written as 48626, which is not in the job data; the real job is 48266 (digits swapped).",
        sheet_no="48626",
        exceptions=[X(None, "job_no", "JOB_NOT_FOUND", "48626", "(no job 48626)",
                      "Suggest job 48266 (two digits swapped; same part TRAY-0620 and qty 20). Reviewer confirms.",
                      "48266")]),
    Job("48267", "C102", "LMP-0811", "A", "Housing, reading lamp", "AL 6061-T6 bar", 30,
        "APA-3329", "Q-19894", "12/10", "12/23", [
            Op(10, "cut", "12/11", "OW", ["10:00-10:54"], est=1.0),
            Op(20, "turn", "12/14", "DK", ["S06:30-07:12", "07:12-11:30"], est=5.0, struck="4.5"),
            Op(30, "deburr", "12/14", "MA", ["13:00-14:06"], est=1.0),
            Op(40, "coat", "12/15", "TP", ["08:00-09:36"], est=1.5),
            Op(50, "final", "12/16", "LB", ["08:00-08:54"], est=1.0),
        ], "A crossed-out value: OP 20 hours 4.5 struck through, 5.0 written beside it.",
        exceptions=[X(20, "hours", "CORRECTION_ON_SHEET", "~~4.5~~ 5.0", "5.0",
                      "4.5 crossed out, 5.0 written beside it. Use 5.0 (matches the job data).", 5.0)]),
    Job("48268", "C100", "KNB-0204", "A", "Knob, cabinet, polished", "Brass C360 bar, 0.75 in", 40,
        "MJS-PO-2026-1206", "Q-19896", "12/11", "12/22", [
            Op(10, "cut", "12/14", "OW", ["07:00-07:30"], est=0.5),
            Op(20, "turn", "12/14", "DK", ["S08:00-08:30", "08:30-09:30"], est=1.5, w_hours="l.5"),
            Op(30, "deburr", "12/15", "MA", ["07:00-08:00"], est=1.0, w_good="4O"),
            Op(40, "final", "12/15", "LB", ["10:00-10:36"], est=0.5),
        ], "Look-alike characters: hours written 'l.5' (letter l) and qty written '4O' (letter O).",
        exceptions=[X(20, "hours", "AMBIGUOUS_CHARACTER", "l.5", "1.5",
                      "Written 'l.5' (lowercase L). Expect low confidence; value 1.5 matches the job data.", 1.5),
                    X(30, "qty_good", "AMBIGUOUS_CHARACTER", "4O", "40",
                      "Written '4O' (letter O). Expect low confidence; value is 40.", 40)]),
    Job("48269", "C101", "VNT-0330", "B", "Grille, air vent", "AL 5052-H32 sheet", 24,
        "HA-77436", "Q-19898", "12/11", "12/23", [
            Op(10, "cut", "12/14", "OW", ["07:00-07:42"], est=1.0),
            Op(20, "mill3", "12/14", "JS", ["S08:00-08:30", "08:30-11:00"], est=3.0, faint=True),
            Op(30, "deburr", "12/15", "MA", ["07:00-08:18"], est=1.5, blank_hours=True),
            Op(40, "paint", "12/15", "PN", ["10:00-11:30"], est=1.5),
            Op(50, "final", "12/16", "LB", ["08:00-08:36"], est=0.5),
        ], "Faint pencil on OP 20 and a blank hours cell on OP 30.",
        exceptions=[X(20, "hours", "LOW_CONTRAST_INK", "3.0", "3.0",
                      "Light pencil. Expect low confidence; value 3.0 matches the job data.", 3.0),
                    X(30, "hours", "MISSING_VALUE", "(blank)", "1.3",
                      "Hours left blank. Time scan has 1.3 h; reviewer confirms.", 1.3)]),
]

SEVERITY = {"JOB_NOT_FOUND": "ERROR", "HOURS_MISMATCH": "ERROR", "QTY_MISMATCH": "ERROR",
            "MISSING_IN_JOB_DATA": "ERROR", "DUPLICATE_ENTRY": "ERROR", "IMPLAUSIBLE_HOURS": "ERROR",
            "MISSING_VALUE": "ERROR", "MISSED_SCAN": "WARN", "MISSING_ON_ROUTING": "WARN",
            "AMBIGUOUS_CHARACTER": "WARN", "LOW_CONTRAST_INK": "WARN", "CORRECTION_ON_SHEET": "WARN"}

# --------------------------------------------------------------------------------------
# Drawing
# --------------------------------------------------------------------------------------
W, H = 2200, 1700
L, R = 80, 2120
COLS = [("OP", 80, 170), ("OPERATION", 170, 650), ("WORK CTR", 650, 820), ("DATE", 820, 960),
        ("OPERATOR", 960, 1250), ("HOURS", 1250, 1390), ("QTY GOOD", 1390, 1540),
        ("QTY SCRAP", 1540, 1690), ("INSP.", 1690, 1830), ("NOTES", 1830, 2120)]
CX = {n: (a, b) for n, a, b in COLS}
TOP, HEAD_H, ROW_H, ROWS = 560, 52, 92, 9
GREY = (95, 95, 95)


def fit(text, key, size, width):
    while size > 12 and g.font(key, size).getlength(text) > width:
        size -= 1
    return size


def sheet_rows(job):
    """Physical order on paper: pre-printed ops, then hand-added lines, then repeated lines."""
    rows = [(o, False) for o in job.ops if o.planned]
    rows += [(o, False) for o in job.ops if not o.planned]
    rows += [(o, True) for o in job.ops if o.dup]
    return rows


def stamp(sh, x, y, code, rng, rec=None):
    """Rubber inspection stamp: rounded box, INSP over the stamp number, patchy purple ink."""
    w, h = 96, 58
    tile = Image.new("L", (w, h), 0)
    td = ImageDraw.Draw(tile)
    td.rounded_rectangle((2, 2, w - 3, h - 3), radius=10, outline=255, width=4)
    td.text((w / 2, 17), "INSP", font=g.font("sans_bold", 15), fill=255, anchor="mm")
    td.text((w / 2, 39), code, font=g.font("sans_bold", 24), fill=255, anchor="mm")
    k = rng.uniform(0.75, 0.95)
    tile = tile.point(lambda v: int(v * k)).rotate(rng.uniform(-6, 6), expand=True)
    sh.img.paste(Image.new("RGB", tile.size, (120, 35, 120)), (int(x), int(y)), tile)
    bb = tile.getbbox()
    if rec:
        r = dict(rec)
        r.setdefault("written_as", code)
        r["source"] = "stamp"
        r["bbox"] = (int(x) + bb[0], int(y) + bb[1], int(x) + bb[2], int(y) + bb[3])
        sh.fields.append(r)


def draw(job: Job, rng):
    sh = g.Sheet((W, H), rng)
    d = sh.d
    cust = CUST[job.cust]

    d.rectangle((L, 52, L + 86, 138), fill=(24, 44, 84))
    sh.text((L + 43, 95), "CA", "sans_bold", 40, fill=(255, 255, 255), anchor="mm")
    sh.text((L + 110, 50), "CHOUFFANI AIR", "sans_bold", 46)
    sh.text((L + 112, 106), "Interiors & Completions  |  Manufacturing", "sans", 22, fill=GREY)
    sh.text((1100, 62), "MANUFACTURING ROUTING / JOB TRAVELER", "sans_bold", 30, anchor="ma")
    sh.text((1100, 104), "Controlled document  -  AS9100D", "sans", 20, fill=GREY, anchor="ma")
    sh.text((R, 58), "Form QF-8.5-02  Rev D", "sans", 22, anchor="ra")
    sh.text((R, 100), "Billing: TIME & MATERIAL", "sans_bold", 22, anchor="ra")

    hdr = [
        (170, 255, [(80, 420, "JOB NO.", None, None), (420, 760, "PART NO.", job.part, "part_no"),
                    (760, 860, "REV", job.rev, "rev"), (860, 1200, "DRAWING NO.", f"DWG-{job.part}", "drawing_no"),
                    (1200, 1700, "CUSTOMER", cust[1], "customer"), (1700, 2120, "CUSTOMER PO", job.po, "customer_po")]),
        (255, 340, [(80, 860, "DESCRIPTION", job.desc, "description"),
                    (860, 1480, "MATERIAL", job.material, "material"),
                    (1480, 1720, "QTY ORDERED", str(job.qty), "qty_ordered"),
                    (1720, 1860, "UOM", "EA", "uom"), (1860, 2120, "QUOTE NO.", job.quote, "quote_no")]),
        (340, 425, [(80, 380, "DATE RELEASED", job.released, "date_released"),
                    (380, 680, "DATE STARTED", None, None), (680, 980, "DUE DATE", job.due, "due_date"),
                    (980, 1300, "PLANNER", "J. Whitfield", "planner"),
                    (1300, 1620, "SALES REP", REP_SHORT[cust[4]], "salesperson"),
                    (1620, 1860, "PRIORITY", job.priority, "priority"),
                    (1860, 2120, "CUSTOMER ID", job.cust, "customer_id")]),
    ]
    for y0, y1, boxes in hdr:
        for x0, x1, label, val, fld in boxes:
            d.rectangle((x0, y0, x1, y1), outline=(0, 0, 0), width=2)
            sh.text((x0 + 10, y0 + 6), label, "sans", 17, fill=GREY)
            if val:
                sh.text((x0 + 14, y0 + 38), val, "sans", fit(val, "sans", 27, x1 - x0 - 26),
                        rec={"field": fld, "value": val})
    d.rectangle((L, 425, R, 530), outline=(0, 0, 0), width=2)
    sh.text((L + 10, 431), "QUALITY REQUIREMENTS / SPECIAL INSTRUCTIONS", "sans", 17, fill=GREY)
    sh.text((L + 14, 458), "AS9100D. C of C with shipment. Inspect first part before running the batch.", "sans", 24)
    sh.text((L + 14, 491), "Record actual hours to 0.1 h. Enter rework on a new line.", "sans", 24)

    hA = g.HANDS["A"]
    sh.hw(110, 200, job.written_no, hA, rec={"field": "job_no", "value": job.job_no if not job.sheet_no else job.sheet_no})
    first = job.ops[0].date
    sh.hw(400, 374, first, hA, size=36, rec={"field": "date_started", "value": g.md_to_iso(first)})

    bottom = TOP + HEAD_H + ROW_H * ROWS
    d.rectangle((L, TOP, R, TOP + HEAD_H), fill=(222, 226, 232))
    d.rectangle((L, TOP, R, bottom), outline=(0, 0, 0), width=2)
    for name, x0, x1 in COLS:
        sh.text((x0 + 8, TOP + 15), name, "sans_bold", 19)
        if x0 > L:
            d.line((x0, TOP, x0, bottom), fill=(0, 0, 0), width=2)
    for i in range(1, ROWS + 1):
        d.line((L, TOP + HEAD_H + i * ROW_H, R, TOP + HEAD_H + i * ROW_H), fill=(60, 60, 60), width=1)
    d.line((L, TOP + HEAD_H, R, TOP + HEAD_H), fill=(0, 0, 0), width=2)

    rows = sheet_rows(job)
    summary, total = [], 0.0
    for i, (op, repeat) in enumerate(rows):
        ry = TOP + HEAD_H + i * ROW_H
        base = {"row": i + 1, "op_seq": op.seq}
        hand = g.HANDS[OPER[op.oper][8]]
        faint = dict(opacity=0.42, color=(120, 120, 128), flags=["low_contrast"]) if op.faint else {}

        def cell(col, text, fld, value, size=None, h=hand, dx=12, opacity=1.0, color=None, flags=None):
            rec = dict(base, field=fld, value=value)
            if flags:
                rec["flags"] = flags
            return sh.hw(CX[col][0] + dx + rng.uniform(0, 10), ry + 20 + rng.uniform(-3, 4), text, h,
                         rec=rec, size=size, opacity=opacity, color=color)

        printed = op.planned and not repeat
        title = op.title if op.planned else "Rework edges"
        if printed:
            sh.text((CX["OP"][0] + 16, ry + 30), str(op.seq), "sans", 27, rec=dict(base, field="op_seq", value=op.seq))
            sh.text((CX["OPERATION"][0] + 10, ry + 14), op.title, "sans_bold", 23,
                    rec=dict(base, field="op_description", value=op.title))
            sh.text((CX["OPERATION"][0] + 10, ry + 52), op.instr, "sans",
                    fit(op.instr, "sans", 17, CX["OPERATION"][1] - CX["OPERATION"][0] - 18), fill=GREY)
            sh.text((CX["WORK CTR"][0] + 10, ry + 30), op.wc, "sans", 25,
                    rec=dict(base, field="work_center", value=op.wc))
        else:  # written by hand
            cell("OP", str(op.seq), "op_seq", op.seq, size=int(hand.size * 0.8))
            cell("OPERATION", title, "op_description", title, size=int(hand.size * 0.75))
            cell("WORK CTR", op.wc, "work_center", op.wc, size=int(hand.size * 0.7), dx=6)

        hours_val = None if (op.empty or op.blank_hours) else op.hours_on_sheet
        good_val = op.sheet_good if op.sheet_good is not None else op.good
        summary.append({"row": i + 1, "op_seq": op.seq, "pre_printed": printed, "operation": title,
                        "work_center": op.wc, "date": None if op.empty else g.md_to_iso(op.date),
                        "operator": None if op.empty else op.oper, "hours": hours_val,
                        "hours_written_as": None if hours_val is None else (op.w_hours or g.fmt_h(hours_val)),
                        "qty_good": None if op.empty else good_val, "qty_scrap": None if op.empty else op.scrap,
                        "writer": OPER[op.oper][8], "left_blank": op.empty, "repeat_of_earlier_row": repeat})
        if op.empty:
            continue
        cell("DATE", op.date, "date", g.md_to_iso(op.date), size=int(hand.size * 0.74), **faint)
        cell("OPERATOR", short_name(op.oper), "operator", op.oper, size=int(hand.size * 0.78), dx=8, **faint)
        if op.struck:
            small = int(hand.size * 0.72)
            old = cell("HOURS", op.struck, "hours_struck", float(op.struck), flags=["struck_through"], dx=0,
                       size=small)
            sh.strike(old, hand.color, width=3)
            sh.hw(old[2] + 10, ry + 22, g.fmt_h(hours_val), hand, size=small,
                  rec=dict(base, field="hours", value=hours_val, flags=["correction"]))
        elif hours_val is not None:
            flags = ["ambiguous"] if op.w_hours else None
            cell("HOURS", op.w_hours or g.fmt_h(hours_val), "hours", hours_val,
                 **({**faint} if faint else {"flags": flags}))
        if hours_val is not None:
            total += hours_val
        cell("QTY GOOD", op.w_good or str(good_val), "qty_good", good_val,
             **({**faint} if faint else {"flags": ["ambiguous"] if op.w_good else None}))
        cell("QTY SCRAP", str(op.scrap), "qty_scrap", op.scrap, **faint)
        if STAMP[op.oper] and op.key in ("cmm", "final"):
            stamp(sh, CX["INSP."][0] + 22 + rng.uniform(-4, 6), ry + 16 + rng.uniform(-3, 3), STAMP[op.oper], rng,
                  rec=dict(base, field="inspector", value=STAMP[op.oper]))
        if op.note:
            cell("NOTES", op.note, "note", op.note, size=int(hand.size * 0.7), dx=8)

    fy = bottom + 22
    total = round(total, 1)
    for x0, x1, label in [(80, 640, "PRODUCTION SUPERVISOR SIGN-OFF"), (640, 920, "DATE COMPLETED"),
                          (920, 1180, "TOTAL HOURS"), (1180, 1650, "QA RELEASE / C of C NO."),
                          (1650, 2120, "BILLING REVIEWED BY (office use)")]:
        d.rectangle((x0, fy, x1, fy + 100), outline=(0, 0, 0), width=2)
        sh.text((x0 + 10, fy + 6), label, "sans", 17, fill=GREY)
    sh.hw(110, fy + 36, "R. Mills", g.HANDS["B"], rec={"field": "supervisor", "value": "R. Mills"})
    last = max((o.date for o in job.ops if not o.empty), key=lambda s: g.md_to_iso(s))
    sh.hw(670, fy + 40, last, hA, size=38, rec={"field": "date_completed", "value": g.md_to_iso(last)})
    sh.hw(950, fy + 36, g.fmt_h(total), hA, rec={"field": "total_hours", "value": total})
    stamp(sh, 1200, fy + 30, "Q14", rng)
    coc = f"CoC-{job.job_no}"
    sh.hw(1340, fy + 40, coc, g.HANDS["D"], size=32, rec={"field": "coc_no", "value": coc})
    sh.text((L, fy + 118), "Operator: print name, record clock hours to 0.1 h.  Inspector: apply stamp.  "
            "Rejected parts: enter as scrap and note the reason.", "sans", 19, fill=GREY)
    sh.text((L, H - 44), f"Printed {job.released}/2026 14:22 by J. Whitfield (Planning)   |   Page 1 of 1",
            "sans", 18, fill=GREY)
    sh.text((R, H - 44), "Uncontrolled when printed.  Synthetic test data.", "sans", 18, fill=GREY, anchor="ra")
    return sh, summary


# --------------------------------------------------------------------------------------
# Output
# --------------------------------------------------------------------------------------
def terminal(wc):
    return {"Machining": "T-03", "Quality": "T-07", "Finishing": "T-05", "Assembly": "T-09"}.get(WC[wc][3], "T-01")


JOB_DATA_HEADER = [
    # job (repeated on every row of the job)
    "job_no", "customer_id", "customer_name", "priority_customer", "billing_terms", "salesperson", "customer_po",
    "part_no", "rev", "drawing_no", "description", "material_spec", "qty_ordered", "uom", "quote_no",
    "date_opened", "date_released", "due_date", "billing_type", "priority", "status", "planner",
    # operation (repeated on every scan of the operation)
    "op_seq", "op_description", "work_center", "work_center_name", "machine_asset", "est_setup_hours",
    "est_run_hours", "est_hours", "inspection_required", "work_instruction",
    "rate_per_hour_usd", "rate_effective_from", "rate_approved_by",
    # time scan (empty when the operation has no scan)
    "scan_id", "scan_date", "clock_in", "clock_out", "labor_type", "hours", "qty_good", "qty_scrap",
    "employee_no", "operator", "operator_name", "operator_department", "operator_job_title", "inspection_stamp",
    "terminal_id", "source",
]


def write_job_data(path: Path, jobs):
    """One CSV for the whole job data: one row per time scan, job / operation / operator / customer /
    rate columns repeated on each row; an operation with no scan gets one row with empty scan columns."""
    rows, n = [], 0
    for j in jobs:
        c = CUST[j.cust]
        job_cols = [j.job_no, j.cust, c[1], c[2], c[3], c[4], j.po, j.part, j.rev, f"DWG-{j.part}", j.desc,
                    j.material, j.qty, "EA", j.quote, g.md_to_iso(j.released), g.md_to_iso(j.released),
                    g.md_to_iso(j.due), "T&M", j.priority, "In process", "Jenna Whitfield"]
        for o in sorted(j.ops, key=lambda o: o.seq):
            if not o.in_plan:
                continue
            est = o.est if o.est is not None else max(0.5, round(o.scan_hours * 2) / 2)
            setup = round(sum(_dur(*s[1:].split("-")) for s in o.scans if s.startswith("S")), 1)
            setup = min(setup, est) if setup else 0.0
            w = WC[o.wc]
            op_cols = [o.seq, o.title, o.wc, w[1], w[2], f"{setup:.2f}", f"{est - setup:.2f}", f"{est:.2f}",
                       "Y" if o.key in ("cmm", "final") else "N", o.instr,
                       w[4], "2026-10-01", "K. Lindqvist, Finance Controller"]
            scans = o.scans if o.scanned else []
            if not scans:
                rows.append(job_cols + op_cols + [""] * 16)
            for k, s in enumerate(scans):
                n += 1
                kind = "Setup" if s.startswith("S") else "Run"
                a, b = s.lstrip("S").split("-")
                last = k == len(scans) - 1
                op = OPER[o.oper]
                rows.append(job_cols + op_cols + [
                    f"TS-{26120400 + n}", g.md_to_iso(o.date), a, b, kind, f"{_dur(a, b):.2f}",
                    o.good if last else 0, o.scrap if last and o.sheet_good is None else 0,
                    op[1], o.oper, f"{op[2]} {op[3]}", op[5], op[4], op[7], terminal(o.wc), "Shop floor terminal"])
    assert all(len(r) == len(JOB_DATA_HEADER) for r in rows)
    g.write_csv(path, JOB_DATA_HEADER, rows)
    return n


EXC_HEADER = ["exception_id", "file", "job_no", "row", "op_seq", "field", "sheet_value", "job_data_value",
              "exception_type", "severity", "expected_resolution", "resolved_value"]


def build_set(out: Path, jobs, prefix, title, rng):
    for old in sorted(out.rglob("*")) if out.exists() else []:  # clear the last run, keep going past locked files
        if old.is_file():
            try:
                old.unlink()
            except PermissionError:
                print(f"  WARNING: could not remove {old.relative_to(HERE)} (open in another program?); delete it by hand")
    exc_rows, scen = [], []
    for job in jobs:
        sh, summary = draw(job, rng)
        fx = dict(angle=round(rng.uniform(-0.5, 0.5), 2), blur=round(rng.uniform(0.45, 0.6), 2),
                  noise=0.04, speckle=rng.randint(150, 260))
        img, fields = sh.finish(**fx)
        name = f"routing_{job.written_no}.jpg"
        g.save_img(img, out / "routing_sheets" / name)

        rows = sheet_rows(job)
        excs = []
        for e in job.exceptions:
            row = None
            if e["op"] is not None:
                idx = [i for i, (o, rep) in enumerate(rows) if o.seq == e["op"] and rep == e["dup"]]
                row = idx[0] + 1
            excs.append({"exception_id": f"{prefix}-{len(exc_rows) + len(excs) + 1:03d}", "file": name,
                         "job_no": job.written_no, "row": row, "op_seq": e["op"], "field": e["field"],
                         "sheet_value": e["sheet_value"], "job_data_value": e["job_value"],
                         "exception_type": e["code"], "severity": e["severity"] or SEVERITY[e["code"]],
                         "expected_resolution": e["resolution"], "resolved_value": e["resolved"]})
        exc_rows += excs
        hands = sorted({OPER[o.oper][8] for o in job.ops if not o.empty} | {"A", "B", "D"})
        g.write_json(out / "ground_truth" / f"routing_{job.written_no}.json", {
            "file": f"routing_sheets/{name}", "document_type": "routing_sheet", "image_size": [W, H],
            "job_no_on_sheet": job.written_no, "job_no_in_job_data": job.job_no,
            "job_exists_in_job_data": job.sheet_no is None, "customer_id": job.cust, "scenario": job.scenario,
            "scan_effects": fx, "writers_on_page": {h: g.HANDS[h].label for h in hands},
            "rows": summary, "expected_exceptions": excs, "fields": fields})
        codes = ", ".join(dict.fromkeys(e["exception_type"] for e in excs)) or "none"
        scen.append([f"`{name}`", job.job_no, job.scenario, codes])

    g.write_csv(out / "expected" / "expected_exceptions.csv", EXC_HEADER,
                [[e[k] if e[k] is not None else "" for k in EXC_HEADER] for e in exc_rows])
    n_scans = write_job_data(out / "job_data" / "job_data.csv", jobs)
    lines = [f"# {title}", "", "Generated by `generate_poc1_sets.py`. Do not edit by hand.", "",
             "| File | Job in job data | What it tests | Expected exception codes |", "|---|---|---|---|"]
    lines += [f"| {a} | {b} | {c} | {d} |" for a, b, c, d in scen]
    (out / "SCENARIOS.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return len(jobs), n_scans, len(exc_rows)


def main():
    rng = random.Random(SEED)
    for folder, jobs, prefix, title in [
        ("poc1_set1_correct", SET1, "C", "POC 1 - Set 1: correct jobs (expect no exceptions)"),
        ("poc1_set2_errors", SET2, "E", "POC 1 - Set 2: error cases"),
    ]:
        n, s, e = build_set(HERE / folder, jobs, prefix, title, rng)
        print(f"{folder}: {n} routing sheets, {s} time scans, {e} expected exceptions")


if __name__ == "__main__":
    main()
