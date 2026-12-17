"""POC 2 review: named decisions on PO findings, PO approval, and the reconciled (approved) order.

Same rules as POC 1 (scope document: a named human approves every value, nothing doubtful is accepted
silently, every value links to its source): every decision names a configured reviewer and needs a comment;
decisions are append-only and the newest per finding is in force (`reopen` undoes it); a PO can be approved
only when nothing on it is open or on hold, and the approval lapses if anything changes afterwards.
"""
from __future__ import annotations

import re
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.connectors.salesorders.lookup import SalesOrderView, current_batch, load_view
from app.match.engine import fmt_num
from app.match.orders import ExcState, OrderRow, order_status, reconciled_order
from app.match.service import match_document
from app.match.sources import order_lines
from app.models import Document, PoApproval, PoDecision, PoException, PoMatchRow
from app.models.job_data import as_utc
from app.po.record import parse_date

ACTIONS = ("use_po", "keep_order", "enter", "reject_line", "hold", "accept_sheet", "reopen")
VALUE_CODES = ("QTY_CHANGED", "PRICE_CHANGED", "DATE_CHANGED", "TERMS_CHANGED")
QUOTE_CODES = ("QUOTE_NOT_FOUND", "QUOTE_NOT_REFERENCED")
LINE_CODES = ("PART_NOT_ON_ORDER", "PART_NO_NEAR_MATCH")
READING_CODES = ("AMBIGUOUS_CHARACTER", "CORRECTION_ON_PO", "DITTO_MARK", "UNCERTAIN_READING")


def allowed(code: str, severity: str) -> tuple[str, ...]:
    """What a reviewer may do about a finding (the UI greys out the rest)."""
    if code in VALUE_CODES:
        return ("use_po", "keep_order", "enter", "hold")
    if code == "PART_NOT_ON_ORDER":
        return ("reject_line", "hold")
    if code == "PART_NO_NEAR_MATCH":
        return ("enter", "reject_line", "hold")
    if code == "SO_LINE_NOT_ORDERED":
        return ("keep_order", "hold")
    if code in QUOTE_CODES:
        return ("enter", "hold")
    if code == "DUPLICATE_PO":
        return ("hold",)
    return ("accept_sheet", "hold")  # reading doubts and information


class ReviewError(ValueError):
    """A decision or approval that is not allowed (shown to the reviewer as is)."""


def key_of(e) -> tuple:
    return (e.code, e.row, e.field)


def latest_decisions(db: Session, doc_ids: list[uuid.UUID]) -> dict[tuple, PoDecision]:
    out: dict[tuple, PoDecision] = {}
    if doc_ids:
        for d in db.scalars(select(PoDecision).where(PoDecision.document_id.in_(doc_ids)).order_by(PoDecision.decided_at)):
            out[(d.document_id, *key_of(d))] = d
    return out


def _utc(dt):
    return as_utc(dt) if dt else None


def _value(exc: PoException, action: str, entered: str | None, view: SalesOrderView | None) -> str | None:
    code = exc.code
    if action in ("hold", "reject_line", "reopen"):
        return None
    if code in QUOTE_CODES:
        q = "".join((entered or exc.suggested_value or "").split()).upper()
        if not q:
            raise ReviewError("enter the quote number this PO belongs to")
        if view is None or q not in view.quotes:
            raise ReviewError(f"quote {q} is not in the current sales order data")
        return q
    if action == "accept_sheet":
        return exc.po_value
    if action == "keep_order":
        return exc.so_value
    if code == "PART_NO_NEAR_MATCH":
        return exc.so_value  # accept the order's part number as what the PO meant
    if code in VALUE_CODES:
        if action == "use_po":
            return exc.po_value.split(" (")[0] if exc.code == "QTY_CHANGED" else exc.po_value
        v = (entered or "").strip()
        if not v:
            raise ReviewError("enter the value")
        if code == "QTY_CHANGED":
            if not re.fullmatch(r"\d+", v) or int(v) <= 0:
                raise ReviewError(f"{v!r} is not a valid quantity")
            return str(int(v))
        if code == "PRICE_CHANGED":
            if not re.fullmatch(r"\d+(\.\d{1,2})?", v):
                raise ReviewError(f"{v!r} is not a valid price")
            return fmt_num(float(v))
        if code == "DATE_CHANGED":
            iso, _ = parse_date(v, None) if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", v) else (v, None)
            if iso is None:
                raise ReviewError(f"{v!r} is not a valid date (use YYYY-MM-DD)")
            return iso
        if not re.fullmatch(r"(?i)net\s*\d{1,3}", v):
            raise ReviewError(f"{v!r} is not valid payment terms (e.g. Net 30)")
        return "Net " + re.sub(r"\D", "", v)
    raise ReviewError("this action needs no value")


def decide(db: Session, exc: PoException, *, reviewer: str, action: str, value: str | None, comment: str,
           reviewers: list[str]) -> PoDecision:
    if reviewer not in reviewers:
        raise ReviewError(f"unknown reviewer {reviewer!r}")
    if not comment or not comment.strip():
        raise ReviewError("a comment is required for every decision")
    if action not in ACTIONS:
        raise ReviewError(f"action must be one of {', '.join(ACTIONS)}")
    if action != "reopen" and action not in allowed(exc.code, exc.severity):
        raise ReviewError(f"{action} is not available for {exc.code}; choose one of {', '.join(allowed(exc.code, exc.severity))}")
    view = load_view(db)
    new = _value(exc, action, value, view)
    doc = db.get(Document, exc.document_id)
    d = PoDecision(document_id=exc.document_id, code=exc.code, row=exc.row, field=exc.field, action=action,
                   old_value=exc.po_value or "", new_value=new, reviewer=reviewer, comment=comment.strip(), batch_id=exc.batch_id)
    db.add(d)
    db.commit()
    if exc.code in QUOTE_CODES:  # the PO now belongs to another quote (or back to what it said)
        override = new if action == "enter" else None
        if override != doc.quote_override:
            doc.quote_override = override
            db.commit()
            match_document(db, doc)
    return d


def history(db: Session, exc: PoException) -> list[PoDecision]:
    return list(db.scalars(
        select(PoDecision).where(PoDecision.document_id == exc.document_id, PoDecision.code == exc.code,
                                 PoDecision.row.is_(None) if exc.row is None else PoDecision.row == exc.row,
                                 PoDecision.field == exc.field).order_by(PoDecision.decided_at.desc())))


# ---------------------------------------------------------------------------------------
# PO state, approval and the approved order
# ---------------------------------------------------------------------------------------
@dataclass
class PoReview:
    document_id: uuid.UUID
    file: str
    po_id: str | None
    quote_id: str | None
    blocked: bool
    status: str                      # READY | REVIEW | HOLD
    open: int
    held: int
    rows: list[OrderRow]
    terms: str | None
    approved_by: str | None
    approved_at: datetime | None
    approval_comment: str | None

    @property
    def can_approve(self) -> bool:
        return self.open == 0 and self.held == 0 and not self.blocked and self.quote_id is not None


def exc_states(db: Session, doc: Document, decisions: dict) -> list[ExcState]:
    out = []
    for e in db.scalars(select(PoException).where(PoException.document_id == doc.id).order_by(PoException.position)):
        d = decisions.get((doc.id, *key_of(e)))
        act = d.action if d else None
        out.append(ExcState(e.code, e.severity, e.row, e.so_line, e.field, None if act == "reopen" else act, d.new_value if d else None))
    return out


def decided_at(decisions: dict, doc_id) -> list[datetime]:
    return [_utc(d.decided_at) for k, d in decisions.items() if k[0] == doc_id]


def po_review(db: Session, doc: Document, view: SalesOrderView, decisions: dict | None = None) -> PoReview | None:
    batch = current_batch(db)
    m = db.get(PoMatchRow, doc.id)
    if batch is not None and (m is None or m.batch_id != batch.id):
        match_document(db, doc, batch)
        m = db.get(PoMatchRow, doc.id)
    if m is None:
        return None
    decisions = decisions if decisions is not None else latest_decisions(db, [doc.id])
    states = exc_states(db, doc, decisions)
    order = order_lines(view.quotes).get(m.quote_id, []) if m.quote_id and not m.blocked else []
    rows = reconciled_order(order, m.lines, states, m.terms)
    open_ = sum(1 for s in states if s.open and s.severity != "INFO")
    held = sum(1 for s in states if s.action == "hold")
    approval = db.scalars(select(PoApproval).where(PoApproval.document_id == doc.id)
                          .order_by(PoApproval.approved_at.desc()).limit(1)).first()
    times = [t for t in [_utc(m.matched_at), *decided_at(decisions, doc.id)] if t]
    valid = (approval is not None and (not times or _utc(approval.approved_at) >= max(times))
             and open_ == 0 and held == 0 and not m.blocked)
    return PoReview(doc.id, doc.filename, m.po_id, m.quote_id, m.blocked, order_status(rows, states), open_, held, rows, m.terms,
                    approval.reviewer if valid else None, _utc(approval.approved_at) if valid else None,
                    approval.comment if valid else None)


def approve_po(db: Session, doc: Document, *, reviewer: str, comment: str, reviewers: list[str]) -> PoApproval:
    if reviewer not in reviewers:
        raise ReviewError(f"unknown reviewer {reviewer!r}")
    batch = current_batch(db)
    if batch is None:
        raise ReviewError("no sales order data imported yet")
    state = po_review(db, doc, load_view(db, batch))
    if state is None or not state.can_approve:
        why = ("not compared with the sales order yet" if state is None else
               f"{state.open} finding(s) still open" if state.open else
               f"{state.held} on hold" if state.held else "no quote is resolved for this PO")
        raise ReviewError(f"cannot approve yet: {why}")
    a = PoApproval(document_id=doc.id, reviewer=reviewer, comment=(comment or "").strip(), batch_id=batch.id,
                   approved_at=datetime.now(timezone.utc))
    db.add(a)
    db.commit()
    return a
