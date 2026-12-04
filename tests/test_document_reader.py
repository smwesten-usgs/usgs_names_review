"""Tests for document_reader.

Pure functions are tested directly. The reader itself is tested on small synthetic PDFs built
with PyMuPDF in a temp folder, so no real reports are needed.

Run from the repository root::

    python -m pytest -q
"""

from __future__ import annotations

import pathlib

import pymupdf
import pytest

from usgs_names_review import document_reader as reader

HEADER_BASELINE_Y = 40
BODY_START_Y = 100
LINE_SPACING = 16
LEFT_MARGIN = 72
FONT_SIZE = 11
HEADER_FONT_SIZE = 9
REPORT_TITLE = "Test Report Title"
CONTENTS_LINE_COUNT = 9


# --- clean_line ---------------------------------------------------------------------


def test_clean_line_removes_soft_hyphen_inside_a_line() -> None:
    assert reader.clean_line("hydrol\u00adogy of the lake") == "hydrology of the lake"


def test_clean_line_keeps_trailing_soft_hyphen_as_a_marker() -> None:
    assert reader.clean_line("the Lac du Flam\u00ad ") == "the Lac du Flam\u00ad"


def test_clean_line_fixes_spaces_ligatures_and_zero_width_characters() -> None:
    assert reader.clean_line("Haskell\u00a0Lake\u200b  \ufb01sh") == "Haskell Lake fish"


# --- join_wrapped_lines --------------------------------------------------------------


def test_join_wrapped_lines_rejoins_soft_hyphen_without_space_or_hyphen() -> None:
    assert reader.join_wrapped_lines(["Lac du Flam\u00ad", "beau Reservation"]) == "Lac du Flambeau Reservation"


def test_join_wrapped_lines_keeps_hard_hyphen_before_lowercase() -> None:
    assert reader.join_wrapped_lines(["a peri-", "meter"]) == "a peri-meter"


def test_join_wrapped_lines_uses_a_space_otherwise() -> None:
    assert reader.join_wrapped_lines(["Haskell", "Lake", "", "Tower Creek"]) == "Haskell Lake Tower Creek"
    # A hard hyphen before an uppercase letter is not a word wrap.
    assert reader.join_wrapped_lines(["Au Gres-", "Rifle"]) == "Au Gres- Rifle"


# --- join_split_letter_runs ----------------------------------------------------------


def test_letter_run_with_trailing_space_marks_word_break() -> None:
    lines = ["T", "o", "w", "e", "r ", "C", "r", "e", "e", "k"]
    assert reader.join_split_letter_runs(lines) == ["Tower Creek"]


def test_letter_run_breaks_between_lowercase_and_uppercase() -> None:
    lines = ["B", "e", "a", "r", "R", "i", "v", "er"]
    assert reader.join_split_letter_runs(lines) == ["Bear River"]


def test_letter_run_leaves_repeated_unit_codes_alone() -> None:
    lines = ["g", "g", "g", "g"]
    assert reader.join_split_letter_runs(lines) == lines


def test_letter_run_leaves_short_runs_digits_and_prose_alone() -> None:
    assert reader.join_split_letter_runs(["T", "o", "w"]) == ["T", "o", "w"]
    assert reader.join_split_letter_runs(["0", "2", "4", "6"]) == ["0", "2", "4", "6"]
    prose = ["Haskell Lake is a lake.", "It lies north of Tower Creek."]
    assert reader.join_split_letter_runs(prose) == prose


def test_letter_run_keeps_surrounding_lines() -> None:
    lines = ["Figure 4.", "T", "o", "w", "e", "r", "Scale"]
    assert reader.join_split_letter_runs(lines) == ["Figure 4.", "Tower", "Scale"]


# --- page numbers --------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "label", "is_arabic", "title"),
    [
        ("3", "3", True, ""),
        ("iii", "iii", False, ""),
        ("2 Hydrology of Haskell Lake", "2", True, "Hydrology of Haskell Lake"),
        ("Introduction 3", "3", True, "Introduction"),
        ("Appendix 8 63", "63", True, "Appendix 8"),
    ],
)
def test_match_page_number_text(text: str, label: str, is_arabic: bool, title: str) -> None:
    match = reader.match_page_number_text(text)
    assert match is not None
    assert (match.printed_label, match.is_arabic, match.title_text) == (label, is_arabic, title)


def test_match_page_number_text_ignores_text_without_a_number() -> None:
    assert reader.match_page_number_text("Haskell Lake") is None
    assert reader.match_page_number_text("89\u00b036'") is None


def test_estimate_printed_page_offset_needs_enough_agreement() -> None:
    assert reader.estimate_printed_page_offset([12, 12, 12, 11]) == 12
    assert reader.estimate_printed_page_offset([12, 12]) is None
    assert reader.estimate_printed_page_offset([]) is None


def test_format_page_list() -> None:
    assert reader.format_page_list([4]) == "p. 4"
    assert reader.format_page_list([5, 2, 5]) == "pp. 2, 5"
    assert reader.format_page_list([]) == ""


# --- contents pages -------------------------------------------------------------------


def test_is_contents_page_by_heading_or_leaders() -> None:
    assert reader.is_contents_page(["Contents", "Abstract.....1"])
    assert reader.is_contents_page(["Tables", "1."])
    leader_lines = [f"Section {n} ........ {n}" for n in range(reader.CONTENTS_LEADER_THRESHOLD)]
    assert reader.is_contents_page(leader_lines)
    assert not reader.is_contents_page(["Haskell Lake is a lake.", "Tower Creek flows out."])


# --- synthetic PDFs ---------------------------------------------------------------------


def add_page(
    document: pymupdf.Document,
    header: str | None,
    body_lines: list[str],
    letter_label: str | None = None,
) -> None:
    """Add a page with an optional running header, body lines, and an optional rotated label."""
    page = document.new_page(width=612, height=792)
    if header:
        page.insert_text((LEFT_MARGIN, HEADER_BASELINE_Y), header, fontsize=HEADER_FONT_SIZE)
    for line_number, line in enumerate(body_lines):
        page.insert_text((LEFT_MARGIN, BODY_START_Y + LINE_SPACING * line_number), line, fontsize=FONT_SIZE)
    if letter_label:
        # One insert per character, like a PDF that stores rotated labels letter by letter.
        for position, character in enumerate(letter_label):
            page.insert_text((400, 300 + 14 * position), character, fontsize=FONT_SIZE)


def build_report_pdf(path: pathlib.Path, with_references: bool = True) -> pathlib.Path:
    """Build an 8-page report: title, contents, body, figure labels, references, appendix."""
    document = pymupdf.open()
    add_page(document, None, ["Hydrology of Haskell Lake"])  # 1: title page
    contents = ["Contents"] + [f"Section {n} ........ {n}" for n in range(1, reader.CONTENTS_LEADER_THRESHOLD + 1)]
    add_page(document, "v", contents)  # 2: contents (printed v)
    add_page(
        document, "Introduction 1", ["Haskell Lake is near Tower Creek.", "Haskell Lake drains south."]
    )  # 3: printed 1
    add_page(
        document, f"2   {REPORT_TITLE}", ["Figure 1. Map of the study area."], letter_label="Tower Creek"
    )  # 4: printed 2
    if with_references:
        add_page(
            document,
            "Methods 3",
            ["The Squirrel River flows north.", "References Cited", "Smith, 2020, Haskell Lake study."],
        )  # 5
        add_page(document, f"4   {REPORT_TITLE}", ["Jones, 2019, Tower Creek flow."])  # 6: still references
        add_page(document, "Appendix 1 5", ["Appendix 1. Extra Data", "Squaw Lake is mentioned here."])  # 7
        add_page(document, f"6   {REPORT_TITLE}", ["Last page about Haskell Lake."])  # 8
    else:
        add_page(document, "Methods 3", ["The Squirrel River flows north."])
        add_page(document, f"4   {REPORT_TITLE}", ["More text."])
        add_page(document, "Summary 5", ["Still more text."])
    document.save(path)
    document.close()
    return path


@pytest.fixture()
def report(tmp_path: pathlib.Path) -> reader.ScopedDocument:
    """The synthetic report, read with the title page skipped."""
    pdf_path = build_report_pdf(tmp_path / "report.pdf")
    return reader.read_pdf(pdf_path, "MS", reader.ReaderConfig(skip_pages=(1,)))


def test_pages_are_excluded_with_a_reason(report: reader.ScopedDocument) -> None:
    reasons = {page.pdf_page: page.excluded_reason for page in report.pages}
    assert reasons[1] == "skip_pages (caller)"
    assert reasons[2] == "contents or list of figures/tables"
    assert reasons[3] is None


def test_printed_page_numbers_and_offset(report: reader.ScopedDocument) -> None:
    assert report.printed_page_offset == 2
    printed = {page.pdf_page: page.printed_page for page in report.pages}
    assert printed[2] == "v"
    assert printed[3] == "1"
    assert printed[8] == "6"


def test_running_headers_are_removed_from_the_text(report: reader.ScopedDocument) -> None:
    assert REPORT_TITLE not in report.page_text(4)
    assert report.pages[3].running_header_count == 1
    assert report.count_instances("Test Report Title") == {}


def test_split_letter_label_is_rebuilt_across_blocks(report: reader.ScopedDocument) -> None:
    assert report.count_instances("Tower Creek").get(4) == 1


def test_reference_lists_are_removed_until_the_next_appendix_heading(report: reader.ScopedDocument) -> None:
    # Page 3 body text is kept. The reference entries on pages 5 and 6 are not.
    assert report.count_instances("Haskell Lake").get(3) == 2
    assert 5 not in report.count_instances("Haskell Lake")
    assert 6 not in report.count_instances("Tower Creek")
    assert report.pages[4].reference_line_count == 2  # the heading plus one reference line
    assert report.pages[5].reference_line_count == 1
    # The appendix heading ends the list, so its text is kept again.
    assert report.count_instances("Squaw Lake") == {7: 1}
    assert report.count_instances("Haskell Lake").get(8) == 1


def test_text_before_a_reference_heading_on_the_same_page_is_kept(report: reader.ScopedDocument) -> None:
    assert report.count_instances("Squirrel River") == {5: 1}


def test_count_instances_is_case_and_whole_word_aware(report: reader.ScopedDocument) -> None:
    assert report.count_instances("haskell lake") == {}
    assert report.count_instances("haskell lake", case_sensitive=False).get(3) == 2
    assert report.count_instances("Haskell Lak") == {}


def test_captions_are_recorded(report: reader.ScopedDocument) -> None:
    assert report.pages[3].captions == ["Figure 1. Map of the study area."]


def test_warns_when_no_reference_heading_exists(tmp_path: pathlib.Path) -> None:
    pdf_path = build_report_pdf(tmp_path / "no_refs.pdf", with_references=False)
    scoped = reader.read_pdf(pdf_path, "MS", reader.ReaderConfig(skip_pages=(1,)))
    assert any("No reference-list heading found" in warning for warning in scoped.warnings)


def test_warns_about_pages_that_are_only_images(tmp_path: pathlib.Path) -> None:
    pdf_path = tmp_path / "image_page.pdf"
    document = pymupdf.open()
    add_page(document, "Introduction 1", ["Haskell Lake is a lake."])
    add_page(document, "2   Title", [])
    add_page(document, "Methods 3", ["Some text."])
    page = document[1]
    pixmap = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 20, 20))
    pixmap.clear_with(200)
    page.insert_image(pymupdf.Rect(100, 200, 300, 400), pixmap=pixmap)
    document.save(pdf_path)
    document.close()
    scoped = reader.read_pdf(pdf_path)
    assert any("PDF page 2 has almost no text" in warning for warning in scoped.warnings)


# --- margin line numbers ----------------------------------------------------------------------


def test_has_rising_line_numbers() -> None:
    assert reader.has_rising_line_numbers(list(range(1, 31)))
    assert reader.has_rising_line_numbers(list(range(35, 70)))
    # Axis labels and short lists are not line numbers.
    assert not reader.has_rising_line_numbers([0, 2, 4, 6, 8])
    assert not reader.has_rising_line_numbers([5, 3, 9, 1, 7, 2, 8, 4, 6, 3, 9, 1, 8, 2, 7, 5])


def build_numbered_pdf(path: pathlib.Path) -> pathlib.Path:
    """Build a 4-page PDF with margin line numbers 1..25 on every page."""
    document = pymupdf.open()
    for page_number in range(4):
        page = document.new_page(width=612, height=792)
        for line_number in range(1, 26):
            page.insert_text((40, 90 + 12 * (line_number - 1)), str(line_number), fontsize=8)
        page.insert_text((72, 100), f"Haskell Lake is a lake on page {page_number + 1}.", fontsize=FONT_SIZE)
        page.insert_text((72, 130), "Tower Creek flows south.", fontsize=FONT_SIZE)
    document.save(path)
    document.close()
    return path


def test_margin_line_numbers_are_removed_when_detected(tmp_path: pathlib.Path) -> None:
    scoped = reader.read_pdf(build_numbered_pdf(tmp_path / "numbered.pdf"), "MS")
    assert any("Margin line numbers were detected" in warning for warning in scoped.warnings)
    text = scoped.page_text(2)
    assert "Haskell Lake is a lake on page 2." in text
    assert " 12 " not in f" {text} "
    assert scoped.count_instances("Haskell Lake") == {1: 1, 2: 1, 3: 1, 4: 1}


def test_line_numbers_can_be_kept(tmp_path: pathlib.Path) -> None:
    config = reader.ReaderConfig(line_numbers="keep")
    scoped = reader.read_pdf(build_numbered_pdf(tmp_path / "numbered.pdf"), "MS", config)
    assert not any("Margin line numbers" in warning for warning in scoped.warnings)
    assert "12" in scoped.page_text(2)


# --- Headings ---------------------------------------------------------------------------------

BODY_STYLE: tuple[float, str] = (10.0, "TimesNewRomanPSMT")
HEADING_FONT_SIZE: float = 14.0
HEADING_FONT_NAME: str = "Univers-Condensed"


def make_styled_block(
    lines: list[str],
    font_size: float = BODY_STYLE[0],
    font_name: str = BODY_STYLE[1],
) -> reader.RawBlock:
    """Build a raw block with a font style."""
    return reader.RawBlock(0.5, 0.52, lines, font_size, font_name)


def test_a_short_block_in_another_font_without_ending_punctuation_is_a_heading() -> None:
    body = make_styled_block(["Lake water level elevations were measured seasonally at several lakes."] * 3)
    heading = make_styled_block(["Lake Levels"], HEADING_FONT_SIZE, HEADING_FONT_NAME)
    marked = reader.mark_headings({1: [body, heading]})
    assert [block.is_heading for block in marked[1]] == [False, True]


def test_a_block_in_the_body_style_is_not_a_heading() -> None:
    body = make_styled_block(["Lake water level elevations were measured seasonally at several lakes."] * 3)
    short_body_block = make_styled_block(["Tower Creek"])
    marked = reader.mark_headings({1: [body, short_body_block]})
    assert not any(block.is_heading for block in marked[1])


def test_a_block_that_ends_like_a_sentence_is_not_a_heading() -> None:
    body = make_styled_block(["Lake water level elevations were measured seasonally at several lakes."] * 3)
    caption = make_styled_block(["Figure 1. Map of the area."], HEADING_FONT_SIZE, HEADING_FONT_NAME)
    marked = reader.mark_headings({1: [body, caption]})
    assert not marked[1][1].is_heading


def test_a_long_block_in_another_font_is_not_a_heading() -> None:
    body = make_styled_block(["Lake water level elevations were measured seasonally at several lakes."] * 3)
    legend = make_styled_block(["Lake", "River", "Creek"], HEADING_FONT_SIZE, HEADING_FONT_NAME)
    marked = reader.mark_headings({1: [body, legend]})
    assert not marked[1][1].is_heading


def test_a_block_in_a_smaller_font_is_not_a_heading() -> None:
    body = make_styled_block(["Lake water level elevations were measured seasonally at several lakes."] * 3)
    map_label = make_styled_block(["Ike Walton"], 7.0, HEADING_FONT_NAME)
    marked = reader.mark_headings({1: [body, map_label]})
    assert not marked[1][1].is_heading


def test_nothing_is_marked_when_the_document_has_no_font_information() -> None:
    blocks = {1: [reader.RawBlock(0.5, 0.52, ["Lake Levels"])]}
    assert reader.mark_headings(blocks) == blocks


def write_heading_and_paragraph_pdf(pdf_path: pathlib.Path) -> None:
    """Write a one-page PDF with a large heading and a paragraph that starts with the same word."""
    document = pymupdf.open()
    page = document.new_page(width=612, height=792)
    page.insert_text((72, 120), "Lake Levels", fontsize=HEADING_FONT_SIZE, fontname="helv")
    paragraph_lines = [
        "Lake water level elevations were measured seasonally at several lakes in the study area",
        "and the results were compared with the records kept by the local lake association over time.",
        "The measurements were made with a steel tape from fixed reference points on each shore.",
    ]
    for line_number, line in enumerate(paragraph_lines):
        page.insert_text((72, 150 + 14 * line_number), line, fontsize=10, fontname="tiro")
    document.save(pdf_path)
    document.close()


def test_page_text_adds_a_period_after_a_heading_only_when_asked(tmp_path: pathlib.Path) -> None:
    pdf_path = tmp_path / "headings.pdf"
    write_heading_and_paragraph_pdf(pdf_path)
    document = reader.read_pdf(pdf_path)
    assert "Lake Levels Lake water level" in document.page_text(1)
    assert "Lake Levels. Lake water level" in document.page_text(1, mark_headings=True)
