"""A start-to-finish walkthrough: screen one report for names that need a person's attention.

This script runs the whole pipeline on the Haskell Lake report (SIR 2020-5024) in two passes, and writes the
results to a scratch folder. It is meant to be read top to bottom. Each step says what it does and why.

The idea is a "good-enough" screen. Nothing here is verified. The tools sort the names in a report so that a
reviewer reads the most uncertain ones first, instead of every name in a 92-page PDF.

    Pass 1, "known names":    names that GNIS or Geolex hold, checked for spelling, renames, and flagged terms.
    Pass 2, "unknown names":  names that no database holds (roads, airports, local creeks, organizations),
                              plus inconsistencies in how the report writes its own names.

Run it from the repository root, after installing the package as the top-level README describes::

    python examples/walkthrough_haskell_lake.py

The first run downloads the Wisconsin GNIS file and the Geolex unit list (a few minutes). To keep that data
somewhere specific, set the ``USGS_NAMES_REVIEW_DATA`` environment variable first.
"""

from __future__ import annotations

import pathlib

from usgs_names_review import (
    document_reader,
    draft_review,
    form_comparison,
    gnis_state_checker,
    name_harvest,
)

# --- What we are reviewing --------------------------------------------------------------------

REPOSITORY_ROOT: pathlib.Path = pathlib.Path(__file__).resolve().parent.parent
REPORT_PDF: pathlib.Path = REPOSITORY_ROOT / "examples" / "haskell_lake" / "sir20205024.pdf"
REPORT_TITLE: str = "Hydrology of Haskell Lake and investigation of a groundwater contamination plume (SIR 2020-5024)"

# The study area is small: one state and two counties. Giving a county list lets the tool treat a name shared by
# several GNIS features as something worth a person's time. Without a county list, such a name is only a note.
STATE_CODES: tuple[str, ...] = ("WI",)
COUNTIES: tuple[str, ...] = ("Vilas", "Oneida")

# The cover, title, and copyright pages are not part of the report text. PDF page numbers start at 1.
PAGES_TO_SKIP: tuple[int, ...] = (1, 2, 3)

# Scratch output. Delete the folder whenever you like. Nothing in the repository depends on it.
OUTPUT_FOLDER: pathlib.Path = pathlib.Path("walkthrough_output")
WORKSHEET_PATH: pathlib.Path = OUTPUT_FOLDER / "sir20205024_names_review_worksheet.docx"
HARVEST_REPORT_PATH: pathlib.Path = OUTPUT_FOLDER / "sir20205024_name_harvest.md"


def run_pass_one_known_names() -> None:
    """Pass 1: check every name that GNIS or Geolex knows, and write the Word worksheet.

    ``run_draft_review`` does the following in one call:

    1. Reads the PDF and removes running headers, page numbers, contents pages, and reference lists, so that
       a citation such as "Wisconsin Department of Natural Resources" is not read as a place name.
    2. Finds every name in the text that is in the GNIS file for the study state, and checks its spelling
       against the official form. A renamed feature (for example "Squaw Lake", now "Amber Lake") is flagged.
    3. Finds geologic names ("Cooper Falls Formation") and checks them against the Geolex list.
    4. Screens the whole text for words that may be derogatory.
    5. Writes the two-table worksheet. Table 1 holds findings (a person must act). Table 2 holds names that
       look right. Every row is a candidate, never a verified result.
    """
    settings = draft_review.DraftReviewSettings(
        pdf_path=REPORT_PDF,
        state_codes=STATE_CODES,
        counties=COUNTIES,
        skip_pages=PAGES_TO_SKIP,
        title=REPORT_TITLE,
        output_path=WORKSHEET_PATH,
        overwrite=True,  # scratch folder, so re-running the walkthrough is fine
    )
    result = draft_review.run_draft_review(settings)
    print(f"Wrote {result.output_path}")
    for line in draft_review.summarize_rows(result.rows):
        print(f"  {line}")
    for warning in result.warnings:
        print(f"  WARNING: {warning}")


def run_pass_two_unknown_names() -> None:
    """Pass 2: harvest the names that no database holds, and look for inconsistencies.

    The steps below are the same ones ``python -m usgs_names_review.name_harvest`` runs.
    """
    # Step 1. Read the PDF again (pass 1 read it inside ``run_draft_review``).
    reader_configuration = document_reader.ReaderConfig(skip_pages=PAGES_TO_SKIP)
    document = document_reader.read_pdf(REPORT_PDF, draft_review.DEFAULT_DOCUMENT_LABEL, reader_configuration)

    # Step 2. Load GNIS for the study state. It is used twice: to decide which names are "in GNIS", and to learn
    # which last words ("Lake", "Creek", "Airport") usually end a geographic name. Learning them from GNIS keeps
    # the list free of guesses.
    geopackage_paths = {code: gnis_state_checker.ensure_state_geopackage(code) for code in STATE_CODES}
    index = gnis_state_checker.GnisIndex.from_geopackages(geopackage_paths)
    head_words = name_harvest.build_head_word_table(index.official_records())

    def is_in_gnis(name: str) -> bool:
        return index.check(name).status != gnis_state_checker.STATUS_NOT_IN_GNIS

    # Step 3. Find every run of capitalized words ("Tower Creek", "Noble F. Lee Memorial Field") and sort each into
    # a group by its last word. Names with a geographic last word that GNIS lacks are the main catch.
    phrases = name_harvest.extract_phrases(document)
    classified = name_harvest.classify_phrases(phrases, head_words, is_in_gnis)

    # Step 4. Lists and pairs name features without spelling them out ("Booth and Buckskin Lakes" means Booth Lake
    # and Buckskin Lake). Expand them, then check each implied name in GNIS.
    implied_names = name_harvest.find_implied_names(document, head_words)
    name_harvest.attach_gnis_checks(implied_names, index, list(COUNTIES))

    # Step 5. Compare the report with itself. Two names with close spellings ("Old Prairie Road" and
    # "OLD PRARIE ROAD"), or a name written with odd capitals ("Unnamed lake"), are candidates for a person to
    # look at. This is where the report's own inconsistencies show up.
    similar_pairs = form_comparison.find_similar_names(classified)
    case_oddities = form_comparison.find_case_oddities(document, classified)

    # Step 6. Write everything to one Markdown file, grouped so that the least certain items come first.
    report_text = name_harvest.build_markdown_report(
        classified,
        REPORT_PDF.name,
        ", ".join(STATE_CODES),
        implied_names,
        form_comparison.build_markdown_sections(similar_pairs, case_oddities),
    )
    HARVEST_REPORT_PATH.write_text(report_text, encoding="utf-8", newline="\n")

    by_label = name_harvest.group_by_label(classified)
    print(f"Wrote {HARVEST_REPORT_PATH}")
    print(f"  {len(classified)} phrases harvested")
    print(f"  {len(by_label.get(name_harvest.LABEL_GEOGRAPHIC, []))} place names that GNIS does not hold")
    print(f"  {len(implied_names)} names implied by lists and pairs")
    print(f"  {len(similar_pairs)} pairs of names with close spellings")
    print(f"  {len(case_oddities)} names written with unusual capitals")


def main() -> None:
    """Run both passes and say where to start reading."""
    OUTPUT_FOLDER.mkdir(parents=True, exist_ok=True)
    print("Pass 1: names that GNIS or Geolex know")
    run_pass_one_known_names()
    print("\nPass 2: names that no database holds, and inconsistencies")
    run_pass_two_unknown_names()
    print(
        "\nWhere to start reading:"
        f"\n  1. {WORKSHEET_PATH}: Table 1 first. Each row is a name a person must check."
        f"\n  2. {HARVEST_REPORT_PATH}: the sections 'Possible spelling variants', 'Names written with unusual"
        "\n     capitals', 'Names implied by lists and pairs', and 'geographic_not_in_gnis'."
        "\nThe tools do not verify anything. They point at the names most likely to need a decision."
    )


if __name__ == "__main__":
    main()
