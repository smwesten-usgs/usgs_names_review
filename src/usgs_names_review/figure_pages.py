"""Find figure pages whose labels cannot be extracted as text, and render them as images.

Some figures are vector graphics: their labels are real text and ``document_reader`` already
extracts them. Others are raster images (a picture of a map or chart): the labels are pixels,
and no text tool can read them. Names that exist only there are invisible to every other part of
the pipeline, so this module does two things:

1. ``find_figure_pages`` lists pages with a figure or table caption and says whether each has a
   large embedded image with no text on top of it (labels probably raster).
2. ``render_pages`` and ``render_crop`` write PNG files of chosen pages, or zoomed parts of a
   page, so a person or an image-capable assistant can read the labels.

Reading the images is a judgment step and is not done here. Names read from a figure should be
entered with a "[figure]" mark and treated as candidates like everything else.

Rendering uses PyMuPDF only (no external programs). Images are written to a scratch folder,
never to the folder holding the author's file.

Command line::

    python -m usgs_names_review.figure_pages report.pdf --render --dpi 110
    python -m usgs_names_review.figure_pages report.pdf --crop 4,0.1,0.15,0.8,0.4 --dpi 260
"""

from __future__ import annotations

import argparse
import dataclasses
import pathlib
import tempfile
from collections.abc import Sequence

import pymupdf

from usgs_names_review import document_reader

# --- Constants ---------------------------------------------------------------------------

MINIMUM_FIGURE_IMAGE_PIXELS: int = 200  # both sides; filters thin strips and rules
MINIMUM_FIGURE_AREA_FRACTION: float = 0.03  # of the page area
MINIMUM_WORDS_FOR_TEXT_LAYER: int = 5  # words over an image that mean it carries a text layer
DEFAULT_RENDER_DPI: int = 100
DEFAULT_ZOOM_DPI: int = 260
SCRATCH_FOLDER_NAME: str = "names_review"

KIND_RASTER_LABELS: str = "raster_labels"
KIND_TEXT_LAYER: str = "text_layer_or_vector"


# --- Data structures -------------------------------------------------------------------------


@dataclasses.dataclass(frozen=True)
class FigureImage:
    """A large embedded image on a page.

    Attributes:
        left: Left edge as a fraction of page width.
        top: Top edge as a fraction of page height.
        width: Width as a fraction of page width.
        height: Height as a fraction of page height.
        pixel_width: Image width in pixels.
        pixel_height: Image height in pixels.
        words_inside: Number of extracted text words whose centers lie inside the image.
    """

    left: float
    top: float
    width: float
    height: float
    pixel_width: int
    pixel_height: int
    words_inside: int

    @property
    def has_text_layer(self) -> bool:
        """True if real text sits over the image (so its labels are extractable)."""
        return self.words_inside >= MINIMUM_WORDS_FOR_TEXT_LAYER


@dataclasses.dataclass
class FigurePage:
    """A page with a figure or table caption.

    Attributes:
        pdf_page: PDF page number (1-based).
        captions: Caption lines on the page.
        images: Large embedded images on the page.
        drawing_count: Number of vector drawing paths on the page.
        kind: ``raster_labels`` if any large image has no text layer, else ``text_layer_or_vector``.
    """

    pdf_page: int
    captions: list[str]
    images: list[FigureImage]
    drawing_count: int
    kind: str


# --- Finding figure pages ---------------------------------------------------------------------


def _large_images(page: pymupdf.Page) -> list[FigureImage]:
    """Return the large images on a page, with the number of text words over each."""
    width, height = page.rect.width, page.rect.height
    words = page.get_text("words")
    images: list[FigureImage] = []
    for info in page.get_image_info():
        x0, y0, x1, y1 = info["bbox"]
        pixel_width, pixel_height = int(info.get("width", 0)), int(info.get("height", 0))
        clipped_width = max(0.0, min(x1, width) - max(x0, 0.0))
        clipped_height = max(0.0, min(y1, height) - max(y0, 0.0))
        is_large = (
            pixel_width >= MINIMUM_FIGURE_IMAGE_PIXELS
            and pixel_height >= MINIMUM_FIGURE_IMAGE_PIXELS
            and clipped_width * clipped_height >= MINIMUM_FIGURE_AREA_FRACTION * width * height
        )
        if not is_large:
            continue
        inside = sum(1 for word in words if x0 <= (word[0] + word[2]) / 2 <= x1 and y0 <= (word[1] + word[3]) / 2 <= y1)
        images.append(
            FigureImage(
                left=max(x0, 0.0) / width,
                top=max(y0, 0.0) / height,
                width=clipped_width / width,
                height=clipped_height / height,
                pixel_width=pixel_width,
                pixel_height=pixel_height,
                words_inside=inside,
            )
        )
    return images


def find_figure_pages(pdf_path: pathlib.Path, document: document_reader.ScopedDocument) -> list[FigurePage]:
    """List the pages that carry a figure or table caption and classify their labels.

    Args:
        pdf_path: The PDF the document was read from.
        document: The scoped document (``document_reader.read_pdf``).

    Returns:
        One ``FigurePage`` per kept page with at least one caption, in page order.
    """
    figure_pages: list[FigurePage] = []
    pdf = pymupdf.open(pdf_path)
    try:
        for record in document.kept_pages():
            if not record.captions:
                continue
            page = pdf[record.pdf_page - 1]
            images = _large_images(page)
            raster = any(not image.has_text_layer for image in images)
            figure_pages.append(
                FigurePage(
                    pdf_page=record.pdf_page,
                    captions=list(record.captions),
                    images=images,
                    drawing_count=len(page.get_drawings()),
                    kind=KIND_RASTER_LABELS if raster else KIND_TEXT_LAYER,
                )
            )
    finally:
        pdf.close()
    return figure_pages


def figure_page_warnings(figure_pages: Sequence[FigurePage]) -> list[str]:
    """Write plain-language warnings for pages whose labels are probably raster.

    Args:
        figure_pages: Output of ``find_figure_pages``.

    Returns:
        One warning per raster page.
    """
    return [
        f"PDF page {page.pdf_page} ({page.captions[0][:40]}): large image with no text on it. "
        "Labels inside the figure were NOT extracted. Render the page and read it."
        for page in figure_pages
        if page.kind == KIND_RASTER_LABELS
    ]


# --- Rendering ------------------------------------------------------------------------------------


def default_scratch_directory(pdf_path: pathlib.Path) -> pathlib.Path:
    """Return a scratch folder for rendered images (outside the PDF's folder).

    Args:
        pdf_path: The PDF being reviewed.

    Returns:
        ``<system temp>/names_review/<pdf name>``.
    """
    return pathlib.Path(tempfile.gettempdir()) / SCRATCH_FOLDER_NAME / pdf_path.stem


def _prepare_output_directory(pdf_path: pathlib.Path, output_directory: pathlib.Path) -> None:
    """Create the output folder, refusing to use the folder that holds the PDF."""
    if output_directory.resolve() == pdf_path.resolve().parent:
        raise ValueError("Write rendered images to a scratch folder, not next to the author's file.")
    output_directory.mkdir(parents=True, exist_ok=True)


def render_pages(
    pdf_path: pathlib.Path,
    pages: Sequence[int],
    output_directory: pathlib.Path,
    dpi: int = DEFAULT_RENDER_DPI,
) -> list[pathlib.Path]:
    """Render whole pages to PNG files.

    Args:
        pdf_path: The PDF.
        pages: PDF page numbers (1-based).
        output_directory: Scratch folder for the images (must not be the PDF's folder).
        dpi: Resolution. 100 is enough for most figures; use ``render_crop`` for small labels.

    Returns:
        The PNG paths, in the order of ``pages``.

    Raises:
        ValueError: If a page number is out of range or the folder is the PDF's own.
    """
    _prepare_output_directory(pdf_path, output_directory)
    pdf = pymupdf.open(pdf_path)
    try:
        written: list[pathlib.Path] = []
        for page_number in pages:
            if not 1 <= page_number <= len(pdf):
                raise ValueError(f"Page {page_number} is outside 1..{len(pdf)}")
            image_path = output_directory / f"{pdf_path.stem}_p{page_number:03d}.png"
            pdf[page_number - 1].get_pixmap(dpi=dpi).save(image_path)
            written.append(image_path)
        return written
    finally:
        pdf.close()


def render_crop(
    pdf_path: pathlib.Path,
    page_number: int,
    output_directory: pathlib.Path,
    left: float,
    top: float,
    width: float,
    height: float,
    dpi: int = DEFAULT_ZOOM_DPI,
    tag: str = "zoom",
) -> pathlib.Path:
    """Render a zoomed part of a page to a PNG file.

    The area is given as fractions of the page, so it does not depend on the resolution.

    Args:
        pdf_path: The PDF.
        page_number: PDF page number (1-based).
        output_directory: Scratch folder for the image (must not be the PDF's folder).
        left: Left edge, 0 to 1 of page width.
        top: Top edge, 0 to 1 of page height.
        width: Width, as a fraction of page width.
        height: Height, as a fraction of page height.
        dpi: Resolution (260 is good for small map labels).
        tag: Text added to the file name, to tell several crops apart.

    Returns:
        The PNG path.

    Raises:
        ValueError: If the page is out of range, the area leaves the page, or the folder is the PDF's own.
    """
    if not (
        0 <= left < 1
        and 0 <= top < 1
        and width > 0
        and height > 0
        and left + width <= 1.0 + 1e-9
        and top + height <= 1.0 + 1e-9
    ):
        raise ValueError("The crop area must lie inside the page (fractions between 0 and 1).")
    _prepare_output_directory(pdf_path, output_directory)
    pdf = pymupdf.open(pdf_path)
    try:
        if not 1 <= page_number <= len(pdf):
            raise ValueError(f"Page {page_number} is outside 1..{len(pdf)}")
        page = pdf[page_number - 1]
        clip = pymupdf.Rect(
            page.rect.x0 + left * page.rect.width,
            page.rect.y0 + top * page.rect.height,
            page.rect.x0 + (left + width) * page.rect.width,
            page.rect.y0 + (top + height) * page.rect.height,
        )
        image_path = output_directory / f"{pdf_path.stem}_p{page_number:03d}_{tag}.png"
        page.get_pixmap(dpi=dpi, clip=clip).save(image_path)
        return image_path
    finally:
        pdf.close()


# --- Command line ---------------------------------------------------------------------------------


def main() -> None:
    """List figure pages for a PDF and optionally render them."""
    parser = argparse.ArgumentParser(description="Find and render figure pages.")
    parser.add_argument("pdf_path", type=pathlib.Path)
    parser.add_argument("--skip-pages", default="")
    parser.add_argument("--render", action="store_true", help="Render the raster-label pages")
    parser.add_argument("--all", action="store_true", help="With --render, render every caption page")
    parser.add_argument("--crop", default="", help="page,left,top,width,height (fractions)")
    parser.add_argument("--tag", default="zoom", help="File-name tag for a crop, to keep several crops apart")
    parser.add_argument("--dpi", type=int, default=0)
    parser.add_argument("--output-dir", type=pathlib.Path, default=None)
    arguments = parser.parse_args()

    skip_pages = tuple(int(item) for item in arguments.skip_pages.split(",") if item.strip())
    scoped = document_reader.read_pdf(arguments.pdf_path, "DOC", document_reader.ReaderConfig(skip_pages=skip_pages))
    figure_pages = find_figure_pages(arguments.pdf_path, scoped)
    output_directory = arguments.output_dir or default_scratch_directory(arguments.pdf_path)

    print(
        f"{len(figure_pages)} pages with captions; "
        f"{sum(page.kind == KIND_RASTER_LABELS for page in figure_pages)} with raster labels"
    )
    for page in figure_pages:
        details = (
            ", ".join(f"{i.pixel_width}x{i.pixel_height}px/{i.words_inside} words" for i in page.images)
            or "no large image"
        )
        caption_text = page.captions[0][:44]
        print(f"  p.{page.pdf_page:>3} {page.kind:<22} {caption_text:<44} [{details}] drawings={page.drawing_count}")
    for warning in figure_page_warnings(figure_pages):
        print(f"WARNING: {warning}")

    if arguments.render:
        chosen = [p.pdf_page for p in figure_pages if arguments.all or p.kind == KIND_RASTER_LABELS]
        for path in render_pages(arguments.pdf_path, chosen, output_directory, arguments.dpi or DEFAULT_RENDER_DPI):
            print(f"rendered {path}")
    if arguments.crop:
        page_text, *fractions = arguments.crop.split(",")
        path = render_crop(
            arguments.pdf_path,
            int(page_text),
            output_directory,
            *[float(f) for f in fractions],
            dpi=arguments.dpi or DEFAULT_ZOOM_DPI,
            tag=arguments.tag,
        )
        print(f"rendered {path}")


if __name__ == "__main__":
    main()
