"""Tests for draft_review.

A tiny synthetic PDF, a small synthetic GNIS file, and a small hand-built Geolex index stand in
for real data, so nothing is downloaded.

Run from the repository root::

    python -m pytest -q
"""

from __future__ import annotations

import pathlib
import sqlite3

import pymupdf
import pytest
from docx import Document

from usgs_names_review import draft_review as draft
from usgs_names_review import geolex_client as geolex
from usgs_names_review import geolex_scanner, gnis_scanner
from usgs_names_review import gnis_state_checker as checker
from usgs_names_review import review_writer as writer

FONT_SIZE = 11
LINE_SPACING_POINTS = 16
FIRST_LINE_TOP_POINTS = 100
LEFT_MARGIN_POINTS = 72
PAGE_TEXT_LINES = [
    "Haskell Lake drains south toward Crawling Stone Lake.",
    "Squaw Lake is mentioned here, and so are the Squaw Lakes.",
    "Beneath the area lies the Cooper Falls Formation.",
    "Rapid Creek joins the river near Haskell Lake.",
]
# feature_id, name, class, county, bgn_date
OFFICIAL_ROWS = [
    (1, "Haskell Lake", "Lake", "Vilas", None),
    (2, "Crawling Stone Lake", "Lake", "Vilas", None),
    (3, "Amber Lake", "Lake", "Oneida", "2021-09-09T00:00:00"),
    (4, "Rapid Creek", "Stream", "Vilas", None),  # two features share this name
    (5, "Rapid Creek", "Stream", "Oneida", None),
]
NAME_ROWS = [(row[0], row[1], 1) for row in OFFICIAL_ROWS] + [(3, "Squaw Lake", 2)]
COUNTY_ROWS = [(row[0], row[3], 1) for row in OFFICIAL_ROWS]


def make_geopackage(path: pathlib.Path) -> pathlib.Path:
    """Write a small GNIS-shaped SQLite file."""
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
    return path


def make_geolex_index() -> geolex.GeolexIndex:
    """Build a one-unit Geolex index."""
    unit = geolex.GeolexUnit(
        1,
        "Copper Falls",
        ("Precambrian",),
        (geolex.GeolexUsage("Copper Falls Formation", ("WI",)),),
        "https://x.test/1",
    )
    return geolex.GeolexIndex([unit], "2026-12-02T00:00:00+00:00", "test_units.json")


def make_pdf(path: pathlib.Path) -> pathlib.Path:
    """Write a two-page PDF: a title page and a body page."""
    document = pymupdf.open()
    title_page = document.new_page()
    title_page.insert_text((LEFT_MARGIN_POINTS, FIRST_LINE_TOP_POINTS), "Title page", fontsize=FONT_SIZE)
    body_page = document.new_page()
    for line_number, line in enumerate(PAGE_TEXT_LINES):
        top = FIRST_LINE_TOP_POINTS + line_number * LINE_SPACING_POINTS
        body_page.insert_text((LEFT_MARGIN_POINTS, top), line, fontsize=FONT_SIZE)
    document.save(path)
    document.close()
    return path


# --- parsing helpers ----------------------------------------------------------------------------


def test_parse_comma_separated_integers() -> None:
    assert draft.parse_comma_separated_integers("1, 2,3") == (1, 2, 3)
    assert draft.parse_comma_separated_integers("") == ()


def test_parse_comma_separated_integers_rejects_text() -> None:
    with pytest.raises(ValueError):
        draft.parse_comma_separated_integers("1,two")


def test_parse_comma_separated_names_drops_blanks() -> None:
    assert draft.parse_comma_separated_names(" Vilas, Oneida ,,") == ("Vilas", "Oneida")


# --- row builders -------------------------------------------------------------------------------


def test_water_features_are_hydrologic_and_others_geographic() -> None:
    assert draft.category_for_feature_classes(["Lake"]) == draft.CATEGORY_HYDROLOGIC
    assert draft.category_for_feature_classes(["Populated Place", "Stream"]) == draft.CATEGORY_HYDROLOGIC
    assert draft.category_for_feature_classes(["Civil"]) == draft.CATEGORY_GEOGRAPHIC
    assert draft.category_for_feature_classes([]) == draft.CATEGORY_GEOGRAPHIC


def test_flagged_terms_become_one_table_one_row_per_term() -> None:
    hits = [
        gnis_scanner.FlaggedTermHit("squaw", 14, "Squaw Lake is"),
        gnis_scanner.FlaggedTermHit("squaw", 15, "the Squaw Lakes"),
        gnis_scanner.FlaggedTermHit("squaw", 14, "again Squaw"),
    ]
    rows = draft.build_flagged_term_rows(hits, "MS")
    assert len(rows) == 1
    assert rows[0].category == draft.CATEGORY_DEROGATORY
    assert rows[0].needs_change
    assert rows[0].preferred_name.startswith("NOT VERIFIED")
    assert rows[0].instances == "MS pp. 14, 15"


def test_no_flagged_hits_gives_no_rows() -> None:
    assert draft.build_flagged_term_rows([], "MS") == []


def test_scope_bullets_name_the_states_and_counties() -> None:
    text = " ".join(draft.build_scope_bullets(["WI", "IA"], ["Vilas", "Oneida"]))
    assert "IA, WI" in text
    assert "Vilas, Oneida Counties" in text
    assert draft.NOT_COVERED_SCOPE_BULLET in draft.build_scope_bullets(["WI"], [])


def test_scope_explains_shared_names_only_when_ambiguity_is_a_note() -> None:
    as_note = " ".join(draft.build_scope_bullets(["WI"], [], ambiguity_is_finding=False))
    as_finding = " ".join(draft.build_scope_bullets(["WI"], ["Vilas"], ambiguity_is_finding=True))
    assert "share it" in as_note
    assert "share it" not in as_finding


def make_settings(counties: tuple[str, ...]) -> draft.DraftReviewSettings:
    return draft.DraftReviewSettings(
        pdf_path=pathlib.Path("x.pdf"),
        state_codes=("WI",),
        counties=counties,
        skip_pages=(),
        title="t",
        output_path=pathlib.Path("o.docx"),
    )


def test_a_county_list_makes_shared_names_a_finding() -> None:
    assert make_settings(("Vilas",)).ambiguity_is_finding
    assert not make_settings(()).ambiguity_is_finding


def test_state_label_is_sorted_and_uppercase() -> None:
    settings = draft.DraftReviewSettings(pathlib.Path("x.pdf"), ("wi", "IA"), (), (), "t", pathlib.Path("o.docx"))
    assert settings.state_label == "IA, WI"


# --- combining Geolex results across states ---------------------------------------------------


def make_geologic_finding(status: str, state: str, written: str = "Oneota Formation") -> geolex_scanner.GeologicFinding:
    check = geolex.GeolexCheck(
        query_name=written,
        state=state,
        status=status,
        units=[],
        state_usages=[],
        other_states=[],
        closest_names=[],
        notes=[],
        provenance="test",
    )
    return geolex_scanner.GeologicFinding(written, {3: 1}, [], check)


def test_geologic_name_is_accepted_if_any_state_records_the_usage() -> None:
    chosen = draft.choose_best_geologic_findings(
        {
            "IA": [make_geologic_finding(geolex.STATUS_NO_USAGE_FOR_STATE, "IA")],
            "WI": [make_geologic_finding(geolex.STATUS_USAGE_OK, "WI")],
        }
    )
    assert [finding.check.status for finding in chosen] == [geolex.STATUS_USAGE_OK]


def test_when_no_state_records_a_unit_the_label_names_every_state() -> None:
    chosen = draft.choose_best_geologic_findings(
        {
            "IA": [make_geologic_finding(geolex.STATUS_NO_USAGE_FOR_STATE, "IA")],
            "WI": [make_geologic_finding(geolex.STATUS_NO_USAGE_FOR_STATE, "WI")],
        }
    )
    assert chosen[0].check.state == "IA, WI"


def test_a_misspelled_unit_stays_unknown_in_every_state() -> None:
    chosen = draft.choose_best_geologic_findings(
        {
            "IA": [make_geologic_finding(geolex.STATUS_UNIT_UNKNOWN, "IA", "Cooper Falls Formation")],
            "WI": [make_geologic_finding(geolex.STATUS_UNIT_UNKNOWN, "WI", "Cooper Falls Formation")],
        }
    )
    assert len(chosen) == 1
    assert chosen[0].check.status == geolex.STATUS_UNIT_UNKNOWN


def test_summary_lists_both_tables() -> None:
    rows = [
        writer.ReviewRow("Hydrologic", "Squaw Lake", "Amber Lake", "GNIS", "MS p. 2", True),
        writer.ReviewRow("Hydrologic", "Haskell Lake", "No change", "GNIS", "MS p. 2", False),
    ]
    text = "\n".join(draft.summarize_rows(rows))
    assert "Table 1: 1, Table 2: 1" in text
    assert "Squaw Lake -> Amber Lake" in text
    assert "Haskell Lake" in text


# --- the whole run ------------------------------------------------------------------------------


@pytest.fixture()
def run_settings(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> draft.DraftReviewSettings:
    """Settings for a run on the synthetic PDF, with downloads replaced by local test data."""
    geopackage_path = make_geopackage(tmp_path / "Gazetteer_WI_GPKG.gpkg")
    monkeypatch.setattr(checker, "ensure_state_geopackage", lambda state_code, data_directory: geopackage_path)
    monkeypatch.setattr(geolex, "ensure_geolex_cache", lambda *args, **kwargs: tmp_path / "unused.json")
    monkeypatch.setattr(geolex.GeolexIndex, "from_cache", classmethod(lambda cls, path: make_geolex_index()))
    return draft.DraftReviewSettings(
        pdf_path=make_pdf(tmp_path / "report.pdf"),
        state_codes=("WI",),
        counties=("Vilas", "Oneida"),
        skip_pages=(1,),
        title="Test report",
        output_path=tmp_path / "out" / "review.docx",
    )


def test_run_finds_renamed_lake_flagged_term_and_geologic_misspelling(
    run_settings: draft.DraftReviewSettings,
) -> None:
    result = draft.run_draft_review(run_settings)
    rows_by_name = {row.current_name: row for row in result.rows}
    assert rows_by_name["Squaw Lake"].preferred_name.startswith("Amber Lake")
    assert rows_by_name["Haskell Lake"].preferred_name == "No change"
    assert rows_by_name["squaw"].category == draft.CATEGORY_DEROGATORY
    assert "Cooper Falls Formation" in rows_by_name
    assert rows_by_name["Cooper Falls Formation"].needs_change


def test_run_writes_a_word_document_with_the_title(run_settings: draft.DraftReviewSettings) -> None:
    result = draft.run_draft_review(run_settings)
    assert result.output_path == run_settings.output_path
    text = "\n".join(paragraph.text for paragraph in Document(str(result.output_path)).paragraphs)
    assert "Names review: Test report" in text


def test_run_refuses_to_overwrite_unless_asked(run_settings: draft.DraftReviewSettings) -> None:
    draft.run_draft_review(run_settings)
    with pytest.raises(FileExistsError):
        draft.run_draft_review(run_settings)
    draft.run_draft_review(
        draft.DraftReviewSettings(**{**run_settings.__dict__, "overwrite": True})  # same settings, overwrite on
    )


# --- shared names in a whole run -------------------------------------------------------------


def settings_with(run_settings: draft.DraftReviewSettings, **changes: object) -> draft.DraftReviewSettings:
    """Copy settings with some fields changed, writing to a fresh output file name."""
    values = {**run_settings.__dict__, **changes}
    return draft.DraftReviewSettings(**values)


def test_with_counties_a_shared_name_is_a_table_one_finding(run_settings: draft.DraftReviewSettings) -> None:
    result = draft.run_draft_review(run_settings)
    row = {row.current_name: row for row in result.rows}["Rapid Creek"]
    assert row.needs_change
    assert row.preferred_name.startswith("NOT VERIFIED")


def test_without_counties_a_shared_name_is_a_table_two_note(run_settings: draft.DraftReviewSettings) -> None:
    no_county_settings = settings_with(
        run_settings, counties=(), output_path=run_settings.output_path.with_name("b.docx")
    )
    result = draft.run_draft_review(no_county_settings)
    rows = {row.current_name: row for row in result.rows}
    assert not rows["Rapid Creek"].needs_change
    assert "2 features share this name" in rows["Rapid Creek"].source
    assert rows["Squaw Lake"].needs_change  # a rename is still a finding


def test_a_run_over_two_states_counts_features_in_both(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> None:
    wisconsin_path = make_geopackage(tmp_path / "Gazetteer_WI_GPKG.gpkg")
    minnesota_path = build_minnesota_geopackage(tmp_path / "Gazetteer_MN_GPKG.gpkg")
    paths = {"WI": wisconsin_path, "MN": minnesota_path}
    monkeypatch.setattr(checker, "ensure_state_geopackage", lambda state_code, data_directory: paths[state_code])
    monkeypatch.setattr(geolex, "ensure_geolex_cache", lambda *args, **kwargs: tmp_path / "unused.json")
    monkeypatch.setattr(geolex.GeolexIndex, "from_cache", classmethod(lambda cls, path: make_geolex_index()))
    settings = draft.DraftReviewSettings(
        pdf_path=make_pdf(tmp_path / "report.pdf"),
        state_codes=("WI", "MN"),
        counties=(),
        skip_pages=(1,),
        title="Two-state report",
        output_path=tmp_path / "two_state.docx",
    )
    rows = {row.current_name: row for row in draft.run_draft_review(settings).rows}
    assert "3 features share this name" in rows["Rapid Creek"].source
    assert "MN" in rows["Rapid Creek"].source and "WI" in rows["Rapid Creek"].source
    assert rows["Rapid Creek"].source.startswith("GNIS MN, WI state gazetteers")


def build_minnesota_geopackage(path: pathlib.Path) -> pathlib.Path:
    """Write a Minnesota file with one more Rapid Creek, in a county of its own."""
    connection = sqlite3.connect(path)
    connection.execute(
        "CREATE TABLE DomesticNames (feature_id INTEGER, feature_name TEXT, feature_class TEXT, "
        "county_name TEXT, bgn_date TEXT, bgn_authority_desc TEXT)"
    )
    connection.execute("CREATE TABLE Gaz_Names (feature_id INTEGER, feature_name TEXT, feature_name_official INTEGER)")
    connection.execute("CREATE TABLE Gaz_InCounties (feature_id INTEGER, county_name TEXT, county_sequence INTEGER)")
    connection.execute("INSERT INTO DomesticNames VALUES (6, 'Rapid Creek', 'Stream', 'Hennepin', NULL, NULL)")
    connection.execute("INSERT INTO Gaz_Names VALUES (6, 'Rapid Creek', 1)")
    connection.execute("INSERT INTO Gaz_InCounties VALUES (6, 'Hennepin', 1)")
    connection.commit()
    connection.close()
    return path
