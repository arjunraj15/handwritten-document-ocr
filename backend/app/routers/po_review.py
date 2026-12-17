"""POC 2: review queue, decisions, approval and the approved orders."""
import uuid

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import Settings, get_settings
from app.connectors.salesorders.lookup import current_batch, load_view
from app.db import get_db
from app.match import review as rv
from app.match.engine import fmt_num
from app.match.service import ensure_all_matched
from app.models import Document, DocumentStatus, PoException, PoMatchRow
from app.po import PO_TYPE
from app.routers.review import _csv, _xlsx

router = APIRouter(tags=["po review"])


class DecisionIn(BaseModel):
    reviewer: str = Field(..., max_length=80)
    action: str = Field(..., pattern="^(" + "|".join(rv.ACTIONS) + ")$")
    value: str | None = Field(None, max_length=80)
    comment: str = Field(..., max_length=1000)


class ApprovalIn(BaseModel):
    reviewer: str = Field(..., max_length=80)
    comment: str = Field("", max_length=1000)


def _po(db: Session, doc_id: uuid.UUID) -> Document:
    doc = db.get(Document, doc_id)
    if doc is None or doc.document_type != PO_TYPE:
        raise HTTPException(404, "purchase order not found")
    return doc


def _exc(db: Session, exc_id: uuid.UUID) -> PoException:
    e = db.get(PoException, exc_id)
    if e is None:
        raise HTTPException(404, "finding not found")
    return e


def _decision_out(d) -> dict:
    return {"id": str(d.id), "action": d.action, "new_value": d.new_value, "old_value": d.old_value, "reviewer": d.reviewer,
            "comment": d.comment, "decided_at": rv._utc(d.decided_at).isoformat()}


def _view_or_409(db: Session):
    view = load_view(db)
    if view is None:
        raise HTTPException(409, "no sales order data imported yet (top bar: Sales orders)")
    return view


def _pos(db: Session) -> list[Document]:
    return list(db.scalars(select(Document).where(Document.document_type == PO_TYPE, Document.status == DocumentStatus.completed.value)
                           .order_by(Document.created_at, Document.id)))


def _summary(st: rv.PoReview, errors: int) -> dict:
    return {"document_id": str(st.document_id), "file": st.file, "po_id": st.po_id, "quote_id": st.quote_id, "blocked": st.blocked,
            "status": st.status, "open": st.open, "held": st.held, "errors": errors, "approved_by": st.approved_by,
            "approved_at": st.approved_at.isoformat() if st.approved_at else None}


@router.get("/po-review/reviewers")
def reviewers(settings: Settings = Depends(get_settings)) -> list[str]:
    return settings.po_reviewers


@router.get("/po-review/queue")
def queue(db: Session = Depends(get_db)) -> list[dict]:
    """Every read PO with what is left to decide; POs with open errors first."""
    view = load_view(db)
    if view is None:
        return []
    ensure_all_matched(db)
    docs = _pos(db)
    decisions = rv.latest_decisions(db, [d.id for d in docs])
    out = []
    for d in docs:
        st = rv.po_review(db, d, view, decisions)
        if st is None:
            continue
        states = rv.exc_states(db, d, decisions)
        out.append(_summary(st, sum(1 for s in states if s.open and s.severity == "ERROR")))
    out.sort(key=lambda r: (r["approved_by"] is not None, -r["errors"], -r["open"], r["po_id"] or ""))
    return out


@router.get("/purchase-orders/{doc_id}/review")
def po_state(doc_id: uuid.UUID, db: Session = Depends(get_db)) -> dict:
    """One PO for review: the reconciled order lines and each finding with its decision."""
    doc = _po(db, doc_id)
    view = _view_or_409(db)
    decisions = rv.latest_decisions(db, [doc.id])
    st = rv.po_review(db, doc, view, decisions)
    if st is None:
        raise HTTPException(409, "purchase order is not read yet")
    excs = []
    for e in db.scalars(select(PoException).where(PoException.document_id == doc.id).order_by(PoException.position)):
        d = decisions.get((doc.id, *rv.key_of(e)))
        excs.append({"id": str(e.id), "code": e.code, "severity": e.severity, "row": e.row, "so_line": e.so_line, "field": e.field,
                     "po_value": e.po_value, "so_value": e.so_value, "message": e.message, "suggested_value": e.suggested_value,
                     "allowed": list(rv.allowed(e.code, e.severity)),
                     "decision": _decision_out(d) if d and d.action != "reopen" else None})
    return {**_summary(st, sum(1 for x in excs if x["severity"] == "ERROR" and not x["decision"])), "terms": st.terms,
            "can_approve": st.can_approve, "approval_comment": st.approval_comment,
            "order": [{"so_line": r.so_line, "part_no": r.part_no, "so_qty": r.so_qty, "po_qty": r.po_qty, "qty": r.qty,
                       "so_price": r.so_price, "po_price": r.po_price, "price": r.price, "so_date": r.so_date, "po_date": r.po_date,
                       "date": r.date, "terms": r.terms, "source_po_lines": r.source_po_lines, "status": r.status,
                       "line_total": r.total} for r in st.rows],
            "exceptions": excs}


@router.post("/po-exceptions/{exc_id}/decision")
def post_decision(exc_id: uuid.UUID, body: DecisionIn, db: Session = Depends(get_db),
                  settings: Settings = Depends(get_settings)) -> dict:
    e = _exc(db, exc_id)
    try:
        d = rv.decide(db, e, reviewer=body.reviewer, action=body.action, value=body.value, comment=body.comment,
                      reviewers=settings.po_reviewers)
    except rv.ReviewError as err:
        raise HTTPException(422, str(err)) from err
    return _decision_out(d)


@router.get("/po-exceptions/{exc_id}/history")
def exc_history(exc_id: uuid.UUID, db: Session = Depends(get_db)) -> list[dict]:
    return [_decision_out(d) for d in rv.history(db, _exc(db, exc_id))]


@router.post("/purchase-orders/{doc_id}/approve")
def approve(doc_id: uuid.UUID, body: ApprovalIn, db: Session = Depends(get_db), settings: Settings = Depends(get_settings)) -> dict:
    doc = _po(db, doc_id)
    try:
        a = rv.approve_po(db, doc, reviewer=body.reviewer, comment=body.comment, reviewers=settings.po_reviewers)
    except rv.ReviewError as err:
        raise HTTPException(422, str(err)) from err
    return {"approved_by": a.reviewer, "approved_at": rv._utc(a.approved_at).isoformat()}


# ---------------------------------------------------------------------------------------
# Approved orders and the discrepancy log
# ---------------------------------------------------------------------------------------
ORDER_COLUMNS = ["quote_id", "line_no", "part_no", "qty", "unit_price", "requested_date", "terms", "po_id", "source_po_lines",
                 "line_total", "approved_by", "approved_at"]


def _approved(db: Session) -> list[list]:
    view = load_view(db)
    if view is None:
        return []
    ensure_all_matched(db)
    docs = _pos(db)
    decisions = rv.latest_decisions(db, [d.id for d in docs])
    rows = []
    for d in docs:
        st = rv.po_review(db, d, view, decisions)
        if st is None or st.approved_by is None:
            continue
        for r in st.rows:
            rows.append([st.quote_id, r.so_line, r.part_no, r.qty, fmt_num(r.price), r.date, r.terms, st.po_id,
                         "+".join(f"{st.po_id}#{n}" for n in r.source_po_lines), f"{r.total:.2f}", st.approved_by,
                         st.approved_at.isoformat() if st.approved_at else ""])
    return rows


@router.get("/approved-orders")
def approved_orders(db: Session = Depends(get_db)) -> list[dict]:
    return [dict(zip(ORDER_COLUMNS, r)) for r in _approved(db)]


@router.get("/approved-orders.csv")
def approved_orders_csv(db: Session = Depends(get_db)):
    """Approved orders, in the sales order columns, ready to be keyed into the business system by a person."""
    return _csv(ORDER_COLUMNS, _approved(db), "approved_orders.csv")


LOG_COLUMNS = ["po_id", "file", "quote_id", "po_line", "so_line", "field", "po_value", "so_value", "exception_type", "severity",
               "decision", "approved_value", "reviewer", "comment", "decided_at"]


def _log(db: Session) -> list[list]:
    ensure_all_matched(db)
    docs = {d.id: d for d in _pos(db)}
    decisions = rv.latest_decisions(db, list(docs))
    quotes = {m.document_id: m.quote_id for m in db.query(PoMatchRow)}
    rows = []
    for e in db.scalars(select(PoException).order_by(PoException.po_id, PoException.document_id, PoException.position)):
        d = decisions.get((e.document_id, *rv.key_of(e)))
        d = d if d and d.action != "reopen" else None
        rows.append([e.po_id or "", docs[e.document_id].filename if e.document_id in docs else "", quotes.get(e.document_id) or "",
                     e.row or "", e.so_line or "", e.field, e.po_value, e.so_value, e.code, e.severity,
                     d.action if d else "open", (d.new_value or "") if d else "", d.reviewer if d else "", d.comment if d else "",
                     rv._utc(d.decided_at).isoformat() if d else ""])
    return rows


@router.get("/po-review/report.csv")
def report_csv(db: Session = Depends(get_db)):
    return _csv(LOG_COLUMNS, _log(db), "po_discrepancy_log.csv")


@router.get("/po-review/report.xlsx")
def report_xlsx(db: Session = Depends(get_db)):
    """Discrepancy log (with decisions) and approved orders in one Excel workbook."""
    return _xlsx({"Discrepancies": (LOG_COLUMNS, _log(db)), "Approved orders": (ORDER_COLUMNS, _approved(db))}, "po_matching.xlsx")


# ---------------------------------------------------------------------------------------
# Metrics and audit
# ---------------------------------------------------------------------------------------
import csv  # noqa: E402
import io  # noqa: E402

from fastapi import Query  # noqa: E402
from fastapi.responses import Response  # noqa: E402

from app.po_metrics import po_audit_log, poc2_metrics  # noqa: E402


@router.get("/metrics/poc2")
def metrics_poc2(db: Session = Depends(get_db), settings: Settings = Depends(get_settings)) -> dict:
    return poc2_metrics(db, settings)


@router.get("/po-audit")
def po_audit(limit: int = Query(200, ge=1, le=2000), db: Session = Depends(get_db)) -> list[dict]:
    return po_audit_log(db, limit)


@router.get("/po-audit.csv")
def po_audit_csv(db: Session = Depends(get_db)):
    cols = ["at", "user", "kind", "action", "value", "source", "code", "note", "document_id"]
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=cols, extrasaction="ignore", lineterminator="\r\n")
    w.writeheader()
    w.writerows({k: ("" if v is None else v) for k, v in e.items()} for e in po_audit_log(db, 2000))
    return Response("﻿" + buf.getvalue(), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": 'attachment; filename="po_audit_log.csv"'})
