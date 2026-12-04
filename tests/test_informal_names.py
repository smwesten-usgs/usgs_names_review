"""Tests for ``informal_names``: capitalized place names that GNIS does not hold.

Classified phrases are built by hand, so no PDF or GNIS file is needed.

Run from the repository root::

    python -m pytest -q tests/test_informal_names.py
"""

from __future__ import annotations

import collections

from usgs_names_review import informal_names as informal
from usgs_names_review import name_harvest as harvest


def make_item(written_form: str, label: str = harvest.LABEL_GEOGRAPHIC, count: int = 1) -> harvest.ClassifiedPhrase:
    """Build a classified phrase from one written form."""
    phrase = harvest.HarvestedPhrase(
        key=harvest.normalize_phrase_key(written_form),
        forms=collections.Counter({written_form: count}),
        pages={3: count},
    )
    return harvest.ClassifiedPhrase(phrase, label, "canyon")


def candidate_forms(candidates: list[informal.InformalNameCandidate]) -> list[str]:
    """The written form of each candidate."""
    return [candidate.item.phrase.best_form for candidate in candidates]


def test_lowercase_head_word_lowercases_only_the_last_word() -> None:
    assert informal.lowercase_head_word("Hathaway Canyon") == "Hathaway canyon"


def test_lowercase_head_word_leaves_a_single_word_alone() -> None:
    assert informal.lowercase_head_word("Canyon") == "Canyon"


def test_a_capitalized_place_name_missing_from_gnis_is_a_candidate() -> None:
    candidates = informal.find_informal_names([make_item("Hathaway Canyon")], [])
    assert candidate_forms(candidates) == ["Hathaway Canyon"]
    assert candidates[0].lowercase_form == "Hathaway canyon"
    assert candidates[0].closest_gnis_name == ""
    assert candidates[0].edit_distance is None


def test_other_labels_are_left_out() -> None:
    items = [
        make_item("Hathaway Canyon", harvest.LABEL_IN_GNIS),
        make_item("County Highway D", harvest.LABEL_ROAD),
        make_item("Noble Lee Memorial Field", harvest.LABEL_UNCLASSIFIED),
    ]
    assert informal.find_informal_names(items, []) == []


def test_plural_list_forms_are_left_out() -> None:
    assert informal.find_informal_names([make_item("Jerms Lakes")], []) == []


def test_a_leading_panel_letter_is_left_out() -> None:
    assert informal.find_informal_names([make_item("G. Tower Creek")], []) == []


def test_unnamed_features_are_left_out() -> None:
    assert informal.find_informal_names([make_item("Unnamed Lake")], []) == []


def test_all_caps_text_is_left_out() -> None:
    assert informal.find_informal_names([make_item("HATHAWAY CANYON")], []) == []


def test_facility_and_municipality_names_are_left_out() -> None:
    items = [make_item("Lakeland Airport"), make_item("Haskell Lake Lodge"), make_item("Rapid City")]
    assert informal.find_informal_names(items, []) == []


def test_a_name_with_an_all_caps_word_is_left_out() -> None:
    assert informal.find_informal_names([make_item("LAK Lake")], []) == []


def test_a_close_gnis_spelling_is_suggested() -> None:
    candidates = informal.find_informal_names([make_item("Hathaway Canyon")], ["Hathaway Canyen", "Bear River"])
    assert candidates[0].closest_gnis_name == "Hathaway Canyen"
    assert candidates[0].edit_distance == 1


def test_a_distant_gnis_name_is_not_suggested() -> None:
    candidates = informal.find_informal_names([make_item("Hathaway Canyon")], ["Bear River Flowage"])
    assert candidates[0].closest_gnis_name == ""


def test_candidates_are_ordered_most_used_first() -> None:
    items = [make_item("Hathaway Canyon", count=1), make_item("Rocky Ridge Canyon", count=5)]
    candidates = informal.find_informal_names(items, [])
    assert candidate_forms(candidates) == ["Rocky Ridge Canyon", "Hathaway Canyon"]


def test_the_section_is_none_when_there_are_no_candidates() -> None:
    assert informal.build_markdown_section([]) is None


def test_the_section_lists_the_name_the_close_name_and_the_example() -> None:
    item = make_item("Hathaway Canyon")
    item.phrase.example = "The Hathaway Canyon trail"
    candidates = informal.find_informal_names([item], ["Hathaway Canyen"])
    section = informal.build_markdown_section(candidates)
    assert section is not None
    assert "## Possible informal names (1)" in section
    assert "| Hathaway Canyon | 1 | 3 | Hathaway Canyen (1) | The Hathaway Canyon trail |" in section
