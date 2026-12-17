"""Per-cell reading: what ink is in each box, and what it says.

For every field cell we:
- measure the ink (blank? faint pencil? smudged? struck through?),
- collect the page-level OCR lines that fall inside it,
- re-read the cell on its own (a tight crop reads handwriting better than the whole page),
- pick a value and a confidence. If the two readings disagree, the cell is flagged for review.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

import cv2
import numpy as np

from app.routing.formats import format_of, read_with_format
from app.routing.layout import FieldCell, TextBox

BORDER_PAD = 5  # px trimmed inside each box so the ruled lines are not counted as ink
INK_DARKNESS = 30  # grey levels below the paper to count as ink
MIN_SPECK_PX = 20  # connected ink smaller than this is scanner speckle
MIN_INK_PX = 100  # less ink than this = blank cell
FAINT_DARKNESS = 85  # median ink darkness below this = faint (pencil, light pen)
# Smudge: a solid blob (pen strokes fill little of their box) that is mostly soft grey
# rather than crisp ink. Both are needed: thick felt-tip letters are dense but crisp.
SMUDGE_FILL = 0.72
SMUDGE_SOFT = 0.45
SMUDGE_MIN_SIDE = 30
STRIKE_MIN_W = 50  # px; a strike-through is a straight horizontal run at least this wide...
STRIKE_W_PER_TEXT_H = 1.6  # ...and much wider than the writing is tall (digit bars are not)
STRIKE_MAX_H_FRAC = 0.35  # ...and thin compared with the writing
CROP_PAD = 8
STAMP_FRAME_FRAC = 0.8  # an ink component this close to the size of all the ink is a stamp's frame
STAMP_WORD = re.compile(r"^\s*[I1l|][NM]S[PR][\s.:]*", re.IGNORECASE)  # "INSP" printed on the stamp


@dataclass
class InkStats:
    blank: bool
    ink_px: int
    darkness: float  # median darkness of ink pixels (0-255)
    fill: float  # largest ink-blob fill ratio (smudge indicator)
    soft: float  # share of ink pixels much lighter than the darkest strokes (smudge indicator)
    bbox: tuple[int, int, int, int] | None  # ink bounds in layout px
    struck: bool


@dataclass
class CellReading:
    fc: FieldCell
    ink: InkStats
    line_indices: list[int] = field(default_factory=list)  # OCR lines inside this cell
    ocr_text: str = ""
    ocr_confidence: float | None = None
    reread_text: str | None = None
    reread_confidence: float | None = None
    reread_probs: object | None = None  # engine.CharProbs for the re-read, when available
    text: str = ""
    confidence: float = 0.0
    flags: list[str] = field(default_factory=list)
    writer_id: int | None = None
    form: str = "routing"  # which form the field belongs to (field formats differ per form)


def value_region(fc: FieldCell) -> tuple[int, int, int, int]:
    """Part of the box that holds the value: inside the rules, below any printed label."""
    c = fc.cell
    x0, y0, x1, y1 = c.x0 + BORDER_PAD, c.y0 + BORDER_PAD, c.x1 - BORDER_PAD, c.y1 - BORDER_PAD
    if fc.section in ("header", "footer"):
        top = int(fc.label.y1) + 2 if fc.label is not None else c.y0 + int(c.h * 0.25)
        y0 = max(y0, min(top, y1 - 10))
    return x0, y0, x1, y1


def ink_stats(gray: np.ndarray, region: tuple[int, int, int, int]) -> InkStats:
    x0, y0, x1, y1 = region
    crop = gray[max(y0, 0) : max(y1, 0), max(x0, 0) : max(x1, 0)]
    if crop.size == 0:
        return InkStats(True, 0, 0.0, 0.0, 0.0, None, False)
    paper = float(np.percentile(crop, 90))
    dark = np.clip(paper - crop.astype(np.float32), 0, 255)
    mask = (dark > INK_DARKNESS).astype(np.uint8)

    n, labels, stats, _ = cv2.connectedComponentsWithStats(mask, connectivity=8)
    keep = np.zeros(n, bool)
    keep[1:] = stats[1:, cv2.CC_STAT_AREA] >= MIN_SPECK_PX
    mask = keep[labels].astype(np.uint8)
    ink_px = int(mask.sum())
    if ink_px < MIN_INK_PX:
        return InkStats(True, ink_px, 0.0, 0.0, 0.0, None, False)

    ys, xs = np.nonzero(mask)
    bx0, by0, bx1, by1 = int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1
    ink_dark = dark[mask > 0]
    darkness = float(np.median(ink_dark))
    soft = float((ink_dark < 0.55 * np.percentile(ink_dark, 95)).mean())

    # Smudge: a solid blob. Pen strokes fill only a small part of their bounding box.
    fill = 0.0
    for i in range(1, n):
        if keep[i]:
            _, _, cw, ch, area = stats[i]
            if cw >= SMUDGE_MIN_SIDE and ch >= SMUDGE_MIN_SIDE:
                fill = max(fill, area / float(cw * ch))

    # Strike-through: a long, thin, straight horizontal run across the middle of the writing.
    text_h = by1 - by0
    min_w = max(STRIKE_MIN_W, int(STRIKE_W_PER_TEXT_H * text_h))
    horiz = cv2.morphologyEx(mask, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (min_w, 1)))
    struck = False
    if horiz.any():
        hn, _, hst, _ = cv2.connectedComponentsWithStats(horiz, connectivity=8)
        for i in range(1, hn):
            sx, sy, sw, sh, _ = hst[i]
            mid = sy + sh / 2
            if sh <= STRIKE_MAX_H_FRAC * text_h and by0 + 0.25 * text_h <= mid <= by0 + 0.75 * text_h:
                struck = True
                break

    return InkStats(
        False, ink_px, darkness, fill, soft, (bx0 + x0, by0 + y0, bx1 + x0, by1 + y0), struck
    )


def stamp_code_bbox(gray: np.ndarray, ink: InkStats) -> tuple[int, int, int, int] | None:
    """If the ink is a rubber stamp (a frame around the text), the box of its last text line:
    "INSP" over "Q14" -> the "Q14". None when there is no frame (handwritten initials).

    The frame is found as one ink component nearly as big as all the ink, which holds even
    when the stamp is applied at a slant.
    """
    if ink.bbox is None:
        return None
    x0, y0, x1, y1 = ink.bbox
    crop = gray[y0:y1, x0:x1]
    if crop.size == 0:
        return None
    paper = float(np.percentile(gray[max(y0 - 10, 0) : y1 + 10, max(x0 - 10, 0) : x1 + 10], 90))
    mask = (np.clip(paper - crop.astype(np.float32), 0, 255) > INK_DARKNESS).astype(np.uint8)
    n, labels, stats, _ = cv2.connectedComponentsWithStats(mask, connectivity=8)
    H, W = mask.shape
    frames = [i for i in range(1, n) if stats[i, cv2.CC_STAT_WIDTH] >= STAMP_FRAME_FRAC * W
              and stats[i, cv2.CC_STAT_HEIGHT] >= STAMP_FRAME_FRAC * H]
    if len(frames) != 1:
        return None
    text = np.isin(labels, [i for i in range(1, n) if i != frames[0]
                            and stats[i, cv2.CC_STAT_AREA] >= MIN_SPECK_PX // 4]).astype(np.uint8)
    rows = np.flatnonzero(text.any(axis=1))
    if rows.size == 0:
        return None
    # text lines = runs of rows with ink; the code is the last one
    breaks = np.flatnonzero(np.diff(rows) > 1)
    start = rows[breaks[-1] + 1] if breaks.size else rows[0]
    band = text[start : rows[-1] + 1]
    cols = np.flatnonzero(band.any(axis=0))
    if band.shape[0] < 0.15 * H or cols.size == 0:
        return None
    return x0 + int(cols[0]), y0 + int(start), x0 + int(cols[-1]) + 1, y0 + int(rows[-1]) + 1


def crop_for_reread(image: np.ndarray, ink: InkStats, gray: np.ndarray | None = None,
                    field: str | None = None) -> np.ndarray | None:
    """The cell's ink, padded, for a recognition-only re-read. An inspection stamp is read from
    its code line only: the frame and the two-line layout make the recogniser drop characters."""
    if ink.bbox is None:
        return None
    h, w = image.shape[:2]
    x0, y0, x1, y1 = ink.bbox
    if field == "inspector" and gray is not None:
        x0, y0, x1, y1 = stamp_code_bbox(gray, ink) or (x0, y0, x1, y1)
    x0, y0 = max(x0 - CROP_PAD, 0), max(y0 - CROP_PAD, 0)
    x1, y1 = min(x1 + CROP_PAD, w), min(y1 + CROP_PAD, h)
    if x1 - x0 < 4 or y1 - y0 < 4:
        return None
    return image[y0:y1, x0:x1].copy()


def assign_lines(readings: list[CellReading], boxes: list[TextBox]) -> list[int]:
    """Put each OCR line in the cell it overlaps most. Returns lines that span several cells."""
    spanning: list[int] = []
    for b in boxes:
        overlaps = []
        for r in readings:
            x0, y0, x1, y1 = value_region(r.fc)
            ov = max(min(x1, b.x1) - max(x0, b.x0), 0) * max(min(y1, b.y1) - max(y0, b.y0), 0)
            if ov > 0:
                overlaps.append((ov, r))
        if not overlaps:
            continue
        overlaps.sort(key=lambda t: t[0], reverse=True)
        best_ov, best = overlaps[0]
        if best_ov < 0.3 * b.area:
            continue  # mostly outside value regions (e.g. a printed label)
        best.line_indices.append(b.index)
        if len(overlaps) > 1 and overlaps[1][0] >= 0.2 * b.area:
            spanning.append(b.index)
    return spanning


def _same(a: str, b: str) -> bool:
    return "".join(a.split()).upper() == "".join(b.split()).upper()


def _with_format(text: str, conf: float, probs, fmt: str | None) -> tuple[float, str, str | None]:
    """Check a reading against its field's format. Returns (confidence, text, flag)."""
    fr = read_with_format(text, probs, fmt)
    if fr is None:
        return conf, text, None
    if fr.flag == "unexpected_format":
        return conf, text, fr.flag
    if fr.confidence is None:
        return conf, fr.text, fr.flag
    return (fr.confidence if probs is not None else min(conf, fr.confidence)), fr.text, fr.flag


def decide(r: CellReading, min_confidence: float) -> None:
    """Choose the cell value from the page OCR and the re-read, and set review flags."""
    if r.ink.blank:
        r.text, r.confidence = "", 1.0
        r.flags.append("blank")
        return

    # (confidence, text, source, format flag). The raw readings stay in ocr_text / reread_text.
    fmt = format_of(r.fc.field, r.form)
    ocr_text, reread_text = r.ocr_text, r.reread_text
    if r.fc.field == "inspector":  # the word printed on a stamp is not part of the value
        ocr_text = STAMP_WORD.sub("", ocr_text or "") or ocr_text
        reread_text = STAMP_WORD.sub("", reread_text or "") or reread_text
    candidates = []
    cell_read = None
    if reread_text:
        cell_read = _with_format(reread_text, r.reread_confidence or 0.0, r.reread_probs, fmt)
        candidates.append((*cell_read, "cell"))
    if ocr_text:
        if (cell_read is not None and cell_read[2] != "unexpected_format"
                and "".join(ocr_text.split()) == "".join(reread_text.split())):
            page_read = (min(r.ocr_confidence or 0.0, cell_read[0]) if cell_read[2] else r.ocr_confidence or 0.0,
                         cell_read[1], cell_read[2])  # same raw text: same format decision
        else:
            page_read = _with_format(ocr_text, r.ocr_confidence or 0.0, None, fmt)
        candidates.insert(0, (*page_read, "page"))
    if fmt and any(c[2] != "unexpected_format" for c in candidates):
        candidates = [c for c in candidates if c[2] != "unexpected_format"]
    if not candidates:
        r.text, r.confidence = "", 0.0
        r.flags.append("unread_ink")
    else:
        conf, text, flag, _ = max(candidates, key=lambda c: c[0])
        r.text, r.confidence = text, conf
        if flag:
            r.flags.append(flag)
        if len(candidates) == 2 and not _same(candidates[0][1], candidates[1][1]):
            r.flags.append("readings_disagree")
            r.confidence = min(c[0] for c in candidates)

    if r.ink.struck:
        r.flags.append("struck_through")
    if r.ink.darkness < FAINT_DARKNESS:
        r.flags.append("low_contrast")
    if r.ink.fill > SMUDGE_FILL and r.ink.soft > SMUDGE_SOFT:
        r.flags.append("smudged")
    if r.confidence < min_confidence:
        r.flags.append("low_confidence")


REVIEW_FLAGS = {
    "unread_ink", "readings_disagree", "struck_through", "low_contrast", "smudged", "low_confidence",
    "spans_cells",
    "lookalike_fixed",  # a letter or digit was changed to fit the field (O -> 0, 72/14 -> 12/14)
    "unexpected_format",  # the reading does not fit the field (e.g. letters in a quantity)
    # VLM workflow
    "vlm_unclear",  # the model said a character could be read two ways
    "correction",  # the model saw a crossed-out value replaced by a new one
    "vlm_only",  # the model returned a value where no ink was measured
    "vlm_row_mismatch",  # the model's row numbering did not match the ruled rows
}


def needs_review(r: CellReading) -> bool:
    return any(f in REVIEW_FLAGS for f in r.flags)
