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

from app.config import Settings

log = logging.getLogger(__name__)


@dataclass
class CharProbs:
    """Recogniser output for one crop, limited to printable ASCII to keep it light.

    `chars[0]` stands for the CTC blank. `probs` is [time steps, len(chars)].
    `best_path_logp` is the log probability of the plain (most likely character) reading,
    over the recogniser's full character set.
    """

    chars: list[str]
    probs: np.ndarray
    best_path_logp: float


@dataclass
class RawLine:
    polygon: np.ndarray  # (N, 2) float32, in the coordinates of the image passed to the engine
    text: str
    score: float


class OcrEngine(Protocol):
    def recognize(self, image_bgr: np.ndarray) -> list[RawLine]: ...


def _practice_image() -> np.ndarray:
    """A small page with a few words, so both detection and recognition actually run."""
    import cv2

    img = np.full((320, 960, 3), 250, np.uint8)
    for i, text in enumerate(("12/9  RM  4.5  120", "Saw cut  SAW  0", "48213")):
        cv2.putText(img, text, (30, 80 + i * 90), cv2.FONT_HERSHEY_SIMPLEX, 1.6, (40, 40, 40), 3, cv2.LINE_AA)
    return img


class PaddleEngine:
    def __init__(self, settings: Settings):
        self._settings = settings
        self._ocr = None
        self._rec = None  # recognition-only model for cell re-reads
        self._primed = False  # models loaded and one practice read done
        self._lock = threading.Lock()
        self._captured: list[CharProbs] = []  # filled by the re-read model's decoder hook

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

    def _release_gpu_cache(self) -> None:
        """Hand cached GPU memory back after each call.

        Paddle keeps the memory used for every distinct input size. Pages and cell crops vary
        in size, so on an 8 GB card the cache fills the card and Windows starts paging GPU
        memory to system RAM, which stalls inference for minutes.
        """
        if not self._settings.ocr_device.startswith("gpu"):
            return
        try:
            import paddle

            paddle.device.cuda.empty_cache()
        except Exception:  # best effort; never fail OCR over cache housekeeping
            log.debug("could not release GPU cache", exc_info=True)

    def warmup(self) -> None:
        """Load every model and run one practice read, so the first real document is fast.

        Loading takes ~8 s (page OCR) + ~4.5 s (cell re-read model), and the first inference
        on a GPU pays a further CUDA/cuDNN set-up cost. The worker calls this at startup.
        Safe to call repeatedly; only the first call does any work.
        """
        with self._lock:
            if self._primed:
                return
            if self._ocr is None:
                self._ocr = self._load()
            if self._rec is None and self._settings.routing_extraction_enabled:
                self._rec = self._load_rec()
            try:
                page = _practice_image()
                list(self._ocr.predict(page))
                if self._rec is not None:
                    list(self._rec.predict(input=[page[20:110, 20:420].copy()], batch_size=1))
                self._release_gpu_cache()
            except Exception:  # a failed practice read must not stop the worker
                log.warning("OCR practice read failed", exc_info=True)
            self._primed = True

    def _load_rec(self):
        from paddleocr import TextRecognition  # heavy import, keep local

        s = self._settings
        rec = TextRecognition(
            model_name=s.ocr_rec_model,
            device=s.ocr_device,
            enable_mkldnn=s.ocr_enable_mkldnn,
            cpu_threads=s.ocr_cpu_threads,
        )
        self._capture_probs(rec)
        return rec

    def _capture_probs(self, rec) -> None:
        """Keep the per-character probabilities the recogniser computes for each crop.

        PaddleOCR only returns the most likely character at each step. Routing fields have
        known formats (dates, quantities), and the runner-up is often the right character, so
        we wrap the decoder to keep the probabilities as well. Best effort: if PaddleOCR's
        internals change, cells are simply read without them.
        """
        try:
            predictor = rec.paddlex_predictor
            decoder = predictor.post_op
            charset = list(decoder.character)
            cols = [0] + [i for i, c in enumerate(charset) if i and len(c) == 1 and 32 <= ord(c) < 127]
            chars = [""] + [charset[i] for i in cols[1:]]
            cols_arr = np.array(cols)
            captured = self._captured

            def decode_and_keep(pred, **kwargs):
                try:
                    for p in np.asarray(pred[0]):
                        best = np.log(np.maximum(p.max(axis=1), 1e-30)).sum()
                        captured.append(CharProbs(chars, p[:, cols_arr].astype(np.float32), float(best)))
                except Exception:  # never break recognition over the extra output
                    log.debug("could not keep character probabilities", exc_info=True)
                return decoder(pred, **kwargs)

            predictor.post_op = decode_and_keep
        except Exception:
            log.warning("character probabilities unavailable; cells read without format checks", exc_info=True)

    def recognize_crops(self, crops: list[np.ndarray]) -> list[tuple[str, float]]:
        """Recognition only (no detection) on small images, e.g. one form cell each."""
        return [(text, score) for text, score, _ in self.recognize_crops_with_probs(crops)]

    def recognize_crops_with_probs(self, crops: list[np.ndarray]) -> list[tuple[str, float, CharProbs | None]]:
        """Like `recognize_crops`, plus each crop's character probabilities (None if unavailable)."""
        if not crops:
            return []
        self.warmup()
        with self._lock:
            if self._rec is None:  # routing extraction disabled at startup but called anyway
                self._rec = self._load_rec()
            self._captured.clear()
            results = list(self._rec.predict(input=crops, batch_size=16))
            probs: list[CharProbs | None] = list(self._captured)
            self._captured.clear()
            self._release_gpu_cache()
        if len(probs) != len(results):  # out of step: don't risk pairing a crop with another's
            probs = [None] * len(results)
        out: list[tuple[str, float, CharProbs | None]] = []
        for res, cp in zip(results, probs):
            data = res if isinstance(res, dict) else getattr(res, "json", {}).get("res", {})
            if "rec_text" not in data and isinstance(data.get("res"), dict):
                data = data["res"]
            out.append(((data.get("rec_text") or "").strip(), float(data.get("rec_score") or 0.0), cp))
        return out

    def recognize(self, image_bgr: np.ndarray) -> list[RawLine]:
        self.warmup()
        with self._lock:  # Paddle predictors are not re-entrant
            results = list(self._ocr.predict(image_bgr))
            self._release_gpu_cache()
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
