"""Job data as one combined CSV (synthetic_data/poc1_set1_correct and poc1_set2_errors).

The single file is split into the same tables as the six-file export, so everything after the
import (lookups, reconciliation, billing) works unchanged. Exit checks: set 1 raises nothing,
set 2 gives exactly its answer key.
"""
import csv
import json
from datetime import date
from pathlib import Path

import pytest

from app.connectors.jobdata.importer import _Report, import_batch, is_combined, parse_file
from app.connectors.jobdata.lookup import load_view
from app.reconcile.engine import reconcile
from app.reconcile.sources import JobDataFinder, sheet_from_ground_truth

ROOT = Path(__file__).resolve().parents[2] / "synthetic_data"
SET1, SET2 = ROOT / "poc1_set1_correct", ROOT / "poc1_set2_errors"
RECEIVED = date(2026, 12, 17)


def _import(db, folder):
    f = folder / "job_data" / "job_data.csv"
    return import_batch(db, [(f.name, f.read_bytes())])


def _reconcile_all(db, folder):
    batch = _import(db, folder)
    finder, view = JobDataFinder(db, batch.id), load_view(db, batch)
    got = set()
    for p in sorted((folder / "ground_truth").glob("routing_*.json")):
        sheet = sheet_from_ground_truth(json.loads(p.read_text(encoding="utf-8")), RECEIVED)
        for x in reconcile(sheet, finder, view.suggest):
            got.add((sheet.file, x.job_no, x.row, x.op_seq, x.field, x.code, x.severity))
    return got


def test_single_file_loads_every_table(db):
    batch = _import(db, SET2)
    assert batch.status == "ready"
    # operators and rates come from the rows, so only people with a scan and work centres in use appear
    assert batch.counts == {"jobs": 10, "job_operations": 45, "time_scans": 54, "operators": 7, "customers": 3,
                            "rate_card": 8}
    assert [i["message"].split(":")[0] for i in batch.issues] == ["extra columns ignored"]
    assert {f["table"] for f in batch.files} == {"jobs", "job_operations", "time_scans", "operators", "customers",
                                                 "rate_card"}


def test_set1_correct_raises_nothing(db):
    assert _reconcile_all(db, SET1) == set()


def test_set2_matches_its_answer_key(db):
    with open(SET2 / "expected" / "expected_exceptions.csv", encoding="utf-8") as f:
        want = {(r["file"], r["job_no"], int(r["row"]) if r["row"] else None,
                 int(r["op_seq"]) if r["op_seq"] else None, r["field"], r["exception_type"], r["severity"])
                for r in csv.DictReader(f)}
    got = _reconcile_all(db, SET2)
    assert got - want == set(), "unexpected exceptions"
    assert want - got == set(), "missed exceptions"
    assert len(want) == 14


HEAD = ("job_no,customer_id,part_no,qty_ordered,op_seq,op_description,work_center,est_hours,rate_per_hour_usd,"
        "scan_id,scan_date,operator,operator_name,hours,qty_good,qty_scrap\n")


def test_repeats_are_fine_conflicts_are_reported():
    data = (HEAD +
            "48300,C100,P-1,10,10,Cut,SAW-01,1.0,85,TS-1,2026-12-01,OW,Owen Whitaker,0.5,0,0\n"
            "48300,C100,P-1,10,10,Cut,SAW-01,1.0,85,TS-2,2026-12-01,OW,Owen Whitaker,0.5,10,0\n"
            "48300,C100,P-1,10,20,Mill,VMC-03,3.0,135,,,,,,,\n"            # operation with no scan
            "48300,C100,P-1,10,30,Deburr,SAW-01,1.0,99,TS-3,2026-12-02,MA,Marco Alvarez,1.0,10,0\n").encode()
    assert is_combined(HEAD.strip().split(","))
    report = _Report()
    tables = {spec.table: rows for spec, rows, _ in parse_file("all.csv", data, report)}
    assert [r["job_no"] for r in tables["jobs"]] == ["48300"]
    assert [r["op_seq"] for r in tables["job_operations"]] == [10, 20, 30]
    assert [r["scan_id"] for r in tables["time_scans"]] == ["TS-1", "TS-2", "TS-3"]
    assert [r["initials"] for r in tables["operators"]] == ["OW", "MA"]
    assert [(r["work_center"], r["rate_per_hour_usd"]) for r in tables["rate_card"]] == [("SAW-01", 85), ("VMC-03", 135)]
    assert "customers" not in tables  # no customer_name etc. in this file is fine: customer_id is the key
    msgs = [(i["line"], i["message"]) for i in report.issues]
    assert any(line == 5 and "rate_card" in m and "values differ from line 2" in m for line, m in msgs)
    assert len(msgs) == 1


@pytest.mark.parametrize("headers", [["Scan ID", "Job No", "Op Seq", "Hours"], ["job_no", "op_seq", "est_hours"]])
def test_table_files_are_not_mistaken_for_the_single_file(headers):
    assert not is_combined(headers)
