"""Harvest step 5: capitalized place names that GNIS does not hold, which may be informal names.

Suggestions to Authors of the Reports of the U.S. Geological Survey, 8th edition (STA8, p. 88), says that a
name not officially recognized by the U.S. Board on Geographic Names is informal and is not capitalized
("Hathaway canyon" is informal; "Hathaway Creek canyon" is acceptable).

This module takes the phrases that the harvest labeled ``geographic_not_in_gnis`` and offers, for each one:

* a lowercase form of the head word, if the name turns out to be informal, and
* the closest GNIS official name (within a small edit distance), if one exists, since the phrase may then be a
  misspelling of an official name.

The code cannot tell an informal name from an official name that GNIS lacks. Every item is a candidate for a
person to check.

Run from the repository root::

    python -m pytest -q tests/test_informal_names.py
"""

from __future__ import annotations

import dataclasses
from collections.abc import Iterable, Sequence

from rapidfuzz import process
from rapidfuzz.distance import Levenshtein

from usgs_names_review import name_harvest

MAXIMUM_EDIT_DISTANCE: int = 2
MINIMUM_KEY_LENGTH: int = 8
INITIAL_LENGTH: int = 1
STA8_INFORMAL_NAME_PAGE: int = 88

# Last words of names of businesses, facilities, and municipalities. These are proper names that stay
# capitalized, and the Board on Geographic Names is not their authority, so the informal-name rule is not applied.
FACILITY_HEAD_WORDS: frozenset[str] = frozenset(
    {
        "airport", "campground", "church", "city", "field", "hospital", "hotel", "inn",
        "lodge", "marina", "motel", "resort", "school", "village",
    }
)  # fmt: skip

INFORMAL_NAMES_NOTE: str = (
    "Suggestions to Authors (8th ed., p. 88) capitalizes only names that the U.S. Board on Geographic Names has "
    "officially recognized. Each name below is capitalized in the document but is not in GNIS. It may be an "
    "informal name (write it in lowercase, or accept it as informal), an official name that GNIS lacks, or a "
    "misspelling of an official name (shown in the last column). Names of businesses and facilities (lodges, "
    "airports, fields, cities) are left out because they are proper names. Check each against the source."
)


@dataclasses.dataclass
class InformalNameCandidate:
    """A capitalized place name that GNIS does not hold.

    Attributes:
        item: The classified phrase (label ``geographic_not_in_gnis``).
        lowercase_form: The written name with its head word in lowercase ("Hathaway canyon").
        closest_gnis_name: The closest GNIS official name within the edit-distance limit, or an empty string.
        edit_distance: Single-letter edits between the phrase and ``closest_gnis_name``, or None if there is none.
    """

    item: name_harvest.ClassifiedPhrase
    lowercase_form: str
    closest_gnis_name: str = ""
    edit_distance: int | None = None


def lowercase_head_word(written_form: str) -> str:
    """Write a name with its last word (the head word) in lowercase.

    Args:
        written_form: A name as written, for example ``"Hathaway Canyon"``.

    Returns:
        The name with the last word lowercased, for example ``"Hathaway canyon"``.
    """
    words = written_form.split()
    if len(words) < name_harvest.MINIMUM_PHRASE_WORDS:
        return written_form
    return " ".join([*words[:-1], words[-1].lower()])


def _is_candidate(item: name_harvest.ClassifiedPhrase) -> bool:
    """True if a phrase is a whole, single-name place phrase that the informal-name rule applies to."""
    if item.label != name_harvest.LABEL_GEOGRAPHIC:
        return False
    key_words = item.phrase.key.split()
    if len(key_words[0]) == INITIAL_LENGTH:
        return False  # a figure panel letter in front ("G. Tower Creek")
    if key_words[-1] in name_harvest.PLURAL_LIST_HEADS:
        return False  # "Jerms Lakes": step 3 checks the names it implies
    if key_words[0] in name_harvest.IMPLIED_NAME_SKIPPED_WORDS:
        return False  # "Unnamed Lake"
    if key_words[-1] in FACILITY_HEAD_WORDS:
        return False  # "Lakeland Airport": a facility, not a geographic feature
    written_words = item.phrase.best_form.split()
    return not any(name_harvest.is_all_caps(word) for word in written_words)  # "LAK Lake": a label, not a place


def find_informal_names(
    classified: Iterable[name_harvest.ClassifiedPhrase],
    gnis_official_names: Sequence[str],
    maximum_distance: int = MAXIMUM_EDIT_DISTANCE,
) -> list[InformalNameCandidate]:
    """Find capitalized place names that are missing from GNIS.

    Args:
        classified: Output of ``name_harvest.classify_phrases``.
        gnis_official_names: GNIS official names for the states searched (used to suggest a close spelling).
        maximum_distance: Largest edit distance for a close GNIS spelling to be suggested.

    Returns:
        One candidate per qualifying phrase, most used first. Plural list forms, names that start with a panel
        letter or with "Unnamed", and ALL-CAPS text are left out.
    """
    gnis_keys = [name_harvest.normalize_phrase_key(name) for name in gnis_official_names]
    candidates: list[InformalNameCandidate] = []
    for item in classified:
        if not _is_candidate(item):
            continue
        candidate = InformalNameCandidate(item, lowercase_head_word(item.phrase.best_form))
        if len(item.phrase.key) >= MINIMUM_KEY_LENGTH and gnis_keys:
            match = process.extractOne(
                item.phrase.key, gnis_keys, scorer=Levenshtein.distance, score_cutoff=maximum_distance
            )
            if match is not None:
                _matched_key, distance, index = match
                candidate.closest_gnis_name = gnis_official_names[index]
                candidate.edit_distance = int(distance)
        candidates.append(candidate)
    candidates.sort(key=lambda candidate: -candidate.item.phrase.total_count)
    return candidates


def build_markdown_section(candidates: Sequence[InformalNameCandidate]) -> str | None:
    """Write the candidates as a Markdown section for the harvest report.

    Args:
        candidates: Output of ``find_informal_names``.

    Returns:
        The section, or None if there are no candidates.
    """
    if not candidates:
        return None
    lines = [
        f"## Possible informal names ({len(candidates)})",
        "",
        INFORMAL_NAMES_NOTE,
        "",
        "| Written as | Count | Pages | Close GNIS name | Example |",
        "|---|---:|---|---|---|",
    ]
    for candidate in candidates:
        phrase = candidate.item.phrase
        close_name = f"{candidate.closest_gnis_name} ({candidate.edit_distance})" if candidate.closest_gnis_name else ""
        example = phrase.example[: name_harvest.MARKDOWN_EXAMPLE_CHARACTERS]
        lines.append(
            f"| {name_harvest.markdown_cell(phrase.best_form)} | {phrase.total_count} "
            f"| {name_harvest.format_pages(phrase.pages)} | {name_harvest.markdown_cell(close_name)} "
            f"| {name_harvest.markdown_cell(example)} |"
        )
    return "\n".join(lines)
