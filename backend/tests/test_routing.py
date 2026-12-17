import numpy as np
import pytest

from app.ocr import OcrPipeline
from app.routing.cells import CellReading, InkStats, decide, needs_review
from app.routing.grid import Cell
from app.routing.layout import FieldCell, is_routing_sheet, label_score

from conftest import FakeCropEngine, FakeEngine, RT_ROWS, make_page, make_routing_page


@pytest.fixture(scope="module")
def routing_page():
    return make_routing_page()


def _cells(result):
    return {(c.field, c.row): c for c in result.routing.cells}


def test_form_markers():
    assert is_routing_sheet(["SHOP ROUTING / JOB TRAVELER", "QTY SCRAP"])
    assert not is_routing_sheet(["PURCHASE ORDER", "QTY", "Ship to"])
    assert label_score("JOB N0.", "JOB NO.") > 0.8
    assert label_score("HOURS", "QTY GOOD") < 0.5


def test_other_documents_are_left_alone(settings):
    data, raw = make_page()
    assert OcrPipeline(FakeEngine(raw), settings).run(data).routing is None


def test_fields_land_in_their_cells(settings, routing_page):
    data, raw = routing_page
    rt = OcrPipeline(FakeEngine(raw), settings).run(data).routing
    assert rt is not None and rt.warnings == []
    assert rt.table_rows == RT_ROWS
    cells = _cells(OcrPipeline(FakeEngine(raw), settings).run(data))

    assert cells[("job_no", None)].text == "48213"
    assert cells[("part_no", None)].text == "CAB-1140"
    assert cells[("total_hours", None)].text == "19.0"
    assert cells[("op_seq", 2)].text == "20"
    assert cells[("operation", 3)].text == "CNC mill"
    assert cells[("hours", 1)].text == "2.0"
    assert cells[("qty_good", 1)].text == "120"
    assert cells[("operator", 2)].text == "CV"
    # the printed label is not part of the value
    assert "JOB" not in cells[("job_no", None)].text
    # every header, table and footer field is present
    assert {f for f, _ in cells} >= {"job_no", "customer", "special_instructions", "supervisor",
                                     "billing_reviewed_by", "inspector", "notes"}


def test_cell_states(settings, routing_page):
    data, raw = routing_page
    cells = _cells(OcrPipeline(FakeEngine(raw), settings).run(data))

    clean = cells[("hours", 1)]
    assert not clean.needs_review and clean.flags == []

    struck = cells[("hours", 2)]
    assert "struck_through" in struck.flags and struck.needs_review

    faint = cells[("hours", 3)]
    assert "low_contrast" in faint.flags and faint.needs_review

    empty = cells[("hours", 5)]
    assert empty.blank and empty.text == "" and not empty.needs_review
    assert cells[("supervisor", None)].blank


def test_polygons_are_in_original_pixels(settings, routing_page):
    data, raw = routing_page
    cells = _cells(OcrPipeline(FakeEngine(raw), settings).run(data))
    xs = [p[0] for p in cells[("hours", 1)].polygon]
    ys = [p[1] for p in cells[("hours", 1)].polygon]
    # HOURS column is x 1130-1330, data row 1 is y 535-625 on the drawn page
    assert 1125 <= min(xs) <= 1145 and 1315 <= max(xs) <= 1335
    assert 530 <= min(ys) <= 545 and 615 <= max(ys) <= 630


def test_cells_are_reread_and_disagreement_flagged(settings, routing_page):
    data, raw = routing_page
    engine = FakeCropEngine(raw, reply=("7", 0.99))
    cells = _cells(OcrPipeline(engine, settings).run(data))
    assert engine.crops, "non-blank cells should be re-read"
    assert all(c.ndim == 3 and c.shape[0] > 4 for c in engine.crops)

    c = cells[("hours", 1)]
    assert c.reread_text == "7" and c.ocr_text == "2.0"
    assert "readings_disagree" in c.flags and c.needs_review
    assert cells[("hours", 5)].reread_text is None  # blank cells are not sent


def test_extraction_failure_keeps_ocr_result(settings, routing_page, monkeypatch):
    data, raw = routing_page

    def boom(*a, **k):
        raise RuntimeError("bad grid")

    monkeypatch.setattr("app.ocr.pipeline.extract_routing_sheet", boom)
    result = OcrPipeline(FakeEngine(raw), settings).run(data)
    assert result.lines and result.routing.cells == []
    assert "bad grid" in result.routing.warnings[0]


def _reading(**ink):
    stats = dict(blank=False, ink_px=500, darkness=150.0, fill=0.3, soft=0.2, bbox=(0, 0, 10, 10), struck=False)
    stats.update(ink)
    return CellReading(fc=FieldCell("table", "hours", Cell(0, 0, 10, 10), row=1), ink=InkStats(**stats))


def test_decide_rules():
    r = _reading()
    r.ocr_text, r.ocr_confidence = "2.0", 0.95
    r.reread_text, r.reread_confidence = "2 .0", 0.9
    decide(r, 0.8)
    assert r.text == "2.0" and r.flags == [] and not needs_review(r)  # same once spaces are ignored

    r = _reading(fill=0.8, soft=0.6)
    r.ocr_text, r.ocr_confidence = "48224", 0.9
    decide(r, 0.8)
    assert "smudged" in r.flags and needs_review(r)

    r = _reading()
    decide(r, 0.8)
    assert r.flags == ["unread_ink", "low_confidence"]  # ink but nothing read: never silently empty

    r = _reading(blank=True, bbox=None)
    decide(r, 0.8)
    assert r.flags == ["blank"] and not needs_review(r)
