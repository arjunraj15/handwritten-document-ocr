"""One purchase order as data: the header and the lines, each value with its confidence and its source cell.

Built from the cells the reader stored (`sheet_cells`), the same way POC 1's sheet record is. Parsing turns what
was written into the value that is compared with the sales order: `PN44` -> `PN-44`, `12/29` -> the next 12/29
after the PO date, `1,180.00` -> 1180. When the writing is not in the form the PO normally uses, the value is
flagged `normalized` (information, not a review item). Text that will not parse gets `value: None` and
`unparsed` (review).
"""
from __future__ import annotations

import re
from datetime import date, timedelta
from typing import Any

HEADER_FIELDS = ("po_no", "quote_no", "po_date", "terms")
LINE_FIELDS = ("part_no", "qty", "unit_price", "requested_date")
REVIEW_FLAGS = {  # kept in step with routing.cells.REVIEW_FLAGS, plus parsing
    "unread_ink", "readings_disagree", "struck_through", "low_contrast", "smudged", "low_confidence", "spans_cells",
    "lookalike_fixed", "unexpected_format", "vlm_unclear", "correction", "vlm_only", "vlm_row_mismatch", "unparsed", "ditto",
}


def _squash(t: str) -> str:
    return re.sub(r"\s+", "", t or "")


def parse_po_no(t: str):
    m = re.fullmatch(r"(?i)(?:p\s*o)?[\s.\-]*(\d{3,6})", t.strip())
    return (f"PO-{m.group(1)}", f"PO-{m.group(1)}") if m else (None, None)


def parse_quote(t: str):
    m = re.fullmatch(r"(?i)q\s*t[\s.\-]*(\d{3,5})", t.strip())
    return (f"QT-{m.group(1)}", f"QT-{m.group(1)}") if m else (None, None)


def parse_part(t: str):
    m = re.fullmatch(r"(?i)p\s*n[\s.\-]*(\d{1,4})", t.strip())
    return (f"PN-{m.group(1)}", f"PN-{m.group(1)}") if m else (None, None)


def parse_qty(t: str):
    s = t.replace(",", "").strip()
    return (int(float(s)), str(int(float(s)))) if re.fullmatch(r"\d+(\.0+)?", s) else (None, None)


def parse_money(t: str):
    s = t.replace("$", "").replace(",", "").strip()
    if not re.fullmatch(r"\d+(\.\d{1,2})?", s):
        return None, None
    v = float(s)
    return v, (str(int(v)) if v.is_integer() else f"{v:.2f}")


def parse_terms(t: str):
    m = re.fullmatch(r"(?i)net\s*(\d{1,3})", t.strip())
    return (f"Net {m.group(1)}", f"Net {m.group(1)}") if m else (None, None)


def parse_date(t: str, ref: date | None):
    """M/D/YY, M/D/YYYY, or M/D (the first such date from a month before the PO date). The date is the
    ISO string; the second value is how a PO normally writes it (M/D/YY)."""
    m = re.fullmatch(r"(\d{1,2})[/\-.](\d{1,2})(?:[/\-.](\d{2}|\d{4}))?", t.strip())
    if not m:
        return None, None
    mo, d, y = int(m.group(1)), int(m.group(2)), m.group(3)
    try:
        if y:
            year = int(y) + (2000 if len(y) == 2 else 0)
            v = date(year, mo, d)
        else:
            base = (ref or date.today()) - timedelta(days=31)
            v = next(date(yr, mo, d) for yr in (base.year, base.year + 1) if date(yr, mo, d) >= base)
    except (ValueError, StopIteration):
        return None, None
    return v.isoformat(), f"{v.month}/{v.day}/{v.year % 100}"


def struck_last(cell) -> str | None:
    """A value crossed out and rewritten reads as both numbers ("12 10"): the one written last is the value."""
    if "struck_through" not in (cell.flags or []):
        return None
    toks = (getattr(cell, "ocr_text", "") or "").split()
    return toks[-1] if len(toks) >= 2 else None


def _text(cell) -> str:
    return struck_last(cell) or cell.text or ""


def _value(cell, parsed, canonical, extra_flags=()) -> dict[str, Any]:
    text = (cell.text or "").strip()
    flags = list(cell.flags or [])
    if "struck_through" in flags:  # crossed out and rewritten: the value waits for a person to confirm it
        flags.append("correction")
    if struck_last(cell):
        text = f"{' '.join((cell.ocr_text or '').split()[:-1])} -> {struck_last(cell)}"
    for f in extra_flags:
        if f not in flags:
            flags.append(f)
    if text and parsed is None:
        flags.append("unparsed")
    elif text and canonical is not None and "correction" not in flags and _squash(text) != _squash(canonical):
        flags.append("normalized")
    return {
        "value": parsed, "text": text, "raw": (getattr(cell, "ocr_text", "") or "").strip(), "confidence": cell.confidence,
        "needs_review": bool(cell.needs_review) or "unparsed" in flags or "ditto" in flags,
        "flags": flags, "cell_id": str(cell.id) if getattr(cell, "id", None) else None,
    }


def _empty() -> dict[str, Any]:
    return {"value": None, "text": "", "raw": "", "confidence": 1.0, "needs_review": False, "flags": ["blank"], "cell_id": None}


def _ref_date(po_date: str | None) -> date | None:
    return date.fromisoformat(po_date) if po_date else None


DITTO = re.compile(r"^[\"'“”‘’″〃,.:;|~=\-_ ]{1,3}$|^(?i:do|ditto|same)\.?$")


def build_po_record(doc, cells) -> dict[str, Any]:
    by_field: dict[tuple[str, int | None], Any] = {(c.field, c.row): c for c in cells}
    header: dict[str, dict] = {}
    parsers = {"po_no": parse_po_no, "quote_no": parse_quote, "terms": parse_terms}
    for f in HEADER_FIELDS:
        c = by_field.get((f, None))
        if c is None or c.blank:
            header[f] = _empty()
        elif f == "po_date":
            header[f] = _value(c, *parse_date(c.text, None))
        else:
            header[f] = _value(c, *parsers[f](c.text))
    ref = _ref_date(header["po_date"]["value"])

    rows = sorted({c.row for c in cells if c.row is not None})
    lines: list[dict] = []
    skipped: list[int] = []
    for r in rows:
        row: dict[str, Any] = {"row": r}
        present = False
        for f in ("line_no", *LINE_FIELDS):
            c = by_field.get((f, r))
            if c is None or c.blank:
                row[f] = _empty()
                continue
            t = _text(c)
            if f != "line_no" and t.strip():
                present = True  # only a line something was read from counts (scanner specks are ink, not a line)
            if f == "part_no":
                row[f] = _value(c, *parse_part(t))
            elif f == "qty":
                row[f] = _value(c, *parse_qty(t))
            elif f == "unit_price":
                row[f] = _value(c, *parse_money(t)) if not DITTO.match(t.strip()) else _ditto(c)
            elif f == "requested_date":
                row[f] = _value(c, *parse_date(t, ref))
            else:
                row[f] = _value(c, *parse_qty(t))
        if present:
            lines.append(row)
        elif sum(1 for f in LINE_FIELDS if "unread_ink" in (by_field.get((f, r)).flags if by_field.get((f, r)) else [])) >= 2:
            skipped.append(r)  # ink in several cells but nothing readable: worth a look, not a line
    _resolve_ditto(lines)
    notes = by_field.get(("notes", None))
    checks = _checks(header, lines)
    checks += [{"code": "unread_row", "row": r, "message": f"row {r} has marks that could not be read"} for r in skipped]
    return {
        "document_id": str(doc.id), "filename": doc.filename, "header": header, "lines": lines,
        "notes": (notes.text or "").strip() if notes is not None and not notes.blank else "",
        "checks": checks, "needs_review": any(v["needs_review"] for v in [*header.values(), *(x for ln in lines for k, x in ln.items() if k != "row")]),
    }


def _ditto(cell) -> dict[str, Any]:
    v = _value(cell, None, None)
    v["flags"] = [f for f in v["flags"] if f != "unparsed"] + ["ditto"]
    v["needs_review"] = True
    return v


def _resolve_ditto(lines: list[dict]) -> None:
    """A ditto mark means "same as the line above": take that line's value, but keep it in review.
    A one-character price is a mark the reader took for a digit ("1"): no real price is one character."""
    prev = None
    for ln in lines:
        v = ln["unit_price"]
        if prev is not None and "ditto" not in v["flags"] and len(v["text"].strip()) == 1:
            v["flags"] = [f for f in v["flags"] if f not in ("normalized",)] + ["ditto"]
            v["needs_review"] = True
        if "ditto" in v["flags"] and prev is not None and prev["value"] is not None:
            v["value"] = prev["value"]
        if v["value"] is not None or "ditto" in v["flags"]:
            prev = v


def _checks(header: dict, lines: list[dict]) -> list[dict]:
    out = []
    if header["po_no"]["value"] is None:
        out.append({"code": "missing_po_no", "message": "No readable PO number"})
    if not lines:
        out.append({"code": "no_lines", "message": "No order lines were read"})
    for ln in lines:
        miss = [f for f in ("part_no", "qty") if ln[f]["value"] is None]
        if miss:
            out.append({"code": "line_incomplete", "row": ln["row"], "message": f"line {ln['row']}: no {', '.join(miss)}"})
    return out


CSV_HEADER = ["po_id", "quote_id", "line_no", "part_no", "qty", "unit_price", "requested_date", "terms", "needs_review"]


def record_rows(rec: dict) -> list[list]:
    h = rec["header"]
    out = []
    for ln in rec["lines"]:
        out.append([h["po_no"]["value"] or h["po_no"]["text"], h["quote_no"]["value"] or h["quote_no"]["text"], ln["row"],
                    *(ln[f]["value"] if ln[f]["value"] is not None else ln[f]["text"] for f in LINE_FIELDS),
                    h["terms"]["value"] or h["terms"]["text"],
                    "yes" if any(ln[f]["needs_review"] for f in LINE_FIELDS) else ""])
    return out
