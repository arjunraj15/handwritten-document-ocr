"""POC 2, Phase 6: decisions, approval and the approved order, against expected_orders.csv."""
import json
from datetime import datetime, timezone

import pytest

from app.connectors.salesorders.importer import import_batch
from app.connectors.salesorders.lookup import load_view
from app.match.review import ReviewError, approve_po, decide, latest_decisions, po_review
from app.match.service import match_all
from app.models import Document, PoException
from app.po import PO_TYPE

from test_match import DATA, _rows
from test_po_matching_api import _store

R = ["Order Reviewer"]


def _setup(db, only=None):
    import_batch(db, [("so.csv", (DATA / "sales_data" / "sales_orders.csv").read_bytes())])
    gts = [json.loads(p.read_text(encoding="utf-8")) for p in sorted((DATA / "ground_truth").glob("*.json"))]
    gts.sort(key=lambda g: "resend" in g["file"])
    docs = {}
    for n, gt in enumerate(gts):
        if only is None or gt["po_id"] in only:
            docs[gt["file"].split("/")[-1]] = _store(db, gt, n)
    match_all(db)
    return docs


def _resolve(db, docs):
    """Apply the answer key's resolutions as decisions (INFO items have none)."""
    for r in _rows("expected/expected_exceptions.csv"):
        if not r["expected_resolution"]:
            continue
        doc = docs[r["file"]]
        exc = next((e for e in db.query(PoException).filter_by(document_id=doc.id, code=r["exception_type"]).all()
                    if str(e.row or "") == r["po_line"] and e.field == r["field"]), None)
        assert exc is not None, r
        decide(db, exc, reviewer=R[0], action=r["expected_resolution"], value=r["resolved_value"] or None,
               comment="answer key", reviewers=R)


def test_answer_key_approved_orders(db):
    docs = _setup(db)
    _resolve(db, docs)
    view = load_view(db)
    want = {}
    for r in _rows("expected/expected_orders.csv"):
        want[(r["quote_id"], r["so_line"], r["set"])] = r
    seen = 0
    for file, doc in docs.items():
        st = po_review(db, doc, view)
        if st.blocked:
            continue
        for row in st.rows:
            r = want[(st.quote_id, str(row.so_line), doc_set(file))]
            got = (row.qty, row.price, row.date, row.terms, "+".join(f"{st.po_id}#{n}" for n in row.source_po_lines), row.status)
            exp = (int(r["order_qty"]), float(r["order_price"]), r["order_date"], r["terms"], r["source_po_lines"], r["line_status"])
            assert got == exp, (file, row.so_line, got, exp)
            seen += 1
    assert seen == len(want)


def doc_set(file):
    gt = json.loads((DATA / "ground_truth" / (file.replace(".jpg", "") + ".json")).read_text(encoding="utf-8"))
    return gt["set"]


def test_rules_of_review(db):
    docs = _setup(db, only={"PO-9001", "PO-9101"})
    doc = docs["PO-9001.jpg"]
    excs = {e.code: e for e in db.query(PoException).filter_by(document_id=doc.id).all()}
    q = excs["QTY_CHANGED"]
    with pytest.raises(ReviewError, match="unknown reviewer"):
        decide(db, q, reviewer="Nobody", action="use_po", value=None, comment="x", reviewers=R)
    with pytest.raises(ReviewError, match="comment"):
        decide(db, q, reviewer=R[0], action="use_po", value=None, comment=" ", reviewers=R)
    with pytest.raises(ReviewError, match="not available"):
        decide(db, q, reviewer=R[0], action="reject_line", value=None, comment="x", reviewers=R)
    with pytest.raises(ReviewError, match="valid quantity"):
        decide(db, q, reviewer=R[0], action="enter", value="abc", comment="x", reviewers=R)
    with pytest.raises(ReviewError, match="cannot approve yet"):  # two findings open
        approve_po(db, doc, reviewer=R[0], comment="", reviewers=R)

    view = load_view(db)
    decide(db, q, reviewer=R[0], action="enter", value="9", comment="phone call", reviewers=R)
    decide(db, excs["DATE_CHANGED"], reviewer=R[0], action="keep_order", value=None, comment="dock closed", reviewers=R)
    st = po_review(db, doc, view)
    row = st.rows[1]
    assert (row.qty, row.date, st.open, st.status) == (9, "2026-12-27", 0, "READY")
    a = approve_po(db, doc, reviewer=R[0], comment="ok", reviewers=R)
    assert po_review(db, doc, view).approved_by == R[0]
    # a later decision lapses the approval, until it is approved again
    decide(db, q, reviewer=R[0], action="hold", value=None, comment="wait", reviewers=R)
    st = po_review(db, doc, view)
    assert st.approved_by is None and st.status == "HOLD" and st.held == 1
    decide(db, q, reviewer=R[0], action="reopen", value=None, comment="again", reviewers=R)
    assert po_review(db, doc, view).open == 1
    assert len(latest_decisions(db, [doc.id])) == 2 and db.query(type(a)).count() == 1


def test_quote_choice_rematches(db):
    docs = _setup(db, only={"PO-9113"})
    doc = docs["PO-9113.jpg"]
    e = db.query(PoException).filter_by(document_id=doc.id, code="QUOTE_NOT_REFERENCED").one()
    with pytest.raises(ReviewError, match="not in the current sales order"):
        decide(db, e, reviewer=R[0], action="enter", value="QT-9999", comment="x", reviewers=R)
    decide(db, e, reviewer=R[0], action="enter", value=None, comment="same parts", reviewers=R)  # the suggestion
    db.refresh(doc)
    assert doc.quote_override == "QT-2113"
    st = po_review(db, doc, load_view(db))
    assert st.quote_id == "QT-2113" and st.open == 0 and st.can_approve


def test_review_api_and_exports(db):
    import io

    from fastapi.testclient import TestClient
    from openpyxl import load_workbook

    from app.main import app

    docs = _setup(db, only={"PO-9001", "PO-9002", "PO-9003"})
    c = TestClient(app)
    api = "/api/v1"
    assert c.get(f"{api}/po-review/reviewers").json() == R
    q = c.get(f"{api}/po-review/queue").json()
    assert [x["po_id"] for x in q][0] == "PO-9001" and q[0]["errors"] == 1 and q[0]["status"] == "REVIEW"
    doc = docs["PO-9001.jpg"]
    s = c.get(f"{api}/purchase-orders/{doc.id}/review").json()
    assert not s["can_approve"] and [e["code"] for e in s["exceptions"]] == ["QTY_CHANGED", "DATE_CHANGED"]
    assert s["exceptions"][0]["allowed"] == ["use_po", "keep_order", "enter", "hold"] and s["order"][1]["qty"] == 6
    bad = c.post(f"{api}/po-exceptions/{s['exceptions'][0]['id']}/decision",
                 json={"reviewer": R[0], "action": "reject_line", "comment": "x"})
    assert bad.status_code == 422 and "not available" in bad.json()["detail"]
    for e in s["exceptions"]:
        r = c.post(f"{api}/po-exceptions/{e['id']}/decision", json={"reviewer": R[0], "action": "use_po", "comment": "customer confirmed"})
        assert r.status_code == 200, r.text
    assert c.get(f"{api}/approved-orders.csv").text.count("\n") <= 1  # nothing approved yet
    assert c.post(f"{api}/purchase-orders/{doc.id}/approve", json={"reviewer": R[0]}).status_code == 200
    s = c.get(f"{api}/purchase-orders/{doc.id}/review").json()
    assert s["approved_by"] == R[0] and s["order"][1]["qty"] == 8 and s["order"][1]["date"] == "2026-12-29"
    rows = [l.split(",") for l in c.get(f"{api}/approved-orders.csv").text.lstrip("﻿").strip().splitlines()]
    assert rows[0][:7] == ["quote_id", "line_no", "part_no", "qty", "unit_price", "requested_date", "terms"] and len(rows) == 4
    assert rows[2][:7] == ["QT-2001", "2", "PN-18", "8", "740", "2026-12-29", "Net 30"]
    wb = load_workbook(io.BytesIO(c.get(f"{api}/po-review/report.xlsx").content))
    assert wb.sheetnames == ["Discrepancies", "Approved orders"] and wb["Discrepancies"].max_row >= 3
    hist = c.get(f"{api}/po-exceptions/{s['exceptions'][0]['id']}/history").json()
    assert hist[0]["reviewer"] == R[0] and hist[0]["action"] == "use_po"


def test_metrics_and_audit(db):
    from fastapi.testclient import TestClient

    from app.main import app

    docs = _setup(db, only={"PO-9001", "PO-9002", "PO-9003"})
    c = TestClient(app)
    m = c.get("/api/v1/metrics/poc2").json()
    assert m["purchase_orders"]["matched"] == 3 and m["purchase_orders"]["total"] == 3
    assert m["exceptions"]["open"] == 2 and m["awaiting_review"]["pos"] == 1 and m["sales_orders"]["quotes"] >= 25
    assert m["values"]["checked"] > 0 and m["writes_to_business_system"] == 0
    doc = docs["PO-9001.jpg"]
    for e in c.get(f"/api/v1/purchase-orders/{doc.id}/review").json()["exceptions"]:
        c.post(f"/api/v1/po-exceptions/{e['id']}/decision", json={"reviewer": R[0], "action": "keep_order", "comment": "keep"})
    c.post(f"/api/v1/purchase-orders/{doc.id}/approve", json={"reviewer": R[0]})
    m = c.get("/api/v1/metrics/poc2").json()
    assert m["purchase_orders"]["approved"] == 1 and m["exceptions"]["open"] == 0 and m["awaiting_review"]["pos"] == 0
    log = c.get("/api/v1/po-audit").json()
    assert {e["kind"] for e in log} >= {"decision", "approval", "sales_orders"}
    assert "Approved purchase order" in c.get("/api/v1/po-audit.csv").text
