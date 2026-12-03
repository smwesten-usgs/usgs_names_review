"""Tests for gnis_state_checker.

A tiny synthetic GeoPackage (plain SQLite with the two tables the checker reads) is built
in a temp folder, so the tests need no network and no real GNIS files.

Run from the repository root::

    python -m pytest -q
"""

from __future__ import annotations

import pathlib
import sqlite3
import zipfile

import pytest

from usgs_names_review import gnis_state_checker as checker

SQUAW_FEATURE_ID = 4
SQUAW_BGN_DATE = "2021-09-09"

# feature_id, name, class, county, bgn_date, bgn_authority
OFFICIAL_ROWS = [
    (1, "Haskell Lake", "Lake", "Vilas", None, None),
    (2, "Buckskin Lake", "Lake", "Florence", None, None),
    (3, "Buckskin Lake", "Lake", "Oneida", None, None),  # also lies in Vilas (see COUNTY_ROWS)
    (SQUAW_FEATURE_ID, "Amber Lake", "Lake", "Oneida", f"{SQUAW_BGN_DATE}T00:00:00", "Board Decision"),
    (5, "Saint Anthony", "Populated Place", "Hennepin", None, None),
    (6, "Stone Lake", "Lake", "Vilas", None, None),
]
# feature_id, county_name, county_sequence
COUNTY_ROWS = [
    (1, "Vilas", 1),
    (2, "Florence", 1),
    (3, "Oneida", 1),
    (3, "Vilas", 2),
    (SQUAW_FEATURE_ID, "Oneida", 1),
    (5, "Hennepin", 1),
    (6, "Vilas", 1),
]
# feature_id, name, official_code (1 = official, 2+ = variant)
NAME_ROWS = [
    (1, "Haskell Lake", 1),
    (2, "Buckskin Lake", 1),
    (3, "Buckskin Lake", 1),
    (SQUAW_FEATURE_ID, "Amber Lake", 1),
    (SQUAW_FEATURE_ID, "Squaw Lake", 2),
    (5, "Saint Anthony", 1),
    (5, "St. Anthony Village", 2),
    (6, "Stone Lake", 1),
]


def build_test_geopackage(path: pathlib.Path) -> pathlib.Path:
    """Create a minimal SQLite file with DomesticNames and Gaz_Names tables.

    Args:
        path: Where to write the file.

    Returns:
        The same path.
    """
    connection = sqlite3.connect(path)
    connection.execute(
        "CREATE TABLE DomesticNames (feature_id INTEGER, feature_name TEXT, feature_class TEXT, "
        "county_name TEXT, bgn_date TEXT, bgn_authority_desc TEXT)"
    )
    connection.execute("CREATE TABLE Gaz_Names (feature_id INTEGER, feature_name TEXT, feature_name_official INTEGER)")
    connection.execute("CREATE TABLE Gaz_InCounties (feature_id INTEGER, county_name TEXT, county_sequence INTEGER)")
    connection.executemany("INSERT INTO DomesticNames VALUES (?, ?, ?, ?, ?, ?)", OFFICIAL_ROWS)
    connection.executemany("INSERT INTO Gaz_Names VALUES (?, ?, ?)", NAME_ROWS)
    connection.executemany("INSERT INTO Gaz_InCounties VALUES (?, ?, ?)", COUNTY_ROWS)
    connection.commit()
    connection.close()
    return path


@pytest.fixture()
def index(tmp_path: pathlib.Path) -> checker.GnisIndex:
    """Index built from the synthetic GeoPackage."""
    geopackage_path = build_test_geopackage(tmp_path / "Gazetteer_WI_GPKG.gpkg")
    return checker.GnisIndex.from_geopackage(geopackage_path, "WI")


# --- name handling ------------------------------------------------------------------


def test_normalize_basic_tidies_case_dashes_periods_and_spaces() -> None:
    assert checker.normalize_basic("  Au  Gres \u2013 Rifle ") == "au gres - rifle"
    assert checker.normalize_basic("Dead Man\u2019s Creek") == "dead man's creek"


def test_normalize_for_match_expands_whole_word_abbreviations_only() -> None:
    assert checker.normalize_for_match("St. Anthony") == "saint anthony"
    assert checker.normalize_for_match("Mt. Simon") == "mount simon"
    assert checker.normalize_for_match("Ft. Snelling") == "fort snelling"
    # "Stone" and "Stillwater" must not be touched.
    assert checker.normalize_for_match("Stone Lake") == "stone lake"


def test_find_flagged_terms() -> None:
    assert checker.find_flagged_terms("Squaw Lake") == ["squaw"]
    assert checker.find_flagged_terms("Haskell Lake") == []


def test_build_s3_key_accepts_lowercase_and_rejects_unknown() -> None:
    assert checker.build_s3_key("wi").endswith("Gazetteer_WI_GPKG.zip")
    with pytest.raises(ValueError):
        checker.build_s3_key("XX")


# --- loading and lookup ---------------------------------------------------------------


def test_load_state_records_skips_duplicate_official_rows(tmp_path: pathlib.Path) -> None:
    geopackage_path = build_test_geopackage(tmp_path / "test.gpkg")
    records = checker.load_state_records(geopackage_path)
    official_count = sum(1 for record in records if record.is_official)
    variant_count = sum(1 for record in records if not record.is_official)
    assert official_count == len(OFFICIAL_ROWS)
    assert variant_count == 2  # "Squaw Lake" and "St. Anthony Village"


def test_official_name_found(index: checker.GnisIndex) -> None:
    result = index.check("Haskell Lake")
    assert result.status == checker.STATUS_OFFICIAL
    assert result.counties == ["Vilas"]
    assert result.feature_classes == ["Lake"]
    assert result.needs_location_check is False


def test_same_name_in_several_counties_needs_location_check(index: checker.GnisIndex) -> None:
    result = index.check("Buckskin Lake")
    assert result.status == checker.STATUS_OFFICIAL
    assert result.counties == ["Florence", "Oneida", "Vilas"]
    assert result.needs_location_check is True


def test_county_filter_uses_every_county_of_a_feature(index: checker.GnisIndex) -> None:
    # Feature 3 has Oneida as its primary county but also lies in Vilas. Filtering on
    # Vilas must still find it, and must leave out the Florence County lake.
    result = index.check("Buckskin Lake", counties=["Vilas"])
    assert [record.feature_id for record in result.official_matches] == [3]
    assert result.counties == ["Oneida", "Vilas"]
    assert result.needs_location_check is False


def test_county_filter_is_case_insensitive(index: checker.GnisIndex) -> None:
    result = index.check("Buckskin Lake", counties=["florence"])
    assert [record.feature_id for record in result.official_matches] == [2]


def test_county_filter_with_no_match_keeps_matches_and_adds_note(index: checker.GnisIndex) -> None:
    result = index.check("Haskell Lake", counties=["Oneida"])
    assert result.status == checker.STATUS_OFFICIAL
    assert any("No match in the requested counties" in note for note in result.notes)


def test_variant_name_reports_official_name_and_decision_date(index: checker.GnisIndex) -> None:
    result = index.check("Squaw Lake")
    assert result.status == checker.STATUS_VARIANT
    assert result.variant_matches[0].official_name == "Amber Lake"
    assert result.variant_matches[0].bgn_date == SQUAW_BGN_DATE
    assert result.flagged_terms == ["squaw"]
    assert any("Amber Lake" in note and SQUAW_BGN_DATE in note for note in result.notes)


def test_county_falls_back_to_primary_when_county_table_has_no_row(tmp_path: pathlib.Path) -> None:
    geopackage_path = build_test_geopackage(tmp_path / "fallback.gpkg")
    connection = sqlite3.connect(geopackage_path)
    connection.execute("DELETE FROM Gaz_InCounties WHERE feature_id = 1")
    connection.commit()
    connection.close()
    result = checker.GnisIndex.from_geopackage(geopackage_path, "WI").check("Haskell Lake")
    assert result.counties == ["Vilas"]


def test_name_not_in_gnis(index: checker.GnisIndex) -> None:
    result = index.check("Tower Creek")
    assert result.status == checker.STATUS_NOT_IN_GNIS
    assert result.official_matches == []
    assert result.counties == []


def test_abbreviation_matches_official_spelling_with_note(index: checker.GnisIndex) -> None:
    result = index.check("St. Anthony")
    assert result.status == checker.STATUS_OFFICIAL
    assert result.official_matches[0].name == "Saint Anthony"
    assert any("Abbreviation expanded" in note for note in result.notes)


def test_provenance_marks_result_as_candidate(index: checker.GnisIndex) -> None:
    result = index.check("Haskell Lake")
    assert checker.CANDIDATE_MARKER in result.provenance
    assert "Gazetteer_WI_GPKG.gpkg" in result.provenance
    assert "sha256=" in result.provenance


def test_summary_row_for_variant(index: checker.GnisIndex) -> None:
    row = checker.to_summary_row(index.check("Squaw Lake"))
    assert row["gnis_status"] == "variant"
    assert row["gnis_official_name"] == "Amber Lake"
    assert row["gnis_bgn_decision_dates"] == SQUAW_BGN_DATE
    assert row["flagged_terms"] == "squaw"
    assert row["needs_location_check"] == "no"


# --- download -------------------------------------------------------------------------


def test_ensure_geopackage_returns_existing_file_without_downloading(tmp_path: pathlib.Path) -> None:
    existing_path = build_test_geopackage(tmp_path / "Gazetteer_WI_GPKG.gpkg")

    def fail_if_called(object_key: str, destination_path: pathlib.Path) -> None:
        raise AssertionError("fetch_function should not be called")

    result_path = checker.ensure_state_geopackage("WI", tmp_path, fetch_function=fail_if_called)
    assert result_path == existing_path


def test_ensure_geopackage_downloads_and_extracts_only_the_gpkg(tmp_path: pathlib.Path) -> None:
    source_gpkg = build_test_geopackage(tmp_path / "source.gpkg")

    def fake_fetch(object_key: str, destination_path: pathlib.Path) -> None:
        with zipfile.ZipFile(destination_path, "w") as archive:
            # A hostile member path must be flattened to a bare file name on extraction.
            archive.write(source_gpkg, arcname="../../evil/Gazetteer_WI_GPKG.gpkg")
            archive.writestr("readme.txt", "ignored")

    data_directory = tmp_path / "data"
    result_path = checker.ensure_state_geopackage(
        "WI", data_directory, fetch_function=fake_fetch, size_function=lambda key: 5 * 1024 * 1024
    )
    assert result_path == data_directory / "Gazetteer_WI_GPKG.gpkg"
    assert result_path.exists()
    assert not (tmp_path.parent / "evil").exists()
    # The extracted file is a usable GeoPackage.
    assert checker.GnisIndex.from_geopackage(result_path, "WI").check("Haskell Lake").status == "official"


def test_ensure_geopackage_raises_when_zip_has_no_gpkg(tmp_path: pathlib.Path) -> None:
    def fake_fetch(object_key: str, destination_path: pathlib.Path) -> None:
        with zipfile.ZipFile(destination_path, "w") as archive:
            archive.writestr("readme.txt", "no data here")

    with pytest.raises(FileNotFoundError):
        checker.ensure_state_geopackage("WI", tmp_path / "data", fetch_function=fake_fetch, size_function=lambda key: 0)


# --- several states -----------------------------------------------------------------------------

# feature_id, name, class, county
WISCONSIN_FEATURES = [
    (10, "Mill Creek", "Stream", "Dane"),
    (20, "Big River", "Stream", "Vilas"),
]
MINNESOTA_FEATURES = [
    (30, "Mill Creek", "Stream", "Hennepin"),
    (20, "Big River", "Stream", "Hennepin"),  # the same river, listed in both state files
]


def build_small_geopackage(path: pathlib.Path, features: list[tuple[int, str, str, str]]) -> pathlib.Path:
    """Write a GNIS-shaped SQLite file holding official names only."""
    connection = sqlite3.connect(path)
    connection.execute(
        "CREATE TABLE DomesticNames (feature_id INTEGER, feature_name TEXT, feature_class TEXT, "
        "county_name TEXT, bgn_date TEXT, bgn_authority_desc TEXT)"
    )
    connection.execute("CREATE TABLE Gaz_Names (feature_id INTEGER, feature_name TEXT, feature_name_official INTEGER)")
    connection.execute("CREATE TABLE Gaz_InCounties (feature_id INTEGER, county_name TEXT, county_sequence INTEGER)")
    for feature_id, name, feature_class, county in features:
        connection.execute(
            "INSERT INTO DomesticNames VALUES (?, ?, ?, ?, NULL, NULL)", (feature_id, name, feature_class, county)
        )
        connection.execute("INSERT INTO Gaz_Names VALUES (?, ?, 1)", (feature_id, name))
        connection.execute("INSERT INTO Gaz_InCounties VALUES (?, ?, 1)", (feature_id, county))
    connection.commit()
    connection.close()
    return path


@pytest.fixture()
def two_state_index(tmp_path: pathlib.Path) -> checker.GnisIndex:
    wisconsin_path = build_small_geopackage(tmp_path / "Gazetteer_WI_GPKG.gpkg", WISCONSIN_FEATURES)
    minnesota_path = build_small_geopackage(tmp_path / "Gazetteer_MN_GPKG.gpkg", MINNESOTA_FEATURES)
    return checker.GnisIndex.from_geopackages({"WI": wisconsin_path, "MN": minnesota_path})


def test_several_state_index_is_labeled_with_every_state(two_state_index: checker.GnisIndex) -> None:
    assert two_state_index.state_code == "MN, WI"


def test_a_name_in_two_states_names_two_features(two_state_index: checker.GnisIndex) -> None:
    result = two_state_index.check("Mill Creek")
    assert result.needs_location_check
    assert {record.feature_id for record in result.official_matches} == {10, 30}
    states_by_feature = {record.feature_id: record.state_codes for record in result.official_matches}
    assert states_by_feature == {10: ("WI",), 30: ("MN",)}


def test_a_feature_listed_in_two_state_files_is_counted_once(two_state_index: checker.GnisIndex) -> None:
    result = two_state_index.check("Big River")
    assert not result.needs_location_check
    assert len(result.official_matches) == 1
    assert result.official_matches[0].state_codes == ("MN", "WI")


def test_provenance_names_every_file(two_state_index: checker.GnisIndex) -> None:
    provenance = two_state_index.check("Mill Creek").provenance
    assert "Gazetteer_WI_GPKG.gpkg" in provenance
    assert "Gazetteer_MN_GPKG.gpkg" in provenance


def test_several_state_index_needs_at_least_one_state() -> None:
    with pytest.raises(ValueError):
        checker.GnisIndex.from_geopackages({})


def test_single_state_records_carry_their_state(tmp_path: pathlib.Path) -> None:
    path = build_small_geopackage(tmp_path / "Gazetteer_WI_GPKG.gpkg", WISCONSIN_FEATURES)
    index = checker.GnisIndex.from_geopackage(path, "wi")
    assert index.check("Mill Creek").official_matches[0].state_codes == ("WI",)


# --- apostrophes (Suggestions to Authors, p. 89) ------------------------------------------------

APOSTROPHE_FEATURES = [
    (40, "Sallys Bend", "Bend", "Dane"),
    (41, "O'Malley Hollow", "Valley", "Dane"),
]


@pytest.fixture()
def apostrophe_index(tmp_path: pathlib.Path) -> checker.GnisIndex:
    path = build_small_geopackage(tmp_path / "Gazetteer_WI_GPKG.gpkg", APOSTROPHE_FEATURES)
    return checker.GnisIndex.from_geopackage(path, "WI")


def test_a_possessive_apostrophe_is_retried_without_it(apostrophe_index: checker.GnisIndex) -> None:
    result = apostrophe_index.check("Sally's Bend")
    assert result.status == checker.STATUS_OFFICIAL
    assert result.official_matches[0].name == "Sallys Bend"
    assert checker.APOSTROPHE_RULE_NOTE in result.notes


def test_a_curly_apostrophe_is_retried_too(apostrophe_index: checker.GnisIndex) -> None:
    result = apostrophe_index.check("Sally\u2019s Bend")
    assert result.official_matches[0].name == "Sallys Bend"


def test_an_apostrophe_that_gnis_keeps_matches_directly(apostrophe_index: checker.GnisIndex) -> None:
    result = apostrophe_index.check("O'Malley Hollow")
    assert result.status == checker.STATUS_OFFICIAL
    assert checker.APOSTROPHE_RULE_NOTE not in result.notes


def test_a_name_with_an_apostrophe_that_is_nowhere_in_gnis_stays_unfound(apostrophe_index: checker.GnisIndex) -> None:
    result = apostrophe_index.check("Fred's Pond")
    assert result.status == checker.STATUS_NOT_IN_GNIS
    assert checker.APOSTROPHE_RULE_NOTE not in result.notes
