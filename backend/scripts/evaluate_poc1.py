"""POC 1 end-to-end evaluation against every answer key. Exits non-zero if a target is missed.

    python scripts/evaluate_poc1.py          # no OCR, a few seconds: suitable for CI
    python scripts/evaluate_poc1.py --ocr    # also reads the 14 sheets with PaddleOCR (needs the models)

Checks:
  intake        each file in the synthetic folder vs manifest.csv expected_intake
  placement     ground-truth values land in the right form cell (target 95%)
  exceptions    recall and precision vs expected_exceptions.csv (from ground truth: 100% / 100%)
  billing       expected_billing.csv: statuses before review; approved hours and amounts after
                applying the answer key's resolutions as reviewer decisions (exact)
  --ocr adds    field accuracy per column and per handwriting style, review flagging, and
                exception recall from what OCR actually read (reported, not gated: synthetic fonts)
"""
from __future__ import annotations

import argparse
import os

os.environ.setdefault("AMBIGUOUS_CHARACTER_REVIEW_ENABLED", "true")  # answer keys expect these findings
import csv
import json
import re
import shutil
import subprocess
import sys
import tempfile
from datetime import date, datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from sqlalchemy import create_engine  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from app import models  # noqa: E402,F401
from app.config import get_settings  # noqa: E402
from app.db import Base  # noqa: E402
from app.connectors.intake import IntakeError, check_image, folder_files  # noqa: E402
from app.connectors.jobdata.importer import import_batch  # noqa: E402
from app.connectors.jobdata.lookup import load_rates, load_view  # noqa: E402
from app.reconcile.billing import ExcState, billing_lines  # noqa: E402
from app.reconcile.engine import reconcile  # noqa: E402
from app.reconcile.sources import JobDataFinder, sheet_from_ground_truth  # noqa: E402

DATA = ROOT.parent / "synthetic_data" / "poc1_billing_reconciliation"
RECEIVED = date(2026, 12, 12)
HELD = {("routing_48199.jpg", 3, 20, "hours", "IMPLAUSIBLE_HOURS")}
results: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: str) -> None:
    results.append((name, ok, detail))
    print(f"[{'PASS' if ok else 'FAIL'}] {name}: {detail}", flush=True)


def eval_intake(settings) -> None:
    with open(DATA / "manifest.csv", encoding="utf-8") as f:
        want = {Path(r["file"]).name: ("REJECT" if r["expected_intake"] == "REJECT_OR_FAIL" else r["expected_intake"])
                for r in csv.DictReader(f)}
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp)
        for sub in ("routing_sheets", "intake_edge_cases"):
            for p in (DATA / sub).iterdir():
                shutil.copy2(p, folder / p.name)
        seen, got = set(), {}
        for p in folder_files(folder):
            data = p.read_bytes()
            try:
                img = check_image(data, settings)
                got[p.name] = "DUPLICATE" if img.sha256 in seen else "ACCEPT"
                seen.add(img.sha256)
            except IntakeError:
                got[p.name] = "REJECT"
    wrong = sorted(f for f in want if got.get(f) != want[f])
    check("intake", not wrong, f"{len(want) - len(wrong)}/{len(want)} files as in manifest.csv" +
          (f"; wrong: {', '.join(wrong)}" if wrong else ""))


def snapshot():
    eng = create_engine("sqlite://")
    Base.metadata.create_all(eng)
    db = Session(eng)
    batch = import_batch(db, [(p.name, p.read_bytes()) for p in sorted((DATA / "job_data").glob("*.csv"))])
    return db, JobDataFinder(db, batch.id), load_view(db, batch), load_rates(db, batch.id)


def eval_exceptions_and_billing() -> None:
    db, finder, view, rates = snapshot()
    with open(DATA / "expected" / "expected_exceptions.csv", encoding="utf-8") as f:
        exp = {(r["file"], int(r["row"]) if r["row"] else None, int(r["op_seq"]) if r["op_seq"] else None,
                r["field"], r["exception_type"]): r for r in csv.DictReader(f)}
    with open(DATA / "expected" / "expected_billing.csv", encoding="utf-8") as f:
        bill = {(r["job_no"], int(r["op_seq"])): r for r in csv.DictReader(f)}

    got, before, after = {}, {}, {}
    for p in sorted((DATA / "ground_truth").glob("routing_*.json")):
        sheet = sheet_from_ground_truth(json.loads(p.read_text(encoding="utf-8")), RECEIVED)
        for f in reconcile(sheet, finder, view.suggest):
            got[(sheet.file, f.row, f.op_seq, f.field, f.code)] = f
        override = (exp.get((sheet.file, None, None, "job_no", "JOB_NOT_FOUND")) or {}).get("resolved_value")
        for decided in (False, True):
            ov = override if decided else None
            states = []
            for f in reconcile(sheet, finder, view.suggest, ov):
                key = (sheet.file, f.row, f.op_seq, f.field, f.code)
                s = ExcState(f.code, f.severity, f.row, f.op_seq, f.field)
                if decided:
                    s.decided_at = datetime.now(timezone.utc)
                    s.action, s.value = ("hold", None) if key in HELD else ("correct", exp[key]["resolved_value"])
                states.append(s)
            sheet_no = sheet.job_no.text
            job = finder(ov or sheet_no)
            for ln in billing_lines(sheet, job, states, rates, sheet_no, ov):
                (after if decided else before)[(ln.job, ln.op_seq)] = ln

    found = [k for k in exp if k in got]
    extra = [k for k in got if k not in exp]
    recall, precision = len(found) / len(exp), len(found) / len(got) if got else 0
    check("exceptions", recall == 1 and precision == 1,
          f"recall {len(found)}/{len(exp)} = {recall:.0%}, precision {len(found)}/{len(got)} = {precision:.0%}" +
          (f"; missed {len(exp) - len(found)}, extra {len(extra)}" if recall < 1 or extra else ""))

    status_ok = sum(1 for (job, op), w in bill.items() if "sheet says" not in job and (job, op) in before
                    and before[(job, op)].status == ("REVIEW" if w["status"] == "HOLD" else w["status"]))
    gradable = sum(1 for job, _ in bill if "sheet says" not in job)
    check("billing before review", status_ok == gradable, f"{status_ok}/{gradable} line statuses")
    exact = sum(1 for k, w in bill.items() if k in after and after[k].approved_hours == float(w["approved_hours"])
                and f"{after[k].amount:.2f}" == w["amount_usd"])
    total = sum(ln.amount or 0 for ln in after.values())
    want_total = sum(float(w["amount_usd"]) for w in bill.values())
    check("billing after review", exact == len(bill) and len(after) == len(bill),
          f"{exact}/{len(bill)} lines exact (approved hours and amount); total ${total:,.2f} vs ${want_total:,.2f}")


def run_script(name: str, *args: str, pattern: str) -> list[str]:
    out = subprocess.run([sys.executable, "-u", str(ROOT / "scripts" / name), *args], cwd=ROOT, capture_output=True,
                         text=True, encoding="utf-8", errors="replace")
    return [ln for ln in out.stdout.splitlines() if re.search(pattern, ln)]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--ocr", action="store_true", help="also read the sheets with PaddleOCR")
    args = ap.parse_args()
    settings = get_settings()

    eval_intake(settings)
    lines = run_script("evaluate_routing.py", pattern=r"^PLACEMENT|^FLAGGED")
    m = re.search(r"= ([\d.]+)%", next((ln for ln in lines if ln.startswith("PLACEMENT")), ""))
    check("placement", bool(m) and float(m.group(1)) >= 95, lines[0] if lines else "evaluate_routing.py failed")
    eval_exceptions_and_billing()

    if args.ocr:
        print("\nReading with PaddleOCR (reported, not gated):", flush=True)
        for ln in run_script("evaluate_routing.py", "--ocr", pattern=r"^  \S.*= [\d.]+%|^HANDWRITTEN|^FLAGGED|^TIME"):
            print("  " + ln.strip())
        for ln in run_script("evaluate_reconciliation.py", "--ocr", pattern=r"found|extra exceptions|MISSED"):
            print("  " + ln.strip())

    failed = [n for n, ok, _ in results if not ok]
    print(f"\n{'ALL TARGETS MET' if not failed else 'FAILED: ' + ', '.join(failed)}")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
