"""POC 2, Phase 2: importing the sales order CSV (read-only snapshots, one batch per import)."""
import io
from pathlib import Path

from fastapi.testclient import TestClient

from app.connectors.salesorders.importer import import_batch, parse_file, _Report
from app.connectors.salesorders.lookup import current_batch, load_view
from app.main import app

SAMPLE = Path(__file__).resolve().parents[2] / "synthetic_data" / "poc2_po_matching" / "sales_data"
HEADER = "quote_id,line_no,part_no,qty,unit_price,requested_date,terms\n"


def _upload(client, name, data, note=None):
    return client.post("/api/v1/sales-orders/import", data={"note": note} if note else None,
                       files=[("files", (name, io.BytesIO(data), "text/csv"))])


def test_import_the_client_sample(db):
    batch = import_batch(db, [("sales_orders.csv", (SAMPLE / "sales_orders_baseline.csv").read_bytes())])
    assert batch.status == "ready" and batch.counts == {"lines": 6, "quotes": 3} and batch.issues == []
    view = load_view(db)
    assert list(view.quotes) == ["QT-2001", "QT-2002", "QT-2003"]
    l = view.quotes["QT-2001"][1]
    assert (l.line_no, l.part_no, l.qty, l.unit_price, l.requested_date.isoformat(), l.terms) == (2, "PN-18", 6, 740, "2026-12-27", "Net 30")


def test_api_import_and_lookups():
    client = TestClient(app)
    assert client.get("/api/v1/sales-orders/quotes").json() == []  # nothing imported yet
    r = _upload(client, "so.csv", (SAMPLE / "sales_orders.csv").read_bytes(), note="export of 17 Dec")
    assert r.status_code == 201, r.text
    b = r.json()
    assert b["status"] == "ready" and b["current"] and b["note"] == "export of 17 Dec" and b["issues"] == []
    assert b["counts"]["quotes"] >= 25

    listing = client.get("/api/v1/sales-orders/batches").json()
    assert listing["current_id"] == b["id"] and listing["layout"]["required"][0] == "quote_id"
    quotes = {q["quote_id"]: q for q in client.get("/api/v1/sales-orders/quotes").json()}
    assert quotes["QT-2001"]["lines"] == 3 and quotes["QT-2001"]["total"] == 10 * 1250 + 6 * 740 + 12 * 1480
    d = client.get("/api/v1/sales-orders/quotes/qt-2003").json()  # case-insensitive
    assert [(x["line_no"], x["part_no"], x["qty"]) for x in d["items"]] == [(1, "PN-18", 12)]
    assert client.get("/api/v1/sales-orders/quotes/QT-2999").status_code == 404
    assert {x["quote_id"] for x in client.get("/api/v1/sales-orders/lines", params={"q": "PN-90"}).json()} >= {"QT-2105", "QT-2108"}


def test_bad_rows_are_skipped_and_listed(db):
    data = (HEADER +
            "QT-1,1,PN-44,10,1250,2026-12-22,Net 30\n"
            "QT-1,1,PN-18,5,740,2026-12-22,Net 30\n"          # duplicate (quote, line)
            "QT-1,2,PN-71,abc,1480,2026-12-22,Net 30\n"       # qty not a number
            "QT-1,3,PN-71,4,1480,22 Dec,Net 30\n"             # bad date
            ",4,PN-71,4,1480,2026-12-22,Net 30\n"             # no quote id
            "QT-1,5,PN-27,2,-5,2026-12-22,Net 30\n"           # negative price
            "qt-2,1,pn-08,3,420,12/29/2026,Net 45\n").encode()
    b = import_batch(db, [("so.csv", data)])
    assert b.counts == {"lines": 2, "quotes": 2} and b.status == "ready"
    cols = [(i["line"], i["column"]) for i in b.issues]
    assert (3, None) in cols and (4, "qty") in cols and (5, "requested_date") in cols and (6, "quote_id") in cols and (7, "unit_price") in cols
    q2 = load_view(db).quotes["QT-2"][0]  # ids are upper-cased, US dates accepted
    assert (q2.part_no, q2.requested_date.isoformat(), q2.terms) == ("PN-08", "2026-12-29", "Net 45")


def test_missing_columns_make_an_incomplete_batch(db):
    b = import_batch(db, [("x.csv", b"quote,part\nQT-1,PN-1\n")])
    assert b.status == "incomplete" and b.counts == {"lines": 0, "quotes": 0}
    assert any("missing required column" in i["message"] for i in b.issues)
    assert current_batch(db) is None  # an incomplete batch is kept but never used


def test_newest_ready_batch_is_current_and_old_ones_stay(db):
    first = import_batch(db, [("a.csv", (HEADER + "QT-1,1,PN-44,1,1,2026-12-22,Net 30\n").encode())])
    second = import_batch(db, [("b.csv", (HEADER + "QT-9,1,PN-44,1,1,2026-12-22,Net 30\n").encode())])
    assert current_batch(db).id == second.id
    assert list(load_view(db).quotes) == ["QT-9"]
    assert list(load_view(db, first).quotes) == ["QT-1"]  # a result can still name the snapshot it used


def test_consistency_notes_for_part_twice_and_mixed_terms():
    rep = _Report()
    rows, _ = parse_file("so.csv", (HEADER + "QT-1,1,PN-44,1,1,2026-12-22,Net 30\nQT-1,2,PN-44,1,1,2026-12-22,Net 45\n").encode(), rep)
    from app.connectors.salesorders.importer import _consistency
    _consistency("so.csv", rows, rep)
    msgs = " | ".join(i["message"] for i in rep.issues)
    assert "PN-44 is on lines 1 and 2" in msgs and "more than one payment term" in msgs
