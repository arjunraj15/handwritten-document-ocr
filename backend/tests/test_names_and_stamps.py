"""Operators who print their name and inspectors who stamp (form QF-8.5-02 travelers)."""
import uuid

import pytest

from app.connectors.jobdata.lookup import JobDataView
from app.routing.formats import fits, read_with_format
from app.routing.layout import label_score
from app.routing.record import parse, parse_inspector, parse_person, parse_stamp
from datetime import date

STAFF = JobDataView(uuid.uuid4(), "2026-12-17T00:00:00+00:00", {},
                    {"DK": "Daniel Kowalski", "OW": "Owen Whitaker", "LB": "Lucie Baptiste",
                     "JS": "Jasmine Soto", "JM": "Jon Soto"},
                    {"Q14": "LB"})


@pytest.mark.parametrize("text", ["DK", "D. Kowalski", "D.Kowalski", "Daniel Kowalski", "J. Smith-Jones", "Kowalski"])
def test_operator_field_accepts_initials_and_names(text):
    assert fits("person", text)


@pytest.mark.parametrize("text", ["Q14", "INSP Q14", "INSPQ09", "LB", "L. Baptiste"])
def test_inspector_field_accepts_stamps_initials_and_names(text):
    assert fits("inspector", text)


def test_not_a_person():
    assert not fits("person", "12/9") and not fits("person", "N/A") and not fits("inspector", "14")


def test_lookalikes_in_names_and_stamps_without_probabilities():
    fr = read_with_format("0. Whitaker", None, "person")
    assert fr.text == "O. Whitaker" and fr.flag == "lookalike_fixed"  # a digit became a letter: review
    assert read_with_format("QO9", None, "inspector") is None  # fits a stamp as written; matching sorts it out
    assert read_with_format("j.s.", None, "person").text == "JS"


def test_parsing():
    assert parse_person("js") == "JS"
    assert parse_person("D.Kowalski") == "D. Kowalski"
    assert parse_person("12/9") is None
    assert parse_stamp("INSP Q14") == "Q14" and parse_stamp("q09") == "Q09" and parse_stamp("LB") is None
    assert parse_inspector("INSP Q14") == "Q14" and parse_inspector("L. Baptiste") == "L. Baptiste"
    assert parse("operator", "D. Kowalski", date(2026, 12, 17)) == "D. Kowalski"


@pytest.mark.parametrize("written, want", [
    ("DK", ("DK", "initials")),
    ("Q14", ("LB", "stamp")),
    ("D. Kowalski", ("DK", "name")),
    ("Daniel Kowalski", ("DK", "name")),
    ("Kowalski", ("DK", "name")),
    ("D. Kowalskl", ("DK", "near")),       # one letter misread: matched, but sent to review
    ("QI4", ("LB", "near")),               # stamp with a look-alike digit
    ("J. Soto", (None, None)),             # Jasmine Soto and Jon Soto: do not guess
    ("Jasmine Soto", ("JS", "name")),
])
def test_match_person(written, want):
    assert STAFF.match_person(written) == want


def test_unknown_people_are_not_matched():
    assert STAFF.match_person("A. Nobody") == (None, None)
    assert STAFF.match_person("Q99") == (None, None)
    assert STAFF.match_person("P. Kowalski") == (None, None)  # surname fits, first initial does not


def test_new_form_labels():
    assert label_score("OPERATION", "DESCRIPTION|OPERATION") == 1.0
    assert label_score("OPERATION", "OP") < 1.0  # exact label wins over a prefix match
    assert label_score("PRODUCTION SUPERVISOR SIGN-OFF", "SUPERVISOR SIGN-OFF|PRODUCTION SUPERVISOR SIGN-OFF") == 1.0
