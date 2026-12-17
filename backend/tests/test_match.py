"""POC 2, Phase 5: the matching engine against the answer key.

Ground truth goes in as a PO record (built the same way the reader's cells are), the sales order CSV is the
order side; the engine's lines and findings must equal expected_matches.csv / expected_exceptions.csv exactly.
"""
import csv
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.match.engine import match_po
from app.match.model import OrderLineIn
from app.match.sources import po_from_record
from app.po.record import build_po_record

DATA = Path(__file__).resolve().parents[2] / "synthetic_data" / "poc2_po_matching"
pytestmark = pytest.mark.skipif(not DATA.exists(), reason="synthetic_data/poc2_po_matching not generated")


def _rows(p):
    with open(DATA / p, encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def quotes():
    q: dict[str, list[OrderLineIn]] = {}
    for r in _rows("sales_data/sales_orders.csv"):
        q.setdefault(r["quote_id"], []).append(OrderLineIn(int(r["line_no"]), r["part_no"], int(r["qty"]), float(r["unit_price"]),
                                                          r["requested_date"], r["terms"]))
    return q


def truth_cells(gt):
    cells = []
    for f in gt["fields"]:
        name = {"qty_struck": None, "approver_note": "notes"}.get(f["field"], f["field"])
        if name is None:
            continue
        fl = f.get("flags") or []
        text, ocr, flags = str(f["written_as"]), str(f["written_as"]), []
        if "ambiguous" in fl:
            text, flags = str(f["value"]), ["lookalike_fixed"]
        if "ditto" in fl:
            pass  # the record marks a one-character price as a ditto itself
        if "struck_through" in fl:
            old = next(x for x in gt["fields"] if x["field"] == "qty_struck" and x.get("row") == f.get("row"))
            ocr, text, flags = f"{old['written_as']} {f['written_as']}", f"{old['written_as']}{f['written_as']}", ["struck_through"]
        cells.append(SimpleNamespace(id=None, field=name, row=f.get("row"), text=text, ocr_text=ocr, confidence=0.99,
                                     needs_review=bool(flags), blank=False, flags=flags))
    return cells


def record_from_truth(gt):
    cells = truth_cells(gt)
    return build_po_record(SimpleNamespace(id="x", filename=Path(gt["file"]).name), cells)


def run_all():
    qs = quotes()
    out, seen = {}, {}
    for p in sorted((DATA / "ground_truth").glob("*.json")):
        gt = json.loads(p.read_text(encoding="utf-8"))
        po = po_from_record(record_from_truth(gt))
        out[po.file] = (gt, match_po(po, qs, seen.get(po.po_no.value)))
        seen.setdefault(po.po_no.value, po.file)
    return out


def _key(code, po_id, line, field):
    return (po_id, code, str(line or ""), field)


def test_answer_key_matches_exactly():
    # the "(resend)" copy is read after the original: process originals first
    qs = quotes()
    results = {}
    seen: dict[str, str] = {}
    gts = [json.loads(p.read_text(encoding="utf-8")) for p in sorted((DATA / "ground_truth").glob("*.json"))]
    gts.sort(key=lambda g: "resend" in g["file"])
    for gt in gts:
        po = po_from_record(record_from_truth(gt))
        results[po.file] = match_po(po, qs, seen.get(po.po_no.value))
        seen.setdefault(po.po_no.value, po.file)

    got, want = set(), set()
    for file, m in results.items():
        po_id = file.split(".")[0].split("_")[0]
        for f in m.findings:
            got.add(_key(f.code, po_id, f.row, f.field))
    for r in _rows("expected/expected_exceptions.csv"):
        want.add(_key(r["exception_type"], r["po_id"], r["po_line"], r["field"]))
    assert got - want == set() and want - got == set(), (sorted(got - want), sorted(want - got))

    bad = []
    for r in _rows("expected/expected_matches.csv"):
        m = results[r["file"]]
        ln = next(x for x in m.lines if x.row == int(r["po_line"]))
        res = ";".join(ln.results) or "MATCH"
        if res != r["results"] or ";".join(ln.flags) != r["flags"] or str(ln.so_line or "") != r["so_line"]:
            bad.append((r["file"], r["po_line"], res, ln.flags, ln.so_line, r["results"], r["flags"], r["so_line"]))
    assert not bad, bad
