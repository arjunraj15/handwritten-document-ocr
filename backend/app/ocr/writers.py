"""Writer-style separation.

Handwriting from different people on one page differs in pen colour, stroke thickness, slant,
and letter size. We extract those features per detected line and cluster lines, so every line
gets a ``writer_id``. This is a *style* grouping (who-wrote-which-line on this page), not
writer identification across documents.
"""
from __future__ import annotations

from dataclasses import dataclass

import cv2
import numpy as np
from sklearn.cluster import KMeans
from sklearn.metrics import silhouette_score
from sklearn.preprocessing import StandardScaler

FEATURE_NAMES = ["stroke_width", "slant", "hue_sin", "hue_cos", "saturation", "darkness", "height", "density"]
# Pen colour and stroke thickness are the strongest same-page cues; weight accordingly.
FEATURE_WEIGHTS = np.array([1.5, 1.0, 1.5, 1.5, 1.0, 0.8, 0.8, 0.5])
SHEAR_ANGLES = np.arange(-30, 31, 5)


def _crop_polygon(image: np.ndarray, polygon: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Axis-aligned crop plus polygon mask (same size)."""
    h, w = image.shape[:2]
    x0, y0 = np.floor(polygon.min(axis=0)).astype(int)
    x1, y1 = np.ceil(polygon.max(axis=0)).astype(int)
    x0, y0, x1, y1 = max(x0, 0), max(y0, 0), min(x1, w), min(y1, h)
    if x1 - x0 < 4 or y1 - y0 < 4:
        return np.zeros((0, 0, 3), np.uint8), np.zeros((0, 0), np.uint8)
    crop = image[y0:y1, x0:x1]
    mask = np.zeros(crop.shape[:2], np.uint8)
    cv2.fillPoly(mask, [np.round(polygon - [x0, y0]).astype(np.int32)], 255)
    return crop, mask


def _slant(ink: np.ndarray) -> float:
    """Dominant stroke slant (degrees): shear that makes vertical projections sharpest."""
    h, w = ink.shape
    if h < 8 or w < 8:
        return 0.0
    best, best_score = 0.0, -1.0
    for a in SHEAR_ANGLES:
        shear = np.tan(np.radians(a))
        m = np.array([[1, shear, -shear * h / 2], [0, 1, 0]], dtype=np.float32)
        sheared = cv2.warpAffine(ink, m, (w + h, h), flags=cv2.INTER_NEAREST)
        proj = sheared.sum(axis=0).astype(np.float64)
        score = float((proj**2).sum())
        if score > best_score:
            best, best_score = float(a), score
    return best


def line_features(image_bgr: np.ndarray, polygon: np.ndarray) -> dict[str, float] | None:
    crop, poly_mask = _crop_polygon(image_bgr, polygon)
    if crop.size == 0:
        return None
    gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
    blur = cv2.GaussianBlur(gray, (3, 3), 0)
    _, ink = cv2.threshold(blur, 0, 255, cv2.THRESH_BINARY_INV | cv2.THRESH_OTSU)
    ink = cv2.bitwise_and(ink, poly_mask)
    n_ink = int(np.count_nonzero(ink))
    if n_ink < 20:
        return None

    h = crop.shape[0]
    # stroke width = 2 * distance-transform value along the stroke ridge
    dt = cv2.distanceTransform(ink, cv2.DIST_L2, 3)
    ridge = (dt >= cv2.dilate(dt, np.ones((3, 3), np.uint8))) & (ink > 0)
    stroke = 2.0 * float(np.median(dt[ridge])) if ridge.any() else 0.0

    hsv = cv2.cvtColor(crop, cv2.COLOR_BGR2HSV)
    px = hsv[ink > 0].astype(np.float32)
    hue = np.radians(px[:, 0] * 2.0)  # OpenCV hue is 0..179
    sat = px[:, 1] / 255.0
    # hue of near-grey ink is meaningless: weight by saturation
    wsum = float(sat.sum()) + 1e-6
    hue_sin = float((np.sin(hue) * sat).sum() / wsum)
    hue_cos = float((np.cos(hue) * sat).sum() / wsum)

    ys = np.where(ink.any(axis=1))[0]
    ink_height = float(ys.max() - ys.min() + 1)
    return {
        "stroke_width": stroke / max(ink_height, 1.0),  # scale-free
        "slant": _slant(ink),
        "hue_sin": hue_sin,
        "hue_cos": hue_cos,
        "saturation": float(sat.mean()),
        "darkness": float(1.0 - px[:, 2].mean() / 255.0),
        "height": float(np.log(max(ink_height, 1.0))),
        "density": n_ink / float(max(np.count_nonzero(poly_mask), 1)),
    }


@dataclass
class ClusterResult:
    labels: list[int]  # writer id per input line (1-based); 0 = no features available
    writer_count: int
    silhouette: float | None


def cluster_writers(
    features: list[dict[str, float] | None],
    max_writers: int,
    min_lines: int,
    silhouette_min: float,
) -> ClusterResult:
    valid_idx = [i for i, f in enumerate(features) if f is not None]
    labels = [0] * len(features)
    if len(valid_idx) < 2:
        for i in valid_idx:
            labels[i] = 1
        return ClusterResult(labels, 1 if valid_idx else 0, None)
    if len(valid_idx) < min_lines:
        for i in valid_idx:
            labels[i] = 1
        return ClusterResult(labels, 1, None)

    x = np.array([[features[i][n] for n in FEATURE_NAMES] for i in valid_idx], dtype=np.float64)
    x = StandardScaler().fit_transform(x) * FEATURE_WEIGHTS

    best_k, best_labels, best_score = 1, np.zeros(len(valid_idx), int), -1.0
    for k in range(2, min(max_writers, len(valid_idx) - 1) + 1):
        km = KMeans(n_clusters=k, n_init=10, random_state=0).fit(x)
        if len(set(km.labels_)) < k or np.bincount(km.labels_).min() < 2:
            continue  # singleton clusters are noise, not writers
        score = float(silhouette_score(x, km.labels_))
        if score > best_score:
            best_k, best_labels, best_score = k, km.labels_, score
    if best_score < silhouette_min:
        best_k, best_labels = 1, np.zeros(len(valid_idx), int)

    # number writers by order of first appearance (input is in reading order)
    remap: dict[int, int] = {}
    for raw in best_labels:
        remap.setdefault(int(raw), len(remap) + 1)
    for pos, i in enumerate(valid_idx):
        labels[i] = remap[int(best_labels[pos])]
    return ClusterResult(labels, best_k, best_score if best_k > 1 else None)
