import cv2
import numpy as np
import pytest

from app.services.ocr import OcrPipeline
from app.services.ocr.pipeline import reading_order
from app.services.ocr.preprocess import InvalidImageError, load_image, preprocess
from app.services.ocr.writers import cluster_writers

from conftest import FakeEngine, LINES, make_page


def test_load_image_rejects_garbage(settings):
    with pytest.raises(InvalidImageError):
        load_image(b"not an image", settings.max_image_pixels)


def test_to_original_roundtrip_with_deskew_and_scale():
    # skewed text lines so deskew triggers; large enough to force downscale
    img = np.full((1600, 2400, 3), 255, np.uint8)
    for y in range(200, 1500, 150):
        cv2.putText(img, "handwritten sample line of text here", (100, y), cv2.FONT_HERSHEY_SIMPLEX, 3, (0, 0, 0), 6)
    m = cv2.getRotationMatrix2D((1200, 800), 4, 1.0)
    img = cv2.warpAffine(img, m, (2400, 1600), borderValue=(255, 255, 255))

    prep = preprocess(img, max_side=1200)
    assert max(prep.ocr_input.shape[:2]) >= 1200 * 0.9
    pts = np.array([[100, 200], [900, 300], [1500, 1000]], np.float32)
    fwd = cv2.transform(pts.reshape(-1, 1, 2), prep.forward).reshape(-1, 2)
    back = prep.to_original(fwd)
    assert np.allclose(back, pts, atol=0.5)


def test_deskew_reduces_tilt():
    img = np.full((900, 1400, 3), 255, np.uint8)
    for y in range(120, 820, 100):
        cv2.putText(img, "invoice routing sheet entry number", (80, y), cv2.FONT_HERSHEY_SIMPLEX, 1.8, (0, 0, 0), 3)
    rot = cv2.warpAffine(img, cv2.getRotationMatrix2D((700, 450), 5, 1.0), (1400, 900), borderValue=(255, 255, 255))

    from app.services.ocr.preprocess import _estimate_skew

    before = _estimate_skew(cv2.cvtColor(rot, cv2.COLOR_BGR2GRAY))
    after = _estimate_skew(cv2.cvtColor(preprocess(rot, 2000).ocr_input, cv2.COLOR_BGR2GRAY))
    assert abs(before) > 3
    assert abs(after) < 1.5


def test_reading_order_groups_rows():
    mk = lambda x, y: np.array([[x, y], [x + 50, y], [x + 50, y + 20], [x, y + 20]], np.float32)
    polys = [mk(200, 103), mk(10, 100), mk(10, 200), mk(220, 198)]
    assert reading_order(polys) == [1, 0, 2, 3]


def test_two_writers_separated(settings):
    data, raw = make_page()
    result = OcrPipeline(FakeEngine(raw), settings).run(data)

    assert [ln.text for ln in result.lines] == [t for t, _ in LINES]
    assert result.writer_count == 2
    ids = [ln.writer_id for ln in result.lines]
    expected_groups = [w for _, w in LINES]
    # same writer -> same id, different writer -> different id
    for i in range(len(ids)):
        for j in range(len(ids)):
            assert (ids[i] == ids[j]) == (expected_groups[i] == expected_groups[j])
    assert ids[0] == 1  # numbered by first appearance


def test_low_confidence_flagged(settings):
    data, raw = make_page()
    result = OcrPipeline(FakeEngine(raw), settings).run(data)
    assert [ln.needs_review for ln in result.lines].count(True) == 1
    assert result.lines[3].needs_review and result.review_count == 1


def test_single_writer_not_oversplit(settings):
    data, raw = make_page()
    only_a = [r for r, (_, w) in zip(raw, LINES) if w == "A"]
    result = OcrPipeline(FakeEngine(only_a), settings).run(data)
    assert result.writer_count == 1


def test_empty_page(settings):
    data, _ = make_page()
    result = OcrPipeline(FakeEngine([]), settings).run(data)
    assert result.lines == [] and result.writer_count == 0


def test_cluster_edge_cases():
    assert cluster_writers([], 6, 4, 0.2).writer_count == 0
    assert cluster_writers([None, None], 6, 4, 0.2).labels == [0, 0]
