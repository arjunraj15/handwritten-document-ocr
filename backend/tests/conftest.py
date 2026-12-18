import os
import tempfile

# Must be set before `app` is imported (settings/engine are built at import time).
_tmp = tempfile.mkdtemp()
os.environ["DATABASE_URL"] = f"sqlite:///{_tmp}/test.db"
os.environ["UPLOAD_DIR"] = f"{_tmp}/uploads"
# The answer keys expect the ambiguous-character findings; the flag is off by default in production.
os.environ["AMBIGUOUS_CHARACTER_REVIEW_ENABLED"] = "true"

import cv2  # noqa: E402
import numpy as np  # noqa: E402
import pytest  # noqa: E402

from app.config import get_settings  # noqa: E402
from app.db import Base, SessionLocal, engine  # noqa: E402
from app import models  # noqa: E402,F401
from app.ocr.engine import RawLine  # noqa: E402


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


# --- synthetic routing sheet (form QA-RT-07 layout, drawn with OpenCV) -----------------------

GREY = (110, 110, 110)
PENCIL = (200, 200, 200)

RT_HEADER_BOXES = [  # (x0, y0, x1, y1, label)
    (80, 180, 560, 270, "JOB NO."), (560, 180, 1000, 270, "PART NO."), (1000, 180, 1120, 270, "REV"),
    (1120, 180, 1700, 270, "CUSTOMER"), (1700, 180, 2120, 270, "QTY ORDERED"),
    (80, 270, 1120, 360, "DESCRIPTION"), (1120, 270, 1500, 360, "DATE STARTED"),
    (1500, 270, 1800, 360, "DUE DATE"), (1800, 270, 2120, 360, "SALES"),
    (80, 360, 2120, 450, "SPECIAL INSTRUCTIONS"),
]
RT_COLS = [("OP", 80, 190), ("DESCRIPTION", 190, 600), ("WORK CTR", 600, 770), ("DATE", 770, 950),
           ("OPERATOR", 950, 1130), ("HOURS", 1130, 1330), ("QTY GOOD", 1330, 1520),
           ("QTY SCRAP", 1520, 1690), ("INSP.", 1690, 1840), ("NOTES", 1840, 2120)]
RT_TOP, RT_HEAD_H, RT_ROW_H, RT_ROWS = 480, 55, 90, 6
RT_FOOTER = [(80, 760, "SUPERVISOR SIGN-OFF"), (760, 1130, "DATE COMPLETED"), (1130, 1520, "TOTAL HOURS"),
             (1520, 2120, "BILLING REVIEWED BY (office use)")]
# Handwritten values: (row, column, text, style); style: ink | faint | struck
RT_VALUES = [
    (1, "DATE", "12/9", "ink"), (1, "OPERATOR", "RM", "ink"), (1, "HOURS", "2.0", "ink"),
    (1, "QTY GOOD", "120", "ink"), (1, "QTY SCRAP", "0", "ink"),
    (2, "DATE", "12/9", "ink"), (2, "OPERATOR", "CV", "ink"), (2, "HOURS", "4.5", "struck"),
    (2, "QTY GOOD", "120", "ink"), (2, "QTY SCRAP", "0", "ink"),
    (3, "DATE", "12/10", "faint"), (3, "OPERATOR", "DK", "faint"), (3, "HOURS", "8.5", "faint"),
    (3, "QTY GOOD", "120", "faint"), (3, "QTY SCRAP", "0", "faint"),
]


def _poly(x0, y0, x1, y1):
    return np.array([[x0, y0], [x1, y0], [x1, y1], [x0, y1]], dtype=np.float32)


def make_routing_page() -> tuple[bytes, list[RawLine]]:
    """A blank-paper routing sheet plus the OCR lines a perfect engine would return."""
    img = np.full((1700, 2200, 3), 250, np.uint8)
    raw: list[RawLine] = []

    def put(text, x, y, font, scale, col, thick, score=0.97, ocr=True):
        (tw, th), base = cv2.getTextSize(text, font, scale, thick)
        cv2.putText(img, text, (int(x), int(y + th)), font, scale, col, thick, cv2.LINE_AA)
        if ocr:
            raw.append(RawLine(_poly(x - 4, y - 4, x + tw + 4, y + th + base + 4), text, score))
        return x, y, x + tw, y + th

    put("SHOP ROUTING / JOB TRAVELER", 80, 110, cv2.FONT_HERSHEY_SIMPLEX, 1.1, BLACK, 3)
    for x0, y0, x1, y1, label in RT_HEADER_BOXES:
        cv2.rectangle(img, (x0, y0), (x1, y1), (0, 0, 0), 2)
        put(label, x0 + 10, y0 + 8, cv2.FONT_HERSHEY_SIMPLEX, 0.55, GREY, 1)
    put("48213", 110, 210, cv2.FONT_HERSHEY_SCRIPT_SIMPLEX, 1.6, BLUE, 3)
    put("CAB-1140", 574, 215, cv2.FONT_HERSHEY_SIMPLEX, 0.9, BLACK, 2)

    bottom = RT_TOP + RT_HEAD_H + RT_ROW_H * RT_ROWS
    cv2.rectangle(img, (80, RT_TOP), (2120, bottom), (0, 0, 0), 2)
    for name, x0, _ in RT_COLS:
        if x0 > 80:
            cv2.line(img, (x0, RT_TOP), (x0, bottom), (0, 0, 0), 2)
        put(name, x0 + 8, RT_TOP + 18, cv2.FONT_HERSHEY_SIMPLEX, 0.6, BLACK, 2)
    for i in range(RT_ROWS + 1):
        y = RT_TOP + RT_HEAD_H + i * RT_ROW_H
        cv2.line(img, (80, y), (2120, y), (40, 40, 40), 2)

    xs = {name: x0 for name, x0, _ in RT_COLS}
    for r, (op, desc) in enumerate([("10", "Saw cut"), ("20", "Deburr"), ("30", "CNC mill")]):
        y = RT_TOP + RT_HEAD_H + r * RT_ROW_H + 30
        put(op, xs["OP"] + 16, y, cv2.FONT_HERSHEY_SIMPLEX, 0.9, BLACK, 2)
        put(desc, xs["DESCRIPTION"] + 12, y, cv2.FONT_HERSHEY_SIMPLEX, 0.9, BLACK, 2)
    for row, col, text, style in RT_VALUES:
        x, y = xs[col] + 18, RT_TOP + RT_HEAD_H + (row - 1) * RT_ROW_H + 24
        colour = PENCIL if style == "faint" else BLUE
        x0, y0, x1, y1 = put(text, x, y, cv2.FONT_HERSHEY_SCRIPT_SIMPLEX, 1.5, colour, 3,
                             score=0.6 if style == "faint" else 0.95)
        if style == "struck":
            mid = (y0 + y1) // 2 + 4
            cv2.line(img, (x0 - 8, mid), (x1 + 8, mid), BLUE, 3)

    fy = bottom + 24
    for x0, x1, label in RT_FOOTER:
        cv2.rectangle(img, (x0, fy), (x1, fy + 100), (0, 0, 0), 2)
        put(label, x0 + 10, fy + 8, cv2.FONT_HERSHEY_SIMPLEX, 0.55, GREY, 1)
    put("19.0", 1160, fy + 40, cv2.FONT_HERSHEY_SCRIPT_SIMPLEX, 1.5, BLUE, 3)

    ok, buf = cv2.imencode(".png", img)
    assert ok
    return buf.tobytes(), raw


class FakeCropEngine(FakeEngine):
    """Also answers cell re-reads, with a fixed reply."""

    def __init__(self, raw, reply=("", 0.0)):
        super().__init__(raw)
        self.reply = reply
        self.crops: list = []

    def recognize_crops(self, crops):
        self.crops.extend(crops)
        return [self.reply for _ in crops]


class FakeVlmClient:
    """Stands in for the Ollama client: returns a fixed transcription."""

    model = "fake-vl"

    def __init__(self, reply: dict | None = None, error: Exception | None = None):
        self.reply, self.error, self.calls = reply, error, 0

    def available(self, timeout_s: float = 2.0, model=None):
        return True, "ok"

    def warmup(self, model=None):
        pass

    def chat_json(self, system, prompt, image_b64, schema, model=None):
        from app.vlm.client import VlmReply

        self.calls += 1
        self.last_model = model
        if self.error:
            raise self.error
        return VlmReply(data=self.reply, raw="{}", prompt_tokens=3000, output_tokens=400, total_ms=9000, load_ms=0)


def vlm_reply_for_routing_page() -> dict:
    """What a good VLM would return for make_routing_page()."""
    row = lambda r, op, desc, date, oper, hours, good, scrap, **kw: {  # noqa: E731
        "row": r, "op": op, "desc": desc, "wc": "", "date": date, "oper": oper, "hours": hours,
        "good": good, "scrap": scrap, "insp": "", "notes": "", "unclear": kw.get("unclear", []),
        "corrected": kw.get("corrected", []),
    }
    return {
        "header": {"job_no": "48213", "part_no": "CAB-1140", "rev": "", "customer": "", "qty_ordered": "",
                   "description": "", "date_started": "", "due_date": "", "salesperson": ""},
        "rows": [
            row(1, "10", "Saw cut", "12/9", "RM", "2.0", "120", "0"),
            row(2, "20", "Deburr", "12/9", "CV", "5.0", "120", "0", corrected=["hours"]),
            row(3, "30", "CNC mill", "12/10", "DK", "8.5", "12O", "0", unclear=["good"]),
        ],
        "footer": {"supervisor": "", "date_completed": "", "total_hours": "19.0"},
        "unclear_header": [],
    }
