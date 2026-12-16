import os
import tempfile

# Must be set before `app` is imported (settings/engine are built at import time).
_tmp = tempfile.mkdtemp()
os.environ["DATABASE_URL"] = f"sqlite:///{_tmp}/test.db"
os.environ["UPLOAD_DIR"] = f"{_tmp}/uploads"

import cv2  # noqa: E402
import numpy as np  # noqa: E402
import pytest  # noqa: E402

from app.core.config import get_settings  # noqa: E402
from app.db.session import Base, SessionLocal, engine  # noqa: E402
from app import models  # noqa: E402,F401
from app.services.ocr.engine import RawLine  # noqa: E402


@pytest.fixture(autouse=True)
def _db():
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    yield


@pytest.fixture
def db():
    with SessionLocal() as s:
        yield s


@pytest.fixture
def settings():
    return get_settings()


# --- synthetic two-writer page -------------------------------------------------------------

BLUE = (200, 60, 20)  # BGR
BLACK = (20, 20, 20)

LINES = [  # (text, writer)
    ("PO 4471 qty 12", "A"), ("ship by Friday", "B"), ("rev C drawing", "A"),
    ("approved MJ", "B"), ("lot 88-2", "A"), ("call before dispatch", "B"),
    ("2 of 3 split", "A"), ("hold for QA", "B"),
]


def make_page() -> tuple[bytes, list[RawLine]]:
    """White page; writer A = thin black simple font, writer B = thick blue script font."""
    img = np.full((800, 900, 3), 255, np.uint8)
    raw: list[RawLine] = []
    for i, (text, who) in enumerate(LINES):
        y = 70 + i * 90
        if who == "A":
            font, scale, thick, col = cv2.FONT_HERSHEY_SIMPLEX, 1.2, 2, BLACK
        else:
            font, scale, thick, col = cv2.FONT_HERSHEY_SCRIPT_SIMPLEX, 1.6, 4, BLUE
        (tw, th), base = cv2.getTextSize(text, font, scale, thick)
        cv2.putText(img, text, (40, y + th), font, scale, col, thick, cv2.LINE_AA)
        poly = np.array(
            [[30, y - 5], [50 + tw, y - 5], [50 + tw, y + th + base + 5], [30, y + th + base + 5]],
            dtype=np.float32,
        )
        raw.append(RawLine(poly, text, 0.95 if i != 3 else 0.5))
    ok, buf = cv2.imencode(".png", img)
    assert ok
    return buf.tobytes(), raw


class FakeEngine:
    def __init__(self, raw):
        self.raw = raw

    def recognize(self, image_bgr):
        return list(self.raw)
