"""Minimal client for a local Ollama server (vision chat with JSON-schema output).

Only ever pointed at a server inside the tenant's own environment (this machine or the
compose network); documents are not sent to hosted AI services.
"""
from __future__ import annotations

import base64
import json
import logging
from dataclasses import dataclass

import cv2
import httpx
import numpy as np

log = logging.getLogger(__name__)


class VlmError(RuntimeError):
    pass


@dataclass
class VlmReply:
    data: dict
    raw: str
    prompt_tokens: int
    output_tokens: int
    total_ms: int
    load_ms: int
    confidence: dict = None  # JSON value path -> probability of its least likely token


def encode_image(image_bgr: np.ndarray, max_side: int) -> str:
    h, w = image_bgr.shape[:2]
    scale = min(1.0, max_side / max(h, w))
    if scale < 1.0:
        image_bgr = cv2.resize(image_bgr, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
    ok, buf = cv2.imencode(".jpg", image_bgr, [cv2.IMWRITE_JPEG_QUALITY, 92])
    if not ok:
        raise VlmError("could not encode page image")
    return base64.b64encode(buf.tobytes()).decode("ascii")


class OllamaClient:
    def __init__(self, base_url: str, model: str, *, timeout_s: float, num_ctx: int, keep_alive: str):
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.timeout_s = timeout_s
        self.num_ctx = num_ctx
        self.keep_alive = keep_alive

    def installed(self, timeout_s: float = 2.0) -> set[str] | None:
        """Model names pulled on the server, or None when it cannot be reached."""
        try:
            r = httpx.get(f"{self.base_url}/api/tags", timeout=timeout_s)
            r.raise_for_status()
        except Exception:
            return None
        return {m.get("name") for m in r.json().get("models", [])}

    def available(self, timeout_s: float = 2.0, model: str | None = None) -> tuple[bool, str]:
        """(reachable and model present, reason)."""
        model = model or self.model
        names = self.installed(timeout_s)
        if names is None:
            return False, f"VLM server not reachable at {self.base_url}"
        if model not in names:
            return False, f"model {model} is not pulled on the VLM server"
        return True, "ok"

    def warmup(self, model: str | None = None) -> None:
        """Load the model into memory without generating anything."""
        httpx.post(
            f"{self.base_url}/api/generate",
            json={"model": model or self.model, "keep_alive": self.keep_alive},
            timeout=self.timeout_s,
        ).raise_for_status()

    def chat_json(self, system: str, prompt: str, image_b64: str, schema: dict, model: str | None = None) -> VlmReply:
        body = {
            "model": model or self.model,
            "stream": False,
            "format": schema,
            "keep_alive": self.keep_alive,
            "logprobs": True,  # per-token probabilities -> per-value confidence
            "options": {"temperature": 0, "num_ctx": self.num_ctx},
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": prompt, "images": [image_b64]},
            ],
        }
        try:
            r = httpx.post(f"{self.base_url}/api/chat", json=body, timeout=self.timeout_s)
        except httpx.HTTPError as exc:
            raise VlmError(f"VLM request failed: {type(exc).__name__}: {exc}") from exc
        if r.status_code != 200:
            raise VlmError(f"VLM server returned {r.status_code}: {r.text[:300]}")
        out = r.json()
        raw = (out.get("message") or {}).get("content", "")
        try:
            data = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise VlmError(f"VLM output is not valid JSON: {raw[:200]!r}") from exc
        from app.vlm.confidence import value_confidence

        return VlmReply(
            data=data,
            raw=raw,
            confidence=value_confidence(out.get("logprobs"), raw),
            prompt_tokens=int(out.get("prompt_eval_count") or 0),
            output_tokens=int(out.get("eval_count") or 0),
            total_ms=int((out.get("total_duration") or 0) / 1e6),
            load_ms=int((out.get("load_duration") or 0) / 1e6),
        )
