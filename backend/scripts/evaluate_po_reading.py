"""Score purchase order reading against synthetic_data/poc2_po_matching ground truth.

    python scripts/evaluate_po_reading.py                 # layout only: ground-truth text stands in for OCR
    python scripts/evaluate_po_reading.py --ocr           # full run with PaddleOCR (GPU in the worker image)
    python scripts/evaluate_po_reading.py --ocr --only PO-9115 PO-9118 -v

Placement: is each ground-truth value inside the cell extraction gave that field (and row)?
Values (--ocr): does the cell text match what was written (`written_as`), and does the parsed value mean what
was intended (`value`)? Flags: are risky values (look-alikes, crossed out, ditto) sent to review?
Run from backend/. Exits non-zero if placement is below the target (95%).
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path
from types import SimpleNamespace

import cv2
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.config import get_settings  # noqa: E402
from app.ocr.preprocess import load_image, preprocess  # noqa: E402
from app.po.form import PO_FORM  # noqa: E402
from app.po.record import build_po_record  # noqa: E402
from app.routing.extract import OcrLineIn, extract_form  # noqa: E402

DATA = Path(__file__).resolve().parents[2] / "synthetic_data" / "poc2_po_matching"
GT_FIELD = {"approver_note": "notes", "qty_struck": "qty"}
PLACEMENT_TARGET = 0.95


def _inside(pt, poly) -> bool:
    return cv2.pointPolygonTest(np.array(poly, np.float32), (float(pt[0]), float(pt[1])), False) >= 0


def _norm(s) -> str:
    return "".join(str(s).split()).upper()


def gt_lines(gt: dict, prep) -> list[OcrLineIn]:
    lines = []
    for i, f in enumerate(gt["fields"]):
        pin = cv2.transform(np.array(f["polygon"], np.float32).reshape(-1, 1, 2), prep.forward).reshape(-1, 2)
        lines.append(OcrLineIn(i, str(f["written_as"]), 0.99, pin, None))
    far = np.array([[0, 0], [1, 0], [1, 1], [0, 1]], np.float32)
    for k, t in enumerate(("PURCHASE ORDER", "UNIT PRICE", "AUTHORISED SIGNATURE")):
        lines.append(OcrLineIn(1000 + k, t, 0.99, far, None))
    return lines


_pipeline = None


def ocr_run(data: bytes | None, settings):
    global _pipeline
    if _pipeline is None:
        from app.ocr import OcrPipeline
        from app.ocr.engine import PaddleEngine

        engine = PaddleEngine(settings)
        t0 = time.perf_counter()
        engine.warmup()
        print(f"MODELS READY in {time.perf_counter() - t0:.1f}s (worker startup)", flush=True)
        _pipeline = OcrPipeline(engine, settings)
    return _pipeline.run(data, "purchase_order") if data is not None else None


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--ocr", action="store_true")
    ap.add_argument("--only", nargs="*", help="PO ids to run, e.g. PO-9115")
    ap.add_argument("--set", choices=["baseline", "full", "holdout"], nargs="*")
    ap.add_argument("-v", "--verbose", action="store_true")
    args = ap.parse_args()
    s = get_settings()
    if args.ocr:
        ocr_run(None, s)

    placed = total = value_ok = value_total = meaning_ok = flag_hit = flag_total = 0
    misses, secs = [], []
    per_field: dict[str, Counter] = defaultdict(Counter)
    per_writer: dict[str, Counter] = defaultdict(Counter)
    for gt_path in sorted((DATA / "ground_truth").glob("*.json")):
        gt = json.loads(gt_path.read_text(encoding="utf-8"))
        name = gt_path.stem
        if (args.only and gt["po_id"] not in args.only and name not in args.only) or (args.set and gt["set"] not in args.set):
            continue
        data = (DATA / gt["file"]).read_bytes()
        if args.ocr:
            t0 = time.perf_counter()
            res = ocr_run(data, s).routing
            secs.append(time.perf_counter() - t0)
        else:
            prep = preprocess(load_image(data, s.max_image_pixels), s.ocr_max_side)
            res = extract_form(prep, gt_lines(gt, prep), None, s.ocr_min_confidence, PO_FORM, known=True)
        if res is None:
            misses.append(f"{name}: whole PO")
            total += len(gt["fields"])
            continue
        cells = [SimpleNamespace(id=None, field=c.field, row=c.row, text=c.text, confidence=c.confidence, needs_review=c.needs_review,
                                 blank=c.blank, flags=c.flags, ocr_text=c.ocr_text, polygon=c.polygon) for c in res.cells]
        rec = build_po_record(SimpleNamespace(id="x", filename=name), cells)
        styles = gt.get("writers_on_page", {})
        doc_placed = 0
        for f in gt["fields"]:
            fld = GT_FIELD.get(f["field"], f["field"])
            centre = np.array(f["polygon"]).mean(axis=0)
            cell = next((c for c in cells if c.field == fld and c.row == f.get("row") and _inside(centre, c.polygon)), None)
            total += 1
            per_field[fld]["total"] += 1
            if cell is None:
                hit = [c for c in cells if _inside(centre, c.polygon)]
                misses.append(f"{name}: {f['field']} row {f.get('row')} '{f['written_as']}' -> "
                              f"{(hit[0].field + ' row ' + str(hit[0].row)) if hit else 'no cell'}")
                continue
            placed += 1
            doc_placed += 1
            per_field[fld]["placed"] += 1
            if args.ocr and f.get("source") in ("handwritten", "typed") and not f["field"].endswith("_struck") and fld != "notes":
                value_total += 1
                style = styles.get(f.get("writer"), f.get("writer") or "?").split(",")[0]
                per_writer[style]["total"] += 1
                exact = _norm(f["written_as"]) in _norm(cell.text)
                parsed = (rec["header"].get(fld) if f.get("row") is None else
                          next((ln[fld] for ln in rec["lines"] if ln["row"] == f["row"]), {})) or {}
                meant = parsed.get("value") == f["value"] or (isinstance(f["value"], (int, float)) and parsed.get("value") is not None
                                                              and abs(float(parsed["value"]) - float(f["value"])) < 1e-6)
                if exact:
                    value_ok += 1
                    per_field[fld]["read"] += 1
                    per_writer[style]["read"] += 1
                if exact or meant:
                    meaning_ok += 1
                if not meant and args.verbose:
                    print(f"  {name} {fld} row {f.get('row')}: wrote '{f['written_as']}' read '{cell.text}' meant {f['value']!r} got {parsed.get('value')!r}")
            if f.get("flags"):
                flag_total += 1
                if cell.needs_review:
                    flag_hit += 1
                elif args.verbose:
                    print(f"  {name} {fld} row {f.get('row')}: flags {f['flags']} but not sent to review ({cell.flags})")
        took = f"  {secs[-1]:.1f}s" if args.ocr else ""
        print(f"{name}: placed {doc_placed}/{len(gt['fields'])}{took}  rows={res.table_rows} lines={len(rec['lines'])}/{len(gt['lines'])} "
              f"warnings={res.warnings or '-'}")
    print()
    for m in misses[:40]:
        print("  MISS", m)
    print("\nper field (placed/total" + (", read" if args.ocr else "") + "):")
    for n, c in sorted(per_field.items()):
        print(f"  {n:16s} {c['placed']}/{c['total']}" + (f", read {c['read']}" if args.ocr else ""))
    rate = placed / total if total else 0
    print(f"\nPLACEMENT {placed}/{total} = {rate:.1%} (target {PLACEMENT_TARGET:.0%})")
    if flag_total:
        print(f"FLAGGED FOR REVIEW {flag_hit}/{flag_total}")
    if secs:
        print(f"TIME PER DOCUMENT avg {sum(secs) / len(secs):.1f}s, min {min(secs):.1f}s, max {max(secs):.1f}s")
    if value_total:
        print("\nper typeface or handwriting style (read exactly / values):")
        for st, c in sorted(per_writer.items()):
            print(f"  {st:42s} {c['read']}/{c['total']} = {c['read'] / c['total']:.1%}")
        print(f"FILLED-IN VALUES READ {value_ok}/{value_total} = {value_ok / value_total:.1%}")
        print(f"FILLED-IN VALUES CORRECT (meaning) {meaning_ok}/{value_total} = {meaning_ok / value_total:.1%}")
    return 0 if rate >= PLACEMENT_TARGET else 1


if __name__ == "__main__":
    raise SystemExit(main())
