#!/usr/bin/env python3
"""
Synthetic test data for POC 2 (Pilot B): handwritten customer purchase orders vs the sales order CSV.

Writes ./poc2_po_matching (fixed seed: re-running gives the same files and answer keys):

    purchase_orders/PO-*.jpg      handwritten POs (baseline = the client's sample, then one scenario each)
    holdout/purchase_orders/      3 POs in handwriting styles used nowhere else
    sales_data/sales_orders.csv   every quote the POs reference (+ quotes no PO uses)
    sales_data/sales_orders_baseline.csv   the client's sample, byte for byte
    po_lines.csv                  what the reader should extract (client columns + file, set)
    ground_truth/<PO>.json        true values, how each was written, writer, flags, polygon
    expected/expected_matches.csv, expected_exceptions.csv, expected_orders.csv
    intake_edge_cases/, manifest.csv, SCENARIOS.md

The expected results come from a small reference matcher below and are asserted against the codes each
scenario declares by hand, so a mistake in the data fails generation instead of silently skewing the keys.

    python generate_poc2.py
"""
from __future__ import annotations

import argparse
import random
import shutil
import sys
from collections import OrderedDict
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import generate as g  # noqa: E402  (handwriting, scanner effects, CSV helpers shared with POC 1)

SEED = 20261217
OUT_DEFAULT = HERE / "poc2_po_matching"

g.FONT_CANDIDATES.update({
    "gabriola": ["Gabriola.ttf"],
    "script_bold": ["segoescb.ttf", "segoesc.ttf"],
    "comic_italic": ["comici.ttf", "comic.ttf"],
})
HANDS = dict(g.HANDS)
HOLDOUT_HANDS = {
    "E": g.Hand("E", "Gabriola calligraphic style, blue-black fountain pen", "gabriola", (30, 35, 90), 50, -7, 3.0, 0, 1.5),
    "F": g.Hand("F", "Segoe Script bold style, red ballpoint, strong right lean", "script_bold", (165, 30, 35), 34, -12, 3.0, 0),
    "G": g.Hand("G", "Comic italic style, purple felt-tip, upright and cramped", "comic_italic", (95, 40, 120), 36, 4, 3.5, 0, -1.0),
}
HANDS.update(HOLDOUT_HANDS)

# --------------------------------------------------------------------------------------
# Catalogue, customers, severities
# --------------------------------------------------------------------------------------
PARTS = {"PN-44": 1250, "PN-18": 740, "PN-71": 1480, "PN-27": 310, "PN-28": 310, "PN-29": 310, "PN-52": 95.5,
         "PN-63": 2100, "PN-90": 58, "PN-36": 870, "PN-08": 420, "PN-15": 1190}
CUSTOMERS = ["Meridian Jet Services", "Halcyon Aviation", "Aurelia Private Air", "Nordic Cabin Systems"]

SEVERITY = {
    "QUOTE_NOT_FOUND": "ERROR", "QUOTE_NOT_REFERENCED": "ERROR", "DUPLICATE_PO": "ERROR",
    "QTY_CHANGED": "ERROR", "PRICE_CHANGED": "ERROR", "PART_NOT_ON_ORDER": "ERROR", "PART_NO_NEAR_MATCH": "ERROR",
    "DATE_CHANGED": "WARN", "TERMS_CHANGED": "WARN", "SO_LINE_NOT_ORDERED": "WARN",
    "AMBIGUOUS_CHARACTER": "WARN", "CORRECTION_ON_PO": "WARN", "DITTO_MARK": "WARN",
    "SPLIT": "INFO", "REORDERED": "INFO", "VALUE_NORMALIZED": "INFO",
}
RANK = {"INFO": 0, "WARN": 1, "ERROR": 2}
# What the answer key's reviewer decides, per code (scenarios can override one with res=).
DEFAULT_RES = {
    "QTY_CHANGED": "use_po", "PRICE_CHANGED": "keep_order", "DATE_CHANGED": "use_po", "TERMS_CHANGED": "keep_order",
    "PART_NOT_ON_ORDER": "reject_line", "PART_NO_NEAR_MATCH": "enter", "SO_LINE_NOT_ORDERED": "keep_order",
    "QUOTE_NOT_FOUND": "hold", "QUOTE_NOT_REFERENCED": "enter", "DUPLICATE_PO": "hold",
    "AMBIGUOUS_CHARACTER": "accept_sheet", "CORRECTION_ON_PO": "accept_sheet", "DITTO_MARK": "accept_sheet",
}
LINE_FLAG_CODES = {"SPLIT", "REORDERED"}


def iso(m: int, d: int) -> str:
    return date(2026 if m >= 11 else 2027, m, d).isoformat()


def num(v) -> str:               # CSV form: 1250 / 95.5
    return str(int(v)) if float(v).is_integer() else f"{v:g}"


def wnum(v) -> str:              # handwritten form: 1250 / 95.50
    return str(int(v)) if float(v).is_integer() else f"{v:.2f}"


def wdate(iso_s: str, style: str = "mdy") -> str:
    d = date.fromisoformat(iso_s)
    return f"{d.month}/{d.day}/{d.year % 100}" if style == "mdy" else f"{d.month}/{d.day}"


# --------------------------------------------------------------------------------------
# Scenario model
# --------------------------------------------------------------------------------------
@dataclass
class L:
    """One PO line. price/date default to the order line for the same part (or the catalogue)."""
    part: str
    qty: int
    price: float | None = None
    date: str | None = None
    w: dict = field(default_factory=dict)        # field -> text as written (when different from canonical)
    flags: dict = field(default_factory=dict)    # field -> flags on the value
    strike: dict = field(default_factory=dict)   # field -> struck-out text written first
    hand: str | None = None
    near_of: str | None = None                   # intended part when the PO part number is a transposition


@dataclass
class PO:
    po: str
    quote: str | None            # as written on the PO (None = left blank)
    terms: str
    po_date: str
    lines: list
    so: list | None              # [(part, qty, price, date)] for the quote this PO is meant for
    so_terms: str = "Net 30"
    so_quote: str | None = None  # quote id the order lines belong to (default: quote)
    hand: str = "A"
    scenario: str = ""
    expect: tuple = ()           # exception codes the scenario must produce (asserted)
    res: dict = field(default_factory=dict)      # code -> resolution override
    scan: dict = field(default_factory=dict)
    cust: int = 0
    file: str | None = None
    dup_of: str | None = None
    note: str = ""               # approver note written by a second hand
    w_po: str | None = None
    w_quote: str | None = None
    holdout: bool = False
    baseline: bool = False


def P(po, quote, lines, so, **kw):
    n = int(po)
    kw.setdefault("terms", "Net 30")
    kw.setdefault("po_date", iso(12, 8 + n % 7))
    return PO(po=f"PO-{po}", quote=quote, lines=lines, so=so, **kw)


def build_scenarios() -> list[PO]:
    S = []
    # ---- baseline: the client's sample, verbatim
    S += [
        P("9001", "QT-2001", [L("PN-44", 10, 1250, iso(12, 22)), L("PN-18", 8, 740, iso(12, 29)), L("PN-71", 12, 1480, iso(1, 5))],
          [("PN-44", 10, 1250, iso(12, 22)), ("PN-18", 6, 740, iso(12, 27)), ("PN-71", 12, 1480, iso(1, 5))],
          hand="A", baseline=True, po_date="2026-12-10", cust=0,
          scenario="Client sample: line 2 qty 8 vs 6 and date 12/29 vs 12/27; lines 1 and 3 match.",
          expect=("QTY_CHANGED", "DATE_CHANGED")),
        P("9002", "QT-2002", [L("PN-71", 5, 1480, iso(1, 12)), L("PN-44", 6, 1250, iso(1, 8))],
          [("PN-44", 6, 1250, iso(1, 8)), ("PN-71", 5, 1480, iso(1, 12))],
          hand="B", baseline=True, po_date="2026-12-11", cust=1,
          scenario="Client sample: same two lines, opposite order. Matched by part, flagged REORDERED.",
          expect=("REORDERED", "REORDERED")),
        P("9003", "QT-2003", [L("PN-18", 5, 740, iso(1, 15)), L("PN-18", 7, 740, iso(1, 15))],
          [("PN-18", 12, 740, iso(1, 15))],
          hand="C", baseline=True, po_date="2026-12-12", cust=2,
          scenario="Client sample: two PN-18 lines 5 + 7 = the order's 12. A split, not a quantity change.",
          expect=("SPLIT", "SPLIT")),
    ]
    # ---- full set: one scenario each
    S += [
        P("9101", "QT-2101", [L("PN-44", 10), L("PN-18", 6), L("PN-71", 4)],
          [("PN-44", 10, 1250, iso(12, 22)), ("PN-18", 6, 740, iso(12, 27)), ("PN-71", 4, 1480, iso(1, 5))],
          hand="A", scenario="Clean baseline: every line matches the order. Expect zero exceptions.", expect=()),
        P("9102", "QT-2102", [L("PN-27", 25), L("PN-63", 2)],
          [("PN-27", 20, 310, iso(1, 10)), ("PN-63", 2, 2100, iso(1, 12))],
          hand="B", cust=1, scenario="Quantity raised by the customer: 25 vs 20 on PN-27.", expect=("QTY_CHANGED",)),
        P("9103", "QT-2103", [L("PN-44", 8, 1180, w={"price": "1,180.00"}), L("PN-52", 40)],
          [("PN-44", 8, 1250, iso(1, 8)), ("PN-52", 40, 95.5, iso(1, 8))],
          hand="C", cust=2, scenario="Unit price lower than ordered (1,180.00 vs 1250), written with a thousands separator.",
          expect=("PRICE_CHANGED", "VALUE_NORMALIZED"), res={"PRICE_CHANGED": "keep_order"}),
        P("9104", "QT-2104", [L("PN-08", 15, date=iso(12, 29), w={"date": "12/29"}), L("PN-15", 3), L("PN-36", 6, date=iso(2, 2))],
          [("PN-08", 15, 420, iso(1, 5)), ("PN-15", 3, 1190, iso(1, 12)), ("PN-36", 6, 870, iso(1, 19))],
          hand="D", cust=3, scenario="Requested dates moved: one earlier (written without a year), one later; third line matches.",
          expect=("DATE_CHANGED", "DATE_CHANGED", "VALUE_NORMALIZED")),
        P("9105", "QT-2105", [L("PN-71", 3), L("PN-90", 100)],
          [("PN-71", 3, 1480, iso(1, 15)), ("PN-90", 100, 58, iso(1, 15))],
          terms="Net 45", hand="A", scenario="Payment terms Net 45 on the PO vs Net 30 on the order; lines match.",
          expect=("TERMS_CHANGED",)),
        P("9106", "QT-2106", [L("PN-63", 1), L("PN-71", 4), L("PN-18", 4), L("PN-44", 4)],
          [("PN-44", 4, 1250, iso(1, 20)), ("PN-18", 4, 740, iso(1, 20)), ("PN-71", 4, 1480, iso(1, 20)), ("PN-63", 1, 2100, iso(1, 20))],
          hand="B", cust=1, scenario="All four lines listed in the reverse order of the sales order.",
          expect=("REORDERED",) * 4),
        P("9107", "QT-2107", [L("PN-18", 5), L("PN-44", 3), L("PN-18", 7)],
          [("PN-18", 12, 740, iso(1, 15)), ("PN-44", 3, 1250, iso(1, 22))],
          hand="C", cust=2, scenario="Two-way split with another part between the halves: 5 + 7 = 12.",
          expect=("SPLIT", "SPLIT")),
        P("9108", "QT-2108", [L("PN-90", 100), L("PN-90", 100), L("PN-90", 100)],
          [("PN-90", 300, 58, iso(1, 26))],
          hand="D", cust=3, scenario="Three-way split: 100 + 100 + 100 = 300.", expect=("SPLIT", "SPLIT", "SPLIT")),
        P("9109", "QT-2109", [L("PN-71", 5), L("PN-71", 6), L("PN-36", 2)],
          [("PN-71", 12, 1480, iso(2, 1)), ("PN-36", 2, 870, iso(2, 1))],
          hand="A", scenario="Split that does not add up: 5 + 6 = 11 vs 12 on the order.",
          expect=("SPLIT", "SPLIT", "QTY_CHANGED")),
        P("9110", "QT-2110", [L("PN-15", 2), L("PN-08", 10), L("PN-90", 24, 58, iso(1, 14))],
          [("PN-15", 2, 1190, iso(1, 14)), ("PN-08", 10, 420, iso(1, 14))],
          hand="B", cust=1, scenario="A line for PN-90, which is not on the order at all.", expect=("PART_NOT_ON_ORDER",)),
        P("9111", "QT-2111", [L("PN-44", 5), L("PN-71", 2)],
          [("PN-44", 5, 1250, iso(1, 18)), ("PN-18", 5, 740, iso(1, 18)), ("PN-71", 2, 1480, iso(1, 18))],
          hand="C", cust=2, scenario="The order has a PN-18 line that the PO does not mention.", expect=("SO_LINE_NOT_ORDERED",)),
        P("9112", "QT-2999", [L("PN-27", 10, 310, iso(1, 20))], None, so_quote=None,
          hand="D", cust=3, scenario="Quote number QT-2999 does not exist in the sales orders. Nothing can be matched.",
          expect=("QUOTE_NOT_FOUND",)),
        P("9113", None, [L("PN-63", 2), L("PN-15", 1)],
          [("PN-63", 2, 2100, iso(2, 5)), ("PN-15", 1, 1190, iso(2, 5))], so_quote="QT-2113",
          hand="A", scenario="No quote number on the PO. The only order with exactly these parts is QT-2113: suggest it.",
          expect=("QUOTE_NOT_REFERENCED",)),
        P("9115", "QT-2115", [L("PN-18", 10, w={"qty": "1O"}, flags={"qty": ["ambiguous"]}),
                              L("PN-44", 8, w={"price": "125O"}, flags={"price": ["ambiguous"]}),
                              L("PN-71", 5, w={"part": "PN-7l"}, flags={"part_no": ["ambiguous"]})],
          [("PN-18", 10, 740, iso(1, 22)), ("PN-44", 8, 1250, iso(1, 22)), ("PN-71", 5, 1480, iso(1, 22))],
          hand="A", scenario="Look-alike characters: letter O for zero in a qty and a price, lowercase L for 1 in a part number.",
          expect=("AMBIGUOUS_CHARACTER",) * 3),
        P("9116", "QT-2116", [L("PN-36", 10, strike={"qty": "12"}, flags={"qty": ["struck_through", "correction"]}), L("PN-27", 6)],
          [("PN-36", 10, 870, iso(2, 8)), ("PN-27", 6, 310, iso(2, 8))],
          hand="B", cust=1, scenario="Quantity 12 crossed out and 10 written beside it. The final value matches the order.",
          expect=("CORRECTION_ON_PO",)),
        P("9117", "QT-2117", [L("PN-27", 4), L("PN-28", 6, w={"price": '"'}, flags={"price": ["ditto"]}),
                              L("PN-29", 8, w={"price": '"'}, flags={"price": ["ditto"]})],
          [("PN-27", 4, 310, iso(2, 10)), ("PN-28", 6, 310, iso(2, 10)), ("PN-29", 8, 310, iso(2, 10))],
          hand="C", cust=2, scenario='Ditto marks (") in the unit price column: the value is the one above.',
          expect=("DITTO_MARK", "DITTO_MARK")),
        P("9118", "QT-2118", [L("PN-90", 50), L("PN-63", 1), L("PN-44", 6, 1300), L("PN-18", 12), L("PN-52", 20, date=iso(2, 1))],
          [("PN-44", 6, 1250, iso(1, 25)), ("PN-18", 10, 740, iso(1, 25)), ("PN-63", 1, 2100, iso(1, 25)),
           ("PN-90", 50, 58, iso(1, 25)), ("PN-52", 20, 95.5, iso(1, 25))],
          hand="D", note="ok - JB 12/15", scan=dict(fax=True, angle=-1.6, blur=0.7, speckle=900),
          scenario="Mixed: reordered lines, one qty, one price and one date change, an approver's note in a second hand, faxed copy.",
          expect=("QTY_CHANGED", "PRICE_CHANGED", "DATE_CHANGED") + ("REORDERED",) * 4,
          res={"PRICE_CHANGED": "keep_order", "DATE_CHANGED": "keep_order"}),
        P("9119", "QT-2119", [L("PN-15", 7), L("PN-08", 20)],
          [("PN-15", 7, 1190, iso(2, 12)), ("PN-08", 20, 420, iso(2, 12))],
          hand="C", cust=1, scan=dict(angle=1.9, fax=True, blur=0.8, speckle=1400),
          scenario="Clean match on a poor fax copy: pencil, rotated, speckled. Tests the reader, not the rules.", expect=()),
        P("9120", "QT-2120", [L("PN-44", 2, w={"part": "PN44", "date": "2/12"}), L("PN-71", 1)],
          [("PN-44", 2, 1250, iso(2, 12)), ("PN-71", 1, 1480, iso(2, 12))],
          hand="B", cust=2, w_po="9120", w_quote="QT2120", scan=dict(angle=-1.1, tint=(246, 244, 236), noise=0.07),
          scenario="Written without prefixes: PO 9120, quote QT2120, part PN44, date 2/12 with no year. Same values, normalised.",
          expect=("VALUE_NORMALIZED",) * 4),
        P("9121", "QT-2121", [L("PN-17", 6, 1480, iso(2, 15), near_of="PN-71"), L("PN-18", 4)],
          [("PN-71", 6, 1480, iso(2, 15)), ("PN-18", 4, 740, iso(2, 15))],
          hand="A", cust=3, scenario="PN-17 is not on the order, but PN-71 is: transposed digits, same price.",
          expect=("PART_NO_NEAR_MATCH",)),
        P("9122", "QT-2122", [L("PN-44", 2), L("PN-18", 4), L("PN-71", 1), L("PN-27", 10), L("PN-52", 30), L("PN-63", 1),
                              L("PN-90", 60), L("PN-36", 4), L("PN-08", 5), L("PN-15", 2)],
          [("PN-44", 2, 1250, iso(2, 20)), ("PN-18", 4, 740, iso(2, 20)), ("PN-71", 1, 1480, iso(2, 20)),
           ("PN-27", 10, 310, iso(2, 20)), ("PN-52", 30, 95.5, iso(2, 20)), ("PN-63", 1, 2100, iso(2, 20)),
           ("PN-90", 60, 58, iso(2, 20)), ("PN-36", 3, 870, iso(2, 20)), ("PN-08", 5, 420, iso(2, 20)),
           ("PN-15", 2, 1190, iso(2, 20))],
          hand="A", scenario="A full page of ten lines; one quantity (PN-36) differs deep in the table.", expect=("QTY_CHANGED",)),
    ]
    # duplicate: PO-9101 sent again (different scan, same content)
    dup = P("9101", "QT-2101", [L("PN-44", 10), L("PN-18", 6), L("PN-71", 4)],
            [("PN-44", 10, 1250, iso(12, 22)), ("PN-18", 6, 740, iso(12, 27)), ("PN-71", 4, 1480, iso(1, 5))],
            hand="B", file="PO-9101_resend", dup_of="PO-9101", so_quote="QT-2101",
            scenario="PO-9101 sent a second time (different scan). Expect DUPLICATE_PO and nothing matched.",
            expect=("DUPLICATE_PO",), scan=dict(angle=0.9, blur=0.7))
    S.append(dup)
    # ---- holdout: handwriting styles used nowhere else
    S += [
        P("9201", "QT-2201", [L("PN-44", 3), L("PN-18", 9)],
          [("PN-44", 3, 1250, iso(2, 22)), ("PN-18", 9, 740, iso(2, 22))],
          hand="E", holdout=True, scenario="Held-out hand (fountain pen, calligraphic). Clean match.", expect=()),
        P("9202", "QT-2202", [L("PN-71", 5), L("PN-63", 2, 2000)],
          [("PN-71", 4, 1480, iso(2, 24)), ("PN-63", 2, 2100, iso(2, 24))],
          hand="F", holdout=True, scenario="Held-out hand (bold script, red). Qty 5 vs 4 and price 2000 vs 2100.",
          expect=("QTY_CHANGED", "PRICE_CHANGED")),
        P("9203", "QT-2203", [L("PN-52", 15), L("PN-52", 25)],
          [("PN-52", 40, 95.5, iso(2, 26))],
          hand="G", holdout=True, scenario="Held-out hand (italic, purple). Split 15 + 25 = 40.", expect=("SPLIT", "SPLIT")),
    ]
    for s in S:
        s.file = s.file or f"{s.po}"
    return S


# Quotes no PO references (noise in the sales order file).
EXTRA_QUOTES = {
    "QT-2301": ([("PN-44", 20, 1250, iso(3, 2)), ("PN-71", 10, 1480, iso(3, 9))], "Net 30"),
    "QT-2302": ([("PN-52", 100, 95.5, iso(3, 12))], "Net 60"),
}
SO_HEADER = ["quote_id", "line_no", "part_no", "qty", "unit_price", "requested_date", "terms"]


# --------------------------------------------------------------------------------------
# Reference matcher: the expected result of every PO line, derived from the data
# --------------------------------------------------------------------------------------
@dataclass
class Res:
    po: PO
    quote: str | None                  # quote the lines are compared with (after the reviewer's resolution)
    lines: list                        # per PO line: dict(po_line, so_line, results, flags, ...)
    exceptions: list                   # dicts
    order: list                        # expected_orders rows
    status: str


def so_lines_for(sc: PO, quote: str):
    return [dict(n=i, part=p, qty=q, price=pr, date=d) for i, (p, q, pr, d) in enumerate(sc.so, 1)]


def line_values(sc: PO, ln: L, so: list):
    """Canonical (part, qty, price, date) of a PO line after defaults."""
    by_part = {s["part"]: s for s in so}
    part = ln.near_of and ln.part or ln.part
    s = by_part.get(ln.part) or (by_part.get(ln.near_of) if ln.near_of else None)
    price = ln.price if ln.price is not None else (s["price"] if s else PARTS.get(ln.part, 0))
    dt = ln.date or (s["date"] if s else (so[0]["date"] if so else iso(1, 15)))
    return part, ln.qty, price, dt


def reference_match(sc: PO, seen_pos: dict) -> Res:
    exc, lines = [], []
    f = f"{sc.file}.jpg"

    def add(code, row, so_line, fld, po_v, so_v, res=None, resolved=""):
        r = res or sc.res.get(code) or DEFAULT_RES.get(code, "")
        if code in ("QUOTE_NOT_FOUND", "DUPLICATE_PO"):
            resolved = ""
        exc.append(dict(file=f, po=sc.po, row=row, so_line=so_line, field=fld, po_value=po_v, so_value=so_v,
                        code=code, severity=SEVERITY[code], resolution=r if SEVERITY[code] != "INFO" else "", resolved=resolved))

    if sc.dup_of:
        add("DUPLICATE_PO", "", "", "po_no", sc.po, f"already on file: {seen_pos[sc.po]}")
        for i, ln in enumerate(sc.lines, 1):
            lines.append(dict(po_line=i, so_line="", part=ln.part, results=["NOT_MATCHED"], flags=[]))
        return Res(sc, None, lines, exc, [], "BLOCKED")

    if sc.quote and sc.so is None:
        add("QUOTE_NOT_FOUND", "", "", "quote_no", sc.quote, "")
        for i, ln in enumerate(sc.lines, 1):
            lines.append(dict(po_line=i, so_line="", part=ln.part, results=["NOT_MATCHED"], flags=[]))
        return Res(sc, None, lines, exc, [], "BLOCKED")

    quote = sc.quote or sc.so_quote
    if not sc.quote:
        add("QUOTE_NOT_REFERENCED", "", "", "quote_no", "", quote, resolved=quote)
    so = so_lines_for(sc, quote)
    by_part = {s["part"]: s for s in so}

    # which order line does each PO line belong to
    link = []
    used_by_near = set()
    for ln in sc.lines:
        s = by_part.get(ln.part)
        near = None
        if s is None and ln.near_of and ln.near_of in by_part:
            near = by_part[ln.near_of]
            used_by_near.add(near["n"])
        link.append((s or near, near is not None))

    groups: OrderedDict[int, list] = OrderedDict()
    for i, (s, _) in enumerate(link, 1):
        if s:
            groups.setdefault(s["n"], []).append(i)

    # REORDERED: order lines in first-appearance order vs ascending order
    seq = list(groups.keys())
    asc = sorted(seq)
    reordered_pos = {n for pos, n in enumerate(seq) if asc[pos] != n}

    for i, ln in enumerate(sc.lines, 1):
        s, is_near = link[i - 1]
        part, qty, price, dt = line_values(sc, ln, so)
        results, flags = [], []
        if s is None:
            results.append("PART_NOT_ON_ORDER")
            add("PART_NOT_ON_ORDER", i, "", "part_no", ln.part, "")
        else:
            if is_near:
                results.append("PART_NO_NEAR_MATCH")
                add("PART_NO_NEAR_MATCH", i, s["n"], "part_no", ln.part, s["part"], resolved=s["part"])
            grp = groups[s["n"]]
            if len(grp) > 1:
                flags.append("SPLIT")
                add("SPLIT", i, s["n"], "qty", str(qty), str(s["qty"]))
            tot = sum(sc.lines[j - 1].qty for j in grp)
            if i == grp[0] and tot != s["qty"]:
                results.append("QTY_CHANGED")
                po_v = f"{tot} ({'+'.join(str(sc.lines[j - 1].qty) for j in grp)})" if len(grp) > 1 else str(tot)
                add("QTY_CHANGED", i, s["n"], "qty", po_v, str(s["qty"]), resolved=str(tot))
            if price != s["price"]:
                results.append("PRICE_CHANGED")
                add("PRICE_CHANGED", i, s["n"], "unit_price", wnum(price), wnum(s["price"]), resolved=wnum(price))
            if dt != s["date"]:
                results.append("DATE_CHANGED")
                add("DATE_CHANGED", i, s["n"], "requested_date", dt, s["date"], resolved=dt)
            if s["n"] in reordered_pos:
                flags.append("REORDERED")
                add("REORDERED", i, s["n"], "line_no", str(i), str(s["n"]))
        # reading-level findings declared on the value
        for fld, fl in ln.flags.items():
            written = ln.w.get({"part_no": "part"}.get(fld, fld), "")
            true = {"part_no": ln.part, "qty": str(ln.qty), "price": wnum(price), "unit_price": wnum(price)}.get(fld, "")
            col = "unit_price" if fld == "price" else fld
            if "ambiguous" in fl:
                add("AMBIGUOUS_CHARACTER", i, s["n"] if s else "", col, written, true, resolved=true)
            if "struck_through" in fl:
                add("CORRECTION_ON_PO", i, s["n"] if s else "", col, f"{ln.strike[fld]} -> {true}", true, resolved=true)
            if "ditto" in fl:
                add("DITTO_MARK", i, s["n"] if s else "", col, written, true, resolved=true)
        # format changes only (no value change)
        norm = [k for k in ln.w if k in ("price", "date", "part") and not ln.flags.get({"part": "part_no"}.get(k, k))]
        for k in norm:
            if k == "part" and "l" in ln.w[k]:
                continue
            col = {"price": "unit_price", "date": "requested_date", "part": "part_no"}[k]
            canon = {"price": wnum(price), "date": dt, "part": ln.part}[k]
            add("VALUE_NORMALIZED", i, s["n"] if s else "", col, ln.w[k], canon)
        lines.append(dict(po_line=i, so_line=s["n"] if s else "", part=ln.part, results=results, flags=flags,
                          qty=qty, price=price, date=dt, so=s))

    # header findings
    if sc.terms != sc.so_terms:
        add("TERMS_CHANGED", "", "", "terms", sc.terms, sc.so_terms, resolved=sc.terms)
    for s in so:
        if s["n"] not in groups and s["n"] not in used_by_near:
            add("SO_LINE_NOT_ORDERED", "", s["n"], "part_no", "", s["part"])
    if sc.w_po and sc.w_po != sc.po:
        add("VALUE_NORMALIZED", "", "", "po_no", sc.w_po, sc.po)
    if sc.w_quote and sc.w_quote != sc.quote:
        add("VALUE_NORMALIZED", "", "", "quote_no", sc.w_quote, sc.quote)
    return build_order(sc, quote, so, groups, lines, exc)


def build_order(sc: PO, quote, so, groups, lines, exc) -> Res:
    def decided(code, row_or_sol, key="row"):
        for e in exc:
            if e["code"] == code and e[key] == row_or_sol:
                return e["resolution"]
        return None

    rows, hold = [], False
    for s in so:
        grp = groups.get(s["n"], [])
        if not grp:
            keep = decided("SO_LINE_NOT_ORDERED", s["n"], "so_line")
            rows.append(dict(sol=s, po_qty="", po_price="", po_date="", qty=s["qty"], price=s["price"], date=s["date"],
                             terms=sc.so_terms, src="", status="READY"))
            continue
        first = grp[0]
        tot = sum(sc.lines[j - 1].qty for j in grp)
        qty, price, dt, terms = s["qty"], s["price"], s["date"], sc.so_terms
        _, _, p_price, p_date = line_values(sc, sc.lines[first - 1], so)
        if tot != s["qty"] and decided("QTY_CHANGED", first) == "use_po":
            qty = tot
        if p_price != s["price"] and decided("PRICE_CHANGED", first) == "use_po":
            price = p_price
        if p_date != s["date"] and decided("DATE_CHANGED", first) == "use_po":
            dt = p_date
        if sc.terms != sc.so_terms and decided("TERMS_CHANGED", "") == "use_po":
            terms = sc.terms
        rows.append(dict(sol=s, po_qty=tot, po_price=p_price, po_date=p_date, qty=qty, price=price, date=dt, terms=terms,
                         src="+".join(f"{sc.po}#{j}" for j in grp), status="READY"))
    return Res(sc, quote, lines, exc, rows, "READY")


# --------------------------------------------------------------------------------------
# Drawing the handwritten PO form
# --------------------------------------------------------------------------------------
W, H = 1700, 2200
GREY = (90, 90, 90)
COLS = [("LINE", 80, 200), ("PART NO.", 200, 610), ("QTY", 610, 830), ("UNIT PRICE", 830, 1170), ("REQUESTED DATE", 1170, 1620)]
CX = {n: (a, b) for n, a, b in COLS}
TOP, HEAD_H, ROW_H, ROWS = 470, 64, 118, 10


def draw_po(sc: PO, res: Res, rng: random.Random):
    sh = g.Sheet((W, H), rng)
    d = sh.d
    hand = HANDS[sc.hand]
    size = round(hand.size * 0.9) if sc.hand == "E" else None
    cust = CUSTOMERS[sc.cust % len(CUSTOMERS)]
    sh.text((80, 60), cust.upper(), "sans_bold", 46)
    sh.text((80, 124), "PURCHASE ORDER", "sans_bold", 62)
    sh.text((W - 80, 70), "Form PO-1  Rev B", "sans", 24, anchor="ra", fill=GREY)
    sh.text((W - 80, 112), "Please quote the PO number on all paperwork", "sans", 22, anchor="ra", fill=GREY)
    d.line((80, 215, W - 80, 215), fill=(0, 0, 0), width=3)

    boxes = [("PO NO.", 80, 520), ("QUOTE NO.", 520, 980), ("DATE", 980, 1330), ("TERMS", 1330, 1620)]
    for label, x0, x1 in boxes:
        d.rectangle((x0, 250, x1, 380), outline=(0, 0, 0), width=2)
        sh.text((x0 + 10, 256), label, "sans", 20, fill=GREY)
    sh.text((80, 400), "Ship to: Chouffani Air, Receiving Dock 2", "sans", 22, fill=GREY)

    po_txt = sc.w_po or sc.po
    sh.hw(100, 296, po_txt, hand, size=size, rec={"field": "po_no", "value": sc.po})
    if sc.quote is not None:
        sh.hw(540, 296, sc.w_quote or sc.quote, hand, size=size, rec={"field": "quote_no", "value": sc.quote})
    sh.hw(1000, 296, wdate(sc.po_date), hand, size=size, rec={"field": "po_date", "value": sc.po_date})
    sh.hw(1350, 296, sc.terms, hand, size=size, rec={"field": "terms", "value": sc.terms})

    bottom = TOP + HEAD_H + ROW_H * ROWS
    d.rectangle((80, TOP, 1620, TOP + HEAD_H), fill=(226, 226, 226))
    d.rectangle((80, TOP, 1620, bottom), outline=(0, 0, 0), width=2)
    for name, x0, x1 in COLS:
        sh.text((x0 + 10, TOP + 20), name, "sans_bold", 22)
        if x0 > 80:
            d.line((x0, TOP, x0, bottom), fill=(0, 0, 0), width=2)
    for i in range(1, ROWS + 1):
        y = TOP + HEAD_H + i * ROW_H
        d.line((80, y, 1620, y), fill=(60, 60, 60), width=1)
    d.line((80, TOP + HEAD_H, 1620, TOP + HEAD_H), fill=(0, 0, 0), width=2)

    all_so = so_lines_for(sc, res.quote or "") if sc.so else []
    for i, ln in enumerate(sc.lines, 1):
        ry = TOP + HEAD_H + (i - 1) * ROW_H
        h = HANDS[ln.hand] if ln.hand else hand
        part, qty, price, dt = line_values(sc, ln, all_so)
        base = {"row": i}

        def cell(col, text, fld, value, flags=None, strike_old=None, sz=None):
            x0, _ = CX[col]
            x = x0 + 16 + rng.uniform(0, 14)
            y = ry + 26 + rng.uniform(-4, 6)
            rec = dict(base, field=fld, value=value)
            if flags:
                rec["flags"] = list(flags)
            s_ = sz or size
            if strike_old:
                old = sh.hw(x, y, strike_old, h, size=s_, rec=dict(base, field=fld + "_struck", value=float(strike_old)
                            if strike_old.isdigit() else strike_old, flags=["struck_through"]))
                sh.strike(old, h.color)
                return sh.hw(old[2] + 18, y - 4, text, h, size=s_, rec=rec)
            return sh.hw(x, y, text, h, size=s_, rec=rec)

        cell("LINE", str(i), "line_no", i, sz=round((size or h.size) * 0.85))
        cell("PART NO.", ln.w.get("part", ln.part), "part_no", ln.part, ln.flags.get("part_no"))
        cell("QTY", ln.w.get("qty", str(ln.qty)), "qty", ln.qty, ln.flags.get("qty"), ln.strike.get("qty"))
        cell("UNIT PRICE", ln.w.get("price", wnum(price)), "unit_price", price, ln.flags.get("price"))
        cell("REQUESTED DATE", ln.w.get("date", wdate(dt)), "requested_date", dt, ln.flags.get("date"))

    fy = bottom + 30
    d.rectangle((80, fy, 1000, fy + 130), outline=(0, 0, 0), width=2)
    sh.text((90, fy + 6), "NOTES / APPROVED BY", "sans", 20, fill=GREY)
    d.rectangle((1020, fy, 1620, fy + 130), outline=(0, 0, 0), width=2)
    sh.text((1030, fy + 6), "AUTHORISED SIGNATURE", "sans", 20, fill=GREY)
    if sc.note:
        sh.hw(100, fy + 48, sc.note, HANDS["A"], rec={"field": "approver_note", "value": sc.note})
    sh.text((80, H - 40), "Synthetic test data - every company, person, part and price is fictional.", "sans", 18, fill=GREY)
    return sh


# --------------------------------------------------------------------------------------
# Build
# --------------------------------------------------------------------------------------
PO_LINES_HEADER = ["po_id", "quote_id", "line_no", "part_no", "qty", "unit_price", "requested_date", "terms", "file", "set"]
EXC_HEADER = ["exception_id", "file", "po_id", "po_line", "so_line", "field", "po_value", "so_value", "exception_type",
              "severity", "expected_resolution", "resolved_value", "set"]
MATCH_HEADER = ["file", "po_id", "quote_id", "po_line", "so_line", "part_no", "po_qty", "so_qty", "po_price", "so_price",
                "po_date", "so_date", "results", "flags", "severity", "set"]
ORDER_HEADER = ["set", "quote_id", "so_line", "part_no", "so_qty", "po_qty", "order_qty", "so_price", "po_price", "order_price",
                "so_date", "po_date", "order_date", "terms", "source_po_lines", "line_status", "order_status", "line_total", "order_total"]


def set_of(sc: PO) -> str:
    return "holdout" if sc.holdout else ("baseline" if sc.baseline else "full")


def build(out: Path):
    rng = random.Random(SEED)
    scenarios = build_scenarios()

    # sales orders: every quote in one CSV
    so_rows, seen_quotes = [], {}
    for sc in scenarios:
        q = sc.so_quote or sc.quote
        if sc.so is None or q in seen_quotes:
            continue
        seen_quotes[q] = sc
        for n, (p, qty, pr, dt) in enumerate(sc.so, 1):
            so_rows.append([q, n, p, num(qty), num(pr), dt, sc.so_terms])
    for q, (lines, terms) in EXTRA_QUOTES.items():
        for n, (p, qty, pr, dt) in enumerate(lines, 1):
            so_rows.append([q, n, p, num(qty), num(pr), dt, terms])
    so_rows.sort(key=lambda r: (r[0], r[1]))

    # reference results (+ authoring self-check)
    seen_pos: dict[str, str] = {}
    results = []
    for sc in scenarios:
        sc.so_quote = sc.so_quote or sc.quote
        if sc.dup_of:
            seen_pos[sc.po] = f"{sc.dup_of}.jpg"
        res = reference_match(sc, seen_pos)
        seen_pos.setdefault(sc.po, f"{sc.file}.jpg")
        got = sorted(e["code"] for e in res.exceptions)
        want = sorted(sc.expect)   # one entry per exception row (SPLIT / REORDERED / VALUE_NORMALIZED are per line)
        if got != want:
            raise SystemExit(f"{sc.po} ({sc.file}): expected codes {want} but the reference matcher produced {got}")
        results.append(res)

    if out.exists():
        shutil.rmtree(out)
    docs = out / "purchase_orders"
    hold_docs = out / "holdout" / "purchase_orders"
    gt_dir = out / "ground_truth"
    manifest, scen_rows, po_lines, matches, exceptions, orders = [], [], [], [], [], []

    for sc, res in zip(scenarios, results):
        sh = draw_po(sc, res, rng)
        scan = dict(angle=rng.uniform(-0.8, 0.8), blur=0.6, noise=0.05, speckle=350)
        scan.update(sc.scan)
        img, fields = sh.finish(**scan)
        fname = f"{sc.file}.jpg"
        target = (hold_docs if sc.holdout else docs) / fname
        g.save_img(img, target)
        rel = ("holdout/" if sc.holdout else "") + f"purchase_orders/{fname}"
        sset = set_of(sc)
        all_so = so_lines_for(sc, res.quote or "") if sc.so else []

        for i, ln in enumerate(sc.lines, 1):
            part, qty, price, dt = line_values(sc, ln, all_so)
            po_lines.append([sc.po, sc.quote or "", i, ln.part, qty, num(price), dt, sc.terms, fname, sset])
        for lr in res.lines:
            s = lr.get("so")
            sev = max([SEVERITY.get(c, "INFO") for c in lr["results"] if c in SEVERITY] or ["INFO"], key=RANK.get)
            sev = max([sev] + [SEVERITY[f] for f in lr["flags"]], key=RANK.get)
            if "NOT_MATCHED" in lr["results"]:
                sev = "ERROR"
            matches.append([fname, sc.po, res.quote or "", lr["po_line"], lr["so_line"], lr["part"],
                            lr.get("qty", ""), s["qty"] if s else "", num(lr["price"]) if "price" in lr else "",
                            num(s["price"]) if s else "", lr.get("date", ""), s["date"] if s else "",
                            ";".join(lr["results"]) or "MATCH", ";".join(lr["flags"]), sev, sset])
        for e in res.exceptions:
            exceptions.append([f"B-{len(exceptions) + 1:03d}", e["file"], e["po"], e["row"], e["so_line"], e["field"],
                               e["po_value"], e["so_value"], e["code"], e["severity"], e["resolution"], e["resolved"], sset])
        tot = sum(r["qty"] * r["price"] for r in res.order)
        for r in res.order:
            s = r["sol"]
            orders.append([sset, res.quote, s["n"], s["part"], s["qty"], r["po_qty"], r["qty"], num(s["price"]),
                           num(r["po_price"]) if r["po_price"] != "" else "", num(r["price"]), s["date"], r["po_date"], r["date"],
                           r["terms"], r["src"], r["status"], "READY", f"{r['qty'] * r['price']:.2f}", f"{tot:.2f}"])

        gt = {
            "file": rel, "document_type": "purchase_order", "set": sset, "image_size": list(img.size),
            "po_id": sc.po, "quote_on_po": sc.quote, "quote_compared_with": res.quote,
            "quote_exists_in_sales_orders": bool(sc.so) and sc.so_quote in seen_quotes,
            "customer": CUSTOMERS[sc.cust % len(CUSTOMERS)], "scenario": sc.scenario,
            "scan_effects": {k: round(v, 2) if isinstance(v, float) else v for k, v in scan.items()},
            "writers_on_page": {w: HANDS[w].label for w in sorted({f["writer"] for f in fields if "writer" in f})},
            "header": {"po_no": sc.po, "quote_no": sc.quote, "po_date": sc.po_date, "terms": sc.terms},
            "lines": [dict(po_line=lr["po_line"], so_line=lr["so_line"], part_no=lr["part"], results=lr["results"],
                           flags=lr["flags"]) for lr in res.lines],
            "expected_exceptions": [dict(zip(EXC_HEADER, row)) for row in exceptions if row[1] == fname],
            "fields": fields,
        }
        g.write_json(gt_dir / f"{sc.file}.json", gt)
        manifest.append([rel, target.stat().st_size, g.sha256(target), "ACCEPT", sc.scenario])
        codes = ", ".join(sorted({e["code"] for e in res.exceptions})) or "none"
        scen_rows.append((fname, sc.po, f"[{sset}] {sc.scenario}", codes))

    # CSVs
    g.write_csv(out / "sales_data" / "sales_orders.csv", SO_HEADER, so_rows)
    g.write_csv(out / "sales_data" / "sales_orders_baseline.csv", SO_HEADER, [r for r in so_rows if r[0] in ("QT-2001", "QT-2002", "QT-2003")])
    g.write_csv(out / "po_lines.csv", PO_LINES_HEADER, po_lines)
    exp = out / "expected"
    g.write_csv(exp / "expected_matches.csv", MATCH_HEADER, matches)
    g.write_csv(exp / "expected_exceptions.csv", EXC_HEADER, exceptions)
    g.write_csv(exp / "expected_orders.csv", ORDER_HEADER, orders)

    # intake edge cases
    edge = out / "intake_edge_cases"
    edge.mkdir(parents=True, exist_ok=True)
    (edge / "scan_0117.tiff").write_bytes(b"")
    shutil.copyfile(docs / "PO-9101.jpg", edge / "PO-9101 (1).jpg")
    src = (docs / "PO-9105.jpg").read_bytes()
    (edge / "PO-9105_truncated.jpg").write_bytes(src[: len(src) * 2 // 5])
    (edge / "PO-9107_notes.jpg").write_text("This is a text file renamed to .jpg\n", encoding="utf-8")
    edge_rows = [
        ["intake_edge_cases/scan_0117.tiff", "REJECT", "0-byte file -> 400 'empty file'"],
        ["intake_edge_cases/PO-9101 (1).jpg", "DUPLICATE", "byte-identical to purchase_orders/PO-9101.jpg (same sha256) -> skip as duplicate"],
        ["intake_edge_cases/PO-9105_truncated.jpg", "REJECT_OR_FAIL", "JPEG truncated at 40% -> rejected at upload or 'failed' in the worker"],
        ["intake_edge_cases/PO-9107_notes.jpg", "REJECT", "text file with a .jpg name -> 415 'not a valid image'"],
    ]
    for p, r, why in edge_rows:
        f = out / p
        manifest.append([p, f.stat().st_size, g.sha256(f), r, why])
    g.write_csv(out / "manifest.csv", ["file", "size_bytes", "sha256", "expected_intake", "scenario"], manifest)
    g.write_scenarios(out / "SCENARIOS.md", "POC 2 - PO to sales order matching: purchase-order scenarios",
                      ["File", "PO", "What it tests", "Expected exception codes"], scen_rows,
                      extra=[f"| `{p}` | - | {why} | intake: {r} |" for p, r, why in edge_rows])
    return len(scenarios), len(exceptions), len(so_rows)


TYPED_FACES = {  # writer id -> (font key, label): the typed look of each customer's PO template
    "A": ("sans", "Arial, typed"), "B": ("calibri", "Calibri, typed"), "C": ("mono", "Consolas, typed"),
    "D": ("segoe", "Segoe UI, typed"), "E": ("sans_bold", "Arial Bold, typed"),
    "F": ("mono_bold", "Consolas Bold, typed"), "G": ("segoe_bold", "Segoe UI Bold, typed"),
}


def use_typed() -> None:
    """The client's POs are typed, not handwritten: draw every filled-in value in a printer font."""
    for wid, (key, label) in TYPED_FACES.items():
        HANDS[wid] = g.Hand(wid, label, key, (15, 15, 15), 38 if "mono" not in key else 34, 0, 0, 0)

    def typed(self, x, y, s, hand, rec=None, size=None, opacity=1.0, color=None):
        if s in (None, ""):
            return None
        f = g.font(hand.font, size or hand.size)
        xy = (float(x), float(y))
        self.d.text(xy, s, font=f, fill=color or hand.color)
        self._rec(dict(rec) if rec else None, s, self.d.textbbox(xy, s, font=f), "typed", writer=hand.wid)
        return self.d.textbbox(xy, s, font=f)

    g.Sheet.hw = typed


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", type=Path, default=OUT_DEFAULT)
    ap.add_argument("--fonts-dir", type=Path, action="append", default=[])
    ap.add_argument("--handwritten", action="store_true", help="the old handwritten set (default: typed POs, as the client sends them)")
    args = ap.parse_args()
    g.FONT_DIRS[:0] = args.fonts_dir
    if not args.handwritten:
        use_typed()
    n, e, s = build(args.out)
    print(f"POC 2: {n} purchase orders, {e} expected exceptions, {s} sales order lines -> {args.out}")


if __name__ == "__main__":
    main()
