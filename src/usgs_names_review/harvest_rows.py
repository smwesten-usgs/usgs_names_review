"""Harvest step 7: turn the findings of the name harvest into rows for Table 1 of the review worksheet.

Four kinds of finding become rows. Each is a candidate only, so each row starts with "NOT VERIFIED":

* a capitalized place name that GNIS lacks, which may be informal (``informal_names``),
* a name with a close spelling elsewhere in the document (``form_comparison``),
* a name written with unusual capitals (``form_comparison``),
* a name implied by a list or pair ("Booth and Buckskin Lakes") that GNIS lacks or spells differently.

The long list of other names (roads, facilities, organizations, unclassified phrases) is not turned into rows. It
stays in the Markdown harvest report.

A harvest row is left out if its name already has a row (from GNIS, Geolex, or an earlier harvest finding). Two
harvest findings about one name are merged into one row.

Run from the repository root::

    python -m pytest -q tests/test_harvest_rows.py
"""

from __future__ import annotations

import dataclasses
from collections.abc import Collection, Iterable, Mapping, Sequence

from usgs_names_review import (
    document_reader,
    form_comparison,
    gnis_state_checker,
    informal_names,
    name_harvest,
    nomenclature_style,
    review_writer,
)

CATEGORY_GEOGRAPHIC: str = "Geographic"
SOURCE_INFORMAL: str = "Name harvest: informal-name check (Suggestions to Authors, 8th ed., p. 88)"
SOURCE_SIMILAR: str = "Name harvest: similar spelling elsewhere in the document"
SOURCE_CASE: str = "Name harvest: unusual capitals"
SOURCE_IMPLIED: str = "Name harvest: name implied by a list or pair, checked against GNIS"
MERGED_TEXT_SEPARATOR: str = " "
MERGED_SOURCE_SEPARATOR: str = "; "
MAXIMUM_OFFICIAL_NAMES_SHOWN: int = 3
PLURAL_USES_TEXT: str = "uses"
SINGLE_USE_TEXT: str = "use"


def _instances(document_label: str, pages: Mapping[int, int]) -> str:
    """Write the Instances cell for a name, for example ``"MS pp. 4, 13"``."""
    if not pages:
        return review_writer.NOT_FOUND_TEXT
    return f"{document_label} {document_reader.format_page_list(sorted(pages))}"


def _row(current_name: str, preferred_detail: str, source: str, instances: str) -> review_writer.ReviewRow:
    """Build one unverified Table 1 row."""
    return review_writer.ReviewRow(
        category=CATEGORY_GEOGRAPHIC,
        current_name=current_name,
        preferred_name=f"{review_writer.NOT_VERIFIED_PREFIX}: {preferred_detail}",
        source=source,
        instances=instances,
        needs_change=True,
    )


def rows_from_informal_names(
    candidates: Iterable[informal_names.InformalNameCandidate], document_label: str
) -> list[review_writer.ReviewRow]:
    """Make a row for each possible informal name.

    Args:
        candidates: Output of ``informal_names.find_informal_names``.
        document_label: Short label used in the Instances column.

    Returns:
        One row per candidate.
    """
    rows: list[review_writer.ReviewRow] = []
    for candidate in candidates:
        phrase = candidate.item.phrase
        detail = f"not in GNIS. If it is an informal name, write '{candidate.lowercase_form}'."
        if candidate.closest_gnis_name:
            detail += f" Close GNIS name: '{candidate.closest_gnis_name}'."
        rows.append(_row(phrase.best_form, detail, SOURCE_INFORMAL, _instances(document_label, phrase.pages)))
    return rows


def rows_from_style_candidates(
    candidates: Iterable[nomenclature_style.StyleCandidate], document_label: str
) -> list[review_writer.ReviewRow]:
    """Make a row for each name that STA8 says should be lowercase or spelled out.

    Args:
        candidates: Output of ``nomenclature_style.find_style_candidates``.
        document_label: Short label used in the Instances column.

    Returns:
        One row per candidate, with the STA8 page in the Source column.
    """
    return [
        _row(
            candidate.item.phrase.best_form,
            f"{candidate.note} Write '{candidate.suggestion}'.",
            candidate.source,
            _instances(document_label, candidate.item.phrase.pages),
        )
        for candidate in candidates
    ]


def _uses_text(count: int) -> str:
    """Write a count of uses, for example ``"3 uses"``."""
    return f"{count} {SINGLE_USE_TEXT if count == 1 else PLURAL_USES_TEXT}"


def rows_from_similar_names(
    pairs: Iterable[form_comparison.SimilarNamePair], document_label: str
) -> list[review_writer.ReviewRow]:
    """Make a row for the doubtful name in each pair of close spellings.

    The name that is not in GNIS is the one listed. If neither or both are in GNIS, the less common one is.

    Args:
        pairs: Output of ``form_comparison.find_similar_names``.
        document_label: Short label used in the Instances column.

    Returns:
        One row per pair.
    """
    rows: list[review_writer.ReviewRow] = []
    for pair in pairs:
        first_in_gnis = pair.first.label == name_harvest.LABEL_IN_GNIS
        second_in_gnis = pair.second.label == name_harvest.LABEL_IN_GNIS
        listed, other = (pair.first, pair.second) if second_in_gnis and not first_in_gnis else (pair.second, pair.first)
        other_in_gnis = other.label == name_harvest.LABEL_IN_GNIS
        other_text = f"'{other.phrase.best_form}' ({_uses_text(other.phrase.total_count)}"
        other_text += ", in GNIS)" if other_in_gnis else ")"
        detail = f"close to {other_text}, {pair.edit_distance} edit(s) apart. Check which spelling is correct."
        rows.append(
            _row(listed.phrase.best_form, detail, SOURCE_SIMILAR, _instances(document_label, listed.phrase.pages))
        )
    return rows


def rows_from_case_oddities(
    oddities: Iterable[form_comparison.CaseOddity], document_label: str
) -> list[review_writer.ReviewRow]:
    """Make a row for each name written with unusual capitals.

    Args:
        oddities: Output of ``form_comparison.find_case_oddities``.
        document_label: Short label used in the Instances column.

    Returns:
        One row per name.
    """
    return [
        _row(
            oddity.written_form,
            f"written elsewhere as '{oddity.usual_form}'.",
            SOURCE_CASE,
            _instances(document_label, oddity.pages),
        )
        for oddity in oddities
    ]


def _shorten_name_list(names_text: str) -> str:
    """Keep the first few names of a "; "-separated list, and say how many were left out."""
    names = names_text.split("; ")
    if len(names) <= MAXIMUM_OFFICIAL_NAMES_SHOWN:
        return names_text
    left_out = len(names) - MAXIMUM_OFFICIAL_NAMES_SHOWN
    return f"{'; '.join(names[:MAXIMUM_OFFICIAL_NAMES_SHOWN])} (and {left_out} more)"


def rows_from_implied_names(
    implied_names: Iterable[name_harvest.ImpliedName],
    document_label: str,
    skip_names: Collection[str] = (),
) -> list[review_writer.ReviewRow]:
    """Make a row for each implied name that GNIS lacks or spells differently.

    Args:
        implied_names: Output of ``name_harvest.find_implied_names``, with GNIS checks attached.
        document_label: Short label used in the Instances column.
        skip_names: Lowercase names that already have a row. An implied name in this set is left out.

    Returns:
        One row per implied name that needs a look. Implied names that GNIS holds as written are left out.
    """
    rows: list[review_writer.ReviewRow] = []
    for implied in implied_names:
        if implied.name.casefold() in skip_names:
            continue
        result_text, official_text = name_harvest.describe_gnis_check(implied.check)
        if implied.check is None or implied.check.status == gnis_state_checker.STATUS_OFFICIAL and not official_text:
            continue
        if implied.check.status == gnis_state_checker.STATUS_NOT_IN_GNIS:
            detail = f"the implied name '{implied.name}' is not in GNIS."
        else:
            official_names = _shorten_name_list(official_text)
            detail = f"the implied name '{implied.name}' is {result_text} in GNIS. Official name: '{official_names}'."
        written = implied.sources[0] if implied.sources else implied.name
        rows.append(_row(written, detail, SOURCE_IMPLIED, _instances(document_label, implied.pages)))
    return rows


def _merge_rows(rows: Iterable[review_writer.ReviewRow], taken_names: set[str]) -> list[review_writer.ReviewRow]:
    """Drop rows whose name already has a row, and merge rows that share a name.

    Args:
        rows: Harvest rows, in order.
        taken_names: Lowercase names that already have a row. The set is not changed.

    Returns:
        The remaining rows. A row that merges several keeps the first one's name and instances.
    """
    merged: dict[str, review_writer.ReviewRow] = {}
    for row in rows:
        key = row.current_name.casefold()
        if key in taken_names:
            continue
        if key not in merged:
            merged[key] = dataclasses.replace(row)
            continue
        kept = merged[key]
        extra_detail = row.preferred_name.removeprefix(f"{review_writer.NOT_VERIFIED_PREFIX}: ")
        kept.preferred_name += f"{MERGED_TEXT_SEPARATOR}{extra_detail}"
        if row.source not in kept.source:
            kept.source += f"{MERGED_SOURCE_SEPARATOR}{row.source}"
    return list(merged.values())


def build_harvest_rows(
    harvest: name_harvest.HarvestResult,
    document_label: str,
    existing_rows: Sequence[review_writer.ReviewRow] = (),
) -> list[review_writer.ReviewRow]:
    """Turn the harvest findings into worksheet rows.

    Args:
        harvest: Output of ``name_harvest.run_harvest``.
        document_label: Short label used in the Instances column.
        existing_rows: Rows already in the review (from GNIS, Geolex, and the flagged-term screen). A harvest
            row for the same name is left out.

    Returns:
        The harvest rows, all marked NOT VERIFIED, with duplicates removed.
    """
    taken_names = {row.current_name.casefold() for row in existing_rows}
    written_rows = [
        *rows_from_informal_names(harvest.informal_candidates, document_label),
        *rows_from_similar_names(harvest.similar_pairs, document_label),
        *rows_from_case_oddities(harvest.case_oddities, document_label),
        *rows_from_style_candidates(harvest.style_candidates, document_label),
    ]
    names_with_rows = taken_names | {row.current_name.casefold() for row in written_rows}
    implied_rows = rows_from_implied_names(harvest.implied_names, document_label, names_with_rows)
    return _merge_rows([*written_rows, *implied_rows], taken_names)
