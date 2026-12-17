import io
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.main import app
from app.models import Document, DocumentStatus
from app.ocr import OcrPipeline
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


def test_routing_sheet_cells_stored_and_served(client, db, settings):
    from conftest import make_routing_page

    data, raw = make_routing_page()
    doc_id = _upload(client, data, "routing_48213.png").json()["id"]
    doc = claim_next(db, settings)
    process_document(db, doc, OcrPipeline(FakeEngine(raw), settings), settings)

    body = client.get(f"/api/v1/documents/{doc_id}/cells").json()
    assert body["document_type"] == "routing_sheet"
    assert body["extraction"]["table_rows"] == 6
    hours = next(c for c in body["cells"] if c["field"] == "hours" and c["row"] == 1)
    assert hours["text"] == "2.0" and hours["line_positions"]
    assert client.get("/api/v1/documents?document_type=routing_sheet").json()["total"] == 1

    # re-processing replaces cells rather than duplicating them
    doc = db.get(Document, doc.id)
    process_document(db, doc, OcrPipeline(FakeEngine(raw), settings), settings)
    assert len(client.get(f"/api/v1/documents/{doc_id}/cells").json()["cells"]) == len(body["cells"])


def test_plain_document_has_no_cells(client, db, settings):
    data, raw = make_page()
    doc_id = _upload(client, data).json()["id"]
    process_document(db, claim_next(db, settings), OcrPipeline(FakeEngine(raw), settings), settings)
    body = client.get(f"/api/v1/documents/{doc_id}/cells").json()
    assert body["document_type"] is None and body["cells"] == []


def test_engine_choice_and_reprocess(client, db, settings, monkeypatch):
    from app.vlm.routing import VlmPipeline
    from conftest import FakeVlmClient, make_routing_page, vlm_reply_for_routing_page

    monkeypatch.setattr(
        "app.routers.documents.OllamaClient.installed", lambda self, timeout_s=2.0: {"qwen3-vl:4b-instruct-q4_K_M"}
    )
    engines = client.get("/api/v1/engines").json()
    assert engines["default"] == "ocr"
    assert [(e["id"], e["model"], e["available"]) for e in engines["engines"]] == [
        ("ocr", None, True),
        ("vlm", "qwen3-vl:4b-instruct-q4_K_M", True),
    ]
    assert engines["engines"][1]["label"] == "Qwen3-VL-4B Instruct (Q4)"
    bad = client.post("/api/v1/documents?engine=vlm&model=other", files={"file": ("a.png", io.BytesIO(make_page()[0]), "image/png")})
    assert bad.status_code == 422

    assert _upload(client, None).json()["engine"] == "ocr"
    assert client.post("/api/v1/documents?engine=gpt", files={"file": ("a.png", io.BytesIO(make_page()[0]), "image/png")}).status_code == 422

    data, raw = make_routing_page()
    r = client.post("/api/v1/documents?engine=vlm&model=qwen3-vl:4b-instruct-q4_K_M",
                    files={"file": ("r.png", io.BytesIO(data), "image/png")})
    doc_id = r.json()["id"]
    assert r.json()["engine"] == "vlm" and r.json()["vlm_model"] == "qwen3-vl:4b-instruct-q4_K_M"

    # oldest pending first: process the plain page, then the VLM one
    process_document(db, claim_next(db, settings), OcrPipeline(FakeEngine(make_page()[1]), settings), settings)
    fake = FakeVlmClient(vlm_reply_for_routing_page())
    vlm = VlmPipeline(fake, settings)
    doc = claim_next(db, settings)
    process_document(db, doc, OcrPipeline(FakeEngine(raw), settings), settings, vlm)
    assert fake.last_model == "qwen3-vl:4b-instruct-q4_K_M"  # the document's model is used
    body = client.get(f"/api/v1/documents/{doc_id}/cells").json()
    assert body["extraction"]["engine"] == "vlm" and body["extraction"]["model"] == "qwen3-vl:4b-instruct-q4_K_M"
    assert next(c for c in body["cells"] if c["field"] == "hours" and c["row"] == 1)["text"] == "2.0"

    # switch the same document to the OCR workflow
    switched = client.post(f"/api/v1/documents/{doc_id}/reprocess?engine=ocr").json()
    assert switched["engine"] == "ocr" and switched["vlm_model"] is None
    doc = claim_next(db, settings)
    process_document(db, doc, OcrPipeline(FakeEngine(raw), settings), settings, vlm)
    assert client.get(f"/api/v1/documents/{doc_id}/cells").json()["extraction"]["engine"] == "ocr"


def test_vlm_document_fails_when_worker_has_no_vlm(client, db, settings):
    data, _ = make_page()
    client.post("/api/v1/documents?engine=vlm", files={"file": ("a.png", io.BytesIO(data), "image/png")})
    doc = claim_next(db, settings)
    process_document(db, doc, OcrPipeline(FakeEngine([]), settings), settings)
    doc = db.get(Document, doc.id)
    assert doc.status == "failed" and "VLM workflow is not configured" in doc.error
