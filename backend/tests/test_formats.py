"""Field formats: reading a cell against what the field may contain."""
import math

import numpy as np

from app.ocr.engine import CharProbs
from app.routing.cells import CellReading, InkStats, decide, needs_review
from app.routing.formats import constrained_decode, fits, read_with_format
from app.routing.grid import Cell
from app.routing.layout import FieldCell

CHARS = ["", *"0123456789/.:- minhrsODlJS"]


def probs(steps: list[dict[str, float]]) -> CharProbs:
    """Build recogniser output: one dict per time step, char -> probability, rest is blank.

    Blank steps are put between characters, as the real recogniser does.
    """
    rows = []
    for step in steps:
        row = np.zeros(len(CHARS), dtype=np.float32)
        for ch, p in step.items():
            row[CHARS.index(ch)] = p
        row[0] = max(0.0, 1.0 - row.sum())
        rows.append(row)
        blank = np.zeros(len(CHARS), dtype=np.float32)
        blank[0] = 1.0
        rows.append(blank)
    arr = np.stack(rows)
    best = float(np.log(np.maximum(arr.max(axis=1), 1e-30)).sum())
    return CharProbs(CHARS, arr, best)


def test_fits():
    for text in ("12/9", "1/1", "12-09-26", "12/9/2026"):
        assert fits("date", text), text
    for text in ("1219", "13/9", "12/40", "12/9/202", "Dec 9"):
        assert not fits("date", text), text
    for text in ("2.0", ".5", "7", "2:15", "45 min", "1.5h", "3 hrs"):
        assert fits("decimal", text), text
    for text in ("2..0", "S.5", "2:1", "min"):
        assert not fits("decimal", text), text
    assert fits("integer", "120") and not fits("integer", "12O") and not fits("integer", "0.")


def test_slash_read_as_one_is_recovered():
    # what PaddleOCR gave for a written "12/9": 57% "1", 41% "/" in the separator position
    cp = probs([{"1": 0.999}, {"2": 0.999}, {"1": 0.552, "/": 0.406, ".": 0.02}, {"9": 0.998}])
    best = constrained_decode(cp, "date")[0][0]
    assert best == "12/9"
    fr = read_with_format("1219", cp, "date")
    assert fr.text == "12/9" and fr.flag == "format_fixed" and fr.confidence > 0.9


def test_zero_read_as_letter_o_is_fixed_but_reviewed():
    cp = probs([{"O": 0.623, "0": 0.333}])
    fr = read_with_format("O", cp, "integer")
    assert fr.text == "0" and fr.flag == "lookalike_fixed"


def test_reading_that_fits_is_left_alone():
    cp = probs([{"1": 0.9, "7": 0.1}, {"2": 0.99}, {"0": 0.99}])
    assert read_with_format("120", cp, "integer") is None
    assert read_with_format("anything", cp, None) is None  # free-text field


def test_something_else_written_is_not_forced_into_a_number():
    # "N/A" in a quantity: no digit has any real probability anywhere
    cp = probs([{"n": 0.98}, {"/": 0.98}, {"r": 0.98}])
    fr = read_with_format("n/r", cp, "integer")
    assert fr.text == "n/r" and fr.flag == "unexpected_format"


def test_page_reading_without_probabilities_uses_lookalike_swap():
    fr = read_with_format("1O", None, "integer")
    assert fr.text == "10" and fr.flag == "lookalike_fixed"
    assert read_with_format("2 .0", None, "decimal").text == "2.0"


def _reading(field: str) -> CellReading:
    ink = InkStats(False, 500, 150.0, 0.3, 0.2, (0, 0, 10, 10), False)
    return CellReading(fc=FieldCell("table", field, Cell(0, 0, 10, 10), row=1), ink=ink)


def test_decide_uses_the_format():
    r = _reading("date")
    r.ocr_text, r.ocr_confidence = "1219", 0.89
    r.reread_text, r.reread_confidence = "1219", 0.89
    r.reread_probs = probs([{"1": 0.999}, {"2": 0.999}, {"1": 0.552, "/": 0.406}, {"9": 0.998}])
    decide(r, 0.8)
    assert r.text == "12/9" and r.flags == ["format_fixed"] and not needs_review(r)
    assert r.reread_text == "1219"  # the raw reading is kept for audit

    r = _reading("qty_scrap")
    r.ocr_text, r.ocr_confidence = "O", 0.62
    r.reread_text, r.reread_confidence = "O", 0.62
    r.reread_probs = probs([{"O": 0.623, "0": 0.333}])
    decide(r, 0.8)
    assert r.text == "0" and "lookalike_fixed" in r.flags and needs_review(r)

    r = _reading("qty_good")  # page OCR can't be fixed, the cell re-read can
    r.ocr_text, r.ocr_confidence = "1x0", 0.7
    r.reread_text, r.reread_confidence = "120", 0.9
    decide(r, 0.8)
    assert r.text == "120" and "readings_disagree" not in r.flags and not needs_review(r)
    assert not math.isnan(r.confidence)


def test_changed_digit_goes_to_review():
    # "12/14" in a calligraphic hand: the 1 was read as 7, and 72 is not a month
    cp = probs([{"7": 0.6, "1": 0.38}, {"2": 0.99}, {"/": 0.97}, {"1": 0.99}, {"4": 0.99}])
    fr = read_with_format("72/14", cp, "date")
    assert fr.text == "12/14" and fr.flag == "lookalike_fixed"


def test_only_punctuation_or_case_is_informational():
    from app.routing.formats import _what_changed

    assert _what_changed("1219", "12/9") == "format_fixed"  # slash read as 1
    assert _what_changed("0.", "0") == "format_fixed"  # stray dot
    assert _what_changed("Js", "JS") == "format_fixed"  # case only
    assert _what_changed("。", "0") == "lookalike_fixed"  # a digit appeared
    assert _what_changed("121.9", "12/9") == "lookalike_fixed"  # a digit was dropped
    assert _what_changed("MIKE", "MIK") == "lookalike_fixed"


def test_initials():
    assert fits("initials", "JS") and not fits("initials", "Js") and not fits("initials", "MIKE")
    cp = probs([{"J": 0.99}, {"s": 0.6, "S": 0.39}])
    fr = read_with_format("Js", cp, "initials")
    assert fr.text == "JS" and fr.flag == "format_fixed"
    assert read_with_format("j.s.", None, "initials").text == "JS"


def test_vlm_style_readings_without_probabilities():
    assert read_with_format("198.", None, "integer").text == "198"
    assert read_with_format("198.", None, "integer").flag == "format_fixed"  # only a stray dot
    fr = read_with_format("S.5", None, "decimal")
    assert fr.text == "5.5" and fr.flag == "lookalike_fixed"  # a letter became a digit: review
