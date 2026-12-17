"""Where the engine's inputs come from: a PO record (what was read) and the sales order snapshot."""
from __future__ import annotations

from app.connectors.salesorders.lookup import OrderLine
from app.match.model import OrderLineIn, PoIn, PoLineIn, Val


def _val(d: dict) -> Val:
    return Val(value=d.get("value"), text=d.get("text") or "", raw=d.get("raw") or "", flags=tuple(d.get("flags") or ()),
               needs_review=bool(d.get("needs_review")), cell_id=d.get("cell_id"))


def po_from_record(rec: dict) -> PoIn:
    """`po.record.build_po_record` output -> the engine's input."""
    h = rec["header"]
    lines = [PoLineIn(ln["row"], _val(ln["part_no"]), _val(ln["qty"]), _val(ln["unit_price"]), _val(ln["requested_date"]))
             for ln in rec["lines"]]
    return PoIn(rec["filename"], _val(h["po_no"]), _val(h["quote_no"]), _val(h["terms"]), lines)


def order_lines(quotes: dict[str, list[OrderLine]]) -> dict[str, list[OrderLineIn]]:
    return {q: [OrderLineIn(l.line_no, l.part_no, l.qty, l.unit_price, l.requested_date.isoformat() if l.requested_date else None,
                            l.terms) for l in ls] for q, ls in quotes.items()}
