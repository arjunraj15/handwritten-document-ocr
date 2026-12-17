"""POC 2, Phase 4: purchase order layout and record, checked against the synthetic ground truth.

Ground-truth text stands in for OCR (as in POC 1's evaluation), so these tests check the layout, the field
formats and the parsing: does every written value land in the right cell and come out as the intended value?
"""
import csv
import json
from pathlib import Path
from types import SimpleNamespace

import cv2
import numpy as np
import pytest

from app.config import get_settings
from app.ocr.preprocess import load_image, preprocess
from app.po.form import PO_FORM
from app.po.record import build_po_record, parse_date, parse_money, parse_part, parse_po_no, parse_qty, parse_quote, parse_terms
from app.routing.extract import OcrLineIn, extract_form

DATA = Path(__file__).resolve().parents[2] / "synthetic_data" / "poc2_po_matching"
pytestmark = pytest.mark.skipif(not DATA.exists(), reason="synthetic_data/poc2_po_matching not generated")


def _gt_lines(gt, prep):
    lines = []
    for i, f in enumerate(gt["fields"]):
        poly = np.array(f["polygon"], np.float32)
        pin = cv2.transform(poly.reshape(-1, 1, 2), prep.forward).reshape(-1, 2)
        lines.append(OcrLineIn(i, str(f["written_as"]), 0.99, pin, None))
    far = np.array([[0, 0], [1, 0], [1, 1], [0, 1]], np.float32)
    for k, t in enumerate(("PURCHASE ORDER", "UNIT PRICE", "AUTHORISED SIGNATURE")):
        lines.append(OcrLineIn(1000 + k, t, 0.99, far, None))
    return lines


def _read(gt):
    s = get_settings()
    data = (DATA / gt["file"]).read_bytes()
    prep = preprocess(load_image(data, s.max_image_pixels), s.ocr_max_side)
    res = extract_form(prep, _gt_lines(gt, prep), None, s.ocr_min_confidence, PO_FORM, known=True)
    cells = [SimpleNamespace(id=None, field=c.field, row=c.row, text=c.text, confidence=c.confidence,
                             needs_review=c.needs_review, blank=c.blank, flags=c.flags, ocr_text=c.ocr_text) for c in res.cells]
    return res, build_po_record(SimpleNamespace(id="x", filename=Path(gt["file"]).name), cells)


def _gts():
    return {p.stem: json.loads(p.read_text(encoding="utf-8")) for p in sorted((DATA / "ground_truth").glob("*.json"))}


def test_parsers():
    assert parse_part("PN44") == ("PN-44", "PN-44") and parse_part("pn - 7") == ("PN-7", "PN-7") and parse_part("CAB-1")[0] is None
    assert parse_po_no("9120") == ("PO-9120", "PO-9120") and parse_po_no("PO-9001")[0] == "PO-9001"
    assert parse_quote("QT2120")[0] == "QT-2120" and parse_terms("net 45")[0] == "Net 45"
    assert parse_qty("10") == (10, "10") and parse_qty("1O")[0] is None
    assert parse_money("1,180.00") == (1180.0, "1180") and parse_money("95.50") == (95.5, "95.50") and parse_money("$74")[0] == 74
    ref = __import__("datetime").date(2026, 12, 10)
    assert parse_date("12/22/26", ref) == ("2026-12-22", "12/22/26")
    assert parse_date("12/29", ref) == ("2026-12-29", "12/29/26")       # no year: the next one after the PO date
    assert parse_date("1/8", ref) == ("2027-01-08", "1/8/27")           # ... which rolls into next year
    assert parse_date("13/40/26", ref) == (None, None)


def test_every_po_reads_to_its_lines_csv():
    want = {}
    for r in csv.DictReader(open(DATA / "po_lines.csv", encoding="utf-8")):
        want.setdefault(r["file"], []).append(r)
    bad = []
    for name, gt in _gts().items():
        res, rec = _read(gt)
        assert res.warnings == [], (name, res.warnings)
        fname = Path(gt["file"]).name
        rows = want[fname]
        assert len(rec["lines"]) == len(rows), (name, len(rec["lines"]), len(rows))
        h = rec["header"]
        assert h["po_no"]["value"] == gt["header"]["po_no"], name
        assert h["quote_no"]["value"] == gt["header"]["quote_no"], name
        assert h["terms"]["value"] == gt["header"]["terms"], name
        for ln, r in zip(rec["lines"], rows):
            got = (ln["part_no"]["value"], ln["qty"]["value"], ln["unit_price"]["value"], ln["requested_date"]["value"])
            exp = (r["part_no"], int(r["qty"]), float(r["unit_price"]), r["requested_date"])
            if got != exp:
                bad.append((name, ln["row"], got, exp))
    assert not bad, bad


def test_review_flags_follow_the_ground_truth():
    # PO-9115 has a letter O in a qty and a price and a lowercase L in a part number; PO-9116 a struck-out qty;
    # PO-9117 two ditto marks; PO-9120 values written in other forms (normalised, not a review item)
    gts = _gts()
    _, r15 = _read(gts["PO-9115"])
    assert [r15["lines"][0]["qty"]["needs_review"], r15["lines"][1]["unit_price"]["needs_review"], r15["lines"][2]["part_no"]["needs_review"]] == [True] * 3
    assert "lookalike_fixed" in r15["lines"][0]["qty"]["flags"] and r15["lines"][0]["qty"]["value"] == 10
    assert r15["lines"][2]["part_no"]["value"] == "PN-71"
    _, r16 = _read(gts["PO-9116"])
    assert r16["lines"][0]["qty"]["value"] == 10 and r16["lines"][0]["qty"]["needs_review"]
    _, r17 = _read(gts["PO-9117"])
    assert [ln["unit_price"]["value"] for ln in r17["lines"]] == [310, 310, 310]
    assert [ln["unit_price"]["needs_review"] for ln in r17["lines"]] == [False, True, True]
    _, r20 = _read(gts["PO-9120"])
    assert "normalized" in r20["header"]["po_no"]["flags"] and "normalized" in r20["header"]["quote_no"]["flags"]
    assert "normalized" in r20["lines"][0]["part_no"]["flags"] and "normalized" in r20["lines"][0]["requested_date"]["flags"]
    assert not r20["header"]["po_no"]["needs_review"] and r20["lines"][1]["part_no"]["flags"] == []
    _, r13 = _read(gts["PO-9113"])
    assert r13["header"]["quote_no"]["value"] is None and r13["header"]["quote_no"]["flags"] == ["blank"]
    _, r1 = _read(gts["PO-9101"])
    assert not r1["needs_review"] and all(f == [] for ln in r1["lines"] for f in [ln["qty"]["flags"], ln["part_no"]["flags"]])
