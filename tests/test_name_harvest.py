"""Tests for name_harvest.

Hand-built documents and hand-built GNIS records are used, so no PDF or GNIS file is needed.

Run from the repository root::

    python -m pytest -q
"""

from __future__ import annotations

import pathlib
import sqlite3

import pytest

from usgs_names_review import document_reader as reader
from usgs_names_review import gnis_state_checker as checker
from usgs_names_review import name_harvest as harvest


def make_document(pages: dict[int, str]) -> reader.ScopedDocument:
    """Build a ScopedDocument by hand from one string of text per page."""
    records = [
        reader.PageRecord(pdf_page=number, printed_page=None, lines=[text], image_count=0, character_count=len(text))
        for number, text in pages.items()
    ]
    return reader.ScopedDocument("MS", pathlib.Path("MS.pdf"), records, None, [])


def phrases_by_key(text: str) -> dict[str, harvest.HarvestedPhrase]:
    """Extract phrases from a one-page document and index them by key."""
    return {phrase.key: phrase for phrase in harvest.extract_phrases(make_document({1: text}))}


def words_of_runs(text: str) -> list[str]:
    """The cleaned runs found in a text, each joined into one string."""
    return [" ".join(words) for words, _start, _end in harvest.extract_runs_from_text(text)]


# --- extraction ---------------------------------------------------------------------------------


def test_finds_a_capitalized_run_with_its_page_and_count() -> None:
    document = make_document({3: "Water flows into Tower Creek.", 5: "Tower Creek is small. Tower Creek drains."})
    phrase = {item.key: item for item in harvest.extract_phrases(document)}["tower creek"]
    assert phrase.total_count == 3
    assert phrase.pages == {3: 1, 5: 2}
    assert "Tower Creek" in phrase.example


def test_single_capitalized_words_are_not_phrases() -> None:
    assert words_of_runs("Water flows into Wisconsin quickly.") == []


def test_a_sentence_starter_is_not_part_of_the_name() -> None:
    assert words_of_runs("In Tower Creek the flow is low.") == ["Tower Creek"]
    assert words_of_runs("The Haskell Lake outlet is wide.") == ["Haskell Lake"]


def test_connectors_stay_inside_a_run() -> None:
    assert words_of_runs("Studied by the Department of Natural Resources last year.") == [
        "Department of Natural Resources"
    ]
    assert words_of_runs("See Booth and Buckskin Lakes today.") == ["Booth and Buckskin Lakes"]


def test_a_connector_at_the_end_is_dropped() -> None:
    assert words_of_runs("We saw Tower Creek and then left.") == ["Tower Creek"]


def test_a_comma_ends_a_run() -> None:
    assert words_of_runs("Near Tower Creek, Haskell Lake drains.") == ["Tower Creek", "Haskell Lake"]


def test_a_slash_separates_two_names() -> None:
    assert words_of_runs("The Haskell Lake/Tower Creek watershed and Haskell Lake/ Tower Creek.") == [
        "Haskell Lake",
        "Tower Creek",
        "Haskell Lake",
        "Tower Creek",
    ]


def test_tokens_with_digits_break_a_run() -> None:
    assert words_of_runs("Well MW16E Tower Creek flows.") == ["Tower Creek"]


def test_abbreviations_do_not_end_a_run() -> None:
    assert words_of_runs("Saint was written as St. Germain Lake in places.") == ["St. Germain Lake"]
    assert words_of_runs("Work by the U.S. Geological Survey continued.") == ["U.S. Geological Survey"]


def test_a_sentence_ending_period_ends_a_run() -> None:
    assert words_of_runs("It ends at Haskell Lake. Tower Creek begins.") == ["Haskell Lake", "Tower Creek"]


def test_forms_that_differ_only_in_case_share_one_phrase() -> None:
    found = phrases_by_key("Old Prairie Road is long. See OLD PRAIRIE ROAD on the map.")
    assert set(found) == {"old prairie road"}
    assert found["old prairie road"].forms == {"Old Prairie Road": 1, "OLD PRAIRIE ROAD": 1}
    assert found["old prairie road"].best_form == "Old Prairie Road"


def test_possessive_and_punctuation_do_not_change_the_key() -> None:
    assert harvest.normalize_phrase_key("Tower Creek's.") == "tower creek"
    assert harvest.normalize_phrase_key("  TOWER   CREEK ") == "tower creek"


def test_a_year_after_a_run_counts_as_a_citation_hit() -> None:
    found = phrases_by_key("Methods follow Batten and Lidwin (2006) and Batten and Lidwin, 2008. Tower Creek flows.")
    assert found["batten and lidwin"].citation_hits == 2
    assert found["tower creek"].citation_hits == 0


def test_a_year_after_a_connector_is_not_a_citation_hit() -> None:
    found = phrases_by_key("The North American Vertical Datum of 1988 was used.")
    assert found["north american vertical datum"].citation_hits == 0


def test_an_ampersand_joins_the_words_around_it() -> None:
    text = "Data came from the (Vilas County Land Information & Mapping Department). Other data followed."
    assert words_of_runs(text) == ["Vilas County Land Information & Mapping Department"]


def test_an_ampersand_and_the_word_and_give_the_same_key() -> None:
    assert harvest.normalize_phrase_key("Land Information & Mapping") == harvest.normalize_phrase_key(
        "Land Information and Mapping"
    )


def test_both_spellings_of_a_name_are_one_phrase_with_two_forms() -> None:
    found = phrases_by_key(
        "Maps came from the Vilas County Land Information & Mapping Department. "
        "Later maps came from the Vilas County Land Information and Mapping Department."
    )
    phrase = found["vilas county land information and mapping department"]
    assert phrase.total_count == 2
    assert set(phrase.forms) == {
        "Vilas County Land Information & Mapping Department",
        "Vilas County Land Information and Mapping Department",
    }


def test_a_name_joined_by_an_ampersand_is_still_an_organization() -> None:
    assert classify("Vilas County Land Information & Mapping Department").label == harvest.LABEL_ORGANIZATION


def test_an_ampersand_at_the_end_of_a_run_is_dropped() -> None:
    assert words_of_runs("We read Smith & then left.") == []


def test_an_opening_bracket_starts_a_new_name() -> None:
    text = "Lidar (Vilas County Land Information & Mapping Department, 2016) was used."
    assert words_of_runs(text) == ["Vilas County Land Information & Mapping Department"]
    assert words_of_runs("It lies near Haskell Lake (Attig, 1985) in the county.") == ["Haskell Lake"]


# --- cleaning -----------------------------------------------------------------------------------


def test_leading_heading_and_unit_words_are_removed() -> None:
    assert harvest.clean_run(["Package", "Haskell", "Lake"]) == ["Haskell", "Lake"]
    assert harvest.clean_run(["FEET", "FEET", "Wildcat", "Lake"]) == ["Wildcat", "Lake"]


def test_trailing_sentence_starters_are_removed() -> None:
    assert harvest.clean_run(["Streamflow", "Routing", "The"]) == ["Streamflow", "Routing"]


def test_a_trailing_acronym_is_removed_when_it_abbreviates_the_name() -> None:
    assert harvest.clean_run(["Global", "Positioning", "System", "GPS"]) == ["Global", "Positioning", "System"]
    assert harvest.clean_run(["U.S.", "Geological", "Survey", "USGS"]) == ["U.S.", "Geological", "Survey"]
    assert harvest.clean_run(["General-Head", "Boundary", "GHB"]) == ["General-Head", "Boundary"]
    assert harvest.clean_run(["National", "Oceanic", "and", "Atmospheric", "Administration", "NOAA"]) == [
        "National",
        "Oceanic",
        "and",
        "Atmospheric",
        "Administration",
    ]


def test_an_acronym_that_does_not_match_is_kept() -> None:
    assert harvest.clean_run(["Lakeland", "Airport", "NOAA"]) == ["Lakeland", "Airport", "NOAA"]


def test_a_run_that_repeats_itself_is_reduced() -> None:
    assert harvest.clean_run(["Haskell", "Lake", "HASKELL", "LAKE"]) == ["Haskell", "Lake"]


def test_a_run_of_months_is_dropped() -> None:
    assert harvest.clean_run(["August", "and", "November"]) == []


# --- head words ---------------------------------------------------------------------------------


def make_record(name: str, feature_class: str, is_official: bool = True) -> checker.GnisNameRecord:
    return checker.GnisNameRecord(
        feature_id=hash(name) % 100000,
        name=name,
        is_official=is_official,
        official_name=name,
        feature_class=feature_class,
        county_name="",
        counties=(),
        bgn_date="",
        bgn_authority="",
        normalized=name.casefold(),
    )


def make_records() -> list[checker.GnisNameRecord]:
    records = [make_record(f"Name{number} Creek", "Stream") for number in range(50)]
    records += [make_record(f"Place{number} Lake", "Lake") for number in range(45)]
    records += [make_record(f"Fort{number} Washington", "Civil") for number in range(60)]  # a surname, not a type
    records += [make_record(f"Ditch{number} One", "Canal") for number in range(60)]  # a number word
    records += [make_record(f"Rare{number} Brook", "Stream") for number in range(5)]  # too few
    records += [make_record(f"Old{number} Creek", "Stream", is_official=False) for number in range(100)]  # variants
    return records


def test_head_words_come_from_common_last_words_of_natural_features() -> None:
    table = harvest.derive_geographic_head_words(make_records())
    assert table["creek"] == "Stream"
    assert table["lake"] == "Lake"


def test_surnames_number_words_rare_words_and_variants_are_not_head_words() -> None:
    table = harvest.derive_geographic_head_words(make_records())
    assert "washington" not in table
    assert "one" not in table
    assert "brook" not in table


def test_the_supplement_adds_facilities_but_roads_have_their_own_list() -> None:
    table = harvest.build_head_word_table(make_records())
    assert table["airport"] == "supplemental"
    assert table["creek"] == "Stream"
    assert "road" not in table
    assert "road" in harvest.ROAD_NAME_HEAD_WORDS


# --- classification -----------------------------------------------------------------------------

HEAD_WORDS = {"creek": "Stream", "lake": "Lake", "lakes": "Lake", "road": "supplemental", "airport": "supplemental"}
KNOWN_GNIS_NAMES = {"Haskell Lake", "Squirrel River"}


def classify(text: str, citation_hits: int = 0) -> harvest.ClassifiedPhrase:
    """Classify one phrase as written, with a small set of names 'in GNIS'."""
    phrase = harvest.HarvestedPhrase(key=harvest.normalize_phrase_key(text))
    phrase.forms[text] += 1
    phrase.citation_hits = citation_hits
    return harvest.classify_phrase(phrase, HEAD_WORDS, lambda name: name in KNOWN_GNIS_NAMES)


def test_a_name_not_in_gnis_with_a_geographic_head_word_is_a_candidate() -> None:
    result = classify("Tower Creek")
    assert (result.label, result.head_word) == (harvest.LABEL_GEOGRAPHIC, "creek")
    assert classify("Lakeland Airport").label == harvest.LABEL_GEOGRAPHIC


def test_a_name_in_gnis_is_set_aside() -> None:
    assert classify("Haskell Lake").label == harvest.LABEL_IN_GNIS


def test_organizations_are_found_by_head_word() -> None:
    assert classify("Weston Solutions").label == harvest.LABEL_ORGANIZATION
    assert classify("U.S. Geological Survey").label == harvest.LABEL_ORGANIZATION
    assert classify("Wisconsin Department of Natural Resources").label == harvest.LABEL_ORGANIZATION


def test_an_organization_in_a_reference_list_is_still_an_organization() -> None:
    assert classify("Wisconsin Department of Transportation", citation_hits=3).label == harvest.LABEL_ORGANIZATION


def test_systems_and_datums_are_found() -> None:
    assert classify("North American Vertical Datum").label == harvest.LABEL_SYSTEM
    assert classify("UZF Package").label == harvest.LABEL_SYSTEM


def test_tribal_terms_are_flagged_for_a_person() -> None:
    assert classify("LDF Tribe").label == harvest.LABEL_TRIBAL
    assert classify("Tribal Archeologist").label == harvest.LABEL_TRIBAL


def test_geologic_units_are_left_to_the_geolex_scan() -> None:
    assert classify("Wildcat Lake Member").label == harvest.LABEL_GEOLOGIC


def test_a_phrase_followed_by_a_year_is_a_citation() -> None:
    assert classify("Batten and Lidwin", citation_hits=2).label == harvest.LABEL_CITATION


def test_a_pair_of_lakes_is_a_compound_name() -> None:
    result = classify("Booth and Buckskin Lakes")
    assert (result.label, result.head_word) == (harvest.LABEL_COMPOUND, "lakes")


def test_a_pair_of_people_is_not_a_compound_name() -> None:
    assert classify("Carolyn Streiff and Dave Hart").label == harvest.LABEL_UNCLASSIFIED


def test_extra_words_in_front_of_a_gnis_name_send_the_phrase_to_the_list() -> None:
    assert classify("Hydrology of Haskell Lake").label == harvest.LABEL_EXTENDS_GNIS
    assert classify("Haserodt Abstract Haskell Lake").label == harvest.LABEL_EXTENDS_GNIS


def test_extra_words_after_a_gnis_name_are_a_candidate() -> None:
    head_words = {**HEAD_WORDS, "lodge": "supplemental"}
    phrase = harvest.HarvestedPhrase(key="haskell lake lodge")
    phrase.forms["Haskell Lake Lodge"] += 1
    result = harvest.classify_phrase(phrase, head_words, lambda name: name in KNOWN_GNIS_NAMES)
    assert result.label == harvest.LABEL_GEOGRAPHIC


def test_everything_else_is_unclassified() -> None:
    assert classify("Monte Carlo").label == harvest.LABEL_UNCLASSIFIED


# --- roads -------------------------------------------------------------------------------------


def test_a_highway_keeps_its_number_or_letter() -> None:
    assert words_of_runs("We turn onto State Highway 70 near town.") == ["State Highway 70"]
    assert words_of_runs("We turn onto County Highway D near town.") == ["County Highway D"]
    assert words_of_runs("We follow U.S. Highway 51 north.") == ["U.S. Highway 51"]
    assert words_of_runs("We follow Interstate 94 east.") == ["Interstate 94"]
    assert words_of_runs("We follow County Road KK to the lake.") == ["County Road KK"]


def test_a_word_after_a_highway_is_not_a_designator() -> None:
    assert words_of_runs("The State Highway Patrol arrived.") == ["State Highway Patrol"]


def test_a_designator_ends_the_run() -> None:
    assert words_of_runs("COUNTY HIGHWAY D PEACE PIPE LANE") == ["COUNTY HIGHWAY D", "PEACE PIPE LANE"]


def test_glued_all_caps_map_labels_are_split_after_a_road_word() -> None:
    assert words_of_runs("OLD PRARIE ROAD STATE HIGHWAY 70 COUNTY HIGHWAY D") == [
        "OLD PRARIE ROAD",
        "STATE HIGHWAY 70",
        "COUNTY HIGHWAY D",
    ]
    assert words_of_runs("PEACE PIPE LANE HIGHWAY 70") == ["PEACE PIPE LANE", "HIGHWAY 70"]


def test_a_mixed_case_road_name_is_not_split() -> None:
    assert words_of_runs("We drove along Old Prairie Road Northwest of town.") == ["Old Prairie Road Northwest"]


def test_the_designator_letter_i_is_not_taken_for_a_road() -> None:
    assert words_of_runs("We reached County Highway I think.") == ["County Highway"]


def test_roads_get_their_own_label_with_the_deciding_word() -> None:
    assert classify("Old Prairie Road") == harvest.ClassifiedPhrase(
        classify("Old Prairie Road").phrase, harvest.LABEL_ROAD, "road"
    )
    assert classify("Peace Pipe Lane").label == harvest.LABEL_ROAD
    assert classify("State Highway 70").label == harvest.LABEL_ROAD
    assert classify("COUNTY HIGHWAY D").label == harvest.LABEL_ROAD
    assert classify("State Highway 70").head_word == "highway"


def test_a_lake_is_not_a_road_and_a_road_is_not_a_lake() -> None:
    assert classify("Tower Creek").label == harvest.LABEL_GEOGRAPHIC
    assert classify("Lakeland Airport").label == harvest.LABEL_GEOGRAPHIC


# --- a whole document ---------------------------------------------------------------------------


@pytest.fixture()
def gnis_index(tmp_path: pathlib.Path) -> checker.GnisIndex:
    path = tmp_path / "Gazetteer_WI_GPKG.gpkg"
    connection = sqlite3.connect(path)
    connection.execute(
        "CREATE TABLE DomesticNames (feature_id INTEGER, feature_name TEXT, feature_class TEXT, "
        "county_name TEXT, bgn_date TEXT, bgn_authority_desc TEXT)"
    )
    connection.execute("CREATE TABLE Gaz_Names (feature_id INTEGER, feature_name TEXT, feature_name_official INTEGER)")
    connection.execute("CREATE TABLE Gaz_InCounties (feature_id INTEGER, county_name TEXT, county_sequence INTEGER)")
    connection.execute("INSERT INTO DomesticNames VALUES (1, 'Haskell Lake', 'Lake', 'Vilas', NULL, NULL)")
    connection.execute("INSERT INTO Gaz_Names VALUES (1, 'Haskell Lake', 1)")
    connection.execute("INSERT INTO Gaz_InCounties VALUES (1, 'Vilas', 1)")
    connection.commit()
    connection.close()
    return checker.GnisIndex.from_geopackage(path, "WI")


def test_a_small_document_sorts_into_the_expected_labels(gnis_index: checker.GnisIndex) -> None:
    text = (
        "Water drains from Haskell Lake into Tower Creek. Weston Solutions sampled near Old Prairie Road. "
        "Methods follow Batten and Lidwin (2006). The LDF Tribe approved the work."
    )
    classified = harvest.classify_phrases(
        harvest.extract_phrases(make_document({1: text})),
        HEAD_WORDS,
        lambda name: gnis_index.check(name).status != checker.STATUS_NOT_IN_GNIS,
    )
    labels = {item.phrase.best_form: item.label for item in classified}
    assert labels["Haskell Lake"] == harvest.LABEL_IN_GNIS
    assert labels["Tower Creek"] == harvest.LABEL_GEOGRAPHIC
    assert labels["Old Prairie Road"] == harvest.LABEL_ROAD
    assert labels["Weston Solutions"] == harvest.LABEL_ORGANIZATION
    assert labels["Batten and Lidwin"] == harvest.LABEL_CITATION
    assert labels["LDF Tribe"] == harvest.LABEL_TRIBAL


def test_the_index_lists_only_official_records(gnis_index: checker.GnisIndex) -> None:
    records = gnis_index.official_records()
    assert [record.name for record in records] == ["Haskell Lake"]


# --- Markdown report ----------------------------------------------------------------------------


def make_classified(
    text: str, label: str, pages: dict[int, int] | None = None, example: str = ""
) -> harvest.ClassifiedPhrase:
    phrase = harvest.HarvestedPhrase(key=harvest.normalize_phrase_key(text))
    phrase.pages = pages or {3: 1}
    phrase.forms[text] = sum(phrase.pages.values())
    phrase.example = example
    return harvest.ClassifiedPhrase(phrase, label)


def test_markdown_cells_have_no_pipes_or_line_breaks() -> None:
    assert harvest.markdown_cell("a | b\nc") == "a \\| b c"


def test_long_page_lists_are_shortened_with_the_total() -> None:
    assert harvest.format_pages([3, 1, 2]) == "1, 2, 3"
    assert harvest.format_pages(range(1, 13)) == "1, 2, 3, 4, 5, 6, 7, 8, ... (12 pages)"


def test_the_report_has_a_summary_table_and_a_table_for_every_label() -> None:
    report = harvest.build_markdown_report(
        [make_classified("Tower Creek", harvest.LABEL_GEOGRAPHIC, {13: 2, 14: 1}, "flows into Tower Creek near")],
        "report.pdf",
        "WI",
    )
    assert report.startswith("# Name harvest: report.pdf")
    assert "| geographic_not_in_gnis | 1 |" in report
    for label in harvest.REPORT_LABEL_ORDER:
        assert f"## {label} (" in report
    assert "| Tower Creek | 3 | 13, 14 |  | flows into Tower Creek near |" in report


def test_an_empty_label_says_none() -> None:
    report = harvest.build_markdown_report([], "report.pdf", "WI")
    assert report.count("None.") == len(harvest.REPORT_LABEL_ORDER)


def test_other_written_forms_get_their_own_column() -> None:
    phrase = harvest.HarvestedPhrase(key="old prairie road")
    phrase.forms.update({"Old Prairie Road": 2, "OLD PRARIE ROAD": 1})
    phrase.pages = {23: 2, 26: 1}
    report = harvest.build_markdown_report([harvest.ClassifiedPhrase(phrase, harvest.LABEL_GEOGRAPHIC)], "r.pdf", "WI")
    assert "| Old Prairie Road | 3 | 23, 26 | OLD PRARIE ROAD (1) |" in report


def test_every_label_has_a_description() -> None:
    assert set(harvest.REPORT_LABEL_ORDER) <= set(harvest.LABEL_DESCRIPTIONS)


# --- ampersand style flag -----------------------------------------------------------------------


def test_names_written_with_an_ampersand_are_flagged() -> None:
    found = phrases_by_key(
        "Maps came from the Vilas County Land Information & Mapping Department. "
        "Later maps came from the Vilas County Land Information and Mapping Department. Tower Creek flows."
    )
    classified = harvest.classify_phrases(list(found.values()), HEAD_WORDS, lambda name: False)
    flagged = harvest.find_names_with_ampersand(classified)
    assert [item.phrase.key for item in flagged] == ["vilas county land information and mapping department"]


def test_citations_with_an_ampersand_are_not_flagged() -> None:
    phrase = harvest.HarvestedPhrase(key="batten and lidwin", citation_hits=1)
    phrase.forms["Batten & Lidwin"] += 1
    classified = [harvest.classify_phrase(phrase, HEAD_WORDS, lambda name: False)]
    assert harvest.find_names_with_ampersand(classified) == []


def test_the_report_lists_ampersand_names_with_both_counts() -> None:
    phrase = harvest.HarvestedPhrase(key="vilas county land information and mapping department")
    phrase.forms.update(
        {
            "Vilas County Land Information & Mapping Department": 7,
            "Vilas County Land Information and Mapping Department": 4,
        }
    )
    phrase.pages = {19: 11}
    report = harvest.build_markdown_report(
        [harvest.ClassifiedPhrase(phrase, harvest.LABEL_ORGANIZATION, "department")], "r.pdf", "WI"
    )
    assert "## Style flags: names written with an ampersand (1)" in report
    assert "| 7 | 4 | 19 |" in report


def test_the_report_has_no_style_section_without_ampersands() -> None:
    assert "Style flags" not in harvest.build_markdown_report([], "r.pdf", "WI")


# --- step 3: names implied by lists and pairs ---------------------------------------------------

LIST_HEAD_WORDS = {"lake": "Lake", "creek": "Stream", "river": "Stream", "lakes": "Lake"}


def implied_names_in(text: str) -> list[str]:
    """The implied names found in a one-page document, in order of frequency then name."""
    found = harvest.find_implied_names(make_document({1: text}), LIST_HEAD_WORDS)
    return [item.name for item in found]


def test_a_pair_of_lakes_names_both_lakes() -> None:
    assert sorted(implied_names_in("Samples came from Booth and Buckskin Lakes today.")) == [
        "Booth Lake",
        "Buckskin Lake",
    ]


def test_a_comma_list_names_every_lake() -> None:
    names = implied_names_in("Data came from Squirrel, Crawling Stone, Booth, and Buckskin Lakes in May.")
    assert sorted(names) == ["Booth Lake", "Buckskin Lake", "Crawling Stone Lake", "Squirrel Lake"]


def test_an_ampersand_list_works_the_same() -> None:
    assert sorted(implied_names_in("We sampled Booth & Buckskin Lakes.")) == ["Booth Lake", "Buckskin Lake"]


def test_other_plural_heads_are_turned_into_singular_names() -> None:
    assert sorted(implied_names_in("Both the Potomac and James Rivers rose.")) == ["James River", "Potomac River"]


def test_a_sentence_starter_in_front_of_a_list_is_dropped() -> None:
    assert sorted(implied_names_in("In Booth and Buckskin Lakes the water was clear.")) == [
        "Booth Lake",
        "Buckskin Lake",
    ]


def test_unnamed_lakes_are_not_implied_names() -> None:
    assert implied_names_in("Tippecanoe, Jerms, and Unnamed Lakes were simulated.") == ["Jerms Lake", "Tippecanoe Lake"]


def test_a_pair_whose_parts_each_end_in_a_head_word_is_split() -> None:
    found = harvest.find_implied_names(
        make_document({1: "Flow joins Haskell Lake and Tower Creek here."}), LIST_HEAD_WORDS
    )
    assert sorted((item.name, item.kind) for item in found) == [
        ("Haskell Lake", harvest.KIND_PAIR),
        ("Tower Creek", harvest.KIND_PAIR),
    ]


def test_a_pair_with_a_part_that_lacks_a_head_word_is_not_split() -> None:
    assert implied_names_in("Results and Discussion Haskell Lake follows.") == []


def test_people_pairs_are_not_implied_names() -> None:
    assert implied_names_in("Thanks to Carolyn Streiff and Dave Hart for help.") == []


def test_counts_pages_and_sources_are_gathered() -> None:
    document = make_document({3: "See Booth and Buckskin Lakes.", 5: "See also Booth and Buckskin Lakes here."})
    found = {item.name: item for item in harvest.find_implied_names(document, LIST_HEAD_WORDS)}
    assert found["Booth Lake"].total_count == 2
    assert found["Booth Lake"].pages == {3: 1, 5: 1}
    assert found["Booth Lake"].sources == ["Booth and Buckskin Lakes"]


@pytest.fixture()
def renamed_index(tmp_path: pathlib.Path) -> checker.GnisIndex:
    path = tmp_path / "Gazetteer_WI_GPKG.gpkg"
    connection = sqlite3.connect(path)
    connection.execute(
        "CREATE TABLE DomesticNames (feature_id INTEGER, feature_name TEXT, feature_class TEXT, "
        "county_name TEXT, bgn_date TEXT, bgn_authority_desc TEXT)"
    )
    connection.execute("CREATE TABLE Gaz_Names (feature_id INTEGER, feature_name TEXT, feature_name_official INTEGER)")
    connection.execute("CREATE TABLE Gaz_InCounties (feature_id INTEGER, county_name TEXT, county_sequence INTEGER)")
    connection.execute("INSERT INTO DomesticNames VALUES (1, 'Squirrel Lake', 'Lake', 'Oneida', NULL, NULL)")
    connection.execute(
        "INSERT INTO DomesticNames VALUES (2, 'Amber Lake', 'Lake', 'Oneida', '2021-09-09T00:00:00', NULL)"
    )
    connection.execute("INSERT INTO DomesticNames VALUES (3, 'Heron Lake', 'Lake', 'Iowa', NULL, NULL)")
    connection.executemany(
        "INSERT INTO Gaz_Names VALUES (?, ?, ?)",
        [
            (1, "Squirrel Lake", 1),
            (2, "Amber Lake", 1),
            (2, "Squaw Lake", 2),
            (3, "Heron Lake", 1),
            (3, "Squaw Lake", 2),
        ],
    )
    connection.executemany("INSERT INTO Gaz_InCounties VALUES (?, ?, 1)", [(1, "Oneida"), (2, "Oneida"), (3, "Iowa")])
    connection.commit()
    connection.close()
    return checker.GnisIndex.from_geopackage(path, "WI")


def test_implied_names_are_checked_against_gnis(renamed_index: checker.GnisIndex) -> None:
    found = harvest.find_implied_names(make_document({14: "Squirrel and Squaw Lakes drain."}), LIST_HEAD_WORDS)
    harvest.attach_gnis_checks(found, renamed_index)
    summary = {item.name: harvest.describe_gnis_check(item.check) for item in found}
    assert summary["Squirrel Lake"] == ("official", "")
    assert summary["Squaw Lake"] == ("variant name (renamed?)", "Amber Lake; Heron Lake")


def test_counties_narrow_the_renamed_lake(renamed_index: checker.GnisIndex) -> None:
    found = harvest.find_implied_names(make_document({14: "Squirrel and Squaw Lakes drain."}), LIST_HEAD_WORDS)
    harvest.attach_gnis_checks(found, renamed_index, ["Oneida"])
    summary = {item.name: harvest.describe_gnis_check(item.check) for item in found}
    assert summary["Squaw Lake"] == ("variant name (renamed?)", "Amber Lake")


def test_a_name_that_was_not_checked_says_so() -> None:
    assert harvest.describe_gnis_check(None) == ("not checked", "")


def test_the_report_has_a_table_of_implied_names(renamed_index: checker.GnisIndex) -> None:
    found = harvest.find_implied_names(make_document({14: "Squirrel and Squaw Lakes drain."}), LIST_HEAD_WORDS)
    harvest.attach_gnis_checks(found, renamed_index, ["Oneida"])
    report = harvest.build_markdown_report([], "r.pdf", "WI", found)
    assert "## Names implied by lists and pairs (2)" in report
    assert "| Squaw Lake | variant name (renamed?) | Amber Lake | Squirrel and Squaw Lakes | 1 | 14 |" in report


def test_the_report_leaves_out_the_implied_section_when_there_are_none() -> None:
    assert "Names implied by lists" not in harvest.build_markdown_report([], "r.pdf", "WI")


def test_a_package_name_does_not_run_into_the_next_legend_entry() -> None:
    runs = harvest.extract_runs_from_text("Lakes represented with LAK Package Tower Creek represented with SFR2")

    words_per_run = [" ".join(words) for words, _, _ in runs]

    assert "LAK Package" in words_per_run
    assert "Tower Creek" in words_per_run


def test_write_harvest_markdown_refuses_to_replace_a_file_unless_asked(tmp_path: pathlib.Path) -> None:
    empty_result = harvest.HarvestResult([], {}, [], [], [], [])
    output_path = tmp_path / "harvest.md"
    harvest.write_harvest_markdown(empty_result, "report.pdf", "WI", output_path)
    assert output_path.read_text(encoding="utf-8").startswith("# Name harvest: report.pdf")
    with pytest.raises(FileExistsError):
        harvest.write_harvest_markdown(empty_result, "report.pdf", "WI", output_path)
    harvest.write_harvest_markdown(empty_result, "report.pdf", "WI", output_path, overwrite=True)
