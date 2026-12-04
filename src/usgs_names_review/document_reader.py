"""Read a PDF into scoped, page-tagged text for a names review.

What "scoped" means here (all settings are in ``ReaderConfig``):

* Running headers and page numbers are removed, and used to work out the printed page number
  of each PDF page (PDF page 13 may be printed page 1).
* Reference lists are removed, from a "References Cited" heading to the next "Appendix N."
  heading (or the end of the document). Reports may have one list or one per appendix.
* Contents pages and the lists of figures and tables (front matter) are skipped.
  Cover and title pages are skipped only if the caller lists them in ``skip_pages``.
* Rotated figure labels that the PDF stores one letter per line ("T o w e r  C r e e k") are
  put back together.
* Text is cleaned: soft hyphens, zero-width spaces, ligatures, and unusual spaces.

Everything removed is accounted for (``PageRecord.excluded_reason``, ``reference_line_count``,
``ScopedDocument.warnings``) so a reviewer can see what was not read.

Limits: names that exist only as raster images are not extracted. Pages with little text
and some images are reported as warnings.

Command line::

    python -m usgs_names_review.document_reader report.pdf --skip-pages 1,2,3 --find "Haskell Lake" "Tower Creek"
"""

from __future__ import annotations

import argparse
import collections
import dataclasses
import pathlib
import re
import unicodedata
from collections.abc import Iterable, Sequence

import pymupdf

# --- Constants -------------------------------------------------------------------

SOFT_HYPHEN: str = "\u00ad"
ZERO_WIDTH_SPACE: str = "\u200b"
BLOCK_TYPE_TEXT: int = 0

DEFAULT_HEADER_ZONE_FRACTION: float = 0.075  # top of page, as a fraction of page height
DEFAULT_FOOTER_ZONE_FRACTION: float = 0.94  # bottom of page, as a fraction of page height
MINIMUM_REPEAT_PAGES: int = 3  # a header text must repeat on at least this many pages
MINIMUM_REPEAT_FRACTION: float = 0.2  # ... and on at least this fraction of the pages
MINIMUM_LETTER_RUN_LINES: int = 4
MAXIMUM_LETTER_LINE_LENGTH: int = 2
MINIMUM_DISTINCT_LETTERS_IN_LABEL: int = 3
CONTENTS_LEADER_THRESHOLD: int = 8  # dotted-leader lines that mark a contents page
FALLBACK_FRONT_MATTER_PAGES: int = 15
LOW_TEXT_CHARACTER_LIMIT: int = 50
MINIMUM_OFFSET_VOTES: int = 3

DEFAULT_REFERENCE_HEADING_PATTERN: str = (
    r"^(References( Cited)?|Literature Cited|Selected References|Bibliography)\s*[.\d\s]*$"
)
DEFAULT_REFERENCE_END_PATTERN: str = r"^Appendix\s+[A-Z0-9]+[.:]?\s+\S"
CONTENTS_HEADINGS: frozenset[str] = frozenset(
    {"contents", "figures", "tables", "list of figures", "list of tables", "table of contents"}
)
LEADER_PATTERN: re.Pattern[str] = re.compile(r"\.{5,}\s*\w+\s*$")
CAPTION_PATTERN: re.Pattern[str] = re.compile(r"^(Figure|Table)\s+S?\d+(\.\d+)?[.:]")
ROMAN_NUMERAL_PATTERN: re.Pattern[str] = re.compile(r"^[ivxlcdm]{1,6}$")
ARABIC_PAGE_PATTERN: re.Pattern[str] = re.compile(r"^\d{1,3}$")
LEADING_NUMBER_PATTERN: re.Pattern[str] = re.compile(r"^(\d{1,3}) (\S.*)$")
TRAILING_NUMBER_PATTERN: re.Pattern[str] = re.compile(r"^(\S.*) (\d{1,3})$")
LETTER_LINE_PATTERN: re.Pattern[str] = re.compile(r"^[A-Za-z'\u2019-]{1,2}$")
LINE_NUMBER_PATTERN: re.Pattern[str] = re.compile(r"^\d{1,3}$")
MINIMUM_LINE_NUMBERS_PER_PAGE: int = 15
MINIMUM_RISING_FRACTION: float = 0.8  # share of steps that rise, on a numbered page
MINIMUM_NUMBERED_PAGE_FRACTION: float = 0.4  # share of text pages that must look numbered
HEADING_MAXIMUM_LINES: int = 2  # a heading block has at most this many lines
HEADING_MARK: str = "."  # added after a heading line by ``ScopedDocument.page_text(mark_headings=True)``
HEADING_ENDING_PUNCTUATION: str = ".?!:;,"  # a block ending like this is a sentence, not a heading
BOUNDING_BOX_DECIMALS: int = 0  # block boxes from two PyMuPDF modes are matched after rounding
FONT_SIZE_DECIMALS: int = 1


# --- Configuration and data structures -------------------------------------------


@dataclasses.dataclass(frozen=True)
class ReaderConfig:
    """Settings for ``read_pdf``.

    Attributes:
        skip_pages: PDF page numbers (1-based) to leave out entirely, for example the cover
            and title pages.
        reference_heading_pattern: Regex (whole line) that starts a reference list.
        reference_end_pattern: Regex (start of line) that ends a reference list.
        header_zone_fraction: Text blocks that end above this fraction of the page height are
            candidates for running headers.
        footer_zone_fraction: Text blocks that start below this fraction are candidates for
            running footers.
        line_numbers: How to treat margin line numbers (lines holding only 1 to 3 digits):
            ``"auto"`` removes them if most text pages carry a rising run of them,
            ``"remove"`` always removes them, ``"keep"`` never does.
    """

    skip_pages: tuple[int, ...] = ()
    reference_heading_pattern: str = DEFAULT_REFERENCE_HEADING_PATTERN
    reference_end_pattern: str = DEFAULT_REFERENCE_END_PATTERN
    header_zone_fraction: float = DEFAULT_HEADER_ZONE_FRACTION
    footer_zone_fraction: float = DEFAULT_FOOTER_ZONE_FRACTION
    line_numbers: str = "auto"


@dataclasses.dataclass
class RawBlock:
    """A text block from a page, before scoping.

    Attributes:
        top_fraction: Top edge as a fraction of page height.
        bottom_fraction: Bottom edge as a fraction of page height.
        raw_lines: The block's lines exactly as extracted.
        font_size: Point size of the block's most common style (0.0 if unknown).
        font_name: Font name of the block's most common style (empty if unknown).
        is_heading: True if the block looks like a heading (see ``mark_headings``).
    """

    top_fraction: float
    bottom_fraction: float
    raw_lines: list[str]
    font_size: float = 0.0
    font_name: str = ""
    is_heading: bool = False


@dataclasses.dataclass
class PageRecord:
    """One PDF page after scoping.

    Attributes:
        pdf_page: PDF page number (1-based).
        printed_page: Printed page label (for example "3" or "iii"), or None if unknown.
        lines: Cleaned body lines kept for review. A line that ends with a soft hyphen was
            broken mid-word; ``ScopedDocument.page_text`` rejoins it.
        image_count: Number of embedded images on the page.
        character_count: Characters of text extracted from the page, before scoping.
        excluded_reason: Why the whole page was left out, or None if it was kept.
        captions: Figure and table caption lines found on the page.
        reference_line_count: Lines dropped because they were in a reference list.
        running_header_count: Header and footer blocks removed.
        heading_lines: Cleaned text of the last line of each heading block (see ``mark_headings``).
    """

    pdf_page: int
    printed_page: str | None
    lines: list[str]
    image_count: int
    character_count: int
    excluded_reason: str | None = None
    captions: list[str] = dataclasses.field(default_factory=list)
    reference_line_count: int = 0
    running_header_count: int = 0
    heading_lines: set[str] = dataclasses.field(default_factory=set)


@dataclasses.dataclass
class ScopedDocument:
    """A PDF read and scoped for review.

    Attributes:
        label: Short label for the document, for example "MS" or "SI".
        path: Source file.
        pages: Every page, in order, including excluded ones (see ``excluded_reason``).
        printed_page_offset: PDF page minus printed page for arabic-numbered pages, or None.
        warnings: Plain-language notes about what could not be handled.
    """

    label: str
    path: pathlib.Path
    pages: list[PageRecord]
    printed_page_offset: int | None
    warnings: list[str]

    def kept_pages(self) -> list[PageRecord]:
        """Return the pages that were not excluded as a whole."""
        return [page for page in self.pages if page.excluded_reason is None]

    def page_text(self, pdf_page: int, mark_headings: bool = False) -> str:
        """Return one page's kept text as a single string, with wrapped lines rejoined.

        Args:
            pdf_page: PDF page number (1-based).
            mark_headings: If True, add a period after each heading line so that a heading with no ending
                punctuation is not read as part of the sentence that follows it.

        Returns:
            The page text, or an empty string for an excluded or unknown page.
        """
        for page in self.pages:
            if page.pdf_page == pdf_page and page.excluded_reason is None:
                lines = page.lines
                if mark_headings and page.heading_lines:
                    lines = [f"{line}{HEADING_MARK}" if line in page.heading_lines else line for line in lines]
                return join_wrapped_lines(lines)
        return ""

    def count_instances(self, name: str, case_sensitive: bool = True) -> dict[int, int]:
        """Count a name on each kept page.

        Matching ignores line breaks and differences in spacing, and requires whole words.

        Args:
            name: The name to find.
            case_sensitive: Whether capitalization must match.

        Returns:
            A dict of PDF page number to count (pages with no hits are omitted).
        """
        words = [re.escape(word) for word in name.split()]
        pattern = re.compile(
            r"(?<!\w)" + r"\s+".join(words) + r"(?!\w)",
            0 if case_sensitive else re.IGNORECASE,
        )
        counts: dict[int, int] = {}
        for page in self.kept_pages():
            hits = len(pattern.findall(join_wrapped_lines(page.lines)))
            if hits:
                counts[page.pdf_page] = hits
        return counts


# --- Text cleaning (pure functions) ----------------------------------------------


def clean_line(raw_line: str) -> str:
    """Clean one extracted line.

    Applies Unicode compatibility normalization (ligatures, unusual spaces), removes
    zero-width spaces and soft hyphens, and collapses whitespace. A soft hyphen at the very
    end of the line is kept as a marker that the word continues on the next line.

    Args:
        raw_line: The line as extracted.

    Returns:
        The cleaned line (possibly ending in a soft hyphen).
    """
    normalized = unicodedata.normalize("NFKC", raw_line).replace(ZERO_WIDTH_SPACE, "")
    ends_mid_word = normalized.rstrip().endswith(SOFT_HYPHEN)
    collapsed = re.sub(r"\s+", " ", normalized.replace(SOFT_HYPHEN, "")).strip()
    return collapsed + SOFT_HYPHEN if ends_mid_word and collapsed else collapsed


def join_wrapped_lines(lines: Iterable[str]) -> str:
    """Join cleaned lines into running text.

    A line that ends with a soft hyphen is joined to the next line with no space and no
    hyphen. A line that ends with a hard hyphen after a letter, followed by a lowercase
    letter, is joined with no space and the hyphen kept. Other lines are joined with a space.

    Args:
        lines: Cleaned lines (see ``clean_line``).

    Returns:
        One string.
    """
    text = ""
    for line in lines:
        if not line:
            continue
        if not text:
            text = line
        elif text.endswith(SOFT_HYPHEN):
            text = text[:-1] + line
        elif text.endswith("-") and text[-2:-1].isalpha() and line[:1].islower():
            text += line
        else:
            text += " " + line
    return text.rstrip(SOFT_HYPHEN)


def join_split_letter_runs(raw_lines: Sequence[str]) -> list[str]:
    """Rebuild labels that a PDF stores one letter (or two) per line.

    A run of at least ``MINIMUM_LETTER_RUN_LINES`` consecutive short letter lines is joined.
    A word break is inserted where the raw line ends in a space, or where a lowercase letter
    is followed by an uppercase one. A run is left alone if the result does not look like a
    word (for example unit codes such as "g g g g").

    Args:
        raw_lines: The lines of one text block, as extracted (trailing spaces intact).

    Returns:
        The lines with valid letter runs replaced by one joined line.
    """
    result: list[str] = []
    index = 0
    while index < len(raw_lines):
        run_end = index
        while run_end < len(raw_lines) and LETTER_LINE_PATTERN.match(raw_lines[run_end].strip()):
            run_end += 1
        run = raw_lines[index:run_end]
        if len(run) >= MINIMUM_LETTER_RUN_LINES:
            joined = _join_letter_run(run)
            if joined is not None:
                result.append(joined)
                index = run_end
                continue
        result.append(raw_lines[index])
        index += 1
    return result


def _join_letter_run(run: Sequence[str]) -> str | None:
    """Join one run of letter lines, or return None if it does not look like a word."""
    pieces = [line.strip() for line in run]
    text = ""
    for position, piece in enumerate(pieces):
        text += piece
        is_last = position == len(pieces) - 1
        next_piece = "" if is_last else pieces[position + 1]
        raw_ends_with_space = run[position] != run[position].rstrip()
        lowercase_then_uppercase = piece[-1:].islower() and next_piece[:1].isupper()
        if not is_last and (raw_ends_with_space or lowercase_then_uppercase):
            text += " "
    letters = {character.lower() for character in text if character.isalpha()}
    has_lowercase = any(character.islower() for character in text)
    if len(letters) < MINIMUM_DISTINCT_LETTERS_IN_LABEL or not has_lowercase:
        return None
    return text


@dataclasses.dataclass(frozen=True)
class PageNumberMatch:
    """A running-header text that carries a page number.

    Attributes:
        printed_label: The page label found ("3", "iii").
        is_arabic: True for arabic numerals.
        title_text: The running title around the number, if any.
    """

    printed_label: str
    is_arabic: bool
    title_text: str


def match_page_number_text(text: str) -> PageNumberMatch | None:
    """Recognize header or footer text that carries a page number.

    Handles a bare number or roman numeral, a leading number plus title ("2 Hydrology of..."),
    and a title plus trailing number ("Introduction 3").

    Args:
        text: Cleaned header text.

    Returns:
        A ``PageNumberMatch``, or None if the text has no page number.
    """
    stripped = text.strip()
    if ARABIC_PAGE_PATTERN.match(stripped):
        return PageNumberMatch(stripped, True, "")
    if ROMAN_NUMERAL_PATTERN.match(stripped):
        return PageNumberMatch(stripped, False, "")
    leading = LEADING_NUMBER_PATTERN.match(stripped)
    if leading:
        return PageNumberMatch(leading.group(1), True, leading.group(2))
    trailing = TRAILING_NUMBER_PATTERN.match(stripped)
    if trailing:
        return PageNumberMatch(trailing.group(2), True, trailing.group(1))
    return None


def format_page_list(pages: Sequence[int]) -> str:
    """Format page numbers for the Instances column.

    Args:
        pages: Page numbers.

    Returns:
        "p. 4" for one page, "pp. 2, 5" for several, or "" for none.
    """
    if not pages:
        return ""
    ordered = sorted(set(pages))
    prefix = "p. " if len(ordered) == 1 else "pp. "
    return prefix + ", ".join(str(page) for page in ordered)


# --- PDF reading -------------------------------------------------------------------


def extract_raw_blocks(page: pymupdf.Page) -> list[RawBlock]:
    """Extract the text blocks of one page in content-stream order.

    Args:
        page: A PyMuPDF page.

    Returns:
        Text blocks with their vertical position as fractions of the page height.
    """
    height = page.rect.height
    style_by_box: dict[tuple[int, ...], tuple[float, str]] = {}
    for dict_block in page.get_text("dict")["blocks"]:
        if dict_block["type"] == BLOCK_TYPE_TEXT:
            style_by_box[_box_key(dict_block["bbox"])] = _dominant_style(dict_block)
    blocks: list[RawBlock] = []
    for x0, y0, x1, y1, text, _block_number, block_type in page.get_text("blocks"):
        if block_type != BLOCK_TYPE_TEXT or not text.strip():
            continue
        font_size, font_name = style_by_box.get(_box_key((x0, y0, x1, y1)), (0.0, ""))
        blocks.append(RawBlock(y0 / height, y1 / height, text.split("\n"), font_size, font_name))
    return blocks


def _box_key(box: Sequence[float]) -> tuple[int, ...]:
    """Round a bounding box so that the same block matches between PyMuPDF's "blocks" and "dict" modes."""
    return tuple(round(value, BOUNDING_BOX_DECIMALS) for value in box)


def _dominant_style(dict_block: dict) -> tuple[float, str]:
    """Return the (font size, font name) that covers the most characters of a "dict"-mode text block."""
    characters_by_style: collections.Counter[tuple[float, str]] = collections.Counter()
    for line in dict_block["lines"]:
        for span in line["spans"]:
            characters_by_style[(round(span["size"], FONT_SIZE_DECIMALS), span["font"])] += len(span["text"])
    if not characters_by_style:
        return (0.0, "")
    return characters_by_style.most_common(1)[0][0]


def find_body_style(blocks_by_page: dict[int, list[RawBlock]]) -> tuple[float, str] | None:
    """Find the font size and name that cover the most characters in the document.

    Args:
        blocks_by_page: Raw blocks for every page.

    Returns:
        The body style, or None if no block carries font information.
    """
    characters_by_style: collections.Counter[tuple[float, str]] = collections.Counter()
    for blocks in blocks_by_page.values():
        for block in blocks:
            if block.font_name:
                characters_by_style[(block.font_size, block.font_name)] += sum(len(line) for line in block.raw_lines)
    if not characters_by_style:
        return None
    return characters_by_style.most_common(1)[0][0]


def mark_headings(blocks_by_page: dict[int, list[RawBlock]]) -> dict[int, list[RawBlock]]:
    """Mark blocks that look like headings.

    A heading block is short (at most ``HEADING_MAXIMUM_LINES`` lines), does not end like a sentence, and is set
    in a different font size or font name than the body text of the document. The harvest uses the mark to keep a
    heading ("Lake Levels") from running into the first word of the paragraph below it.

    Args:
        blocks_by_page: Raw blocks for every page.

    Returns:
        New block lists with ``is_heading`` set. If the document has no font information, nothing is marked.
    """
    body_style = find_body_style(blocks_by_page)
    if body_style is None:
        return blocks_by_page
    marked: dict[int, list[RawBlock]] = {}
    for pdf_page, blocks in blocks_by_page.items():
        marked_blocks: list[RawBlock] = []
        for block in blocks:
            lines = [line.strip() for line in block.raw_lines if line.strip()]
            is_heading = (
                bool(lines)
                and bool(block.font_name)
                and (block.font_size, block.font_name) != body_style
                and block.font_size >= body_style[0]  # map labels, table text, and captions are smaller
                and len(lines) <= HEADING_MAXIMUM_LINES
                and not lines[-1].endswith(tuple(HEADING_ENDING_PUNCTUATION))
            )
            marked_blocks.append(dataclasses.replace(block, is_heading=is_heading))
        marked[pdf_page] = marked_blocks
    return marked


def _block_text(block: RawBlock) -> str:
    """Return a block's text as one cleaned line."""
    return clean_line(" ".join(block.raw_lines)).rstrip(SOFT_HYPHEN)


def _header_key(text: str) -> str:
    """Return a comparison key for header text: lowercase with digits removed."""
    return re.sub(r"\d+", "", text).strip().lower()


def _is_in_zone(block: RawBlock, config: ReaderConfig) -> bool:
    """Whether a block lies in the header or footer zone."""
    return block.bottom_fraction <= config.header_zone_fraction or block.top_fraction >= config.footer_zone_fraction


def find_repeated_zone_keys(blocks_by_page: dict[int, list[RawBlock]], config: ReaderConfig) -> set[str]:
    """Find header and footer texts that repeat across many pages.

    Args:
        blocks_by_page: Raw blocks for every page.
        config: Reader settings.

    Returns:
        Digit-free keys of header or footer texts seen on enough pages.
    """
    page_count = len(blocks_by_page)
    threshold = max(MINIMUM_REPEAT_PAGES, int(MINIMUM_REPEAT_FRACTION * page_count))
    pages_per_key: collections.Counter[str] = collections.Counter()
    for blocks in blocks_by_page.values():
        keys_on_page = {_header_key(_block_text(block)) for block in blocks if _is_in_zone(block, config)}
        pages_per_key.update(key for key in keys_on_page if key)
    return {key for key, count in pages_per_key.items() if count >= threshold}


def estimate_printed_page_offset(votes: Sequence[int]) -> int | None:
    """Pick the most common PDF-minus-printed page difference.

    Args:
        votes: One value per page that showed an arabic page number in its header.

    Returns:
        The offset, or None if fewer than ``MINIMUM_OFFSET_VOTES`` pages agree.
    """
    if not votes:
        return None
    offset, count = collections.Counter(votes).most_common(1)[0]
    return offset if count >= MINIMUM_OFFSET_VOTES else None


def is_contents_page(lines: Sequence[str]) -> bool:
    """Whether a front-matter page is a contents page or a list of figures or tables.

    Args:
        lines: Cleaned, non-empty lines of the page (page-number header already removed).

    Returns:
        True if the page has many dotted-leader lines, or starts with a contents heading.
    """
    leader_lines = sum(1 for line in lines if LEADER_PATTERN.search(line))
    if leader_lines >= CONTENTS_LEADER_THRESHOLD:
        return True
    leading_lines = [line.strip().lower() for line in lines[:4]]
    return any(line in CONTENTS_HEADINGS for line in leading_lines)


def has_rising_line_numbers(values: Sequence[int]) -> bool:
    """Whether a page's digit-only lines look like margin line numbers.

    Args:
        values: The integers on the page's digit-only lines, in extraction order.

    Returns:
        True if there are at least ``MINIMUM_LINE_NUMBERS_PER_PAGE`` and most steps rise.
    """
    if len(values) < MINIMUM_LINE_NUMBERS_PER_PAGE:
        return False
    rises = sum(1 for earlier, later in zip(values, values[1:]) if later > earlier)
    return rises / (len(values) - 1) >= MINIMUM_RISING_FRACTION


def detect_line_numbers(blocks_by_page: dict[int, list[RawBlock]]) -> bool:
    """Decide whether the document carries margin line numbers.

    Args:
        blocks_by_page: Raw blocks for every page.

    Returns:
        True if at least ``MINIMUM_NUMBERED_PAGE_FRACTION`` of the pages with text look numbered.
    """
    text_pages = 0
    numbered_pages = 0
    for blocks in blocks_by_page.values():
        values = [
            int(line.strip()) for block in blocks for line in block.raw_lines if LINE_NUMBER_PATTERN.match(line.strip())
        ]
        if blocks:
            text_pages += 1
        if has_rising_line_numbers(values):
            numbered_pages += 1
    return text_pages > 0 and numbered_pages / text_pages >= MINIMUM_NUMBERED_PAGE_FRACTION


def remove_line_number_lines(blocks_by_page: dict[int, list[RawBlock]]) -> dict[int, list[RawBlock]]:
    """Drop digit-only lines (and blocks left empty) from every page.

    Args:
        blocks_by_page: Raw blocks for every page.

    Returns:
        New block lists without margin line numbers.
    """
    cleaned: dict[int, list[RawBlock]] = {}
    for pdf_page, blocks in blocks_by_page.items():
        kept_blocks: list[RawBlock] = []
        for block in blocks:
            lines = [line for line in block.raw_lines if not LINE_NUMBER_PATTERN.match(line.strip())]
            if any(line.strip() for line in lines):
                kept_blocks.append(dataclasses.replace(block, raw_lines=lines))
        cleaned[pdf_page] = kept_blocks
    return cleaned


def read_pdf(
    pdf_path: pathlib.Path,
    label: str = "DOC",
    config: ReaderConfig = ReaderConfig(),
) -> ScopedDocument:
    """Read and scope a PDF for review.

    Args:
        pdf_path: The PDF file.
        label: Short label used in instance lists ("MS", "SI", ...).
        config: Scoping settings.

    Returns:
        A ``ScopedDocument``. Nothing is dropped silently: see ``PageRecord`` and ``warnings``.
    """
    warnings: list[str] = []
    document = pymupdf.open(pdf_path)
    blocks_by_page: dict[int, list[RawBlock]] = {}
    image_counts: dict[int, int] = {}
    for page_index, page in enumerate(document, start=1):
        blocks_by_page[page_index] = extract_raw_blocks(page)
        image_counts[page_index] = len(page.get_images())
    document.close()

    remove_numbers = config.line_numbers == "remove" or (
        config.line_numbers == "auto" and detect_line_numbers(blocks_by_page)
    )
    if remove_numbers:
        blocks_by_page = remove_line_number_lines(blocks_by_page)
        warnings.append("Margin line numbers were detected and removed. Locators are PDF pages.")

    repeated_keys = find_repeated_zone_keys(blocks_by_page, config)
    blocks_by_page = mark_headings(blocks_by_page)

    # Pass 1: split each page into header text (page numbers) and body blocks.
    printed_labels: dict[int, PageNumberMatch] = {}
    body_blocks_by_page: dict[int, list[RawBlock]] = {}
    removed_header_counts: dict[int, int] = {}
    for pdf_page, blocks in blocks_by_page.items():
        body_blocks: list[RawBlock] = []
        removed = 0
        for block in blocks:
            if _is_in_zone(block, config):
                text = _block_text(block)
                page_number_match = match_page_number_text(text)
                if page_number_match is not None or _header_key(text) in repeated_keys:
                    removed += 1
                    if page_number_match is not None and pdf_page not in printed_labels:
                        printed_labels[pdf_page] = page_number_match
                    continue
            body_blocks.append(block)
        body_blocks_by_page[pdf_page] = body_blocks
        removed_header_counts[pdf_page] = removed

    offset = estimate_printed_page_offset(
        [pdf_page - int(match.printed_label) for pdf_page, match in printed_labels.items() if match.is_arabic]
    )
    if offset is None:
        warnings.append("Could not work out the printed page numbers. Locators are PDF pages only.")

    first_arabic_pdf_page = min(
        (pdf_page for pdf_page, match in printed_labels.items() if match.is_arabic), default=None
    )
    front_matter_limit = first_arabic_pdf_page - 1 if first_arabic_pdf_page else FALLBACK_FRONT_MATTER_PAGES

    reference_heading = re.compile(config.reference_heading_pattern, re.IGNORECASE)
    reference_end = re.compile(config.reference_end_pattern)
    in_references = False
    reference_headings_found = 0
    pages: list[PageRecord] = []

    # Pass 2: build page records with exclusions and the reference state machine.
    for pdf_page, body_blocks in body_blocks_by_page.items():
        lines: list[str] = []
        # Rotated labels arrive as one block per letter, so letter runs are joined across
        # the blocks of the whole page, in content-stream order.
        page_raw_lines = [line for block in body_blocks for line in block.raw_lines if line.strip()]
        for line in join_split_letter_runs(page_raw_lines):
            cleaned = clean_line(line)
            if cleaned:
                lines.append(cleaned)
        character_count = sum(len(line) for line in lines)
        match = printed_labels.get(pdf_page)
        if match is not None:
            printed_page: str | None = match.printed_label
        elif offset is not None and first_arabic_pdf_page and pdf_page >= first_arabic_pdf_page:
            printed_page = str(pdf_page - offset)
        else:
            printed_page = None

        record = PageRecord(
            pdf_page=pdf_page,
            printed_page=printed_page,
            lines=[],
            image_count=image_counts[pdf_page],
            character_count=character_count,
            running_header_count=removed_header_counts[pdf_page],
            heading_lines={
                clean_line([line for line in block.raw_lines if line.strip()][-1])
                for block in body_blocks
                if block.is_heading
            },
        )
        if pdf_page in config.skip_pages:
            record.excluded_reason = "skip_pages (caller)"
        elif pdf_page <= front_matter_limit and is_contents_page(lines):
            record.excluded_reason = "contents or list of figures/tables"
        else:
            kept: list[str] = []
            for line in lines:
                visible = line.rstrip(SOFT_HYPHEN)
                if reference_heading.match(visible):
                    in_references = True
                    reference_headings_found += 1
                    record.reference_line_count += 1
                    continue
                if in_references and reference_end.match(visible):
                    in_references = False
                if in_references:
                    record.reference_line_count += 1
                    continue
                kept.append(line)
                if CAPTION_PATTERN.match(visible):
                    record.captions.append(visible)
            record.lines = kept
        pages.append(record)

    if reference_headings_found == 0:
        warnings.append("No reference-list heading found. Reference lists, if any, were NOT removed.")
    for record in pages:
        if (
            record.excluded_reason is None
            and record.character_count < LOW_TEXT_CHARACTER_LIMIT
            and record.image_count > 0
        ):
            warnings.append(
                f"PDF page {record.pdf_page} has almost no text but {record.image_count} image(s): "
                "names may be in raster form and need a person to read them."
            )
    if in_references and pages:
        warnings.append("The document ends inside a reference list (normal for a last section).")

    return ScopedDocument(
        label=label,
        path=pdf_path,
        pages=pages,
        printed_page_offset=offset,
        warnings=warnings,
    )


# --- Command line ------------------------------------------------------------------


def main() -> None:
    """Read a PDF and print a scoping summary and optional instance counts."""
    parser = argparse.ArgumentParser(description="Read and scope a PDF for a names review.")
    parser.add_argument("pdf_path", type=pathlib.Path)
    parser.add_argument("--label", default="DOC")
    parser.add_argument("--skip-pages", default="", help="Comma-separated PDF pages to skip")
    parser.add_argument("--find", nargs="*", default=[], help="Names to count")
    arguments = parser.parse_args()

    skip_pages = tuple(int(item) for item in arguments.skip_pages.split(",") if item.strip())
    scoped = read_pdf(arguments.pdf_path, arguments.label, ReaderConfig(skip_pages=skip_pages))

    kept = scoped.kept_pages()
    print(f"{scoped.path.name}: {len(scoped.pages)} pages, {len(kept)} kept")
    print(f"printed page offset (PDF minus printed): {scoped.printed_page_offset}")
    excluded = [(page.pdf_page, page.excluded_reason) for page in scoped.pages if page.excluded_reason]
    print(f"excluded pages: {excluded}")
    reference_pages = [page.pdf_page for page in scoped.pages if page.reference_line_count]
    print(f"pages with reference-list lines removed: {reference_pages}")
    for warning in scoped.warnings:
        print(f"WARNING: {warning}")
    for name in arguments.find:
        counts = scoped.count_instances(name)
        print(f"{name}: {sum(counts.values())} hits on {format_page_list(list(counts))}")


if __name__ == "__main__":
    main()
