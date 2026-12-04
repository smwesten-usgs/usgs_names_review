"""Tests for ``nomenclature_style``: names that STA8 says should be lowercase or spelled out.

Classified phrases are built by hand, so no PDF or GNIS file is needed.

Run from the repository root::

    python -m pytest -q tests/test_nomenclature_style.py
"""

from __future__ import annotations

import collections

from usgs_names_review import name_harvest as harvest
from usgs_names_review import nomenclature_style as style


def make_item(written_form: str, label: str = harvest.LABEL_UNCLASSIFIED, count: int = 1) -> harvest.ClassifiedPhrase:
    """Build a classified phrase from one written form, on page 3."""
    phrase = harvest.HarvestedPhrase(
        key=harvest.normalize_phrase_key(written_form),
        forms=collections.Counter({written_form: count}),
        pages={3: count},
    )
    return harvest.ClassifiedPhrase(phrase, label)


def suggestions(items: list[harvest.ClassifiedPhrase]) -> list[str]:
    """The suggested form of each candidate."""
    return [candidate.suggestion for candidate in style.find_style_candidates(items)]


def test_a_capitalized_aquifer_name_is_lowercased_after_the_place_name() -> None:
    assert suggestions([make_item("Unconfined Mahomet Aquifer")]) == ["Unconfined Mahomet aquifer"]


def test_a_capitalized_aquifer_system_is_lowercased_as_a_pair_of_words() -> None:
    assert suggestions([make_item("Cambrian-Ordovician Aquifer System")]) == ["Cambrian-Ordovician aquifer system"]


def test_an_aquifer_name_that_is_already_lowercase_is_left_alone() -> None:
    assert suggestions([make_item("Mahomet aquifer")]) == []


def test_the_bare_term_with_no_name_in_front_is_left_alone() -> None:
    assert suggestions([make_item("Aquifer System")]) == []


def test_informal_geologic_event_names_are_lowercased() -> None:
    items = [make_item("Wisconsin Glaciation"), make_item("Taconic Orogeny"), make_item("Wisconsin Glacial Episode")]
    assert suggestions(items) == ["Wisconsin glaciation", "Taconic orogeny", "Wisconsin glacial episode"]


def test_mt_and_ft_are_spelled_out() -> None:
    items = [make_item("Mt. Simon Sandstone"), make_item("Ft. Atkinson Lake")]
    assert suggestions(items) == ["Mount Simon Sandstone", "Fort Atkinson Lake"]


def test_citations_and_all_caps_text_are_left_out() -> None:
    items = [make_item("Mahomet Aquifer", harvest.LABEL_CITATION), make_item("MAHOMET AQUIFER")]
    assert suggestions(items) == []


def test_candidates_are_ordered_most_used_first_and_carry_the_sta8_page() -> None:
    candidates = style.find_style_candidates(
        [make_item("Mahomet Aquifer", count=1), make_item("Wisconsin Glaciation", count=5)]
    )
    assert [candidate.suggestion for candidate in candidates] == ["Wisconsin glaciation", "Mahomet aquifer"]
    assert "p. 69" in candidates[0].note
    assert "STA8 p. 69" in candidates[0].source


def test_the_markdown_section_is_none_without_candidates_and_lists_each_name_otherwise() -> None:
    assert style.build_markdown_section([]) is None
    section = style.build_markdown_section(style.find_style_candidates([make_item("Mahomet Aquifer")]))
    assert section is not None
    assert "## Possible style changes (1)" in section
    assert "| Mahomet Aquifer | Mahomet aquifer | 1 | 3 |" in section
