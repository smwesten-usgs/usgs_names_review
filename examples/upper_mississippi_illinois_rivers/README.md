# Example: Upper Mississippi and Illinois Rivers

**Report:** Van Appledorn, M., Sawyer, L., Delaney, J., Mueller, C., Youngblood, L., Harrell, J., Breaker, B.,
and Frans, C., 2025, Evaluating hydrologic data products for scientific and management applications related to
potential future streamflow conditions in the Upper Mississippi and Illinois Rivers: U.S. Geological Survey
Scientific Investigations Report 2025-5101, https://doi.org/10.3133/sir20255101 (74 PDF pages). Prepared in
cooperation with the U.S. Army Corps of Engineers. The report is on pubs.usgs.gov and was approved for use as
an example.

**Files**

* `sir20255101.pdf`: the published report.
* `sir20255101_names_review_worksheet.docx`: the review worksheet the tool wrote. A reviewer completes it.
* `run_summary.txt`: the same findings as plain text, plus the warnings.

**Command** (from the repository root; a large study area, so five states and no county list):

```
python -m usgs_names_review.draft_review examples\upper_mississippi_illinois_rivers\sir20255101.pdf IL,IA,WI,MO,MN ^
    --skip-pages 1,2,3,4 --title "Evaluating Hydrologic Data Products ... (SIR 2025-5101)" ^
    --output examples\upper_mississippi_illinois_rivers\sir20255101_names_review_worksheet.docx ^
    --summary-output examples\upper_mississippi_illinois_rivers\run_summary.txt
```

## Why this example

About half of the multi-word GNIS names in this report are shared by several GNIS features across the five
states: Cedar Creek names 67 features, Elkhorn Creek 11, Rock Island 9. Neither a county list, a bounding box,
nor the states named on the same page resolves them (see decision 12 in `design/design_decisions.md`).
So with no county list, `draft_review` lists a correctly spelled shared name in Table 2 and records in the
Source column how many features share it. It does not claim to know which feature the sentence means.

## What the draft found (47 names: 14 in Table 1, 33 in Table 2)

Ten of the Table 1 rows come from the name harvest (their Source column starts with "Name harvest"). They are
candidates marked NOT VERIFIED. The paragraphs below describe the 4 rows from GNIS, Geolex, and the flagged-term
screen.

* **St. Croix Falls** (p. 16), **St. Louis** (pp. 5, 14, 16), **St. Paul** (p. 5): GNIS spells "Saint", and
  Suggestions to Authors, 8th edition (p. 89) says words such as "Saint" are spelled out in geographic names
  (Saint Augustine, not St. Augustine; Mount St. Helens is the one exception). That page is marked "under review"
  in the copy we have, so confirm against the current edition.
* **World Climate Research Programme's Working Group** (p. 5): a false item. It is an organization, and the
  scanner took "Group" as a geologic rank word.

Table 2 holds the rest, such as Mississippi River, Illinois River, Cedar Creek (with the note "67 features
share this name"), Lake Michigan, and Rock Island.

## What the draft does not cover

* **Names that are not in GNIS.** Lock and dam names, pool names, and river-mile references are the likely
  gap in a river report like this one. They were not counted.
* **Organization names.** The cooperator and the agencies named in the text are not checked.
* **Names inside figures.** The run warns about a raster figure on PDF page 40.
* Which feature a shared name means.
