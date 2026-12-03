"""Tests for review_writer.

The Word file is written to a temp folder and read back with python-docx, so the tests check
what a reviewer would actually open.

Run from the repository root::

    python -m pytest -q
"""

from __future__ import annotations

import datetime
import pathlib
import sqlite3

import pytest
from docx import Document
from docx.enum.section import WD_ORIENT

from usgs_names_review import document_reader as reader
from usgs_names_review import geolex_client as geolex
from usgs_names_review import gnis_state_checker as checker
from usgs_names_review import review_writer as writer

REVIEW_DATE = datetime.date(2026, 12, 2)
STATE_CODE = "WI"


# --- helpers ---------------------------------------------------------------------------


def make_document(label: str, pages: dict[int, str]) -> reader.ScopedDocument:
    """Build a ScopedDocument by hand from page text."""
    records = [
        reader.PageRecord(pdf_page=number, printed_page=None, lines=[text], image_count=0, character_count=len(text))
        for number, text in pages.items()
    ]
    return reader.ScopedDocument(
        label=label, path=pathlib.Path(f"{label}.pdf"), pages=records, printed_page_offset=None, warnings=[]
    )


@pytest.fixture()
def index(tmp_path: pathlib.Path) -> checker.GnisIndex:
    """A small GNIS index with an official name, a renamed feature, and a shared name."""
    path = tmp_path / "Gazetteer_WI_GPKG.gpkg"
    connection = sqlite3.connect(path)
    connection.execute(
        "CREATE TABLE DomesticNames (feature_id INTEGER, feature_name TEXT, feature_class TEXT, "
        "county_name TEXT, bgn_date TEXT, bgn_authority_desc TEXT)"
    )
    connection.execute("CREATE TABLE Gaz_Names (feature_id INTEGER, feature_name TEXT, feature_name_official INTEGER)")
    connection.execute("CREATE TABLE Gaz_InCounties (feature_id INTEGER, county_name TEXT, county_sequence INTEGER)")
    connection.executemany(
        "INSERT INTO DomesticNames VALUES (?, ?, ?, ?, ?, ?)",
        [
            (1, "Haskell Lake", "Lake", "Vilas", None, None),
            (2, "Buckskin Lake", "Lake", "Florence", None, None),
            (3, "Buckskin Lake", "Lake", "Oneida", None, None),
            (4, "Amber Lake", "Lake", "Oneida", "2021-09-09T00:00:00", "Board Decision"),
            (5, "Saint Anthony", "Populated Place", "Hennepin", None, None),
        ],
    )
    connection.executemany(
        "INSERT INTO Gaz_Names VALUES (?, ?, ?)",
        [
            (1, "Haskell Lake", 1),
            (2, "Buckskin Lake", 1),
            (3, "Buckskin Lake", 1),
            (4, "Amber Lake", 1),
            (4, "Squaw Lake", 2),
            (5, "Saint Anthony", 1),
        ],
    )
    connection.executemany(
        "INSERT INTO Gaz_InCounties VALUES (?, ?, ?)",
        [(1, "Vilas", 1), (2, "Florence", 1), (3, "Oneida", 1), (4, "Oneida", 1), (5, "Hennepin", 1)],
    )
    connection.commit()
    connection.close()
    return checker.GnisIndex.from_geopackage(path, STATE_CODE)


def row_for(index: checker.GnisIndex, name: str) -> writer.ReviewRow:
    """Draft a row for a name with fixed category and instances."""
    return writer.draft_row_from_gnis(index.check(name), "Hydrologic", "MS p. 3", STATE_CODE)


# --- format_instances ---------------------------------------------------------------------


def test_format_instances_combines_spellings_per_document() -> None:
    manuscript = make_document("MS", {2: "Lock and Dam 1 is old.", 5: "Lock and Dam Number 1 here."})
    supplement = make_document("SI", {9: "Lock and Dam 1 again."})
    result = writer.format_instances([manuscript, supplement], ["Lock and Dam 1", "Lock and Dam Number 1"])
    assert result == "MS pp. 2, 5; SI p. 9"


def test_format_instances_appends_hand_entered_locations_with_marks() -> None:
    manuscript = make_document("MS", {3: "Haskell Lake is a lake."})
    result = writer.format_instances(
        [manuscript], ["Haskell Lake"], ["MS p. 4 (Figure 1)", "SI p. 14 (Table S3.2, image)"]
    )
    assert result == "MS p. 3; MS p. 4 (Figure 1) [figure]; SI p. 14 (Table S3.2, image)"


def test_format_instances_says_not_found() -> None:
    manuscript = make_document("MS", {3: "Nothing here."})
    assert writer.format_instances([manuscript], ["Tower Creek"]) == writer.NOT_FOUND_TEXT


# --- draft_row_from_gnis -------------------------------------------------------------------


def test_draft_row_no_change_for_exact_official_name(index: checker.GnisIndex) -> None:
    row = row_for(index, "Haskell Lake")
    assert row.needs_change is False
    assert row.preferred_name == writer.NO_CHANGE_TEXT
    assert "Lake, Vilas Co., WI" in row.source


def test_format_counties() -> None:
    assert writer.format_counties([]) == "county unknown"
    assert writer.format_counties(["Vilas"]) == "Vilas Co."
    assert writer.format_counties(["Oneida", "Vilas"]) == "Oneida and Vilas Cos."
    assert writer.format_counties(["Iron", "Oneida", "Vilas"]) == "Iron, Oneida, and Vilas Cos."


def test_draft_row_changes_name_that_differs_in_case_or_abbreviation(index: checker.GnisIndex) -> None:
    lower_case = row_for(index, "haskell lake")
    assert lower_case.needs_change is True
    assert lower_case.preferred_name.startswith("Haskell Lake")
    abbreviation = row_for(index, "St. Anthony")
    assert abbreviation.needs_change is True
    assert abbreviation.preferred_name == "Saint Anthony"


def test_draft_row_for_renamed_feature_flags_term_and_decision_date(index: checker.GnisIndex) -> None:
    row = row_for(index, "Squaw Lake")
    assert row.needs_change is True
    assert row.preferred_name.startswith("Amber Lake")
    assert "potentially derogatory" in row.preferred_name
    assert "2021-09-09" in row.source


def test_draft_row_not_in_gnis_is_not_verified(index: checker.GnisIndex) -> None:
    row = row_for(index, "Tower Creek")
    assert row.needs_change is True
    assert row.preferred_name.startswith(writer.NOT_VERIFIED_PREFIX)


def test_draft_row_for_shared_name_asks_which_feature(index: checker.GnisIndex) -> None:
    row = row_for(index, "Buckskin Lake")
    assert row.needs_change is True
    assert row.preferred_name.startswith(writer.NOT_VERIFIED_PREFIX)
    assert "2 GNIS features share this name" in row.preferred_name
    assert "Florence" in row.source and "Oneida" in row.source


def draft_shared_name_as_note(index: checker.GnisIndex, name: str) -> writer.ReviewRow:
    """Draft a row with ambiguity reported as a note (large study area)."""
    return writer.draft_row_from_gnis(
        index.check(name), "Hydrologic", "MS p. 3", STATE_CODE, ambiguity_is_finding=False
    )


def test_shared_name_spelled_correctly_is_a_table_two_note_in_a_large_area(index: checker.GnisIndex) -> None:
    row = draft_shared_name_as_note(index, "Buckskin Lake")
    assert row.needs_change is False
    assert row.preferred_name == writer.NO_CHANGE_TEXT
    assert "2 features share this name" in row.source
    assert "not checked" in row.source


def test_shared_name_with_wrong_capitalization_still_goes_to_table_one(index: checker.GnisIndex) -> None:
    row = draft_shared_name_as_note(index, "buckskin lake")
    assert row.needs_change is True
    assert row.preferred_name.startswith("Buckskin Lake")


def test_renamed_feature_still_goes_to_table_one_in_a_large_area(index: checker.GnisIndex) -> None:
    row = draft_shared_name_as_note(index, "Squaw Lake")
    assert row.needs_change is True
    assert row.preferred_name.startswith("Amber Lake")


def test_unshared_name_is_unchanged_by_the_ambiguity_setting(index: checker.GnisIndex) -> None:
    assert draft_shared_name_as_note(index, "Haskell Lake").needs_change is False


def test_source_names_every_state_when_several_are_searched(index: checker.GnisIndex) -> None:
    row = writer.draft_row_from_gnis(index.check("Haskell Lake"), "Hydrologic", "MS p. 3", "IA, WI")
    assert row.source.startswith("GNIS IA, WI state gazetteers")


# --- csv and sorting -----------------------------------------------------------------------


def test_load_rows_from_csv(tmp_path: pathlib.Path) -> None:
    csv_path = tmp_path / "rows.csv"
    csv_path.write_text(
        "category,current_name,preferred_name,source,instances,needs_change,extra\n"
        "Geographic,St. Anthony,Saint Anthony,GNIS,MS p. 2,yes,ignored\n"
        "Hydrologic,Haskell Lake,No change,GNIS,,no,\n",
        encoding="utf-8",
    )
    rows = writer.load_rows_from_csv(csv_path)
    assert [row.needs_change for row in rows] == [True, False]
    assert rows[1].instances == writer.NOT_FOUND_TEXT


def test_load_rows_from_csv_rejects_missing_columns(tmp_path: pathlib.Path) -> None:
    csv_path = tmp_path / "bad.csv"
    csv_path.write_text("category,current_name\nGeographic,X\n", encoding="utf-8")
    with pytest.raises(ValueError, match="missing required columns"):
        writer.load_rows_from_csv(csv_path)


def test_sort_rows_by_category_then_name_ignoring_case() -> None:
    rows = [
        writer.ReviewRow("Hydrologic", "tower Creek", "", "", "", True),
        writer.ReviewRow("Geographic", "Vilas County", "", "", "", True),
        writer.ReviewRow("Hydrologic", "Bear River", "", "", "", True),
    ]
    assert [row.current_name for row in writer.sort_rows(rows)] == ["Vilas County", "Bear River", "tower Creek"]


# --- the document -----------------------------------------------------------------------------


def make_content(rows: list[writer.ReviewRow]) -> writer.ReviewContent:
    return writer.ReviewContent(
        title="Hydrology of Haskell Lake",
        documents_description="report.pdf (MS, 92 pages)",
        scope_bullets=["Categories reviewed: geographic and hydrologic."],
        inconsistencies=["Allequash: 'wetland' in the text, 'Lake' on Figure 1."],
        rows=rows,
        review_date=REVIEW_DATE,
    )


SAMPLE_ROWS = [
    writer.ReviewRow(
        "Hydrologic", "Tower Creek", "NOT VERIFIED. No GNIS entry.", "GNIS WI: no match.", "MS pp. 13, 14", True
    ),
    writer.ReviewRow("Geographic", "St. Anthony", "Saint Anthony", "GNIS WI: Populated Place.", "MS p. 2", True),
    writer.ReviewRow("Hydrologic", "Haskell Lake", "No change", "GNIS WI: Lake, Vilas Co.", "MS pp. 4, 13", False),
]


def test_document_layout_and_contents(tmp_path: pathlib.Path) -> None:
    output_path = writer.write_review_document(make_content(SAMPLE_ROWS), tmp_path / "out_names_review.docx")
    docx_file = Document(output_path)

    section = docx_file.sections[0]
    assert section.orientation == WD_ORIENT.LANDSCAPE
    assert section.page_width > section.page_height

    text = "\n".join(paragraph.text for paragraph in docx_file.paragraphs)
    assert "Names review: Hydrology of Haskell Lake" in text
    assert "Reviewer: [name]" in text
    assert "December 02, 2026" in text
    assert writer.DEFAULT_DRAFT_NOTICE in text
    assert "Scope and method" in text
    assert writer.PAGE_NOTE in text
    assert "Allequash" in text
    assert writer.RECONCILIATION_PLACEHOLDER in text

    assert len(docx_file.tables) == 2
    table_one, table_two = docx_file.tables
    assert tuple(cell.text for cell in table_one.rows[0].cells) == writer.TABLE_HEADERS
    # Table 1 holds the two rows that need change, sorted by category then name.
    assert [row.cells[0].text for row in table_one.rows[1:]] == ["St. Anthony", "Tower Creek"]
    assert [row.cells[0].text for row in table_two.rows[1:]] == ["Haskell Lake"]
    # Column order: current, preferred, source, category, instances.
    assert [cell.text for cell in table_one.rows[2].cells] == [
        "Tower Creek",
        "NOT VERIFIED. No GNIS entry.",
        "GNIS WI: no match.",
        "Hydrologic",
        "MS pp. 13, 14",
    ]


def test_empty_table_says_none(tmp_path: pathlib.Path) -> None:
    only_changes = [row for row in SAMPLE_ROWS if row.needs_change]
    output_path = writer.write_review_document(make_content(only_changes), tmp_path / "out.docx")
    docx_file = Document(output_path)
    assert len(docx_file.tables) == 1
    assert "None." in [paragraph.text for paragraph in docx_file.paragraphs]


def test_draft_notice_can_be_left_out(tmp_path: pathlib.Path) -> None:
    content = make_content(SAMPLE_ROWS)
    content.draft_notice = None
    docx_file = Document(writer.write_review_document(content, tmp_path / "out.docx"))
    assert writer.DEFAULT_DRAFT_NOTICE not in "\n".join(p.text for p in docx_file.paragraphs)


def test_existing_file_is_not_overwritten_by_default(tmp_path: pathlib.Path) -> None:
    output_path = tmp_path / "out.docx"
    writer.write_review_document(make_content(SAMPLE_ROWS), output_path)
    with pytest.raises(FileExistsError):
        writer.write_review_document(make_content(SAMPLE_ROWS), output_path)
    writer.write_review_document(make_content(SAMPLE_ROWS), output_path, overwrite=True)


def test_default_output_path_sits_next_to_the_manuscript() -> None:
    manuscript = pathlib.Path("E:/reports/sir20205024.pdf")
    assert writer.default_output_path(manuscript) == pathlib.Path("E:/reports/sir20205024_names_review_worksheet.docx")


# --- draft rows from Geolex ----------------------------------------------------------------------------------


def _geolex_index() -> geolex.GeolexIndex:
    def unit(unit_id: int, name: str, usages: list[tuple[str, list[str]]]) -> geolex.GeolexUnit:
        return geolex.GeolexUnit(
            unit_id,
            name,
            ("Ordovician",),
            tuple(geolex.GeolexUsage(text, tuple(states)) for text, states in usages),
            f"https://example.test/{unit_id}",
        )

    units = [
        unit(1, "Oneota", [("Oneota Dolomite of Prairie du Chien Group", ["MN"]), ("Oneota Formation", ["WI"])]),
        unit(2, "Jordan", [("Jordan Sandstone", ["MN"])]),
        unit(3, "Wonewoc", [("Wonewoc Formation", ["IA", "WI"])]),
        unit(4, "Copper Falls", [("Copper Falls Formation", ["WI"])]),
        unit(5, "Shakopee", [("Shakopee Formation", ["MN"])]),
    ]
    return geolex.GeolexIndex(units, "2026-12-02T00:00:00+00:00", "test.json")


def geolex_row(name: str, state: str, modifiers: tuple[str, ...] = ()) -> writer.ReviewRow:
    result = _geolex_index().check_unit(name, state)
    return writer.draft_row_from_geolex(result, "MS p. 5", modifiers)


def test_geolex_row_no_change_when_the_usage_is_recorded_for_the_state() -> None:
    row = geolex_row("Jordan Sandstone", "MN")
    assert (row.needs_change, row.preferred_name, row.category) == (False, writer.NO_CHANGE_TEXT, "Geologic")
    assert "Jordan Sandstone" in row.source and "https://example.test/2" in row.source


def test_geolex_row_gives_the_state_usage_when_the_written_form_differs() -> None:
    row = geolex_row("Oneota Formation", "MN")
    assert row.needs_change is True
    assert row.preferred_name == "Oneota Dolomite"
    assert "Oneota Dolomite of Prairie du Chien Group" in row.source


def test_geolex_row_corrects_capitalization() -> None:
    row = geolex_row("Jordan sandstone", "MN")
    assert row.needs_change is True
    assert row.preferred_name == "Jordan Sandstone"


def test_geolex_row_is_not_verified_when_the_state_has_no_usage() -> None:
    row = geolex_row("Wonewoc Formation", "MN")
    assert row.needs_change is True
    assert row.preferred_name.startswith(writer.NOT_VERIFIED_PREFIX)
    assert "IA, WI" in row.preferred_name


def test_geolex_row_suggests_the_close_spelling_for_an_unknown_unit() -> None:
    row = geolex_row("Cooper Falls Formation", "WI")
    assert row.needs_change is True
    assert row.preferred_name.startswith(writer.NOT_VERIFIED_PREFIX)
    assert "Copper Falls Formation" in row.preferred_name


def test_geolex_row_unknown_unit_without_close_spelling() -> None:
    row = geolex_row("Zzyzx Formation", "WI")
    assert row.preferred_name == f"{writer.NOT_VERIFIED_PREFIX}. No Geolex unit has this name."


def test_geolex_row_lowercases_capitalized_informal_modifiers() -> None:
    row = geolex_row("Shakopee Formation", "MN", modifiers=("Lower",))
    assert row.current_name == "Lower Shakopee Formation"
    assert row.preferred_name.startswith("lower Shakopee Formation")
    assert row.needs_change is True


def test_geolex_row_short_form_needs_no_change() -> None:
    row = geolex_row("Jordan", "MN")
    assert row.needs_change is False
    assert row.preferred_name.startswith(writer.NO_CHANGE_TEXT)


# --- style rules from Suggestions to Authors ----------------------------------------------------


def make_style_index(tmp_path: pathlib.Path) -> checker.GnisIndex:
    path = tmp_path / "Gazetteer_WA_GPKG.gpkg"
    connection = sqlite3.connect(path)
    connection.execute(
        "CREATE TABLE DomesticNames (feature_id INTEGER, feature_name TEXT, feature_class TEXT, "
        "county_name TEXT, bgn_date TEXT, bgn_authority_desc TEXT)"
    )
    connection.execute("CREATE TABLE Gaz_Names (feature_id INTEGER, feature_name TEXT, feature_name_official INTEGER)")
    connection.execute("CREATE TABLE Gaz_InCounties (feature_id INTEGER, county_name TEXT, county_sequence INTEGER)")
    for feature_id, name, feature_class, county in (
        (50, "Mount Saint Helens", "Summit", "Skamania"),
        (51, "Sallys Bend", "Bend", "Dane"),
    ):
        connection.execute(
            "INSERT INTO DomesticNames VALUES (?, ?, ?, ?, NULL, NULL)", (feature_id, name, feature_class, county)
        )
        connection.execute("INSERT INTO Gaz_Names VALUES (?, ?, 1)", (feature_id, name))
        connection.execute("INSERT INTO Gaz_InCounties VALUES (?, ?, 1)", (feature_id, county))
    connection.commit()
    connection.close()
    return checker.GnisIndex.from_geopackage(path, "WA")


def test_mount_st_helens_is_the_one_saint_that_stays_abbreviated(tmp_path: pathlib.Path) -> None:
    index = make_style_index(tmp_path)
    row = writer.draft_row_from_gnis(index.check("Mount St. Helens"), "Geographic", "MS p. 3", "WA")
    assert row.needs_change is False
    assert row.preferred_name == writer.NO_CHANGE_TEXT
    assert "one exception" in row.source


def test_other_abbreviated_saints_are_still_flagged(tmp_path: pathlib.Path) -> None:
    index = make_style_index(tmp_path)
    row = writer.draft_row_from_gnis(index.check("Mt. St. Helens"), "Geographic", "MS p. 3", "WA")
    assert row.needs_change is True
    assert row.preferred_name == "Mount Saint Helens"


def test_a_possessive_apostrophe_gets_the_corrected_name_and_the_rule(tmp_path: pathlib.Path) -> None:
    index = make_style_index(tmp_path)
    row = writer.draft_row_from_gnis(index.check("Sally's Bend"), "Geographic", "MS p. 3", "WA")
    assert row.needs_change is True
    assert row.preferred_name == "Sallys Bend"
    assert "possessive apostrophes are not used" in row.source
