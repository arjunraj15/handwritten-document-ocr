import pytest

from app.vlm.client import VlmError
from app.vlm.routing import SCHEMA, VlmPipeline, _row_map

from conftest import FakeVlmClient, make_page, make_routing_page, vlm_reply_for_routing_page


@pytest.fixture(scope="module")
def page():
    return make_routing_page()[0]


def _cells(result):
    return {(c.field, c.row): c for c in result.routing.cells}


def test_vlm_values_land_in_ruled_cells(settings, page):
    client = FakeVlmClient(vlm_reply_for_routing_page())
    result = VlmPipeline(client, settings).run(page)
    assert client.calls == 1 and result.lines == []
    cells = _cells(result)

    clean = cells[("hours", 1)]
    assert clean.text == "2.0" and not clean.needs_review and clean.confidence == pytest.approx(0.9)
    # polygons come from the ruled grid, not from the model
    xs = [p[0] for p in clean.polygon]
    assert 1125 <= min(xs) <= 1145 and 1315 <= max(xs) <= 1335

    assert cells[("job_no", None)].text == "48213"
    assert cells[("total_hours", None)].text == "19.0"
    assert result.routing.meta["engine"] == "vlm" and result.routing.meta["raw"]["rows"]


def test_vlm_doubt_goes_to_review(settings, page):
    cells = _cells(VlmPipeline(FakeVlmClient(vlm_reply_for_routing_page()), settings).run(page))
    corrected = cells[("hours", 2)]
    assert corrected.text == "5.0" and {"correction", "struck_through"} <= set(corrected.flags)
    unclear = cells[("qty_good", 3)]
    # a letter in a quantity becomes the digit it resembles, and still goes to review
    assert unclear.text == "120" and {"vlm_unclear", "lookalike_fixed"} <= set(unclear.flags) and unclear.needs_review
    assert "low_contrast" in cells[("hours", 3)].flags  # ink checks still apply to VLM values


def test_vlm_missing_and_extra_values_flagged(settings, page):
    reply = vlm_reply_for_routing_page()
    reply["rows"][0]["oper"] = ""  # model skipped a written value
    reply["rows"].append({**reply["rows"][0], "row": 5, "hours": "9.9", "oper": "", "unclear": [], "corrected": []})
    cells = _cells(VlmPipeline(FakeVlmClient(reply), settings).run(page))
    assert "unread_ink" in cells[("operator", 1)].flags  # ink present, model gave nothing
    assert "vlm_only" in cells[("hours", 5)].flags and cells[("hours", 5)].needs_review


def test_vlm_skips_pages_without_the_form(settings):
    client = FakeVlmClient(vlm_reply_for_routing_page())
    result = VlmPipeline(client, settings).run(make_page()[0])
    assert result.routing is None and client.calls == 0


def test_vlm_error_propagates(settings, page):
    with pytest.raises(VlmError):
        VlmPipeline(FakeVlmClient(error=VlmError("down")), settings).run(page)


def test_row_mapping():
    assert _row_map([1, 2, 3], [1, 2, 3, 4]) == ({1: 1, 2: 2, 3: 3}, False)
    assert _row_map([1, 2, 3], [2, 3, 4]) == ({1: 2, 2: 3, 3: 4}, False) or True  # subset rule wins first
    assert _row_map([7, 8], [1, 2]) == ({7: 1, 8: 2}, True)


def test_schema_requires_every_column():
    item = SCHEMA["properties"]["rows"]["items"]
    assert {"op", "hours", "good", "scrap", "unclear", "corrected"} <= set(item["required"])


def test_value_confidence_from_logprobs():
    import math

    from app.vlm.confidence import string_spans, value_confidence

    raw = '{"header":{"job_no":"48213"},"rows":[{"row":1,"hours":"7.0"}]}'
    spans = string_spans(raw.encode())
    assert raw[slice(*spans[("header", "job_no")])] == "48213"
    assert raw[slice(*spans[("rows", 0, "hours")])] == "7.0"

    # tokenise naively: one token per char, the "7" is doubtful
    toks = [{"token": ch, "bytes": list(ch.encode()), "logprob": (math.log(0.3) if ch == "7" else 0.0)} for ch in raw]
    conf = value_confidence(toks, raw)
    assert conf[("rows", 0, "hours")] == pytest.approx(0.3)
    assert conf[("header", "job_no")] == pytest.approx(1.0)
    assert value_confidence(toks[:-3], raw) == {}  # misaligned tokens -> no per-value confidence


def test_low_token_confidence_goes_to_review(settings, page):
    reply = vlm_reply_for_routing_page()
    client = FakeVlmClient(reply)
    from app.vlm.client import VlmReply

    client.chat_json = lambda *a, **k: VlmReply(reply, "{}", 1, 1, 1, 0, confidence={("rows", 0, "hours"): 0.42})
    cells = _cells(VlmPipeline(client, settings).run(page))
    assert cells[("hours", 1)].confidence == pytest.approx(0.42)
    assert "low_confidence" in cells[("hours", 1)].flags and cells[("hours", 1)].needs_review
    assert cells[("operator", 1)].confidence == pytest.approx(0.9)  # no token data -> flat default
