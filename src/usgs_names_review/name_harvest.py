"""Harvest name-like phrases from a document and sort them by kind.

Many real names in a report are in no database: a creek that is not in GNIS, a road, an airport, a
lodge, an organization. This module finds them in the text, with no list of names to start from.

Two steps:

1. ``extract_phrases`` collects runs of capitalized words ("Tower Creek", "Department of Natural
   Resources") from the kept text, with counts, pages, the forms they were written in, and an example.
2. ``classify_phrases`` sorts each phrase by its head word, the word that says what kind of thing it
   names ("Creek", "Road", "Department"). Phrases already in GNIS are set aside because the GNIS scan
   handles them. Phrases that look like citations ("Batten and Lidwin, 2006") are set aside too.

Only phrases with a head word are candidates for rows in a review worksheet. Every other capitalized
phrase is "unclassified" and goes to a list for a person or an LLM to look at.

Nothing here is "verified." A phrase being "not in GNIS" is a finding for a person, not an error.

Command line::

    python -m usgs_names_review.name_harvest report.pdf WI --skip-pages 1,2,3
"""

from __future__ import annotations

import argparse
import collections
import dataclasses
import pathlib
import re
from collections.abc import Callable, Iterable, Mapping, Sequence
from typing import TYPE_CHECKING

from usgs_names_review import document_reader, gnis_scanner, gnis_state_checker

if TYPE_CHECKING:
    from usgs_names_review import form_comparison, informal_names, nomenclature_style

# --- Constants --------------------------------------------------------------------------------

MINIMUM_PHRASE_WORDS: int = 2
MAXIMUM_PHRASE_WORDS: int = 8
CONTEXT_TOKENS_EACH_SIDE: int = 8
MINIMUM_HEAD_WORD_COUNT: int = 40
MINIMUM_HEAD_WORD_CLASS_SHARE: float = 0.3
MINIMUM_HEAD_WORD_LENGTH: int = 3
CITATION_SHARE_THRESHOLD: float = 0.5

CONNECTOR_WORDS: frozenset[str] = frozenset({"of", "du", "de", "la", "and", "the", "&"})
AMPERSAND: str = "&"
# Capitalized only because they start a sentence. A run never starts with one of these.
SENTENCE_STARTER_WORDS: frozenset[str] = frozenset(
    {
        "the", "this", "these", "those", "that", "a", "an", "in", "on", "at", "for", "from", "with", "by", "to",
        "as", "if", "when", "while", "where", "although", "because", "both", "each", "some", "most", "many",
        "several", "however", "therefore", "thus", "also", "see", "after", "before", "during", "between",
        "other", "another", "all", "no", "none", "only", "one", "two", "and", "but", "or", "it", "its", "we",
        "near", "along", "upstream", "downstream", "within", "throughout", "into", "over", "under", "above",
        "below", "around", "toward", "towards", "through", "about", "against", "among", "until", "since",
        "upon", "per", "via", "using", "based", "given", "such", "there", "here", "then", "now", "once",
        "like", "despite", "without", "whether",
    }
)  # fmt: skip
# Tokens that end in a period without ending the sentence.
ABBREVIATION_TOKENS: frozenset[str] = frozenset({"st.", "mt.", "ft.", "u.s.", "dr.", "mr.", "mrs.", "no.", "jr."})
# Heading, label, and unit words that are not part of a name when they start a run ("Package Haskell Lake").
LEADING_NOISE_WORDS: frozenset[str] = frozenset(
    {
        "across", "introduction", "methods", "results", "discussion", "figure", "table", "package", "model",
        "data", "analysis", "explanation", "date", "summary", "conclusions", "appendix", "description",
        "overview", "feet", "meters", "kilometers", "miles", "inches", "linear",
    }
)  # fmt: skip
TRAILING_NOISE_WORDS: frozenset[str] = frozenset({"figure", "table", "explanation"})
MONTH_WORDS: frozenset[str] = frozenset(
    {
        "january", "february", "march", "april", "may", "june", "july", "august", "september", "october",
        "november", "december", "sept", "jan", "feb", "mar", "apr", "jun", "jul", "aug", "sep", "oct", "nov", "dec",
    }
)  # fmt: skip
ACRONYM_MAXIMUM_LETTERS: int = 6
INITIAL_TOKEN_LENGTH: int = 2
ACRONYM_MINIMUM_PRECEDING_WORDS: int = 2
YEAR_PATTERN: re.Pattern[str] = re.compile(r"^(?:18|19|20)\d{2}[a-z]?$")
LEADING_PUNCTUATION: str = "([{\"'\u201c\u2018"
TRAILING_PUNCTUATION: str = ".,;:)]}\"'\u201d\u2019!?"
RUN_ENDING_PUNCTUATION: str = ",;:)]}!?"
OPENING_BRACKETS: str = "([{"
POSSESSIVE_SUFFIXES: tuple[str, ...] = ("'s", "\u2019s")

# GNIS feature classes whose trailing words are natural-feature head words.
HEAD_WORD_FEATURE_CLASSES: frozenset[str] = frozenset(
    {
        "Lake", "Stream", "Canal", "Island", "Cape", "Bay", "Gut", "Summit", "Valley", "Reservoir", "Ridge",
        "Falls", "Rapids", "Swamp", "Spring", "Cliff", "Channel", "Bar", "Bend", "Flat", "Woods", "Pillar",
        "Crossing", "Basin", "Plain", "Beach", "Arroyo", "Glacier", "Lava", "Gap", "Slope",
    }
)  # fmt: skip
NUMBER_WORDS: frozenset[str] = frozenset(
    {
        "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven", "twelve",
        "thirteen", "fourteen", "fifteen", "sixteen", "seventeen", "eighteen", "nineteen", "twenty",
    }
)  # fmt: skip
# Head words GNIS does not encode (roads, facilities, administrative types). Edit with care.
SUPPLEMENTAL_GEOGRAPHIC_HEAD_WORDS: frozenset[str] = frozenset(
    {
        "airport", "field", "lodge", "bridge",
        "dam", "lock", "county", "city", "village", "township", "park", "station", "reservation", "forest",
        "refuge", "school", "marina", "landing", "campground", "resort", "cemetery", "church", "mine", "quarry",
    }
)  # fmt: skip
# Road names. GNIS holds no roads, so these are found by head word and checked by a person.
ROAD_NAME_HEAD_WORDS: frozenset[str] = frozenset(
    {"road", "lane", "highway", "street", "avenue", "drive", "trail", "route", "boulevard", "parkway", "hwy"}
)  # fmt: skip
# Road types that carry a number or letter: "State Highway 70", "County Highway D", "Interstate 94".
ROAD_TYPES_WITH_DESIGNATOR: frozenset[str] = frozenset({"highway", "route", "road", "interstate", "hwy"})
NUMERIC_ROAD_DESIGNATOR: re.Pattern[str] = re.compile(r"^\d{1,4}[A-Za-z]?$")
LETTER_ROAD_DESIGNATOR: re.Pattern[str] = re.compile(r"^[A-Z]{1,2}$")
AMBIGUOUS_LETTER_DESIGNATORS: frozenset[str] = frozenset({"I"})
ORGANIZATION_HEAD_WORDS: frozenset[str] = frozenset(
    {
        "department", "departments", "agency", "commission", "survey", "service", "services", "bureau",
        "administration", "association", "council", "university", "college", "institute", "laboratory",
        "laboratories", "office", "authority", "corps", "conservancy", "foundation", "company", "corporation",
        "engineering", "solutions", "associates", "consultants", "division", "center", "program", "society",
        "league", "inc", "llc", "ltd",
    }
)  # fmt: skip
# "Department of ...", "University of ...", "Corps of Engineers": the head word comes first.
ORGANIZATION_LEADING_WORDS: frozenset[str] = frozenset(
    {"department", "bureau", "office", "division", "university", "corps", "institute", "college"}
)
SYSTEM_HEAD_WORDS: frozenset[str] = frozenset({"datum", "system", "package", "systems"})
# A run ends after these words. Figure legends put entries on adjacent lines with no separator
# ("LAK Package" / "Tower Creek represented with"), and a package name never continues into a place name.
RUN_ENDING_WORDS: frozenset[str] = frozenset({"package"})
TRIBAL_TERMS: frozenset[str] = frozenset({"tribe", "tribes", "tribal", "band", "ojibwe", "chippewa", "anishinaabe"})

# Step 3: plural head words that name several features at once, mapped to the singular GNIS form.
PLURAL_LIST_HEADS: dict[str, str] = {
    "lakes": "lake", "rivers": "river", "creeks": "creek", "ponds": "pond",
    "streams": "stream", "bays": "bay", "brooks": "brook", "islands": "island",
}  # fmt: skip
IMPLIED_NAME_SKIPPED_WORDS: frozenset[str] = frozenset({"unnamed", "other", "several", "various", "both", "all"})
MAXIMUM_WORDS_PER_LIST_ITEM: int = 4
LIST_CONNECTORS: tuple[str, ...] = ("and", AMPERSAND)
KIND_LIST: str = "list"
KIND_PAIR: str = "pair"

LABEL_GEOGRAPHIC: str = "geographic_not_in_gnis"
LABEL_ROAD: str = "road_name"
LABEL_ORGANIZATION: str = "organization"
LABEL_SYSTEM: str = "system_or_datum"
LABEL_TRIBAL: str = "tribal_term"
LABEL_COMPOUND: str = "compound_name"
LABEL_CITATION: str = "citation"
LABEL_IN_GNIS: str = "in_gnis"
LABEL_GEOLOGIC: str = "geologic_unit"
LABEL_EXTENDS_GNIS: str = "extends_gnis_name"
LABEL_UNCLASSIFIED: str = "unclassified"
# Labels whose phrases are candidates for rows in a review worksheet.
GEOLOGIC_RANK_WORD_KEYS: frozenset[str] = frozenset(word.casefold() for word in gnis_scanner.GEOLOGIC_RANK_WORDS)
ROW_LABELS: tuple[str, ...] = (
    LABEL_GEOGRAPHIC,
    LABEL_ROAD,
    LABEL_ORGANIZATION,
    LABEL_SYSTEM,
    LABEL_TRIBAL,
    LABEL_COMPOUND,
)


# --- Data structures --------------------------------------------------------------------------


@dataclasses.dataclass
class HarvestedPhrase:
    """One name-like phrase, with every way it was written.

    Attributes:
        key: Normalized form (case, punctuation, and spacing removed) shared by all written forms.
        forms: Each written form and how many times it appears.
        pages: PDF page number to the number of occurrences on that page.
        example: A short stretch of text around the first occurrence.
        citation_hits: Occurrences directly followed by a year (a sign of a citation).
    """

    key: str
    forms: collections.Counter[str] = dataclasses.field(default_factory=collections.Counter)
    pages: dict[int, int] = dataclasses.field(default_factory=dict)
    example: str = ""
    citation_hits: int = 0

    @property
    def total_count(self) -> int:
        """Total number of occurrences."""
        return sum(self.forms.values())

    @property
    def best_form(self) -> str:
        """The most common mixed-case form, or the most common form if all are ALL-CAPS."""
        mixed_case_forms = [(count, form) for form, count in self.forms.items() if not is_all_caps(form)]
        candidates = mixed_case_forms or [(count, form) for form, count in self.forms.items()]
        return max(candidates)[1]


@dataclasses.dataclass
class ClassifiedPhrase:
    """A harvested phrase with the label it was given.

    Attributes:
        phrase: The harvested phrase.
        label: One of the ``LABEL_*`` constants.
        head_word: The word that decided the label (lowercase), or an empty string.
    """

    phrase: HarvestedPhrase
    label: str
    head_word: str = ""


# --- Text helpers (pure functions) ------------------------------------------------------------


def is_all_caps(text: str) -> bool:
    """True if the text has letters and no lowercase letters."""
    letters = [character for character in text if character.isalpha()]
    return bool(letters) and all(character.isupper() for character in letters)


def strip_possessive(word: str) -> str:
    """Remove a trailing possessive ('s) from a word."""
    for suffix in POSSESSIVE_SUFFIXES:
        if word.endswith(suffix):
            return word[: -len(suffix)]
    return word


def normalize_phrase_key(text: str) -> str:
    """Make a comparison key: no possessives or surrounding punctuation, one case, single spaces.

    Args:
        text: A phrase as written.

    Returns:
        The key. "Tower Creek.", "TOWER CREEK", and "Tower Creek's" share one key, and an ampersand
        is read as "and" ("Land Information & Mapping" and "Land Information and Mapping" share a key).
    """
    words = [strip_possessive(word.strip(LEADING_PUNCTUATION + TRAILING_PUNCTUATION)) for word in text.split()]
    return " ".join(("and" if word == AMPERSAND else word.casefold()) for word in words if word)


def _is_initial_token(token: str) -> bool:
    """True for a capital letter and a period ("F.") that does not end a sentence or a name."""
    return len(token) == INITIAL_TOKEN_LENGTH and token[0].isupper() and token[1] == "."


def _split_token(token: str) -> tuple[str, bool]:
    """Split a token into its core word and whether the token ends a run of capitalized words.

    A token ends a run when it carries a comma, semicolon, colon, closing bracket, or a period
    that is not part of an abbreviation.
    """
    stripped_front = token.lstrip(LEADING_PUNCTUATION)
    core = stripped_front.rstrip(TRAILING_PUNCTUATION)
    trailing = stripped_front[len(core) :]
    ends_run = any(character in RUN_ENDING_PUNCTUATION for character in trailing)
    if (
        "." in trailing
        and stripped_front.casefold() not in ABBREVIATION_TOKENS
        and not _is_initial_token(stripped_front)
    ):
        ends_run = True
    if stripped_front.casefold() in ABBREVIATION_TOKENS or _is_initial_token(stripped_front):
        core = stripped_front
    return strip_possessive(core), ends_run


def _is_capitalized_word(core: str) -> bool:
    """True for a word that starts with a capital letter and has no digits. The pronoun "I" is not a name."""
    return bool(core) and core != "I" and core[0].isupper() and not any(character.isdigit() for character in core)


def _ends_sentence(token: str) -> bool:
    """True if a token ends a sentence (a period, question mark, or exclamation mark, not an abbreviation)."""
    if token.casefold() in ABBREVIATION_TOKENS:
        return False
    stripped = token.rstrip("\"'\u201d\u2019)]}")
    if len(stripped) == 2 and stripped[0].isupper() and stripped[1] == ".":  # an initial, "J."
        return False
    return stripped.endswith((".", "!", "?"))


# --- Step 1: extraction -----------------------------------------------------------------------


def _initials(words: Sequence[str]) -> str:
    """Upper-case initials of the words of a name, skipping connectors and splitting hyphens."""
    letters: list[str] = []
    for word in words:
        if word.casefold() in CONNECTOR_WORDS:
            continue
        if "." in word and word.replace(".", "").isalpha() and word.replace(".", "").isupper():
            letters.extend(word.replace(".", ""))  # "U.S." contributes both letters
            continue
        letters.extend(part[0].upper() for part in word.replace("\u2013", "-").split("-") if part and part[0].isalpha())
    return "".join(letters)


def _is_acronym_for(acronym: str, preceding_words: Sequence[str]) -> bool:
    """True if ``acronym`` is an ALL-CAPS short form of the preceding words (GPS, Global Positioning System)."""
    if not (2 <= len(acronym) <= ACRONYM_MAXIMUM_LETTERS) or not (acronym.isalpha() and acronym.isupper()):
        return False
    if len(preceding_words) < ACRONYM_MINIMUM_PRECEDING_WORDS:
        return False
    return _initials(preceding_words).endswith(acronym)


def is_road_designator(word: str) -> bool:
    """True for the number or letter that completes a road name: "70", "51A", "D", "KK".

    Args:
        word: One word, without surrounding punctuation.
    """
    if NUMERIC_ROAD_DESIGNATOR.match(word):
        return True
    return bool(LETTER_ROAD_DESIGNATOR.match(word)) and word not in AMBIGUOUS_LETTER_DESIGNATORS


def _starts_new_road_label(previous_word: str, word: str) -> bool:
    """True if two ALL-CAPS words are really two map labels: the first one ends a road name."""
    return previous_word.isupper() and word.isupper() and previous_word.casefold() in ROAD_NAME_HEAD_WORDS


def clean_run(words: Sequence[str]) -> list[str]:
    """Remove heading, unit, and acronym debris from a run of capitalized words.

    Removes leading heading and unit words ("Package", "FEET"), trailing sentence-starter words that
    ran on from the next sentence, and a trailing acronym that abbreviates the name before it
    ("Global Positioning System GPS"). A run that repeats itself ("Haskell Lake Haskell Lake") is
    reduced to one copy, and a run made only of months is dropped.

    Args:
        words: The words of one run.

    Returns:
        The cleaned words (possibly an empty list).
    """
    cleaned = list(words)
    while cleaned and cleaned[0].casefold() in LEADING_NOISE_WORDS:
        cleaned.pop(0)
    while cleaned and (
        cleaned[-1].casefold() in SENTENCE_STARTER_WORDS
        or cleaned[-1].casefold() in TRAILING_NOISE_WORDS
        or cleaned[-1].casefold() in CONNECTOR_WORDS
    ):
        cleaned.pop()
    if len(cleaned) > ACRONYM_MINIMUM_PRECEDING_WORDS and _is_acronym_for(cleaned[-1], cleaned[:-1]):
        cleaned.pop()
    content_words = [word for word in cleaned if word.casefold() not in CONNECTOR_WORDS]
    if content_words and all(word.casefold().rstrip(".") in MONTH_WORDS for word in content_words):
        return []
    half = len(cleaned) // 2
    if len(cleaned) % 2 == 0 and [w.casefold() for w in cleaned[:half]] == [w.casefold() for w in cleaned[half:]]:
        cleaned = cleaned[:half]
    return cleaned


def extract_runs_from_text(text: str) -> list[tuple[list[str], int, int]]:
    """Find runs of capitalized words in one page of text.

    Args:
        text: Page text, with wrapped lines already rejoined.

    Returns:
        One tuple per run: the cleaned words, the index of the first token, and the index just after
        the last word. Runs have between ``MINIMUM_PHRASE_WORDS`` and ``MAXIMUM_PHRASE_WORDS`` words.
        A run never starts with a sentence-starter word, never includes a token with digits, and ends
        at a comma, semicolon, colon, slash, bracket, or sentence-ending period.
    """
    tokens = text.replace("/", " / ").split()
    runs: list[tuple[list[str], int, int]] = []
    words: list[str] = []
    pending_connectors: list[str] = []
    run_start = 0
    last_word_index = 0
    sentence_start = True

    def finish() -> None:
        nonlocal words, pending_connectors
        cleaned = clean_run(words)
        if MINIMUM_PHRASE_WORDS <= len(cleaned) <= MAXIMUM_PHRASE_WORDS:
            runs.append((cleaned, run_start, last_word_index + 1))
        words = []
        pending_connectors = []

    for index, token in enumerate(tokens):
        core, ends_run = _split_token(token)
        starts_sentence_now = sentence_start
        sentence_start = _ends_sentence(token)
        is_connector = core in CONNECTOR_WORDS and (core.islower() or core == AMPERSAND)
        if (
            words
            and not pending_connectors
            and words[-1].casefold() in ROAD_TYPES_WITH_DESIGNATOR
            and is_road_designator(core)
        ):
            # "State Highway 70", "County Highway D": the designator completes the name and ends the run.
            words.append(core)
            last_word_index = index
            finish()
            continue
        if is_connector and words:
            pending_connectors.append(core)
            if ends_run:
                finish()
            continue
        if _is_capitalized_word(core):
            if words and token[0] in OPENING_BRACKETS:
                finish()  # "Lidar (Vilas County Land Information ...)": the bracket starts a new name
            if words and not pending_connectors and _starts_new_road_label(words[-1], core):
                finish()  # glued ALL-CAPS map labels: "OLD PRAIRIE ROAD" then "STATE HIGHWAY"
            if not words and starts_sentence_now and core.casefold() in SENTENCE_STARTER_WORDS:
                continue
            if not words:
                run_start = index
            words.extend([*pending_connectors, core])
            pending_connectors = []
            last_word_index = index
            if ends_run or core.casefold() in RUN_ENDING_WORDS:
                finish()
            continue
        finish()
    finish()
    return runs


def extract_phrases(document: document_reader.ScopedDocument) -> list[HarvestedPhrase]:
    """Collect every run of capitalized words in the kept text of a document.

    Args:
        document: A scoped document (``document_reader.read_pdf``).

    Returns:
        One ``HarvestedPhrase`` per normalized key, most common first.
    """
    phrases: dict[str, HarvestedPhrase] = {}
    for page in document.kept_pages():
        text = document.page_text(page.pdf_page, mark_headings=True)
        tokens = text.replace("/", " / ").split()
        for words, start_index, end_index in extract_runs_from_text(text):
            written = " ".join(words)
            key = normalize_phrase_key(written)
            phrase = phrases.setdefault(key, HarvestedPhrase(key=key))
            phrase.forms[written] += 1
            phrase.pages[page.pdf_page] = phrase.pages.get(page.pdf_page, 0) + 1
            if not phrase.example:
                low = max(0, start_index - CONTEXT_TOKENS_EACH_SIDE)
                phrase.example = " ".join(tokens[low : end_index + CONTEXT_TOKENS_EACH_SIDE])
            following = (
                tokens[end_index].strip(LEADING_PUNCTUATION + TRAILING_PUNCTUATION) if end_index < len(tokens) else ""
            )
            if YEAR_PATTERN.match(following) or following == "et":
                phrase.citation_hits += 1
    return sorted(phrases.values(), key=lambda phrase: (-phrase.total_count, phrase.key))


# --- Step 2: head words and classification ----------------------------------------------------


def derive_geographic_head_words(
    records: Iterable[gnis_state_checker.GnisNameRecord],
    minimum_count: int = MINIMUM_HEAD_WORD_COUNT,
) -> dict[str, str]:
    """Learn natural-feature head words from the last words of official GNIS names.

    A last word qualifies when it ends at least ``minimum_count`` official multi-word names, is
    alphabetic, is not a number word, and its most common feature class is a natural-feature class
    (``HEAD_WORD_FEATURE_CLASSES``) with at least ``MINIMUM_HEAD_WORD_CLASS_SHARE`` of its uses.
    Words that mostly end civil or populated-place names are left out, because they are usually
    surnames or place-names ("Washington", "Lincoln").

    Args:
        records: GNIS name records.
        minimum_count: Fewest official names that must end with the word.

    Returns:
        Lowercase head word to its most common GNIS feature class.
    """
    counts: collections.Counter[str] = collections.Counter()
    classes: dict[str, collections.Counter[str]] = collections.defaultdict(collections.Counter)
    for record in records:
        words = record.name.split()
        if not record.is_official or len(words) < MINIMUM_PHRASE_WORDS:
            continue
        last_word = words[-1].casefold()
        counts[last_word] += 1
        classes[last_word][record.feature_class] += 1

    head_words: dict[str, str] = {}
    for word, count in counts.items():
        if count < minimum_count or not word.isalpha() or len(word) < MINIMUM_HEAD_WORD_LENGTH:
            continue
        if word in NUMBER_WORDS:
            continue
        top_class, top_count = classes[word].most_common(1)[0]
        if top_class in HEAD_WORD_FEATURE_CLASSES and top_count / count >= MINIMUM_HEAD_WORD_CLASS_SHARE:
            head_words[word] = top_class
    return head_words


def build_head_word_table(records: Iterable[gnis_state_checker.GnisNameRecord]) -> dict[str, str]:
    """Combine the GNIS-derived head words with the supplemental list.

    Args:
        records: GNIS name records (from every state in the study area).

    Returns:
        Lowercase head word to a feature class (``"supplemental"`` for words GNIS does not encode).
    """
    table = {word: "supplemental" for word in SUPPLEMENTAL_GEOGRAPHIC_HEAD_WORDS}
    table.update(derive_geographic_head_words(records))
    return table


def _last_word(phrase_key: str) -> str:
    """The last word of a normalized phrase, without a trailing period."""
    return phrase_key.split(" ")[-1].rstrip(".")


def _is_road_name(phrase: HarvestedPhrase) -> bool:
    """True for "... Road", "... Lane", "... Highway", or a highway with its number or letter."""
    words = phrase.best_form.split()
    last_word = words[-1].rstrip(".").casefold()
    if last_word in ROAD_NAME_HEAD_WORDS:
        return True
    return len(words) >= 2 and words[-2].casefold() in ROAD_TYPES_WITH_DESIGNATOR and is_road_designator(words[-1])


def _ends_with_gnis_name(phrase: HarvestedPhrase, is_in_gnis: Callable[[str], bool]) -> bool:
    """True if the phrase has extra words in front of a name that is in GNIS ("Hydrology of Haskell Lake").

    Such a run is usually a heading or caption stuck to a real name. A longer name that really extends
    a GNIS name at the front ("Upper Haskell Lake") is caught too, so it goes to the list a person
    looks at instead of into the worksheet. Names extended at the back ("Haskell Lake Lodge") are not
    affected.
    """
    words = phrase.best_form.split()
    for start in range(1, len(words) - 1):
        if is_in_gnis(" ".join(words[start:])):
            return True
    return False


def classify_phrase(
    phrase: HarvestedPhrase,
    geographic_head_words: Mapping[str, str],
    is_in_gnis: Callable[[str], bool],
) -> ClassifiedPhrase:
    """Give one phrase a label, using its head word.

    The order matters. A phrase already in GNIS is set aside (the GNIS scan handles it), and so is a
    geologic unit (the Geolex scan handles it). Then come Tribal terms, organizations, and systems or
    datums. A phrase followed by a year is a citation. Then come compound names ("Booth and Buckskin
    Lakes") and last geographic names that GNIS does not hold. An organization that appears in a
    reference list is still an organization, which is why citations are tested after organizations.

    Args:
        phrase: The harvested phrase.
        geographic_head_words: Output of ``build_head_word_table``.
        is_in_gnis: Returns True if a written name is in GNIS (official or variant).

    Returns:
        The phrase with its label and the head word that decided it.
    """
    key_words = phrase.key.split(" ")
    last_word = _last_word(phrase.key)
    if is_in_gnis(phrase.best_form):
        return ClassifiedPhrase(phrase, LABEL_IN_GNIS)
    if last_word in GEOLOGIC_RANK_WORD_KEYS:
        return ClassifiedPhrase(phrase, LABEL_GEOLOGIC, last_word)
    if any(word in TRIBAL_TERMS for word in key_words):
        return ClassifiedPhrase(phrase, LABEL_TRIBAL, next(word for word in key_words if word in TRIBAL_TERMS))
    if last_word in ORGANIZATION_HEAD_WORDS:
        return ClassifiedPhrase(phrase, LABEL_ORGANIZATION, last_word)
    for position, word in enumerate(key_words[:-1]):
        if word in ORGANIZATION_LEADING_WORDS and "of" in key_words[position + 1 :]:
            return ClassifiedPhrase(phrase, LABEL_ORGANIZATION, word)
    if last_word in SYSTEM_HEAD_WORDS:
        return ClassifiedPhrase(phrase, LABEL_SYSTEM, last_word)
    if phrase.citation_hits and phrase.citation_hits / phrase.total_count >= CITATION_SHARE_THRESHOLD:
        return ClassifiedPhrase(phrase, LABEL_CITATION)
    if _is_road_name(phrase):
        return ClassifiedPhrase(phrase, LABEL_ROAD, last_word if last_word in ROAD_NAME_HEAD_WORDS else key_words[-2])
    if last_word in geographic_head_words and _ends_with_gnis_name(phrase, is_in_gnis):
        return ClassifiedPhrase(phrase, LABEL_EXTENDS_GNIS, last_word)
    if "and" in key_words[1:-1] and last_word in geographic_head_words:
        return ClassifiedPhrase(phrase, LABEL_COMPOUND, last_word)
    if last_word in geographic_head_words and "and" not in key_words:
        return ClassifiedPhrase(phrase, LABEL_GEOGRAPHIC, last_word)
    return ClassifiedPhrase(phrase, LABEL_UNCLASSIFIED)


def classify_phrases(
    phrases: Sequence[HarvestedPhrase],
    geographic_head_words: Mapping[str, str],
    is_in_gnis: Callable[[str], bool],
) -> list[ClassifiedPhrase]:
    """Classify every phrase (see ``classify_phrase``)."""
    return [classify_phrase(phrase, geographic_head_words, is_in_gnis) for phrase in phrases]


# --- Step 3: names implied by lists and pairs -------------------------------------------------

WORD_PATTERN: str = r"[A-Z][\w'\u2019-]*"
ITEM_PATTERN: str = rf"{WORD_PATTERN}(?:\s+{WORD_PATTERN}){{0,{MAXIMUM_WORDS_PER_LIST_ITEM - 1}}}"
LIST_HEAD_ALTERNATION: str = "|".join(word.capitalize() for word in PLURAL_LIST_HEADS)
LIST_PATTERN: re.Pattern[str] = re.compile(
    rf"(?P<items>{ITEM_PATTERN}(?:,\s+{ITEM_PATTERN})*),?\s+(?:and|&)\s+(?P<last>{ITEM_PATTERN})"
    rf"\s+(?P<head>{LIST_HEAD_ALTERNATION})\b"
)


@dataclasses.dataclass
class ImpliedName:
    """A name that a list or a pair implies but does not spell out.

    "Booth and Buckskin Lakes" implies Booth Lake and Buckskin Lake. Each implied name can be checked
    against GNIS like a name written in full. The written forms are kept so a person can see where it came from.

    Attributes:
        name: The implied name ("Booth Lake").
        kind: ``"list"`` (several names sharing a plural head word) or ``"pair"`` (names that each end in a
            head word, joined by "and").
        sources: The text each occurrence was read from.
        pages: PDF page number to the number of occurrences on that page.
        check: The GNIS check for the name, once ``attach_gnis_checks`` has run.
    """

    name: str
    kind: str
    sources: list[str] = dataclasses.field(default_factory=list)
    pages: dict[int, int] = dataclasses.field(default_factory=dict)
    check: gnis_state_checker.CheckResult | None = None

    @property
    def total_count(self) -> int:
        """Total number of occurrences."""
        return sum(self.pages.values())


def _clean_item(item_text: str) -> list[str]:
    """Split one list item into words, removing sentence-starter and heading words from the front."""
    words = item_text.split()
    while words and (words[0].casefold() in SENTENCE_STARTER_WORDS or words[0].casefold() in LEADING_NOISE_WORDS):
        words.pop(0)
    return words


def implied_names_from_list(match: re.Match[str], geographic_head_words: Mapping[str, str]) -> list[str]:
    """Turn one list match ("Booth, Crawling Stone, and Buckskin Lakes") into the lakes it names.

    Args:
        match: A match of ``LIST_PATTERN``.
        geographic_head_words: Output of ``build_head_word_table``.

    Returns:
        The implied names, in order. An item that already ends in a head word is kept as written. Items
        such as "Unnamed" are skipped.
    """
    singular = PLURAL_LIST_HEADS[match.group("head").casefold()].capitalize()
    item_texts = [text.strip() for text in match.group("items").split(",")] + [match.group("last")]
    names: list[str] = []
    for item_text in item_texts:
        words = _clean_item(item_text)
        if not words or words[-1].casefold() in IMPLIED_NAME_SKIPPED_WORDS:
            continue
        if words[-1].casefold() in geographic_head_words:
            names.append(" ".join(words))
        else:
            names.append(" ".join([*words, singular]))
    return names


def _pair_parts(run_words: Sequence[str], geographic_head_words: Mapping[str, str]) -> list[str]:
    """Split a run joined by "and" into names when every part ends in a head word ("Haskell Lake and Tower Creek")."""
    parts: list[list[str]] = [[]]
    for word in run_words:
        if word.casefold() in LIST_CONNECTORS:
            parts.append([])
        else:
            parts[-1].append(word)
    cleaned = [clean_run(part) or part for part in parts]
    if len(cleaned) < 2 or not all(part and part[-1].casefold() in geographic_head_words for part in cleaned):
        return []
    return [" ".join(part) for part in cleaned]


def find_implied_names(
    document: document_reader.ScopedDocument,
    geographic_head_words: Mapping[str, str],
) -> list[ImpliedName]:
    """Find the names implied by plural lists and by pairs of names in a document.

    Args:
        document: A scoped document.
        geographic_head_words: Output of ``build_head_word_table``.

    Returns:
        One entry per implied name, most common first.
    """
    found: dict[str, ImpliedName] = {}

    def record(name: str, kind: str, source: str, page_number: int) -> None:
        key = normalize_phrase_key(name)
        entry = found.setdefault(key, ImpliedName(name=name, kind=kind))
        if source not in entry.sources:
            entry.sources.append(source)
        entry.pages[page_number] = entry.pages.get(page_number, 0) + 1

    for page in document.kept_pages():
        text = " ".join(document.page_text(page.pdf_page, mark_headings=True).split())
        for match in LIST_PATTERN.finditer(text):
            for name in implied_names_from_list(match, geographic_head_words):
                record(name, KIND_LIST, " ".join(_clean_item(match.group(0))), page.pdf_page)
        for words, _start, _end in extract_runs_from_text(text):
            if not any(word.casefold() in LIST_CONNECTORS for word in words):
                continue
            for name in _pair_parts(words, geographic_head_words):
                record(name, KIND_PAIR, " ".join(words), page.pdf_page)
    return sorted(found.values(), key=lambda item: (-item.total_count, item.name))


def attach_gnis_checks(
    implied_names: Iterable[ImpliedName],
    index: gnis_state_checker.GnisIndex,
    counties: Sequence[str] | None = None,
) -> None:
    """Check each implied name against GNIS and store the result on it.

    Args:
        implied_names: Output of ``find_implied_names``.
        index: A GNIS index for the study-area states.
        counties: Optional study-area counties that narrow the matches (see ``GnisIndex.check``).
    """
    for implied in implied_names:
        implied.check = index.check(implied.name, counties)


# --- Markdown report --------------------------------------------------------------------------

LABEL_DESCRIPTIONS: dict[str, str] = {
    LABEL_GEOGRAPHIC: "Place names with a geographic head word that GNIS does not hold. Candidates for worksheet rows.",
    LABEL_ROAD: (
        "Roads and highways, kept with their number or letter. GNIS holds no roads and no road authority was "
        "consulted: check each against county or state road data. Other forms show how the document wrote it."
    ),
    LABEL_ORGANIZATION: "Organizations, agencies, companies, and programs. Extended tier: check for consistency.",
    LABEL_SYSTEM: "Datums, systems, and model packages.",
    LABEL_TRIBAL: "Tribal names and terms. Always for a person to check.",
    LABEL_COMPOUND: 'Pairs and lists such as "Booth and Buckskin Lakes". Each part needs its own check.',
    LABEL_CITATION: "Phrases followed by a year, almost always author names. Outside a names review.",
    LABEL_GEOLOGIC: "Geologic units. The Geolex scan handles these.",
    LABEL_EXTENDS_GNIS: "Extra words in front of a name that is in GNIS, usually a heading stuck to a name.",
    LABEL_IN_GNIS: "Already in GNIS. The GNIS scan handles these.",
    LABEL_UNCLASSIFIED: "Capitalized phrases with no head word. For a person or an LLM to skim.",
}
REPORT_LABEL_ORDER: tuple[str, ...] = (
    *ROW_LABELS,
    LABEL_CITATION,
    LABEL_GEOLOGIC,
    LABEL_EXTENDS_GNIS,
    LABEL_IN_GNIS,
    LABEL_UNCLASSIFIED,
)
AMPERSAND_FLAG_NOTE: str = (
    "Suggestions to Authors (8th ed.) keeps an ampersand that is part of a company, publisher, or taxon-author "
    "name (pp. 107, 204, 225) and has no rule against one elsewhere in the passages searched. Use the "
    "organization's official spelling, and use it consistently. When both spellings appear, the document is "
    "inconsistent."
)
IMPLIED_NAMES_NOTE: str = (
    'A list such as "Booth and Buckskin Lakes" names each lake without spelling it out, so a database scan '
    "never sees them. Each implied name is checked against GNIS here. Suggestions to Authors (8th ed., p. 87) "
    "capitalizes the plural form."
)
MARKDOWN_PAGES_SHOWN: int = 8
MARKDOWN_EXAMPLE_CHARACTERS: int = 120


def find_names_with_ampersand(classified: Iterable[ClassifiedPhrase]) -> list[ClassifiedPhrase]:
    """List phrases that are written with an ampersand ("Land Information & Mapping Department").

    The tools read "&" as "and" so that both spellings are found as one name. Suggestions to Authors keeps an
    ampersand that is part of an official name, so a hit is not an error by itself. It is a flag for a person
    to compare with the organization's official spelling, and to make the document consistent. Citations are
    left out, because titles are quoted as published.

    Args:
        classified: Output of ``classify_phrases``.

    Returns:
        The phrases with at least one written form that contains an ampersand, most common first.
    """
    return [
        item
        for item in classified
        if item.label != LABEL_CITATION and any(AMPERSAND in form.split() for form in item.phrase.forms)
    ]


def group_by_label(classified: Iterable[ClassifiedPhrase]) -> dict[str, list[ClassifiedPhrase]]:
    """Group classified phrases by label, keeping their order (most common first)."""
    grouped: dict[str, list[ClassifiedPhrase]] = collections.defaultdict(list)
    for item in classified:
        grouped[item.label].append(item)
    return grouped


def markdown_cell(text: str) -> str:
    """Make text safe for one Markdown table cell: no pipes and no line breaks."""
    return " ".join(text.split()).replace("|", "\\|")


def format_pages(pages: Iterable[int], shown: int = MARKDOWN_PAGES_SHOWN) -> str:
    """List page numbers, with an ellipsis and the total when there are more than ``shown``."""
    ordered = sorted(pages)
    text = ", ".join(str(page) for page in ordered[:shown])
    return f"{text}, ... ({len(ordered)} pages)" if len(ordered) > shown else text


def describe_gnis_check(check: gnis_state_checker.CheckResult | None) -> tuple[str, str]:
    """Summarize a GNIS check as short text: the result, and the official name when it differs.

    Args:
        check: A GNIS check result, or None if the name was not checked.

    Returns:
        A pair: the result ("official", "variant", "not in GNIS", ...) and the official name or an empty string.
    """
    if check is None:
        return "not checked", ""
    if check.status == gnis_state_checker.STATUS_NOT_IN_GNIS:
        return "not in GNIS", ""
    records = check.official_matches or check.variant_matches
    official_names = sorted({record.official_name for record in records})
    if check.status == gnis_state_checker.STATUS_VARIANT:
        return "variant name (renamed?)", "; ".join(official_names)
    result = "official"
    if check.needs_location_check:
        result += f", {len({record.feature_id for record in records})} features share the name"
    differing = [name for name in official_names if name != check.query_name]
    return result, "; ".join(differing)


def build_markdown_report(
    classified: Sequence[ClassifiedPhrase],
    source_name: str,
    states: str,
    implied_names: Sequence[ImpliedName] = (),
    extra_sections: Sequence[str] = (),
) -> str:
    """Write every classified phrase as Markdown: a summary table, then one table per label.

    Args:
        classified: Output of ``classify_phrases``.
        source_name: File name of the document, shown in the heading.
        states: The states whose GNIS files were used (for example ``"WI"`` or ``"IA, IL"``).
        implied_names: Names implied by lists and pairs, with their GNIS checks (optional).
        extra_sections: Ready-made Markdown sections (for example from ``form_comparison``), placed before
            the per-label tables.

    Returns:
        The Markdown text.
    """
    grouped = group_by_label(classified)
    lines = [
        f"# Name harvest: {source_name}",
        "",
        f"States searched in GNIS: {states}. Page numbers are PDF pages. Nothing here is verified.",
        "",
        "| Label | Phrases | Meaning |",
        "|---|---:|---|",
    ]
    for label in REPORT_LABEL_ORDER:
        lines.append(f"| {label} | {len(grouped.get(label, []))} | {markdown_cell(LABEL_DESCRIPTIONS[label])} |")
    if implied_names:
        lines += [
            "",
            f"## Names implied by lists and pairs ({len(implied_names)})",
            "",
            IMPLIED_NAMES_NOTE,
            "",
            "| Implied name | GNIS | Official name if different | Written as | Count | Pages |",
            "|---|---|---|---|---:|---|",
        ]
        for implied in implied_names:
            result_text, official_text = describe_gnis_check(implied.check)
            written = "; ".join(implied.sources[:2]) + (" ..." if len(implied.sources) > 2 else "")
            lines.append(
                f"| {markdown_cell(implied.name)} | {markdown_cell(result_text)} | {markdown_cell(official_text)} "
                f"| {markdown_cell(written)} | {implied.total_count} | {format_pages(implied.pages)} |"
            )
    ampersand_items = find_names_with_ampersand(classified)
    if ampersand_items:
        lines += [
            "",
            f"## Style flags: names written with an ampersand ({len(ampersand_items)})",
            "",
            AMPERSAND_FLAG_NOTE,
            "",
            '| Phrase | Count with "&" | Count with "and" | Pages |',
            "|---|---:|---:|---|",
        ]
        for item in ampersand_items:
            with_ampersand = sum(count for form, count in item.phrase.forms.items() if AMPERSAND in form.split())
            lines.append(
                f"| {markdown_cell(item.phrase.best_form)} | {with_ampersand} "
                f"| {item.phrase.total_count - with_ampersand} | {format_pages(item.phrase.pages)} |"
            )
    for section in extra_sections:
        lines += ["", section]
    for label in REPORT_LABEL_ORDER:
        items = grouped.get(label, [])
        lines += ["", f"## {label} ({len(items)})", "", LABEL_DESCRIPTIONS[label], ""]
        if not items:
            lines.append("None.")
            continue
        lines += ["| Phrase | Count | Pages | Other forms | Example |", "|---|---:|---|---|---|"]
        for item in items:
            phrase = item.phrase
            other_forms = [f"{form} ({count})" for form, count in phrase.forms.items() if form != phrase.best_form]
            example = phrase.example[:MARKDOWN_EXAMPLE_CHARACTERS]
            lines.append(
                f"| {markdown_cell(phrase.best_form)} | {phrase.total_count} | {format_pages(phrase.pages)} "
                f"| {markdown_cell('; '.join(other_forms))} | {markdown_cell(example)} |"
            )
    return "\n".join(lines) + "\n"


# --- Command line -----------------------------------------------------------------------------


@dataclasses.dataclass
class HarvestResult:
    """Everything the harvest finds in one document.

    Attributes:
        classified: Every harvested phrase with its label.
        head_words: Geographic head words derived from GNIS.
        implied_names: Names implied by lists and pairs, with their GNIS checks.
        similar_pairs: Pairs of names with close spellings (``form_comparison``).
        case_oddities: Names written with unusual capitals (``form_comparison``).
        informal_candidates: Capitalized place names that GNIS lacks (``informal_names``).
        style_candidates: Names that STA8 says should be lowercase or spelled out (``nomenclature_style``).
    """

    classified: list[ClassifiedPhrase]
    head_words: dict[str, str]
    implied_names: list[ImpliedName]
    similar_pairs: list[form_comparison.SimilarNamePair]
    case_oddities: list[form_comparison.CaseOddity]
    informal_candidates: list[informal_names.InformalNameCandidate]
    style_candidates: list[nomenclature_style.StyleCandidate] = dataclasses.field(default_factory=list)


def run_harvest(
    document: document_reader.ScopedDocument,
    gnis_index: gnis_state_checker.GnisIndex,
    counties: Sequence[str] | None = None,
) -> HarvestResult:
    """Run steps 1 to 5 of the harvest on a document.

    Args:
        document: A scoped document (``document_reader.read_pdf``).
        gnis_index: GNIS index for the states searched.
        counties: Study-area counties used to narrow the checks of implied names, or None.

    Returns:
        The classified phrases and the results of the later steps.
    """
    # Imported here because these modules import this one.
    from usgs_names_review import form_comparison, informal_names, nomenclature_style

    head_words = build_head_word_table(gnis_index.official_records())
    implied_names = find_implied_names(document, head_words)
    attach_gnis_checks(implied_names, gnis_index, list(counties) if counties else None)

    def is_in_gnis(name: str) -> bool:
        return gnis_index.check(name).status != gnis_state_checker.STATUS_NOT_IN_GNIS

    classified = classify_phrases(extract_phrases(document), head_words, is_in_gnis)
    return HarvestResult(
        classified=classified,
        head_words=head_words,
        implied_names=implied_names,
        similar_pairs=form_comparison.find_similar_names(classified),
        case_oddities=form_comparison.find_case_oddities(document, classified),
        informal_candidates=informal_names.find_informal_names(
            classified, [record.name for record in gnis_index.official_records()]
        ),
        style_candidates=nomenclature_style.find_style_candidates(classified),
    )


def write_harvest_markdown(
    harvest: HarvestResult,
    source_name: str,
    states: str,
    output_path: pathlib.Path,
    overwrite: bool = False,
) -> None:
    """Write the harvest report as a Markdown file.

    Args:
        harvest: Output of ``run_harvest``.
        source_name: File name of the document, shown in the heading.
        states: The states whose GNIS files were used (for example ``"WI"`` or ``"IA, IL"``).
        output_path: The Markdown file to write.
        overwrite: Replace the file if it exists.

    Raises:
        FileExistsError: If the file exists and ``overwrite`` is false.
    """
    # Imported here because these modules import this one.
    from usgs_names_review import form_comparison, informal_names, nomenclature_style

    if output_path.exists() and not overwrite:
        raise FileExistsError(f"{output_path} exists. Use --overwrite to replace it.")
    extra_sections = form_comparison.build_markdown_sections(harvest.similar_pairs, harvest.case_oddities)
    informal_section = informal_names.build_markdown_section(harvest.informal_candidates)
    if informal_section is not None:
        extra_sections.append(informal_section)
    style_section = nomenclature_style.build_markdown_section(harvest.style_candidates)
    if style_section is not None:
        extra_sections.append(style_section)
    report = build_markdown_report(harvest.classified, source_name, states, harvest.implied_names, extra_sections)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(report, encoding="utf-8", newline="\n")


def _parse_skip_pages(text: str) -> tuple[int, ...]:
    """Parse ``"1,2,3"`` into page numbers."""
    return tuple(int(item) for item in text.split(",") if item.strip())


def main() -> None:
    """Harvest and classify phrases from a PDF, then print a summary."""
    parser = argparse.ArgumentParser(description="Harvest and classify name-like phrases from a PDF.")
    parser.add_argument("pdf_path", type=pathlib.Path)
    parser.add_argument("state_codes", help="Two-letter state code(s), comma-separated")
    parser.add_argument("--skip-pages", default="")
    parser.add_argument("--counties", default="", help="Comma-separated study-area counties for the implied names")
    parser.add_argument("--show", type=int, default=25, help="Phrases to show per label")
    parser.add_argument("--markdown-output", type=pathlib.Path, help="Also write every phrase to a Markdown file")
    parser.add_argument("--overwrite", action="store_true", help="Replace the Markdown file if it exists")
    parser.add_argument(
        "--labels-csv",
        nargs="?",
        const=pathlib.Path(),
        default=None,
        type=pathlib.Path,
        help="Write unclassified phrases to a CSV for labeling. Give a path, or no value to name the file after "
        "the report. An existing file is never overwritten: its rows are kept and new phrases are added at the end",
    )
    arguments = parser.parse_args()

    state_codes = [code.strip().upper() for code in arguments.state_codes.split(",") if code.strip()]
    document = document_reader.read_pdf(
        arguments.pdf_path, "MS", document_reader.ReaderConfig(skip_pages=_parse_skip_pages(arguments.skip_pages))
    )
    paths = {code: gnis_state_checker.ensure_state_geopackage(code) for code in state_codes}
    index = gnis_state_checker.GnisIndex.from_geopackages(paths)
    counties = [county.strip() for county in arguments.counties.split(",") if county.strip()]
    harvest = run_harvest(document, index, counties or None)
    head_words = harvest.head_words
    implied_names = harvest.implied_names
    classified = harvest.classified
    similar_pairs = harvest.similar_pairs
    case_oddities = harvest.case_oddities
    informal_candidates = harvest.informal_candidates
    # Imported here because these modules import this one.
    from usgs_names_review import phrase_labels

    print(
        f"similar-spelling pairs: {len(similar_pairs)}; unusual-capital forms: {len(case_oddities)}; "
        f"possible informal names: {len(informal_candidates)}; possible style changes: {len(harvest.style_candidates)}"
    )
    by_label = group_by_label(classified)
    print(f"{len(classified)} phrases; head words known: {len(head_words)}; implied names: {len(implied_names)}")
    for label in REPORT_LABEL_ORDER:
        items = by_label.get(label, [])
        print(f"\n== {label}: {len(items)} ==")
        for item in items[: arguments.show]:
            pages = sorted(item.phrase.pages)
            shown = ",".join(map(str, pages[:5])) + ("..." if len(pages) > 5 else "")
            forms = f"  forms: {dict(item.phrase.forms)}" if len(item.phrase.forms) > 1 else ""
            print(f"  {item.phrase.total_count:>3}  {item.phrase.best_form}  [p.{shown}]{forms}")

    if arguments.labels_csv is not None:
        labels_path = arguments.labels_csv
        if labels_path == pathlib.Path():
            labels_path = phrase_labels.default_labels_path(arguments.pdf_path, arguments.markdown_output)
        existing_count, added_count = phrase_labels.write_phrase_labels_csv(labels_path, classified)
        label_counts = phrase_labels.count_labels(phrase_labels.read_phrase_labels_csv(labels_path))
        print(f"\nPhrase-labels CSV {labels_path}: {existing_count} rows kept, {added_count} added.")
        print(f"Labels: {label_counts}")

    if arguments.markdown_output:
        write_harvest_markdown(
            harvest,
            arguments.pdf_path.name,
            ", ".join(sorted(state_codes)),
            arguments.markdown_output,
            arguments.overwrite,
        )
        print(f"\nWrote {arguments.markdown_output}")


if __name__ == "__main__":
    main()
