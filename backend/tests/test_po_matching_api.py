"""POC 2, Phase 5: matching stored POs against an imported sales order, through the service and the API."""
import json
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi.testclient import TestClient

from app.connectors.salesorders.importer import import_batch
from app.main import app
from app.match.service import ensure_all_matched, match_all
from app.models import Document, DocumentStatus, SheetCell
from app.po import PO_TYPE

from test_match import DATA, record_from_truth


def _store(db, gt, n):
    """A finished PO whose cells are the ground truth (as the reader would have stored them)."""
    doc = Document(id=uuid.uuid4(), filename=Path(gt["file"]).name, content_type="image/jpeg", size_bytes=1, storage_path="x", sha256=uuid.uuid4().hex,
                   status=DocumentStatus.completed.value, document_type=PO_TYPE,
                   created_at=datetime(2026, 12, 1, tzinfo=timezone.utc) + timedelta(minutes=n))
    db.add(doc)
    db.flush()
    pos = 0
    from test_match import truth_cells
    for c in truth_cells(gt):
        section = "table" if c.row else ("footer" if c.field in ("notes", "signature") else "header")
        db.add(SheetCell(document_id=doc.id, position=pos, section=section, field=c.field, row=c.row, text=c.text, ocr_text=c.ocr_text,
                         confidence=0.99, needs_review=c.needs_review, blank=False, flags=c.flags,
                         polygon=[[0, 0], [1, 0], [1, 1], [0, 1]]))
        pos += 1
    db.commit()
    return doc


def test_baseline_pos_end_to_end(db):
    from test_match import _rows

    import_batch(db, [("so.csv", (DATA / "sales_data" / "sales_orders_baseline.csv").read_bytes())])
    docs = {}
    for n, name in enumerate(("PO-9001", "PO-9002", "PO-9003")):
        docs[name] = _store(db, json.loads((DATA / "ground_truth" / f"{name}.json").read_text(encoding="utf-8")), n)
    want = {(r["po_id"], r["exception_type"], r["po_line"], r["field"]) for r in _rows("expected/expected_exceptions.csv") if r["set"] == "baseline"}
    assert match_all(db)["documents"] == 3

    client = TestClient(app)
    got = {(e["po_id"], e["code"], str(e["row"] or ""), e["field"]) for e in client.get("/api/v1/po-exceptions").json()}
    assert got == want

    m = client.get(f"/api/v1/purchase-orders/{docs['PO-9001'].id}/matches").json()
    assert m["quote_id"] == "QT-2001" and not m["blocked"] and len(m["order_lines"]) == 3
    assert [l["results"] for l in m["lines"]] == [[], ["QTY_CHANGED", "DATE_CHANGED"], []]
    m3 = client.get(f"/api/v1/purchase-orders/{docs['PO-9003'].id}/matches").json()
    assert [l["flags"] for l in m3["lines"]] == [["SPLIT"], ["SPLIT"]] and not any(l["results"] for l in m3["lines"])
    assert client.get("/api/v1/po-exceptions", params={"severity": "error"}).json()[0]["code"] == "QTY_CHANGED"
    csv_text = client.get("/api/v1/po-exceptions.csv").text
    assert "PO-9001.jpg" in csv_text and "QTY_CHANGED" in csv_text


def test_later_snapshot_rematches_and_duplicate_is_blocked(db):
    import_batch(db, [("so.csv", (DATA / "sales_data" / "sales_orders_baseline.csv").read_bytes())])
    gt = json.loads((DATA / "ground_truth" / "PO-9001.json").read_text(encoding="utf-8"))
    first = _store(db, gt, 0)
    again = _store(db, gt, 1)  # the same PO number sent twice
    match_all(db)
    client = TestClient(app)
    a, b = (client.get(f"/api/v1/purchase-orders/{d.id}/matches").json() for d in (first, again))
    assert not a["blocked"] and b["blocked"] and b["duplicate_of"] == str(first.id)
    assert [e["code"] for e in b["exceptions"]] == ["DUPLICATE_PO"]
    # a new snapshot with a changed order price: the next look re-matches against it
    new = (DATA / "sales_data" / "sales_orders_baseline.csv").read_text(encoding="utf-8").replace("QT-2001,1,PN-44,10,1250", "QT-2001,1,PN-44,10,1300")
    import_batch(db, [("so2.csv", new.encode())])
    ensure_all_matched(db)
    a2 = client.get(f"/api/v1/purchase-orders/{first.id}/matches").json()
    assert a2["batch_id"] != a["batch_id"] and "PRICE_CHANGED" in [e["code"] for e in a2["exceptions"]]
    assert client.post("/api/v1/matching/run").json()["documents"] == 2
