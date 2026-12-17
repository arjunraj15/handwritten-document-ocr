"""Phase 5 review API: named decisions, audit history, sheet approval, billing exports."""
import io
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.main import app
from app.models import SheetCell
from app.ocr import OcrPipeline
from app.worker import claim_next, process_document
from conftest import FakeEngine, make_routing_page

DATA = Path(__file__).resolve().parents[2] / "synthetic_data" / "poc1_billing_reconciliation"
WHO = "Billing Reviewer"


@pytest.fixture
def sheet(db, settings):
    client = TestClient(app)
    csvs = [("files", (p.name, p.read_bytes(), "text/csv")) for p in sorted((DATA / "job_data").glob("*.csv"))]
    assert client.post("/api/v1/job-data/import", files=csvs).status_code == 201
    data, raw = make_routing_page()  # job 48213: row 2 hours struck through, row 3 faint, OP 90 missing
    doc_id = client.post("/api/v1/documents", files={"file": ("r.png", io.BytesIO(data), "image/png")}).json()["id"]
    process_document(db, claim_next(db, settings), OcrPipeline(FakeEngine(raw), settings), settings)
    return client, doc_id


def _queue(client, **params):
    return client.get("/api/v1/review/queue", params=params).json()


def _decide(client, exc_id, action, value=None, comment="checked against the scan", reviewer=WHO):
    return client.post(f"/api/v1/exceptions/{exc_id}/decision",
                       json={"reviewer": reviewer, "action": action, "value": value, "comment": comment})


def test_decisions_are_validated(sheet):
    client, _ = sheet
    assert client.get("/api/v1/reviewers").json() == ["Billing Reviewer"]
    item = next(i for i in _queue(client) if i["field"] == "hours" and i["row"])
    assert _decide(client, item["id"], "accept_sheet", reviewer="Somebody").status_code == 422
    assert _decide(client, item["id"], "accept_sheet", comment="  ").status_code == 422
    r = _decide(client, item["id"], "correct", value="five")
    assert r.status_code == 422 and "not a valid hours" in r.json()["detail"]
    assert _decide(client, item["id"], "correct").status_code == 422  # no value


def test_review_to_approval_and_billing(sheet):
    client, doc_id = sheet
    queue = _queue(client)
    assert queue and all(i["state"] == "open" for i in queue)
    sev = [i["severity"] for i in queue]
    assert sev == sorted(sev, key={"ERROR": 0, "WARN": 1, "INFO": 2}.get)

    r = client.post(f"/api/v1/documents/{doc_id}/approve", json={"reviewer": WHO})
    assert r.status_code == 409 and "still open" in r.json()["detail"]

    for i in queue:
        if i["code"] == "MISSING_ON_ROUTING":
            assert _decide(client, i["id"], "accept_job_data").status_code == 201
        elif i["code"] == "CORRECTION_ON_SHEET":
            assert _decide(client, i["id"], "correct", value="4.0", comment="old value crossed out; 4.0 per scan").status_code == 201
        else:
            assert _decide(client, i["id"], "accept_sheet").status_code == 201
    assert _queue(client) == []
    decided = _queue(client, state="decided")
    assert {i["state"] for i in decided} <= {"accepted", "corrected"} and all(i["decision"]["reviewer"] == WHO for i in decided)

    review = client.get(f"/api/v1/documents/{doc_id}/review").json()
    assert review["open"] == 0 and review["can_approve"] and review["approved_by"] is None
    lines = {ln["op_seq"]: ln for ln in review["lines"]}
    assert lines[20]["approved_hours"] == 4.0  # the reviewer's corrected value
    assert lines[90]["approved_hours"] == 1.5 and lines[90]["sheet_hours"] == 0  # from the time scan, accepted
    assert all(ln["status"] == "READY" and not ln["billable"] for ln in review["lines"])

    r = client.post(f"/api/v1/documents/{doc_id}/approve", json={"reviewer": WHO, "comment": "ok to bill"})
    assert r.status_code == 201 and r.json()["approved_by"] == WHO
    assert all(ln["billable"] for ln in r.json()["lines"])
    assert lines[20]["amount"] == pytest.approx(4.0 * 78)  # BENCH rate

    # reopening one decision puts it back in the queue and the approval lapses
    target = next(i for i in decided if i["code"] == "CORRECTION_ON_SHEET")
    assert _decide(client, target["id"], "reopen", comment="second look").status_code == 201
    assert [i["id"] for i in _queue(client)] == [target["id"]]
    review = client.get(f"/api/v1/documents/{doc_id}/review").json()
    assert review["approved_by"] is None and not any(ln["billable"] for ln in review["lines"])
    hist = client.get(f"/api/v1/exceptions/{target['id']}/history").json()
    assert [h["action"] for h in hist] == ["reopen", "correct"] and hist[1]["new_value"] == "4.0"
    assert hist[1]["old_value"] and hist[1]["comment"].startswith("old value crossed out")

    # hold: the line is HOLD and the sheet cannot be approved
    assert _decide(client, target["id"], "hold", comment="ask the shop").status_code == 201
    review = client.get(f"/api/v1/documents/{doc_id}/review").json()
    assert {ln["op_seq"]: ln["status"] for ln in review["lines"]}[20] == "HOLD" and not review["can_approve"]
    assert client.post(f"/api/v1/documents/{doc_id}/approve", json={"reviewer": WHO}).status_code == 409


def test_reviewer_picks_the_job(sheet, db):
    client, doc_id = sheet
    cell = db.scalars(select(SheetCell).where(SheetCell.field == "job_no")).first()
    cell.text = "48123"  # a number that is not in the job data
    db.commit()
    client.post("/api/v1/reconciliation/run")
    jnf = next(i for i in _queue(client) if i["code"] == "JOB_NOT_FOUND")
    assert jnf["suggested_value"] == "48213"  # two digits swapped
    assert _decide(client, jnf["id"], "accept_sheet").status_code == 422  # can't bill a job that doesn't exist
    assert _decide(client, jnf["id"], "correct", value="99999").status_code == 422
    assert _decide(client, jnf["id"], "accept_job_data", comment="part and qty match 48213").status_code == 201

    review = client.get(f"/api/v1/documents/{doc_id}/review").json()
    assert review["job"] == "48213 (sheet says 48123)"
    assert {ln["job"] for ln in review["lines"]} == {"48213 (sheet says 48123)"}
    codes = {i["code"] for i in _queue(client)}
    assert "JOB_NOT_FOUND" not in codes and "CORRECTION_ON_SHEET" in codes  # rows now reconciled vs 48213


def test_exports(sheet):
    from openpyxl import load_workbook

    client, _ = sheet
    text = client.get("/api/v1/billing.csv").text.lstrip("﻿")
    assert text.startswith("job_no,op_seq,work_center,sheet_hours,job_data_hours,approved_hours,rate_per_hour,amount_usd")
    assert ",48213," not in text.splitlines()[0] and "\r\n48213,10,SAW," in "\r\n" + text
    assert client.get("/api/v1/review/exceptions.csv").text.lstrip("﻿").startswith("file,job_no,row,op_seq")
    wb = load_workbook(io.BytesIO(client.get("/api/v1/review/report.xlsx").content))
    assert wb.sheetnames == ["Exceptions", "Billing"]
    billing = list(wb["Billing"].values)
    assert billing[0][0] == "job_no" and billing[1][0] == "48213" and isinstance(billing[1][3], (int, float))
