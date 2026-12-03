# Breadcrumbs: current state

First written at the initial commit, last updated after harvest step 4 and the walkthrough script (276 tests pass).
The two commits after the initial one are pushed; the walkthrough script, `.gitignore` line and
`examples/README.md` pointer are not committed yet. It stands alone. Update it (or add a dated file) when something significant changes.
Decisions and their reasons are in `design_decisions.md`; coding and environment rules are in
`expectations_for_kiro.md`.

## What this project is

A USGS names review (under Fundamental Science Practices, FSP) checks the spelling, use, and style of
geographic, hydrologic, geologic, biologic, and Tribal names (and potentially derogatory words) in a report or
data release. This package tests how far deterministic Python, plus an assistant for judgment calls, can get.

## What exists

| Module (`src/usgs_names_review/`) | Does |
|---|---|
| `document_reader` | PDF to page-tagged text. Removes running headers, page numbers, margin line numbers, contents pages, and reference lists. Rebuilds letter-by-letter rotated labels. Cover pages must be passed as `skip_pages`. |
| `gnis_state_checker` | Any-state GNIS lookup from the bulk file: official names, variants and renames (with the decision date), county filter, "St." to "Saint", flagged-word screen, state-file download. |
| `gnis_scanner` | Finds every GNIS name in a document with no name list. Flags spelling that differs from GNIS. Filters single-word noise. Whole-text flagged-word scan. |
| `geolex_client` | Local copy of all Geolex units. Says whether a written name is a recorded usage for a state, differs from it, has none there, or is not a unit (with close spellings). |
| `geolex_scanner` | Finds "<Capitalized words> <rank word>" phrases and checks them. |
| `figure_pages` | Flags figures whose labels are raster images. Renders pages and zoomed crops to a scratch folder. |
| `review_writer` | The FSP two-table Word document and draft rows from GNIS and Geolex results. |
| `draft_review` | Command that chains the above into a first-draft Word review: `python -m usgs_names_review.draft_review --help`. |
| `name_harvest` | Steps 1 to 3 of decision 14 (step 3: names implied by lists, such as "Squirrel and Squaw Lakes"): finds capitalized phrases, sorts them by head word (geographic not in GNIS, road name, organization, system or datum, Tribal term, compound name, citation, geologic unit, extends a GNIS name, unclassified). Writes a Markdown report. Not yet in the worksheet. `python -m usgs_names_review.name_harvest --help`. |
| `form_comparison` | Step 4 (decision 16), uses `rapidfuzz`: pairs of harvested names with close spellings (typos, an inserted initial) and known names written with unusual capitals. Its two sections are added to the harvest report. |
| `examples/walkthrough_haskell_lake.py` | Not a module. An annotated start-to-finish script that runs `draft_review` and the harvest on the Haskell Lake report and writes to `walkthrough_output/` (git-ignored). The top-level README explains how to run it. |
| `data_locations` | Where downloaded data is stored (`USGS_NAMES_REVIEW_DATA`). |

`steering/names_review_procedure.md` is a draft procedure for an assistant or a person. It has not been run
end to end.

## Harvest build order (decision 14)

| Step | What | State |
|---|---|---|
| 1 | Extract capitalized runs (roads, ampersand, brackets, legend joins after "Package") | Built |
| 2 | Head-word classification | Built |
| 3 | Names implied by lists and pairs, checked against GNIS | Built |
| 4 | Form comparison (decision 16) | Built |
| 5 | Informal-name finding (STA p.88): a capitalized place name not in GNIS is informal | Next |
| 6 | Candidates CSV with an empty `label` column, writer and reader | Not built |
| 7 | Worksheet integration, with an organization category | Not built |
| 8 | Later: State abbreviations after place names (STA p.86), organization-abbreviation consistency (STA p.196) | Not built |

Results on the examples: Haskell Lake gives 18 similar-spelling pairs and 3 unusual-capital forms; the Upper
Mississippi/Illinois report gives 7 and 2. Real finds include "OLD PRARIE ROAD", "Noble F. Lee Memorial Field"
against "Noble Lee Memorial Field", "K. Hansen" against "K. Hanson", and "Unnamed lake". Known noise: legend and
panel labels ("A. Layers"), sentence-case headings, citation fragments. This is accepted; the preference is simple
code that catches most odd items, not all.

## How to work on it

* Create the environment as the README describes, then `pip install -e ".[test,dev]"`.
* Before finishing: `python -m ruff format`, `python -m ruff check`, `python -m pytest -q`.
* The first run downloads about 20 MB per state (GNIS) and about 6 MB (Geolex, around 3 minutes).

## What is missing, in priority order

1. **Finish the pattern harvest for names not in GNIS** (airports, roads, local creeks, locks and dams, informal
   features): steps 1 to 4 are built; steps 5 to 7 above remain.
2. **Recall check:** an independent human list of problem names for a published report, compared with the
   tool output. Until this exists, completeness cannot be claimed.
3. **README (.txt and .md) and FGDC XML readers** (skip citations and contacts), and consistency checks
   across the report, README, and XML (spelling, capitalization, Saint/St.).
4. **Run the steering file end to end** with an assistant on a full report.
5. **Geologic gaps:** short forms ("Oneota"), plurals ("Decorah, Platteville and Glenwood Formations"), units
   named only as aquifers, and misspellings in free text such as "pre-Cambrian".
6. **Flagged-term list:** it holds one word ("squaw"); it needs an owner and a source. Tribal names have no
   verified source and always go to a human.
7. **An example run** (a published report, its draft review, and a run summary) and the **benchmark** idea in
   decision 11.
8. Check the Geolex API's terms of use and rate limits.
9. **Location scope:** decision 12 is implemented (state list, shared names as a note for large study areas).
   Not built, by decision: a bounding-box filter.
10. **Noise from the multistate runs** (see decision 12): ALL-CAPS figure labels, bare state names, and
    non-geologic phrases ending in a rank word.
11. **Unread parts of the GNIS file** (historical features, BGN decisions): see "Reference data" in
    `design_decisions.md`.
12. **Rules from Suggestions to Authors** (decision 15, `reference/sta8.pdf`): informal-name capitalization, State
    abbreviations after place names, organization abbreviation consistency. The apostrophe retry and the Mount St.
    Helens exception are built. Page 89 is marked "under review" in our copy.
13. **Extended tier** (decision 13), lower priority: organization names (consistency within the document) and
    NWIS station names and site numbers (current version only). Reported in their own category, apart from
    official names-review findings.

## Open questions for the repo owner

* Commit the walkthrough script, and delete `examples/haskell_lake/sir20205024__harvest_output.md` (an old harvest
  report that was committed by mistake; the walkthrough regenerates a current one).
* `reference/sta8.pdf` is 12.7 MB and the example PDFs add about 18 MB.
* Confirm the STA8 p.89 rules (Saint, apostrophe, period, informal names) against the current edition.
* Whether CIR 1557 (9 states) may be added as an example. It is not in the repo. TCAAP and Michigan SWB are
  unreleased and must stay out.

## Gotchas

* PDF page numbers differ from printed page numbers. Reports in this tool use PDF pages in the Instances
  column, and the document says so.
* GNIS stores a stream at its mouth, so a long river lists counties far from the study area. Roads, airports,
  locks and dams, and many local names are not in GNIS. GNIS spells "Saint", not "St.". A lake can have the
  class Reservoir.
* Same-named features need a county or coordinates to tell apart. Check the figure.
* ALL-CAPS text (figure and table labels) and lowercase prose can produce false Table 1 items such as
  "FOREST COUNTY" or "Three lake". A person screens them.
* The Geolex `units_in` search is a word match, so a misspelling can return unrelated units. Compare the unit
  name exactly against the local copy.
* PyMuPDF 2.x: use `import pymupdf` (not `fitz`). `insert_image` keeps proportions by default; pass
  `keep_proportion=False` when a test needs an exact rectangle.
* In PyMuPDF block mode each rotated letter is its own block, so letter runs must be joined across blocks on
  the page.
* Reference lists end at the next "Appendix N." heading, which matches how USGS reports place one list at the
  end of each appendix.
* Figure legends put entries on adjacent lines with no separator, so names can join ("LAK Package Tower Creek").
  Runs now end after "Package"; other legend joins are not caught.
* A scan sentence that starts with a capitalized word ("The Cooper Falls Formation ...") can be read as part of
  the unit name.
