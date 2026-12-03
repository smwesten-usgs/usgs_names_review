"""Step 4 of the name harvest: compare the written forms of names with each other.

Two simple checks, both meant to catch most (not all) odd items:

1. **Similar spellings.** Two harvested names that differ by one or two letters ("Old Prairie Road" and
   "Old Prarie Road"), or by an inserted word such as an initial ("Noble Lee Memorial Field" and
   "Noble F. Lee Memorial Field"). Case is ignored, so an ALL-CAPS figure label is compared by spelling
   only. A pair is left out when both names are in GNIS, because then both are real names.
2. **Mixed-case forms.** A known name written with odd capitals ("Haskell lake", "HaSkell Lake").
   ALL-CAPS text is not flagged for case.

Every hit is a candidate for a person to look at. Nothing here is verified.
"""

from __future__ import annotations

import dataclasses
import re
from collections.abc import Iterable, Sequence

from rapidfuzz import process
from rapidfuzz.distance import Levenshtein

from usgs_names_review import document_reader, name_harvest

MAXIMUM_EDIT_DISTANCE: int = 2
MINIMUM_KEY_LENGTH: int = 8
MAXIMUM_DESIGNATOR_LENGTH: int = 2
INITIAL_LENGTH: int = 1
PLACE_LABELS: frozenset[str] = frozenset(
    {name_harvest.LABEL_IN_GNIS, name_harvest.LABEL_GEOGRAPHIC, name_harvest.LABEL_EXTENDS_GNIS}
)
CASE_CHECKED_LABELS: frozenset[str] = frozenset(
    {
        name_harvest.LABEL_IN_GNIS,
        name_harvest.LABEL_GEOGRAPHIC,
        name_harvest.LABEL_EXTENDS_GNIS,
        name_harvest.LABEL_ROAD,
        name_harvest.LABEL_ORGANIZATION,
    }
)
NON_CASE_SENSITIVE_PUNCTUATION: str = ".,;:)]}"

SIMILAR_NAMES_NOTE: str = (
    "Pairs of names that differ by one or two letters, or by an inserted word. Case is ignored. A pair is "
    "left out when both names are in GNIS. One of the two is often a typo, but two different features can "
    "also have close names, so compare each with the source."
)
CASE_ODDITIES_NOTE: str = (
    "A name that is written elsewhere in the usual way, here with unusual capitals. ALL-CAPS text is not "
    "flagged. Names of features are capitalized in running text, so check each against the source."
)


@dataclasses.dataclass
class SimilarNamePair:
    """Two harvested names whose spellings are close.

    Attributes:
        first: The more common of the two names.
        second: The other name.
        edit_distance: Number of single-letter edits between the two comparison keys.
    """

    first: name_harvest.ClassifiedPhrase
    second: name_harvest.ClassifiedPhrase
    edit_distance: int


@dataclasses.dataclass
class CaseOddity:
    """A name written with unusual capitals.

    Attributes:
        usual_form: The usual written form of the name.
        written_form: The odd form found in the text.
        pages: PDF page number to the number of occurrences on that page.
    """

    usual_form: str
    written_form: str
    pages: dict[int, int] = dataclasses.field(default_factory=dict)

    @property
    def total_count(self) -> int:
        """Total number of occurrences."""
        return sum(self.pages.values())


# --- Similar spellings ------------------------------------------------------------------------


def _word_is_short_designator_or_number(word: str) -> bool:
    """True for a digit string, an initial or road letter ("D"), or a number word ("two")."""
    stripped = word.strip(name_harvest.TRAILING_PUNCTUATION)
    return (
        len(stripped) <= MAXIMUM_DESIGNATOR_LENGTH
        or stripped.isdigit()
        or stripped.casefold() in name_harvest.NUMBER_WORDS
    )


def comparison_key(phrase_key: str) -> str:
    """Drop single-letter initials inside a name so "Noble F. Lee" and "Noble Lee" compare as equal.

    A first or final single letter is kept. A final one is a road designator ("County Highway D"), and a first
    one is usually a figure panel letter ("G. Tower Creek"), which is a different problem.
    """
    words = phrase_key.split()
    last_position = len(words) - 1
    kept = [word for position, word in enumerate(words) if position in (0, last_position) or not _is_initial(word)]
    return " ".join(kept)


def _is_initial(word: str) -> bool:
    """True for a single letter (a period was already removed from the comparison key)."""
    return len(word) == INITIAL_LENGTH and word.isalpha()


def differs_only_by_designator(first_key: str, second_key: str) -> bool:
    """True when two names have the same number of words and differ only in short designators or numbers.

    "County Highway D" and "County Highway E", or "Lake One" and "Lake Two", name different features.

    Args:
        first_key: Comparison key of the first name.
        second_key: Comparison key of the second name.

    Returns:
        True if the two should not be reported as spelling variants of each other.
    """
    first_words = first_key.split()
    second_words = second_key.split()
    if len(first_words) != len(second_words):
        return False
    differing = [(a, b) for a, b in zip(first_words, second_words, strict=True) if a != b]
    return bool(differing) and all(
        _word_is_short_designator_or_number(a) and _word_is_short_designator_or_number(b) for a, b in differing
    )


def _is_expected_variation(first_key: str, second_key: str) -> bool:
    """True for pairs that are not spelling variants: designators, plural list forms, and line-break hyphens."""
    if differs_only_by_designator(first_key, second_key):
        return True
    if first_key + "s" == second_key or second_key + "s" == first_key:
        return True  # "Tippecanoe Lake" and "Tippecanoe Lakes" (from "Booth and Tippecanoe Lakes")
    return _without_hyphens(first_key) == _without_hyphens(second_key)  # "Environ-mental", "Water- Resources"


def _without_hyphens(key: str) -> str:
    """Remove hyphens and spaces, so a hyphen at a line break compares equal to the name without it."""
    return re.sub(r"[-\s]", "", key)


def _is_panel_labelled_place(item: name_harvest.ClassifiedPhrase) -> bool:
    """True for a place name that starts with a figure panel letter ("G. Tower Creek")."""
    first_word = item.phrase.key.split()[0]
    return _is_initial(first_word) and item.label in PLACE_LABELS


def find_similar_names(
    classified: Iterable[name_harvest.ClassifiedPhrase],
    maximum_distance: int = MAXIMUM_EDIT_DISTANCE,
) -> list[SimilarNamePair]:
    """Find pairs of harvested names whose spellings are close.

    Args:
        classified: Output of ``name_harvest.classify_phrases``.
        maximum_distance: Largest number of single-letter edits between two comparison keys.

    Returns:
        The pairs, closest first, then most used first. Citations are left out, and so is any pair whose names
        are both in GNIS.
    """
    candidates = [
        item
        for item in classified
        if item.label != name_harvest.LABEL_CITATION
        and len(item.phrase.key) >= MINIMUM_KEY_LENGTH
        and not _is_panel_labelled_place(item)
    ]
    keys = [comparison_key(item.phrase.key) for item in candidates]
    pairs: list[SimilarNamePair] = []
    for first_index, query in enumerate(keys):
        matches = process.extract(query, keys, scorer=Levenshtein.distance, score_cutoff=maximum_distance, limit=None)
        for _matched_key, distance, second_index in matches:
            if second_index <= first_index:
                continue
            first, second = candidates[first_index], candidates[second_index]
            both_in_gnis = first.label == second.label == name_harvest.LABEL_IN_GNIS
            if both_in_gnis or _is_expected_variation(first.phrase.key, second.phrase.key):
                continue
            ordered = sorted((first, second), key=lambda item: -item.phrase.total_count)
            pairs.append(SimilarNamePair(ordered[0], ordered[1], int(distance)))
    pairs.sort(key=lambda pair: (pair.edit_distance, -(pair.first.phrase.total_count + pair.second.phrase.total_count)))
    return pairs


# --- Mixed-case forms -------------------------------------------------------------------------


def _ampersand_read_as_and(text: str) -> str:
    """Return text with each standalone ampersand written as "and"."""
    return " ".join("and" if word == name_harvest.AMPERSAND else word for word in text.split())


def find_case_oddities(
    document: document_reader.ScopedDocument,
    classified: Sequence[name_harvest.ClassifiedPhrase],
) -> list[CaseOddity]:
    """Find known names that are written with unusual capitals.

    Each word sequence in the text is compared, by comparison key, with the harvested names. A sequence whose
    key matches but whose written form was never harvested ("Haskell lake") is reported, unless it is
    ALL-CAPS or entirely lowercase.

    Args:
        document: The scoped document the names were harvested from.
        classified: Output of ``name_harvest.classify_phrases``.

    Returns:
        The odd forms, most used first.
    """
    known: dict[str, name_harvest.ClassifiedPhrase] = {
        item.phrase.key: item for item in classified if item.label in CASE_CHECKED_LABELS
    }
    usual_forms: dict[str, set[str]] = {
        key: {_ampersand_read_as_and(form) for form in item.phrase.forms} for key, item in known.items()
    }
    found: dict[tuple[str, str], CaseOddity] = {}
    for page in document.kept_pages():
        tokens = document.page_text(page.pdf_page).replace("/", " / ").split()
        for start in range(len(tokens)):
            for length in range(name_harvest.MINIMUM_PHRASE_WORDS, name_harvest.MAXIMUM_PHRASE_WORDS + 1):
                window = tokens[start : start + length]
                if len(window) < length:
                    break
                if any(token.endswith(tuple(NON_CASE_SENSITIVE_PUNCTUATION)) for token in window[:-1]):
                    break
                key = name_harvest.normalize_phrase_key(" ".join(window))
                if key not in known:
                    continue
                written = " ".join(
                    name_harvest.strip_possessive(
                        token.strip(name_harvest.LEADING_PUNCTUATION + name_harvest.TRAILING_PUNCTUATION)
                    )
                    for token in window
                )
                written = _ampersand_read_as_and(written)
                if name_harvest.is_all_caps(written) or written == written.casefold() or written[0].islower():
                    continue
                if all(name_harvest.is_all_caps(form) for form in known[key].phrase.forms):
                    continue  # only ALL-CAPS labels were harvested, so there is no usual form to compare with
                if written in usual_forms[key]:
                    continue
                oddity = found.setdefault((key, written), CaseOddity(known[key].phrase.best_form, written))
                oddity.pages[page.pdf_page] = oddity.pages.get(page.pdf_page, 0) + 1
    return sorted(found.values(), key=lambda oddity: (-oddity.total_count, oddity.written_form))


# --- Report -----------------------------------------------------------------------------------


def build_markdown_sections(
    similar_pairs: Sequence[SimilarNamePair],
    case_oddities: Sequence[CaseOddity],
) -> list[str]:
    """Write the form-comparison results as Markdown sections for the harvest report.

    Args:
        similar_pairs: Output of ``find_similar_names``.
        case_oddities: Output of ``find_case_oddities``.

    Returns:
        Zero, one, or two Markdown sections. A check with no hits adds nothing.
    """
    sections: list[str] = []
    if similar_pairs:
        lines = [
            f"## Possible spelling variants ({len(similar_pairs)})",
            "",
            SIMILAR_NAMES_NOTE,
            "",
            "| Name | Count | Pages | Similar name | Count | Pages | Edits |",
            "|---|---:|---|---|---:|---|---:|",
        ]
        for pair in similar_pairs:
            first, second = pair.first.phrase, pair.second.phrase
            lines.append(
                f"| {name_harvest.markdown_cell(first.best_form)} | {first.total_count} "
                f"| {name_harvest.format_pages(first.pages)} "
                f"| {name_harvest.markdown_cell(second.best_form)} | {second.total_count} "
                f"| {name_harvest.format_pages(second.pages)} | {pair.edit_distance} |"
            )
        sections.append("\n".join(lines))
    if case_oddities:
        lines = [
            f"## Names written with unusual capitals ({len(case_oddities)})",
            "",
            CASE_ODDITIES_NOTE,
            "",
            "| Written as | Usual form | Count | Pages |",
            "|---|---|---:|---|",
        ]
        for oddity in case_oddities:
            lines.append(
                f"| {name_harvest.markdown_cell(oddity.written_form)} "
                f"| {name_harvest.markdown_cell(oddity.usual_form)} | {oddity.total_count} "
                f"| {name_harvest.format_pages(oddity.pages)} |"
            )
        sections.append("\n".join(lines))
    return sections
