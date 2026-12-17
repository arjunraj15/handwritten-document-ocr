"""Find the ruled boxes (cells) of a form.

Works on the deskewed OCR input. A second, finer deskew is taken from the long ruled lines
themselves (more reliable than text for forms), then horizontal and vertical rules are
isolated with long thin morphological kernels. Every closed region between rules is a cell.
"""
from __future__ import annotations

from dataclasses import dataclass

import cv2
import numpy as np

# Rule kernels as a fraction of the page side. Long enough to ignore handwriting strokes
# (a "1" or a strike-through is much shorter), short enough to keep header-box rules.
H_KERNEL_FRAC = 0.04
V_KERNEL_FRAC = 0.035
MAX_RESIDUAL_DEG = 5.0


@dataclass
class Cell:
    x0: int
    y0: int
    x1: int
    y1: int

    @property
    def w(self) -> int:
        return self.x1 - self.x0

    @property
    def h(self) -> int:
        return self.y1 - self.y0

    @property
    def cx(self) -> float:
        return (self.x0 + self.x1) / 2

    @property
    def cy(self) -> float:
        return (self.y0 + self.y1) / 2

    @property
    def area(self) -> int:
        return self.w * self.h

    def overlap(self, x0: float, y0: float, x1: float, y1: float) -> float:
        w = min(self.x1, x1) - max(self.x0, x0)
        h = min(self.y1, y1) - max(self.y0, y0)
        return max(w, 0) * max(h, 0)


@dataclass
class Grid:
    cells: list[Cell]
    rotation: np.ndarray  # 2x3 affine: input image px -> grid (layout) px
    size: tuple[int, int]  # (w, h) of the layout image
    angle: float  # residual rotation applied, degrees


def _ink(gray: np.ndarray) -> np.ndarray:
    # Adaptive threshold keeps thin grey rules (1 px, blurred) that Otsu would drop.
    return cv2.adaptiveThreshold(gray, 255, cv2.ADAPTIVE_THRESH_MEAN_C, cv2.THRESH_BINARY_INV, 25, 12)


def _rules(ink: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    h, w = ink.shape
    hk = cv2.getStructuringElement(cv2.MORPH_RECT, (max(int(w * H_KERNEL_FRAC), 15), 1))
    vk = cv2.getStructuringElement(cv2.MORPH_RECT, (1, max(int(h * V_KERNEL_FRAC), 15)))
    horiz = cv2.morphologyEx(ink, cv2.MORPH_OPEN, hk)
    vert = cv2.morphologyEx(ink, cv2.MORPH_OPEN, vk)
    # Bridge small gaps left by noise or blur along each rule.
    horiz = cv2.dilate(horiz, cv2.getStructuringElement(cv2.MORPH_RECT, (15, 3)))
    vert = cv2.dilate(vert, cv2.getStructuringElement(cv2.MORPH_RECT, (3, 15)))
    return horiz, vert


def residual_angle(gray: np.ndarray) -> float:
    """Angle of the long horizontal rules (degrees, positive = counter-clockwise), 0 if none."""
    h, w = gray.shape
    ink = _ink(gray)
    # Shorter kernel than _rules so rules tilted by a few degrees still survive.
    horiz = cv2.morphologyEx(ink, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (max(w // 60, 15), 1)))
    lines = cv2.HoughLinesP(horiz, 1, np.pi / 1800, threshold=200, minLineLength=w // 4, maxLineGap=20)
    if lines is None:
        return 0.0
    angles, weights = [], []
    for x1, y1, x2, y2 in lines[:, 0]:
        length = float(np.hypot(x2 - x1, y2 - y1))
        a = float(np.degrees(np.arctan2(-(y2 - y1), x2 - x1)))  # image y points down
        if abs(a) <= MAX_RESIDUAL_DEG:
            angles.append(a)
            weights.append(length)
    if len(angles) < 3:
        return 0.0
    order = np.argsort(angles)
    cum = np.cumsum(np.array(weights)[order])
    return float(np.array(angles)[order][np.searchsorted(cum, cum[-1] / 2)])


def rotate(image: np.ndarray, angle: float) -> tuple[np.ndarray, np.ndarray]:
    h, w = image.shape[:2]
    m = cv2.getRotationMatrix2D((w / 2, h / 2), angle, 1.0)
    if abs(angle) < 0.05:
        return image, np.array([[1, 0, 0], [0, 1, 0]], dtype=np.float64)
    out = cv2.warpAffine(image, m, (w, h), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
    return out, m


def detect_grid(image_bgr: np.ndarray) -> tuple[Grid, np.ndarray]:
    """Return the cells and the rotated (layout-space) grey image they refer to."""
    gray = cv2.cvtColor(image_bgr, cv2.COLOR_BGR2GRAY) if image_bgr.ndim == 3 else image_bgr
    angle = residual_angle(gray)
    gray, m = rotate(gray, angle)
    h, w = gray.shape

    horiz, vert = _rules(_ink(gray))
    rules = cv2.bitwise_or(horiz, vert)
    free = cv2.bitwise_not(rules)
    n, _, stats, _ = cv2.connectedComponentsWithStats(free, connectivity=4)

    min_side = max(int(min(w, h) * 0.012), 12)
    cells: list[Cell] = []
    for i in range(1, n):
        x, y, cw, ch, area = stats[i]
        if cw < min_side or ch < min_side:
            continue
        if x <= 1 or y <= 1 or x + cw >= w - 1 or y + ch >= h - 1:
            continue  # page background around the form
        if cw > w * 0.98 or ch > h * 0.6:
            continue
        if area < 0.6 * cw * ch:
            continue  # not box-shaped: a leak between broken rules
        cells.append(Cell(int(x), int(y), int(x + cw), int(y + ch)))
    cells.sort(key=lambda c: (c.y0, c.x0))
    return Grid(cells=cells, rotation=m, size=(w, h), angle=angle), gray
