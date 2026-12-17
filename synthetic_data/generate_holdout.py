#!/usr/bin/env python3
"""
One held-out routing sheet in handwriting the 14 test sheets do not use.

The extraction code was tuned while looking at the 14 sheets from generate.py, so scoring
it on those alone overstates how well it reads new writers. This sheet uses different
fonts, inks, slants and wobble, different values (new job, new dates, a 3-digit quantity,
hours written as "1:30" and "3.25") and a slightly worse scan.

    python generate_holdout.py      # writes ./poc1_billing_reconciliation/holdout/

Score it from backend/:  python scripts/evaluate_routing.py --ocr --data ../synthetic_data/poc1_billing_reconciliation/holdout
"""
from __future__ import annotations

import json
import random
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import generate as g  # noqa: E402

OUT = HERE / "poc1_billing_reconciliation" / "holdout"

g.FONT_CANDIDATES.update({
    "gabriola": ["Gabriola.ttf"],
    "script_bold": ["segoescb.ttf", "segoesc.ttf"],
    "comic_italic": ["comici.ttf", "comic.ttf"],
    "print_bold": ["segoeprb.ttf", "segoepr.ttf"],
})

# draw_routing() looks writers up in g.HANDS by letter: A also writes the header job number,
# start date, completion date and total hours.
g.HANDS = {
    "A": g.Hand("A", "Gabriola calligraphic style, blue-black fountain pen", "gabriola", (30, 35, 90), 56, -7, 3.5, 0, 1.5),
    "B": g.Hand("B", "Segoe Script bold style, red ballpoint, strong right lean", "script_bold", (165, 30, 35), 36, -12, 3.5, 0),
    "C": g.Hand("C", "Comic italic style, purple felt-tip, upright and cramped", "comic_italic", (95, 40, 120), 38, 4, 4.0, 0, -1.0),
    "D": g.Hand("D", "Segoe Print bold style, black marker, left lean", "print_bold", (20, 20, 20), 34, 7, 3.0, 0),
}

R = g.Row
JOB = g.Job(
    "48240", "C101", "PNL-3388", "B", "Lav vanity panel, onyx veneer", 36, "Q-19840", "12/14", "12/23", [
        R(10, "12/14", "JS", 2.5, 36, 0, hand="A"),
        R(20, "12/14", "CV", 1.5, 36, 0, hand="B", w_hours="1:30"),
        R(30, "12/15", "DK", 7.25, 35, 1, hand="C", w_hours="7.25"),
        R(50, "12/16", "TP", 3.25, 35, 0, hand="D", w_hours="3.25"),
        R(60, "12/17", "MA", 4.0, 34, 1, hand="B"),
        R(80, "12/18", "RM", 6.5, 34, 0, hand="C"),
        R(90, "12/19", "LB", 0.75, 34, 0, hand="A", insp="LB", w_hours=".75"),
    ],
    "Held-out sheet: four handwriting styles not used in the 14 test sheets; no planted traps.",
    supervisor=("T. Pham", "D"),
)


def main() -> None:
    rng = random.Random(4824001)
    sh = g.draw_routing(JOB, rng)
    scan = dict(angle=0.55, blur=0.75, noise=0.07, speckle=500, tint=(247, 244, 234))
    img, fields = sh.finish(**scan)
    (OUT / "routing_sheets").mkdir(parents=True, exist_ok=True)
    (OUT / "ground_truth").mkdir(parents=True, exist_ok=True)
    fname = f"routing_{JOB.job}.jpg"
    g.save_img(img, OUT / "routing_sheets" / fname)
    rows = g.sheet_rows(JOB)
    gt = {
        "file": f"routing_sheets/{fname}",
        "document_type": "routing_sheet",
        "image_size": list(img.size),
        "job_no_on_sheet": JOB.job,
        "customer_id": JOB.cust,
        "scenario": JOB.scenario,
        "scan_effects": scan,
        "writers_on_page": {w: g.HANDS[w].label for w in sorted({f["writer"] for f in fields if "writer" in f})},
        "rows": [{
            "row": i, "op_seq": r.op, "date": g.md_to_iso(r.date), "operator": r.oper, "hours": r.hours,
            "hours_written_as": r.w_hours or g.fmt_h(r.hours), "qty_good": r.good, "qty_scrap": r.scrap,
            "writer": r.hand,
        } for i, r in enumerate(rows, 1)],
        "fields": fields,
    }
    (OUT / "ground_truth" / f"routing_{JOB.job}.json").write_text(json.dumps(gt, indent=1), encoding="utf-8")
    n_hw = sum(f["source"] == "handwritten" for f in fields)
    print(f"wrote {OUT / 'routing_sheets' / fname} ({n_hw} handwritten values, {len(gt['writers_on_page'])} writers)")


if __name__ == "__main__":
    main()
