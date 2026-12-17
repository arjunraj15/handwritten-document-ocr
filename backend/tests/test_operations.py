"""Phase 6: watched-folder intake (checked against manifest.csv), metrics and the audit log."""
import csv
import io
import shutil
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.config import get_settings
from app.main import app
from app.metrics import _review_minutes

DATA = Path(__file__).resolve().parents[2] / "synthetic_data" / "poc1_billing_reconciliation"
WHO = "Billing Reviewer"


@pytest.fixture
def inbox(tmp_path):
    """A flat watched folder holding every routing sheet and every intake edge case."""
    folder = tmp_path / "inbox"
    folder.mkdir()
    for sub in ("routing_sheets", "intake_edge_cases"):
        for p in (DATA / sub).iterdir():
            shutil.copy2(p, folder / p.name)
    return folder


def _client(folder, move=False):
    base = get_settings()
    settings = base.model_copy(update={"intake_dir": folder, "intake_move_files": move})
    app.dependency_overrides[get_settings] = lambda: settings
    return TestClient(app)


@pytest.fixture(autouse=True)
def _reset_overrides():
    yield
    app.dependency_overrides.clear()


def _manifest():
    with open(DATA / "manifest.csv", encoding="utf-8") as f:
        return {Path(r["file"]).name: r["expected_intake"] for r in csv.DictReader(f)}


def test_sync_matches_the_manifest(inbox):
    client = _client(inbox)
    status = client.get("/api/v1/intake/status").json()
    assert status["available"] and len(status["waiting"]) == 18 and status["rejected_earlier"] == []
    assert client.post("/api/v1/intake/sync", json={"triggered_by": "Somebody"}).status_code == 422

    run = client.post("/api/v1/intake/sync", json={"triggered_by": WHO}).json()
    got = {r["file"]: r["result"] for r in run["results"]}
    want = {f: ("REJECT" if exp == "REJECT_OR_FAIL" else exp) for f, exp in _manifest().items()}
    assert got == want
    reasons = {r["file"]: r["reason"] for r in run["results"]}
    assert reasons["scan_0091.tiff"] == "empty file"
    assert reasons["routing_48242.jpg"] == "not a valid image"
    assert "incomplete" in reasons["routing_48240.jpg"]  # truncated JPEG: passes the header check, fails decode
    assert (run["found"], run["new"], run["duplicates"], run["rejected"]) == (18, 14, 1, 3)
    assert all(p.exists() for p in inbox.iterdir())  # read-only by default: nothing moved

    docs = client.get("/api/v1/documents", params={"limit": 100}).json()["items"]
    assert len(docs) == 14 and all(d["status"] == "pending" for d in docs)
    again = client.post("/api/v1/intake/sync", json={"triggered_by": WHO}).json()
    assert again["new"] == 0 and again["duplicates"] == 15 and again["rejected"] == 3
    status = client.get("/api/v1/intake/status").json()
    assert status["waiting"] == []  # everything is imported or known to be broken
    assert sorted(status["rejected_earlier"]) == ["routing_48240.jpg", "routing_48242.jpg", "scan_0091.tiff"]
    assert len(client.get("/api/v1/intake/runs").json()) == 2


def test_sync_can_move_files(inbox):
    client = _client(inbox, move=True)
    run = client.post("/api/v1/intake/sync", json={"triggered_by": WHO}).json()
    moved = {r["file"]: r["moved_to"] for r in run["results"]}
    assert moved["scan_0091.tiff"] == "failed/scan_0091.tiff"
    assert moved["routing_48180.jpg"] == "processed/routing_48180.jpg"
    assert not any(p.is_file() for p in inbox.iterdir())
    assert len(list((inbox / "processed").iterdir())) == 15 and len(list((inbox / "failed").iterdir())) == 3


def test_upload_rejects_truncated_image():
    client = TestClient(app)
    data = (DATA / "intake_edge_cases" / "routing_48240.jpg").read_bytes()
    r = client.post("/api/v1/documents", files={"file": ("t.jpg", io.BytesIO(data), "image/jpeg")})
    assert r.status_code == 415 and "incomplete" in r.json()["detail"]


def test_unconfigured_folder():
    client = _client(None)
    s = client.get("/api/v1/intake/status").json()
    assert s["available"] is False and s["reason"] == "INTAKE_DIR is not set"
    assert client.post("/api/v1/intake/sync", json={"triggered_by": WHO}).status_code == 409


def test_review_minutes():
    t = datetime(2026, 12, 17, 9, 0, tzinfo=timezone.utc)
    assert _review_minutes([]) is None
    assert _review_minutes([t]) == 1.0
    # 2 min between decisions counts; a 2-hour coffee break counts as 10 min at most
    assert _review_minutes([t, t + timedelta(minutes=2), t + timedelta(hours=2)]) == 1 + 2 + 10


def test_metrics_and_audit(db, settings):
    from app.ocr import OcrPipeline
    from app.worker import claim_next, process_document
    from conftest import FakeEngine, make_routing_page

    client = TestClient(app)
    csvs = [("files", (p.name, p.read_bytes(), "text/csv")) for p in sorted((DATA / "job_data").glob("*.csv"))]
    client.post("/api/v1/job-data/import", files=csvs, data={"note": "test export"})
    data, raw = make_routing_page()
    doc_id = client.post("/api/v1/documents", files={"file": ("r.png", io.BytesIO(data), "image/png")}).json()["id"]
    process_document(db, claim_next(db, settings), OcrPipeline(FakeEngine(raw), settings), settings)

    m = client.get("/api/v1/metrics/poc1").json()
    assert m["routing_sheets"]["completed"] == 1 and m["routing_sheets"]["today"] == 1
    assert m["awaiting_review"]["sheets"] == 1 and m["exceptions"]["open"] >= 1
    assert m["exceptions"]["reviewed_share"] == 0 and m["review"]["avg_minutes_per_sheet"] is None
    assert 0 < m["values"]["auto_matched_share"] < 1 and m["writes_to_business_system"] == 0
    assert m["hours_saved"]["baseline_is_assumption"] is True

    for item in client.get("/api/v1/review/queue").json():
        client.post(f"/api/v1/exceptions/{item['id']}/decision",
                    json={"reviewer": WHO, "action": "hold" if item["field"] != "hours" else "accept_job_data"
                          if item["job_data_value"] and not item["job_data_value"].startswith("(") else "accept_sheet",
                          "comment": "test"})
    m = client.get("/api/v1/metrics/poc1").json()
    assert m["exceptions"]["reviewed_share"] == 1 and m["exceptions"]["open"] == 0
    assert m["review"]["active_reviewers_28d"] == 1
    assert m["review"]["avg_minutes_per_sheet"] is None  # not approved yet, and fewer than 5 sheets
    assert m["hours_saved"]["share"] is None

    log = client.get("/api/v1/audit").json()
    kinds = [e["kind"] for e in log]
    assert "decision" in kinds and "job_data" in kinds
    first = next(e for e in log if e["kind"] == "decision")
    assert first["user"] == WHO and first["note"] == "test" and "r.png" in first["source"]
    assert client.get("/api/v1/audit.csv").text.lstrip("﻿").startswith("at,user,kind,action,value,source")
