# POC 2 Workplan: Handwritten Purchase Order to Sales Order Matching

**Goal:** read a customer's **handwritten purchase order**, match every PO line to the **sales order CSV** (one uploadable sheet, lines grouped by quote), flag each difference, and produce a **reconciled sales order** that a named reviewer approves. Nothing is written to the business system.

**What "done" means:**
1. The baseline sample (section 3.3) gives exactly the expected results in section 3.4.
2. The full synthetic set gives exactly the results in its answer keys.
3. Every value links back to its spot on the scanned page.
4. No value the reader was unsure of reaches an approved order without a person deciding it.

---

## 1. Ground rules

| Rule | How |
|---|---|
| **Loosely coupled with POC 1** | POC 2's backend is a separate project in `D:\AI\Document_reader\poc2-po-matching\`, with its own Docker Compose, database and ports. It shares no backend code with POC 1 and does not import from it. The UI is shared: POC 2 is the "POC 2 · PO Matching" tab of the DocReconcile frontend (`poc-handwriting-ocr/frontend`, `src/pages/poc2`). That tab calls only the POC 2 API, through `/poc2-api`. |
| **Reuse by rewriting** | Useful POC 1 parts are copied into POC 2 and adapted there (list in section 2). Each copy keeps a header comment naming its POC 1 source, so a later fix can be carried over by hand. |
| **Read-only** | The sales order CSV is an import. POC 2 never writes to the business system; its output is an approved CSV / Excel file. |
| **Human approval** | A named reviewer decides every discrepancy and approves each order. Low-confidence values become review items, never silently accepted. |
| **Local only** | OCR (PaddleOCR) and the VLM (Qwen3-VL-4B on Ollama) run on this machine. No document or customer data leaves the stack. |

---

## 2. Project layout and what is reused

```
poc2-po-matching/
  docker-compose.yml        db :5441, api :8020 (POC 1 keeps 5440 / 8010; the shared UI is on 5173)
  .env.example
  backend/
    app/
      core/                 config, logging                        (rewritten from POC 1)
      db/, models/          SQLAlchemy + Alembic, own migrations    (new)
      api/v1/               documents, sales_orders, matching, review, exports, operations
      services/
        intake/             image + PDF validation, sha256 dedupe, page rendering
        reading/
          ocr/              preprocess, PaddleOCR engine, writers   (copied + adapted)
          vlm/              Ollama client, log-prob confidence      (copied + adapted)
          po_reader.py      PO schema, VLM call, value location, OCR re-read  (new)
          fields.py         part no., qty, price, date, terms parsers; look-alike + CTC beam  (adapted from formats.py)
        salesorders/        one-sheet CSV import, validation, lookup (pattern from job data importer)
        matching/           pure rules engine + reconciled order    (new)
        review/             append-only decisions, approvals, audit (pattern from POC 1)
      worker.py             Postgres SKIP LOCKED queue              (copied + adapted)
    scripts/                evaluate_reading.py, evaluate_poc2.py
    tests/
  synthetic_data/           generator, baseline set, full set, answer keys
  docs/                     this plan, rules sheet, data dictionary
```

| From POC 1 | Use in POC 2 |
|---|---|
| `ocr/preprocess.py`, `engine.py`, `writers.py` | Copied; adds page dewarp for phone photos |
| `vlm/client.py`, `vlm/confidence.py` | Copied; new PO JSON schema and prompt |
| `routing/formats.py` (look-alike swap, CTC prefix beam search) | Rewritten as `reading/fields.py` with PO field formats |
| `routing/cells.py` ink flags (struck, faint, smudged) | Copied as helpers; run around each value's box, not grid cells |
| `jobdata/importer.py` single-CSV pattern | Rewritten for the sales order CSV |
| `intake.py`, `worker.py`, review decisions, audit, metrics | Rewritten for POC 2 tables |
| Frontend wizard, API client, review panel | POC 2 pages in the shared frontend (`src/pages/poc2`, own client `src/api/poc2.ts`) |

Shared at runtime: only the host's Ollama server (read-only model use) and the GPU. Run one stack's worker at a time on the 8 GB card.

---

## 3. Data

### 3.1 Purchase order (handwritten)

What the reader extracts from the page. The baseline columns are in **bold**; the others are read when written and left empty when not.

| Field | Level | Example | Notes |
|---|---|---|---|
| **`po_id`** | header | `PO-9001` | Customer's PO number |
| **`quote_id`** | header | `QT-2001` | Often written as `Quote 2001` or missing |
| `po_date` | header | `2026-12-15` | |
| `customer_name`, `buyer` | header | `Acme Aero`, `J. Patel` | |
| **`terms`** | header | `Net 30` | Written once on the PO and applied to every line (the baseline repeats it per line) |
| `ship_via`, `ship_to` | header | | |
| `po_total` | footer | `32,180.00` | Checked against the sum of lines |
| **`line_no`** | line | `1` | |
| **`part_no`** | line | `PN-44` | |
| `rev`, `description` | line | `C`, `Seat track bracket` | |
| **`qty`** | line | `10` | |
| `uom` | line | `EA` | Defaults to `EA` when not written |
| **`unit_price`** | line | `1250.00` | |
| `ext_price` | line | `12,500.00` | Checked against qty × unit price |
| **`requested_date`** | line | `2026-12-22` | Written as `12/22`, `22.12.26`, `Dec 22`; year taken from `po_date` |

Every extracted value is stored with: text as written, parsed value, confidence, `needs_review`, flags, page number and polygon, and writer id.

### 3.2 Sales order CSV (one sheet)

One file, one row per sales order line. The **7 baseline columns are required**; the others are optional and switch on extra checks when present. Column names are matched with an alias list (`quote_no` = `quote_id`, `price` = `unit_price`, ...), and unknown columns are listed as ignored.

| Column | Required | Used for |
|---|---|---|
| `quote_id` | yes | Groups the lines; the PO's quote reference points here |
| `line_no` | yes | Sales order line |
| `part_no` | yes | Line matching |
| `qty` | yes | `QTY_CHANGED`, split detection |
| `unit_price` | yes | `PRICE_CHANGED` |
| `requested_date` | yes | `DATE_CHANGED` |
| `terms` | yes | `TERMS_CHANGED` |
| `customer_id`, `customer_name` | optional | `CUSTOMER_MISMATCH`; finding the quote when the PO has none |
| `so_number`, `customer_po` | optional | `DUPLICATE_PO` (PO already entered on another order) |
| `quote_date`, `valid_until`, `status` | optional | `QUOTE_EXPIRED`, `QUOTE_SUPERSEDED` |
| `rev`, `description`, `uom`, `alt_uom`, `alt_uom_factor` | optional | `REV_MISMATCH`, `UOM_MISMATCH` (with conversion) |
| `currency`, `ext_price`, `lead_time_days` | optional | Totals, `DATE_BEFORE_LEAD_TIME` |

Import rules: types checked (ISO or US dates, decimals with `,` or `.`), duplicate `quote_id + line_no` rejected, header values that differ inside one quote reported. A bad row is skipped and listed with line and column; the import never stops. Every upload is kept as an immutable batch, and every match result records which batch it used.

### 3.3 Baseline sample

Purchase orders (what the reader should extract from the handwritten pages):

```
po_id,quote_id,line_no,part_no,qty,unit_price,requested_date,terms
PO-9001,QT-2001,1,PN-44,10,1250,2026-12-22,Net 30
PO-9001,QT-2001,2,PN-18,8,740,2026-12-29,Net 30
PO-9001,QT-2001,3,PN-71,12,1480,2027-01-05,Net 30
PO-9002,QT-2002,1,PN-71,5,1480,2027-01-12,Net 30
PO-9002,QT-2002,2,PN-44,6,1250,2027-01-08,Net 30
PO-9003,QT-2003,1,PN-18,5,740,2027-01-15,Net 30
PO-9003,QT-2003,2,PN-18,7,740,2027-01-15,Net 30
```

Sales order CSV:

```
quote_id,line_no,part_no,qty,unit_price,requested_date,terms
QT-2001,1,PN-44,10,1250,2026-12-22,Net 30
QT-2001,2,PN-18,6,740,2026-12-27,Net 30
QT-2001,3,PN-71,12,1480,2027-01-05,Net 30
QT-2002,1,PN-44,6,1250,2027-01-08,Net 30
QT-2002,2,PN-71,5,1480,2027-01-12,Net 30
QT-2003,1,PN-18,12,740,2027-01-15,Net 30
```

### 3.4 Baseline expected results (first acceptance test)

| PO | PO line | SO line | Result | Flags | Detail |
|---|---|---|---|---|---|
| PO-9001 | 1 | QT-2001 / 1 | `MATCH` | | |
| PO-9001 | 2 | QT-2001 / 2 | `QTY_CHANGED` + `DATE_CHANGED` | | qty 8 vs 6; date 2026-12-29 vs 2026-12-27 (+2 days) |
| PO-9001 | 3 | QT-2001 / 3 | `MATCH` | | |
| PO-9002 | 1 | QT-2002 / 2 | `MATCH` | `REORDERED` | PN-71 is line 2 on the order |
| PO-9002 | 2 | QT-2002 / 1 | `MATCH` | `REORDERED` | |
| PO-9003 | 1 + 2 | QT-2003 / 1 | `SPLIT` | | 5 + 7 = 12, same date and price |

| Order | Status | PO total | Order total |
|---|---|---|---|
| QT-2001 | **NEEDS_REVIEW** (line 2 has 2 discrepancies) | 36,180.00 | 34,700.00 |
| QT-2002 | **READY_FOR_APPROVAL** (reordering is information only) | 14,900.00 | 14,900.00 |
| QT-2003 | **READY_FOR_APPROVAL** (the split adds up; delivery schedule 5 + 7 by 2027-01-15) | 8,880.00 | 8,880.00 |

QT-2001 differs by 1,480.00 (2 extra PN-18 at 740). Which qty and date go on the approved order is the reviewer's decision.

This table is turned into `expected_line_matches.csv` / `expected_orders.csv` and checked by `tests/test_baseline.py` from day one.

### 3.5 Full synthetic set (built in Phase 1)

The baseline proves the rules; the full set makes the data realistic: real-looking part numbers (`BRK-2210`, `FTG-0087`), revisions, descriptions, UoM, customers, quote validity and existing orders. It is written in several handwriting styles plus one held-out style, on different order pads, with these cases:

| Case | Tests |
|---|---|
| Clean PO, one hand | All `MATCH`, READY |
| Qty and date changed (baseline PO-9001) | `QTY_CHANGED`, `DATE_CHANGED` |
| Lines in a different order (PO-9002) | `REORDERED` only |
| One order line split into two PO lines (PO-9003) | `SPLIT` |
| Split that does **not** add up (5 + 6 vs 12) | `SPLIT` + `QTY_CHANGED` |
| Lower / higher unit price | `PRICE_CHANGED` |
| Terms written differently (`Net 45`, `2/10 Net 30`) | `TERMS_CHANGED` |
| Part not on the order | `PART_NOT_ON_ORDER` |
| Order line the PO does not include | `SO_LINE_NOT_ORDERED` |
| Part no. with transposed digits / look-alike (`PN-4A`, `FTG-0O78`) | `PART_NO_NEAR_MATCH` |
| No quote number written | `QUOTE_NOT_REFERENCED`, found by customer + parts |
| Quote number not in the CSV | `QUOTE_NOT_FOUND` |
| Expired quote (when `valid_until` is present) | `QUOTE_EXPIRED` |
| PO already on another order (when `customer_po` is present) | `DUPLICATE_PO`, order BLOCKED |
| Boxes vs each; rev B vs C (when present) | `UOM_MISMATCH`, `REV_MISMATCH` |
| Crossed-out qty rewritten; total not updated | `HANDWRITTEN_AMENDMENT`, `PO_TOTAL_MISMATCH` |
| qty × price ≠ written line total | `ARITHMETIC_MISMATCH` |
| Ditto marks for date or terms | Value carried down, `DITTO` review |
| Second writer changes a line | `SECOND_WRITER` review |
| Look-alikes in qty / price (`1O`, `S0`, `l2`) | `UNCERTAIN_READING`, never silent |
| Phone photo (perspective, shadow); fax (rotated, speckled) | `POOR_SCAN_QUALITY`, values still read |
| Two-page PO | Lines joined in order across pages |

The sales order CSV for the full set is provided in **two forms**: baseline columns only, and all columns. Both must import, and the rules that need optional columns must stay quiet when those columns are missing.

---

## 4. Phases

Estimates are for one developer. Total about **5 weeks** of build plus a 1-week pilot.

### Phase 0: Agree the rules (2 days)

- What the CSV is: quotes waiting to become orders, orders already keyed in, or both. The output and wording follow from this.
- Tolerances: price (exact to the cent?), qty (any difference?), date (how many days early or late is fine?).
- Split rule: same part, same price, quantities add up to the order line → one order line with a delivery schedule. Is a split across different dates still a plain `SPLIT`?
- Are terms checked per line or only per PO?
- How to find the quote when the PO has none (same customer, open quote, most parts in common).
- Which value wins by default when PO and order differ (proposed: none; the reviewer always picks).
- Confidence threshold; who may approve; one approver or two.

**Deliverable:** one-page rules sheet, the code list in section 5, and the data dictionary for both files.

### Phase 1: Project setup and test data (4 days): done 2026-12-17

**Status:** done. `poc2-po-matching/` runs as its own stack (database, API and UI on ports 5441 / 8020 / 5180). `synthetic_data/generate.py` writes:
- `baseline/`: the client sample, byte-identical;
- `full/`: 23 POs;
- `holdout/`: 3 POs in a handwriting style the other sets don't use;
- `intake_edge_cases/`.

`test_answer_keys.py` and `test_baseline.py` give 27 passed; the engine test is skipped until Phase 6. The answer-key format is in `poc2-po-matching/synthetic_data/README.md`.

1. Create `poc2-po-matching/`: Compose stack, empty FastAPI + React apps, Alembic, pytest, its own `CLAUDE.md`.
2. `synthetic_data/generate.py` (fixed seed):
   - `baseline/`: the 3 baseline POs as handwritten pages, the sales order CSV as given, ground truth and the section 3.4 answer key.
   - `full/`: 23 POs covering section 3.5, the sales order CSV in two forms, answer keys, ground truth (value, as written, writer, page, polygon), `manifest.csv`, `SCENARIOS.md`.
   - `holdout/`: 3 POs in a handwriting style used nowhere else.
   - `intake_edge_cases/`: empty file, truncated PDF, duplicate, valid 2-page PDF, phone JPEG.
3. `tests/test_baseline.py` written now against the ground truth (fails until Phase 6).

### Phase 2: Intake (2 days): done 2026-12-17

**Status:** done.

- **Formats.** Accepts JPEG, PNG, TIFF (a multi-page fax becomes several pages), BMP, WEBP and PDF. Files are recognised by their bytes, not their names.
- **Checks.** Every image frame is fully decoded, every PDF page is rendered, and a PDF without its end-of-file marker is rejected as incomplete. Password-protected PDFs and PDFs over 20 pages are refused.
- **Duplicates.** An upload of a file already imported gets 409 with the first document's id. The folder sync marks repeats DUPLICATE.
- **Worker.** Builds upright, browser-friendly page images: PDF pages rendered at 300 dpi, EXIF rotation applied to phone photos, TIFF converted to PNG. The original file is kept untouched.
- **Queue.** Postgres `SKIP LOCKED`, stale-lock recovery, at most 3 attempts, and a missing file fails at once.
- **Screen.** Shared frontend, POC 2 → 1. Add POs: upload, shared-folder sync with a result per file, and the list of POs with their page images.

The exit check passes: the edge cases match `manifest.csv`, and PO-9120 arrives as 1 document with 2 pages (`tests/test_intake.py`, 53 tests pass).

1. Upload and shared-folder sync accept JPEG, PNG, TIFF and PDF; files are validated by opening them, duplicates skipped by sha256.
2. PDFs rendered to page images locally at 300 dpi; one document, many pages.
3. Worker queue (Postgres `SKIP LOCKED`), retries, stale-lock recovery.

**Exit check:** `intake_edge_cases/` gives the results in `manifest.csv`.

### Phase 3: Read the handwritten PO (6 days)

Customers write on their own pads, so there is no fixed template:

1. **Page clean-up:** rotation, deskew, dewarp of phone photos, contrast; a scan-quality score feeds `POOR_SCAN_QUALITY`.
2. **VLM read:** one call per page with a JSON schema for header and lines. Each value comes back as written, with `unclear`, `corrected` and `ditto` flags. Confidence comes from token log-probabilities.
3. **Locate each value:** match it to OCR boxes (text similarity, reading order, row alignment) to get its polygon. A value with nothing found on the page gets `vlm_only` and goes to review.
4. **Second reading:** re-read each located crop with the OCR recogniser (per-character probabilities). If the VLM and OCR disagree, the value goes to review with both readings.
5. **Row cross-check:** OCR rows and column headers count the lines independently, catching a line the VLM skipped or merged.
6. **Ink and writer flags:** struck-through, faint, smudged around each value; a line in a second hand is flagged.
7. Multi-page POs joined into one line list.

**Output:** tables `po_documents`, `po_pages`, `po_header_values`, `po_lines`, `po_line_values`. `GET /po/{id}` returns `{value, text, confidence, needs_review, flags, page, polygon}` for every field.

**Exit check (`scripts/evaluate_reading.py`):** ≥ 98% of fields located, ≥ 95% read exactly (part no., qty and price reported separately, held-out style separately), 100% of planted look-alikes, corrections and ditto marks flagged for review.

### Phase 4: Parse fields (3 days)

| Field | Accepts | Flags |
|---|---|---|
| `po_id`, `quote_id` | `PO-9001`, `PO 9001`, `#9001`; `QT-2001`, `Quote 2001`, `QT2001` | `lookalike_fixed` |
| `part_no` | missing or extra dash, spaces, `O`/`0`, `I`/`1`, `S`/`5`, `B`/`8`; checked against the parts in the CSV, snapped only if exactly one is within one edit | `PART_NO_NEAR_MATCH` |
| `qty` | `10`, `1O`, `1,000`, crossed out and rewritten (both kept) | `HANDWRITTEN_AMENDMENT` |
| `unit_price`, `ext_price` | `1250`, `$1,250.00`, `1.250,00`, `1250.-` | `ARITHMETIC_MISMATCH` |
| `requested_date` | `12/22`, `22.12.2026`, `Dec 22`, ditto marks; year from `po_date` | `date_ambiguous`, `DITTO` |
| `terms` | `Net 30`, `N30`, `net30`, `30 days` → `Net 30` | `UNIT_NORMALIZED` |
| `uom` | `ea`, `each`, `pcs`, `bx`, `box` | `UNIT_NORMALIZED` |

Any letter or digit change lowers confidence and becomes a review item.

**Exit check:** a unit test for every written form in the test data; parsed values equal the ground truth.

### Phase 5: Sales order CSV import (2 days)

1. `POST /api/v1/sales-orders/import` (one file, optional note) → `so_batches`, `so_quotes`, `so_lines`, `so_customers` (when present).
2. Import report per row; the newest complete batch is the one in use.
3. `GET /sales-orders/batches`, `/quotes`, `/quotes/{quote_id}`.
4. UI: **Sales orders** in the top bar: Quotes (row expands to its lines), Imports (upload, column requirements, history, issues), with a green / amber dot for "data loaded".

**Exit check:** the baseline CSV and both full-set CSVs import with 0 issues; a CSV with planted errors reports each one and imports the rest.

### Phase 6: Matching engine (5 days)

Pure functions (no database, no images) so they run from ground truth before reading works.

1. **Find the order:** by `quote_id` on the PO; if none, best open quote for the customer by parts in common (`QUOTE_NOT_REFERENCED`); if not in the CSV, `QUOTE_NOT_FOUND` with near matches.
2. **Header checks:** duplicate PO, expired or superseded quote, customer, terms, PO total.
3. **Line matching by content, not line number:**
   1. exact part no.;
   2. same part on several PO lines whose qty adds up to one order line → `SPLIT`;
   3. near part no. (one edit or swap) → `PART_NO_NEAR_MATCH`;
   4. what is left → `PART_NOT_ON_ORDER` / `SO_LINE_NOT_ORDERED`.

   When one part appears on several order lines, pairs are chosen to minimise total difference (qty, date, price).
4. **Compare each pair:** qty, unit price, requested date, terms (+ rev, UoM when present). A line can have several results (PO-9001 line 2 is `QTY_CHANGED` + `DATE_CHANGED`).
5. **Reconciled order** per quote: one line per order line with the PO value, the order value, the source PO lines, a delivery schedule for splits, and a status. Order status: `BLOCKED` (any blocking code), `NEEDS_REVIEW` (open WARN or ERROR), `READY_FOR_APPROVAL`.

**Exit check:** `test_baseline.py` matches section 3.4 exactly; `test_full_set.py` matches the full answer keys; then the same from real reading (`evaluate_poc2.py --ocr|--vlm`) reporting misses and false errors.

### Phase 7: Review and approval (6 days)

1. **Review screen**, one PO at a time:
   - the page image with the value highlighted and both readings;
   - the PO line and the order line side by side, differences in red;
   - discrepancies as a checklist, with ↑ / ↓ to move.
2. **Decision per item** (named reviewer, comment required, append-only history, reopen undoes): use PO value / keep order value / enter a value / reject line / hold. Choosing the quote or customer for `QUOTE_NOT_REFERENCED` / `QUOTE_NOT_FOUND` re-runs the match.
3. **Order approval:** allowed only when nothing is open or held. Any later change cancels the approval.
4. **Export** the approved order as CSV in the same columns as the imported sales order CSV (ready to key in or load), plus an Excel report with the discrepancy log.
5. **Wizard:** 1 Add POs, 2 Check reading, 3 Review, 4 Approved orders. Dashboard and Audit & metrics are at the right of the bar.

### Phase 8: Dashboard, audit, metrics, evaluation (3 days)

1. Dashboard: POs today, awaiting review, open discrepancies by type, average review time per PO.
2. Audit: every import, sync, decision and approval, with who and when (CSV export).
3. Metrics: values accepted without review, discrepancy catch rate, review time per PO, time saved against the manual baseline set in Design.
4. `scripts/evaluate_poc2.py`: intake, reading accuracy, line results, header checks and orders against all answer keys; exit code 1 on a miss, so it can run in CI.

### Phase 9: Pilot on real POs (1 week, with the client)

20 to 50 real anonymised handwritten POs and a real sales order CSV export; tune thresholds and parsers; results report; go / no-go.

---

## 5. Result codes

| Code | Level | Meaning | Severity |
|---|---|---|---|
| `MATCH` | line | Part, qty, price, date and terms agree | — |
| `REORDERED` | line flag | PO line order differs from the order | INFO |
| `SPLIT` | line | Several PO lines make up one order line, qty adds up | INFO |
| `QTY_CHANGED` | line | Qty differs (split total included) | WARN |
| `PRICE_CHANGED` | line | Unit price differs | ERROR |
| `DATE_CHANGED` | line | Requested date differs beyond tolerance | WARN |
| `TERMS_CHANGED` | header / line | Terms differ | WARN |
| `PART_NOT_ON_ORDER` | line | PO part not on the order | ERROR |
| `SO_LINE_NOT_ORDERED` | header | Order line with no PO line | WARN |
| `PART_NO_NEAR_MATCH` | line | Part no. one edit or swap from an order part | WARN |
| `REV_MISMATCH`, `UOM_MISMATCH` | line | Only when the CSV has rev / UoM | ERROR / WARN |
| `ARITHMETIC_MISMATCH` | line | qty × unit price ≠ written line total | WARN |
| `PO_TOTAL_MISMATCH` | header | Written PO total ≠ sum of lines | INFO |
| `QUOTE_NOT_REFERENCED` | header | No quote on the PO; one was found by customer + parts | WARN |
| `QUOTE_NOT_FOUND` | header | Quote number not in the CSV | ERROR (blocks) |
| `QUOTE_EXPIRED`, `QUOTE_SUPERSEDED` | header | Only when the CSV has validity / status | ERROR |
| `DUPLICATE_PO` | header | PO already on another order | ERROR (blocks) |
| `CUSTOMER_MISMATCH` | header | PO customer ≠ quote customer | ERROR |
| `HANDWRITTEN_AMENDMENT` | value | Crossed out and rewritten | WARN |
| `SECOND_WRITER`, `DITTO` | value | Written by another hand / carried down | WARN |
| `UNCERTAIN_READING` | value | Any other value the reader was unsure of | WARN |
| `POOR_SCAN_QUALITY` | document | Blur, contrast or skew beyond threshold | WARN |

---

## 6. Success criteria

| Measure | Target |
|---|---|
| Baseline sample (section 3.4) | Exact match, from ground truth and from real reading |
| Full set line results and header checks | 100% of expected codes, 0 false ERRORs |
| Reconciled orders | Status, lines and totals match the answer key |
| Uncertain values flagged | 100%, none silently accepted |
| Handwritten field accuracy | ≥ 95% exact; part no. ≥ 98% after the CSV part check; held-out style reported separately |
| Review time per PO | Below the manual baseline set in Design |
| POC 1 | Backend unchanged, its tests still pass; the shared frontend only gains the POC 2 tab |
| Data | All processing local; no writes to the business system |

---

## 7. Timeline

| Week | Work |
|---|---|
| 1 | Phase 0 (rules), Phase 1 (project + test data), Phase 2 (intake) |
| 2 | Phase 3 (reading); Phase 5 (CSV import) alongside |
| 3 | Finish Phase 3, Phase 4 (parsers), Phase 6 (matching, from ground truth) |
| 4 | Phase 6 on real reading, Phase 7 (review) |
| 5 | Finish Phase 7, Phase 8 (dashboard, audit, evaluation) |
| 6 | Phase 9 (pilot on real POs) |

---

## 8. Risks

| Risk | Impact | Mitigation |
|---|---|---|
| Every customer uses a different pad | Template reading fails | VLM reads structure, OCR checks values; no fixed template |
| Short part numbers (`PN-44`) misread | Wrong pairing or false `PART_NOT_ON_ORDER` | Check against parts in the CSV; near matches go to review; never snap when two parts fit |
| VLM skips or merges a line | Missing line | OCR row count cross-check; PO total vs sum of lines |
| Same part on several lines (splits, repeats) | Wrong pairing | Pairing that minimises total difference; ties go to review |
| Two stacks on one 8 GB GPU | Out of memory, stalls | Run one worker at a time; POC 2 frees GPU memory after each call, as POC 1 does |
| Copied code drifts from POC 1 | Fixes in one are missing in the other | Source comment on each copied file; compare when either changes |
| CSV meaning unclear (quotes vs entered orders) | Wrong wording or output | Phase 0 question; the engine compares against "order lines" either way |

---

## 9. Open questions for the client

1. Is the CSV quotes waiting to become orders, orders already entered, or both? Can it include customer, `customer_po` and quote validity?
2. How do handwritten POs arrive (fax, scan, phone photo, emailed PDF), and how many per week?
3. Tolerances for qty, price and date; are terms checked per line or per PO?
4. What does the approved output need to look like for whoever enters it?
5. Who approves, and is one approver enough?
