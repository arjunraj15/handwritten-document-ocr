"""Routing sheet extraction: OCR lines + page image -> one value per form field.

All geometry runs in "layout space": the page after the OCR preprocessing transform plus a
small extra rotation taken from the ruled lines. Cell polygons are mapped back to
original-image pixels for storage, like every other polygon in the app.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Protocol

import cv2
import numpy as np

from app.ocr.preprocess import Preprocessed
from app.routing.cells import (
    CellReading,
    assign_lines,
    crop_for_reread,
    decide,
    ink_stats,
    needs_review,
    value_region,
)
from app.routing.grid import detect_grid, rotate
from app.routing.layout import ROUTING, FormSpec, Layout, TextBox, build_layout, is_form

log = logging.getLogger(__name__)


class CropRecognizer(Protocol):
    def recognize_crops(self, crops: list[np.ndarray]) -> list[tuple[str, float]]: ...


@dataclass
class OcrLineIn:
    """What extraction needs from each pipeline line."""

    index: int
    text: str
    confidence: float
    polygon_input: np.ndarray  # polygon in prep.ocr_input pixels
    writer_id: int | None


@dataclass
class CellOut:
    section: str
    field: str
    row: int | None
    text: str
    confidence: float
    needs_review: bool
    blank: bool
    flags: list[str]
    polygon: list[list[float]]  # cell box, original-image px
    ink_polygon: list[list[float]] | None  # tight box around the writing, original-image px
    writer_id: int | None
    ocr_text: str
    ocr_confidence: float | None
    reread_text: str | None
    reread_confidence: float | None
    line_positions: list[int]
    metrics: dict[str, float]


@dataclass
class RoutingResult:
    form: str
    cells: list[CellOut] = field(default_factory=list)
    table_rows: int = 0
    rotation_deg: float = 0.0
    warnings: list[str] = field(default_factory=list)
    meta: dict = field(default_factory=dict)  # engine details (model, timings, raw output)


def _box_poly(x0: float, y0: float, x1: float, y1: float) -> np.ndarray:
    return np.array([[x0, y0], [x1, y0], [x1, y1], [x0, y1]], dtype=np.float32)


@dataclass
class PageLayout:
    """Engine-agnostic view of a routing sheet: geometry, cells and ink, but no reading yet."""

    prep: Preprocessed
    colour: np.ndarray  # layout-space page (deskewed, not contrast-enhanced), BGR
    gray: np.ndarray
    to_layout: np.ndarray  # 2x3 affine: ocr_input px -> layout px
    angle: float
    layout: Layout

    def to_original(self, poly: np.ndarray) -> list[list[float]]:
        inv = cv2.invertAffineTransform(self.to_layout)
        pts = cv2.transform(poly.reshape(-1, 1, 2).astype(np.float32), inv).reshape(-1, 2)
        return np.round(self.prep.to_original(pts), 1).tolist()

    def boxes_from_lines(self, lines: list[OcrLineIn]) -> list[TextBox]:
        out = []
        for ln in lines:
            p = cv2.transform(ln.polygon_input.reshape(-1, 1, 2).astype(np.float32), self.to_layout).reshape(-1, 2)
            out.append(TextBox(ln.index, ln.text, *p.min(axis=0), *p.max(axis=0)))
        return out


def analyse_page(prep: Preprocessed, lines: list[OcrLineIn] | None = None, spec: FormSpec = ROUTING) -> PageLayout:
    """Find the grid and name its cells. OCR lines, when given, help name boxes by label."""
    # Same geometry as the OCR input, but without contrast enhancement (ink measures need
    # true darkness).
    h_in, w_in = prep.ocr_input.shape[:2]
    base = cv2.warpAffine(
        prep.original, prep.forward, (w_in, h_in), flags=cv2.INTER_AREA, borderMode=cv2.BORDER_REPLICATE
    )
    grid, gray = detect_grid(base)
    colour, _ = rotate(base, grid.angle)
    page = PageLayout(prep, colour, gray, grid.rotation, grid.angle, Layout())
    page.layout = build_layout(grid.cells, page.boxes_from_lines(lines or []), spec)
    return page


def start_readings(page: PageLayout) -> list[CellReading]:
    return [CellReading(fc=fc, ink=ink_stats(page.gray, value_region(fc)), form=page.layout.form) for fc in page.layout.fields]


def finish(page: PageLayout, readings: list[CellReading], result: RoutingResult, min_confidence: float) -> RoutingResult:
    """Decide each value, set review flags and map geometry back to original pixels."""
    for r in readings:
        decide(r, min_confidence)
        c = r.fc.cell
        result.cells.append(
            CellOut(
                section=r.fc.section,
                field=r.fc.field,
                row=r.fc.row,
                text=r.text,
                confidence=round(r.confidence, 4),
                needs_review=needs_review(r),
                blank=r.ink.blank,
                flags=r.flags,
                polygon=page.to_original(_box_poly(c.x0, c.y0, c.x1, c.y1)),
                ink_polygon=page.to_original(_box_poly(*r.ink.bbox)) if r.ink.bbox else None,
                writer_id=r.writer_id,
                ocr_text=r.ocr_text,
                ocr_confidence=r.ocr_confidence,
                reread_text=r.reread_text,
                reread_confidence=r.reread_confidence,
                line_positions=sorted(r.line_indices),
                metrics={
                    "ink_px": r.ink.ink_px,
                    "darkness": round(r.ink.darkness, 1),
                    "fill": round(r.ink.fill, 2),
                    "soft": round(r.ink.soft, 2),
                },
            )
        )
    return result


def extract_routing_sheet(
    prep: Preprocessed,
    lines: list[OcrLineIn],
    recognizer: CropRecognizer | None,
    min_confidence: float,
) -> RoutingResult | None:
    """OCR workflow. Return None when the page is not a routing sheet."""
    return extract_form(prep, lines, recognizer, min_confidence, ROUTING)


def extract_form(
    prep: Preprocessed,
    lines: list[OcrLineIn],
    recognizer: CropRecognizer | None,
    min_confidence: float,
    spec: FormSpec,
    known: bool = False,
) -> RoutingResult | None:
    """OCR workflow for one printed form. Return None when the page does not look like it, unless the
    caller already knows what the document is (`known`: a purchase order is typed at upload)."""
    if not known and not is_form([ln.text for ln in lines], spec.markers):
        return None

    page = analyse_page(prep, lines, spec)
    layout = page.layout
    result = RoutingResult(form=spec.name, table_rows=layout.table_rows, rotation_deg=round(page.angle, 3),
                           warnings=list(layout.warnings))
    if not layout.fields:
        return result

    boxes = page.boxes_from_lines(lines)
    by_index = {ln.index: ln for ln in lines}
    readings = start_readings(page)
    spanning = set(assign_lines(readings, boxes))

    for r in readings:
        texts = [by_index[i] for i in sorted(r.line_indices, key=lambda i: (by_index[i].polygon_input[:, 0].min()))]
        if texts:
            r.ocr_text = " ".join(t.text for t in texts)
            r.ocr_confidence = min(t.confidence for t in texts)
            writers = [t.writer_id for t in texts if t.writer_id]
            r.writer_id = max(set(writers), key=writers.count) if writers else None
        if spanning.intersection(r.line_indices):
            r.flags.append("spans_cells")

    if recognizer is not None:
        todo = [(r, crop_for_reread(page.colour, r.ink, page.gray, r.fc.field)) for r in readings if not r.ink.blank]
        todo = [(r, c) for r, c in todo if c is not None]
        if todo:
            try:
                crops = [c for _, c in todo]
                with_probs = getattr(recognizer, "recognize_crops_with_probs", None)
                outs = with_probs(crops) if with_probs else [(t, sc, None) for t, sc in recognizer.recognize_crops(crops)]
                for (r, _), (text, score, probs) in zip(todo, outs):
                    r.reread_text, r.reread_confidence = (text or "").strip() or None, round(float(score), 4)
                    r.reread_probs = probs
            except Exception:  # a re-read failure must not lose the page-level result
                log.exception("cell re-read failed")
                result.warnings.append("cell re-read failed")

    return finish(page, readings, result, min_confidence)
