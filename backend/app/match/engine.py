"""Compare one purchase order with the sales order. Pure: no database, no images.

One small function per rule, in the order a reviewer would think of them:
  1. a PO id that is already on file is a duplicate and nothing is compared;
  2. the quote: missing or unknown means nothing can be compared (a reviewer can pick one; a PO with no quote at all is compared with the suggested quote);
  3. each PO line is matched to an order line by part number, not by line number;
  4. several PO lines for one order line are a split: their quantities are added up;
  5. quantity, unit price and requested date are compared per line, payment terms once per PO;
  6. a part not on the order, an order line the PO leaves out, a part number that is a typo of one on the order;
  7. doubts from the reader (look-alike characters, crossed-out values, ditto marks) and writing that was
     normalised, as information.
A value the reader flagged as crossed out is not compared until a person confirms it.
"""
from __future__ import annotations

from collections import OrderedDict

from app.match.model import Finding, LineResult, OrderLineIn, PoIn, PoLineIn, PoMatch, Val

PRICE_TOL = 0.005


def fmt_num(v: float) -> str:
    """1250 / 95.50, the way a price is written on a PO."""
    return str(int(v)) if float(v).is_integer() else f"{v:.2f}"


def _s(v) -> str:
    return "" if v is None else str(v)


# ---- rule 2: which quote -----------------------------------------------------------------
def suggest_quote(parts: set[str], quotes: dict[str, list[OrderLineIn]]) -> str | None:
    """The one quote whose order lines are exactly these parts; None when there is none or more than one."""
    hits = [q for q, ls in quotes.items() if {l.part_no for l in ls} == parts]
    return hits[0] if len(hits) == 1 else None


# ---- rule 6: a part number that is a typo of one on the order ----------------------------
def near_part(part: str, candidates: list[OrderLineIn], price: float | None) -> OrderLineIn | None:
    """An order line whose part number differs by two swapped digits or one digit, with the same unit price."""
    def close(a: str, b: str) -> bool:
        if len(a) != len(b) or a == b:
            return False
        diff = [i for i in range(len(a)) if a[i] != b[i]]
        if len(diff) == 1:
            return True
        return len(diff) == 2 and diff[1] == diff[0] + 1 and a[diff[0]] == b[diff[1]] and a[diff[1]] == b[diff[0]]

    hits = [c for c in candidates if close(part, c.part_no) and price is not None and abs(c.unit_price - price) < PRICE_TOL]
    return hits[0] if len(hits) == 1 else None


def _terms(order: list[OrderLineIn]) -> str | None:
    return next((l.terms for l in order if l.terms), None)


def _blocked(po: PoIn, findings: list[Finding], quote: str | None = None) -> PoMatch:
    lines = [LineResult(ln.row, None, _s(ln.part_no.value or ln.part_no.text), ["NOT_MATCHED"]) for ln in po.lines]
    return PoMatch(quote, lines, findings, blocked=True)


def match_po(po: PoIn, quotes: dict[str, list[OrderLineIn]], earlier_file: str | None = None,
             quote_override: str | None = None) -> PoMatch:
    """`earlier_file`: the file an earlier copy of this PO id came from. `quote_override`: the quote a reviewer
    chose when the PO named none or an unknown one."""
    f: list[Finding] = []
    po_id = po.po_no.value

    # 1. duplicate
    if earlier_file:
        f.append(Finding("DUPLICATE_PO", None, None, "po_no", _s(po_id or po.po_no.text), f"already on file: {earlier_file}"))
        return _blocked(po, f)

    # 2. the quote
    written = po.quote_no.value
    parts = {ln.part_no.value for ln in po.lines if ln.part_no.value}
    if written is None:
        sug = suggest_quote(parts, quotes)
        f.append(Finding("QUOTE_NOT_REFERENCED", None, None, "quote_no", "", sug or "", suggested_value=sug))
        quote = quote_override or sug  # lines are compared with the suggestion so the reviewer sees the result
    elif written not in quotes:
        sug = suggest_quote(parts, quotes)
        f.append(Finding("QUOTE_NOT_FOUND", None, None, "quote_no", written, "", suggested_value=sug))
        quote = quote_override
    else:
        quote = quote_override or written
    if quote is None or quote not in quotes:
        return _blocked(po, f)
    order = quotes[quote]

    # 3 + 4. match by part; group the PO lines that share an order line
    by_part: dict[str, OrderLineIn] = {}
    for o in order:
        by_part.setdefault(o.part_no, o)
    links: dict[int, tuple[OrderLineIn | None, bool]] = {}
    for ln in po.lines:
        o = by_part.get(ln.part_no.value)
        near = False
        if o is None and ln.part_no.value:
            taken = {by_part[p.part_no.value].line_no for p in po.lines if p.part_no.value in by_part}
            o = near_part(ln.part_no.value, [c for c in order if c.line_no not in taken], ln.unit_price.value)
            near = o is not None
        links[ln.row] = (o, near)
    groups: OrderedDict[int, list[PoLineIn]] = OrderedDict()
    for ln in po.lines:
        o, _ = links[ln.row]
        if o is not None:
            groups.setdefault(o.line_no, []).append(ln)

    seq = list(groups)
    asc = sorted(seq)
    reordered = {n for pos, n in enumerate(seq) if asc[pos] != n}

    results: list[LineResult] = []
    for ln in po.lines:
        o, near = links[ln.row]
        part = _s(ln.part_no.value or ln.part_no.text)
        lr = LineResult(ln.row, o.line_no if o else None, part, qty=ln.qty.value, unit_price=ln.unit_price.value,
                        requested_date=ln.requested_date.value)
        results.append(lr)
        if o is None:
            lr.results.append("PART_NOT_ON_ORDER")
            f.append(Finding("PART_NOT_ON_ORDER", ln.row, None, "part_no", part, ""))
            continue
        if near:
            lr.results.append("PART_NO_NEAR_MATCH")
            f.append(Finding("PART_NO_NEAR_MATCH", ln.row, o.line_no, "part_no", part, o.part_no, suggested_value=o.part_no))
        grp = groups[o.line_no]
        if len(grp) > 1:
            lr.flags.append("SPLIT")
            f.append(Finding("SPLIT", ln.row, o.line_no, "qty", _s(ln.qty.value), str(o.qty)))
        # 5. compare
        if ln is grp[0] and not any(g.qty.has("correction") or g.qty.value is None for g in grp):
            total = sum(g.qty.value for g in grp)
            if total != o.qty:
                lr.results.append("QTY_CHANGED")
                po_v = f"{total} ({'+'.join(str(g.qty.value) for g in grp)})" if len(grp) > 1 else str(total)
                f.append(Finding("QTY_CHANGED", ln.row, o.line_no, "qty", po_v, str(o.qty)))
        p = ln.unit_price
        if p.value is not None and not p.has("correction") and abs(p.value - o.unit_price) >= PRICE_TOL:
            lr.results.append("PRICE_CHANGED")
            f.append(Finding("PRICE_CHANGED", ln.row, o.line_no, "unit_price", fmt_num(p.value), fmt_num(o.unit_price)))
        d = ln.requested_date
        if d.value is not None and o.requested_date and not d.has("correction") and d.value != o.requested_date:
            lr.results.append("DATE_CHANGED")
            f.append(Finding("DATE_CHANGED", ln.row, o.line_no, "requested_date", d.value, o.requested_date))
        if o.line_no in reordered:
            lr.flags.append("REORDERED")
            f.append(Finding("REORDERED", ln.row, o.line_no, "line_no", str(ln.row), str(o.line_no)))
        _reading_findings(f, ln, o)

    # header: terms; order lines the PO leaves out
    so_terms = _terms(order)
    if po.terms.value and so_terms and po.terms.value != so_terms:
        f.append(Finding("TERMS_CHANGED", None, None, "terms", po.terms.value, so_terms))
    used = set(groups) | {o.line_no for o, near in links.values() if o is not None and near}
    for o in order:
        if o.line_no not in used:
            f.append(Finding("SO_LINE_NOT_ORDERED", None, o.line_no, "part_no", "", o.part_no))
    for name, v, canon in (("po_no", po.po_no, po.po_no.value), ("quote_no", po.quote_no, po.quote_no.value)):
        if v.has("normalized"):
            f.append(Finding("VALUE_NORMALIZED", None, None, name, v.text, _s(canon)))
    return PoMatch(quote, results, f)


def _reading_findings(f: list[Finding], ln: PoLineIn, o: OrderLineIn) -> None:
    """Doubts the reader raised about this line, and writing it had to normalise."""
    fields = (("part_no", ln.part_no, lambda v: _s(v)), ("qty", ln.qty, lambda v: _s(v)),
              ("unit_price", ln.unit_price, lambda v: fmt_num(v) if v is not None else ""),
              ("requested_date", ln.requested_date, lambda v: _s(v)))
    for name, v, show in fields:
        true = show(v.value)
        if v.has("lookalike_fixed"):
            f.append(Finding("AMBIGUOUS_CHARACTER", ln.row, o.line_no, name, v.raw or v.text, true))
        if v.has("correction"):
            f.append(Finding("CORRECTION_ON_PO", ln.row, o.line_no, name, v.text, true))
        if v.has("ditto"):
            f.append(Finding("DITTO_MARK", ln.row, o.line_no, name, v.raw or v.text, true))
        if v.has("normalized") and not v.has("lookalike_fixed") and not v.has("ditto"):
            f.append(Finding("VALUE_NORMALIZED", ln.row, o.line_no, name, v.text, true))
