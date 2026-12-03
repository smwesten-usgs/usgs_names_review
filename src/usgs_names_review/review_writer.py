"""Write a names-review Word document in the FSP layout.

The layout follows what the FSP names-review guidance asks for and what a colleague's earlier review used:

* landscape pages, a "Reviewer: [name]" placeholder, a scope-and-method section,
* Table 1: names that need to be changed or could not be verified,
* Table 2: names that need no action,
  (both sorted by category, then alphabetically, with five columns),
* a bulleted list of inconsistencies, and a "Reconciliation (author)" placeholder.

The content comes from a table of ``ReviewRow`` objects (load them from a CSV, or build them
with ``draft_row_from_gnis``). Keeping the data in a table, not in code, means a reviewer can
correct the CSV and rebuild the document.

Nothing here verifies a name. The document carries a draft notice by default.

Command line::

    python -m usgs_names_review.review_writer rows.csv --title "Hydrology of ..." ^
        --output report_names_review_worksheet.docx
"""

from __future__ import annotations

import argparse
import csv
import dataclasses
import datetime
import pathlib
from collections.abc import Sequence

from docx import Document
from docx.document import Document as DocxDocument
from docx.enum.section import WD_ORIENT
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Inches, Pt

from usgs_names_review import document_reader, geolex_client, gnis_state_checker

# --- Constants --------------------------------------------------------------------

TABLE_HEADERS: tuple[str, ...] = (
    "Current name in manuscript",
    "Preferred name",
    "Source for preferred name",
    "Category",
    "Instances (document, PDF page)",
)
COLUMN_WIDTHS_INCHES: tuple[float, ...] = (1.6, 2.1, 3.0, 0.9, 2.0)
PAGE_MARGIN_INCHES: float = 0.6
BODY_FONT_POINTS: int = 10
TABLE_FONT_POINTS: float = 8.5
HEADER_SHADE_HEX: str = "D9D9D9"
NOT_FOUND_TEXT: str = "not found"
NOT_VERIFIED_PREFIX: str = "NOT VERIFIED"
NO_CHANGE_TEXT: str = "No change"
RECONCILIATION_PLACEHOLDER: str = "[Author responses to each item in Table 1 to be added here before filing in IPDS.]"
DEFAULT_DRAFT_NOTICE: str = (
    "WORKSHEET prepared with automated checks. Nothing here is verified. Check every entry against the "
    "document under review, record the result in the tables, and complete the reviewer name above. "
    'Then save the finished review without the "_worksheet" ending in the file name, and file it in IPDS.'
)
WORKSHEET_FILE_SUFFIX: str = "_names_review_worksheet"
PAGE_NOTE: str = (
    'Page numbers are PDF page numbers. "[figure]" marks an instance found in a figure; '
    '"(image)" marks a table that is embedded as an image.'
)
YES_VALUES: frozenset[str] = frozenset({"yes", "y", "true", "1"})
REQUIRED_CSV_COLUMNS: tuple[str, ...] = (
    "category",
    "current_name",
    "preferred_name",
    "source",
    "instances",
    "needs_change",
)


# --- Data structures --------------------------------------------------------------


@dataclasses.dataclass
class ReviewRow:
    """One name in the review.

    Attributes:
        category: Name category (Geographic, Hydrologic, Geologic, Biologic, Tribal, ...).
        current_name: The name as it appears in the manuscript.
        preferred_name: The preferred form, "No change", or text starting "NOT VERIFIED".
        source: Source for the preferred name: database or publication, URL, usage entry.
        instances: Where the name occurs, for example "MS pp. 2, 5; SI p. 9".
        needs_change: True if the row belongs in Table 1 (change needed or not verified).
    """

    category: str
    current_name: str
    preferred_name: str
    source: str
    instances: str
    needs_change: bool


@dataclasses.dataclass
class ReviewContent:
    """Everything the document needs besides the rows.

    Attributes:
        title: Title of the publication or data release under review.
        documents_description: Files reviewed, for example "report.pdf (MS, 92 pages)".
        scope_bullets: Bullets for "Scope and method".
        inconsistencies: Bullets for the inconsistencies section.
        rows: All names.
        review_date: Date shown in the header (defaults to today).
        draft_notice: Notice printed under the title, or None to leave it out.
    """

    title: str
    documents_description: str
    scope_bullets: list[str]
    inconsistencies: list[str]
    rows: list[ReviewRow]
    review_date: datetime.date = dataclasses.field(default_factory=datetime.date.today)
    draft_notice: str | None = DEFAULT_DRAFT_NOTICE


# --- Building rows ----------------------------------------------------------------


def format_instances(
    documents: Sequence[document_reader.ScopedDocument],
    names: Sequence[str],
    extra_locations: Sequence[str] = (),
) -> str:
    """Build the Instances cell for a name.

    Pages from every spelling in ``names`` are combined per document. Hand-entered locations
    (for example figure labels a person read) are appended. Locations containing "Figure"
    get a "[figure]" mark unless they already end with a mark.

    Args:
        documents: The scoped documents reviewed.
        names: The forms of the name to count, for example ["Lock and Dam 1", "Lock and Dam Number 1"].
        extra_locations: Extra locations such as "MS p. 4 (Figure 1)" or "SI p. 14 (Table S3.2, image)".

    Returns:
        Text such as "MS pp. 2, 5; SI p. 9; MS p. 4 (Figure 1) [figure]", or "not found".
    """
    parts: list[str] = []
    for document in documents:
        pages: set[int] = set()
        for name in names:
            pages.update(document.count_instances(name))
        if pages:
            parts.append(f"{document.label} {document_reader.format_page_list(sorted(pages))}")
    for location in extra_locations:
        needs_mark = "Figure" in location and not location.rstrip().endswith(("[figure]", "(image)"))
        parts.append(f"{location} [figure]" if needs_mark else location)
    return "; ".join(parts) if parts else NOT_FOUND_TEXT


def format_counties(counties: Sequence[str]) -> str:
    """Format county names for a source cell.

    Args:
        counties: County names without the word "County".

    Returns:
        "Vilas Co.", "Oneida and Vilas Cos.", "Iron, Oneida, and Vilas Cos.", or "county unknown".
    """
    if not counties:
        return "county unknown"
    if len(counties) == 1:
        return f"{counties[0]} Co."
    if len(counties) == 2:
        return f"{counties[0]} and {counties[1]} Cos."
    return f"{', '.join(counties[:-1])}, and {counties[-1]} Cos."


def draft_row_from_gnis(
    result: gnis_state_checker.CheckResult,
    category: str,
    instances: str,
    state_code: str,
    ambiguity_is_finding: bool = True,
) -> ReviewRow:
    """Turn a GNIS check result into a draft review row.

    The rules are deliberately conservative. A row is "No change" only when the written name
    is exactly an official name and nothing is flagged. Everything else is a Table 1 row, and
    anything unresolved starts with "NOT VERIFIED".

    Several features can share a name. In a small study area that is worth a person's attention
    (``ambiguity_is_finding=True``): the row goes to Table 1 as NOT VERIFIED. In a large study
    area (many counties, several states) most names are shared, so the ambiguity is reported as a
    note instead (``ambiguity_is_finding=False``): a name spelled exactly as an official name goes
    to Table 2 with a note saying how many features share it. A renamed (variant) name, a spelling
    difference, and a flagged term always go to Table 1.

    Args:
        result: The GNIS check result for the name.
        category: Category for the row ("Geographic" or "Hydrologic").
        instances: Instances text (see ``format_instances``).
        state_code: Two-letter state code, or several codes separated by commas, used in the
            source text.
        ambiguity_is_finding: True to treat a shared name as a Table 1 finding, False to report
            it as a note.

    Returns:
        A draft ``ReviewRow`` for a person to confirm or correct.
    """
    state = state_code.upper()
    several_states = "," in state
    source_prefix = f"GNIS {state} state gazetteers" if several_states else f"GNIS {state} state gazetteer"

    def describe(records: Sequence[gnis_state_checker.GnisNameRecord]) -> str:
        seen: list[str] = []
        for record in records:
            record_state = ", ".join(record.state_codes) if record.state_codes else state
            text = f"{record.official_name}: {record.feature_class}, {format_counties(record.counties)}, {record_state}"
            if text not in seen:
                seen.append(text)
        return "; ".join(seen)

    def describe_shared_name(records: Sequence[gnis_state_checker.GnisNameRecord]) -> str:
        feature_count = len({record.feature_id for record in records})
        classes = sorted({record.feature_class for record in records if record.feature_class})
        states = sorted({code for record in records for code in record.state_codes})
        where = f"; {', '.join(states)}" if states else ""
        return (
            f"{feature_count} features share this name ({', '.join(classes)}{where}). "
            "Which one the report means was not checked."
        )

    matches = result.official_matches or result.variant_matches
    distinct_features = {record.feature_id for record in matches}

    if result.status == gnis_state_checker.STATUS_NOT_IN_GNIS:
        return ReviewRow(
            category,
            result.query_name,
            f"{NOT_VERIFIED_PREFIX}. No official or variant entry in GNIS. "
            "Roads, facilities, and many local names are not in GNIS.",
            f"{source_prefix}: no match.",
            instances,
            True,
        )

    if len(distinct_features) > 1 and (ambiguity_is_finding or result.status != gnis_state_checker.STATUS_OFFICIAL):
        return ReviewRow(
            category,
            result.query_name,
            f"{NOT_VERIFIED_PREFIX}. {len(distinct_features)} GNIS features share this name. "
            "Confirm which one the report means.",
            f"{source_prefix}: {describe(matches)}.",
            instances,
            True,
        )

    flagged_note = (
        f" Contains a flagged term ({', '.join(result.flagged_terms)}): potentially derogatory."
        if result.flagged_terms
        else ""
    )
    if result.status == gnis_state_checker.STATUS_VARIANT:
        record = result.variant_matches[0]
        decision = f" BGN decision {record.bgn_date}." if record.bgn_date else ""
        return ReviewRow(
            category,
            result.query_name,
            f"{record.official_name}. Confirm that the report means this feature.{flagged_note}",
            f"{source_prefix}: variant name of {describe(result.variant_matches)}.{decision}",
            instances,
            True,
        )

    official_names = [record.name for record in result.official_matches]
    official_name = result.query_name if result.query_name in official_names else official_names[0]
    is_style_exception = result.query_name in gnis_state_checker.STYLE_EXCEPTION_NAMES
    if is_style_exception:
        official_name = result.query_name
    if len(distinct_features) > 1:
        source = f"{source_prefix}: {describe_shared_name(result.official_matches)}"
    else:
        source = f"{source_prefix}: {describe(result.official_matches)}."
    rule_notes = [note for note in result.notes if note in gnis_state_checker.STYLE_RULE_NOTES]
    if is_style_exception:
        rule_notes.append(gnis_state_checker.STYLE_EXCEPTION_NOTE)
    if rule_notes:
        source = f"{source} {' '.join(rule_notes)}"
    if result.query_name != official_name or result.flagged_terms:
        preferred = f"{official_name}.{flagged_note}" if flagged_note else official_name
        return ReviewRow(category, result.query_name, preferred, source, instances, True)
    return ReviewRow(category, result.query_name, NO_CHANGE_TEXT, source, instances, False)


def draft_row_from_geolex(
    result: geolex_client.GeolexCheck,
    instances: str,
    capitalized_modifiers: Sequence[str] = (),
) -> ReviewRow:
    """Turn a Geolex check result into a draft review row (category Geologic).

    "No change" only when the written name is a recorded usage for the state and no informal
    modifier is capitalized. Everything else goes to Table 1, and anything Geolex cannot settle
    starts with "NOT VERIFIED".

    Args:
        result: The Geolex check result.
        instances: Instances text (see ``format_instances``).
        capitalized_modifiers: Informal modifiers written in capitals before the name ("Lower").

    Returns:
        A draft ``ReviewRow`` for a person to confirm or correct.
    """
    state = result.state
    current_name = " ".join([*capitalized_modifiers, result.query_name])
    unit_pages = "; ".join(unit.url for unit in result.units if unit.url)
    source_prefix = f"Geolex ({state} usage)"
    cores = sorted({geolex_client.usage_core(usage) for usage in result.state_usages})
    shared_note = (
        f" {len(result.units)} Geolex units share this name; confirm which one is meant."
        if len(result.units) > 1
        else ""
    )
    recorded = f"Recorded usages for {state}: {'; '.join(result.state_usages)}. " if result.state_usages else ""
    source = f"{source_prefix}: {recorded}{unit_pages}.{shared_note}".replace(": .", ":")

    if result.status == geolex_client.STATUS_UNIT_UNKNOWN:
        rank = geolex_client.split_rank(result.query_name)[1]
        if result.closest_names:
            suggestion = " ".join(filter(None, [result.closest_names[0], rank]))
            preferred = f"{NOT_VERIFIED_PREFIX}. Not a Geolex unit name. Possible spelling: {suggestion} (confirm)."
        else:
            preferred = f"{NOT_VERIFIED_PREFIX}. No Geolex unit has this name."
        return ReviewRow("Geologic", current_name, preferred, f"{source_prefix}: no matching unit.", instances, True)

    if result.status == geolex_client.STATUS_NO_USAGE_FOR_STATE:
        recorded_in = ", ".join(result.other_states) or "no state"
        preferred = (
            f"{NOT_VERIFIED_PREFIX} for {state}. Geolex records no usage of this unit in {state} "
            f"(recorded in: {recorded_in})."
        )
        return ReviewRow("Geologic", current_name, preferred, source, instances, True)

    needs_modifier_fix = bool(capitalized_modifiers)
    lowercase_modifiers = [modifier.lower() for modifier in capitalized_modifiers]
    if result.status == geolex_client.STATUS_USAGE_OK and not needs_modifier_fix:
        return ReviewRow("Geologic", current_name, NO_CHANGE_TEXT, source, instances, False)
    if result.status == geolex_client.STATUS_SHORT_FORM and not needs_modifier_fix:
        return ReviewRow(
            "Geologic",
            current_name,
            f"{NO_CHANGE_TEXT} (short form). Confirm the full name is used elsewhere: {' or '.join(cores)}.",
            source,
            instances,
            False,
        )

    if result.status == geolex_client.STATUS_CASE_DIFFERS:
        matching = [core for core in cores if core.casefold() == result.query_name.casefold()]
        preferred_core = matching[0] if matching else " or ".join(cores)
    elif result.status == geolex_client.STATUS_USAGE_OK:
        preferred_core = result.query_name
    else:
        preferred_core = " or ".join(cores) if cores else result.query_name
    preferred = " ".join([*lowercase_modifiers, preferred_core])
    if needs_modifier_fix:
        preferred += ". Informal modifiers are lowercase."
    return ReviewRow("Geologic", current_name, preferred, source, instances, True)


def load_rows_from_csv(csv_path: pathlib.Path) -> list[ReviewRow]:
    """Load review rows from a CSV file.

    Required columns: category, current_name, preferred_name, source, instances, needs_change
    (yes or no). Extra columns are ignored.

    Args:
        csv_path: The CSV file.

    Returns:
        The rows, in file order.

    Raises:
        ValueError: If a required column is missing.
    """
    with csv_path.open(newline="", encoding="utf-8-sig") as handle:
        reader = csv.DictReader(handle)
        missing = [column for column in REQUIRED_CSV_COLUMNS if column not in (reader.fieldnames or [])]
        if missing:
            raise ValueError(f"CSV is missing required columns: {', '.join(missing)}")
        return [
            ReviewRow(
                category=row["category"].strip(),
                current_name=row["current_name"].strip(),
                preferred_name=row["preferred_name"].strip(),
                source=row["source"].strip(),
                instances=row["instances"].strip() or NOT_FOUND_TEXT,
                needs_change=row["needs_change"].strip().lower() in YES_VALUES,
            )
            for row in reader
        ]


def sort_rows(rows: Sequence[ReviewRow]) -> list[ReviewRow]:
    """Sort rows by category, then alphabetically by current name (case-insensitive)."""
    return sorted(rows, key=lambda row: (row.category.casefold(), row.current_name.casefold()))


# --- Writing the document -----------------------------------------------------------


def _shade_cell(cell: object, fill_hex: str) -> None:
    """Shade a table cell."""
    properties = cell._tc.get_or_add_tcPr()  # noqa: SLF001 (python-docx has no public API)
    shading = OxmlElement("w:shd")
    shading.set(qn("w:val"), "clear")
    shading.set(qn("w:fill"), fill_hex)
    properties.append(shading)


def _repeat_header_row(row: object) -> None:
    """Mark a table row to repeat at the top of each page."""
    properties = row._tr.get_or_add_trPr()  # noqa: SLF001
    marker = OxmlElement("w:tblHeader")
    marker.set(qn("w:val"), "true")
    properties.append(marker)


def _add_table(document: DocxDocument, heading: str, rows: Sequence[ReviewRow]) -> None:
    """Add a heading and a five-column table (or "None.") to the document."""
    document.add_heading(heading, level=2)
    if not rows:
        document.add_paragraph("None.")
        return
    table = document.add_table(rows=1, cols=len(TABLE_HEADERS))
    table.style = "Table Grid"
    table.autofit = False
    for column_index, header in enumerate(TABLE_HEADERS):
        cell = table.rows[0].cells[column_index]
        cell.text = ""
        cell.paragraphs[0].add_run(header).bold = True
        _shade_cell(cell, HEADER_SHADE_HEX)
    _repeat_header_row(table.rows[0])
    for row in sort_rows(rows):
        cells = table.add_row().cells
        values = (row.current_name, row.preferred_name, row.source, row.category, row.instances)
        for cell, value in zip(cells, values):
            cell.text = value
    for table_row in table.rows:
        for column_index, cell in enumerate(table_row.cells):
            cell.width = Inches(COLUMN_WIDTHS_INCHES[column_index])
            for paragraph in cell.paragraphs:
                for run in paragraph.runs:
                    run.font.size = Pt(TABLE_FONT_POINTS)


def default_output_path(manuscript_path: pathlib.Path) -> pathlib.Path:
    """Return ``<manuscript>_names_review_worksheet.docx`` next to the manuscript.

    The tool writes a worksheet. A reviewer completes it and saves the result without the
    ``_worksheet`` ending, which is the file that gets filed.
    """
    return manuscript_path.with_name(f"{manuscript_path.stem}{WORKSHEET_FILE_SUFFIX}.docx")


def write_review_document(
    content: ReviewContent,
    output_path: pathlib.Path,
    overwrite: bool = False,
) -> pathlib.Path:
    """Write the review document.

    Args:
        content: Title, scope text, inconsistencies, and rows.
        output_path: Where to write the .docx.
        overwrite: Replace an existing file. Default is to refuse, so an earlier review is
            never lost.

    Returns:
        The path written.

    Raises:
        FileExistsError: If the file exists and ``overwrite`` is False.
    """
    if output_path.exists() and not overwrite:
        raise FileExistsError(f"{output_path} already exists. Pass overwrite=True to replace it.")

    document = Document()
    section = document.sections[0]
    section.orientation = WD_ORIENT.LANDSCAPE
    section.page_width, section.page_height = section.page_height, section.page_width
    for margin in ("left_margin", "right_margin", "top_margin", "bottom_margin"):
        setattr(section, margin, Inches(PAGE_MARGIN_INCHES))
    document.styles["Normal"].font.size = Pt(BODY_FONT_POINTS)

    document.add_heading(f"Names review: {content.title}", level=1)
    if content.draft_notice:
        document.add_paragraph(content.draft_notice).runs[0].bold = True
    document.add_paragraph(
        f"Review date: {content.review_date:%B %d, %Y}\n"
        "Reviewer: [name]\n"
        f"Documents reviewed: {content.documents_description}"
    )
    document.add_heading("Scope and method", level=2)
    for bullet in [*content.scope_bullets, PAGE_NOTE]:
        document.add_paragraph(bullet, style="List Bullet")

    changed = [row for row in content.rows if row.needs_change]
    unchanged = [row for row in content.rows if not row.needs_change]
    _add_table(document, "Table 1. Names that need to be changed (or could not be verified)", changed)
    document.add_paragraph()
    _add_table(document, "Table 2. Names that do not require action", unchanged)

    document.add_heading("Inconsistencies in the names search results", level=2)
    if content.inconsistencies:
        for bullet in content.inconsistencies:
            document.add_paragraph(bullet, style="List Bullet")
    else:
        document.add_paragraph("None noted.")
    document.add_heading("Reconciliation (author)", level=2)
    document.add_paragraph(RECONCILIATION_PLACEHOLDER)

    output_path.parent.mkdir(parents=True, exist_ok=True)
    document.save(output_path)
    return output_path


# --- Command line -------------------------------------------------------------------


def main() -> None:
    """Build a review document from a CSV of rows."""
    parser = argparse.ArgumentParser(description="Write a names-review .docx from a CSV of rows.")
    parser.add_argument("rows_csv", type=pathlib.Path)
    parser.add_argument("--title", required=True)
    parser.add_argument("--documents", default="", help="Description of the files reviewed")
    parser.add_argument("--output", type=pathlib.Path, required=True)
    parser.add_argument("--overwrite", action="store_true")
    arguments = parser.parse_args()

    content = ReviewContent(
        title=arguments.title,
        documents_description=arguments.documents,
        scope_bullets=[],
        inconsistencies=[],
        rows=load_rows_from_csv(arguments.rows_csv),
    )
    written = write_review_document(content, arguments.output, arguments.overwrite)
    print(f"Wrote {written} ({len(content.rows)} rows)")


if __name__ == "__main__":
    main()
