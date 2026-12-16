import io
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.main import app
from app.models import Document, DocumentStatus
from app.services.ocr import OcrPipeline
from app.worker import claim_next, process_document

from conftest import FakeEngine, make_page


@pytest.fixture
def client():
    return TestClient(app)


def _upload(client, data=None, name="sheet.png"):
    data = make_page()[0] if data is None else data
    return client.post("/api/v1/documents", files={"file": (name, io.BytesIO(data), "image/png")})


def test_health_and_ready(client):
    assert client.get("/health").json() == {"status": "ok"}
    assert client.get("/ready").status_code == 200


def test_upload_rejects_non_image(client):
    r = _upload(client, b"%PDF-1.4 not an image", "x.png")
    assert r.status_code == 415


def test_upload_rejects_empty_and_oversize(client, settings, monkeypatch):
    assert _upload(client, b"").status_code == 400
    monkeypatch.setattr(type(settings), "max_upload_bytes", property(lambda self: 10))
    assert _upload(client).status_code == 413


def test_upload_queue_list_get_delete(client):
    r = _upload(client)
    assert r.status_code == 202
    doc = r.json()
    assert doc["status"] == "pending" and doc["width"] == 900

    page = client.get("/api/v1/documents").json()
    assert page["total"] == 1
    assert client.get("/api/v1/documents?status=completed").json()["total"] == 0

    assert client.get(f"/api/v1/documents/{doc['id']}").json()["lines"] == []
    assert client.get(f"/api/v1/documents/{doc['id']}/image").status_code == 200
    assert client.post(f"/api/v1/documents/{doc['id']}/retry").status_code == 409

    assert client.delete(f"/api/v1/documents/{doc['id']}").status_code == 204
    assert client.get(f"/api/v1/documents/{doc['id']}").status_code == 404


def test_worker_processes_document(client, db, settings):
    data, raw = make_page()
    doc_id = _upload(client, data).json()["id"]
    pipeline = OcrPipeline(FakeEngine(raw), settings)

    doc = claim_next(db, settings)
    assert doc and doc.status == DocumentStatus.processing and doc.attempts == 1
    assert claim_next(db, settings) is None  # nothing else pending
    process_document(db, doc, pipeline, settings)

    body = client.get(f"/api/v1/documents/{doc_id}").json()
    assert body["status"] == "completed"
    assert body["line_count"] == 8 and body["writer_count"] == 2 and body["review_count"] == 1
    assert body["lines"][0]["text"] == "PO 4471 qty 12" and body["lines"][0]["writer_id"] == 1


def test_worker_marks_invalid_image_failed_then_retry(client, db, settings):
    doc_id = _upload(client).json()["id"]
    doc = db.get(Document, __import__("uuid").UUID(doc_id))
    open(doc.storage_path, "wb").write(b"corrupted")  # break the file after upload

    claimed = claim_next(db, settings)
    process_document(db, claimed, OcrPipeline(FakeEngine([]), settings), settings)
    body = client.get(f"/api/v1/documents/{doc_id}").json()
    assert body["status"] == "failed" and "cannot decode" in body["error"]

    assert client.post(f"/api/v1/documents/{doc_id}/retry").json()["status"] == "pending"


def test_stale_processing_document_is_reclaimed(client, db, settings):
    doc_id = _upload(client).json()["id"]
    doc = db.scalars(select(Document)).first()
    doc.status = DocumentStatus.processing.value
    doc.locked_at = datetime.now(timezone.utc) - timedelta(seconds=settings.worker_stale_lock_seconds + 5)
    doc.attempts = 1
    db.commit()

    claimed = claim_next(db, settings)
    assert str(claimed.id) == doc_id and claimed.attempts == 2
