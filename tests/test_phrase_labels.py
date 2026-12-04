"""Tests for ``phrase_labels``: the phrase-labels CSV for unclassified phrases.

Classified phrases are built by hand, and files are written to a temporary folder.

Run from the repository root::

    python -m pytest -q tests/test_phrase_labels.py
"""

from __future__ import annotations

import collections
import pathlib

import pytest

from usgs_names_review import name_harvest as harvest
from usgs_names_review import phrase_labels as labels


def make_item(
    written_form: str,
    label: str = harvest.LABEL_UNCLASSIFIED,
    count: int = 1,
    example: str = "an example",
) -> harvest.ClassifiedPhrase:
    """Build a classified phrase from one written form."""
    phrase = harvest.HarvestedPhrase(
        key=harvest.normalize_phrase_key(written_form),
        forms=collections.Counter({written_form: count}),
        pages={7: count - 1, 3: 1} if count > 1 else {3: 1},
        example=example,
    )
    return harvest.ClassifiedPhrase(phrase, label)


def edit_label(csv_path: pathlib.Path, phrase: str, label: str) -> None:
    """Type a label into the row for one phrase, as a person would in a spreadsheet."""
    rows = labels.read_phrase_labels_csv(csv_path)
    for row in rows:
        if row.phrase == phrase:
            row.label = label
    labels._write_rows(csv_path, rows)


def test_only_unclassified_phrases_become_rows() -> None:
    items = [make_item("Rocky Ridge Trail"), make_item("Tower Creek", harvest.LABEL_GEOGRAPHIC)]
    rows = labels.build_label_rows(items)
    assert [row.phrase for row in rows] == ["Rocky Ridge Trail"]


def test_rows_are_ordered_most_used_first_and_start_unlabeled() -> None:
    rows = labels.build_label_rows([make_item("Alpha Beta", count=1), make_item("Gamma Delta", count=4)])
    assert [row.phrase for row in rows] == ["Gamma Delta", "Alpha Beta"]
    assert rows[0].count == 4
    assert rows[0].pages == "3;7"
    assert all(row.label == "" for row in rows)


def test_a_new_file_is_written_and_read_back(tmp_path: pathlib.Path) -> None:
    csv_path = tmp_path / "labels.csv"
    existing_count, added_count = labels.write_phrase_labels_csv(csv_path, [make_item("Alpha Beta, Gamma")])
    assert (existing_count, added_count) == (0, 1)
    rows = labels.read_phrase_labels_csv(csv_path)
    assert rows[0].phrase == "Alpha Beta, Gamma"
    assert rows[0].example == "an example"


def test_an_existing_file_keeps_its_rows_and_labels_and_gains_only_new_phrases(tmp_path: pathlib.Path) -> None:
    csv_path = tmp_path / "labels.csv"
    labels.write_phrase_labels_csv(csv_path, [make_item("Alpha Beta", count=2)])
    edit_label(csv_path, "Alpha Beta", labels.LABEL_FACILITY)
    existing_count, added_count = labels.write_phrase_labels_csv(
        csv_path, [make_item("Alpha Beta", count=9), make_item("Gamma Delta")]
    )
    assert (existing_count, added_count) == (1, 1)
    rows = labels.read_phrase_labels_csv(csv_path)
    assert [(row.phrase, row.label, row.count) for row in rows] == [
        ("Alpha Beta", labels.LABEL_FACILITY, 2),
        ("Gamma Delta", "", 1),
    ]


def test_a_phrase_written_with_different_capitals_is_not_added_twice(tmp_path: pathlib.Path) -> None:
    csv_path = tmp_path / "labels.csv"
    labels.write_phrase_labels_csv(csv_path, [make_item("Alpha Beta")])
    _existing_count, added_count = labels.write_phrase_labels_csv(csv_path, [make_item("ALPHA BETA")])
    assert added_count == 0


def test_labels_are_stripped_and_lowercased_on_reading(tmp_path: pathlib.Path) -> None:
    csv_path = tmp_path / "labels.csv"
    labels.write_phrase_labels_csv(csv_path, [make_item("Alpha Beta")])
    edit_label(csv_path, "Alpha Beta", "  Facility ")
    assert labels.read_phrase_labels_csv(csv_path)[0].label == labels.LABEL_FACILITY


def test_an_unknown_label_is_rejected_and_the_file_is_left_alone(tmp_path: pathlib.Path) -> None:
    csv_path = tmp_path / "labels.csv"
    labels.write_phrase_labels_csv(csv_path, [make_item("Alpha Beta")])
    edit_label(csv_path, "Alpha Beta", "faclity")
    text_before = csv_path.read_text(encoding=labels.CSV_ENCODING)
    with pytest.raises(ValueError, match="faclity"):
        labels.write_phrase_labels_csv(csv_path, [make_item("Gamma Delta")])
    assert csv_path.read_text(encoding=labels.CSV_ENCODING) == text_before


def test_a_file_with_a_missing_column_is_rejected(tmp_path: pathlib.Path) -> None:
    csv_path = tmp_path / "labels.csv"
    csv_path.write_text("phrase,count\nAlpha Beta,1\n", encoding=labels.CSV_ENCODING)
    with pytest.raises(ValueError, match="missing the column"):
        labels.read_phrase_labels_csv(csv_path)


def test_count_labels_names_the_unlabeled_rows() -> None:
    rows = [
        labels.PhraseLabelRow("Alpha Beta", 1, "3", "", labels.LABEL_FACILITY),
        labels.PhraseLabelRow("Gamma Delta", 1, "3", ""),
    ]
    assert labels.count_labels(rows) == {labels.LABEL_FACILITY: 1, "(not labeled)": 1}


def test_a_suggested_label_is_kept_apart_from_the_label_and_checked(tmp_path: pathlib.Path) -> None:
    csv_path = tmp_path / "labels.csv"
    labels.write_phrase_labels_csv(csv_path, [make_item("Alpha Beta")])
    rows = labels.read_phrase_labels_csv(csv_path)
    rows[0].suggested_label = labels.LABEL_PERSON_NAME
    labels._write_rows(csv_path, rows)
    reread = labels.read_phrase_labels_csv(csv_path)
    assert (reread[0].label, reread[0].suggested_label) == ("", labels.LABEL_PERSON_NAME)
    rows[0].suggested_label = "persn"
    labels._write_rows(csv_path, rows)
    with pytest.raises(ValueError, match="persn"):
        labels.read_phrase_labels_csv(csv_path)


def test_the_default_file_name_comes_from_the_report_and_sits_with_the_markdown_output() -> None:
    pdf_path = pathlib.Path("reports") / "sir20255101.pdf"
    assert labels.default_labels_path(pdf_path) == pathlib.Path("sir20255101_unclassified_phrase_labels.csv")
    markdown_path = pathlib.Path("out") / "harvest.md"
    assert labels.default_labels_path(pdf_path, markdown_path) == (
        pathlib.Path("out") / "sir20255101_unclassified_phrase_labels.csv"
    )
