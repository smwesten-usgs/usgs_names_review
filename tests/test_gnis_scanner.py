"""Tests for gnis_scanner.

A small synthetic GNIS index and hand-built scoped documents are used, so no PDFs or real GNIS
files are needed.

Run from the repository root::

    python -m pytest -q
"""

from __future__ import annotations

import pathlib
import sqlite3

import pytest

from usgs_names_review import document_reader as reader
from usgs_names_review import gnis_scanner as scanner
from usgs_names_review import gnis_state_checker as checker

# feature_id, name, class, county, bgn_date
OFFICIAL_ROWS = [
    (1, "Haskell Lake", "Lake", "Vilas", None),
    (2, "Crawling Stone Lake", "Lake", "Vilas", None),
    (3, "Little Crawling Stone Lake", "Lake", "Vilas", None),
    (4, "Amber Lake", "Lake", "Oneida", "2021-09-09T00:00:00"),
    (5, "Saint Anthony", "Populated Place", "Hennepin", None),
    (6, "Cadillac", "Populated Place", "Wexford", None),
    (7, "Center", "Populated Place", "Outagamie", None),
    (8, "The Spring", "Spring", "Marinette", None),
    (9, "Wildcat Lake", "Lake", "Vilas", None),
    (10, "Jonesdale", "Populated Place", "Iowa", None),
    (11, "Buckskin Lake", "Lake", "Florence", None),
    (12, "Buckskin Lake", "Lake", "Oneida", None),
    (13, "Vilas County", "Civil", "Vilas", None),
]
NAME_ROWS = [(row[0], row[1], 1) for row in OFFICIAL_ROWS] + [(4, "Squaw Lake", 2), (10, "Jones", 2)]
COUNTY_ROWS = [(row[0], row[3], 1) for row in OFFICIAL_ROWS]


@pytest.fixture()
def index(tmp_path: pathlib.Path) -> checker.GnisIndex:
    """Index built from the synthetic names."""
    path = tmp_path / "Gazetteer_WI_GPKG.gpkg"
    connection = sqlite3.connect(path)
    connection.execute(
        "CREATE TABLE DomesticNames (feature_id INTEGER, feature_name TEXT, feature_class TEXT, "
        "county_name TEXT, bgn_date TEXT, bgn_authority_desc TEXT)"
    )
    connection.execute("CREATE TABLE Gaz_Names (feature_id INTEGER, feature_name TEXT, feature_name_official INTEGER)")
    connection.execute("CREATE TABLE Gaz_InCounties (feature_id INTEGER, county_name TEXT, county_sequence INTEGER)")
    connection.executemany("INSERT INTO DomesticNames VALUES (?, ?, ?, ?, ?, NULL)", OFFICIAL_ROWS)
    connection.executemany("INSERT INTO Gaz_Names VALUES (?, ?, ?)", NAME_ROWS)
    connection.executemany("INSERT INTO Gaz_InCounties VALUES (?, ?, ?)", COUNTY_ROWS)
    connection.commit()
    connection.close()
    return checker.GnisIndex.from_geopackage(path, "WI")


def make_document(pages: dict[int, list[str]], excluded: tuple[int, ...] = ()) -> reader.ScopedDocument:
    """Build a ScopedDocument by hand from lines of text per page."""
    records = []
    for number, lines in pages.items():
        record = reader.PageRecord(
            pdf_page=number,
            printed_page=None,
            lines=lines,
            image_count=0,
            character_count=sum(len(line) for line in lines),
        )
        if number in excluded:
            record.excluded_reason = "test"
        records.append(record)
    return reader.ScopedDocument("MS", pathlib.Path("MS.pdf"), records, None, [])


def finding_for(result: scanner.ScanResult, key: str) -> scanner.ScanFinding:
    """Return the finding with a given normalized key."""
    matches = [finding for finding in result.findings if finding.key == key]
    assert len(matches) == 1, f"expected one finding for {key!r}, got {len(matches)}"
    return matches[0]


# --- token helpers ------------------------------------------------------------------------


def test_split_into_tokens_drops_outer_punctuation_and_splits_slashes() -> None:
    tokens = scanner.split_into_tokens('(Haskell Lake), "St. Germain" and Haskell Lake/Tower Creek.')
    # The slash stays as its own token so that no name can match across it.
    assert tokens == ["Haskell", "Lake", "St.", "Germain", "and", "Haskell", "Lake", "/", "Tower", "Creek"]


def test_reads_as_lowercase_prose() -> None:
    assert scanner.reads_as_lowercase_prose("the outlet")
    assert scanner.reads_as_lowercase_prose("The spring")
    assert scanner.reads_as_lowercase_prose("lake creek")
    assert not scanner.reads_as_lowercase_prose("The Spring")
    assert not scanner.reads_as_lowercase_prose("Spring lake")


def test_has_citation_context() -> None:
    assert scanner.has_citation_context(["1985", "reported"])
    assert scanner.has_citation_context(["2020a"])
    assert scanner.has_citation_context(["and", "others"])
    assert not scanner.has_citation_context(["is", "a"])
    assert not scanner.has_citation_context([])


# --- scanning -------------------------------------------------------------------------------


def test_finds_name_wrapped_across_lines_with_punctuation(index: checker.GnisIndex) -> None:
    document = make_document({3: ["Near Haskell", "Lake, (see fig. 1) the creek flows."]})
    result = scanner.scan_document(document, index)
    finding = finding_for(result, "haskell lake")
    assert finding.pages == {3: 1}
    assert finding.spelled_as_official


def test_longest_phrase_wins(index: checker.GnisIndex) -> None:
    document = make_document({3: ["Little Crawling Stone Lake is small. Crawling Stone Lake is big."]})
    result = scanner.scan_document(document, index)
    assert finding_for(result, "little crawling stone lake").total_count == 1
    assert finding_for(result, "crawling stone lake").total_count == 1


def test_slash_separates_names(index: checker.GnisIndex) -> None:
    document = make_document({3: ["The Haskell Lake/Crawling Stone Lake watershed."]})
    result = scanner.scan_document(document, index)
    assert {finding.key for finding in result.findings} == {"haskell lake", "crawling stone lake"}


def test_counts_pages_and_skips_excluded_pages(index: checker.GnisIndex) -> None:
    document = make_document(
        {3: ["Haskell Lake and Haskell Lake."], 4: ["Haskell Lake again."], 5: ["Haskell Lake in references."]},
        excluded=(5,),
    )
    finding = finding_for(scanner.scan_document(document, index), "haskell lake")
    assert finding.pages == {3: 2, 4: 1}
    assert finding.total_count == 3


def test_renamed_feature_found_through_variant_name(index: checker.GnisIndex) -> None:
    document = make_document({3: ["Settlements on Squaw Lake were recorded."]})
    finding = finding_for(scanner.scan_document(document, index), "squaw lake")
    assert finding.check.status == checker.STATUS_VARIANT
    assert finding.check.variant_matches[0].official_name == "Amber Lake"
    assert finding.check.flagged_terms == ["squaw"]


def test_spelling_differences_are_flagged_but_all_caps_is_not(index: checker.GnisIndex) -> None:
    document = make_document({3: ["Haskell lake is shallow.", "HASKELL LAKE", "Haskell Lake drains."]})
    finding = finding_for(scanner.scan_document(document, index), "haskell lake")
    assert finding.spelled_as_official
    assert finding.has_inconsistent_spelling  # "Haskell lake" vs "Haskell Lake"

    caps_only = make_document({3: ["Haskell Lake is shallow.", "HASKELL LAKE"]})
    caps_finding = finding_for(scanner.scan_document(caps_only, index), "haskell lake")
    assert not caps_finding.has_inconsistent_spelling


def test_wrong_case_only_is_not_spelled_as_official(index: checker.GnisIndex) -> None:
    document = make_document({3: ["Haskell lake is shallow."]})
    finding = finding_for(scanner.scan_document(document, index), "haskell lake")
    assert not finding.spelled_as_official


def test_abbreviation_is_flagged_as_different_from_official(index: checker.GnisIndex) -> None:
    document = make_document({3: ["The village of St. Anthony grew."]})
    finding = finding_for(scanner.scan_document(document, index), "saint anthony")
    assert not finding.spelled_as_official
    assert finding.surface_forms == {"St. Anthony": 1}


def test_single_word_name_is_kept_when_capitalized_and_never_lowercase(index: checker.GnisIndex) -> None:
    document = make_document({3: ["Cadillac is a city near the lake."]})
    result = scanner.scan_document(document, index)
    assert finding_for(result, "cadillac").tier == scanner.TIER_SINGLE_WORD


def test_single_word_name_is_suppressed_when_the_lowercase_word_appears(index: checker.GnisIndex) -> None:
    document = make_document({3: ["Center of the lake. The center of the basin."]})
    result = scanner.scan_document(document, index)
    assert result.findings == []
    assert result.suppressed_single_words["Center"] == 1


def test_single_word_in_citation_context_is_suppressed(index: checker.GnisIndex) -> None:
    document = make_document({3: ["Cadillac (1985) reported this. Cadillac and others found more."]})
    result = scanner.scan_document(document, index)
    assert result.findings == []
    assert result.suppressed_single_words["Cadillac"] == 2


def test_single_word_variant_only_is_suppressed(index: checker.GnisIndex) -> None:
    document = make_document({3: ["Jones sampled the water."]})
    result = scanner.scan_document(document, index)
    assert result.findings == []
    assert result.suppressed_single_words["Jones"] == 1


def test_lowercase_prose_phrase_is_suppressed_but_capitalized_name_is_kept(index: checker.GnisIndex) -> None:
    document = make_document({3: ["Water from the spring was cold. The Spring is named on the map."]})
    result = scanner.scan_document(document, index)
    assert result.suppressed_prose["the spring"] == 1
    assert finding_for(result, "the spring").surface_forms == {"The Spring": 1}


def test_phrase_before_a_geologic_rank_word_is_a_geologic_candidate(index: checker.GnisIndex) -> None:
    document = make_document({3: ["The Wildcat Lake Member is till. Wildcat Lake is small."]})
    result = scanner.scan_document(document, index)
    assert result.geologic_candidates["Wildcat Lake Member"] == 1
    assert finding_for(result, "wildcat lake").total_count == 1


def test_counties_narrow_same_name_features(index: checker.GnisIndex) -> None:
    document = make_document({3: ["Buckskin Lake is nearby."]})
    unfiltered = finding_for(scanner.scan_document(document, index), "buckskin lake")
    assert unfiltered.check.needs_location_check
    narrowed = finding_for(scanner.scan_document(document, index, counties=["Florence"]), "buckskin lake")
    assert not narrowed.check.needs_location_check
    assert narrowed.check.counties == ["Florence"]


# --- flagged terms --------------------------------------------------------------------------


def test_flagged_terms_are_found_whether_or_not_they_are_gnis_names() -> None:
    document = make_document({3: ["The old Squaw Creek, and the squaws, are mentioned."], 4: ["A squawk was heard."]})
    hits = scanner.scan_for_flagged_terms(document)
    assert [(hit.term, hit.pdf_page) for hit in hits] == [("squaw", 3), ("squaw", 3)]
    assert "Squaw Creek" in hits[0].snippet


def test_flagged_terms_skip_excluded_pages() -> None:
    document = make_document({3: ["Squaw Lake in the references."]}, excluded=(3,))
    assert scanner.scan_for_flagged_terms(document) == []
