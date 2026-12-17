"""Phase 5 billing summary against expected_billing.csv.

Two stages, because the answer key mixes "before" and "after" review:
1. Before any decision: each line's status (READY / REVIEW; the HOLD line is REVIEW until a
   reviewer holds it), sheet hours, job data hours, work centre and rate must match.
2. After applying the answer key's resolutions as reviewer decisions: approved hours and
   amount must match exactly, the held line is HOLD and every other line READY.
"""
import csv
import json
from datetime import date, datetime, timezone
from pathlib import Path

import pytest

from app.connectors.jobdata.importer import import_batch
from app.connectors.jobdata.lookup import load_rates, load_view
from app.reconcile.billing import ExcState, billing_lines
from app.reconcile.engine import reconcile
from app.reconcile.sources import JobDataFinder, sheet_from_ground_truth

DATA = Path(__file__).resolve().parents[2] / "synthetic_data" / "poc1_billing_reconciliation"
RECEIVED = date(2026, 12, 12)
HELD = {("routing_48199.jpg", 3, 20, "hours", "IMPLAUSIBLE_HOURS")}  # "hold - confirm with shop"


def _num(s):
    return None if s in ("", None) else float(s)


@pytest.fixture
def setup(db):
    batch = import_batch(db, [(p.name, p.read_bytes()) for p in sorted((DATA / "job_data").glob("*.csv"))])
    with open(DATA / "expected" / "expected_exceptions.csv", encoding="utf-8") as f:
        resolutions = {(r["file"], int(r["row"]) if r["row"] else None, int(r["op_seq"]) if r["op_seq"] else None,
                        r["field"], r["exception_type"]): r["resolved_value"] for r in csv.DictReader(f)}
    with open(DATA / "expected" / "expected_billing.csv", encoding="utf-8") as f:
        expected = {(r["job_no"], int(r["op_seq"])): r for r in csv.DictReader(f)}
    return JobDataFinder(db, batch.id), load_view(db, batch), load_rates(db, batch.id), resolutions, expected


def _bill(setup, decide: bool):
    finder, view, rates, resolutions, _ = setup
    out = {}
    for p in sorted((DATA / "ground_truth").glob("routing_*.json")):
        sheet = sheet_from_ground_truth(json.loads(p.read_text(encoding="utf-8")), RECEIVED)
        sheet_no = sheet.job_no.text
        override = None
        if decide and resolutions.get((sheet.file, None, None, "job_no", "JOB_NOT_FOUND")):
            override = resolutions[(sheet.file, None, None, "job_no", "JOB_NOT_FOUND")]
        findings = reconcile(sheet, finder, view.suggest, override)
        states = []
        for f in findings:
            key = (sheet.file, f.row, f.op_seq, f.field, f.code)
            s = ExcState(f.code, f.severity, f.row, f.op_seq, f.field)
            if decide:
                s.decided_at = datetime.now(timezone.utc)
                if key in HELD:
                    s.action = "hold"
                else:
                    s.action, s.value = "correct", resolutions[key]
            states.append(s)
        job = finder(override or "".join(sheet_no.split()))
        for line in billing_lines(sheet, job, states, rates, sheet_no, override):
            out[(line.job, line.op_seq)] = line
    return out


def test_billing_before_review(setup):
    expected = setup[4]
    got = _bill(setup, decide=False)
    for (job, op), want in expected.items():
        if "sheet says" in job:  # job not found: nothing to bill against until the reviewer picks the job
            sheet_no = job.split("sheet says ")[1].rstrip(")")
            line = got[(f"{sheet_no} (not in job data)", op)]
            assert line.status == "REVIEW" and line.job_data_hours is None and line.job_no is None
            continue
        line = got[(job, op)]
        status = "REVIEW" if want["status"] == "HOLD" else want["status"]
        assert (line.status, line.sheet_hours, line.job_data_hours, line.work_center, line.rate) == (
            status, float(want["sheet_hours"]), _num(want["job_data_hours"]), want["work_center"],
            float(want["rate_per_hour"])), (job, op)
        assert set(line.codes) == {c.strip() for c in want["exception_codes"].split(";") if c.strip()}, (job, op)
    assert len(got) == len(expected)


def test_billing_after_review_matches_the_answer_key(setup):
    expected = setup[4]
    got = _bill(setup, decide=True)
    assert set(got) == set(expected)
    for key, want in expected.items():
        line = got[key]
        assert line.approved_hours == float(want["approved_hours"]), key
        assert f"{line.amount:.2f}" == want["amount_usd"], key
        assert line.status == ("HOLD" if want["status"] == "HOLD" else "READY"), key
    assert sum(line.amount for line in got.values()) == pytest.approx(
        sum(float(w["amount_usd"]) for w in expected.values()))


def test_corrected_cell_bills_nothing_until_decided():
    from app.reconcile.model import CORRECTION, JobFacts, OpFact, RowIn, ScanFact, SheetIn, Val

    def v(x, doubts=()):
        return Val(x, str(x), set(doubts))
    row = RowIn(1, v(60), v("2026-12-10"), v("TP"), v(455.0, {CORRECTION}), v(12), v(0), True)
    job = JobFacts("48220", None, 12, {60: OpFact(60, None, "FINISH", 5.0)}, [ScanFact("S1", 60, None, "TP", 5.0, 12, 0)])
    state = ExcState("CORRECTION_ON_SHEET", "WARN", 1, 60, "hours")
    [line] = billing_lines(SheetIn("t", v("48220"), None, 12, [row]), job, [state], {"FINISH": 96.0}, "48220")
    assert (line.sheet_hours, line.approved_hours, line.status) == (455.0, 0.0, "REVIEW")
    state.action, state.value, state.decided_at = "correct", "5.0", datetime.now(timezone.utc)
    [line] = billing_lines(SheetIn("t", v("48220"), None, 12, [row]), job, [state], {"FINISH": 96.0}, "48220")
    assert (line.approved_hours, line.amount, line.status) == (5.0, 480.0, "READY")
