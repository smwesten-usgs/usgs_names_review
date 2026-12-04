# Example: Haskell Lake, Wisconsin

**Report:** Leaf, A.T., and Haserodt, M.J., 2020, Hydrology of Haskell Lake and investigation of a groundwater
contamination plume, Lac du Flambeau Reservation, Wisconsin: U.S. Geological Survey Scientific Investigations
Report 2020-5024, 79 p., https://doi.org/10.3133/SIR20205024 (92 PDF pages including the cover and appendixes).
The report is on pubs.usgs.gov. Page 4 of the PDF notes that it may contain copyrighted material; the Esri
basemap credits on PDF pages 26 and 32 are the visible case.

**Files**

* `sir20205024.pdf`: the published report.
* `sir20205024_names_review_worksheet.docx`: the review worksheet the tool wrote. A reviewer completes it.
* `run_summary.txt`: the same findings as plain text, plus the warnings.

**Command** (from the repository root; a small study area, so one state and a county list):

```
python -m usgs_names_review.draft_review examples\haskell_lake\sir20205024.pdf WI --counties Vilas,Oneida ^
    --skip-pages 1,2,3 --title "Hydrology of Haskell Lake ... (SIR 2020-5024)" ^
    --output examples\haskell_lake\sir20205024_names_review_worksheet.docx ^
    --summary-output examples\haskell_lake\run_summary.txt
```

## What the draft found (63 names: 27 in Table 1, 36 in Table 2)

Fifteen of the Table 1 rows come from the name harvest (their Source column starts with "Name harvest"). They are
candidates marked NOT VERIFIED: possible informal names, close spellings, unusual capitals, and names implied by
lists. The paragraphs below describe the 12 rows from GNIS, Geolex, and the flagged-term screen.

Useful findings:

* **Squaw Lake** (p. 15) is now **Amber Lake**. The Board on Geographic Names decision is dated 2021-09-09,
  after the report was published in 2020, so the report could not have known. The whole-text screen for
  flagged terms also finds "Squaw Lakes" (p. 14), which the GNIS scan cannot see. Which lake the report means
  should be confirmed from its map.
* **Cooper Falls Formation** (p. 19) is not a Geolex unit. The close match is Copper Falls Formation.
* **Wildcat Lake member** (p. 22, a figure legend) is written with a lowercase "member". The text uses
  "Member".
* **St. Germain** (pp. 75, 82): GNIS spells "Saint Germain", and Suggestions to Authors, 8th edition (p. 89) says
  "Saint" is spelled out in geographic names.
* **Spring Lake, White Sand Lake, Whitefish Lake:** several GNIS features share each name, so a person has to
  pick one. This is a Table 1 item because a county list narrows the area.

False or noisy items in Table 1 (a person would dismiss these):

* **FOREST COUNTY, IRON COUNTY, ONEIDA COUNTY:** ALL-CAPS labels in a figure.
* **Three lake:** lowercase prose that matches the lake "Three Lake".

## What the draft does not cover

* **Names that are not in GNIS.** "Tower Creek" (used 107 times) and the airports, roads, and other local
  names in the report are invisible to the GNIS scan.
* **Names inside figures.** The run warns about raster figures on PDF pages 16, 84, and 87 whose labels were
  not read.
* Tribal, biologic, and organization names.
* Which feature a shared name means (a person decides).
