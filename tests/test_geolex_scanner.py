"""Tests for geolex_scanner.

A small hand-built Geolex index and hand-built documents are used, so no cache file or PDF is needed.

Run from the repository root::

    python -m pytest -q
"""

from __future__ import annotations

import pathlib

import pytest

from usgs_names_review import document_reader as reader
from usgs_names_review import geolex_client as geolex
from usgs_names_review import geolex_scanner as scanner


def make_unit(unit_id: int, name: str, usages: list[tuple[str, list[str]]]) -> geolex.GeolexUnit:
    """Build a Geolex unit."""
    return geolex.GeolexUnit(
        unit_id,
        name,
        ("Ordovician",),
        tuple(geolex.GeolexUsage(usage, tuple(states)) for usage, states in usages),
        f"https://example.test/{unit_id}",
    )


@pytest.fixture()
def index() -> geolex.GeolexIndex:
    units = [
        make_unit(
            1, "Oneota", [("Oneota Dolomite of Prairie du Chien Group", ["MN", "WI"]), ("Oneota Formation", ["WI"])]
        ),
        make_unit(2, "Jordan", [("Jordan Sandstone", ["MN", "WI"])]),
        make_unit(3, "Copper Falls", [("Copper Falls Formation", ["WI"])]),
        make_unit(4, "Wildcat Lake", [("Wildcat Lake Member of Copper Falls Formation", ["WI"])]),
        make_unit(5, "Prairie du Chien", [("Prairie du Chien Group", ["MN", "WI"])]),
        make_unit(6, "Shakopee", [("Shakopee Dolomite", ["MN"]), ("Shakopee Formation", ["MN"])]),
    ]
    return geolex.GeolexIndex(units, "2026-12-02T00:00:00+00:00", "test_units.json")


def make_document(pages: dict[int, list[str]]) -> reader.ScopedDocument:
    records = [
        reader.PageRecord(
            pdf_page=number,
            printed_page=None,
            lines=lines,
            image_count=0,
            character_count=sum(len(line) for line in lines),
        )
        for number, lines in pages.items()
    ]
    return reader.ScopedDocument("MS", pathlib.Path("MS.pdf"), records, None, [])


# --- extract_candidates ----------------------------------------------------------------------------


def test_extracts_names_before_rank_words_and_stops_at_lowercase_words() -> None:
    tokens = "the Wildcat Lake Member of the Copper Falls Formation".split()
    assert scanner.extract_candidates(tokens) == [
        ("Wildcat Lake Member", []),
        ("Copper Falls Formation", []),
    ]


def test_keeps_lowercase_particles_inside_a_name() -> None:
    assert scanner.extract_candidates("in the Prairie du Chien Group".split()) == [("Prairie du Chien Group", [])]


def test_drops_sentence_starters() -> None:
    assert scanner.extract_candidates("In Oneota Formation outcrops".split()) == [("Oneota Formation", [])]


def test_strips_capitalized_informal_modifiers_and_reports_them() -> None:
    assert scanner.extract_candidates("the Lower Shakopee Formation".split()) == [("Shakopee Formation", ["Lower"])]


def test_all_caps_labels_end_a_name() -> None:
    assert scanner.extract_candidates("FEET Wildcat Lake Member".split()) == [("Wildcat Lake Member", [])]


def test_lowercase_rock_descriptions_are_not_names() -> None:
    assert scanner.extract_candidates("the fine grained sandstone and a thick formation".split()) == []
    assert scanner.extract_candidates("Formation is exposed".split()) == []


def test_a_rank_word_after_a_lowercase_name_is_kept_when_the_name_is_capitalized() -> None:
    assert scanner.extract_candidates("the Jordan sandstone is".split()) == [("Jordan sandstone", [])]


def test_name_ending_in_a_particle_is_skipped() -> None:
    assert scanner.extract_candidates("Prairie du Group".split()) == []


# --- longest_known_ending --------------------------------------------------------------------------------


def test_longest_known_ending_cuts_off_neighboring_words(index: geolex.GeolexIndex) -> None:
    assert scanner.longest_known_ending("Lake Member The Wildcat Lake Member", index) == "Wildcat Lake Member"
    assert scanner.longest_known_ending("Reservation Oneota Formation", index) == "Oneota Formation"


def test_longest_known_ending_leaves_unknown_names_alone(index: geolex.GeolexIndex) -> None:
    assert scanner.longest_known_ending("Cooper Falls Formation", index) == "Cooper Falls Formation"
    assert scanner.longest_known_ending("Study Group", index) == "Study Group"


# --- scan_geologic_names ----------------------------------------------------------------------------------


def test_scan_checks_each_name_for_the_state(index: geolex.GeolexIndex) -> None:
    document = make_document(
        {
            5: ["Samples from the Oneota Formation and the Jordan sandstone were taken."],
            6: ["The Shakopee Formation overlies Oneota Formation strata."],
        }
    )
    findings = {finding.written: finding for finding in scanner.scan_geologic_names(document, index, "MN")}
    assert findings["Oneota Formation"].check.status == geolex.STATUS_USAGE_DIFFERS
    assert findings["Oneota Formation"].pages == {5: 1, 6: 1}
    assert findings["Jordan sandstone"].check.status == geolex.STATUS_CASE_DIFFERS
    assert findings["Shakopee Formation"].check.status == geolex.STATUS_USAGE_OK


def test_misspelled_name_is_reported_with_the_close_spelling(index: geolex.GeolexIndex) -> None:
    document = make_document({19: ["Sediment of the Cooper Falls Formation was mapped."]})
    finding = scanner.scan_geologic_names(document, index, "WI")[0]
    assert finding.check.status == geolex.STATUS_UNIT_UNKNOWN
    assert finding.check.closest_names == ["Copper Falls"]
    assert finding.tier == scanner.TIER_KNOWN


def test_candidate_with_no_unit_and_no_close_spelling_goes_to_the_low_confidence_tier(
    index: geolex.GeolexIndex,
) -> None:
    document = make_document({3: ["The Study Group met in the spring."]})
    finding = scanner.scan_geologic_names(document, index, "WI")[0]
    assert finding.written == "Study Group"
    assert finding.tier == scanner.TIER_UNKNOWN


def test_modifiers_are_reported_on_the_finding(index: geolex.GeolexIndex) -> None:
    document = make_document({3: ["The Lower Shakopee Formation is dolomite."]})
    finding = scanner.scan_geologic_names(document, index, "MN")[0]
    assert finding.written == "Shakopee Formation"
    assert finding.capitalized_modifiers == ["Lower"]


def test_wrapped_lines_and_neighboring_labels_do_not_hide_a_name(index: geolex.GeolexIndex) -> None:
    document = make_document({22: ["FEET Wildcat Lake", "Member till and debris flow"]})
    finding = scanner.scan_geologic_names(document, index, "WI")[0]
    assert finding.written == "Wildcat Lake Member"
    assert finding.check.status == geolex.STATUS_USAGE_OK
