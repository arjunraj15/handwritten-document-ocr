"""Phase 4 rules engine. The exit check: all 14 sheets, from ground truth (no OCR), must give
exactly the exceptions in expected_exceptions.csv."""
import csv
import json
from datetime import date
from pathlib import Path

import pytest

from app.connectors.jobdata.importer import import_batch
from app.connectors.jobdata.lookup import load_view
from app.reconcile.engine import reconcile, split_duplicates
from app.reconcile.model import (
    AMBIGUOUS,
    UNSURE,
    JobFacts,
    OpFact,
    RowIn,
    ScanFact,
    SheetIn,
    Val,
)
from app.reconcile.sources import JobDataFinder, sheet_from_ground_truth

DATA = Path(__file__).resolve().parents[2] / "synthetic_data" / "poc1_billing_reconciliation"
RECEIVED = date(2026, 12, 12)


def _expected() -> set[tuple]:
    with open(DATA / "expected" / "expected_exceptions.csv", encoding="utf-8") as f:
        return {
            (r["file"], r["job_no"], int(r["row"]) if r["row"] else None, int(r["op_seq"]) if r["op_seq"] else None,
             r["field"], r["exception_type"], r["severity"])
            for r in csv.DictReader(f)
        }


@pytest.fixture
def snapshot(db):
    batch = import_batch(db, [(p.name, p.read_bytes()) for p in sorted((DATA / "job_data").glob("*.csv"))])
    return JobDataFinder(db, batch.id), load_view(db, batch)


def test_answer_key_matches_exactly(snapshot):
    finder, view = snapshot
    got = set()
    for p in sorted((DATA / "ground_truth").glob("routing_*.json")):
        sheet = sheet_from_ground_truth(json.loads(p.read_text(encoding="utf-8")), RECEIVED)
        for f in reconcile(sheet, finder, view.suggest):
            got.add((sheet.file, f.job_no, f.row, f.op_seq, f.field, f.code, f.severity))
    want = _expected()
    assert got - want == set(), "unexpected exceptions"
    assert want - got == set(), "missed exceptions"
    assert len(got) == 20


def test_clean_sheets_raise_nothing(snapshot):
    finder, view = snapshot
    for job in ("48180", "48203"):
        gt = json.loads((DATA / "ground_truth" / f"routing_{job}.json").read_text(encoding="utf-8"))
        assert reconcile(sheet_from_ground_truth(gt, RECEIVED), finder, view.suggest) == []


def test_job_not_found_suggests_and_stops(snapshot):
    finder, view = snapshot
    gt = json.loads((DATA / "ground_truth" / "routing_48210.json").read_text(encoding="utf-8"))
    found = reconcile(sheet_from_ground_truth(gt, RECEIVED), finder, view.suggest)
    assert [f.code for f in found] == ["JOB_NOT_FOUND"]
    assert found[0].suggested_value == "48201" and "two digits swapped" in found[0].message


# ---------------------------------------------------------------------------------------
# Single rules, on hand-built sheets
# ---------------------------------------------------------------------------------------
def _row(row, op, d="2026-12-09", who="DK", h=1.0, good=10, scrap=0, worked=True, doubts=None):
    def v(x, name):
        return Val(x, "" if x is None else str(x), set((doubts or {}).get(name, ())))
    return RowIn(row, v(op, "op_seq"), v(d, "date"), v(who, "operator"), v(h, "hours"), v(good, "qty_good"),
                 v(scrap, "qty_scrap"), worked)


def _job(ops=(10, 20), scans=(), est=None):
    return JobFacts("50001", "P-1", 10, {o: OpFact(o, None, None, (est or {}).get(o)) for o in ops},
                    [ScanFact(f"S{i}", op, None, "DK", h, q, 0) for i, (op, h, q) in enumerate(scans)])


def _run(rows, job):
    return reconcile(SheetIn("t.jpg", Val("50001", "50001"), "P-1", 10, rows), lambda n: job if n == "50001" else None)


def _codes(found):
    return sorted((f.code, f.row) for f in found)


def test_hours_within_tolerance_is_not_a_mismatch():
    job = _job(scans=[(10, 1.0, 10), (20, 2.0, 10)])
    assert _run([_row(1, 10, h=1.04), _row(2, 20, h=2.0)], job) == []
    assert _codes(_run([_row(1, 10, h=1.5), _row(2, 20, h=2.0)], job)) == [("HOURS_MISMATCH", 1)]


def test_split_over_days_sums_hours_and_qty():
    job = _job(ops=(10,), scans=[(10, 4.0, 2), (10, 3.5, 2)])
    found = _run([_row(1, 10, h=4.0, good=2), _row(2, 10, d="2026-12-10", h=3.5, good=2)], job)
    assert _codes(found) == [("MULTI_DAY_SPLIT", 1)]


def test_duplicate_is_billed_once():
    rows = [_row(1, 10, h=4.0), _row(2, 10, h=4.0)]
    kept, dupes = split_duplicates(rows)
    assert [r.row for r in kept] == [1] and [(d.row, first.row) for d, first in dupes] == [(2, 1)]
    job = _job(ops=(10,), scans=[(10, 4.0, 10)])
    assert _codes(_run(rows, job)) == [("DUPLICATE_ENTRY", 2)]  # and no HOURS_MISMATCH for 8.0 vs 4.0


def test_implausible_hours():
    job = _job(ops=(10, 20), scans=[(10, 2.6, 10), (20, 0.2, 10)], est={10: 3.0, 20: 5.0})
    found = _run([_row(1, 10, h=26.0), _row(2, 20, h=0.2)], job)
    assert _codes(found) == [("HOURS_MISMATCH", 1), ("IMPLAUSIBLE_HOURS", 1), ("IMPLAUSIBLE_HOURS", 2)]


def test_missed_scan_missing_on_routing_and_unknown_op():
    job = _job(ops=(10, 20, 30), scans=[(10, 1.0, 10), (30, 2.5, 10)])
    rows = [_row(1, 10), _row(2, 20, h=3.0), _row(3, 30, d=None, who=None, h=None, good=None, scrap=None, worked=False),
            _row(4, 55, h=1.5)]
    assert _codes(_run(rows, job)) == [("MISSED_SCAN", 2), ("MISSING_IN_JOB_DATA", 4), ("MISSING_ON_ROUTING", 3)]


def test_blank_hours_on_a_worked_row():
    job = _job(ops=(10,), scans=[(10, 3.0, 10)])
    found = _run([_row(1, 10, h=None)], job)
    assert _codes(found) == [("MISSING_VALUE", 1)] and found[0].suggested_value == "3"


def test_reading_doubts_become_exceptions():
    job = _job(ops=(10, 20), scans=[(10, 1.0, 10), (20, 1.0, 10)])
    found = _run([_row(1, 10, doubts={"qty_good": {AMBIGUOUS}}), _row(2, 20, doubts={"operator": {UNSURE}})], job)
    assert _codes(found) == [("AMBIGUOUS_CHARACTER", 1), ("UNCERTAIN_READING", 2)]


# ---------------------------------------------------------------------------------------
# Stored exceptions and the API
# ---------------------------------------------------------------------------------------
def test_exceptions_api(db, settings):
    import io

    from fastapi.testclient import TestClient

    from app.main import app
    from app.models import Document
    from app.ocr import OcrPipeline
    from app.worker import claim_next, process_document
    from conftest import FakeEngine, make_routing_page

    client = TestClient(app)
    csvs = [("files", (p.name, p.read_bytes(), "text/csv")) for p in sorted((DATA / "job_data").glob("*.csv"))]
    data, raw = make_routing_page()  # job 48213, op 20 hours struck through, row 3 faint
    doc_id = client.post("/api/v1/documents", files={"file": ("r.png", io.BytesIO(data), "image/png")}).json()["id"]
    process_document(db, claim_next(db, settings), OcrPipeline(FakeEngine(raw), settings), settings)
    first = client.get(f"/api/v1/documents/{doc_id}/exceptions").json()
    assert first["reconciled"] is False and first["reason"] == "no job data imported yet"

    batch1 = client.post("/api/v1/job-data/import", files=csvs).json()["id"]
    r = client.get(f"/api/v1/documents/{doc_id}/exceptions").json()
    assert r["reconciled"] and r["batch_id"] == batch1
    codes = {(e["code"], e["row"]) for e in r["items"]}
    assert ("CORRECTION_ON_SHEET", 2) in codes and ("LOW_CONTRAST_INK", 3) in codes  # row 2 hours struck through
    assert ("MISSING_ON_ROUTING", None) in codes  # OP 90 has scans but is not on this test sheet
    assert r["counts"]["WARN"] >= 2 and all(e["cell_ids"] for e in r["items"] if e["row"])

    report = client.get("/api/v1/exceptions").json()
    assert {e["file"] for e in report} == {"r.png"} and len(report) == len(r["items"])
    assert all(e["severity"] == "ERROR" for e in client.get("/api/v1/exceptions?severity=error").json())
    text = client.get("/api/v1/exceptions.csv").text.lstrip("\ufeff")
    assert text.startswith("exception_id,file,job_no,row,op_seq,field,sheet_value,job_data_value,exception_type")

    # newer job data: the sheet is compared again when next looked at
    batch2 = client.post("/api/v1/job-data/import", files=csvs).json()["id"]
    assert client.get(f"/api/v1/documents/{doc_id}/exceptions").json()["batch_id"] == batch2
    assert client.post("/api/v1/reconciliation/run").json()["documents"] == 1

    # a sheet finished after job data exists is reconciled by the worker straight away
    # the same file again is refused, so one scan can't be billed twice
    dup = client.post("/api/v1/documents", files={"file": ("again.png", io.BytesIO(data), "image/png")})
    assert dup.status_code == 409 and "r.png" in dup.json()["detail"]
    doc2 = client.post("/api/v1/documents", files={"file": ("r2.png", io.BytesIO(data + b"\0"), "image/png")}).json()["id"]
    process_document(db, claim_next(db, settings), OcrPipeline(FakeEngine(raw), settings), settings)
    db.expire_all()
    assert db.get(Document, uuid_(doc2)).exception_count == len(r["items"])

    # a copy that is already stored (same bytes) is held at zero and can't be approved
    from sqlalchemy import inspect as sa_inspect

    orig = db.get(Document, uuid_(doc_id))
    clone = Document(**{c.key: getattr(orig, c.key) for c in sa_inspect(Document).mapper.column_attrs
                        if c.key not in ("id", "created_at")}, id=uuid_("00000000-0000-0000-0000-000000000009"))
    clone.filename = "copy.png"
    db.add(clone)
    db.commit()
    sheets = {s["file"]: s for s in client.get("/api/v1/billing").json()}
    assert sheets["copy.png"]["duplicate_of"] == "r.png" and not sheets["copy.png"]["can_approve"]
    assert all(ln["status"] == "HOLD" and ln["approved_hours"] == 0 and not ln["billable"] for ln in sheets["copy.png"]["lines"])
    assert sheets["r.png"]["duplicate_of"] is None
    r409 = client.post(f"/api/v1/documents/{clone.id}/approve", json={"reviewer": "Billing Reviewer", "comment": "x"})
    assert r409.status_code == 409 and "duplicate" in r409.json()["detail"]

    # hours to bill with no rate on the rate card: flagged, never READY, can't be approved
    from unittest.mock import patch

    with patch("app.reconcile.review.load_rates", return_value={}), patch("app.routers.review.load_rates", return_value={}):
        s = {x["file"]: x for x in client.get("/api/v1/billing").json()}["r.png"]
        priced = [ln for ln in s["lines"] if ln["approved_hours"] > 0]
        assert priced and s["unpriced"] and not s["can_approve"]
        assert all("NO_RATE" in ln["exception_codes"] and ln["status"] != "READY" and not ln["billable"] for ln in priced)


def uuid_(s):
    import uuid

    return uuid.UUID(s)


def test_corrected_hours_are_not_compared_until_confirmed():
    from app.reconcile.model import CORRECTION

    job = _job(ops=(10,), scans=[(10, 5.0, 10)])
    found = _run([_row(1, 10, h=455.0, doubts={"hours": {CORRECTION}})], job)  # "4.5 5.0" read as one number
    assert _codes(found) == [("CORRECTION_ON_SHEET", 1)]


def test_unreadable_value_is_not_reported_as_missing():
    job = _job(ops=(10,), scans=[(10, 5.5, 10)])
    row = _row(1, 10, h=None)
    row.hours.text = "S.5"
    found = _run([row], job)
    assert _codes(found) == [("UNCERTAIN_READING", 1)] and found[0].sheet_value == "S.5"
