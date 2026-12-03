"""Make a fully automatic first-draft names review (Word document) from one PDF.

The draft combines three checks, none of which needs a typed list of names:

* a scan for every GNIS name in the text (multi-word names only) for one state,
* a scan for geologic names (a phrase ending in a rank word) checked against Geolex,
* a whole-text screen for flagged (potentially derogatory) words.

Nothing here is "verified." Every row is a candidate for a person to confirm. Names inside raster
figures, names that are not in GNIS (roads, airports, locks and dams), short forms of geologic
names, and Tribal and biologic names are not covered. The document says so.

Command line::

    python -m usgs_names_review.draft_review report.pdf WI --counties Vilas,Oneida --skip-pages 1,2,3 ^
        --title "Report title" --output report_names_review.docx

Run it from the folder where the output should go. The output file is never written next to the
PDF unless you ask for that path, and an existing file is not overwritten unless ``--overwrite``
is given.
"""

from __future__ import annotations

import argparse
import dataclasses
import pathlib
from collections.abc import Iterable, Sequence

from usgs_names_review import (
    document_reader,
    figure_pages,
    geolex_client,
    geolex_scanner,
    gnis_scanner,
    gnis_state_checker,
    review_writer,
)

# --- Constants --------------------------------------------------------------------------------

DEFAULT_DOCUMENT_LABEL: str = "MS"
CATEGORY_HYDROLOGIC: str = "Hydrologic"
CATEGORY_GEOGRAPHIC: str = "Geographic"
CATEGORY_DEROGATORY: str = "Derogatory"
HYDROLOGIC_FEATURE_CLASSES: frozenset[str] = frozenset(
    {"Lake", "Stream", "Reservoir", "Swamp", "Spring", "Falls", "Canal"}
)
FLAGGED_TERM_SOURCE: str = "usgs_names_review flagged-term screen (word list in gnis_state_checker.FLAGGED_TERMS)"
FLAGGED_TERM_ACTION: str = (
    "NOT VERIFIED: contains a flagged term. Check the current Board on Geographic Names decisions "
    "and the context on the listed pages."
)
NOT_COVERED_SCOPE_BULLET: str = (
    "Not covered: names inside figures (raster images), names not in GNIS (roads, airports, locks and dams), "
    "short forms and plurals of geologic names, and biologic and Tribal names."
)


# --- Data structures --------------------------------------------------------------------------


@dataclasses.dataclass(frozen=True)
class DraftReviewSettings:
    """Everything a run needs.

    Attributes:
        pdf_path: The PDF to review.
        state_code: Two-letter postal code of the state whose GNIS and Geolex usage apply.
        counties: Study-area counties used to narrow GNIS matches (empty for no narrowing).
        skip_pages: PDF pages (1-based) to leave out, for example cover and title pages.
        title: Title shown in the review document.
        output_path: Where to write the Word document.
        overwrite: Replace an existing output file.
        data_directory: Folder that holds (or will hold) the GNIS GeoPackage.
        document_label: Short label used in the Instances column.
    """

    pdf_path: pathlib.Path
    state_code: str
    counties: tuple[str, ...]
    skip_pages: tuple[int, ...]
    title: str
    output_path: pathlib.Path
    overwrite: bool = False
    data_directory: pathlib.Path = gnis_state_checker.DEFAULT_DATA_DIRECTORY
    document_label: str = DEFAULT_DOCUMENT_LABEL


@dataclasses.dataclass
class DraftReviewResult:
    """What a run produced.

    Attributes:
        output_path: The Word document that was written.
        rows: Every row of the review.
        warnings: Plain-language notes (figure pages, reference scoping).
    """

    output_path: pathlib.Path
    rows: list[review_writer.ReviewRow]
    warnings: list[str]


# --- Pure helpers -----------------------------------------------------------------------------


def parse_comma_separated_integers(text: str) -> tuple[int, ...]:
    """Parse ``"1,2,3"`` into ``(1, 2, 3)``; blank text gives an empty tuple.

    Args:
        text: Comma-separated whole numbers.

    Returns:
        The numbers, in order.

    Raises:
        ValueError: If an item is not a whole number.
    """
    return tuple(int(item) for item in text.split(",") if item.strip())


def parse_comma_separated_names(text: str) -> tuple[str, ...]:
    """Parse ``"Vilas, Oneida"`` into ``("Vilas", "Oneida")``; blank items are dropped."""
    return tuple(item.strip() for item in text.split(",") if item.strip())


def category_for_feature_classes(feature_classes: Iterable[str]) -> str:
    """Pick the review category for a GNIS feature.

    Args:
        feature_classes: GNIS feature classes of the matched features.

    Returns:
        ``"Hydrologic"`` if any class is a water feature, otherwise ``"Geographic"``.
    """
    if any(feature_class in HYDROLOGIC_FEATURE_CLASSES for feature_class in feature_classes):
        return CATEGORY_HYDROLOGIC
    return CATEGORY_GEOGRAPHIC


def format_pages_for_instances(label: str, pages: Iterable[int]) -> str:
    """Format a label and page numbers, for example ``"MS pp. 4, 13"``."""
    return f"{label} {document_reader.format_page_list(sorted(pages))}"


def build_gnis_rows(
    scan_result: gnis_scanner.ScanResult,
    state_code: str,
    document_label: str,
) -> list[review_writer.ReviewRow]:
    """Make draft rows from the multi-word GNIS names a scan found.

    Single-word names are left out because most are surnames and common places, which would bury
    the real findings.

    Args:
        scan_result: Output of ``gnis_scanner.scan_document``.
        state_code: Two-letter postal code, used in the source text.
        document_label: Label for the Instances column.

    Returns:
        One row per name.
    """
    rows: list[review_writer.ReviewRow] = []
    for finding in scan_result.findings:
        if finding.tier != gnis_scanner.TIER_MULTI_WORD:
            continue
        category = category_for_feature_classes(finding.check.feature_classes)
        instances = format_pages_for_instances(document_label, finding.pages)
        rows.append(review_writer.draft_row_from_gnis(finding.check, category, instances, state_code))
    return rows


def build_geolex_rows(
    findings: Sequence[geolex_scanner.GeologicFinding],
    document_label: str,
) -> list[review_writer.ReviewRow]:
    """Make draft rows from geologic names found in the text."""
    return [
        review_writer.draft_row_from_geolex(
            finding.check,
            format_pages_for_instances(document_label, finding.pages),
            finding.capitalized_modifiers,
        )
        for finding in findings
    ]


def build_flagged_term_rows(
    hits: Sequence[gnis_scanner.FlaggedTermHit],
    document_label: str,
) -> list[review_writer.ReviewRow]:
    """Make one Table 1 row per flagged term, listing every page where it appears.

    Args:
        hits: Output of ``gnis_scanner.scan_for_flagged_terms``.
        document_label: Label for the Instances column.

    Returns:
        One row per distinct term, in alphabetical order.
    """
    pages_by_term: dict[str, set[int]] = {}
    for hit in hits:
        pages_by_term.setdefault(hit.term, set()).add(hit.pdf_page)
    return [
        review_writer.ReviewRow(
            category=CATEGORY_DEROGATORY,
            current_name=term,
            preferred_name=FLAGGED_TERM_ACTION,
            source=FLAGGED_TERM_SOURCE,
            instances=format_pages_for_instances(document_label, pages),
            needs_change=True,
        )
        for term, pages in sorted(pages_by_term.items())
    ]


def build_scope_bullets(state_code: str, counties: Sequence[str]) -> list[str]:
    """Write the "Scope and method" bullets for the document."""
    county_text = f", narrowed to {', '.join(counties)} Counties" if counties else ""
    return [
        "Automatic first draft: no names were typed by a person. Names come from a scan of the text.",
        f"Geographic and hydrologic names: every GNIS name for {state_code} found in the text "
        f"(multi-word names only){county_text}.",
        f"Geologic names: phrases ending in a rank word (Formation, Member, Group, ...), checked against "
        f"Geolex usage for {state_code}.",
        "Flagged terms: a whole-text screen for potentially derogatory words.",
        NOT_COVERED_SCOPE_BULLET,
    ]


def summarize_rows(rows: Sequence[review_writer.ReviewRow]) -> list[str]:
    """Write a plain-text summary of Table 1 and Table 2 for the console or a transcript file."""
    table_one = review_writer.sort_rows([row for row in rows if row.needs_change])
    table_two = review_writer.sort_rows([row for row in rows if not row.needs_change])
    lines = [f"Rows: {len(rows)} (Table 1: {len(table_one)}, Table 2: {len(table_two)})", ""]
    lines.append("TABLE 1 (needs a change or could not be verified):")
    for row in table_one:
        lines.append(f"  [{row.category}] {row.current_name} -> {row.preferred_name}  ({row.instances})")
    lines.append("")
    lines.append("TABLE 2 (no action):")
    lines.append("  " + ", ".join(sorted(row.current_name for row in table_two)))
    return lines


# --- The run ----------------------------------------------------------------------------------


def run_draft_review(settings: DraftReviewSettings) -> DraftReviewResult:
    """Read the PDF, run the three checks, and write the Word document.

    Args:
        settings: What to review and where to write.

    Returns:
        The output path, every row, and warnings about what was not covered.

    Raises:
        FileExistsError: If the output file exists and ``overwrite`` is false.
    """
    config = document_reader.ReaderConfig(skip_pages=settings.skip_pages)
    document = document_reader.read_pdf(settings.pdf_path, settings.document_label, config)

    geopackage_path = gnis_state_checker.ensure_state_geopackage(settings.state_code, settings.data_directory)
    gnis_index = gnis_state_checker.GnisIndex.from_geopackage(geopackage_path, settings.state_code)
    geolex_index = geolex_client.GeolexIndex.from_cache(geolex_client.ensure_geolex_cache())

    counties = list(settings.counties) or None
    gnis_result = gnis_scanner.scan_document(document, gnis_index, counties)
    geologic_findings = geolex_scanner.scan_geologic_names(document, geolex_index, settings.state_code)
    flagged_hits = gnis_scanner.scan_for_flagged_terms(document)

    rows = (
        build_gnis_rows(gnis_result, settings.state_code, settings.document_label)
        + build_geolex_rows(geologic_findings, settings.document_label)
        + build_flagged_term_rows(flagged_hits, settings.document_label)
    )

    warnings = list(document.warnings)
    warnings.extend(figure_pages.figure_page_warnings(figure_pages.find_figure_pages(settings.pdf_path, document)))

    content = review_writer.ReviewContent(
        title=settings.title,
        documents_description=(
            f"{settings.pdf_path.name} ({settings.document_label}, {len(document.pages)} PDF pages)"
        ),
        scope_bullets=build_scope_bullets(settings.state_code, settings.counties),
        inconsistencies=warnings or ["None found by the automatic checks."],
        rows=rows,
    )
    written_path = review_writer.write_review_document(content, settings.output_path, settings.overwrite)
    return DraftReviewResult(written_path, rows, warnings)


# --- Command line -----------------------------------------------------------------------------


def build_argument_parser() -> argparse.ArgumentParser:
    """Build the command-line parser."""
    parser = argparse.ArgumentParser(description="Make an automatic first-draft names review from a PDF.")
    parser.add_argument("pdf_path", type=pathlib.Path)
    parser.add_argument("state_code", help="Two-letter postal code, for example WI")
    parser.add_argument("--counties", default="", help="Comma-separated study-area counties")
    parser.add_argument("--skip-pages", default="", help="Comma-separated PDF pages to skip (cover, title)")
    parser.add_argument("--title", default="", help="Title for the review document (default: the PDF file name)")
    parser.add_argument("--output", type=pathlib.Path, required=True, help="Word file to write")
    parser.add_argument("--overwrite", action="store_true", help="Replace the output file if it exists")
    parser.add_argument("--data-directory", type=pathlib.Path, default=gnis_state_checker.DEFAULT_DATA_DIRECTORY)
    parser.add_argument("--label", default=DEFAULT_DOCUMENT_LABEL, help="Label for the Instances column")
    parser.add_argument("--summary-output", type=pathlib.Path, help="Also write the text summary to this file")
    return parser


def main() -> None:
    """Run from the command line and print a summary."""
    arguments = build_argument_parser().parse_args()
    settings = DraftReviewSettings(
        pdf_path=arguments.pdf_path,
        state_code=arguments.state_code.upper(),
        counties=parse_comma_separated_names(arguments.counties),
        skip_pages=parse_comma_separated_integers(arguments.skip_pages),
        title=arguments.title or arguments.pdf_path.stem,
        output_path=arguments.output,
        overwrite=arguments.overwrite,
        data_directory=arguments.data_directory,
        document_label=arguments.label,
    )
    result = run_draft_review(settings)
    summary_lines = [f"Wrote {result.output_path}", *summarize_rows(result.rows)]
    if result.warnings:
        summary_lines += ["", "WARNINGS:", *[f"  {warning}" for warning in result.warnings]]
    print("\n".join(summary_lines))
    if arguments.summary_output:
        arguments.summary_output.write_text("\n".join(summary_lines) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
