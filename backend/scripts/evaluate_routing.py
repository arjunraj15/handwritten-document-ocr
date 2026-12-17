"""Score routing-sheet extraction against synthetic_data ground truth.

    python scripts/evaluate_routing.py                 # layout only: ground-truth text stands in for OCR
    python scripts/evaluate_routing.py --ocr           # full run with PaddleOCR (slow on CPU)
    python scripts/evaluate_routing.py --ocr --only 48213 48220
    python scripts/evaluate_routing.py --vlm           # VLM workflow (local Ollama + Qwen3-VL)

Placement: is each ground-truth value inside the cell extraction gave that field (and row)?
Values (--ocr only): does the cell text match what was written (`written_as`)?
Flags: are struck-through / smudged / faint / ambiguous values sent to review?
Run from backend/. Exits non-zero if placement is below the Phase 1 target (95%).
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path

import cv2
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.config import get_settings  # noqa: E402
from app.ocr.preprocess import load_image, preprocess  # noqa: E402
from app.routing.extract import OcrLineIn, extract_routing_sheet  # noqa: E402

DATA = Path(__file__).resolve().parents[2] / "synthetic_data" / "poc1_billing_reconciliation"
GT_FIELD = {"op_description": "operation", "note": "notes", "hours_struck": "hours"}
PLACEMENT_TARGET = 0.95


def _inside(pt, poly) -> bool:
    return cv2.pointPolygonTest(np.array(poly, np.float32), (float(pt[0]), float(pt[1])), False) >= 0


def _norm(s) -> str:
    return "".join(str(s).split()).upper()


def _same_value(want, text: str) -> bool:
    """Does the reading mean the intended value? ('12O' written, 120 meant, '120' read.)"""
    text = (text or "").strip()
    if isinstance(want, (int, float)) and not isinstance(want, bool):
        try:
            return abs(float(text) - float(want)) < 1e-6
        except ValueError:
            return False
    if isinstance(want, str) and len(want) == 10 and want[4] == "-" and "/" in text:  # 2026-12-09 vs 12/9
        try:
            m, d = (int(x) for x in text.split("/")[:2])
            return (m, d) == (int(want[5:7]), int(want[8:10]))
        except ValueError:
            return False
    return False


def gt_lines(gt: dict, prep) -> list[OcrLineIn]:
    """Ground-truth values as if OCR had read them perfectly, plus the printed form markers."""
    lines = []
    for i, f in enumerate(gt["fields"]):
        poly = np.array(f["polygon"], np.float32)
        pin = cv2.transform(poly.reshape(-1, 1, 2), prep.forward).reshape(-1, 2)
        lines.append(OcrLineIn(i, str(f["written_as"]), 0.99, pin, None))
    far = np.array([[0, 0], [1, 0], [1, 1], [0, 1]], np.float32)
    for k, t in enumerate(("SHOP ROUTING / JOB TRAVELER", "QTY SCRAP", "WORK CTR")):
        lines.append(OcrLineIn(1000 + k, t, 0.99, far, None))
    return lines


_pipeline = None


_model = None


def vlm_run(data: bytes | None, settings):
    global _pipeline
    if _pipeline is None:
        from app.vlm import build_vlm_pipeline

        _pipeline = build_vlm_pipeline(settings)
        ok, why = _pipeline.client.available(model=_model)
        if not ok:
            raise SystemExit(f"VLM not available: {why}")
        t0 = time.perf_counter()
        _pipeline.client.warmup(_model)
        print(f"MODELS READY in {time.perf_counter() - t0:.1f}s (VLM loaded into Ollama)", flush=True)
    return _pipeline.run(data, _model) if data is not None else None


def ocr_lines(data: bytes, settings):
    global _pipeline
    if _pipeline is None:  # load the models once
        from app.ocr import OcrPipeline
        from app.ocr.engine import PaddleEngine

        engine = PaddleEngine(settings)
        t0 = time.perf_counter()
        engine.warmup()  # as the worker does at startup, so it is not counted per document
        print(f"MODELS READY in {time.perf_counter() - t0:.1f}s (worker startup)", flush=True)
        _pipeline = OcrPipeline(engine, settings)
    return _pipeline.run(data) if data is not None else None


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--ocr", action="store_true", help="run PaddleOCR instead of ground-truth text")
    ap.add_argument("--vlm", action="store_true", help="run the VLM workflow instead of ground-truth text")
    ap.add_argument("--model", help="VLM model name (default: VLM_MODEL setting)")
    ap.add_argument("--only", nargs="*", help="job numbers to run")
    ap.add_argument("--verbose", "-v", action="store_true")
    ap.add_argument("--data", type=Path, help="folder with routing_sheets/ and ground_truth/ (default: the 14 test sheets)")
    args = ap.parse_args()
    global DATA
    if args.data:
        DATA = args.data.resolve()
    settings = get_settings()
    reading = args.ocr or args.vlm  # a real engine reads the values (not ground truth)
    if args.vlm:
        global _model
        _model = args.model or settings.vlm_model
        print(f"VLM model: {_model}", flush=True)
        vlm_run(None, settings)
    elif args.ocr:
        ocr_lines(None, settings)  # load models now so startup is not timed as a document

    placed = total = 0
    value_ok = value_total = meaning_ok = 0
    flag_hit = flag_total = 0
    misses: list[str] = []
    secs: list[float] = []
    per_field: dict[str, Counter] = defaultdict(Counter)
    per_writer: dict[str, Counter] = defaultdict(Counter)  # handwriting style -> total / read

    for gt_path in sorted((DATA / "ground_truth").glob("routing_*.json")):
        gt = json.loads(gt_path.read_text(encoding="utf-8"))
        styles = gt.get("writers_on_page", {})
        job = gt_path.stem.split("_")[1]
        if args.only and job not in args.only:
            continue
        data = (DATA / gt["file"]).read_bytes()

        if reading:
            t0 = time.perf_counter()
            res = (vlm_run if args.vlm else ocr_lines)(data, settings).routing
            secs.append(time.perf_counter() - t0)
        else:
            prep = preprocess(load_image(data, settings.max_image_pixels), settings.ocr_max_side)
            res = extract_routing_sheet(prep, gt_lines(gt, prep), None, settings.ocr_min_confidence)
        if res is None:
            print(f"{job}: not recognised as a routing sheet")
            misses.append(f"{job}: whole sheet")
            total += len(gt["fields"])
            continue

        doc_placed = 0
        for f in gt["fields"]:
            name = GT_FIELD.get(f["field"], f["field"])
            centre = np.array(f["polygon"]).mean(axis=0)
            want_row = f.get("row")
            cell = next(
                (c for c in res.cells if c.field == name and c.row == want_row and _inside(centre, c.polygon)),
                None,
            )
            total += 1
            per_field[name]["total"] += 1
            if cell is None:
                hit = [c for c in res.cells if _inside(centre, c.polygon)]
                got = f"{hit[0].field} row {hit[0].row}" if hit else "no cell"
                misses.append(f"{job}: {f['field']} row {want_row} '{f['written_as']}' -> {got}")
                continue
            placed += 1
            doc_placed += 1
            per_field[name]["placed"] += 1

            if reading and f.get("source") in ("handwritten", "stamp") and f["field"] != "hours_struck":
                value_total += 1
                style = ("Inspection stamp" if f.get("source") == "stamp"
                         else styles.get(f.get("writer"), f.get("writer") or "?").split(",")[0])
                per_writer[style]["total"] += 1
                exact = _norm(f["written_as"]) in _norm(cell.text)
                if exact:
                    value_ok += 1
                    per_field[name]["read"] += 1
                    per_writer[style]["read"] += 1
                if exact or _same_value(f.get("value"), cell.text):
                    meaning_ok += 1
                if not exact and args.verbose:
                    print(f"  {job} {name} row {want_row}: wrote '{f['written_as']}' read '{cell.text}'"
                          f" (meant {f.get('value')!r}; review={cell.needs_review} {cell.flags})")

            if f.get("flags") and f["field"] != "hours_struck":  # risky value must be sent to review
                flag_total += 1
                if cell.needs_review:
                    flag_hit += 1
                elif args.verbose:
                    print(f"  {job} {name} row {want_row}: flags {f['flags']} but not sent to review ({cell.flags})")

        took = f"  {secs[-1]:.1f}s" if reading else ""
        print(f"{job}: placed {doc_placed}/{len(gt['fields'])}{took}  rows={res.table_rows} "
              f"rot={res.rotation_deg} warnings={res.warnings or '-'}")

    print()
    for m in misses[:40]:
        print("  MISS", m)
    print("\nper field (placed/total" + (", read" if reading else "") + "):")
    for name, c in sorted(per_field.items()):
        extra = f", read {c['read']}" if reading else ""
        print(f"  {name:22s} {c['placed']}/{c['total']}{extra}")
    rate = placed / total if total else 0
    print(f"\nPLACEMENT {placed}/{total} = {rate:.1%} (target {PLACEMENT_TARGET:.0%})")
    if flag_total:
        print(f"FLAGGED FOR REVIEW {flag_hit}/{flag_total}")
    if secs:
        print(f"TIME PER DOCUMENT avg {sum(secs) / len(secs):.1f}s, min {min(secs):.1f}s, max {max(secs):.1f}s")
    if value_total:
        print("\nper handwriting style (read exactly / values):")
        for style, c in sorted(per_writer.items()):
            print(f"  {style:30s} {c['read']}/{c['total']} = {c['read'] / c['total']:.1%}")
        print(f"HANDWRITTEN VALUES READ {value_ok}/{value_total} = {value_ok / value_total:.1%}")
        print(f"HANDWRITTEN VALUES CORRECT (meaning) {meaning_ok}/{value_total} = {meaning_ok / value_total:.1%}")
    return 0 if rate >= PLACEMENT_TARGET else 1


if __name__ == "__main__":
    raise SystemExit(main())
