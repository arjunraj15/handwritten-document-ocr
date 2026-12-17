"""POC 2 synthetic data: the generated files agree with each other (no extraction code involved)."""
import csv
import hashlib
import json
from collections import defaultdict
from pathlib import Path

import pytest

DATA = Path(__file__).resolve().parents[2] / "synthetic_data" / "poc2_po_matching"
pytestmark = pytest.mark.skipif(not DATA.exists(), reason="synthetic_data/poc2_po_matching not generated (python generate_poc2.py)")

# The client's sample, byte for byte.
SAMPLE_SO = """quote_id,line_no,part_no,qty,unit_price,requested_date,terms
QT-2001,1,PN-44,10,1250,2026-12-22,Net 30
QT-2001,2,PN-18,6,740,2026-12-27,Net 30
QT-2001,3,PN-71,12,1480,2027-01-05,Net 30
QT-2002,1,PN-44,6,1250,2027-01-08,Net 30
QT-2002,2,PN-71,5,1480,2027-01-12,Net 30
QT-2003,1,PN-18,12,740,2027-01-15,Net 30
"""
SAMPLE_PO = [
    ("PO-9001", "QT-2001", "1", "PN-44", "10", "1250", "2026-12-22", "Net 30"),
    ("PO-9001", "QT-2001", "2", "PN-18", "8", "740", "2026-12-29", "Net 30"),
    ("PO-9001", "QT-2001", "3", "PN-71", "12", "1480", "2027-01-05", "Net 30"),
    ("PO-9002", "QT-2002", "1", "PN-71", "5", "1480", "2027-01-12", "Net 30"),
    ("PO-9002", "QT-2002", "2", "PN-44", "6", "1250", "2027-01-08", "Net 30"),
    ("PO-9003", "QT-2003", "1", "PN-18", "5", "740", "2027-01-15", "Net 30"),
    ("PO-9003", "QT-2003", "2", "PN-18", "7", "740", "2027-01-15", "Net 30"),
]


def rows(path):
    with open(path, encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def gts():
    return {p.stem: json.loads(p.read_text(encoding="utf-8")) for p in (DATA / "ground_truth").glob("*.json")}


def test_baseline_is_the_client_sample():
    assert (DATA / "sales_data" / "sales_orders_baseline.csv").read_text(encoding="utf-8").replace("\r\n", "\n") == SAMPLE_SO
    got = [tuple(r[k] for k in ("po_id", "quote_id", "line_no", "part_no", "qty", "unit_price", "requested_date", "terms"))
           for r in rows(DATA / "po_lines.csv") if r["set"] == "baseline"]
    assert got == SAMPLE_PO


def test_sales_orders_superset_of_sample_and_well_formed():
    so = rows(DATA / "sales_data" / "sales_orders.csv")
    assert list(so[0].keys()) == ["quote_id", "line_no", "part_no", "qty", "unit_price", "requested_date", "terms"]
    keys = [(r["quote_id"], r["line_no"]) for r in so]
    assert len(keys) == len(set(keys))
    sample = {tuple(l.split(",")) for l in SAMPLE_SO.strip().split("\n")[1:]}
    assert sample <= {tuple(r.values()) for r in so}


def test_every_file_has_ground_truth_and_manifest_hash_matches():
    manifest = {r["file"]: r for r in rows(DATA / "manifest.csv")}
    for name, gt in gts().items():
        assert gt["file"] in manifest, name
        f = DATA / gt["file"]
        assert hashlib.sha256(f.read_bytes()).hexdigest() == manifest[gt["file"]]["sha256"]
    assert {r["expected_intake"] for r in manifest.values()} >= {"ACCEPT", "REJECT", "DUPLICATE"}


def test_po_lines_match_ground_truth_lines():
    by_file = defaultdict(list)
    for r in rows(DATA / "po_lines.csv"):
        by_file[r["file"]].append(r)
    for name, gt in gts().items():
        fname = Path(gt["file"]).name
        assert len(by_file[fname]) == len(gt["lines"]), name
        vals = {(f["row"], f["field"]): f["value"] for f in gt["fields"] if "row" in f}
        for r in by_file[fname]:
            i = int(r["line_no"])
            assert vals[(i, "part_no")] == r["part_no"], (name, i)
            assert vals[(i, "qty")] == int(r["qty"]), (name, i)
            assert float(vals[(i, "unit_price")]) == float(r["unit_price"]), (name, i)
            assert vals[(i, "requested_date")] == r["requested_date"], (name, i)


def test_expected_files_reference_real_pos_and_lines():
    gt_files = {Path(g["file"]).name: g for g in gts().values()}
    for r in rows(DATA / "expected" / "expected_matches.csv"):
        assert r["file"] in gt_files
        assert 1 <= int(r["po_line"]) <= len(gt_files[r["file"]]["lines"])
    for r in rows(DATA / "expected" / "expected_exceptions.csv"):
        gt = gt_files[r["file"]]
        assert r["exception_type"] in {e["exception_type"] for e in gt["expected_exceptions"]}
        assert r["severity"] in ("INFO", "WARN", "ERROR")
        assert r["expected_resolution"] or r["severity"] == "INFO"
    assert sum(len(g["expected_exceptions"]) for g in gt_files.values()) == len(rows(DATA / "expected" / "expected_exceptions.csv"))


def test_expected_orders_tie_out_with_sales_orders():
    so = {(r["quote_id"], r["line_no"]): r for r in rows(DATA / "sales_data" / "sales_orders.csv")}
    totals = defaultdict(float)
    order_total = {}
    for r in rows(DATA / "expected" / "expected_orders.csv"):
        s = so[(r["quote_id"], r["so_line"])]
        assert s["part_no"] == r["part_no"] and s["qty"] == r["so_qty"] and s["unit_price"] == r["so_price"]
        line = int(r["order_qty"]) * float(r["order_price"])
        assert abs(line - float(r["line_total"])) < 0.005
        totals[r["quote_id"]] += line
        order_total[r["quote_id"]] = float(r["order_total"])
    for q, t in totals.items():
        assert abs(t - order_total[q]) < 0.005, q


def test_every_scenario_is_in_the_key_and_blocked_pos_have_no_order():
    exc = rows(DATA / "expected" / "expected_exceptions.csv")
    blocked = {r["po_id"] for r in exc if r["exception_type"] in ("QUOTE_NOT_FOUND", "DUPLICATE_PO")}
    ordered = {src.split("#")[0] for r in rows(DATA / "expected" / "expected_orders.csv") for src in r["source_po_lines"].split("+") if src}
    # PO-9101 is ordered once (the original); the resend is blocked as a duplicate.
    assert "PO-9112" in blocked and "PO-9112" not in ordered
    assert ordered >= {"PO-9001", "PO-9002", "PO-9003", "PO-9101", "PO-9113"}
    codes = {r["exception_type"] for r in exc}
    assert codes >= {"QTY_CHANGED", "PRICE_CHANGED", "DATE_CHANGED", "TERMS_CHANGED", "SPLIT", "REORDERED", "PART_NOT_ON_ORDER",
                     "PART_NO_NEAR_MATCH", "SO_LINE_NOT_ORDERED", "QUOTE_NOT_FOUND", "QUOTE_NOT_REFERENCED", "DUPLICATE_PO",
                     "AMBIGUOUS_CHARACTER", "CORRECTION_ON_PO", "DITTO_MARK", "VALUE_NORMALIZED"}


def test_baseline_expected_results_match_the_client_sample_story():
    m = {(r["po_id"], r["po_line"]): r for r in rows(DATA / "expected" / "expected_matches.csv")}
    assert m[("PO-9001", "2")]["results"] == "QTY_CHANGED;DATE_CHANGED"
    assert m[("PO-9001", "1")]["results"] == m[("PO-9001", "3")]["results"] == "MATCH"
    assert m[("PO-9002", "1")]["flags"] == m[("PO-9002", "2")]["flags"] == "REORDERED"
    assert m[("PO-9003", "1")]["flags"] == m[("PO-9003", "2")]["flags"] == "SPLIT"
    assert m[("PO-9003", "1")]["results"] == "MATCH"
