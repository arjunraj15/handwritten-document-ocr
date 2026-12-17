"""Per-sheet record: parsing written values, consistency checks, JSON and CSV export."""
import csv
import io
import uuid
from datetime import date, datetime, timezone
from types import SimpleNamespace

from fastapi.testclient import TestClient

from app.main import app
from app.ocr import OcrPipeline
from app.routing.record import (
    build_sheet_record,
    parse_date,
    parse_hours,
    parse_initials,
    parse_int,
    records_to_csv,
)
from app.worker import claim_next, process_document

from conftest import FakeEngine, make_page, make_routing_page

RECEIVED = date(2026, 12, 20)


def test_parse_hours():
    for text, want in [("2.5", 2.5), (".75", 0.75), ("1:30", 1.5), ("2:15", 2.25), ("45 min", 0.75),
                       ("3 hrs", 3.0), ("1.5h", 1.5), ("7", 7.0)]:
        assert parse_hours(text) == want, text
    for text in ("1:75", "abc", "2..5", ""):
        assert parse_hours(text) is None, text


def test_parse_date_infers_the_year():
    assert parse_date("12/14", RECEIVED) == date(2026, 12, 14)
    assert parse_date("12/14/25", RECEIVED) == date(2025, 12, 14)
    assert parse_date("12-14-2026", RECEIVED) == date(2026, 12, 14)
    assert parse_date("12/30", date(2027, 1, 5)) == date(2026, 12, 30)  # last December
    assert parse_date("13/1", RECEIVED) is None and parse_date("2/30", RECEIVED) is None


def test_parse_int_and_initials():
    assert parse_int("120") == 120 and parse_int("1,200") == 1200 and parse_int("12O") is None
    assert parse_initials("j.s.") == "JS" and parse_initials("MIKE") is None


def _cell(field, text, row=None, review=False, flags=(), blank=False):
    return SimpleNamespace(id=uuid.uuid4(), field=field, row=row, text=text, confidence=0.95,
                           needs_review=review, flags=list(flags), blank=blank or not text)


def _doc():
    return SimpleNamespace(id=uuid.uuid4(), filename="routing_48240.jpg", document_type="routing_sheet",
                           engine="ocr", vlm_model=None, extraction={"form": "QA-RT-07"},
                           created_at=datetime(2026, 12, 20, tzinfo=timezone.utc), completed_at=None)


def _sheet(total="4.0", started="12/14", qty="36"):
    return [
        _cell("job_no", "48240"), _cell("qty_ordered", qty), _cell("date_started", started),
        _cell("op_seq", "10", 1), _cell("date", "12/14", 1), _cell("operator", "JS", 1),
        _cell("hours", "2.5", 1), _cell("qty_good", "36", 1), _cell("qty_scrap", "0", 1),
        _cell("op_seq", "20", 2), _cell("date", "12/15", 2), _cell("operator", "CV", 2),
        _cell("hours", "1:30", 2, review=True, flags=["low_confidence"]), _cell("qty_good", "35", 2),
        _cell("qty_scrap", "1", 2),
        _cell("op_seq", "30", 3),  # pre-printed op nobody worked
        _cell("op_seq", "", 4), _cell("date", "", 4),  # empty ruled row
        _cell("supervisor", "T. Pham"), _cell("date_completed", "12/15"), _cell("total_hours", total),
    ]


def test_record_shape_and_values():
    rec = build_sheet_record(_doc(), _sheet())
    assert rec["job"]["job_no"]["value"] == "48240"
    assert rec["job"]["date_started"]["value"] == "2026-12-14"
    assert [op["row"] for op in rec["operations"]] == [1, 2, 3]  # empty row 4 dropped
    op2 = rec["operations"][1]
    assert op2["hours"]["value"] == 1.5 and op2["hours"]["text"] == "1:30"
    assert op2["hours"]["needs_review"] and op2["hours"]["cell_id"]
    assert rec["operations"][2]["worked"] is False and rec["operations"][2]["op_seq"]["value"] == 30
    assert rec["checks"] == [] and rec["review_count"] == 1 and rec["needs_review"]


def test_record_checks_and_unparsed_values():
    cells = _sheet(total="9.0", qty="30")
    cells.append(_cell("notes", "rework", 1))
    cells[4] = _cell("date", "12/13", 1)  # before the start date
    cells[6] = _cell("hours", "2..5", 1)  # cannot be parsed
    rec = build_sheet_record(_doc(), cells)
    hours = rec["operations"][0]["hours"]
    assert hours["value"] is None and "unparsed" in hours["flags"] and hours["needs_review"]
    codes = {c["code"] for c in rec["checks"]}
    assert codes == {"TOTAL_HOURS_MISMATCH", "DATE_BEFORE_START", "QTY_OVER_ORDERED"}
    assert all(c["cell_ids"] for c in rec["checks"])


def test_csv_has_one_line_per_operation():
    rec = build_sheet_record(_doc(), _sheet())
    rows = list(csv.DictReader(io.StringIO(records_to_csv([rec]))))
    assert [r["op_seq"] for r in rows] == ["10", "20", "30"]
    assert rows[1]["hours"] == "1.5" and rows[1]["hours_written"] == "1:30"
    assert rows[1]["row_needs_review"] == "yes" and rows[1]["review_fields"] == "hours"
    assert rows[0]["job_no"] == "48240" and rows[0]["date_started"] == "2026-12-14"
    assert rows[2]["worked"] == "no"


def test_export_endpoints(db, settings):
    client = TestClient(app)
    data, raw = make_routing_page()
    doc_id = client.post("/api/v1/documents", files={"file": ("r.png", io.BytesIO(data), "image/png")}).json()["id"]
    assert client.get(f"/api/v1/documents/{doc_id}/record").status_code == 409  # not processed yet
    process_document(db, claim_next(db, settings), OcrPipeline(FakeEngine(raw), settings), settings)

    rec = client.get(f"/api/v1/documents/{doc_id}/record").json()
    assert rec["document_id"] == doc_id and rec["job"]["job_no"]["value"] == "48213"
    assert rec["operations"][0]["hours"]["value"] == 2.0

    one = client.get(f"/api/v1/documents/{doc_id}/record.csv")
    assert one.headers["content-type"].startswith("text/csv")
    assert 'filename="routing_48213.csv"' in one.headers["content-disposition"]
    assert one.text.startswith("﻿document_id,")

    plain = client.post("/api/v1/documents", files={"file": ("p.png", io.BytesIO(make_page()[0]), "image/png")}).json()["id"]
    process_document(db, claim_next(db, settings), OcrPipeline(FakeEngine(make_page()[1]), settings), settings)
    assert client.get(f"/api/v1/documents/{plain}/record").status_code == 409  # not a routing sheet

    every = list(csv.DictReader(io.StringIO(client.get("/api/v1/documents/records.csv").text.lstrip("﻿"))))
    assert {r["document_id"] for r in every} == {doc_id}
    chosen = client.get("/api/v1/documents/records.csv", params={"ids": [str(uuid.uuid4())]}).text
    assert chosen.lstrip("﻿").count("\n") == 1  # header only
    assert client.get(f"/api/v1/documents/{uuid.uuid4()}/record").status_code == 404
