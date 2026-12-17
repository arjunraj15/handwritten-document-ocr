"""Phase 3: importing the job data CSVs, and what the sheet record does with them."""
import io
import uuid
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

from fastapi.testclient import TestClient

from app.main import app
from app.connectors.jobdata.importer import identify, import_batch, parse_file, _Report
from app.connectors.jobdata.lookup import JobDataView, JobInfo, _slip, current_batch, load_view
from app.routing.record import build_sheet_record, parse_date

SAMPLE = Path(__file__).resolve().parents[2] / "synthetic_data" / "poc1_billing_reconciliation" / "job_data"


def _sample_files():
    return [(p.name, p.read_bytes()) for p in sorted(SAMPLE.glob("*.csv"))]


def _upload(client, files, note=None):
    data = {"note": note} if note else None
    return client.post("/api/v1/job-data/import", data=data,
                       files=[("files", (name, io.BytesIO(b), "text/csv")) for name, b in files])


def test_import_the_sample_export():
    client = TestClient(app)
    r = _upload(client, _sample_files(), note="synthetic export")
    assert r.status_code == 201, r.text
    b = r.json()
    assert b["status"] == "ready" and b["current"] and b["note"] == "synthetic export"
    assert b["counts"] == {"customers": 3, "job_operations": 70, "jobs": 16, "operators": 7, "rate_card": 11,
                           "time_scans": 70}
    assert b["issues"] == []

    listing = client.get("/api/v1/job-data/batches").json()
    assert listing["current_id"] == b["id"] and len(listing["items"]) == 1
    assert {t["table"] for t in listing["tables"] if t["needed"]} == {"jobs", "job_operations", "time_scans", "operators"}

    job = client.get("/api/v1/job-data/jobs/48213").json()
    assert job["part_no"] == "CAB-1140" and job["date_opened"] == "2026-12-09"
    assert job["customer_name"] == "Meridian Jet Services" and job["priority_customer"] is True
    assert job["operations"][0]["rate_per_hour"] == 85  # SAW on the rate card
    assert [o["op_seq"] for o in job["operations"]] == [10, 20, 30, 90]
    assert job["time_scans"] and all(s["op_seq"] in (10, 20, 30, 90) for s in job["time_scans"])
    assert client.get("/api/v1/job-data/jobs/48210").status_code == 404  # transposed number, not in the data

    jobs = client.get("/api/v1/job-data/jobs").json()
    assert len(jobs) == 16 and [j["job_no"] for j in jobs] == sorted(j["job_no"] for j in jobs)
    j = next(j for j in jobs if j["job_no"] == "48213")
    assert (j["customer_name"], j["operations"], j["time_scans"], j["scan_hours"]) == ("Meridian Jet Services", 4, 4, 15.5)
    assert j["sheets"] == 0  # no routing sheet uploaded in this test
    assert len(client.get("/api/v1/job-data/operators").json()) == 7
    assert len(client.get("/api/v1/job-data/customers").json()) == 3
    assert len(client.get("/api/v1/job-data/rates").json()) == 11


def test_files_are_recognised_by_columns_not_name():
    assert identify(["job_no", "op_seq", "op_description", "work_center", "est_hours"]).table == "job_operations"
    assert identify(["Scan ID", "Job No", "Op Seq", "Hours"]).table == "time_scans"  # header case/spacing
    assert identify(["job_no", "customer_id", "qty_ordered"]).table == "jobs"
    assert identify(["foo", "bar"]) is None


def test_bad_rows_are_reported_and_skipped(db):
    jobs = (b"job_no,customer_id,qty_ordered,date_opened,colour\n"
            b"48180,C100,24,2026-12-07,red\n"
            b"48181,C100,lots,2026-12-07,red\n"      # qty not a number
            b",C100,5,2026-12-07,red\n"              # job_no missing
            b"48182,C100,5,12/08/2026,red\n"         # US date: accepted
            b"48180,C101,9,2026-12-09,red\n")        # duplicate job_no
    report = _Report()
    [(spec, rows, skipped)] = parse_file("export1.csv", jobs, report)
    assert spec.table == "jobs" and [r["job_no"] for r in rows] == ["48180", "48182"] and skipped == 3
    assert rows[1]["date_opened"] == date(2026, 12, 8)
    msgs = [(i["line"], i["column"], i["message"]) for i in report.issues]
    assert (None, None, "extra columns ignored: colour") in msgs
    assert any(line == 3 and col == "qty_ordered" for line, col, _ in msgs)
    assert any(line == 4 and col == "job_no" for line, col, _ in msgs)
    assert any(line == 6 and "duplicate" in m for line, _, m in msgs)

    batch = import_batch(db, [("export1.csv", jobs), ("notes.csv", b"what,ever\n1,2\n")])
    assert batch.status == "incomplete" and batch.counts == {"jobs": 2}
    issues = " | ".join(i["message"] for i in batch.issues)
    assert "columns not recognised" in issues and "no time_scans file" in issues
    assert current_batch(db) is None  # an incomplete snapshot never becomes the current one


def test_newest_ready_batch_is_current(db):
    first = import_batch(db, _sample_files())
    second = import_batch(db, _sample_files())
    second.imported_at = first.imported_at + timedelta(minutes=5)
    db.commit()
    import_batch(db, [("jobs.csv", (SAMPLE / "jobs.csv").read_bytes())])  # incomplete, newer
    assert current_batch(db).id == second.id
    view = load_view(db)
    assert "48213" in view.jobs and view.jobs["48213"].op_seqs == [10, 20, 30, 90] and "LB" in view.operators


def test_job_number_slips():
    assert _slip("48210", "48201") == "two digits swapped"
    assert _slip("48210", "48216") == "one digit differs (0 vs 6)"
    assert _slip("4821", "48213") == "one digit missing or extra"
    assert _slip("48210", "48210") is None and _slip("48210", "49999") is None


def test_dates_take_their_year_from_the_job():
    opened = date(2026, 12, 28)
    assert parse_date("1/3", opened, after_ref=True) == date(2027, 1, 3)  # job opened late December
    assert parse_date("12/30", opened, after_ref=True) == date(2026, 12, 30)
    assert parse_date("1/3", date(2027, 1, 10)) == date(2027, 1, 3)  # from the received date


def _cell(field, text, row=None):
    return SimpleNamespace(id=uuid.uuid4(), field=field, row=row, text=text, confidence=0.95,
                           needs_review=False, flags=[], blank=not text)


def _doc():
    return SimpleNamespace(id=uuid.uuid4(), filename="routing_48210.jpg", document_type="routing_sheet",
                           engine="ocr", vlm_model=None, extraction={}, completed_at=None,
                           created_at=datetime(2027, 1, 10, tzinfo=timezone.utc))


def _view():
    jobs = {
        "48201": JobInfo("48201", "C101", "DRW-2280", 30, date(2026, 12, 28), None, "In process", [10, 20]),
        "48211": JobInfo("48211", "C100", "SEAT-2207", 24, date(2026, 12, 1), None, "In process", [10]),
    }
    return JobDataView(uuid.uuid4(), "2027-01-02T00:00:00+00:00", jobs, {"RM": "R. Mills", "JS": "J. Soto"})


def test_record_checks_job_number_and_operators():
    cells = [_cell("job_no", "48210"), _cell("part_no", "DRW-2280"), _cell("qty_ordered", "30"),
             _cell("op_seq", "10", 1), _cell("date", "1/3", 1), _cell("operator", "RM", 1), _cell("hours", "2", 1),
             _cell("op_seq", "20", 2), _cell("date", "1/4", 2), _cell("operator", "ZZ", 2), _cell("hours", "1", 2)]
    rec = build_sheet_record(_doc(), cells, _view())
    jv = rec["job"]["job_no"]
    assert "job_not_found" in jv["flags"] and jv["needs_review"]
    assert jv["suggestions"][0] == {"job_no": "48201", "reason": "two digits swapped; same part no. and qty ordered"}
    assert rec["job_data"]["job_found"] is False
    ops = rec["operations"]
    assert not ops[0]["operator"]["needs_review"]
    assert "unknown_operator" in ops[1]["operator"]["flags"] and ops[1]["operator"]["needs_review"]

    cells[0] = _cell("job_no", "48201")  # the right job: its open date sets the year
    rec = build_sheet_record(_doc(), cells, _view())
    assert rec["job_data"]["job_found"] and rec["job_data"]["date_opened"] == "2026-12-28"
    assert rec["operations"][0]["date"]["value"] == "2027-01-03"
    assert rec["job"]["job_no"].get("suggestions") is None


def test_record_without_job_data_still_works():
    rec = build_sheet_record(_doc(), [_cell("job_no", "48210"), _cell("operator", "ZZ", 1)])
    assert rec["job_data"] is None and rec["job"]["job_no"]["flags"] == []
    assert rec["operations"][0]["operator"]["flags"] == []
