"""Harvest step 6: a phrase-labels CSV for labeling the phrases that no rule could sort.

The harvest leaves some capitalized phrases ``unclassified`` because their last word is not a known head word.
This module writes them to a CSV file with two empty columns. ``label`` is for the reviewer and ``suggested_label``
is for an assistant. The program never fills in either one. A person fills in ``label``, and ``suggested_label``
has a value only if someone asks an assistant (an LLM, for example) to read the CSV and the document and fill it.
The labels are kept in the file as an audit record. Nothing reads them yet: the report does not change.

The file is never overwritten. If it already exists, the labels in it are checked, every existing row is kept
exactly as it is, and only phrases that are not yet in the file are added at the end. The counts, pages, and
examples of existing rows are not refreshed.

Run from the repository root::

    python -m pytest -q tests/test_phrase_labels.py
"""

from __future__ import annotations

import csv
import dataclasses
import pathlib
from collections.abc import Iterable, Sequence

from usgs_names_review import name_harvest

LABEL_PLACE_NAME: str = "place_name"
LABEL_FACILITY: str = "facility"
LABEL_ORGANIZATION: str = "organization"
LABEL_PERSON_NAME: str = "person_name"
LABEL_MODEL_OR_DATASET: str = "model_or_dataset"
LABEL_GEOLOGIC: str = "geologic"
LABEL_TAXON: str = "taxon"
LABEL_HEADING_OR_LABEL: str = "heading_or_label"
LABEL_NOT_A_NAME: str = "other_not_a_name"
LABEL_UNSURE: str = "unsure"

VALID_LABELS: tuple[str, ...] = (
    LABEL_PLACE_NAME,
    LABEL_FACILITY,
    LABEL_ORGANIZATION,
    LABEL_PERSON_NAME,
    LABEL_MODEL_OR_DATASET,
    LABEL_GEOLOGIC,
    LABEL_TAXON,
    LABEL_HEADING_OR_LABEL,
    LABEL_NOT_A_NAME,
    LABEL_UNSURE,
)
LABEL_MEANINGS: dict[str, str] = {
    LABEL_PLACE_NAME: "A place or feature name. Check it against GNIS or another source.",
    LABEL_FACILITY: "A business, school, airport, or similar facility.",
    LABEL_ORGANIZATION: "An agency, company, or program.",
    LABEL_PERSON_NAME: "The name of a person (authors, acknowledgements).",
    LABEL_MODEL_OR_DATASET: "A model, data product, or software name (for example a climate model).",
    LABEL_GEOLOGIC: "A geologic or hydrogeologic term.",
    LABEL_TAXON: "A biologic (plant or animal) name.",
    LABEL_HEADING_OR_LABEL: "A heading, legend entry, or table fragment.",
    LABEL_NOT_A_NAME: "A capitalized phrase that is not a name.",
    LABEL_UNSURE: "Needs a person to decide.",
}

COLUMN_PHRASE: str = "phrase"
COLUMN_COUNT: str = "count"
COLUMN_PAGES: str = "pages"
COLUMN_EXAMPLE: str = "example"
COLUMN_LABEL: str = "label"
COLUMN_SUGGESTED_LABEL: str = "suggested_label"
REQUIRED_COLUMNS: tuple[str, ...] = (COLUMN_PHRASE, COLUMN_COUNT, COLUMN_PAGES, COLUMN_EXAMPLE, COLUMN_LABEL)
CSV_COLUMNS: tuple[str, ...] = (*REQUIRED_COLUMNS, COLUMN_SUGGESTED_LABEL)
PAGE_SEPARATOR: str = ";"
CSV_ENCODING: str = "utf-8-sig"  # the byte-order mark lets Excel read non-ASCII text correctly
EXAMPLE_MAXIMUM_CHARACTERS: int = 200
DEFAULT_FILE_SUFFIX: str = "_unclassified_phrase_labels.csv"


@dataclasses.dataclass
class PhraseLabelRow:
    """One row of the phrase-labels CSV.

    Attributes:
        phrase: The phrase as most often written.
        count: Number of occurrences when the row was written.
        pages: PDF page numbers, separated by ``PAGE_SEPARATOR``.
        example: A short stretch of text around the first occurrence.
        label: The reviewer's label: one of ``VALID_LABELS``, or an empty string if not yet labeled.
        suggested_label: An assistant's best guess (same label set), kept apart from ``label``. May be empty.
    """

    phrase: str
    count: int
    pages: str
    example: str
    label: str = ""
    suggested_label: str = ""

    @property
    def key(self) -> str:
        """The normalized phrase, used to tell whether two rows are the same phrase."""
        return name_harvest.normalize_phrase_key(self.phrase)


def default_labels_path(pdf_path: pathlib.Path, markdown_output: pathlib.Path | None = None) -> pathlib.Path:
    """Name the phrase-labels CSV after the report.

    Args:
        pdf_path: The report PDF.
        markdown_output: The harvest report file, if one is written. The CSV goes in the same folder.

    Returns:
        ``<report name>_unclassified_phrase_labels.csv``, in the folder of the Markdown output, or in the
        current folder if there is none.
    """
    folder = markdown_output.parent if markdown_output is not None else pathlib.Path()
    return folder / f"{pdf_path.stem}{DEFAULT_FILE_SUFFIX}"


def build_label_rows(classified: Iterable[name_harvest.ClassifiedPhrase]) -> list[PhraseLabelRow]:
    """Make one unlabeled row for each unclassified phrase.

    Args:
        classified: Output of ``name_harvest.classify_phrases``.

    Returns:
        The rows, most used first.
    """
    rows = [
        PhraseLabelRow(
            phrase=item.phrase.best_form,
            count=item.phrase.total_count,
            pages=PAGE_SEPARATOR.join(str(page) for page in sorted(item.phrase.pages)),
            example=item.phrase.example[:EXAMPLE_MAXIMUM_CHARACTERS],
        )
        for item in classified
        if item.label == name_harvest.LABEL_UNCLASSIFIED
    ]
    rows.sort(key=lambda row: (-row.count, row.phrase))
    return rows


def read_phrase_labels_csv(csv_path: pathlib.Path) -> list[PhraseLabelRow]:
    """Read a phrase-labels CSV and check its labels.

    Args:
        csv_path: The file written by ``write_phrase_labels_csv``, possibly edited by hand.

    Returns:
        The rows. Labels are stripped and lowercased. An empty label is allowed.

    Raises:
        ValueError: If a column is missing or a label is not one of ``VALID_LABELS``. The message names every
            bad row so that all can be fixed at once.
    """
    with csv_path.open(newline="", encoding=CSV_ENCODING) as csv_file:
        reader = csv.DictReader(csv_file)
        missing_columns = [column for column in REQUIRED_COLUMNS if column not in (reader.fieldnames or [])]
        if missing_columns:
            raise ValueError(f"{csv_path} is missing the column(s): {', '.join(missing_columns)}")
        rows: list[PhraseLabelRow] = []
        bad_labels: list[str] = []
        for line_number, record in enumerate(reader, start=2):
            label = (record[COLUMN_LABEL] or "").strip().lower()
            suggested_label = (record.get(COLUMN_SUGGESTED_LABEL) or "").strip().lower()
            for column_name, value in ((COLUMN_LABEL, label), (COLUMN_SUGGESTED_LABEL, suggested_label)):
                if value and value not in VALID_LABELS:
                    bad_labels.append(f"line {line_number}: '{record[COLUMN_PHRASE]}' has {column_name} '{value}'")
            rows.append(
                PhraseLabelRow(
                    phrase=record[COLUMN_PHRASE],
                    count=int(record[COLUMN_COUNT] or 0),
                    pages=record[COLUMN_PAGES],
                    example=record[COLUMN_EXAMPLE],
                    label=label,
                    suggested_label=suggested_label,
                )
            )
    if bad_labels:
        raise ValueError(
            f"{csv_path} has labels that are not in the label set ({', '.join(VALID_LABELS)}):\n"
            + "\n".join(bad_labels)
        )
    return rows


def _write_rows(csv_path: pathlib.Path, rows: Sequence[PhraseLabelRow]) -> None:
    """Write rows to a CSV file (replacing the file)."""
    csv_path.parent.mkdir(parents=True, exist_ok=True)
    with csv_path.open("w", newline="", encoding=CSV_ENCODING) as csv_file:
        writer = csv.writer(csv_file)
        writer.writerow(CSV_COLUMNS)
        for row in rows:
            writer.writerow([row.phrase, row.count, row.pages, row.example, row.label, row.suggested_label])


def write_phrase_labels_csv(
    csv_path: pathlib.Path,
    classified: Iterable[name_harvest.ClassifiedPhrase],
) -> tuple[int, int]:
    """Create the phrase-labels CSV, or add new phrases to an existing one.

    Existing rows, including any labels typed in by hand, are kept exactly as they are. The labels in an existing
    file are checked first, so a typo stops the run before the file is touched.

    Args:
        csv_path: The CSV file.
        classified: Output of ``name_harvest.classify_phrases``.

    Returns:
        The number of rows that were already in the file and the number of rows added.

    Raises:
        ValueError: If an existing file has a missing column or a label that is not in ``VALID_LABELS``.
    """
    new_rows = build_label_rows(classified)
    existing_rows = read_phrase_labels_csv(csv_path) if csv_path.exists() else []
    known_keys = {row.key for row in existing_rows}
    added_rows = [row for row in new_rows if row.key not in known_keys]
    _write_rows(csv_path, [*existing_rows, *added_rows])
    return len(existing_rows), len(added_rows)


def count_labels(rows: Iterable[PhraseLabelRow]) -> dict[str, int]:
    """Count rows per label, with an empty label counted as ``"(not labeled)"``.

    Args:
        rows: Rows from ``read_phrase_labels_csv``.

    Returns:
        Label to number of rows.
    """
    counts: dict[str, int] = {}
    for row in rows:
        name = row.label or "(not labeled)"
        counts[name] = counts.get(name, 0) + 1
    return counts
