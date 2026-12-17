"""POC 2, Phase 3: getting purchase orders in (upload and the PO folder), kept apart from POC 1's sheets."""
import csv
import io
import shutil
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.config import get_settings
from app.main import app

DATA = Path(__file__).resolve().parents[2] / "synthetic_data" / "poc2_po_matching"
pytestmark = pytest.mark.skipif(not DATA.exists(), reason="synthetic_data/poc2_po_matching not generated")
WHO = "Order Reviewer"


@pytest.fixture
def inbox(tmp_path):
    """A flat PO folder holding every PO scan (all sets) and every intake edge case."""
    folder = tmp_path / "inbox-po"
    folder.mkdir()
    for sub in ("purchase_orders", "holdout/purchase_orders", "intake_edge_cases"):
        for p in (DATA / sub).iterdir():
            shutil.copy2(p, folder / p.name)
    return folder


def _client(folder):
    settings = get_settings().model_copy(update={"po_intake_dir": folder})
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
    status = client.get("/api/v1/purchase-orders/intake/status").json()
    assert status["available"] and len(status["waiting"]) == len(_manifest()) and status["rejected_earlier"] == []
    assert client.post("/api/v1/purchase-orders/intake/sync", json={"triggered_by": "Somebody"}).status_code == 422

    run = client.post("/api/v1/purchase-orders/intake/sync", json={"triggered_by": WHO}).json()
    got = {r["file"]: r["result"] for r in run["results"]}
    want = {f: ("REJECT" if exp == "REJECT_OR_FAIL" else exp) for f, exp in _manifest().items()}
    assert got == want
    reasons = {r["file"]: r["reason"] for r in run["results"]}
    assert reasons["scan_0117.tiff"] == "empty file" and reasons["PO-9107_notes.jpg"] == "not a valid image"
    assert run["new"] == 28 and run["duplicates"] == 1 and run["rejected"] == 3

    # every accepted file is a queued purchase order
    pos = client.get("/api/v1/purchase-orders", params={"limit": 100}).json()
    assert pos["total"] == 28 and {d["status"] for d in pos["items"]} == {"pending"}
    assert {d["document_type"] for d in pos["items"]} == {"purchase_order"}

    again = client.post("/api/v1/purchase-orders/intake/sync", json={"triggered_by": WHO}).json()
    assert again["new"] == 0 and again["duplicates"] == 29 and again["rejected"] == 3  # nothing is imported twice
    assert [r["id"] for r in client.get("/api/v1/purchase-orders/intake/runs").json()] == [again["id"], run["id"]]


def test_purchase_orders_stay_out_of_poc1(inbox):
    client = _client(inbox)
    client.post("/api/v1/purchase-orders/intake/sync", json={"triggered_by": WHO})
    assert client.get("/api/v1/documents").json()["total"] == 0                      # POC 1 / workbench list
    assert client.get("/api/v1/documents", params={"document_type": "purchase_order"}).json()["total"] == 28
    assert client.get("/api/v1/intake/runs").json() == []                             # POC 1 sync history
    assert client.get("/api/v1/intake/status").json()["last_run"] is None
    m = client.get("/api/v1/metrics/poc1").json()
    assert sum(m["queue"].values()) == 0 and m["routing_sheets"]["total"] == 0


def test_upload_one_po_and_validation():
    client = TestClient(app)
    path = DATA / "purchase_orders" / "PO-9001.jpg"
    r = client.post("/api/v1/purchase-orders", files={"file": ("PO-9001.jpg", path.read_bytes(), "image/jpeg")})
    assert r.status_code == 202, r.text
    d = r.json()
    assert d["document_type"] == "purchase_order" and d["status"] == "pending"
    assert client.get(f"/api/v1/purchase-orders/{d['id']}").json()["filename"] == "PO-9001.jpg"
    assert client.get(f"/api/v1/documents/{d['id']}/image").status_code == 200  # the viewer reuses the document image

    for name, data, code in [("e.tiff", b"", 400), ("n.jpg", b"not an image", 415)]:
        assert client.post("/api/v1/purchase-orders", files={"file": (name, io.BytesIO(data), "image/jpeg")}).status_code == code
    cut = path.read_bytes()
    assert client.post("/api/v1/purchase-orders", files={"file": ("c.jpg", cut[: len(cut) * 2 // 5], "image/jpeg")}).status_code == 415
    # a routing sheet id is not a purchase order
    assert client.get("/api/v1/purchase-orders/00000000-0000-0000-0000-000000000000").status_code == 404
