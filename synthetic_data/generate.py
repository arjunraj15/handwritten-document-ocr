#!/usr/bin/env python3
"""
Synthetic test-data generator for the Chouffani Air Phase 1 pilots.

  POC 1 (Pilot A) - Time-and-material billing reconciliation
      handwritten routing sheets  vs  job data CSV (jobs + time scans)
  POC 2 (Pilot B) - Purchase-order to sales-order matching: see generate_poc2.py

Every company, person, part and number here is fictional. Output is deterministic
(fixed seed), so re-running produces the same files and the same answer keys.

    python -m pip install Pillow
    python generate.py                 # writes ./poc1_billing_reconciliation (POC 2: python generate_poc2.py)

Fonts: uses Windows fonts (Ink Free, Segoe Print, Segoe Script, Comic Sans, Arial,
Calibri, Consolas). On Linux/macOS pass --fonts-dir pointing at a folder that has them.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import random
import shutil
from collections import OrderedDict
from dataclasses import dataclass, field
from datetime import date, timedelta
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont

HERE = Path(__file__).resolve().parent
SEED = 20261216
YEAR = 2026

# --------------------------------------------------------------------------------------
# Fonts and handwriting
# --------------------------------------------------------------------------------------
FONT_DIRS = [Path("C:/Windows/Fonts"), Path("/usr/share/fonts/truetype/msttcorefonts"),
             Path("/usr/share/fonts/truetype/dejavu"), Path("/Library/Fonts"),
             Path("/System/Library/Fonts/Supplemental")]
FONT_CANDIDATES = {
    "sans": ["arial.ttf", "Arial.ttf", "DejaVuSans.ttf"],
    "sans_bold": ["arialbd.ttf", "Arial Bold.ttf", "DejaVuSans-Bold.ttf"],
    "calibri": ["calibri.ttf", "arial.ttf", "DejaVuSans.ttf"],
    "calibri_bold": ["calibrib.ttf", "arialbd.ttf", "DejaVuSans-Bold.ttf"],
    "mono": ["consola.ttf", "cour.ttf", "DejaVuSansMono.ttf"],
    "mono_bold": ["consolab.ttf", "courbd.ttf", "DejaVuSansMono-Bold.ttf"],
    "segoe": ["segoeui.ttf", "arial.ttf", "DejaVuSans.ttf"],
    "segoe_bold": ["segoeuib.ttf", "arialbd.ttf", "DejaVuSans-Bold.ttf"],
    "hand1": ["Inkfree.ttf", "comic.ttf", "DejaVuSans-Oblique.ttf"],
    "hand2": ["segoepr.ttf", "comic.ttf", "DejaVuSans.ttf"],
    "hand3": ["comic.ttf", "segoepr.ttf", "DejaVuSans.ttf"],
    "hand4": ["segoesc.ttf", "Inkfree.ttf", "DejaVuSans-Oblique.ttf"],
}


@lru_cache(None)
def font_file(key: str) -> str:
    for name in FONT_CANDIDATES[key]:
        for d in FONT_DIRS:
            p = d / name
            if p.is_file():
                return str(p)
    raise SystemExit(f"No font found for {key!r} (tried {FONT_CANDIDATES[key]}). Use --fonts-dir.")


@lru_cache(None)
def font(key: str, size: int) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(font_file(key), size)


@dataclass(frozen=True)
class Hand:
    wid: str
    label: str
    font: str
    color: tuple
    size: int
    slant: float          # degrees; negative leans right
    jitter: float = 2.5   # px of per-glyph vertical wobble
    stroke: int = 0
    spacing: float = 1.0


HANDS = {
    "A": Hand("A", "Ink Free style, blue ballpoint", "hand1", (28, 44, 140), 44, -5, 2.5, 1),
    "B": Hand("B", "Segoe Print style, black felt-tip", "hand2", (25, 25, 25), 34, 3, 2.0, 0),
    "C": Hand("C", "Comic style, graphite pencil", "hand3", (85, 85, 95), 36, -9, 3.0, 0),
    "D": Hand("D", "Segoe Script style, dark-green gel pen", "hand4", (20, 80, 45), 40, -2, 2.0, 0),
}


def union(boxes):
    if not boxes:
        return None
    return (min(b[0] for b in boxes), min(b[1] for b in boxes),
            max(b[2] for b in boxes), max(b[3] for b in boxes))


class Sheet:
    """A page being drawn. Records every value it places (printed or handwritten) with its box."""

    def __init__(self, size, rng: random.Random):
        self.img = Image.new("RGB", size, "white")
        self.d = ImageDraw.Draw(self.img)
        self.rng = rng
        self.fields: list[dict] = []

    def _rec(self, rec, text, bbox, source, writer=None):
        if rec is None or bbox is None:
            return
        r = {"field": rec.pop("field")} if "field" in rec else {}
        r.update(rec)
        r.setdefault("written_as", text)
        r["source"] = source
        if writer:
            r["writer"] = writer
        r["bbox"] = bbox
        self.fields.append(r)

    def text(self, xy, s, key, size, fill=(0, 0, 0), anchor="la", rec=None):
        if s in (None, ""):
            return None
        f = font(key, size)
        self.d.text(xy, s, font=f, fill=fill, anchor=anchor)
        bb = self.d.textbbox(xy, s, font=f, anchor=anchor)
        self._rec(dict(rec) if rec else None, s, bb, "printed")
        return bb

    def hw(self, x, y, s, hand: Hand, rec=None, size=None, opacity=1.0, color=None):
        """Handwriting: each glyph gets its own size, rotation, baseline wobble and spacing."""
        if s in (None, ""):
            return None
        rng = self.rng
        size = size or hand.size
        col = color or hand.color
        cx, cy = float(x), float(y)
        boxes = []
        for ch in s:
            if ch == " ":
                cx += font(hand.font, size).getlength(" ") * rng.uniform(0.7, 1.2)
                continue
            fs = max(10, round(size * rng.uniform(0.94, 1.06)))
            f = font(hand.font, fs)
            l, t, r_, b = f.getbbox(ch, stroke_width=hand.stroke)
            pad = 10
            w, h = max(1, int(r_ - l) + 2 * pad), max(1, int(b - t) + 2 * pad)
            tile = Image.new("L", (w, h), 0)
            ImageDraw.Draw(tile).text((pad - l, pad - t), ch, font=f, fill=255,
                                      stroke_width=hand.stroke, stroke_fill=255)
            tile = tile.rotate(hand.slant + rng.uniform(-3, 3), resample=Image.BICUBIC, expand=True)
            if opacity < 1:
                tile = tile.point(lambda v, o=opacity: int(v * o))
            cy += rng.uniform(-0.6, 0.6)
            px = int(round(cx + l - pad - (tile.width - w) / 2))
            py = int(round(cy + t - pad - (tile.height - h) / 2 + rng.uniform(-hand.jitter, hand.jitter)))
            self.img.paste(Image.new("RGB", tile.size, col), (px, py), tile)
            bb = tile.getbbox()
            if bb:
                boxes.append((px + bb[0], py + bb[1], px + bb[2], py + bb[3]))
            cx += f.getlength(ch) * rng.uniform(0.9, 1.03) + hand.spacing
        bbox = union(boxes)
        self._rec(dict(rec) if rec else None, s, bbox, "handwritten", writer=hand.wid)
        return bbox

    def strike(self, bb, color, width=4):
        if not bb:
            return
        x0, y0, x1, y1 = bb
        ym = (y0 + y1) / 2
        r = self.rng
        self.d.line((x0 - 6, ym + r.uniform(-5, 5), x1 + 6, ym + r.uniform(-5, 5)), fill=color, width=width)

    def smudge(self, bb, color=(55, 55, 85), strength=0.62):
        x0, y0, x1, y1 = bb
        mask = Image.new("L", self.img.size, 0)
        cx = x0 + (x1 - x0) * 0.68
        ImageDraw.Draw(mask).ellipse((cx - 70, y0 - 12, cx + 80, y1 + 18), fill=int(255 * strength))
        mask = mask.filter(ImageFilter.GaussianBlur(14))
        self.img.paste(Image.new("RGB", self.img.size, color), (0, 0), mask)

    def finish(self, angle=0.0, blur=0.55, noise=0.05, tint=(250, 248, 241), speckle=250, fax=False):
        """Apply scanner effects and convert every recorded box to a polygon in final-image pixels."""
        img, rng = self.img, self.rng
        W, H = img.size
        if tint != (255, 255, 255):
            img = ImageChops.multiply(img, Image.new("RGB", img.size, tint))
        d = ImageDraw.Draw(img)
        for _ in range(speckle):
            x, y = rng.randrange(W), rng.randrange(H)
            r = rng.choice([1, 1, 1, 2, 3])
            g = rng.randint(50, 170)
            d.ellipse((x, y, x + r, y + r), fill=(g, g, g))
        if fax:
            g = img.convert("L")
            n = Image.frombytes("L", img.size, rng.randbytes(W * H))
            img = Image.blend(g, n, 0.18).point(lambda v: 255 if v > 150 else 0).convert("RGB")
        if angle:
            img = img.rotate(angle, resample=Image.BICUBIC, fillcolor=(214, 214, 208))
        if noise and not fax:
            n = Image.frombytes("L", img.size, rng.randbytes(W * H)).convert("RGB")
            img = Image.blend(img, n, noise)
        if blur:
            img = img.filter(ImageFilter.GaussianBlur(blur))

        th = math.radians(angle)
        c, s = math.cos(th), math.sin(th)
        cx, cy = W / 2, H / 2

        def tf(x, y):  # PIL rotates counter-clockwise about the centre
            return [round(cx + (x - cx) * c + (y - cy) * s, 1), round(cy - (x - cx) * s + (y - cy) * c, 1)]

        out = []
        for f in self.fields:
            f = dict(f)
            x0, y0, x1, y1 = f.pop("bbox")
            f["polygon"] = [tf(x0, y0), tf(x1, y0), tf(x1, y1), tf(x0, y1)]
            out.append(f)
        return img, out


# --------------------------------------------------------------------------------------
# Small helpers
# --------------------------------------------------------------------------------------
def md_to_iso(s: str | None) -> str | None:
    if not s:
        return None
    m, d = s.replace("-", "/").split("/")
    return date(YEAR, int(m), int(d)).isoformat()


def fmt_h(h):
    return "" if h is None else f"{h:.1f}"


def money(v):
    return f"{v:,.2f}"


def qty_str(q):
    return str(int(q)) if float(q).is_integer() else f"{q:g}"


def write_csv(path: Path, header, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(header)
        w.writerows(rows)


def write_json(path: Path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def save_img(img: Image.Image, path: Path):
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.suffix.lower() in (".jpg", ".jpeg"):
        img.save(path, quality=88, dpi=(200, 200))
    else:
        img.save(path, dpi=(200, 200))


# ======================================================================================
# POC 1 - billing reconciliation
# ======================================================================================
OPS = {10: ("Saw cut", "SAW"), 20: ("Deburr", "BENCH"), 30: ("CNC mill", "CNC-M"),
       40: ("CNC lathe", "CNC-L"), 50: ("Weld / braze", "WELD"), 55: ("Rework", "REWORK"),
       60: ("Paint / finish", "FINISH"), 70: ("Upholstery / trim", "TRIM"),
       80: ("Assembly", "ASSY"), 90: ("Final inspection", "QA"), 100: ("Pack & label", "SHIP")}
RATES = {"SAW": 85, "BENCH": 78, "CNC-M": 145, "CNC-L": 135, "WELD": 118, "FINISH": 96,
         "TRIM": 105, "ASSY": 98, "QA": 110, "SHIP": 65, "REWORK": 98}
WC_DESC = {"SAW": "Saw / cut-off", "BENCH": "Bench / deburr", "CNC-M": "CNC machining - mill",
           "CNC-L": "CNC machining - lathe", "WELD": "Weld / braze", "FINISH": "Paint & finish",
           "TRIM": "Upholstery & trim", "ASSY": "Assembly", "QA": "Quality inspection",
           "SHIP": "Packaging & labelling", "REWORK": "Rework (internal)"}
OPERATORS = [("RM", "R. Mills", "Shift lead"), ("DK", "D. Kowalski", "Machining"),
             ("JS", "J. Soto", "Machining"), ("TP", "T. Pham", "Finishing"),
             ("LB", "L. Baptiste", "Quality"), ("MA", "M. Alvarez", "Trim & assembly"),
             ("CV", "C. Vance", "Assembly")]
CUSTOMERS1 = [("C100", "Meridian Jet Services", "Y", "Net 30", "D. Reyes"),
              ("C101", "Halcyon Aviation", "N", "Net 45", "M. Okafor"),
              ("C102", "Aurelia Private Air", "N", "Net 30", "D. Reyes")]
CUST1 = {c[0]: c for c in CUSTOMERS1}

SEVERITY = {
    "JOB_NOT_FOUND": "ERROR", "HOURS_MISMATCH": "ERROR", "QTY_MISMATCH": "ERROR",
    "MISSING_IN_JOB_DATA": "ERROR", "DUPLICATE_ENTRY": "ERROR", "IMPLAUSIBLE_HOURS": "ERROR",
    "MISSING_VALUE": "ERROR", "MISSED_SCAN": "WARN", "MISSING_ON_ROUTING": "WARN",
    "AMBIGUOUS_CHARACTER": "WARN", "LOW_CONTRAST_INK": "WARN", "CORRECTION_ON_SHEET": "WARN",
    "JOB_REF_UNCLEAR": "WARN", "UNIT_NORMALIZED": "INFO", "MULTI_DAY_SPLIT": "INFO",
    "DATE_FORMAT": "INFO",
}


def E(code, fld="hours", resolution="", resolved=None, sheet=None, fm=None):
    return dict(code=code, field=fld, resolution=resolution, resolved=resolved, sheet=sheet, fm=fm)


@dataclass
class Row:
    op: int
    date: str | None
    oper: str | None
    hours: float | None
    good: int | None
    scrap: int | None = 0
    hand: str = "A"
    planned: bool = True            # pre-printed on the traveler; False = added by hand
    desc: str | None = None
    w_hours: str | None = None      # text actually written, when it differs from the number
    w_good: str | None = None
    strike: dict = field(default_factory=dict)   # field -> old value written then crossed out
    faint: bool = False
    blank: bool = False
    insp: str | None = None
    note: str | None = None
    fm: str = "scan"                # scan | missing (missed scan) | skip (no extra scan) | absent (op not in FM)
    fm_hours: float | None = None
    fm_qty: int | None = None
    fm_date: str | None = None
    fm_oper: str | None = None
    est: float | None = None
    exc: list = field(default_factory=list)
    approved: float | None = None   # hours a reviewer should end up approving for billing
    bill_note: str = ""


@dataclass
class Job:
    job: str
    cust: str
    part: str
    rev: str
    desc: str
    qty: int
    quote: str
    start: str
    due: str
    rows: list
    scenario: str
    instr: str = "Record actual hours to 0.1 h. Enter rework as a separate line."
    w_job: str | None = None
    fm_job: str | None = None       # job number as it exists in the job data (None = same)
    smudge: bool = False
    header_exc: list = field(default_factory=list)
    scan: dict = field(default_factory=dict)
    supervisor: tuple = ("R. Mills", "B")


R = Row


def poc1_jobs():
    return [
        Job("48180", "C100", "SEAT-2207", "A", "Seat frame, swivel base", 24, "Q-19802", "12/7", "12/18", [
            R(10, "12/7", "DK", 1.5, 24), R(30, "12/7", "DK", 6.0, 24), R(50, "12/8", "JS", 4.5, 24),
            R(60, "12/9", "TP", 3.0, 24), R(90, "12/9", "LB", 1.0, 24, insp="LB")],
            "Clean baseline: one writer, every value matches the job data. Expect zero exceptions.",
            supervisor=("R. Mills", "A")),
        Job("48185", "C100", "LAT-0412", "C", "Galley latch, push-to-open", 200, "Q-19815", "12/7", "12/16", [
            R(10, "12/7", "RM", 1.0, 200), R(40, "12/7", "RM", 5.5, 198, 2),
            R(20, "12/8", "CV", 2.25, 198, hand="B", w_hours="2:15",
              exc=[E("UNIT_NORMALIZED", resolution="2:15 (h:mm) = 2.25 h; matches the job data", resolved=2.25)]),
            R(80, "12/8", "CV", 3.0, 198, hand="B"),
            R(90, "12/9", "LB", 0.75, 198, hand="B", w_hours="45 min", insp="LB",
              exc=[E("UNIT_NORMALIZED", resolution="45 min = 0.75 h; matches the job data", resolved=0.75)]),
            R(100, "12/9", "RM", 0.5, 198)],
            "Two writers; hours written as h:mm and as minutes. Expect normalisation to decimal hours, no mismatch."),
        Job("48190", "C101", "PNL-3301", "B", "Bulkhead panel, carbon / veneer", 6, "Q-19790", "12/7", "12/21", [
            R(10, "12/7", "JS", 0.5, 6), R(30, "12/7", "DK", 4.0, 6), R(60, "12/8", "TP", 2.5, 6),
            R(70, "12/9", "MA", 5.5, 6, hand="B"), R(90, "12/10", "LB", 1.0, 6, insp="LB"),
            R(30, "12/7", "DK", 4.0, 6, planned=False, desc="CNC mill", fm="skip", approved=0.0,
              bill_note="duplicate of row 2 - count once",
              exc=[E("DUPLICATE_ENTRY", resolution="Same op, date, operator, hours and qty as row 2. Bill once.",
                     resolved=0.0, sheet="4.0 (repeat of row 2; sheet total for OP 30 = 8.0)", fm="4.0")])],
            "OP 30 written twice (same date/operator/hours). Expect DUPLICATE_ENTRY, bill 4.0 h not 8.0 h."),
        Job("48199", "C100", "BRK-0951", "A", "Mounting bracket, 6061-T6", 300, "Q-19820", "12/8", "12/15", [
            R(10, "12/8", "RM", 2.0, 300),
            R(40, "12/8", "RM", 26.0, 300, w_hours="26.0", fm_hours=2.6, est=3.0, approved=2.6,
              exc=[E("IMPLAUSIBLE_HOURS", resolution="26 h on one operation in one day exceeds a shift; decimal point likely missed",
                     resolved=2.6),
                   E("HOURS_MISMATCH", resolution="Reviewer corrects to time scan 2.6 h", resolved=2.6)]),
            R(20, "12/9", "CV", 0.2, 300, hand="B", est=5.0,
              bill_note="hold - confirm with shop before billing",
              exc=[E("IMPLAUSIBLE_HOURS", resolution="0.2 h for 300 pcs (0.04 min/pc) vs 5.0 h estimate; sheet and scan agree, so check with shop",
                     resolved=0.2)]),
            R(90, "12/9", "LB", 1.5, 300, insp="LB")],
            "Plausibility rules: 26.0 h in one day (scan says 2.6) and 0.2 h for 300 pcs (sheet and scan agree, still implausible)."),
        Job("48203", "C102", "TRM-7710", "D", "Window shade trim, leather wrap", 40, "Q-19808", "12/8", "12/22", [
            R(10, "12/8", "JS", 1.0, 40), R(30, "12/8", "DK", 3.5, 40), R(70, "12/9", "MA", 7.5, 40, hand="B"),
            R(80, "12/10", "MA", 2.0, 40, hand="B"), R(90, "12/10", "LB", 0.5, 40, insp="LB")],
            "Values all match, but the scan is rotated 3.5 deg, noisy and blurred. Tests deskew and preprocessing.",
            scan=dict(angle=3.5, noise=0.09, blur=1.0, speckle=900)),
        Job("48207", "C100", "ARM-5520", "B", "Armrest assembly, walnut", 16, "Q-19811", "12/8", "12/23", [
            R(10, "12/8", "JS", 1.0, 16), R(30, "12/8", "DK", 5.0, 16), R(60, "12/9", "TP", 4.0, 15, 1),
            R(70, "12/10", "MA", 3.0, 16, hand="B", fm="missing",
              exc=[E("MISSED_SCAN", resolution="No time scan for OP 70. Accept the sheet value after confirming with the operator.",
                     resolved=3.0, fm="(no scan)")]),
            R(80, "12/10", "MA", 2.5, 16, hand="B"), R(90, "12/11", "LB", 0.5, 16, insp="LB"),
            R(55, "12/9", "DK", 1.5, 1, planned=False, desc="Rework-resand", fm="absent", approved=0.0,
              note="1 pc", bill_note="internal rework - confirm billing policy",
              exc=[E("MISSING_IN_JOB_DATA", resolution="OP 55 is not in the job's operation list. Reviewer decides; suggested: reject as non-billable internal rework.",
                     resolved=0.0, fm="(op not in job data)")])],
            "Hand-added OP 55 rework line that the job data does not have, plus a missed shop scan on OP 70."),
        Job("48210", "C101", "DRW-2280", "A", "Drawer, galley, soft-close", 30, "Q-19795", "12/9", "12/22", [
            R(10, "12/9", "RM", 1.0, 30), R(30, "12/9", "DK", 4.5, 30), R(80, "12/10", "CV", 3.0, 30, hand="B"),
            R(90, "12/10", "LB", 0.5, 30, insp="LB")],
            "Job number 48210 does not exist in the job data; the same part/customer is job 48201 (transposed digits).",
            fm_job="48201",
            header_exc=[E("JOB_NOT_FOUND", fld="job_no", resolution="Suggest job 48201 (same customer, part DRW-2280 and qty); reviewer confirms",
                          resolved="48201", sheet="48210", fm="(no job 48210)")]),
        Job("48213", "C100", "CAB-1140", "B", "Galley cabinet door, veneer", 120, "Q-19818", "12/9", "12/18", [
            R(10, "12/9", "RM", 2.0, 120),
            R(20, "12/9", "CV", 7.0, 120, hand="B", w_hours="7.0", w_good="12O", fm_hours=3.5, approved=3.5,
              exc=[E("HOURS_MISMATCH", resolution="Sheet 7.0 h vs job data 3.5 h. Reviewer corrects to 3.5.", resolved=3.5),
                   E("AMBIGUOUS_CHARACTER", fld="qty_good", resolution="Written '12O' (letter O). Expect low confidence; value is 120.",
                     resolved=120, sheet="12O", fm="120")]),
            R(30, "12/10", "DK", 8.5, 120), R(90, "12/10", "LB", 1.5, 120, insp="LB")],
            "The mockup case: second writer writes 7.0 h (job data 3.5 h) and qty '12O'."),
        Job("48216", "C102", "HNG-0330", "A", "Piano hinge, polished SS", 100, "Q-19822", "12/9", "12/17", [
            R(10, "12/9", "JS", 1.0, 100),
            R(30, "12/9", "DK", 6.5, 95, 5, fm_qty=100,
              exc=[E("QTY_MISMATCH", fld="qty_good", resolution="Sheet 95 good + 5 scrap; time scan 100 good. Reviewer accepts 95.",
                     resolved=95, sheet="95", fm="100")]),
            R(60, "12/10", "TP", 2.0, 95), R(90, "12/10", "LB", 1.0, 95, insp="LB")],
            "Quantity mismatch: 95 good + 5 scrap on the sheet, 100 good in the scan."),
        Job("48220", "C100", "TBL-6610", "C", "Fold-out table leaf", 12, "Q-19824", "12/9", "12/23", [
            R(10, "12/9", "JS", 0.5, 12), R(30, "12/9", "DK", 4.0, 12),
            R(60, "12/10", "TP", 5.0, 12, strike={"hours": "4.5"},
              exc=[E("CORRECTION_ON_SHEET", resolution="4.5 crossed out, 5.0 written beside it. Use 5.0 (matches the job data).",
                     resolved=5.0, sheet="~~4.5~~ 5.0")]),
            R(70, "12/10", "MA", 3.5, 12, hand="B"),
            R(80, "12/11", "MA", 6.0, 12, hand="C", faint=True,
              exc=[E("LOW_CONTRAST_INK", resolution="Light pencil. Expect low confidence; value 6.0 matches the job data.", resolved=6.0)]),
            R(90, "12/11", "LB", 0.5, 12, insp="LB")],
            "A crossed-out value with the correction beside it, and a faint pencil entry."),
        Job("48224", "C101", "SPK-1209", "B", "Speaker grille, perforated", 50, "Q-19801", "12/10", "12/18", [
            R(10, "12/10", "RM", 0.5, 50),
            R(30, "12/10", "DK", None, 50, fm_hours=3.0, approved=3.0,
              exc=[E("MISSING_VALUE", resolution="Hours left blank. time scan has 3.0 h; reviewer confirms.",
                     resolved=3.0, sheet="(blank)")]),
            R(60, "12/10", "TP", 2.0, 50), R(90, "12/11", "LB", 0.5, 50, insp="LB")],
            "Ink smudge over the handwritten job number, and a blank hours cell.",
            smudge=True,
            header_exc=[E("JOB_REF_UNCLEAR", fld="job_no", resolution="Smudge over last digits. Confirm 48224 from part SPK-1209 / customer.",
                          resolved="48224", sheet="482?? (smudged)", fm="48224")]),
        Job("48228", "C100", "LGT-4402", "A", "Reading light bezel", 80, "Q-19826", "12/10", "12/19", [
            R(10, "12/10", "JS", 1.0, 80), R(30, "12/10", "DK", 5.5, 80),
            R(60, None, None, None, None, blank=True, fm_hours=2.5, fm_qty=80, fm_date="12/11", fm_oper="TP",
              approved=2.5, bill_note="from time scan - confirm",
              exc=[E("MISSING_ON_ROUTING", resolution="Pre-printed OP 60 row left empty but the job data has a 2.5 h scan. Confirm with shop.",
                     resolved=2.5, sheet="(row empty)")]),
            R(90, "12/11", "LB", 1.0, 80, insp="LB")],
            "OP 60 printed on the traveler but never filled in; the job data has a scan for it."),
        Job("48231", "C102", "VNR-8840", "B", "Veneer side ledge, burl", 10, "Q-19829", "12/10", "12/23", [
            R(10, "12-10", "JS", 1.7, 10, hand="C", w_hours="l.7",
              exc=[E("AMBIGUOUS_CHARACTER", resolution="Written 'l.7' (lowercase L). Expect low confidence; value 1.7 matches the job data.", resolved=1.7)]),
            R(30, "12-10", "DK", 5.5, 10, w_hours="S.5",
              exc=[E("AMBIGUOUS_CHARACTER", resolution="Written 'S.5' (S for 5). Expect low confidence; value 5.5 matches the job data.", resolved=5.5)]),
            R(70, "12-11", "MA", 8.0, 10, hand="B"), R(90, "12-11", "LB", 1.0, 10, hand="D", insp="LB")],
            "Four different hands on one page, ambiguous characters (l/1, S/5) and dates written 12-10.",
            supervisor=("T. Pham", "D")),
        Job("48235", "C100", "CHR-1001", "A", "Divan chair base", 4, "Q-19831", "12/7", "12/18", [
            R(10, "12/7", "RM", 1.0, 4),
            R(30, "12/7", "DK", 4.0, 2, note="cont. 12/8",
              exc=[E("MULTI_DAY_SPLIT", resolution="OP 30 on two days (4.0 + 3.5 = 7.5 h). Different dates and hours, so NOT a duplicate.",
                     resolved=7.5, sheet="4.0 + 3.5", fm="4.0 + 3.5")]),
            R(50, "12/8", "JS", 3.0, 4), R(90, "12/9", "LB", 0.5, 4, insp="LB"),
            R(30, "12/8", "DK", 3.5, 2, planned=False, desc="CNC mill")],
            "Same operation legitimately split over two days. Must NOT be flagged as a duplicate."),
    ]


# Open jobs in the job data that have no routing sheet in this batch (noise for the matcher).
FM_EXTRA_JOBS = [
    ("48188", "C101", "LAT-0412", "C", "Galley latch, push-to-open", 60, "Q-19799", "12/4", "12/15",
     [(10, 0.5, "12/4", "RM", 60), (40, 2.0, "12/5", "RM", 60)]),
    ("48195", "C100", "HNG-0330", "A", "Piano hinge, polished SS", 40, "Q-19806", "12/5", "12/16",
     [(10, 0.5, "12/5", "JS", 40), (30, 3.0, "12/5", "DK", 40), (90, 0.5, "12/8", "LB", 40)]),
]

RT_W, RT_H = 2200, 1700
RT_COLS = [("OP", 80, 190), ("DESCRIPTION", 190, 600), ("WORK CTR", 600, 770), ("DATE", 770, 950),
           ("OPERATOR", 950, 1130), ("HOURS", 1130, 1330), ("QTY GOOD", 1330, 1520),
           ("QTY SCRAP", 1520, 1690), ("INSP.", 1690, 1840), ("NOTES", 1840, 2120)]
RT_X = {name: (x0, x1) for name, x0, x1 in RT_COLS}
RT_TABLE_TOP, RT_HEAD_H, RT_ROW_H, RT_ROWS = 480, 56, 92, 10


def sheet_rows(job: Job):
    """Physical order on paper: pre-printed rows first, hand-added rows after them."""
    return [r for r in job.rows if r.planned] + [r for r in job.rows if not r.planned]


def draw_routing(job: Job, rng: random.Random):
    sh = Sheet((RT_W, RT_H), rng)
    d = sh.d
    grey = (90, 90, 90)
    sh.text((80, 50), "CHOUFFANI AIR", "sans_bold", 50)
    sh.text((80, 112), "SHOP ROUTING  /  JOB TRAVELER", "sans_bold", 34)
    sh.text((RT_W - 80, 58), "Form QA-RT-07  Rev C", "sans", 24, anchor="ra")
    sh.text((RT_W - 80, 100), "Billing: TIME & MATERIAL", "sans_bold", 26, anchor="ra")

    cust = CUST1[job.cust]
    boxes = [(80, 180, 560, 270, "JOB NO.", None, None),
             (560, 180, 1000, 270, "PART NO.", job.part, "part_no"),
             (1000, 180, 1120, 270, "REV", job.rev, "rev"),
             (1120, 180, 1700, 270, "CUSTOMER", cust[1], "customer"),
             (1700, 180, 2120, 270, "QTY ORDERED", str(job.qty), "qty_ordered"),
             (80, 270, 1120, 360, "DESCRIPTION", job.desc, "description"),
             (1120, 270, 1500, 360, "DATE STARTED", None, None),
             (1500, 270, 1800, 360, "DUE DATE", job.due, "due_date"),
             (1800, 270, 2120, 360, "SALES", cust[4], "salesperson"),
             (80, 360, 2120, 450, "SPECIAL INSTRUCTIONS", job.instr, None)]
    for x0, y0, x1, y1, label, val, fld in boxes:
        d.rectangle((x0, y0, x1, y1), outline=(0, 0, 0), width=2)
        sh.text((x0 + 10, y0 + 6), label, "sans", 18, fill=grey)
        if val:
            sh.text((x0 + 14, y0 + 40), val, "sans", 30, rec={"field": fld, "value": val} if fld else None)

    hA = HANDS["A"]
    w_job = job.w_job or job.job
    bb = sh.hw(110, 212, w_job, hA, rec={"field": "job_no", "value": job.job, "flags": ["smudged"] if job.smudge else []})
    if job.smudge:
        sh.smudge(bb)
    sh.hw(1140, 304, job.start, hA, rec={"field": "date_started", "value": md_to_iso(job.start)}, size=38)

    # table
    top = RT_TABLE_TOP
    bottom = top + RT_HEAD_H + RT_ROW_H * RT_ROWS
    d.rectangle((80, top, 2120, top + RT_HEAD_H), fill=(226, 226, 226))
    d.rectangle((80, top, 2120, bottom), outline=(0, 0, 0), width=2)
    for name, x0, x1 in RT_COLS:
        sh.text((x0 + 8, top + 17), name, "sans_bold", 20)
        if x0 > 80:
            d.line((x0, top, x0, bottom), fill=(0, 0, 0), width=2)
    for i in range(1, RT_ROWS + 1):
        y = top + RT_HEAD_H + i * RT_ROW_H
        d.line((80, y, 2120, y), fill=(60, 60, 60), width=1)
    d.line((80, top + RT_HEAD_H, 2120, top + RT_HEAD_H), fill=(0, 0, 0), width=2)

    rows = sheet_rows(job)
    for i, r in enumerate(rows):
        ry = top + RT_HEAD_H + i * RT_ROW_H
        hand = HANDS[r.hand]
        desc, wc = OPS[r.op]
        base = {"row": i + 1, "op_seq": r.op}

        def cell(col, text, fld, value, *, h=hand, size=None, opacity=1.0, color=None, flags=None):
            if text in (None, ""):
                return None
            x0, _ = RT_X[col]
            x = x0 + 14 + rng.uniform(0, 16)
            y = ry + 22 + rng.uniform(-4, 5)
            rec = dict(base, field=fld, value=value)
            if flags:
                rec["flags"] = flags
            return sh.hw(x, y, text, h, rec=rec, size=size, opacity=opacity, color=color)

        if r.planned:
            sh.text((RT_X["OP"][0] + 16, ry + 30), str(r.op), "sans", 28, rec=dict(base, field="op_seq", value=r.op))
            sh.text((RT_X["DESCRIPTION"][0] + 12, ry + 30), desc, "sans", 28)
            sh.text((RT_X["WORK CTR"][0] + 12, ry + 30), wc, "sans", 26)
        else:
            cell("OP", str(r.op), "op_seq", r.op)
            cell("DESCRIPTION", r.desc or desc, "op_description", r.desc or desc)
            cell("WORK CTR", wc, "work_center", wc, size=int(hand.size * 0.8))
        if r.blank:
            continue

        faint = dict(opacity=0.42, color=(120, 120, 128), flags=["low_contrast"]) if r.faint else {}
        cell("DATE", r.date, "date", md_to_iso(r.date), size=int(hand.size * 0.85), **faint)
        cell("OPERATOR", r.oper, "operator", r.oper, **faint)
        hours_text = r.w_hours if r.w_hours is not None else fmt_h(r.hours)
        if "hours" in r.strike:
            old = cell("HOURS", r.strike["hours"], "hours_struck", float(r.strike["hours"]), flags=["struck_through"])
            sh.strike(old, hand.color)
            x0 = old[2] + 18
            sh.hw(x0, ry + 20, hours_text, hand, rec=dict(base, field="hours", value=r.hours, flags=["correction"]))
        else:
            cell("HOURS", hours_text, "hours", r.hours, **faint)
        good_text = r.w_good if r.w_good is not None else (None if r.good is None else str(r.good))
        cell("QTY GOOD", good_text, "qty_good", r.good, **faint)
        cell("QTY SCRAP", None if r.scrap is None else str(r.scrap), "qty_scrap", r.scrap, **faint)
        if r.insp:
            cell("INSP.", r.insp, "inspector", r.insp, h=HANDS["D"] if r.hand == "D" else HANDS["A"], size=34)
        if r.note:
            cell("NOTES", r.note, "note", r.note, size=int(hand.size * 0.8))

    # footer
    fy = bottom + 24
    total = sum(r.hours for r in rows if r.hours is not None and not r.blank)
    for x0, x1, label in [(80, 760, "SUPERVISOR SIGN-OFF"), (760, 1130, "DATE COMPLETED"),
                          (1130, 1520, "TOTAL HOURS"), (1520, 2120, "BILLING REVIEWED BY (office use)")]:
        d.rectangle((x0, fy, x1, fy + 100), outline=(0, 0, 0), width=2)
        sh.text((x0 + 10, fy + 6), label, "sans", 18, fill=grey)
    sup_name, sup_hand = job.supervisor
    sh.hw(110, fy + 36, sup_name, HANDS[sup_hand], rec={"field": "supervisor", "value": sup_name})
    last_date = max((md_to_iso(r.date) for r in rows if r.date), default=None)
    if last_date:
        md = f"{int(last_date[5:7])}/{int(last_date[8:10])}"
        sh.hw(790, fy + 40, md, HANDS["A"], rec={"field": "date_completed", "value": last_date}, size=38)
    sh.hw(1160, fy + 36, fmt_h(total), HANDS["A"], rec={"field": "total_hours", "value": round(total, 2)})
    sh.text((80, RT_H - 34), "Chouffani Air - internal shop document. Synthetic test data.", "sans", 18, fill=grey)
    return sh


def build_poc1(out: Path, rng: random.Random):
    docs = out / "routing_sheets"
    gt_dir = out / "ground_truth"
    fm_dir = out / "job_data"
    jobs = poc1_jobs()

    fm_jobs, fm_ops, fm_scans = [], [], []
    exceptions, billing, manifest, scen = [], [], [], []
    scan_id = 9000

    for job in jobs:
        sh = draw_routing(job, rng)
        scan = dict(angle=rng.uniform(-0.8, 0.8), blur=0.6, noise=0.05, speckle=350)
        scan.update(job.scan)
        img, fields = sh.finish(**scan)
        fname = f"routing_{job.job}.jpg"
        save_img(img, docs / fname)

        rows = sheet_rows(job)
        fm_no = job.fm_job or job.job
        cust = CUST1[job.cust]

        # ---- job data CSV rows for this job
        fm_jobs.append([fm_no, job.cust, job.part, job.rev, job.desc, job.qty, job.quote,
                        md_to_iso(job.start), md_to_iso(job.due), "T&M", "In process", cust[4]])
        op_totals: dict[int, float] = OrderedDict()
        for r in job.rows:
            if r.fm == "absent":
                continue
            h = r.hours if r.hours is not None else r.fm_hours
            if r.fm == "skip":
                h = 0
            op_totals[r.op] = op_totals.get(r.op, 0) + (h or 0)
        for op, tot in op_totals.items():
            est_override = next((r.est for r in job.rows if r.op == op and r.est), None)
            est = est_override or max(0.5, round(tot * rng.uniform(0.9, 1.25) * 2) / 2)
            fm_ops.append([fm_no, op, OPS[op][0], OPS[op][1], est])
        scans_by_op: dict[int, list] = {}
        for r in job.rows:
            if r.fm in ("missing", "skip", "absent"):
                continue
            scan_id += 1
            h = r.fm_hours if r.fm_hours is not None else r.hours
            q = r.fm_qty if r.fm_qty is not None else r.good
            fm_scans.append([f"S{scan_id}", fm_no, r.op, md_to_iso(r.fm_date or r.date), r.fm_oper or r.oper,
                             h, q, r.scrap or 0, "Shop floor scan"])
            scans_by_op.setdefault(r.op, []).append(h)

        # ---- expected exceptions
        def add_exc(e, row_no, op, r: Row | None):
            fm_val = e["fm"]
            sheet_val = e["sheet"]
            if r is not None and fm_val is None:
                if e["field"] == "hours":
                    fm_val = " + ".join(f"{x:g}" for x in scans_by_op.get(op, [])) or "(no scan)"
                elif e["field"] == "qty_good":
                    fm_val = str(r.fm_qty if r.fm_qty is not None else r.good)
            if r is not None and sheet_val is None:
                sheet_val = (r.w_hours or fmt_h(r.hours)) if e["field"] == "hours" else str(r.w_good or r.good)
            exceptions.append([f"A-{len(exceptions) + 1:03d}", fname, job.job, row_no or "", op or "", e["field"],
                               sheet_val, fm_val, e["code"], SEVERITY[e["code"]], e["resolution"],
                               "" if e["resolved"] is None else e["resolved"]])

        for e in job.header_exc:
            add_exc(e, None, None, None)
        for i, r in enumerate(rows, 1):
            for e in r.exc:
                add_exc(e, i, r.op, r)

        # ---- expected billing (per op, after reviewer decisions)
        bill_job = fm_no if fm_no == job.job else f"{fm_no} (sheet says {job.job})"
        per_op: dict[int, dict] = OrderedDict()
        for r in rows:
            p = per_op.setdefault(r.op, dict(sheet=0.0, approved=0.0, notes=[], codes=[]))
            p["sheet"] += r.hours or 0
            p["approved"] += r.approved if r.approved is not None else (r.hours if r.hours is not None else (r.fm_hours or 0))
            if r.bill_note:
                p["notes"].append(r.bill_note)
            p["codes"] += [e["code"] for e in r.exc]
        job_codes = [e["code"] for e in job.header_exc]
        for op, p in per_op.items():
            wc = OPS[op][1]
            fm_h = round(sum(scans_by_op[op]), 2) if op in scans_by_op else ""
            sev = {SEVERITY[c] for c in p["codes"] + job_codes}
            status = "REVIEW" if sev & {"ERROR", "WARN"} else "READY"
            if any("hold" in n for n in p["notes"]):
                status = "HOLD"
            amount = round(p["approved"] * RATES[wc], 2)
            billing.append([bill_job, op, wc, round(p["sheet"], 2), fm_h, round(p["approved"], 2),
                            RATES[wc], f"{amount:.2f}", status, "; ".join(p["codes"] + job_codes), "; ".join(p["notes"])])

        # ---- ground truth JSON
        gt = {
            "file": f"routing_sheets/{fname}",
            "document_type": "routing_sheet",
            "image_size": list(img.size),
            "job_no_on_sheet": job.job,
            "job_no_in_job_data": fm_no if fm_no != job.job else job.job,
            "job_exists_in_job_data": fm_no == job.job,
            "customer_id": job.cust,
            "scenario": job.scenario,
            "scan_effects": {k: round(v, 2) if isinstance(v, float) else v for k, v in scan.items()},
            "writers_on_page": {w: HANDS[w].label for w in sorted({f["writer"] for f in fields if "writer" in f})},
            "rows": [{
                "row": i, "op_seq": r.op, "pre_printed": r.planned, "operation": r.desc or OPS[r.op][0],
                "work_center": OPS[r.op][1], "date": md_to_iso(r.date), "operator": r.oper,
                "hours": r.hours, "hours_written_as": r.w_hours or fmt_h(r.hours) or None,
                "qty_good": r.good, "qty_scrap": None if r.blank else r.scrap, "writer": None if r.blank else r.hand,
                "left_blank": r.blank,
            } for i, r in enumerate(rows, 1)],
            "expected_exceptions": [dict(zip(EXC_HEADER, e)) for e in exceptions if e[1] == fname],
            "fields": fields,
        }
        write_json(gt_dir / f"routing_{job.job}.json", gt)
        manifest.append([f"routing_sheets/{fname}", (docs / fname).stat().st_size, sha256(docs / fname),
                         "ACCEPT", job.scenario])
        scen.append((fname, job.job, job.scenario,
                     ", ".join(sorted({e[8] for e in exceptions if e[1] == fname})) or "none"))

    # noise jobs in the job data with no sheet
    for jn, c, part, rev, desc, qty, q, st, due, scans in FM_EXTRA_JOBS:
        fm_jobs.append([jn, c, part, rev, desc, qty, q, md_to_iso(st), md_to_iso(due), "T&M", "In process", CUST1[c][4]])
        for op, h, dt, oper, qg in scans:
            fm_ops.append([jn, op, OPS[op][0], OPS[op][1], max(0.5, round(h * 1.1 * 2) / 2)])
            scan_id += 1
            fm_scans.append([f"S{scan_id}", jn, op, md_to_iso(dt), oper, h, qg, 0, "Shop floor scan"])

    fm_jobs.sort(key=lambda r: r[0])
    write_csv(fm_dir / "customers.csv", ["customer_id", "customer_name", "priority_customer", "billing_terms", "salesperson"], CUSTOMERS1)
    write_csv(fm_dir / "jobs.csv", ["job_no", "customer_id", "part_no", "rev", "description", "qty_ordered", "quote_no",
                                    "date_opened", "due_date", "billing_type", "status", "salesperson"], fm_jobs)
    write_csv(fm_dir / "job_operations.csv", ["job_no", "op_seq", "op_description", "work_center", "est_hours"], fm_ops)
    write_csv(fm_dir / "time_scans.csv", ["scan_id", "job_no", "op_seq", "scan_date", "operator", "hours",
                                          "qty_good", "qty_scrap", "source"], fm_scans)
    write_csv(fm_dir / "rate_card.csv", ["work_center", "description", "rate_per_hour_usd", "effective_from", "approved_by"],
              [[wc, WC_DESC[wc], RATES[wc], "2026-10-01", "Phase 0 rate-card workshop"] for wc in RATES])
    write_csv(fm_dir / "operators.csv", ["initials", "name", "department"], OPERATORS)

    exp = out / "expected"
    write_csv(exp / "expected_exceptions.csv", EXC_HEADER, exceptions)
    write_csv(exp / "expected_billing.csv",
              ["job_no", "op_seq", "work_center", "sheet_hours", "job_data_hours", "approved_hours", "rate_per_hour",
               "amount_usd", "status", "exception_codes", "note"], billing)

    # intake edge cases
    edge = out / "intake_edge_cases"
    edge.mkdir(parents=True, exist_ok=True)
    (edge / "scan_0091.tiff").write_bytes(b"")
    shutil.copyfile(docs / "routing_48207.jpg", edge / "routing_48207 (1).jpg")
    src = (docs / "routing_48180.jpg").read_bytes()
    (edge / "routing_48240.jpg").write_bytes(src[: len(src) * 2 // 5])
    (edge / "routing_48242.jpg").write_text("This is a text file renamed to .jpg\n", encoding="utf-8")
    edge_rows = [
        ["intake_edge_cases/scan_0091.tiff", "REJECT", "0-byte file -> 400 'empty file'"],
        ["intake_edge_cases/routing_48207 (1).jpg", "DUPLICATE", "byte-identical to routing_sheets/routing_48207.jpg (same sha256) -> skip as duplicate"],
        ["intake_edge_cases/routing_48240.jpg", "REJECT_OR_FAIL", "JPEG truncated at 40% -> 415 at upload or 'failed' in the OCR worker"],
        ["intake_edge_cases/routing_48242.jpg", "REJECT", "text file with a .jpg name -> 415 'not a valid image'"],
    ]
    for p, res, why in edge_rows:
        f = out / p
        manifest.append([p, f.stat().st_size, sha256(f), res, why])
    write_csv(out / "manifest.csv", ["file", "size_bytes", "sha256", "expected_intake", "scenario"], manifest)

    write_scenarios(out / "SCENARIOS.md", "POC 1 - Billing reconciliation: routing-sheet scenarios",
                    ["File", "Job", "What it tests", "Expected exception codes"], scen,
                    extra=[f"| `{p}` | - | {why} | intake: {res} |" for p, res, why in edge_rows])
    return len(jobs), len(exceptions)


EXC_HEADER = ["exception_id", "file", "job_no", "row", "op_seq", "field", "sheet_value", "job_data_value",
              "exception_type", "severity", "expected_resolution", "resolved_value"]


def write_scenarios(path: Path, title, header, rows, extra=()):
    lines = [f"# {title}", "", "Generated by `generate.py`. Do not edit by hand.", "",
             "| " + " | ".join(header) + " |", "|" + "---|" * len(header)]
    for r in rows:
        lines.append("| " + " | ".join(f"`{r[0]}`" if i == 0 else str(c) for i, c in enumerate(r)) + " |")
    lines += list(extra)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


# ======================================================================================
def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", type=Path, default=HERE)
    ap.add_argument("--fonts-dir", type=Path, action="append", default=[])
    args = ap.parse_args()
    FONT_DIRS[:0] = args.fonts_dir

    target = args.out / "poc1_billing_reconciliation"
    if target.exists():
        shutil.rmtree(target)
    n1, e1 = build_poc1(target, random.Random(SEED))
    print(f"POC 1: {n1} routing sheets, {e1} expected exceptions")


if __name__ == "__main__":
    main()
