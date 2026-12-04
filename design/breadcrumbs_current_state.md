# Breadcrumbs: current state

First written at the initial commit; last updated after harvest steps 5 to 8 (informal names, phrase labels, worksheet rows,
STA8 style check), heading detection, and decisions 18 to 23 (329 tests pass, ruff clean). It stands alone. Update it (or add a dated file) when
something significant changes. Check `git status -sb` for anything not yet committed or pushed.
Decisions and their reasons are in `design_decisions.md`; coding and environment rules are in
`expectations_for_kiro.md`.

## Resume here

**To get running** (the README has the full environment steps):

1. Activate the `usgs_names_review` mamba environment and run `python -m pip install -e .[test,dev]` if needed.
2. Optionally set `USGS_NAMES_REVIEW_DATA` to a folder that already holds the GNIS and Geolex downloads. Without
   it, the first run downloads them (a few minutes) to `~/.usgs_names_review/data`.
3. From the repository root: `python -m ruff format`, `python -m ruff check`, `python -m pytest -q`. All should pass.
4. `python examples/walkthrough_haskell_lake.py` shows the whole pipeline on a real report.

**Done since the last note:** harvest steps 5 to 8, heading detection, and the worksheet integration (decisions 18
to 23). `draft_review` now adds the harvest findings to Table 1 by default (`--no-harvest` turns that off).

**Next things**, in order:

1. **Run provenance.** Write the data-load dates (GNIS and Geolex files), the package version, and the settings used
   into each Word and Markdown report. Not built.
2. **Setup for new users.** A clearer first-run path in the README (several colleagues are interested).
3. **README (.txt and .md) and FGDC XML readers**, with consistency checks across the report, README, and XML
   (priority item 3 below).
4. **Word-list files** (flagged terms, facility words, terminology with a source such as "aquitard" from STA7, see
   decisions 18, 22, and 23).
5. Optional, and they hide nothing (decision 20): rejoin a line-end hyphen before a capital ("Streamflow- Routing"),
   and find lake names in a comma list ("lakes, including Buckskin, Crawling Stone").

**How we work** (agreements made while building this):

* Simple code that catches most odd items beats bespoke code that catches all of them. Accept some noise and some
  misses, and write the known ones down (decision 16 does this).
* Small steps, each with tests. Follow `expectations_for_kiro.md`.
* Candidates and flags only, never "verified".
* Commit only when asked, and never push or change git config unless asked.
* Do not use the legacy NWIS services (decision 13). Ask before using any new outside service.
* Journal articles are an intended input (most biologists publish in journals), but a copy can never go in the
  repository (publisher copyright). The user downloads their own copy and runs the tool. The repository may hold
  the citation, the command, and the tool's output to compare with, with quoted context kept short. Examples and
  tests otherwise use USGS reports and hand-built text (decision 17).
* Keep the repository self-contained: no local-drive paths, no personal names or e-mail addresses. TCAAP and
  Michigan SWB reports are unreleased and must stay out.

## What this project is

A USGS names review (under Fundamental Science Practices, FSP) checks the spelling, use, and style of
geographic, hydrologic, geologic, biologic, and Tribal names (and potentially derogatory words) in a report or
data release. This package tests how far deterministic Python, plus an assistant for judgment calls, can get.

## What exists

| Module (`src/usgs_names_review/`) | Does |
|---|---|
| `document_reader` | PDF to page-tagged text. Removes running headers, page numbers, margin line numbers, contents pages, and reference lists. Rebuilds letter-by-letter rotated labels. Marks headings by font so they do not run into the next paragraph (decision 19). Cover pages must be passed as `skip_pages`. |
| `gnis_state_checker` | Any-state GNIS lookup from the bulk file: official names, variants and renames (with the decision date), county filter, "St." to "Saint", flagged-word screen, state-file download. |
| `gnis_scanner` | Finds every GNIS name in a document with no name list. Flags spelling that differs from GNIS. Filters single-word noise. Whole-text flagged-word scan. |
| `geolex_client` | Local copy of all Geolex units. Says whether a written name is a recorded usage for a state, differs from it, has none there, or is not a unit (with close spellings). |
| `geolex_scanner` | Finds "<Capitalized words> <rank word>" phrases and checks them. |
| `figure_pages` | Flags figures whose labels are raster images. Renders pages and zoomed crops to a scratch folder. |
| `review_writer` | The FSP two-table Word document and draft rows from GNIS and Geolex results. |
| `draft_review` | Command that chains the above into a first-draft Word review: `python -m usgs_names_review.draft_review --help`. By default it also adds the harvest findings to Table 1 (`--no-harvest` turns that off, `--harvest-output FILE` writes the harvest report). |
| `name_harvest` | Steps 1 to 3 of decision 14 (step 3: names implied by lists, such as "Squirrel and Squaw Lakes"): finds capitalized phrases, sorts them by head word (geographic not in GNIS, road name, organization, system or datum, Tribal term, compound name, citation, geologic unit, extends a GNIS name, unclassified). Writes a Markdown report. `run_harvest` runs steps 1 to 5 and 8 and returns one result object. `python -m usgs_names_review.name_harvest --help`. |
| `form_comparison` | Step 4 (decision 16), uses `rapidfuzz`: pairs of harvested names with close spellings (typos, an inserted initial) and known names written with unusual capitals. Its two sections are added to the harvest report. |
| `examples/walkthrough_haskell_lake.py` | Not a module. An annotated start-to-finish script that runs `draft_review` and the harvest on the Haskell Lake report and writes to `walkthrough_output/` (git-ignored). The top-level README explains how to run it. |
| `informal_names` | Step 5 (decisions 15 and 19): capitalized place names that GNIS lacks, as possible informal names (STA8 p.88). Skips facility names and names with an ALL-CAPS word. Shows the example text and a close GNIS spelling. One more section in the harvest report. |
| `phrase_labels` | Step 6 (decision 14): a CSV of the unclassified phrases for labeling, with a reviewer column and an assistant-suggestion column. Written by `name_harvest --labels-csv`. Labels are not yet applied to the report. |
| `harvest_rows` | Step 7 (decision 21): turns the harvest findings into Table 1 rows marked NOT VERIFIED, with duplicates removed. Used by `draft_review`. |
| `nomenclature_style` | Step 8 (decisions 22 and 23): capitalized aquifer names, informal geologic event names, and "Mt."/"Ft." that STA8 says to lowercase or spell out, with the STA8 page. One more section in the harvest report. |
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
| 5 | Informal-name finding (STA p.88): a capitalized place name not in GNIS is informal | Built (`informal_names.py`) |
| 6 | Phrase-labels CSV (`phrase_labels.py`): writer, reader, validation, never overwritten | Built; labels not applied to the report |
| 7 | Worksheet integration (`harvest_rows.py`, decision 21): four finding types into Table 1, on by default | Built. Organization category not built (organizations stay in the harvest report) |
| 8 | Style check (decision 22, `nomenclature_style.py`): aquifer and informal-event names lowercase, "Mt." and "Ft." spelled out | Built |
| 9 | Later: State abbreviations after place names (STA p.86), organization-abbreviation consistency (STA p.196) | Not built |

Results on the examples: Haskell Lake gives 13 similar-spelling pairs and 3 unusual-capital forms; the Upper
Mississippi/Illinois report gives 6 and 2. Real finds include "OLD PRARIE ROAD", "Noble F. Lee Memorial Field"
against "Noble Lee Memorial Field", "K. Hansen" against "K. Hanson", and "Unnamed lake". Known noise: legend and
panel labels ("A. Layers"), sentence-case headings, citation fragments. This is accepted; the preference is simple
code that catches most odd items, not all.

## How to work on it

* Create the environment as the README describes, then `pip install -e ".[test,dev]"`.
* Before finishing: `python -m ruff format`, `python -m ruff check`, `python -m pytest -q`.
* The first run downloads about 20 MB per state (GNIS) and about 6 MB (Geolex, around 3 minutes).

## What is missing, in priority order

1. **Finish the pattern harvest for names not in GNIS** (airports, roads, local creeks, locks and dams, informal
   features): built (steps 1 to 8, decisions 14 to 22). The remaining noise is accepted under decision 20.
2. **Recall check:** an independent human list of problem names for a published report, compared with the
   tool output. Until this exists, completeness cannot be claimed.
3. **README (.txt and .md) and FGDC XML readers** (skip citations and contacts), and consistency checks
   across the report, README, and XML (spelling, capitalization, Saint/St.).
4. **Run the steering file end to end** with an assistant on a full report.
5. **Geologic gaps:** short forms ("Oneota"), plurals ("Decorah, Platteville and Glenwood Formations"), units
   named only as aquifers, and misspellings in free text such as "pre-Cambrian". The Illinois review comparison (decision 22) added: short unit
   names in tables (a name with no rank word), terminology that STA8 does not state (aquitard, Precambrian; STA7
   may be used, decision 23), and aquifer-name consistency and rank.
6. **Flagged-term list:** it holds one word ("squaw"); it needs an owner and a source. Tribal names have no
   verified source and always go to a human.
7. **Benchmark** (decision 11). The two example runs exist (`examples/`), but they have no vetted human review to
   score against.
8. Check the Geolex API's terms of use and rate limits.
9. **Location scope:** decision 12 is implemented (state list, shared names as a note for large study areas).
   Not built, by decision: a bounding-box filter.
10. **Noise from the multistate runs** (see decision 12): ALL-CAPS figure labels, bare state names, and
    non-geologic phrases ending in a rank word.
11. **Unread parts of the GNIS file** (historical features, BGN decisions): see "Reference data" in
    `design_decisions.md`.
12. **Rules from Suggestions to Authors** (decision 15, `reference/sta8.pdf`): State abbreviations after place names,
    organization abbreviation consistency. Built: the apostrophe retry, the Mount St. Helens exception, informal-name
    capitalization (step 5), and the style check (decision 22). Page 89 is marked "under review" in our copy.
13. **Extended tier** (decision 13), lower priority: organization names (consistency within the document) and
    NWIS station names and site numbers (current version only). Reported in their own category, apart from
    official names-review findings.

## Added after step 5 (329 tests pass, ruff clean)

* **Heading detection** (decision 19): the reader notes block fonts and marks headings. The harvest adds a period
  after each heading, so "Lake Levels" no longer joins the next paragraph's first word. Check the effect on
  `extends_gnis_name` and `unclassified` counts in both example reports.
* **No config file; run everything; network checks are opt-in flags** (decision 18).
* **Wish list, moved up** (in this order): (1) setup, a clearer README first-run path for new users, since several
  colleagues are interested; (2) run provenance, with data-load dates and versions in each report header;
  (3) word lists in plain files, starting with the flagged terms and the facility words.
* **Over-identify** (decision 20): the leftovers stay in the report, and the phrase-labels CSV is for a person or an
  assistant to work through. Its two label columns start empty. Optional follow-ups that hide nothing: rejoin a
  line-end hyphen before a capital ("Streamflow- Routing"), and find lake names in a comma list ("lakes, including
  Buckskin, Crawling Stone, Broken Bow").
* **Fixed regression:** the heading marker once split sans-serif map labels ("Ike Walton. Lake."). A heading must
  now be at least as large as the body text. Old reports made before this fix, including the Upper Mississippi
  labels CSV, may still show the artifact.
* **Style check** (decision 22): `nomenclature_style.py` flags capitalized aquifer names, informal geologic event
  names, and "Mt."/"Ft.", citing STA8 pages 69 and 89. Known gaps from the Illinois review: short unit names in
  tables, terminology without an STA8 source (aquitard, Pre-Cambrian), and aquifer-name consistency and rank.
* **Known issue:** a geologic term that looks like a place ("Wisconsin Valley lobe") shows up as a possible
  informal name. A fix needs the word after the name, so it belongs with the geologic gaps (priority item 5).

## Outside data sources looked at (not built)

Checked on 2026-12-03 by reading the public service pages only. Nothing was downloaded or queried beyond catalog
listings, and no code uses any of these yet. Anything marked "unverified" must be confirmed first. Ask before
using any new service, and list a source under "Consulted" in `design_decisions.md` once it is used.

**ITIS (taxonomic names): likely feasible, and a colleague is interested.**

* Two routes exist. A bulk download (SQLite, PostgreSQL, MySQL, and MS SQL Server, with MD5 checksums) from
  `itis.gov/downloads`, and a web service with a JSON form (`itis.gov/ITISWebService/jsonservice/...`, for example
  `getFullRecordFromTSN?tsn=...`). A newer search-based interface may also exist (unverified).
* Preferred route: the SQLite download, kept outside the repo and read locally, as for GNIS (decision 3). Record the
  data-load date and keep a frozen copy so runs are reproducible. File size and load date are unverified.
* Finding biologic names in the text is the harder part, not the data.
  * Scientific names are usually italic. PyMuPDF exposes font flags, so italic runs can be found. Then check
    spelling and valid-versus-synonym status against ITIS. Start here.
  * Common names ("northern pike") are lowercase apart from proper-name parts, so the capitalized-phrase harvest
    does not see them. Matching them means searching the text for ITIS common-name entries, which is noisy.
    Leave out of a first version.
* **Probe, 2026-12-03** (throwaway scripts, not in the repo), on SIR 2026-5054 (36 pages, fish-focused), a USGS report
  that may be named here. It is not in the repository yet; adding it as an example is a separate decision.
  * Italic detection works. PyMuPDF font names and flags (`TimesNewRomanPS-ItalicMT`) gave 61 distinct italic
    runs. Eleven look like binomials: ten are real scientific names (for example *Acipenser fulvescens*, 14 uses)
    and one is a false hit, an italic phrase ("Idealized management comparison"). The rest are mathematical symbols.
    A simple pattern (Capitalized genus plus one or two lowercase words) is enough to start. Genus-only names,
    authority strings, and names split across lines need more.
  * The ITIS JSON service answered. `searchByScientificName` returned one valid record for each of four real names,
    with author, a usage rating of "valid", and common names ("lake sturgeon" for *Acipenser fulvescens*). A
    misspelling (an extra letter) returned zero hits, which is the signal we want. No key was needed.
  * Gotcha: the `getFullRecordFromTSN` response was not valid UTF-8 (a stray Latin-1 byte). Decode as UTF-8, and
    fall back to cp1252.
  * Not tried: synonyms (a name whose usage rating is not "valid", and the accepted name), the bulk SQLite download,
    rate limits, and the common-name side. A first build could check each italic binomial for existence and
    validity, report the accepted name for a synonym, and optionally compare the common name written nearby.
* Other sample files for later (data-release XML metadata and README files) sit in the same local samples folder.
  They are for the planned README and FGDC XML readers (priority item 3), not for ITIS.
* To prepare for a session with a taxonomy-heavy publication: bring the PDF (published, so it can be an example),
  and decide what the colleague wants checked (spelling of scientific names, synonym or outdated names, authority
  strings, capitalization of common names). Check what STA8 says about biologic names (not yet read for this
  project).

**NWIS gage IDs and station names (extended tier, decision 13): feasible, small, low noise.**

* Use only the current Water Data API (`api.waterdata.usgs.gov/ogcapi/v1`). Its catalog lists `monitoring-locations`,
  `site-types`, and `hydrologic-unit-codes` collections. The legacy NWIS services are not to be used.
* Plan: find site numbers in the text (8 to 15 digits, often written "USGS 05357335"), look up each distinct number
  once, and compare the station name written beside it with the current record. A report has a handful of IDs, so
  no bulk download is needed. The Haskell Lake report pairs "05357335" with "Bear River near Manitowish Waters, WI".
* Unverified: the collection's field names, rate limits, whether an API key is needed, and the terms of use.

**NHD and HUC names: low value.**

* NHD stream and waterbody names derive from GNIS, which is already checked, so it adds little.
* A real gap is hydrologic unit (HUC) names that reports cite ("Upper Mississippi-Kaskaskia-Meramec"). They come
  from the Watershed Boundary Dataset. Unverified: whether the `hydrologic-unit-codes` collection holds names or only
  codes. Worth a look later.
* The Network Linked Data Index (`api.water.usgs.gov/nldi`) links NWIS sites to NHDPlus. It is live but not needed
  for name checking. The full NHDPlus downloads are very large and are not worth it for this.

## Open questions for the repo owner

* `reference/sta8.pdf` is 12.7 MB, `reference/sta7.pdf` is 39.6 MB, and the example PDFs add about 18 MB.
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
