"""Find geologic unit names in a scoped document and check them against Geolex.

``geolex_client`` checks a name someone gives it. This module finds the names. It looks for a rank
word (Formation, Member, Group, Sandstone, ...) and collects the capitalized words just before it:
"the Wildcat Lake Member" gives "Wildcat Lake Member". Each candidate is then checked against the
Geolex usages recorded for the study-area state.

What it does not do:

* It finds only names written with a rank word. Short forms ("Oneota", "Wonewoc") and plurals
  ("Decorah, Platteville and Glenwood Formations") are not found yet.
* Capitalized informal modifiers ("Lower Shakopee Formation") are stripped before the lookup and flagged,
  because the stratigraphic code writes informal modifiers in lowercase.
* A candidate that is not a Geolex unit and has no close spelling may not be a geologic name at all
  ("Study Group"). Such candidates are kept in a separate, low-confidence tier.

Results are candidates for a reviewer, not verified names.

Command line::

    python -m usgs_names_review.geolex_scanner report.pdf MN --skip-pages 1
"""

from __future__ import annotations

import argparse
import collections
import dataclasses
import pathlib

from usgs_names_review import document_reader, gnis_scanner
from usgs_names_review import geolex_client as geolex

# --- Constants ---------------------------------------------------------------------------

MAXIMUM_NAME_WORDS: int = 5  # capitalized words collected before a rank word
NON_NAME_STARTERS: frozenset[str] = frozenset(
    {
        "the",
        "a",
        "an",
        "in",
        "on",
        "at",
        "by",
        "for",
        "from",
        "within",
        "of",
        "and",
        "or",
        "between",
        "through",
        "with",
        "to",
        "overlying",
        "underlying",
        "above",
        "below",
        "this",
        "that",
        "these",
        "those",
    }
)
INFORMAL_MODIFIERS: frozenset[str] = frozenset({"upper", "lower", "middle", "early", "late", "basal"})
INTERNAL_PARTICLES: frozenset[str] = frozenset({"du", "de", "la", "le", "des"})

TIER_KNOWN: str = "geolex_unit"
TIER_UNKNOWN: str = "not_in_geolex"


# --- Data structures ----------------------------------------------------------------------------


@dataclasses.dataclass
class GeologicFinding:
    """A geologic name found in the text.

    Attributes:
        written: The name as written, without any informal modifier.
        pages: PDF page to count of occurrences.
        capitalized_modifiers: Informal modifiers written in capitals before the name (for example "Lower").
        check: The Geolex check for the study-area state.
    """

    written: str
    pages: dict[int, int]
    capitalized_modifiers: list[str]
    check: geolex.GeolexCheck

    @property
    def tier(self) -> str:
        """``geolex_unit`` if the unit is in Geolex (or has a close spelling), else ``not_in_geolex``."""
        known = self.check.status != geolex.STATUS_UNIT_UNKNOWN or bool(self.check.closest_names)
        return TIER_KNOWN if known else TIER_UNKNOWN


# --- Candidate extraction (pure function) --------------------------------------------------------------


def extract_candidates(tokens: list[str]) -> list[tuple[str, list[str]]]:
    """Find "<Capitalized words> <rank word>" phrases in a list of tokens.

    Args:
        tokens: Tokens from ``gnis_scanner.split_into_tokens``.

    Returns:
        A list of ``(written_name, capitalized_modifiers)``, in text order.
    """
    candidates: list[tuple[str, list[str]]] = []
    for position, token in enumerate(tokens):
        if position == 0 or token.lower().rstrip(".") not in geolex.RANK_WORDS:
            continue
        collected: list[str] = []
        cursor = position - 1
        while cursor >= 0 and len(collected) < MAXIMUM_NAME_WORDS:
            word = tokens[cursor]
            if len(word) > 1 and word.isupper():
                break  # an ALL-CAPS figure label is not part of a name
            if word[:1].isupper() or word.lower() in INTERNAL_PARTICLES:
                collected.insert(0, word)
                cursor -= 1
            else:
                break
        while collected and collected[0].lower() in NON_NAME_STARTERS | INTERNAL_PARTICLES:
            collected.pop(0)
        modifiers: list[str] = []
        while collected and collected[0].lower() in INFORMAL_MODIFIERS and len(collected) > 1:
            modifiers.append(collected.pop(0))
        if collected and collected[-1].lower() in INTERNAL_PARTICLES:
            continue
        if collected:
            candidates.append((" ".join([*collected, token]), modifiers))
    return candidates


# --- Scanning -----------------------------------------------------------------------------------------------


def longest_known_ending(written: str, index: geolex.GeolexIndex) -> str:
    """Trim leading words until the rest names a Geolex unit.

    A phrase like "Lake Member The Wildcat Lake Member" (words from neighboring labels) is cut back to
    "Wildcat Lake Member". If no ending is a known unit, the phrase is returned unchanged so that a
    misspelled name ("Cooper Falls Formation") is still reported.

    Args:
        written: A candidate name ending in a rank word.
        index: Geolex index.

    Returns:
        The longest ending of ``written`` whose unit name is in Geolex, or ``written`` itself.
    """
    words = written.split()
    rank = words[-1]
    name_words = words[:-1]
    for start in range(len(name_words)):
        name = " ".join(name_words[start:])
        if index.units_named(name):
            return " ".join([name, rank])
    return written


def scan_geologic_names(
    document: document_reader.ScopedDocument,
    index: geolex.GeolexIndex,
    state_code: str,
) -> list[GeologicFinding]:
    """Find geologic names in a document and check them against Geolex for a state.

    Args:
        document: The scoped document.
        index: Geolex index (from the local cache).
        state_code: Study-area state code, for example "MN".

    Returns:
        Findings sorted by written name.
    """
    pages_by_name: dict[str, collections.Counter[int]] = collections.defaultdict(collections.Counter)
    modifiers_by_name: dict[str, set[str]] = collections.defaultdict(set)
    for page in document.kept_pages():
        tokens = gnis_scanner.split_into_tokens(document.page_text(page.pdf_page))
        for written, modifiers in extract_candidates(tokens):
            written = longest_known_ending(written, index)
            pages_by_name[written][page.pdf_page] += 1
            modifiers_by_name[written].update(modifiers)
    return [
        GeologicFinding(
            written=written,
            pages=dict(pages_by_name[written]),
            capitalized_modifiers=sorted(modifiers_by_name[written]),
            check=index.check_unit(written, state_code),
        )
        for written in sorted(pages_by_name)
    ]


# --- Command line ----------------------------------------------------------------------------------------------


def main() -> None:
    """Scan a PDF for geologic names and print the results."""
    parser = argparse.ArgumentParser(description="Find and check geologic names in a PDF.")
    parser.add_argument("pdf_path", type=pathlib.Path)
    parser.add_argument("state_code")
    parser.add_argument("--skip-pages", default="")
    arguments = parser.parse_args()

    skip_pages = tuple(int(item) for item in arguments.skip_pages.split(",") if item.strip())
    document = document_reader.read_pdf(arguments.pdf_path, "MS", document_reader.ReaderConfig(skip_pages=skip_pages))
    index = geolex.GeolexIndex.from_cache(geolex.ensure_geolex_cache())
    findings = scan_geologic_names(document, index, arguments.state_code)
    for tier in (TIER_KNOWN, TIER_UNKNOWN):
        print(f"\n== {tier} ==")
        for finding in findings:
            if finding.tier != tier:
                continue
            modifiers = (
                f" [capitalized modifier: {', '.join(finding.capitalized_modifiers)}]"
                if finding.capitalized_modifiers
                else ""
            )
            notes = " ".join(finding.check.notes)[:150]
            print(f"  {finding.written} ({finding.check.status}) pages={sorted(finding.pages)}{modifiers} {notes}")


if __name__ == "__main__":
    main()
