"""Tests for ``harvest_rows``: worksheet rows from the name harvest.

The harvest results are built by hand, so no PDF or GNIS file is needed.

Run from the repository root::

    python -m pytest -q tests/test_harvest_rows.py
"""

from __future__ import annotations

import collections

from usgs_names_review import form_comparison, gnis_state_checker, informal_names, nomenclature_style, review_writer
from usgs_names_review import harvest_rows as rows_module
from usgs_names_review import name_harvest as harvest

LABEL = "MS"


def make_item(written_form: str, label: str = harvest.LABEL_GEOGRAPHIC, count: int = 1) -> harvest.ClassifiedPhrase:
    """Build a classified phrase from one written form, on page 3."""
    phrase = harvest.HarvestedPhrase(
        key=harvest.normalize_phrase_key(written_form),
        forms=collections.Counter({written_form: count}),
        pages={3: count},
    )
    return harvest.ClassifiedPhrase(phrase, label)


def make_result(
    similar_pairs: list[form_comparison.SimilarNamePair] | None = None,
    case_oddities: list[form_comparison.CaseOddity] | None = None,
    informal_candidates: list[informal_names.InformalNameCandidate] | None = None,
    implied_names: list[harvest.ImpliedName] | None = None,
    style_candidates: list[nomenclature_style.StyleCandidate] | None = None,
) -> harvest.HarvestResult:
    """Build a harvest result with only the parts a test needs."""
    return harvest.HarvestResult(
        classified=[],
        head_words={},
        implied_names=implied_names or [],
        similar_pairs=similar_pairs or [],
        case_oddities=case_oddities or [],
        informal_candidates=informal_candidates or [],
        style_candidates=style_candidates or [],
    )


class FakeCheck:
    """A GNIS check result with only the fields the row builder reads."""

    def __init__(self, status: str, official_name: str = "", query_name: str = "") -> None:
        self.status = status
        self.query_name = query_name
        self.needs_location_check = False
        record = type("Record", (), {"official_name": official_name, "feature_id": "1"})()
        self.official_matches = [record] if official_name else []
        self.variant_matches = []


def make_existing_row(current_name: str) -> review_writer.ReviewRow:
    """Build a row that is already in the review."""
    return review_writer.ReviewRow("Geographic", current_name, "No change", "GNIS", "MS p. 1", False)


def test_an_informal_name_row_is_unverified_and_gives_the_lowercase_form() -> None:
    candidates = informal_names.find_informal_names([make_item("Hathaway Canyon")], ["Hathaway Canyen"])
    rows = rows_module.build_harvest_rows(make_result(informal_candidates=candidates), LABEL)
    assert len(rows) == 1
    assert rows[0].current_name == "Hathaway Canyon"
    assert rows[0].preferred_name.startswith("NOT VERIFIED: ")
    assert "'Hathaway canyon'" in rows[0].preferred_name
    assert "Close GNIS name: 'Hathaway Canyen'" in rows[0].preferred_name
    assert rows[0].instances == "MS p. 3"
    assert rows[0].needs_change


def test_a_similar_spelling_pair_lists_the_name_that_is_not_in_gnis() -> None:
    in_gnis = make_item("Bower Creek", harvest.LABEL_IN_GNIS, count=2)
    not_in_gnis = make_item("Tower Creek", harvest.LABEL_GEOGRAPHIC, count=9)
    pair = form_comparison.SimilarNamePair(not_in_gnis, in_gnis, 1)
    rows = rows_module.build_harvest_rows(make_result(similar_pairs=[pair]), LABEL)
    assert [row.current_name for row in rows] == ["Tower Creek"]
    assert "'Bower Creek' (2 uses, in GNIS)" in rows[0].preferred_name


def test_a_similar_spelling_pair_lists_the_less_common_name_when_neither_is_in_gnis() -> None:
    common = make_item("K. Hanson", harvest.LABEL_UNCLASSIFIED, count=1)
    rare = make_item("K. Hansen", harvest.LABEL_UNCLASSIFIED, count=1)
    common.phrase.forms["K. Hanson"] = 6
    rows = rows_module.build_harvest_rows(
        make_result(similar_pairs=[form_comparison.SimilarNamePair(common, rare, 1)]), LABEL
    )
    assert [row.current_name for row in rows] == ["K. Hansen"]
    assert "'K. Hanson' (6 uses)" in rows[0].preferred_name


def test_an_unusual_capital_row_names_the_usual_form() -> None:
    oddity = form_comparison.CaseOddity("Old Prairie Road", "Old PRAIRIE Road", {5: 1})
    rows = rows_module.build_harvest_rows(make_result(case_oddities=[oddity]), LABEL)
    assert rows[0].current_name == "Old PRAIRIE Road"
    assert "written elsewhere as 'Old Prairie Road'" in rows[0].preferred_name
    assert rows[0].instances == "MS p. 5"


def test_an_implied_name_that_gnis_lacks_becomes_a_row_and_one_that_it_holds_does_not() -> None:
    missing = harvest.ImpliedName("Buckskin Lake", "list", ["Booth and Buckskin Lakes"], {4: 1})
    missing.check = FakeCheck(gnis_state_checker.STATUS_NOT_IN_GNIS)  # type: ignore[assignment]
    held = harvest.ImpliedName("Booth Lake", "list", ["Booth and Buckskin Lakes"], {4: 1})
    held.check = FakeCheck(gnis_state_checker.STATUS_OFFICIAL, "Booth Lake", "Booth Lake")  # type: ignore[assignment]
    rows = rows_module.build_harvest_rows(make_result(implied_names=[missing, held]), LABEL)
    assert [row.current_name for row in rows] == ["Booth and Buckskin Lakes"]
    assert "'Buckskin Lake' is not in GNIS" in rows[0].preferred_name


def test_a_name_that_already_has_a_row_is_left_out() -> None:
    oddity = form_comparison.CaseOddity("Old Prairie Road", "Old PRAIRIE Road", {5: 1})
    rows = rows_module.build_harvest_rows(
        make_result(case_oddities=[oddity]), LABEL, [make_existing_row("old prairie road")]
    )
    assert rows == []


def test_two_findings_about_one_name_are_merged_into_one_row() -> None:
    candidates = informal_names.find_informal_names([make_item("Tower Creek")], [])
    oddity = form_comparison.CaseOddity("Tower Creek", "Tower Creek", {8: 1})
    rows = rows_module.build_harvest_rows(make_result(informal_candidates=candidates, case_oddities=[oddity]), LABEL)
    assert len(rows) == 1
    assert "not in GNIS" in rows[0].preferred_name
    assert "written elsewhere as" in rows[0].preferred_name
    assert rows[0].preferred_name.count("NOT VERIFIED") == 1
    assert rows[0].source.count("Name harvest") == 2


def test_an_implied_name_that_already_has_a_harvest_row_is_not_listed_again() -> None:
    candidates = informal_names.find_informal_names([make_item("Tower Creek")], [])
    implied = harvest.ImpliedName("Tower Creek", "pair", ["Haskell Lake and Tower Creek"], {4: 1})
    implied.check = FakeCheck(gnis_state_checker.STATUS_NOT_IN_GNIS)  # type: ignore[assignment]
    rows = rows_module.build_harvest_rows(make_result(informal_candidates=candidates, implied_names=[implied]), LABEL)
    assert [row.current_name for row in rows] == ["Tower Creek"]


def test_a_long_list_of_official_names_is_shortened() -> None:
    shortened = rows_module._shorten_name_list("A Lake; B Lake; C Lake; D Lake; E Lake")
    assert shortened == "A Lake; B Lake; C Lake (and 2 more)"
    assert rows_module._shorten_name_list("A Lake; B Lake") == "A Lake; B Lake"


def test_a_style_candidate_row_gives_the_lowercase_form_and_the_sta8_page() -> None:
    candidates = nomenclature_style.find_style_candidates([make_item("Mahomet Aquifer", harvest.LABEL_UNCLASSIFIED)])
    rows = rows_module.build_harvest_rows(make_result(style_candidates=candidates), LABEL)
    assert [row.current_name for row in rows] == ["Mahomet Aquifer"]
    assert rows[0].preferred_name.startswith("NOT VERIFIED: ")
    assert "Write 'Mahomet aquifer'." in rows[0].preferred_name
    assert "p. 69" in rows[0].preferred_name
    assert "STA8 p. 69" in rows[0].source
