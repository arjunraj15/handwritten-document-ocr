"""VLM workflow for routing sheets.

The page geometry (ruled cells, ink measures, source polygons) comes from the same OpenCV
layout step as the OCR workflow; only the *reading* is different: one call to a local
vision-language model returns every handwritten and printed value as JSON. Each value is
then dropped into its cell, so it still links to an exact box on the scan, and the ink
checks (crossed out, faint, smudged, blank) still apply.
"""
from __future__ import annotations

import logging
import time

from app.config import Settings
from app.ocr.pipeline import PipelineResult
from app.ocr.preprocess import load_image, preprocess
from app.routing.cells import CellReading
from app.routing.extract import RoutingResult, analyse_page, finish, start_readings
from app.vlm.client import OllamaClient, VlmError, VlmReply, encode_image

log = logging.getLogger(__name__)

# Short keys keep the model's output (and so its run time) small.
ROW_KEYS = {
    "op": "op_seq", "desc": "operation", "wc": "work_center", "date": "date", "oper": "operator",
    "hours": "hours", "good": "qty_good", "scrap": "qty_scrap", "insp": "inspector", "notes": "notes",
}
HEADER_KEYS = ["job_no", "part_no", "rev", "customer", "qty_ordered", "description", "date_started",
               "due_date", "salesperson"]
FOOTER_KEYS = ["supervisor", "date_completed", "total_hours"]

_str = {"type": "string"}
SCHEMA = {
    "type": "object",
    "properties": {
        "header": {"type": "object", "properties": {k: _str for k in HEADER_KEYS}, "required": HEADER_KEYS},
        "rows": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "row": {"type": "integer"},
                    **{k: _str for k in ROW_KEYS},
                    "unclear": {"type": "array", "items": {"type": "string", "enum": list(ROW_KEYS)}},
                    "corrected": {"type": "array", "items": {"type": "string", "enum": list(ROW_KEYS)}},
                },
                "required": ["row", *ROW_KEYS, "unclear", "corrected"],
            },
        },
        "footer": {"type": "object", "properties": {k: _str for k in FOOTER_KEYS}, "required": FOOTER_KEYS},
        "unclear_header": {"type": "array", "items": {"type": "string", "enum": HEADER_KEYS + FOOTER_KEYS}},
    },
    "required": ["header", "rows", "footer", "unclear_header"],
}

SYSTEM = (
    "You transcribe scanned manufacturing documents exactly. You never guess, normalise or "
    "correct what is written; you copy it character by character and report doubt."
)
PROMPT = """This is a shop routing sheet (job traveler). Transcribe it into the JSON schema.

Header boxes at the top: job_no (handwritten), part_no, rev, customer, qty_ordered, description,
date_started (handwritten), due_date, salesperson.

Operations table, one object per table row that has anything printed or written in it, top to
bottom. "row" is the row's position in the table: 1 = first row under the column headings,
counting empty rows too. Skip rows that are completely empty.
Columns: op = OP, desc = DESCRIPTION, wc = WORK CTR, date = DATE, oper = OPERATOR,
hours = HOURS, good = QTY GOOD, scrap = QTY SCRAP, insp = INSP., notes = NOTES.
On newer sheets the DESCRIPTION column is headed OPERATION (a bold title with a small instruction
line under it: give the title only). OPERATOR holds initials ("JS") or a printed name ("D. Kowalski"):
copy it as written. INSP. may hold an inspection stamp (a box with "INSP" over a code such as "Q14"):
give just the code, "Q14".

Footer boxes: supervisor (SUPERVISOR SIGN-OFF), date_completed, total_hours.

Rules:
- Copy every value exactly as written, keeping its format: "2:15", "45 min", "12/9", "12-10".
  Do not convert units or dates.
- Do not fix characters: if a quantity is written with a letter O, or a 1 looks like a letter l,
  write what you see and list that column in "unclear".
- List a column in "unclear" when any character could be read two ways, or the ink is faint
  or smudged.
- If a value is crossed out and a new one written beside it, give only the new value and list
  the column in "corrected".
- Use "" for an empty cell. Header or footer values you are unsure of go in "unclear_header".
"""


def _row_map(given: list[int], grid_rows: list[int]) -> tuple[dict[int, int], bool]:
    """Model row number -> ruled row. Falls back to order when the numbering is off."""
    if set(given) <= set(grid_rows) and len(set(given)) == len(given):
        return {r: r for r in given}, False
    if len(given) == len(grid_rows):
        return dict(zip(sorted(given), grid_rows)), True
    return {r: r for r in given}, True


def apply_reply(
    readings: list[CellReading],
    reply: dict,
    confidence: float,
    warnings: list[str],
    token_conf: dict | None = None,
) -> None:
    """token_conf: JSON path -> model probability for that value (from logprobs), if available."""
    by_key = {(r.fc.field, r.fc.row): r for r in readings}
    token_conf = token_conf or {}

    def put(field_name: str, row: int | None, text: str, unclear: bool, corrected: bool, mismatch: bool,
            path: tuple = ()) -> None:
        r = by_key.get((field_name, row))
        if r is None:
            if text:
                warnings.append(f"VLM value for {field_name} row {row} has no matching box")
            return
        text = (text or "").strip()
        if text:
            conf = token_conf.get(path, confidence)  # real model probability when we have it
            r.ocr_text, r.ocr_confidence = text, round(min(conf, 0.5) if unclear else conf, 4)
            if r.ink.blank:  # the model saw something our ink measure did not: keep it, review it
                r.ink.blank = False
                r.flags.append("vlm_only")
        if unclear:
            r.flags.append("vlm_unclear")
        if corrected:
            r.flags.append("correction")
        if mismatch:
            r.flags.append("vlm_row_mismatch")

    head_unclear = set(reply.get("unclear_header") or [])
    for k in HEADER_KEYS:
        put(k, None, (reply.get("header") or {}).get(k, ""), k in head_unclear, False, False, ("header", k))
    for k in FOOTER_KEYS:
        put(k, None, (reply.get("footer") or {}).get(k, ""), k in head_unclear, False, False, ("footer", k))

    rows = [(i, r) for i, r in enumerate(reply.get("rows") or []) if isinstance(r.get("row"), int)]
    inked = sorted({r.fc.row for r in readings if r.fc.section == "table" and not r.ink.blank})
    mapping, mismatch = _row_map([r["row"] for _, r in rows], inked)
    if mismatch:
        warnings.append("VLM row numbers did not match the ruled rows; matched by order")
    for idx, row in rows:
        target = mapping.get(row["row"], row["row"])
        unclear, corrected = set(row.get("unclear") or []), set(row.get("corrected") or [])
        for key, field_name in ROW_KEYS.items():
            put(field_name, target, row.get(key, ""), key in unclear, key in corrected, mismatch,
                ("rows", idx, key))


class VlmPipeline:
    """bytes -> preprocess -> ruled-cell layout -> one VLM call -> values placed in cells."""

    engine_id = "vlm"

    def __init__(self, client: OllamaClient, settings: Settings):
        self.client = client
        self.s = settings

    def warmup(self) -> None:
        ok, why = self.client.available()
        if not ok:
            log.warning("VLM workflow unavailable: %s", why)
            return
        self.client.warmup()

    def run(self, data: bytes, model: str | None = None) -> PipelineResult:
        """model: Ollama model name; None = the configured default."""
        model = model or self.client.model
        t0 = time.perf_counter()
        prep = preprocess(load_image(data, self.s.max_image_pixels), self.s.ocr_max_side)
        w, h = prep.original_size
        page = analyse_page(prep)
        layout = page.layout
        t_layout = time.perf_counter()

        routing: RoutingResult | None = None
        is_form = layout.table_rows > 0 and not any("columns" in w_ for w_ in layout.warnings)
        if is_form:
            routing = RoutingResult(form="QA-RT-07", table_rows=layout.table_rows,
                                    rotation_deg=round(page.angle, 3), warnings=list(layout.warnings))
            readings = start_readings(page)
            reply: VlmReply = self.client.chat_json(
                SYSTEM, PROMPT, encode_image(page.colour, self.s.vlm_max_side), SCHEMA, model=model
            )  # VlmError propagates: the worker records it and the document fails visibly
            apply_reply(readings, reply.data, self.s.vlm_confidence, routing.warnings, reply.confidence)
            finish(page, readings, routing, self.s.ocr_min_confidence)
            routing.meta = {
                "engine": "vlm",
                "model": model,
                "prompt_tokens": reply.prompt_tokens,
                "output_tokens": reply.output_tokens,
                "vlm_ms": reply.total_ms,
                "model_load_ms": reply.load_ms,
                "token_confidence": bool(reply.confidence),
                "layout_ms": int((t_layout - t0) * 1000),
                "raw": reply.data,  # kept for audit: exactly what the model returned
            }
        result = PipelineResult(width=w, height=h, lines=[], routing=routing,
                                duration_ms=int((time.perf_counter() - t0) * 1000))
        log.info("vlm done cells=%d", len(routing.cells) if routing else 0, extra={"duration_ms": result.duration_ms})
        return result


def build_vlm_pipeline(settings: Settings) -> VlmPipeline:
    client = OllamaClient(settings.vlm_base_url, settings.vlm_model, timeout_s=settings.vlm_timeout_s,
                          num_ctx=settings.vlm_num_ctx, keep_alive=settings.vlm_keep_alive)
    return VlmPipeline(client, settings)


__all__ = ["VlmPipeline", "VlmError", "build_vlm_pipeline", "apply_reply", "SCHEMA", "PROMPT"]
