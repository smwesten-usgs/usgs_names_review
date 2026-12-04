"""Harvest step 8: names that Suggestions to Authors (STA8) says should be lowercase or spelled out.

Three small checks run on the harvested phrases. Each result is a candidate for a person to check:

* An aquifer name is informal, so "Aquifer" and "Aquifer System" at the end of a name are lowercase ("Mahomet
  aquifer", "Floridan aquifer system"), except for the place name in front (STA8, p. 69).
* The names of informal geologic events and of the Quaternary climate classification are lowercase ("Wisconsin
  glaciation", "Taconic orogeny", "Tugaloo terrane") (STA8, p. 69).
* A geographic name has no periods, so "Mt." and "Ft." are spelled out as "Mount" and "Fort" (STA8, p. 89, marked
  "under review" in the copy kept in ``reference/``).

STA8 says (p. 70) that the terms of an informal name are lowercase except for the geographic name or other proper
noun. This module lowercases only the term that STA8 names, and leaves the words in front alone.

Run from the repository root::

    python -m pytest -q tests/test_nomenclature_style.py
"""

from __future__ import annotations

import dataclasses
from collections.abc import Iterable, Sequence

from usgs_names_review import name_harvest

AQUIFER_NOTE: str = (
    "Aquifer names are informal, so the term is lowercase except for the place name in front "
    "(Suggestions to Authors, 8th ed., p. 69)."
)
INFORMAL_EVENT_NOTE: str = (
    "Names of informal geologic events and of the Quaternary climate classification are lowercase except for the "
    "place name (Suggestions to Authors, 8th ed., p. 69)."
)
ABBREVIATION_NOTE: str = (
    "A geographic name has no periods, so spell out the abbreviation (Suggestions to Authors, 8th ed., p. 89, "
    "marked under review in our copy)."
)
SOURCE_AQUIFER: str = "Name harvest: style check (STA8 p. 69, aquifer names)"
SOURCE_INFORMAL_EVENT: str = "Name harvest: style check (STA8 p. 69, informal geologic events)"
SOURCE_ABBREVIATION: str = "Name harvest: style check (STA8 p. 89, periods in geographic names)"

# Each rule: the lowercase words that end a name, the note, and the source text for the worksheet.
LOWERCASE_ENDINGS: tuple[tuple[tuple[str, ...], str, str], ...] = (
    (("aquifer", "system"), AQUIFER_NOTE, SOURCE_AQUIFER),
    (("aquifer",), AQUIFER_NOTE, SOURCE_AQUIFER),
    (("glacial", "episode"), INFORMAL_EVENT_NOTE, SOURCE_INFORMAL_EVENT),
    (("interglaciation",), INFORMAL_EVENT_NOTE, SOURCE_INFORMAL_EVENT),
    (("glaciation",), INFORMAL_EVENT_NOTE, SOURCE_INFORMAL_EVENT),
    (("orogeny",), INFORMAL_EVENT_NOTE, SOURCE_INFORMAL_EVENT),
    (("terrane",), INFORMAL_EVENT_NOTE, SOURCE_INFORMAL_EVENT),
)
SPELLED_OUT_ABBREVIATIONS: dict[str, str] = {"Mt.": "Mount", "Ft.": "Fort"}


@dataclasses.dataclass
class StyleCandidate:
    """A name that may need a style change under STA8.

    Attributes:
        item: The classified phrase.
        suggestion: The name with the change made.
        note: The rule, with its STA8 page.
        source: Short source text for the worksheet's Source column.
    """

    item: name_harvest.ClassifiedPhrase
    suggestion: str
    note: str
    source: str


def _lowercase_ending(words: Sequence[str]) -> tuple[list[str], str, str] | None:
    """Lowercase a final term such as "Aquifer System" if it is capitalized and has a name in front of it.

    Args:
        words: The words of a phrase as written.

    Returns:
        The changed words, the note, and the source, or None if no rule applies or nothing would change.
    """
    for ending, note, source in LOWERCASE_ENDINGS:
        count = len(ending)
        if len(words) <= count or tuple(word.casefold() for word in words[-count:]) != ending:
            continue
        lowered = [word.lower() for word in words[-count:]]
        if list(words[-count:]) == lowered:
            return None
        return [*words[:-count], *lowered], note, source
    return None


def _spell_out_abbreviations(words: Sequence[str]) -> list[str] | None:
    """Replace "Mt." and "Ft." with "Mount" and "Fort", or return None if the phrase has neither."""
    if not any(word in SPELLED_OUT_ABBREVIATIONS for word in words):
        return None
    return [SPELLED_OUT_ABBREVIATIONS.get(word, word) for word in words]


def find_style_candidates(classified: Iterable[name_harvest.ClassifiedPhrase]) -> list[StyleCandidate]:
    """Find names that STA8 says should be lowercase or spelled out.

    Args:
        classified: Output of ``name_harvest.classify_phrases``.

    Returns:
        One candidate per phrase, most used first. Citations and ALL-CAPS text are left out.
    """
    candidates: list[StyleCandidate] = []
    for item in classified:
        if item.label == name_harvest.LABEL_CITATION or name_harvest.is_all_caps(item.phrase.best_form):
            continue
        words = item.phrase.best_form.split()
        lowercase_result = _lowercase_ending(words)
        if lowercase_result is not None:
            changed_words, note, source = lowercase_result
            candidates.append(StyleCandidate(item, " ".join(changed_words), note, source))
            continue
        spelled_out = _spell_out_abbreviations(words)
        if spelled_out is not None:
            candidates.append(StyleCandidate(item, " ".join(spelled_out), ABBREVIATION_NOTE, SOURCE_ABBREVIATION))
    candidates.sort(key=lambda candidate: -candidate.item.phrase.total_count)
    return candidates


def build_markdown_section(candidates: Sequence[StyleCandidate]) -> str | None:
    """Write the candidates as a Markdown section for the harvest report.

    Args:
        candidates: Output of ``find_style_candidates``.

    Returns:
        The section, or None if there are no candidates.
    """
    if not candidates:
        return None
    lines = [
        f"## Possible style changes ({len(candidates)})",
        "",
        "Names that Suggestions to Authors (8th ed.) says should be lowercase or spelled out. Each is a candidate "
        "only: check it against the rule in the last column.",
        "",
        "| Written as | Suggested | Count | Pages | Rule |",
        "|---|---|---:|---|---|",
    ]
    for candidate in candidates:
        phrase = candidate.item.phrase
        lines.append(
            f"| {name_harvest.markdown_cell(phrase.best_form)} | {name_harvest.markdown_cell(candidate.suggestion)} "
            f"| {phrase.total_count} | {name_harvest.format_pages(phrase.pages)} "
            f"| {name_harvest.markdown_cell(candidate.note)} |"
        )
    return "\n".join(lines)
