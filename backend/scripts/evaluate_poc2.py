"""POC 2 end-to-end evaluation against every answer key. Exits non-zero if a target is missed.

    python scripts/evaluate_poc2.py          # no OCR, a few seconds: suitable for CI
    python scripts/evaluate_poc2.py --ocr    # also reads every PO with PaddleOCR (GPU in the worker image)

Checks:
  intake      each file in the synthetic folder vs manifest.csv expected_intake
  placement   ground-truth values land in the right form cell (target 95%)
  matching    findings and per-line results vs expected_exceptions.csv / expected_matches.csv (100% / 100%)
  orders      approved orders after applying the answer key's resolutions as reviewer decisions
              vs expected_orders.csv (exact)
  --ocr adds  value accuracy per handwriting style, review flagging, seconds per PO (reported, not gated)
"""
from __future__ import annotations

import argparse
import os

os.environ.setdefault("AMBIGUOUS_CHARACTER_REVIEW_ENABLED", "true")  # answer keys expect these findings
import csv
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))  # the answer-key helpers the tests use

from sqlalchemy import create_engine  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402
from sqlalchemy.pool import StaticPool  # noqa: E402

from app import models  # noqa: E402,F401
from app.config import get_settings  # noqa: E402
from app.connectors.intake import IntakeError, check_image, folder_files  # noqa: E402
from app.connectors.salesorders.importer import import_batch  # noqa: E402
from app.connectors.salesorders.lookup import load_view  # noqa: E402
from app.db import Base  # noqa: E402
from app.match.review import decide, po_review  # noqa: E402
from app.match.service import match_all  # noqa: E402
from app.models import PoException  # noqa: E402

DATA = ROOT.parent / "synthetic_data" / "poc2_po_matching"
REVIEWER = "Order Reviewer"
results: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: str) -> None:
    results.append((name, ok, detail))
    print(f"[{'PASS' if ok else 'FAIL'}] {name}: {detail}", flush=True)


def rows(path: str) -> list[dict]:
    with open(DATA / path, encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def eval_intake(settings) -> None:
    want = {Path(r["file"]).name: ("REJECT" if r["expected_intake"] == "REJECT_OR_FAIL" else r["expected_intake"]) for r in rows("manifest.csv")}
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp)
        for sub in ("purchase_orders", "holdout/purchase_orders", "intake_edge_cases"):
            if (DATA / sub).is_dir():
                for p in (DATA / sub).iterdir():
                    shutil.copy2(p, folder / p.name)
        seen, got = set(), {}
        for p in folder_files(folder):
            try:
                img = check_image(p.read_bytes(), settings)
                got[p.name] = "DUPLICATE" if img.sha256 in seen else "ACCEPT"
                seen.add(img.sha256)
            except IntakeError:
                got[p.name] = "REJECT"
    wrong = sorted(f for f in want if got.get(f) != want[f])
    check("intake", not wrong, f"{len(want) - len(wrong)}/{len(want)} files as in manifest.csv" + (f"; wrong: {', '.join(wrong)}" if wrong else ""))


def eval_placement() -> None:
    out = subprocess.run([sys.executable, str(ROOT / "scripts" / "evaluate_po_reading.py")], capture_output=True, text=True, cwd=ROOT)
    line = next((l for l in out.stdout.splitlines() if l.startswith("PLACEMENT")), out.stdout[-300:] + out.stderr[-300:])
    check("placement", out.returncode == 0, line)


def eval_matching_and_orders() -> None:
    from test_match import _rows, _key, DATA as D  # noqa: F401
    from test_po_matching_api import _store

    eng = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(eng)
    with Session(eng) as db:
        import_batch(db, [("sales_orders.csv", (DATA / "sales_data" / "sales_orders.csv").read_bytes())])
        gts = [json.loads(p.read_text(encoding="utf-8")) for p in sorted((DATA / "ground_truth").glob("*.json"))]
        gts.sort(key=lambda g: "resend" in g["file"])
        docs = {Path(g["file"]).name: _store(db, g, n) for n, g in enumerate(gts)}
        match_all(db)

        got = {(e.po_id, e.code, str(e.row or ""), e.field) for e in db.query(PoException)}
        want = {(r["po_id"], r["exception_type"], r["po_line"], r["field"]) for r in rows("expected/expected_exceptions.csv")}
        tp = len(got & want)
        check("matching", got == want, f"recall {tp}/{len(want)} = {tp / len(want):.0%}, precision {tp}/{len(got)} = {tp / len(got):.0%}"
              + (f"; missed {sorted(want - got)[:3]}; extra {sorted(got - want)[:3]}" if got != want else ""))

        for r in rows("expected/expected_exceptions.csv"):
            if not r["expected_resolution"]:
                continue
            e = next(x for x in db.query(PoException).filter_by(document_id=docs[r["file"]].id, code=r["exception_type"]).all()
                     if str(x.row or "") == r["po_line"] and x.field == r["field"])
            decide(db, e, reviewer=REVIEWER, action=r["expected_resolution"], value=r["resolved_value"] or None, comment="answer key",
                   reviewers=[REVIEWER])
        view = load_view(db)
        want_rows = {(r["set"], r["quote_id"], r["so_line"]): r for r in rows("expected/expected_orders.csv")}
        bad, seen = [], 0
        for file, doc in docs.items():
            st = po_review(db, doc, view)
            if st.blocked:
                continue
            setname = json.loads((DATA / "ground_truth" / (Path(file).stem + ".json")).read_text(encoding="utf-8"))["set"]
            for row in st.rows:
                r = want_rows.get((setname, st.quote_id, str(row.so_line)))
                seen += 1
                gotr = (row.qty, row.price, row.date, row.terms, "+".join(f"{st.po_id}#{n}" for n in row.source_po_lines), row.status)
                if r is None or gotr != (int(r["order_qty"]), float(r["order_price"]), r["order_date"], r["terms"], r["source_po_lines"], r["line_status"]):
                    bad.append((file, row.so_line, gotr))
        check("orders", not bad and seen == len(want_rows), f"{seen - len(bad)}/{len(want_rows)} approved order lines as in expected_orders.csv"
              + (f"; wrong: {bad[:3]}" if bad else ""))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--ocr", action="store_true")
    args = ap.parse_args()
    if not DATA.exists():
        print("synthetic_data/poc2_po_matching not found (python synthetic_data/generate_poc2.py)")
        return 2
    eval_intake(get_settings())
    eval_placement()
    eval_matching_and_orders()
    if args.ocr:
        print("\n--- reading with PaddleOCR ---", flush=True)
        subprocess.run([sys.executable, str(ROOT / "scripts" / "evaluate_po_reading.py"), "--ocr"], cwd=ROOT)
    failed = [n for n, ok, _ in results if not ok]
    print("\n" + ("ALL TARGETS MET" if not failed else f"MISSED: {', '.join(failed)}"))
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
