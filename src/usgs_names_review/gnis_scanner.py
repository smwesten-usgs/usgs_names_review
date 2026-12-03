"""Scan a whole document for names in a state's GNIS file.

``gnis_state_checker`` looks up names that someone hands it. This module runs the other way:
it walks every page of a scoped document and finds every phrase that is a GNIS name (official
or variant) for the state. No LLM is involved, and the same document always gives the same result.

It finds names that ARE in GNIS. It cannot find names that are not (Tower Creek, roads, many
local names, geologic units); those need pattern-based harvesting. It also cannot split compound
forms such as "Buckskin and Crawling Stone Lakes".

Matching rules:

* Phrases are matched on normalized text (case-insensitive, periods dropped, "St." -> "Saint"),
  longest phrase first, so "Little Crawling Stone Lake" wins over "Crawling Stone Lake".
* Each hit records the surface form as written. A hit whose spelling differs from the official
  name (case, abbreviation) is flagged. ALL-CAPS text is treated as a figure-label style, not a
  spelling difference.
* One-word GNIS names are the main source of false hits (people, common words). They are kept
  only when written capitalized, at least three letters long, and the lowercase word never
  appears in the document. The rest are counted as suppressed.

A separate scan, ``scan_for_flagged_terms``, looks for potentially derogatory words anywhere in the
text, whether or not they are GNIS names.

Command line::

    python -m usgs_names_review.gnis_scanner report.pdf WI --skip-pages 1,2,3 --data-directory <folder with gpkg>
"""

from __future__ import annotations

import argparse
import collections
import dataclasses
import pathlib
import re
from collections.abc import Sequence

from usgs_names_review import document_reader
from usgs_names_review import gnis_state_checker as checker

# --- Constants ---------------------------------------------------------------------

MAXIMUM_SCAN_WORDS: int = 10  # longest phrase tried at each position
MINIMUM_SINGLE_WORD_LENGTH: int = 3
OUTER_PUNCTUATION: str = "\"'\u201c\u201d\u2018\u2019()[]{}<>,;:!?"
SNIPPET_CONTEXT_CHARACTERS: int = 40

TIER_MULTI_WORD: str = "multi_word"
TIER_SINGLE_WORD: str = "single_word"

# A phrase followed by one of these words is geologic usage ("Wildcat Lake Member"), not a lake.
GEOLOGIC_RANK_WORDS: frozenset[str] = frozenset(
    {"Member", "Formation", "Group", "Sandstone", "Limestone", "Dolomite", "Shale", "Till"}
)
LEADING_ARTICLES: frozenset[str] = frozenset({"the"})
YEAR_TOKEN_PATTERN: re.Pattern[str] = re.compile(r"^\d{4}[a-z]?$")
CITATION_FOLLOWERS: int = 2  # tokens after a name that are inspected for citation context

FLAGGED_TERM_PATTERN_TEMPLATE: str = r"(?<![A-Za-z]){term}(?:s|es)?(?![A-Za-z])"


# --- Data structures ---------------------------------------------------------------


@dataclasses.dataclass
class ScanFinding:
    """One GNIS name found in the document, with every place it occurs.

    Attributes:
        key: The normalized name.
        tier: ``multi_word`` or ``single_word`` (single words are less certain).
        surface_forms: How the name is written in the text, with counts.
        pages: PDF page number to count of occurrences.
        spelled_as_official: True if some written form equals an official GNIS spelling
            (ALL-CAPS text counts as equal).
        check: The GNIS check result for the most common written form.
    """

    key: str
    tier: str
    surface_forms: dict[str, int]
    pages: dict[int, int]
    spelled_as_official: bool
    check: checker.CheckResult

    @property
    def total_count(self) -> int:
        """Total number of occurrences."""
        return sum(self.pages.values())

    @property
    def has_inconsistent_spelling(self) -> bool:
        """True if the name is written in more than one way (ALL-CAPS labels are ignored)."""
        mixed_case_forms = [form for form in self.surface_forms if not is_all_caps(form)]
        return len(mixed_case_forms) > 1


@dataclasses.dataclass(frozen=True)
class FlaggedTermHit:
    """A potentially derogatory word found in the text.

    Attributes:
        term: The flagged term that matched.
        pdf_page: PDF page where it appears.
        snippet: A short stretch of surrounding text.
    """

    term: str
    pdf_page: int
    snippet: str


@dataclasses.dataclass
class ScanResult:
    """Everything the scan found.

    Attributes:
        findings: GNIS names found, sorted by name.
        suppressed_single_words: One-word GNIS names that were dropped, with counts.
        suppressed_prose: Phrases dropped because they read as ordinary lowercase prose
            ("the outlet").
        geologic_candidates: Phrases followed by a geologic rank word ("Wildcat Lake Member"),
            kept out of the GNIS findings. These are candidate geologic names.
    """

    findings: list[ScanFinding]
    suppressed_single_words: collections.Counter[str]
    suppressed_prose: collections.Counter[str] = dataclasses.field(default_factory=collections.Counter)
    geologic_candidates: collections.Counter[str] = dataclasses.field(default_factory=collections.Counter)


# --- Token handling (pure functions) -----------------------------------------------


def split_into_tokens(page_text: str) -> list[str]:
    """Split page text into tokens, ignoring outer punctuation.

    Slashes separate names ("Haskell Lake/Tower Creek"). A trailing period is removed from a
    token only if it ends a sentence-like token longer than three characters, so "St." survives.

    Args:
        page_text: Text from ``ScopedDocument.page_text``.

    Returns:
        Tokens with surrounding quotes, brackets, commas, and the like removed.
    """
    tokens: list[str] = []
    for raw_token in page_text.replace("/", " / ").split():
        token = raw_token.strip(OUTER_PUNCTUATION)
        if token.endswith(".") and len(token) > 4:
            token = token[:-1]
        if token:
            tokens.append(token)
    return tokens


def is_all_caps(text: str) -> bool:
    """Whether the text has letters and all of them are uppercase."""
    letters = [character for character in text if character.isalpha()]
    return bool(letters) and all(character.isupper() for character in letters)


def reads_as_lowercase_prose(surface: str) -> bool:
    """Whether a phrase starts with a lowercase word, so it is probably ordinary prose.

    A leading "the" is skipped, so "the spring" and "The spring" both count as prose, while
    "Spring lake" (capitalized first word) does not.

    Args:
        surface: The phrase as written.

    Returns:
        True if the first significant word starts with a lowercase letter.
    """
    words = surface.split()
    while words and words[0].lower() in LEADING_ARTICLES:
        words = words[1:]
    return bool(words) and words[0][:1].islower()


def has_citation_context(following_tokens: list[str]) -> bool:
    """Whether the tokens after a name look like a citation ("Attig (1985)", "Smith and others").

    Args:
        following_tokens: The next few tokens after the name.

    Returns:
        True if a year or "and others" follows directly.
    """
    if not following_tokens:
        return False
    if YEAR_TOKEN_PATTERN.match(following_tokens[0]):
        return True
    return len(following_tokens) >= 2 and following_tokens[0] == "and" and following_tokens[1].startswith("others")


# --- Scanning ------------------------------------------------------------------------


def _find_phrases_in_tokens(tokens: list[str], index: checker.GnisIndex) -> list[tuple[str, str, list[str]]]:
    """Find GNIS phrases in one page's tokens, longest first, without overlaps.

    Args:
        tokens: Tokens from ``split_into_tokens``.
        index: GNIS index for the state.

    Returns:
        A list of ``(normalized_key, surface_text, following_tokens)`` for each phrase found,
        in text order. ``following_tokens`` holds the next few tokens, for context checks.
    """
    normalized_tokens = [checker.normalize_for_match(token) for token in tokens]
    longest = min(index.max_name_words, MAXIMUM_SCAN_WORDS)
    found: list[tuple[str, str, list[str]]] = []
    position = 0
    while position < len(tokens):
        first_word = normalized_tokens[position]
        matched_length = 0
        if first_word and first_word in index.first_words:
            for length in range(min(longest, len(tokens) - position), 0, -1):
                window = normalized_tokens[position : position + length]
                if "" in window:
                    continue
                key = " ".join(window)
                if index.records_for_key(key):
                    end = position + length
                    found.append((key, " ".join(tokens[position:end]), tokens[end : end + CITATION_FOLLOWERS]))
                    matched_length = length
                    break
        position += matched_length or 1
    return found


def scan_document(
    document: document_reader.ScopedDocument,
    index: checker.GnisIndex,
    counties: Sequence[str] | None = None,
) -> ScanResult:
    """Find every GNIS name (official or variant) in a scoped document.

    Args:
        document: The document, from ``document_reader.read_pdf``.
        index: GNIS index for the study-area state.
        counties: Optional study-area counties (without "County"). Used to narrow which
            same-named features each finding refers to.

    Returns:
        A ``ScanResult``. Findings are candidates, not verified names.
    """
    tokens_by_page = {
        page.pdf_page: split_into_tokens(document.page_text(page.pdf_page)) for page in document.kept_pages()
    }
    lowercase_words = {
        checker.normalize_for_match(token) for tokens in tokens_by_page.values() for token in tokens if token.islower()
    }

    surfaces_by_key: dict[str, collections.Counter[str]] = collections.defaultdict(collections.Counter)
    pages_by_key: dict[str, collections.Counter[int]] = collections.defaultdict(collections.Counter)
    suppressed_single: collections.Counter[str] = collections.Counter()
    suppressed_prose: collections.Counter[str] = collections.Counter()
    geologic_candidates: collections.Counter[str] = collections.Counter()
    for pdf_page, tokens in tokens_by_page.items():
        for key, surface, following in _find_phrases_in_tokens(tokens, index):
            is_single_word = " " not in key
            if following and following[0] in GEOLOGIC_RANK_WORDS:
                geologic_candidates[f"{surface} {following[0]}"] += 1
                continue
            if is_single_word:
                only_variants = not any(record.is_official for record in index.records_for_key(key))
                if (
                    len(key) < MINIMUM_SINGLE_WORD_LENGTH
                    or not surface[:1].isupper()
                    or key in lowercase_words
                    or only_variants
                    or has_citation_context(following)
                ):
                    suppressed_single[surface] += 1
                    continue
            elif reads_as_lowercase_prose(surface):
                suppressed_prose[surface] += 1
                continue
            surfaces_by_key[key][surface] += 1
            pages_by_key[key][pdf_page] += 1

    findings: list[ScanFinding] = []
    for key in sorted(surfaces_by_key):
        surfaces = surfaces_by_key[key]
        official_spellings = {record.name for record in index.records_for_key(key) if record.is_official}
        spelled_as_official = any(
            surface in official_spellings or (is_all_caps(surface) and bool(official_spellings)) for surface in surfaces
        )
        most_common_surface = surfaces.most_common(1)[0][0]
        findings.append(
            ScanFinding(
                key=key,
                tier=TIER_SINGLE_WORD if " " not in key else TIER_MULTI_WORD,
                surface_forms=dict(surfaces),
                pages=dict(pages_by_key[key]),
                spelled_as_official=spelled_as_official,
                check=index.check(most_common_surface, counties),
            )
        )
    return ScanResult(
        findings=findings,
        suppressed_single_words=suppressed_single,
        suppressed_prose=suppressed_prose,
        geologic_candidates=geologic_candidates,
    )


def scan_for_flagged_terms(
    document: document_reader.ScopedDocument,
    terms: tuple[str, ...] = checker.FLAGGED_TERMS,
) -> list[FlaggedTermHit]:
    """Find flagged (potentially derogatory) words anywhere in the kept text.

    This does not depend on GNIS: a flagged word is reported wherever it appears.

    Args:
        document: The scoped document.
        terms: Words to look for (case-insensitive; plural endings are matched).

    Returns:
        One hit per occurrence, in page order.
    """
    hits: list[FlaggedTermHit] = []
    for page in document.kept_pages():
        text = document.page_text(page.pdf_page)
        for term in terms:
            pattern = re.compile(FLAGGED_TERM_PATTERN_TEMPLATE.format(term=re.escape(term)), re.IGNORECASE)
            for match in pattern.finditer(text):
                start = max(0, match.start() - SNIPPET_CONTEXT_CHARACTERS)
                end = min(len(text), match.end() + SNIPPET_CONTEXT_CHARACTERS)
                hits.append(FlaggedTermHit(term, page.pdf_page, text[start:end]))
    return hits


# --- Command line ----------------------------------------------------------------------


def main() -> None:
    """Scan a PDF against a state's GNIS file and print a summary."""
    parser = argparse.ArgumentParser(description="Scan a PDF for GNIS names.")
    parser.add_argument("pdf_path", type=pathlib.Path)
    parser.add_argument("state_code")
    parser.add_argument("--skip-pages", default="")
    parser.add_argument("--counties", default="", help="Comma-separated study-area counties")
    parser.add_argument("--data-directory", type=pathlib.Path, default=checker.DEFAULT_DATA_DIRECTORY)
    arguments = parser.parse_args()

    skip_pages = tuple(int(item) for item in arguments.skip_pages.split(",") if item.strip())
    counties = [county.strip() for county in arguments.counties.split(",") if county.strip()]
    document = document_reader.read_pdf(arguments.pdf_path, "MS", document_reader.ReaderConfig(skip_pages=skip_pages))
    geopackage_path = checker.ensure_state_geopackage(arguments.state_code, arguments.data_directory)
    index = checker.GnisIndex.from_geopackage(geopackage_path, arguments.state_code)
    result = scan_document(document, index, counties or None)

    variants = [f for f in result.findings if f.check.status == checker.STATUS_VARIANT]
    spelling = [
        f
        for f in result.findings
        if f.check.status == checker.STATUS_OFFICIAL and (not f.spelled_as_official or f.has_inconsistent_spelling)
    ]
    print(
        f"{len(result.findings)} GNIS names found "
        f"({sum(f.tier == TIER_MULTI_WORD for f in result.findings)} multi-word, "
        f"{sum(f.tier == TIER_SINGLE_WORD for f in result.findings)} single-word); "
        f"{sum(result.suppressed_single_words.values())} single-word hits suppressed, "
        f"{sum(result.suppressed_prose.values())} lowercase-prose hits suppressed"
    )
    print("\n== Candidate geologic names (phrase + rank word) ==")
    for phrase, count in result.geologic_candidates.most_common():
        print(f"  {phrase} ({count}x)")
    print("\n== Variant (non-official) names, possibly renamed ==")
    for finding in variants:
        print(f"  {list(finding.surface_forms)} pages={sorted(finding.pages)} :: {' '.join(finding.check.notes)}")
    print("\n== Spelling differs from official, or written inconsistently ==")
    for finding in spelling:
        official = sorted({r.name for r in finding.check.official_matches})
        print(f"  written={finding.surface_forms} official={official}")
    print("\n== Flagged terms anywhere in the text ==")
    for hit in scan_for_flagged_terms(document):
        print(f"  p.{hit.pdf_page} [{hit.term}] ...{hit.snippet}...")
    print("\n== All findings ==")
    for finding in result.findings:
        forms = "/".join(finding.surface_forms)
        print(
            f"  {finding.tier[:1].upper()} {forms} ({finding.check.status}, {finding.total_count}x, "
            f"{finding.check.feature_classes}, {finding.check.counties})"
        )


if __name__ == "__main__":
    main()
