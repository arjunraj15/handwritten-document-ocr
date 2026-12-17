"""What each routing-sheet field may contain, and decoding a cell read against that.

PaddleOCR's recogniser outputs, for every slice of the cell image, a probability for every
character it knows. The plain reading takes the most likely character each time. On this
handwriting that is often almost right: the slash in a date is read as "1" (57% "1", 41%
"/"), and a written zero as the letter "O" (62% "O", 33% "0"). "1219" is not a date and
"O" is not a quantity, so we search the same probabilities for the most likely reading that
*does* fit the field (CTC prefix beam search limited to that field's format).

Rules:
- A reading that already fits its field is never changed.
- If the best fitting reading is far less likely than the plain one, the writer probably
  wrote something else (a dash, "N/A"): keep the plain reading and flag `unexpected_format`.
- If any letter or digit was changed, added or dropped to make it fit ("O" -> "0",
  "72/14" -> "12/14"), flag `lookalike_fixed` for review: the guess may be wrong.
- If only punctuation the format requires (the date slash in place of a "1") or forbids
  (a stray dot) changed, or only letter case ("Js" -> "JS"), flag `format_fixed`, which is
  informational.
"""
from __future__ import annotations

import math
from collections import defaultdict
from dataclasses import dataclass
from difflib import SequenceMatcher

from app.ocr.engine import CharProbs

DIGITS = "0123456789"
UPPER = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
LETTERS = UPPER + UPPER.lower()
SEP = "/-."

# A format is a list of alternatives; each alternative is a list of segments
# (allowed characters, min count, max count). Literal words are one segment per letter.
Segment = tuple[str, int, int]


def _lit(word: str) -> list[Segment]:
    return [(ch, 1, 1) for ch in word]


_UNITS = [_lit(u) for u in ("min", "mins", "h", "hr", "hrs")]

FORMATS: dict[str, list[list[Segment]]] = {
    "integer": [[(DIGITS, 1, 7)]],
    "decimal": [
        [(DIGITS, 1, 3)],
        [(DIGITS, 0, 3), (".", 1, 1), (DIGITS, 1, 2)],
        [(DIGITS, 1, 2), (":", 1, 1), (DIGITS, 2, 2)],  # 2:15
        *[[(DIGITS, 1, 3), (".", 0, 1), (DIGITS, 0, 2), (" ", 0, 1), *u] for u in _UNITS],  # 45 min
    ],
    "date": [
        [(DIGITS, 1, 2), (s, 1, 1), (DIGITS, 1, 2)] for s in SEP
    ] + [
        [(DIGITS, 1, 2), (s, 1, 1), (DIGITS, 1, 2), (s, 1, 1), (DIGITS, n, n)] for s in SEP for n in (2, 4)
    ],
    "initials": [[(UPPER, 1, 3)]],  # "JS", "LB"
}
# A person on the sheet: initials, or a printed name ("D. Kowalski", "D.Kowalski", "Daniel Kowalski",
# "J. Smith-Jones").
_NAME: list[Segment] = [(LETTERS, 1, 12), (".", 0, 1), (" ", 0, 1), (LETTERS, 2, 20), ("-'", 0, 1), (LETTERS, 0, 20)]
FORMATS["person"] = [*FORMATS["initials"], _NAME]
# An inspection stamp: one or two letters and a number ("Q14"), with or without the word INSP
# printed on the stamp above it. Inspectors may also write initials or a name.
_STAMP: list[Segment] = [(UPPER, 1, 2), (DIGITS, 1, 3)]
FORMATS["inspector"] = [*FORMATS["person"], _STAMP, [*_lit("INSP"), (" ", 0, 1), *_STAMP]]

# Purchase order (POC 2). Letters that are part of the shape are written either case ("pn-44", "Net 30").
_PN = [("Pp", 1, 1), ("Nn", 1, 1), ("-.", 0, 1), (" ", 0, 1), (DIGITS, 1, 4)]
FORMATS["part_no"] = [_PN]
FORMATS["quote_id"] = [[("Qq", 1, 1), ("Tt", 1, 1), ("-.", 0, 1), (" ", 0, 1), (DIGITS, 3, 5)]]
FORMATS["po_no"] = [[("Pp", 1, 1), ("Oo", 1, 1), ("-.", 0, 1), (" ", 0, 1), (DIGITS, 3, 6)], [(DIGITS, 3, 6)]]
_MONEY_NUM = [[(DIGITS, 1, 6)], [(DIGITS, 1, 6), (".", 1, 1), (DIGITS, 1, 2)],
              [(DIGITS, 1, 3), (",", 1, 1), (DIGITS, 3, 3)], [(DIGITS, 1, 3), (",", 1, 1), (DIGITS, 3, 3), (".", 1, 1), (DIGITS, 1, 2)]]
FORMATS["money"] = [alt for alt in _MONEY_NUM] + [[("$", 1, 1), *alt] for alt in _MONEY_NUM]
FORMATS["terms"] = [[("Nn", 1, 1), ("Ee", 1, 1), ("Tt", 1, 1), (" ", 0, 1), (DIGITS, 1, 3)]]

FIELD_FORMAT: dict[str, str] = {
    "job_no": "integer",
    "qty_ordered": "integer",
    "op_seq": "integer",
    "qty_good": "integer",
    "qty_scrap": "integer",
    "hours": "decimal",
    "total_hours": "decimal",
    "date": "date",
    "date_started": "date",
    "date_completed": "date",
    "due_date": "date",
    "operator": "person",
    "inspector": "inspector",
}

# Purchase order fields (a different form, so a different table: "part_no" on a routing sheet is free text).
FIELD_FORMAT_PO: dict[str, str] = {
    "po_no": "po_no", "quote_no": "quote_id", "po_date": "date", "terms": "terms",
    "line_no": "integer", "part_no": "part_no", "qty": "integer", "unit_price": "money", "requested_date": "date",
}

# Characters that look like digits, for readings that come without probabilities
# (page-level OCR lines).
LOOKALIKE_DIGITS = str.maketrans({"O": "0", "o": "0", "D": "0", "Q": "0", "l": "1", "I": "1", "|": "1",
                                   "S": "5", "s": "5", "Z": "2", "B": "8"})

MIN_PATH_RATIO = 1e-3  # best fitting reading vs plain reading; below this, don't force it
BEAM = 12
MIN_CHAR_P = 1e-4


def format_of(field: str | None, form: str = "routing") -> str | None:
    return (FIELD_FORMAT_PO if form == "purchase_order" else FIELD_FORMAT).get(field or "")


def alphabet(fmt: str) -> str:
    chars = {c for alt in FORMATS[fmt] for cs, _, _ in alt for c in cs}
    return "".join(sorted(chars))


def _walk(segs: list[Segment], s: str, i: int, k: int, c: int, partial: bool) -> bool:
    if i == len(s):
        if partial:
            return True
        if k < len(segs) and c < segs[k][1]:
            return False
        return all(lo == 0 for _, lo, _ in segs[k + 1:])
    if k == len(segs):
        return False
    cs, lo, hi = segs[k]
    if c < hi and s[i] in cs and _walk(segs, s, i + 1, k, c + 1, partial):
        return True
    return c >= lo and _walk(segs, s, i, k + 1, 0, partial)


def _plausible(fmt: str, s: str) -> bool:
    """Beyond the shape: a date must have a real month and day."""
    if fmt != "date":
        return True
    for sep in SEP:
        if sep in s:
            parts = s.split(sep)
            m, d = int(parts[0]), int(parts[1])
            return 1 <= m <= 12 and 1 <= d <= 31
    return False


def fits(fmt: str, text: str, partial: bool = False) -> bool:
    if not partial and not text:
        return False
    return any(_walk(alt, text, 0, 0, 0, partial) for alt in FORMATS[fmt]) and (partial or _plausible(fmt, text))


@dataclass
class FormatRead:
    text: str
    confidence: float | None  # how sure, given the field's format, among readings that fit it
    # (None: unchanged from the plain reading)
    flag: str | None  # format_fixed | lookalike_fixed | unexpected_format | None (only spaces removed)


def constrained_decode(cp: CharProbs, fmt: str) -> list[tuple[str, float]]:
    """CTC prefix beam search over characters allowed by `fmt`.

    Returns complete readings that fit the format, most likely first, with probabilities.
    """
    col = {ch: i for i, ch in enumerate(cp.chars)}
    allowed = [(ch, col[ch]) for ch in alphabet(fmt) if ch in col]
    probs = cp.probs
    beams: dict[str, list[float]] = {"": [1.0, 0.0]}  # prefix -> [ends in blank, ends in char]
    log_scale = 0.0
    for t in range(probs.shape[0]):
        row = probs[t]
        nxt: dict[str, list[float]] = defaultdict(lambda: [0.0, 0.0])
        for prefix, (pb, pnb) in beams.items():
            total = pb + pnb
            nxt[prefix][0] += total * row[0]
            last = prefix[-1] if prefix else None
            if last is not None:
                nxt[prefix][1] += pnb * row[col[last]]
            for ch, j in allowed:
                p = row[j]
                if p < MIN_CHAR_P:
                    continue
                new = prefix + ch
                if not fits(fmt, new, partial=True):
                    continue
                nxt[new][1] += (pb if ch == last else total) * p
        ranked = sorted(nxt.items(), key=lambda kv: -(kv[1][0] + kv[1][1]))[:BEAM]
        top = ranked[0][1][0] + ranked[0][1][1] if ranked else 0.0
        if top <= 0:
            return []
        beams = {k: [v[0] / top, v[1] / top] for k, v in ranked}
        log_scale += math.log(top)
    out = [(k, (v[0] + v[1])) for k, v in beams.items() if fits(fmt, k)]
    out.sort(key=lambda kv: -kv[1])
    # back to real probabilities (beams were rescaled every step)
    return [(k, math.exp(math.log(p) + log_scale) if p > 0 else 0.0) for k, p in out]


def read_with_format(raw: str, cp: CharProbs | None, fmt: str | None) -> FormatRead | None:
    """Return a format-checked reading, or None when nothing applies (no format, or the
    plain reading already fits)."""
    raw = (raw or "").strip()
    if fmt is None or not raw or fits(fmt, raw):
        return None
    compact = raw.replace(" ", "")
    if fits(fmt, compact):  # "2 .0": a gap between strokes read as a space
        return FormatRead(compact, None, None)
    if cp is not None:
        found = constrained_decode(cp, fmt)
        if found:
            best, p_best = found[0]
            ratio = p_best / math.exp(cp.best_path_logp) if cp.best_path_logp > -700 else 0.0
            if ratio >= MIN_PATH_RATIO:
                conf = p_best / sum(p for _, p in found)
                best = _tidy(fmt, best)
                return FormatRead(best, round(conf, 4), _what_changed(raw, best))
    # No probabilities (or nothing plausible fits): a plain swap, if that fits.
    if fmt in ("initials", "person", "inspector"):
        swapped = _person_swap(fmt, raw)
    elif fmt in ("decimal", "money"):
        swapped = raw.translate(LOOKALIKE_DIGITS)
    else:
        swapped = compact.translate(LOOKALIKE_DIGITS)
        if fmt == "integer":
            swapped = swapped.strip(".,'`")  # a speck read as a dot: "198." / ".95"
    if swapped != raw and fits(fmt, swapped):
        flag = _what_changed(raw, swapped)
        return FormatRead(swapped, 0.5 if flag == "lookalike_fixed" else None, flag)
    return FormatRead(raw, 0.0, "unexpected_format")


def _person_swap(fmt: str, raw: str) -> str:
    """Look-alikes in a person field, for readings without probabilities: short readings are
    initials ("j.s" -> "JS"); a stamp keeps its letter and reads the rest as digits ("QO9" -> "Q09");
    in a name, digits are letters ("0. Whitaker" -> "O. Whitaker")."""
    compact = raw.replace(" ", "")
    bare = compact.replace(".", "")
    if len(bare) <= 3 and bare.isalpha():
        return bare.upper()
    if fmt == "inspector":
        t = bare.upper()
        if t.startswith("INSP"):
            t = t[4:]
        if 2 <= len(t) <= 4 and t[0].isalpha():
            stamp = t[0] + t[1:].translate(LOOKALIKE_DIGITS)
            if fits(fmt, stamp):
                return stamp
    return " ".join(raw.split()).translate(str.maketrans({"0": "O", "1": "l", "5": "S", "8": "B"}))


def _tidy(fmt: str, text: str) -> str:
    """A date we rebuilt is written with slashes, whichever separator the search found."""
    if fmt == "date":
        for sep in SEP:
            text = text.replace(sep, "/")
    return text


def _what_changed(raw: str, fixed: str) -> str:
    """`format_fixed` if only punctuation or letter case changed, else `lookalike_fixed`.

    A letter or digit swapped for punctuation one-for-one is allowed: that is the date slash
    the recogniser read as "1".
    """
    a, b = raw.replace(" ", "").upper(), fixed.replace(" ", "").upper()
    for op, i1, i2, j1, j2 in SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        old, new = a[i1:i2], b[j1:j2]
        if op == "equal":
            continue
        if any(ch.isalnum() for ch in new):
            return "lookalike_fixed"  # a letter or digit appeared or changed
        if any(ch.isalnum() for ch in old) and (op == "delete" or len(old) != len(new)):
            return "lookalike_fixed"  # a letter or digit was dropped
    return "format_fixed"
