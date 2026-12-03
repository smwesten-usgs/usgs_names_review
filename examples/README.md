# Examples

Each folder holds a published USGS report (PDF), the review worksheet that `draft_review` produced from it (a
Word document in the two-table FSP layout), and a text summary of the run.

**The worksheet is the file a reviewer works in.** The tool fills in what it can find. The reviewer checks every
row against the report, corrects it, records the result, adds the names the tool missed, and then saves the
finished review without the `_worksheet` ending (for example `sir20205024_names_review.docx`). That finished
file is the one that gets filed.

| Folder | Report | Shows |
|---|---|---|
| `haskell_lake/` | SIR 2020-5024, Haskell Lake, Wisconsin | A small study area: one state and a county list. A name shared by several GNIS features goes to Table 1. |
| `upper_mississippi_illinois_rivers/` | SIR 2025-5101, Upper Mississippi and Illinois Rivers | A large study area: five states and no county list. A correctly spelled name shared by several GNIS features goes to Table 2 with a note. |

These are **drafts, not reviews.** Nothing in them is verified. A person has to confirm every row, and the
drafts contain false items (each README lists the ones we know about) and miss whole categories of names
(figure labels, names that are not in GNIS, Tribal and biologic names, organization names). The point is to
show what the tools produce today and where a reviewer's time is still needed.

Page numbers in the Instances column are PDF page numbers, not the numbers printed on the pages.

## Reproducing a run

Install the package as the top-level README describes. The first run downloads the GNIS state files and the
Geolex unit list (a few minutes). To keep that data somewhere specific, set `USGS_NAMES_REVIEW_DATA` first.
The commands are given in each folder's README. Results can differ slightly from the files here, because GNIS
is refreshed every other month and the Word document carries the date of the run.

The reference data behind these examples: GNIS state files downloaded in early December 2026 and the Geolex
unit list retrieved 2026-12-02.

## Walkthrough script

`walkthrough_haskell_lake.py` runs both passes on the Haskell Lake report (the worksheet from known names, then
the harvest of names no database holds) in one annotated script. Read it top to bottom, then run
`python examples/walkthrough_haskell_lake.py` from the repository root. It writes to a scratch folder,
`walkthrough_output/`, which git ignores.
