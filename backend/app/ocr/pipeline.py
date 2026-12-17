from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field

import numpy as np

from app.config import Settings
from app.ocr.engine import OcrEngine, RawLine
from app.ocr.preprocess import load_image, preprocess
from app.ocr.writers import cluster_writers, line_features
from app.po import PO_TYPE
from app.po.form import PO_FORM
from app.routing.extract import OcrLineIn, RoutingResult, extract_form, extract_routing_sheet

log = logging.getLogger(__name__)


@dataclass
class OcrLineResult:
    position: int
    text: str
    confidence: float
    polygon: list[list[float]]  # original-image pixels
    writer_id: int | None
    needs_review: bool
    style: dict[str, float] | None


@dataclass
class PipelineResult:
    width: int
    height: int
    lines: list[OcrLineResult] = field(default_factory=list)
    writer_count: int = 0
    writer_silhouette: float | None = None
    duration_ms: int = 0
    routing: RoutingResult | None = None  # set when the page is a routing sheet

    @property
    def review_count(self) -> int:
        return sum(1 for ln in self.lines if ln.needs_review)


def reading_order(polys: list[np.ndarray]) -> list[int]:
    """Top-to-bottom, left-to-right, grouping boxes whose centres share a text row."""
    if not polys:
        return []
    centers = np.array([p.mean(axis=0) for p in polys])
    heights = np.array([np.ptp(p[:, 1]) for p in polys])
    tol = max(float(np.median(heights)) * 0.5, 1.0)
    order = sorted(range(len(polys)), key=lambda i: centers[i, 1])
    rows: list[list[int]] = []
    for i in order:
        if rows and abs(centers[i, 1] - np.mean([centers[j, 1] for j in rows[-1]])) <= tol:
            rows[-1].append(i)
        else:
            rows.append([i])
    return [i for row in rows for i in sorted(row, key=lambda j: centers[j, 0])]


class OcrPipeline:
    """bytes -> preprocess -> detect+recognise -> reading order -> writer clustering."""

    def __init__(self, engine: OcrEngine, settings: Settings):
        self.engine = engine
        self.s = settings

    def _routing(self, prep, lines: list[OcrLineResult], raw: list[RawLine], document_type: str | None = None) -> RoutingResult | None:
        """Form extraction is best effort: a failure here must not lose the OCR result."""
        try:
            line_in = [OcrLineIn(ln.position, ln.text, ln.confidence, r.polygon, ln.writer_id) for ln, r in zip(lines, raw)]
            recognizer = self.engine if hasattr(self.engine, "recognize_crops") else None
            if document_type == PO_TYPE:  # typed at upload: a purchase order, whatever its text says
                return extract_form(prep, line_in, recognizer, self.s.ocr_min_confidence, PO_FORM, known=True)
            return extract_routing_sheet(prep, line_in, recognizer, self.s.ocr_min_confidence)
        except Exception as exc:
            log.exception("routing sheet extraction failed")
            return RoutingResult(form="unknown", warnings=[f"extraction failed: {type(exc).__name__}: {exc}"[:300]])

    def run(self, data: bytes, document_type: str | None = None) -> PipelineResult:
        t0 = time.perf_counter()
        image = load_image(data, self.s.max_image_pixels)
        prep = preprocess(image, self.s.ocr_max_side)
        w, h = prep.original_size

        raw: list[RawLine] = self.engine.recognize(prep.ocr_input)
        polys = [prep.to_original(r.polygon) for r in raw]
        order = reading_order(polys)
        raw = [raw[i] for i in order]
        polys = [polys[i] for i in order]

        # style features come from the original (colour-true, full-res) pixels
        feats = [line_features(prep.original, p) for p in polys]
        clusters = cluster_writers(
            feats,
            max_writers=self.s.ocr_max_writers,
            min_lines=self.s.ocr_min_lines_for_clustering,
            silhouette_min=self.s.ocr_writer_silhouette_min,
        )

        lines = [
            OcrLineResult(
                position=i,
                text=r.text,
                confidence=round(r.score, 4),
                polygon=np.round(p, 1).tolist(),
                writer_id=clusters.labels[i] or None,
                needs_review=r.score < self.s.ocr_min_confidence,
                style={k: round(v, 4) for k, v in feats[i].items()} if feats[i] else None,
            )
            for i, (r, p) in enumerate(zip(raw, polys))
        ]
        routing = None
        if self.s.routing_extraction_enabled:
            routing = self._routing(prep, lines, raw, document_type)
        result = PipelineResult(
            width=w,
            height=h,
            lines=lines,
            writer_count=clusters.writer_count,
            writer_silhouette=clusters.silhouette,
            duration_ms=int((time.perf_counter() - t0) * 1000),
            routing=routing,
        )
        log.info(
            "ocr done lines=%d review=%d writers=%d",
            len(lines), result.review_count, result.writer_count,
            extra={"duration_ms": result.duration_ms},
        )
        return result
