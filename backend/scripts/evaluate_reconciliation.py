"""Score the Phase 4 exception report against the answer key.

    python scripts/evaluate_reconciliation.py            # ground-truth values (no OCR): the exit check
    python scripts/evaluate_reconciliation.py --ocr      # what PaddleOCR read
    python scripts/evaluate_reconciliation.py --vlm      # what the local VLM read
    add -v to list every exception

Found = an expected exception with the same file, row, op, field and code. Extra = anything
else the engine raised. With real reading, extras are mostly UNCERTAIN_READING warnings for
values the reader was unsure of (by design: nothing doubtful passes unseen); extra ERRORs are
the ones that would cost a reviewer real time.
"""
from __future__ import annotations

import argparse
import os

os.environ.setdefault("AMBIGUOUS_CHARACTER_REVIEW_ENABLED", "true")  # answer keys expect these findings
import csv
import json
import sys
import time
import uuid
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import create_engine  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from app.config import get_settings  # noqa: E402
from app.db import Base  # noqa: E402
from app import models  # noqa: E402,F401
from app.connectors.jobdata.importer import import_batch  # noqa: E402
from app.connectors.jobdata.lookup import load_view  # noqa: E402
from app.reconcile.engine import reconcile  # noqa: E402
from app.reconcile.sources import JobDataFinder, sheet_from_ground_truth, sheet_from_record  # noqa: E402
from app.routing.record import build_sheet_record  # noqa: E402

DATA = Path(__file__).resolve().parents[2] / "synthetic_data" / "poc1_billing_reconciliation"
RECEIVED = datetime(2026, 12, 12, tzinfo=timezone.utc)


def expected() -> dict[tuple, dict]:
    with open(DATA / "expected" / "expected_exceptions.csv", encoding="utf-8") as f:
        return {
            (r["file"], int(r["row"]) if r["row"] else None, int(r["op_seq"]) if r["op_seq"] else None,
             r["field"], r["exception_type"]): r
            for r in csv.DictReader(f)
        }


def reader(mode: str, settings, model: str | None):
    if mode == "ocr":
        from app.ocr import OcrPipeline
        from app.ocr.engine import PaddleEngine

        engine = PaddleEngine(settings)
        engine.warmup()
        pipe = OcrPipeline(engine, settings)
        return lambda data: pipe.run(data).routing
    if mode == "vlm":
        from app.vlm import build_vlm_pipeline

        pipe = build_vlm_pipeline(settings)
        name = model or settings.vlm_model
        pipe.client.warmup(name)
        return lambda data: pipe.run(data, name).routing
    return None


def main() -> int:
    ap = argparse.ArgumentParser()
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--ocr", action="store_true")
    g.add_argument("--vlm", action="store_true")
    ap.add_argument("--model")
    ap.add_argument("-v", "--verbose", action="store_true")
    args = ap.parse_args()
    mode = "ocr" if args.ocr else "vlm" if args.vlm else "ground truth"
    settings = get_settings()

    eng = create_engine("sqlite://")
    Base.metadata.create_all(eng)
    db = Session(eng)
    batch = import_batch(db, [(p.name, p.read_bytes()) for p in sorted((DATA / "job_data").glob("*.csv"))])
    finder, view = JobDataFinder(db, batch.id), load_view(db, batch)

    t0 = time.perf_counter()
    read = reader(mode.split()[0], settings, args.model)
    if read:
        print(f"{mode}: models ready in {time.perf_counter() - t0:.1f}s", flush=True)

    want = expected()
    got: dict[tuple, object] = {}
    secs = []
    for p in sorted((DATA / "ground_truth").glob("routing_*.json")):
        gt = json.loads(p.read_text(encoding="utf-8"))
        file = gt["file"].split("/")[-1]
        if read is None:
            sheet = sheet_from_ground_truth(gt, RECEIVED.date())
        else:
            t = time.perf_counter()
            res = read((DATA / gt["file"]).read_bytes())
            secs.append(time.perf_counter() - t)
            cells = [SimpleNamespace(**vars(c), id=uuid.uuid4()) for c in (res.cells if res else [])]
            doc = SimpleNamespace(id=uuid.uuid4(), filename=file, document_type="routing_sheet", engine=mode,
                                  vlm_model=args.model, extraction={}, created_at=RECEIVED, completed_at=None)
            sheet = sheet_from_record(build_sheet_record(doc, cells, view))
        for f in reconcile(sheet, finder, view.suggest):
            got[(file, f.row, f.op_seq, f.field, f.code)] = f

    found = [k for k in want if k in got]
    missed = [k for k in want if k not in got]
    extra = [k for k in got if k not in want]
    print(f"\nEXCEPTION REPORT vs ANSWER KEY ({mode})")
    print(f"  expected exceptions found: {len(found)}/{len(want)} = {len(found) / len(want):.0%}")
    for k in missed:
        print(f"  MISSED  {k[0]} row {k[1]} op {k[2]} {k[3]} {k[4]}  ({want[k]['expected_resolution'][:70]})")
    by_sev = Counter(got[k].severity for k in extra)
    print(f"  extra exceptions: {len(extra)} (ERROR {by_sev['ERROR']}, WARN {by_sev['WARN']}, INFO {by_sev['INFO']})")
    for k in sorted(extra, key=lambda k: (got[k].severity != "ERROR", k[0], k[1] or 0)):
        if args.verbose or got[k].severity == "ERROR":
            f = got[k]
            print(f"  EXTRA   {f.severity:5s} {k[0]} row {k[1]} op {k[2]} {k[3]} {k[4]}: {f.message[:90]}")
    if args.verbose:
        print("  extra by code:", dict(Counter(k[4] for k in extra)))
    if secs:
        print(f"  reading time per sheet: avg {sum(secs) / len(secs):.1f}s")
    return 0 if not missed else 1


if __name__ == "__main__":
    raise SystemExit(main())
