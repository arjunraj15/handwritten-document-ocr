"""The reconciled order: what the sales order should say once a reviewer's decisions are applied. Pure.

Each decision that carries a value (use the PO's, keep the order's, enter one) has already worked that value out
(`new_value`), so this only decides where it goes:
  quantity / price / date  -> the order line the PO lines were matched to (first PO line of a split decides);
  terms                    -> every line of the order;
  a rejected PO line       -> leaves its order line as the order has it.
Line status: HOLD if a finding on its PO lines is on hold, REVIEW if one is open (WARN or ERROR), else READY.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from app.match.model import OrderLineIn

VALUE_ACTIONS = ("use_po", "keep_order", "enter")
STATUS_RANK = {"READY": 0, "REVIEW": 1, "HOLD": 2}


@dataclass
class ExcState:
    code: str
    severity: str
    row: int | None
    so_line: int | None
    field: str
    action: str | None = None       # the decision in force, if any
    new_value: str | None = None

    @property
    def open(self) -> bool:
        return self.action is None or self.action == "reopen"


@dataclass
class OrderRow:
    so_line: int
    part_no: str
    so_qty: int
    po_qty: int | None
    qty: int
    so_price: float
    po_price: float | None
    price: float
    so_date: str | None
    po_date: str | None
    date: str | None
    terms: str | None
    source_po_lines: list[int] = field(default_factory=list)
    status: str = "READY"

    @property
    def total(self) -> float:
        return round(self.qty * self.price, 2)


def _decided(states: list[ExcState], code: str, rows: set[int | None]) -> ExcState | None:
    for s in states:
        if s.code == code and s.row in rows and s.action in VALUE_ACTIONS and s.new_value is not None:
            return s
    return None


def reconciled_order(order: list[OrderLineIn], lines: list[dict], states: list[ExcState], po_terms: str | None) -> list[OrderRow]:
    """`lines`: the stored match lines ({row, so_line, results, qty, unit_price, requested_date}), in PO order."""
    rejected = {s.row for s in states if s.action == "reject_line"}
    terms_state = next((s for s in states if s.code == "TERMS_CHANGED" and s.action in VALUE_ACTIONS and s.new_value), None)
    out: list[OrderRow] = []
    for o in order:
        grp = [l for l in lines if l["so_line"] == o.line_no and l["row"] not in rejected]
        rows = {l["row"] for l in grp}
        r = OrderRow(o.line_no, o.part_no, o.qty, None, o.qty, o.unit_price, None, o.unit_price, o.requested_date, None,
                     o.requested_date, o.terms, [l["row"] for l in grp])
        if grp:
            if all(l["qty"] is not None for l in grp):
                r.po_qty = sum(l["qty"] for l in grp)
            r.po_price, r.po_date = grp[0]["unit_price"], grp[0]["requested_date"]
            for code, attr, cast in (("QTY_CHANGED", "qty", int), ("PRICE_CHANGED", "price", float), ("DATE_CHANGED", "date", str)):
                s = _decided(states, code, rows)
                if s is not None:
                    setattr(r, attr, cast(float(s.new_value)) if cast is int else cast(s.new_value))
        if terms_state is not None:
            r.terms = terms_state.new_value
        mine = [s for s in states if (s.so_line == o.line_no) or (s.row in rows and s.row is not None)]
        status = "READY"
        for s in mine:
            if s.action == "hold":
                status = "HOLD"
            elif s.open and s.severity != "INFO" and STATUS_RANK[status] < 1:
                status = "REVIEW"
        r.status = status
        out.append(r)
    return out


def order_status(rows: list[OrderRow], states: list[ExcState]) -> str:
    """The PO as a whole: any held or open finding (also the ones about the PO itself) decides it."""
    worst = max((STATUS_RANK[r.status] for r in rows), default=0)
    for s in states:
        if s.action == "hold":
            worst = 2
        elif s.open and s.severity != "INFO":
            worst = max(worst, 1)
    return {v: k for k, v in STATUS_RANK.items()}[worst]
