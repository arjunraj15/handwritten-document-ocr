"""Image loading and normalisation.

The OCR input is geometrically normalised (EXIF rotation, downscale, deskew) and contrast
enhanced. All detected polygons are mapped back to *original* image pixels via
``Preprocessed.to_original`` so the UI can overlay them on the stored upload.
"""
from __future__ import annotations

import io
from dataclasses import dataclass

import cv2
import numpy as np
from PIL import Image, ImageOps

MAX_DESKEW_DEG = 15.0
MIN_DESKEW_DEG = 0.3


class InvalidImageError(ValueError):
    pass


@dataclass
class Preprocessed:
    original: np.ndarray  # BGR, EXIF-corrected, full resolution
    ocr_input: np.ndarray  # BGR, scaled + deskewed + contrast enhanced
    forward: np.ndarray  # 2x3 affine: original px -> ocr_input px

    @property
    def original_size(self) -> tuple[int, int]:
        h, w = self.original.shape[:2]
        return w, h

    def to_original(self, points: np.ndarray) -> np.ndarray:
        inv = cv2.invertAffineTransform(self.forward)
        pts = np.asarray(points, dtype=np.float32).reshape(-1, 1, 2)
        return cv2.transform(pts, inv).reshape(-1, 2)


def load_image(data: bytes, max_pixels: int) -> np.ndarray:
    try:
        Image.MAX_IMAGE_PIXELS = max_pixels
        with Image.open(io.BytesIO(data)) as im:
            im = ImageOps.exif_transpose(im)
            im = im.convert("RGB")
    except Exception as exc:  # PIL raises many types
        raise InvalidImageError(f"cannot decode image: {exc}") from exc
    return cv2.cvtColor(np.asarray(im), cv2.COLOR_RGB2BGR)


def _estimate_skew(gray: np.ndarray) -> float:
    """Dominant text angle in degrees (positive = counter-clockwise tilt), 0 if unsure."""
    small = gray
    scale = 1000.0 / max(gray.shape)
    if scale < 1:
        small = cv2.resize(gray, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
    _, ink = cv2.threshold(small, 0, 255, cv2.THRESH_BINARY_INV | cv2.THRESH_OTSU)
    if ink.mean() < 0.5 or ink.mean() > 100:  # blank page or inverted/noisy
        return 0.0
    # Merge characters into line blobs, then take the angle of the elongated ones.
    kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (25, 3))
    blobs = cv2.morphologyEx(ink, cv2.MORPH_CLOSE, kernel)
    contours, _ = cv2.findContours(blobs, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    angles, weights = [], []
    for c in contours:
        (_, _), (w, h), a = cv2.minAreaRect(c)
        long_side, short_side = max(w, h), min(w, h)
        if long_side < 60 or long_side / max(short_side, 1) < 3:
            continue
        if w < h:  # minAreaRect angle convention: normalise to the long axis
            a -= 90
        a = ((a + 45) % 90) - 45
        angles.append(a)
        weights.append(long_side)
    if len(angles) < 3:
        return 0.0
    order = np.argsort(angles)
    cum = np.cumsum(np.array(weights)[order])
    median = float(np.array(angles)[order][np.searchsorted(cum, cum[-1] / 2)])
    return median if MIN_DESKEW_DEG <= abs(median) <= MAX_DESKEW_DEG else 0.0


def preprocess(image: np.ndarray, max_side: int) -> Preprocessed:
    h, w = image.shape[:2]
    scale = min(1.0, max_side / max(h, w))
    work = image
    if scale < 1.0:
        work = cv2.resize(image, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)

    gray = cv2.cvtColor(work, cv2.COLOR_BGR2GRAY)
    angle = _estimate_skew(gray)

    wh, ww = work.shape[:2]
    # rotate about the centre; expand canvas so nothing is cropped
    m = cv2.getRotationMatrix2D((ww / 2, wh / 2), angle, scale=1.0)
    cos, sin = abs(m[0, 0]), abs(m[0, 1])
    new_w, new_h = int(wh * sin + ww * cos), int(wh * cos + ww * sin)
    m[0, 2] += new_w / 2 - ww / 2
    m[1, 2] += new_h / 2 - wh / 2
    if angle:
        work = cv2.warpAffine(
            work, m, (new_w, new_h), flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE
        )
    else:
        m = np.array([[1, 0, 0], [0, 1, 0]], dtype=np.float64)

    # Local contrast boost on luminance only (keeps ink colour intact).
    lab = cv2.cvtColor(work, cv2.COLOR_BGR2LAB)
    lab[:, :, 0] = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8)).apply(lab[:, :, 0])
    enhanced = cv2.cvtColor(lab, cv2.COLOR_LAB2BGR)

    # forward = (rotation) o (downscale)
    s = np.array([[scale, 0, 0], [0, scale, 0], [0, 0, 1]], dtype=np.float64)
    r = np.vstack([m, [0, 0, 1]])
    forward = (r @ s)[:2]
    # when no rotation was applied, m is identity but `work` was already scaled -> same product
    return Preprocessed(original=image, ocr_input=enhanced, forward=forward)
