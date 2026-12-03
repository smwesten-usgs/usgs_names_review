"""Tests for figure_pages.

Synthetic PDFs built with PyMuPDF stand in for real reports.

Run from the repository root::

    python -m pytest -q
"""

from __future__ import annotations

import pathlib

import pymupdf
import pytest

from usgs_names_review import document_reader as reader
from usgs_names_review import figure_pages as figures

PAGE_WIDTH = 612
PAGE_HEIGHT = 792
BIG_IMAGE_RECT = pymupdf.Rect(100, 150, 500, 450)
IMAGE_PIXELS = 300
PAGE_FRACTION_TOLERANCE = 1e-4  # image boxes are stored as 32-bit floats
STRIP_PIXELS_HIGH = 1


def make_pixmap(width: int, height: int) -> pymupdf.Pixmap:
    """Make a plain gray RGB pixmap."""
    pixmap = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, width, height))
    pixmap.clear_with(200)
    return pixmap


def add_caption_page(
    document: pymupdf.Document,
    caption: str,
    image_words: int | None = None,
    thin_strip: bool = False,
) -> None:
    """Add a page with a caption, and optionally a big image with words over it.

    Args:
        document: The PDF being built.
        caption: Caption text.
        image_words: None for no big image; 0 for an image with no text over it; N for an image
            with N words of real text over it.
        thin_strip: Also add a 1-pixel-high strip image like those in some Word-made PDFs.
    """
    page = document.new_page(width=PAGE_WIDTH, height=PAGE_HEIGHT)
    page.insert_text((72, 600), caption, fontsize=11)
    if image_words is not None:
        page.insert_image(BIG_IMAGE_RECT, pixmap=make_pixmap(IMAGE_PIXELS, IMAGE_PIXELS), keep_proportion=False)
        for word_number in range(image_words):
            page.insert_text(
                (120 + 40 * (word_number % 8), 200 + 14 * (word_number // 8)), f"w{word_number}", fontsize=8
            )
    if thin_strip:
        page.insert_image(pymupdf.Rect(60, 100, 550, 140), pixmap=make_pixmap(2718, STRIP_PIXELS_HIGH))


@pytest.fixture()
def pdf_path(tmp_path: pathlib.Path) -> pathlib.Path:
    """A 5-page PDF: raster figure, labeled image, vector-like figure, strip only, no caption."""
    document = pymupdf.open()
    add_caption_page(document, "Figure 1. Raster map with no text.", image_words=0, thin_strip=True)
    add_caption_page(document, "Figure 2. Image with real text labels.", image_words=12)
    add_caption_page(document, "Figure 3. Chart drawn as text.")
    add_caption_page(document, "Figure 4. Page with only a thin strip.", thin_strip=True)
    page = document.new_page(width=PAGE_WIDTH, height=PAGE_HEIGHT)
    page.insert_text((72, 100), "Plain body text with no caption.", fontsize=11)
    path = tmp_path / "source" / "report.pdf"
    path.parent.mkdir()
    document.save(path)
    document.close()
    return path


@pytest.fixture()
def figure_pages(pdf_path: pathlib.Path) -> list[figures.FigurePage]:
    scoped = reader.read_pdf(pdf_path, "MS", reader.ReaderConfig(line_numbers="keep"))
    return figures.find_figure_pages(pdf_path, scoped)


# --- finding -----------------------------------------------------------------------------------


def test_only_pages_with_captions_are_listed(figure_pages: list[figures.FigurePage]) -> None:
    assert [page.pdf_page for page in figure_pages] == [1, 2, 3, 4]


def test_large_image_without_text_is_raster_labels(figure_pages: list[figures.FigurePage]) -> None:
    first = figure_pages[0]
    assert first.kind == figures.KIND_RASTER_LABELS
    assert len(first.images) == 1  # the thin strip is ignored
    assert first.images[0].words_inside == 0
    assert not first.images[0].has_text_layer


def test_image_with_text_over_it_has_a_text_layer(figure_pages: list[figures.FigurePage]) -> None:
    second = figure_pages[1]
    assert second.kind == figures.KIND_TEXT_LAYER
    assert second.images[0].has_text_layer
    assert second.images[0].words_inside >= figures.MINIMUM_WORDS_FOR_TEXT_LAYER


def test_pages_without_a_large_image_are_text_layer(figure_pages: list[figures.FigurePage]) -> None:
    assert figure_pages[2].kind == figures.KIND_TEXT_LAYER
    assert figure_pages[2].images == []
    assert figure_pages[3].kind == figures.KIND_TEXT_LAYER  # a thin strip is not a figure


def test_image_position_is_reported_as_page_fractions(figure_pages: list[figures.FigurePage]) -> None:
    image = figure_pages[0].images[0]
    assert image.left == pytest.approx(100 / PAGE_WIDTH, abs=PAGE_FRACTION_TOLERANCE)
    assert image.top == pytest.approx(150 / PAGE_HEIGHT, abs=PAGE_FRACTION_TOLERANCE)
    assert image.width == pytest.approx(400 / PAGE_WIDTH, abs=PAGE_FRACTION_TOLERANCE)
    assert image.height == pytest.approx(300 / PAGE_HEIGHT, abs=PAGE_FRACTION_TOLERANCE)


def test_warnings_name_only_raster_pages(figure_pages: list[figures.FigurePage]) -> None:
    warnings = figures.figure_page_warnings(figure_pages)
    assert len(warnings) == 1
    assert "PDF page 1" in warnings[0]
    assert "NOT extracted" in warnings[0]


# --- rendering ---------------------------------------------------------------------------------------


def test_render_pages_writes_pngs_at_the_requested_resolution(pdf_path: pathlib.Path, tmp_path: pathlib.Path) -> None:
    output_directory = tmp_path / "scratch"
    paths = figures.render_pages(pdf_path, [1, 3], output_directory, dpi=72)
    assert [path.name for path in paths] == ["report_p001.png", "report_p003.png"]
    pixmap = pymupdf.Pixmap(str(paths[0]))
    assert (pixmap.width, pixmap.height) == (PAGE_WIDTH, PAGE_HEIGHT)
    larger = figures.render_pages(pdf_path, [1], output_directory, dpi=144)
    assert pymupdf.Pixmap(str(larger[0])).width == 2 * PAGE_WIDTH


def test_render_crop_uses_page_fractions(pdf_path: pathlib.Path, tmp_path: pathlib.Path) -> None:
    path = figures.render_crop(pdf_path, 1, tmp_path / "scratch", 0.1, 0.2, 0.5, 0.25, dpi=72, tag="map")
    assert path.name == "report_p001_map.png"
    pixmap = pymupdf.Pixmap(str(path))
    assert pixmap.width == pytest.approx(0.5 * PAGE_WIDTH, abs=1)
    assert pixmap.height == pytest.approx(0.25 * PAGE_HEIGHT, abs=1)


def test_render_crop_rejects_areas_outside_the_page(pdf_path: pathlib.Path, tmp_path: pathlib.Path) -> None:
    with pytest.raises(ValueError, match="inside the page"):
        figures.render_crop(pdf_path, 1, tmp_path / "scratch", 0.6, 0.1, 0.6, 0.2)


def test_render_rejects_page_numbers_that_do_not_exist(pdf_path: pathlib.Path, tmp_path: pathlib.Path) -> None:
    with pytest.raises(ValueError, match="outside 1..5"):
        figures.render_pages(pdf_path, [9], tmp_path / "scratch")


def test_rendering_refuses_to_write_next_to_the_authors_file(pdf_path: pathlib.Path) -> None:
    with pytest.raises(ValueError, match="scratch folder"):
        figures.render_pages(pdf_path, [1], pdf_path.parent)
    with pytest.raises(ValueError, match="scratch folder"):
        figures.render_crop(pdf_path, 1, pdf_path.parent, 0.1, 0.1, 0.5, 0.5)


def test_default_scratch_directory_is_outside_the_pdf_folder(pdf_path: pathlib.Path) -> None:
    scratch = figures.default_scratch_directory(pdf_path)
    assert scratch.name == "report"
    assert scratch.parent.name == figures.SCRATCH_FOLDER_NAME
    assert scratch.resolve() != pdf_path.parent.resolve()
