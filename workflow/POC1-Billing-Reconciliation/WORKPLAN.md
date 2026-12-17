# POC 1 Workplan: Routing Sheet vs Job Data Billing Reconciliation

**Goal:** scan handwritten routing sheets (job travelers, form QA-RT-07), pull out the handwritten time and quantity data, compare it with the job data CSV, and produce an **exception report** that a named reviewer works through before hours are billed.

**What "done" means:** running the 14 synthetic routing sheets through the system gives the same exceptions as `synthetic_data/poc1_billing_reconciliation/expected/expected_exceptions.csv` (20 rows) and the same billing lines as `expected_billing.csv`. Every value links back to its spot on the scanned image, and no low-confidence value is accepted without a person approving it.

---

## 1. Where we are today

| Area | Status |
|---|---|
| Docker stack (Postgres, FastAPI, worker, React) | Done |
| Image upload + async OCR queue | Done |
| OCR pipeline (deskew, PaddleOCR on GPU, reading order, writer clustering, `needs_review` flag) | Done |
| Synthetic data: 14 sheets, job data CSVs, ground truth, answer keys, intake edge cases | Done |
| UI mockups (Dashboard, Inbox sync, Document viewer, Review queue, Audit & metrics) | Done (`pages/*.svg`) |
| Table/field extraction from the sheet (Phase 1), plus a switchable local VLM (Qwen3-VL-4B) | Done: 100% placement; handwritten values 100% correct by meaning on the 14 sheets and a held-out sheet |
| Parse and normalise fields (Phase 2) | Done: hours/qty/date parsing, field-format checks, per-sheet JSON/CSV record, job no. / initials / year checked against the job data |
| Job data CSV import (Phase 3) | Done: read-only snapshots, validation report, job lookup, POC 1 → Job data page |
| Matching rules + exception report (Phase 4) | Done: 20/20 expected exceptions from ground truth, 0 extra; with real OCR 18/20 (misses: the `12O`/`l.7` look-alikes) and 0 false errors. Exceptions per sheet in POC 1 → Documents; report CSV |
| Review / approval workflow, audit trail (Phase 5) | Done: review queue with named decisions (accept sheet / accept job data / correct / hold / reopen, comment required, append-only history), sheet approval, billing summary matching `expected_billing.csv` after review, CSV + Excel exports. Reviewers are a configured name list (SSO to decide in Phase 0) |
| Evaluation harness (score against answer keys) | Done: `evaluate_poc1.py` (intake, placement, exceptions, billing; `--ocr` adds field accuracy per column and handwriting style) |

| Intake, dashboard, audit & metrics, evaluation (Phase 6) | Done: watched-folder sync matches `manifest.csv` (18/18), Dashboard / Inbox sync / Audit & metrics pages, `backend/scripts/evaluate_poc1.py` (all answer keys, CI-ready) |

Next: Phase 7 (pilot on 20–50 real anonymised routing sheets with a real job data CSV). Phase 0 (rules sign-off with the client) is still open and should happen before or alongside it. Phase 0 (rules sign-off with the client) is still open; the assumptions in use are listed in `CLAUDE.md`.

---

## 2. End-to-end flow

```
Shared folder / upload
   → Intake (validate, dedupe by sha256)
   → OCR (existing pipeline)
   → Form layout: find the table grid, map OCR text into cells   (Phase 1)
   → Parse + normalise each field (hours, qty, date, operator)    (Phase 2)
   → Load job data CSV snapshot                                  (Phase 3)
   → Match sheet rows to job + op + time scans, run rules        (Phase 4)
   → Exception report + review queue (human approves/corrects)    (Phase 5)
   → Approved hours × rate → billing summary (READY/REVIEW/HOLD)  (Phase 5)
   → Export (CSV/Excel), audit log, metrics                       (Phase 6)
```

The job data is **read-only**. Nothing is written back in this POC.

---

## 3. Phases

Estimates are for one developer. Total about **5 to 6 weeks**.

### Phase 0: Agree the rules (2 days)

Settle these with the business before building the rules, and update the answer key if anything changes:

- Hours format: convert `2:15` → 2.25 h, `45 min` → 0.75 h before comparing.
- Tolerance for `HOURS_MISMATCH` (exact? ±0.1 h?) and `QTY_MISMATCH` (good + scrap vs scan good + scrap?).
- Plausibility: more than 12 h per op per day, or more than 3× / less than 0.25× `est_hours`.
- Duplicate vs multi-day split: same op + date + operator + hours + qty = duplicate; same op on different dates = split (info only).
- Date year: sheets write `12/9` or `12-10` with no year. Take the year from the job's `date_opened`.
- Confidence threshold below which a value must be reviewed.
- Who can approve, and whether a corrected value needs a second person.

**Deliverable:** a signed-off rules sheet (one page) and exception code list (section 4).

### Phase 1: Read the form as a table (6 to 7 days)

Turn OCR lines into cells of the routing sheet.

1. **Find the grid.** Detect the table's horizontal and vertical lines with OpenCV (morphological open with long thin kernels), then build the cell grid. Fall back to a fixed template of form QA-RT-07 Rev C aligned on the printed anchors (`JOB NO.`, `OP`, `HOURS`, ...) if line detection fails.
2. **Find the columns by header text**, not by fixed x positions: OP, DESCRIPTION, WORK CTR, DATE, OPERATOR, HOURS, QTY GOOD, QTY SCRAP, INSP., NOTES.
3. **Header block:** job no., part no., rev, qty ordered, date started; footer: supervisor sign-off, date completed, total hours.
4. **Put each OCR box into a cell** by its centre point (map polygons through the existing preprocess transform). Merge boxes that share a cell.
5. **Re-read each cell on its own.** Crop each handwritten cell and run recognition again on the crop. Small crops read digits better than a full page. Keep both results and their confidence.
6. **Mark cell states:** filled, blank, crossed out (strike-through line found over ink), faint (low ink contrast), smudged.
7. Keep the existing writer clustering and store `writer_id` per cell.

**Output:** a new table `sheet_cells` (document, row, column, raw text, confidence, polygon, flags, writer_id).

**Exit check:** for the 14 sheets, at least 95% of ground-truth fields end up in the right cell (match by polygon overlap with `ground_truth/*.json`).

**Risk:** PaddleOCR is trained mostly on printed text. If cell-level accuracy on handwritten digits is below about 90%, add a local handwriting model (for example TrOCR-handwritten, or a small digit classifier) for the numeric columns only. It must still run locally.

### Phase 2: Parse and normalise fields (4 days)

One parser per column, each returning `value`, `confidence`, `flags`:

| Field | Handles | Flags it can raise |
|---|---|---|
| Hours | `2.0`, `2:15`, `45 min`, `l.7` (→1.7), `S.5` (→5.5) | `UNIT_NORMALIZED`, `AMBIGUOUS_CHARACTER` |
| Qty good / scrap | `120`, `12O` (→120) | `AMBIGUOUS_CHARACTER` |
| Date | `12/9`, `12-10`, year from the job | `AMBIGUOUS_CHARACTER` |
| Operator | Initials checked against `operators.csv` | unknown operator |
| Job no. | 5 digits, checked against `jobs.csv`; suggest a near match (48210 → 48201) | `JOB_REF_UNCLEAR`, `JOB_NOT_FOUND` |
| Op seq | Pre-printed or handwritten (rework line) | |

Rule: any character swap (O→0, l→1, S→5) **lowers confidence and raises an exception**. It is never silently accepted.

**Output:** table `sheet_rows` (one row per operation line, normalised values, link to each source cell).

**Exit check:** unit tests for every format in the 14 sheets; parsed values match `ground_truth` values.

### Phase 3: Load the job data CSVs (2 days)

1. Import `jobs`, `job_operations`, `time_scans`, `operators`, `customers`, `rate_card` into read-only snapshot tables, tagged with an `import_batch_id` and import time.
2. Validate on import: required columns, types, duplicate keys. Report bad rows; don't stop the import.
3. API: `POST /api/v1/job-data/import` (upload CSVs), `GET /api/v1/job-data/batches`.

Every reconciliation result records which import batch it was compared against, so results can be reproduced later.

### Phase 4: Matching and rules engine (6 days)

1. **Match the sheet to a job** by job no. If not found, raise `JOB_NOT_FOUND` and show near matches; do not reconcile the rows.
2. **Match each sheet row** to `job_operations` by `job_no + op_seq`. A handwritten op with no op in the job data → `MISSING_IN_JOB_DATA`.
3. **Sum time scans per job + op** (an op can have 0, 1 or 2 scans) and compare with the sheet total for that op.
4. Run the rules. Each rule is a small, separately tested function:

| Code | Rule | Severity |
|---|---|---|
| `HOURS_MISMATCH` | Sheet hours ≠ scan hours (outside tolerance) | ERROR |
| `QTY_MISMATCH` | Sheet qty ≠ scan qty | ERROR |
| `IMPLAUSIBLE_HOURS` | > 12 h/day, or outside 0.25×–3× `est_hours` | ERROR |
| `DUPLICATE_ENTRY` | Same op, date, operator, hours, qty on two rows | ERROR |
| `MULTI_DAY_SPLIT` | Same op on different dates | INFO |
| `MISSED_SCAN` | Hours on sheet, no scan in the job data | WARN |
| `MISSING_ON_ROUTING` | Scan exists, sheet row empty | WARN |
| `MISSING_IN_JOB_DATA` | Op on sheet that the job data does not have (e.g. rework) | ERROR |
| `MISSING_VALUE` | Blank cell that should be filled | ERROR |
| `JOB_NOT_FOUND` / `JOB_REF_UNCLEAR` | Job no. unknown / hard to read | ERROR / WARN |
| `UNIT_NORMALIZED` | Hours converted from h:mm or minutes | INFO |
| `AMBIGUOUS_CHARACTER`, `LOW_CONTRAST_INK`, `CORRECTION_ON_SHEET` | OCR uncertainty | WARN |
| `UNCERTAIN_READING` | Any other value the reader was unsure of, or could not read as a number/date (added in the build so nothing doubtful passes unseen) | WARN |

5. Jobs in the job data with no sheet in the batch (48188, 48195) must **not** raise exceptions.

**Output:** table `exceptions` (code, severity, job, op, field, sheet value, job data value, source cell link, status).

**Exit check:** an automated test runs all 14 sheets (using ground-truth values, so it does not depend on OCR) and matches `expected_exceptions.csv` exactly.

### Phase 5: Exception report, review and billing (7 days)

Build the screens already mocked up in `pages/`:

1. **Review queue:** exceptions sorted by severity and customer priority (C100 first). Filters by job, code, status.
2. **Document viewer:** scanned image with the cell highlighted next to the sheet value and job data value. Reviewer can **accept sheet value**, **accept job data value**, **enter a corrected value**, or **put on hold**, with a required comment.
3. **Named approval:** every decision stores user, time, old value, new value, reason. No value moves to billing without an approval.
4. **Billing summary** per job + op: sheet hours, job data hours, approved hours, rate (`rate_card.csv`), amount, status `READY` / `REVIEW` / `HOLD`. Must match `expected_billing.csv`.
5. **Export:** exception report and billing summary as CSV and Excel.

Auth: Microsoft SSO is in the mockups. For the POC, a simple user list is enough unless the client needs SSO for the demo. Decide in Phase 0.

### Phase 6: Intake, audit, metrics and evaluation (4 days)

1. **Inbox sync:** "Fetch new documents" reads the shared folder, skips duplicates by sha256, rejects empty / truncated / non-image files, accepts TIFF. Check against `manifest.csv` `expected_intake`.
2. **Audit & metrics screen:** documents processed, exceptions by type, average review time, % of values auto-matched, hours saved vs manual baseline.
3. **Evaluation script** (`scripts/evaluate_poc1.py`), run in CI:
   - Field accuracy vs `ground_truth` (per column, per writer style)
   - Confidence flagging: share of risky fields correctly marked `needs_review` (target 100%)
   - Exception recall and precision vs `expected_exceptions.csv`
   - Billing match vs `expected_billing.csv`

### Phase 7: Pilot on real sheets and handover (1 week, with the client)

1. Run 20–50 real (anonymised) routing sheets with a real job data CSV.
2. Tune thresholds, add any new handwriting patterns to the parsers.
3. Demo, results report, and go / no-go for Phase 2.

---

## 4. Success criteria

| Measure | Target |
|---|---|
| Exception recall on synthetic set | 100% (all 20 expected exceptions found) |
| False exceptions on clean sheets (48180, 48203, 48235) | 0 (except `MULTI_DAY_SPLIT` info on 48235) |
| Uncertain values flagged for review | 100%. None silently accepted. |
| Handwritten numeric field accuracy (hours, qty) | ≥ 90% on synthetic, measured on real sheets in Phase 7 |
| Billing summary | Matches `expected_billing.csv` after review decisions |
| Reviewer time per sheet | Under 3 minutes (from the dashboard mockup) |
| Data stays in tenant systems | All OCR and processing local; no external AI service calls |

---

## 5. Timeline

| Week | Work |
|---|---|
| 1 | Phase 0 (rules sign-off), start Phase 1 (grid + cells) |
| 2 | Finish Phase 1, Phase 2 (parsers) |
| 3 | Phase 3 (CSV import), Phase 4 (rules engine) |
| 4 | Phase 5 (review queue, viewer, approvals) |
| 5 | Finish Phase 5 (billing, export), Phase 6 (intake, metrics, evaluation) |
| 6 | Phase 7 (real sheets, tuning, demo) |

Phases 3 and 4 can start alongside Phase 1, because the rules can be built and tested against the ground-truth JSON before table extraction works.

---

## 6. Risks and how we handle them

| Risk | Impact | Mitigation |
|---|---|---|
| Handwritten digits read badly by PaddleOCR | Many false exceptions | Re-read cell crops; add local handwriting/digit model for numeric columns |
| Real sheets differ from the synthetic form (other revisions, photos from phones) | Grid detection fails | Grid detection by lines + header text, not fixed positions; one template per form revision |
| CPU OCR is slow (about 100 s per page with server models) | Slow batches | Mobile PP-OCRv5 models, or a GPU; worker can run several in parallel |
| Rules not agreed | Rework of the answer key and engine | Phase 0 sign-off before Phase 4 |
| Job data CSV format changes | Import breaks | Column mapping in config; validation report on import |
| Reviewers skip the tool | No value | Keep the review screen fast: one click to accept, keyboard shortcuts |

---

## 7. Open questions for the client

1. Is the job data CSV a manual export, or can it be scheduled to a shared folder?
2. How many routing sheets per day, and how are they scanned today (scanner, phone, fax)?
3. Is there more than one routing form layout in use?
4. Who signs off billing, and is one approver enough?
5. What tolerance is acceptable for hours (exact to 0.1 h?)
6. Do they want the report in Excel, email, or only in the web app?
