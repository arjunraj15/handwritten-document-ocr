"""Thin, thread-safe wrapper around PaddleOCR 3.x.

The model is loaded lazily (first call) so importing the API never pays the cost; only the
worker process ever instantiates it.
"""
from __future__ import annotations

import logging
import threading
from dataclasses import dataclass
from typing import Protocol

import numpy as np

from app.core.config import Settings

log = logging.getLogger(__name__)


@dataclass
class RawLine:
    polygon: np.ndarray  # (N, 2) float32, in the coordinates of the image passed to the engine
    text: str
    score: float


class OcrEngine(Protocol):
    def recognize(self, image_bgr: np.ndarray) -> list[RawLine]: ...


class PaddleEngine:
    def __init__(self, settings: Settings):
        self._settings = settings
        self._ocr = None
        self._lock = threading.Lock()

    def _load(self):
        from paddleocr import PaddleOCR  # heavy import, keep local

        s = self._settings
        log.info("loading PaddleOCR det=%s rec=%s device=%s", s.ocr_det_model, s.ocr_rec_model, s.ocr_device)
        return PaddleOCR(
            text_detection_model_name=s.ocr_det_model,
            text_recognition_model_name=s.ocr_rec_model,
            text_det_thresh=s.ocr_det_thresh,
            text_det_box_thresh=s.ocr_det_box_thresh,
            text_det_unclip_ratio=s.ocr_det_unclip_ratio,
            text_rec_score_thresh=0.0,  # keep everything; we flag low confidence ourselves
            use_doc_orientation_classify=False,  # handled by EXIF + deskew
            use_doc_unwarping=False,
            use_textline_orientation=True,  # fixes upside-down / vertical lines
            device=s.ocr_device,
            # oneDNN on Paddle 3.x CPU raises "ConvertPirAttribute2RuntimeAttribute not support"
            enable_mkldnn=s.ocr_enable_mkldnn,
            cpu_threads=s.ocr_cpu_threads,
        )

    def warmup(self) -> None:
        with self._lock:
            if self._ocr is None:
                self._ocr = self._load()

    def recognize(self, image_bgr: np.ndarray) -> list[RawLine]:
        self.warmup()
        with self._lock:  # Paddle predictors are not re-entrant
            results = self._ocr.predict(image_bgr)
        lines: list[RawLine] = []
        for res in results:
            data = res if isinstance(res, dict) else getattr(res, "json", {}).get("res", {})
            if "rec_texts" not in data and isinstance(data.get("res"), dict):
                data = data["res"]
            texts = data.get("rec_texts", [])
            scores = data.get("rec_scores", [])
            polys = data.get("rec_polys")
            if polys is None:
                polys = data.get("dt_polys", [])
            for text, score, poly in zip(texts, scores, polys):
                text = (text or "").strip()
                if not text:
                    continue
                lines.append(RawLine(np.asarray(poly, dtype=np.float32).reshape(-1, 2), text, float(score)))
        return lines
