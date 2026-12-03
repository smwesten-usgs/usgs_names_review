"""Tests for ``form_comparison``: similar spellings and names written with unusual capitals.

Hand-built documents are used, so no PDF or GNIS file is needed.

Run from the repository root::

    python -m pytest -q
"""

from __future__ import annotations

import pathlib

from usgs_names_review import document_reader as reader
from usgs_names_review import form_comparison as comparison
from usgs_names_review import name_harvest as harvest


def make_document(text: str) -> reader.ScopedDocument:
    """Build a one-page ScopedDocument by hand."""
    record = reader.PageRecord(pdf_page=1, printed_page=None, lines=[text], image_count=0, character_count=len(text))
    return reader.ScopedDocument("MS", pathlib.Path("MS.pdf"), [record], None, [])


def classify(text: str, names_in_gnis: frozenset[str] = frozenset()) -> list[harvest.ClassifiedPhrase]:
    """Harvest and classify a text. ``names_in_gnis`` holds lowercase keys treated as official names."""
    head_words = {"lake": "lake", "creek": "creek", "road": "road", "field": "field"}
    phrases = harvest.extract_phrases(make_document(text))
    return harvest.classify_phrases(phrases, head_words, lambda name: name.casefold() in names_in_gnis)


def pair_names(pairs: list[comparison.SimilarNamePair]) -> set[frozenset[str]]:
    """Each pair as a set of the two comparison keys."""
    return {frozenset({pair.first.phrase.key, pair.second.phrase.key}) for pair in pairs}


# --- similar spellings --------------------------------------------------------------------------


def test_a_one_letter_typo_is_paired_with_the_correct_spelling() -> None:
    text = "Old Prairie Road is long. Old Prairie Road ends. OLD PRARIE ROAD is on the map."

    pairs = comparison.find_similar_names(classify(text, frozenset({"old prairie road"})))

    assert frozenset({"old prairie road", "old prarie road"}) in pair_names(pairs)


def test_an_inserted_initial_is_paired() -> None:
    text = "Noble Lee Memorial Field is here. Noble F. Lee Memorial Field is there."

    pairs = comparison.find_similar_names(classify(text))

    assert frozenset({"noble lee memorial field", "noble f lee memorial field"}) in pair_names(pairs)


def test_two_names_that_are_both_in_gnis_are_not_paired() -> None:
    text = "Haskell Lake is large. Haskell Lakes are not. Hazkell Lake is odd."

    pairs = comparison.find_similar_names(classify(text, frozenset({"haskell lake", "hazkell lake"})))

    assert frozenset({"haskell lake", "hazkell lake"}) not in pair_names(pairs)


def test_road_letters_and_number_words_name_different_features() -> None:
    assert comparison.differs_only_by_designator("county highway d", "county highway e")
    assert comparison.differs_only_by_designator("lake one", "lake two")
    assert not comparison.differs_only_by_designator("old prairie road", "old prarie road")
    assert not comparison.differs_only_by_designator("noble lee field", "noble f. lee field")


# --- unusual capitals ---------------------------------------------------------------------------


def test_a_lowercase_head_word_is_flagged() -> None:
    text = "Haskell Lake is large. Haskell Lake is deep. We sampled Haskell lake in May."

    oddities = comparison.find_case_oddities(make_document(text), classify(text, frozenset({"haskell lake"})))

    assert [oddity.written_form for oddity in oddities] == ["Haskell lake"]
    assert oddities[0].usual_form == "Haskell Lake"


def test_all_caps_text_is_not_flagged_for_case() -> None:
    text = "Haskell Lake is large. Haskell Lake is deep. HASKELL LAKE is a map label."

    oddities = comparison.find_case_oddities(make_document(text), classify(text, frozenset({"haskell lake"})))

    assert oddities == []


def test_an_ampersand_form_is_not_a_case_oddity() -> None:
    text = "Land Information & Mapping Department sent data. Land Information and Mapping Department agreed."

    oddities = comparison.find_case_oddities(make_document(text), classify(text))

    assert oddities == []


def test_the_report_sections_are_empty_when_nothing_is_found() -> None:
    assert comparison.build_markdown_sections([], []) == []


def test_the_report_sections_list_each_finding() -> None:
    oddity = comparison.CaseOddity("Haskell Lake", "Haskell lake", {5: 1})

    sections = comparison.build_markdown_sections([], [oddity])

    assert len(sections) == 1
    assert "| Haskell lake | Haskell Lake | 1 | 5 |" in sections[0]


def test_comparison_key_drops_inner_initials_but_keeps_a_final_road_letter() -> None:
    assert comparison.comparison_key("noble f lee field") == "noble lee field"
    assert comparison.comparison_key("county highway d") == "county highway d"


def test_plural_list_forms_and_line_break_hyphens_are_not_spelling_variants() -> None:
    assert comparison._is_expected_variation("tippecanoe lake", "tippecanoe lakes")
    assert comparison._is_expected_variation("bristol environmental services", "bristol environ-mental services")
    assert comparison._is_expected_variation("streamflow routing", "streamflow- routing")
    assert not comparison._is_expected_variation("old prairie road", "old prarie road")


def test_a_name_that_starts_in_lowercase_is_not_a_case_oddity() -> None:
    text = "Hydrology of Haskell Lake is a heading. The hydrology of Haskell Lake is described."

    oddities = comparison.find_case_oddities(make_document(text), classify(text, frozenset({"haskell lake"})))

    assert oddities == []


def test_a_place_name_with_a_figure_panel_letter_is_not_paired_with_the_plain_name() -> None:
    text = "Tower Creek is long. Tower Creek is cold. G. Tower Creek base flow is shown."

    pairs = comparison.find_similar_names(classify(text))

    assert pairs == []
