# Design decisions

Only significant decisions are recorded here: what was decided, why, and what was rejected.

## Reference data: what the scripts consult, and what they do not

### Consulted (the external data the code uses, plus the style guide that people read)

| Source | What is used | How it is obtained |
|---|---|---|
| **GNIS (Geographic Names Information System)**, maintained under the U.S. Board on Geographic Names (BGN) | Domestic names: official name, variant names (renames, with the BGN decision date), feature class, state, county (including all counties of a multi-county feature) | Per-state bulk GeoPackage (`Gazetteer_<state>_GPKG`) from the public National Map S3 bucket. Downloaded once, then read locally. |
| **Geolex (USGS National Geologic Map Database lexicon of geologic names)** | Geologic unit names, the usage strings recorded for each state, and unit age | Full unit list downloaded once from the NGMDB Geolex JSON API and cached locally |
| **Suggestions to Authors, 8th ed. (STA8)** | Style rules for names, quoted with page numbers in decision 15 | Read by people from `reference/sta8.pdf`. No code queries it. |
| **A flagged-term list** (a short word list in `gnis_state_checker.FLAGGED_TERMS`, currently one word) | Whole-text screen for potentially derogatory words | Lives in the code. It has no external source or owner yet. |

Nothing else is queried by code. In particular, the live GNIS web service and the FSP guidance web pages are not used.

### Not consulted (known gaps, not oversights)

| Source | Would be needed for | Status |
|---|---|---|
| **GNIS historical features, BGN decisions list, and feature-description history** (tables that already sit inside the state GeoPackage) | Names of features that no longer exist or that were renamed, and the text of each decision | Present in the file, not read |
| **GNIS foreign and undersea names** (NGA GEOnet Names Server, BGN Foreign Names, Undersea Features) | Reports about places outside the United States | Not referenced |
| **Federal Register list of recognized Tribal entities (BIA)** and Tribal government sources | The formal names of Tribes, Bands, and Reservations | Not referenced. Tribal names always go to a person. |
| **ITIS (Integrated Taxonomic Information System)** and similar (WoRMS, state lists, common-name authorities) | Biologic names | Not referenced. ITIS offers a bulk SQLite download and a JSON web service, so it is likely feasible; see the breadcrumbs |
| **NHD, NHDPlus, and the Watershed Boundary Dataset** | Hydrologic names and HUC names as used in USGS hydrography products | Not referenced. NHD stream names derive from GNIS. |
| **State geological survey lexicons and other geologic name sources** | State-specific geologic usage that Geolex does not record | Not referenced |
| **U.S. Census (TIGER) and state or local road, airport, and facility data** | Roads, airports, locks and dams, businesses, and local features that are not in GNIS | Not referenced |
| **Agency sources** (National Park Service, Forest Service, Fish and Wildlife Service names) | Units and facilities named by an agency | Not referenced |
| **Organization names** (cooperating agencies, data sources, publishers) | Agency and organization names such as "South Dakota Department of Transportation" | No single authority exists. Planned: internal-consistency check only (decision 13). |
| **NWIS (USGS National Water Information System)** | Streamgage and monitoring-location names and site numbers | Not referenced. Planned as a lower-priority extended check, current version only, through the newer USGS water data services. The legacy NWIS web services are not to be used (decision 13). |
| **The USGS names-review guidance pages** (FSP) | The current requirements | Blocked to scripts. The steering file summarizes them secondhand. |

An absent name is therefore a finding for a person ("not in GNIS"), not proof of an error.

## 1. Candidates and flags, never "verified"

Nothing the tools produce is verified. Each result is a candidate or a flag with provenance (source file,
version or date, query). A person confirms every name and attests the review.

*Why:* the databases are incomplete and change over time (a name can be renamed after a report is
published), and the judgment calls (which same-named feature a sentence means, informal versus formal
usage, Tribal names) cannot be settled by code.

## 2. Hybrid design: code for the mechanical work, a person or assistant for judgment

Code handles text extraction, scoping, GNIS and Geolex lookups, and the Word output. A person or an assistant
handles figure reading, names that no database covers, Tribal names, and final wording. The tools must
still produce a useful draft with no model at all (rows marked NOT VERIFIED).

*Rejected:* an end-to-end LLM review. It cannot be reproduced or scored, and the lookups are better done
against local data.

## 3. Local bulk data, not live services

* **GNIS:** use the per-state bulk GeoPackage files from the public National Map S3 bucket. The live service
  returned false zeros for names that the bulk file contains, and its search caps results at 2,000 records.
* **Geolex:** download the full unit list once from the NGMDB Geolex JSON API and keep a local copy. The
  Geolex search page blocks scripts; the API does not. The API is not advertised and its terms of use have
  not been checked, so the download is small, slow, and identifies itself (see decision 9).

*Why:* reproducible, offline after the first download, and the lookups can be tested.

## 4. County filtering uses `Gaz_InCounties`

The `DomesticNames` table stores one county per feature, but many features lie in several counties (about
7 percent of Wisconsin features). Filtering on the single stored county misses real matches.

## 5. Input is PDF; metadata is FGDC CSDGM XML

Reports are read from PDF with PyMuPDF. Word input was dropped. Only FGDC CSDGM XML is planned for data
release metadata (ISO is not needed). README and XML readers are not built yet.

## 6. Output contract: the two-table FSP Word document

The output is a landscape Word document with Table 1 (names that need a change or could not be verified) and
Table 2 (no action), five columns, an inconsistencies section, a reconciliation placeholder, and a draft
notice. Reviewers already work in this layout. The tool writes a **worksheet** (`<report>_names_review_worksheet.docx`)
that a reviewer completes and saves as the finished review (`<report>_names_review.docx`). The writer refuses to
overwrite an existing file and never writes next to the source PDF unless given that path.

*Rejected:* a bespoke report format.

## 7. The draft keeps multi-word GNIS names only

Single-word GNIS names (surnames, common place names) swamp the real findings. The scanner filters them
with capitalization, lowercase-word, citation-context and variant-only tests, and the draft leaves them out.
Names that are not in GNIS (roads, airports, locks and dams, local features) are found by the separate name
harvest (decision 14). It is built through step 4 and is not yet part of the worksheet.

## 8. Raster figures are found and rendered, but not read by code

`figure_pages` does three mechanical things. It finds pages whose figure labels are probably raster (a large
embedded image with almost no text over it), and `draft_review` puts a warning for each such page in its run
summary. It renders whole pages to PNG files, and it renders zoomed crops (for small labels), both in a scratch
folder and never beside the author's file. Vector figures need none of this, because their labels are real text and
`document_reader` already extracts them (including letter-by-letter rotated labels).

The code does not read the pixels. There is no OCR. Reading a rendered page or crop is a judgment step for a person
or an image-capable assistant, and `steering/names_review_procedure.md` tells the assistant how (render, crop at 260
to 300 dpi, re-read when two readings are plausible, enter the name with a "[figure]" mark, and say so in the
inconsistencies list if a figure cannot be read). This step depends most on the model used, because a misread name
(for example Rush Lake read as Bush Lake) passes every database check. The steering procedure has not been run
end to end, so the image-reading step is untested.

*Rejected for now:* adding an OCR dependency. Raster labels are few, OCR errors would look like real misspellings,
and the harvest and form comparison would then treat them as text.

## 9. Configuration through environment variables, and a self-contained repo

* `USGS_NAMES_REVIEW_DATA` sets where GNIS and Geolex data are stored (default: a folder in the home
  directory). The data is large, fetched on first use, and kept out of git.
* `USGS_NAMES_REVIEW_CONTACT` is added to the User-Agent sent to the Geolex API. No contact details are
  stored in code.
* The repository must not point at files elsewhere on a local drive.

## 10. Packaging

* The repository, distribution and import package are all named `usgs_names_review` (underscores, no hyphens,
  so one spelling works everywhere).
* `src/` layout, installed with `pip install -e .`. Runtime dependencies are `pymupdf`, `python-docx` and
  `rapidfuzz` (decision 16). Tests need `pytest`; development uses `ruff` for linting and formatting (no black).
* A dedicated mamba environment, `usgs_names_review`, keeps the dependency list known.

## 11. Planned, not built: a benchmark of document and vetted-review pairs

Accumulate published documents paired with carefully vetted reviews (stored as a strict CSV that can be read
from, and written back to, the Word layout). Use them for regression testing, for comparing models on the
judgment steps, and for a roadmap built from labeled misses. Keep frozen copies of the GNIS and Geolex files
used, so scores are reproducible. Hold some pairs out of tuning. Use published documents only.

## 12. Location scope beyond a few counties (resolved: state list, ambiguity as a note)

**Status:** decided and built (see "Implemented" below). The text up to "Revised direction" is the reasoning and
test record from before the decision. It still says "the tools take a single state" and "none chosen", which
described the code at that time. `draft_review` and `name_harvest` now take a list of states.

The draft review narrows GNIS matches with a list of study-area counties. This works for a report on one lake
or a few counties. It does not scale to a multistate or CONUS-level report: no short county list exists, the
tools take a single state, and the same name occurs thousands of times nationally (Mill Creek, Spring Lake).

Two jobs are mixed together in the lookup, and they scale differently:

* **Spelling check** ("is this a GNIS name, and is it written as GNIS writes it?"). It needs no location. It
  works at any scale, and it is the part that finds renames, "St." versus "Saint", and capitalization.
* **Identity check** ("which feature does the sentence mean?"). It needs a location. This is the part that
  breaks at large scale, and a person has to settle it anyway.

Options to weigh (none chosen):

1. **Several states.** Accept a list of states and search each state file. Simple, but the local data grows
   (about 20 MB per state file) and same-name collisions grow with it.
2. **Spatial extent instead of counties.** The GNIS file already carries coordinates and a spatial index.
   Filter by a bounding box or polygon, for example from the FGDC metadata bounding coordinates, a
   hand-drawn box, or a hydrologic unit. This handles multistate studies without listing counties.
3. **Spelling check only, with ambiguity reported.** For a large study area, skip location narrowing, report
   every spelling or rename finding, and mark same-name features as "several features share this name" for
   a person. It is honest, but Table 1 gets long.
4. **Context from the document.** Use nearby county, state, and place words, or figure coordinates, to rank
   the candidate features.

Direction agreed before testing: keep the spelling check location-free, accept a list of states, and use
spatial extent (option 2) as the main way to narrow identity.

### Test on a nine-state report (a USGS circular, 68 pages; Illinois, Iowa, Michigan, Minnesota, Missouri, Montana, North Dakota, South Dakota, Wisconsin)

The report was scanned against each state's GNIS file with no county filter (multi-word names only).

* **Names found:** 39 distinct multi-word GNIS names, about 10 per state file.
* **Identity ambiguity:** 22 of the 39 names (56 percent) belong to more than one distinct GNIS feature once
  the nine files are combined (counted by feature id, so a river that crosses states is one feature).
  The worst are generic names: South Fork (14 features), White River (11), Red River (8), Rapid Creek (7).
  The Great Lakes names also have several feature records each.
* **Context cue:** keeping only features in states named on the same page resolved 8 of 34 name/page
  occurrences (24 percent). It also removed the correct feature in some cases ("Lake Michigan" on a page that
  names only Iowa leaves no candidate), so it is unreliable as a filter.
* **Spatial extent:** the study area is the nine states, so an extent filter would be about the same as the
  state list and would narrow almost nothing. It helps only when the extent is much smaller than the states
  searched, as with a basin or a few counties.
* **Noise from scanning every state:** small local features that share a name with a larger thing, for example
  populated places called "New Mexico" and "Santa Fe", and ALL-CAPS figure labels ("LAKE ERIE").
* **Organization names:** none of the cooperating-agency names matched a multi-word GNIS name. The state
  names inside them are single words, which the scanner filters. The GNIS findings were not polluted.

### Revised direction (confirmed and built)

1. Keep the spelling check location-free, always.
2. Accept a list of states.
3. For a large study area, report identity ambiguity as a note, not as a "needs checking" finding. A name
   whose spelling matches an official GNIS name goes to Table 2 with the note "N features share this name".
   Today such a name goes to Table 1 as NOT VERIFIED, which would put about half of this report's names there.
   A spelling difference, a rename, or a flagged term still goes to Table 1.
4. Keep narrowing by counties as an option for small study areas, where it works well. A bounding-box
   filter is not planned (see the tests below).

### Second test: a river-corridor report (a USGS scientific investigations report, 74 pages, Upper Mississippi and Illinois Rivers)

Scanned against the Illinois, Iowa, Wisconsin, Missouri, and Minnesota files.

* **Same ambiguity rate:** 20 of 36 multi-word names (56 percent) belong to more than one distinct feature.
  The worst are tributary names: Cedar Creek (67 features), Elkhorn Creek (11), Rock Island (9), Vermilion
  River (9), Black River (9), Fox River (8).
* **Context cue:** the page-state cue resolved 4 of 74 name/page occurrences.
* **Spatial extent:** unlike the first report, the study area is a corridor, not whole states, so a bounding
  box is a fair test. A generous hand-drawn box (37.0 to 46.0 N, 94.5 to 86.5 W) resolved 2 of the 20 names to a
  single feature (Cedar Creek still had 51 of its 67 features inside). A tighter box resolved 1, and it
  removed every feature of 2 names, which means it can hide the right answer. A box cannot follow a river.

### Conclusion so far

Two reports of different shapes give the same result: about 56 percent of the multi-word GNIS names are
ambiguous at this scale, and neither a state list, page context, nor a bounding box resolves them.
A corridor buffer around river geometry might work, but it needs data we do not have and would not help
for names like Cedar Creek that occur dozens of times near any large river.

Therefore build the ambiguity-as-a-note behavior (item 3 above) first. Treat narrowing by counties as an
option for small study areas only. Do not build a bounding-box filter.

Two reports are still a small sample, but the agreement between them is strong.

### Implemented

`draft_review` takes a list of states (`IA,IL,WI`). With a county list, a shared name is a Table 1 finding
(unchanged behavior). With no county list, a shared name spelled exactly as an official GNIS name is a
Table 2 row with the note "N features share this name (classes; states). Which one the report means was not
checked." Renames, spelling differences, and flagged terms stay in Table 1. A geologic name is accepted if
any study state records the usage in Geolex. Runs on the two reports above gave 4 Table 1 rows (corridor
report, 37 rows in all) and 6 Table 1 rows (nine-state circular, 36 rows in all).

Noise seen in those runs, still present (the Haskell Lake worksheet has the first and third):

* ALL-CAPS figure labels ("LAKE ERIE", "FOREST COUNTY") are flagged as spelling differences.
* A bare state name ("South Dakota") matches the variant name of the feature "State of South Dakota" and is
  flagged.
* A phrase that ends in a rank word but is not geology ("Working Group") is checked against Geolex and fails.
* "St." versus "Saint" is flagged because GNIS spells "Saint". This is correct per GNIS, but a person may
  prefer the USGS style for the place.

## 13. Scope: the official names review first, then an extended tier

The official USGS names review (under FSP) covers geographic, hydrologic, geologic, biologic, and Tribal
names, plus potentially derogatory terms. It does not formally cover cooperator and other organization
names. Reports still carry them in large numbers (one multistate circular names nine cooperating agencies
six times each, plus data-source agencies, publishers, and universities), and a mangled or inconsistent
organization name is an error somebody should hear about early, whoever owns the fix (author, editor, or
typesetter).

Decision: the package treats the work as two tiers, and the review document keeps them apart.

* **Core tier:** the official names review. All current work and the priorities in the breadcrumbs belong
  here.
* **Extended tier (lower priority):** other name problems that are easy to find and that a person would want
  flagged before publication. They go in a separate category in the review document, so they never
  displace or get mistaken for official names-review findings.

Extended-tier items, in rough order:

1. **Organization names, internal consistency only.** Recognize organization names, give them their own
   category (this also keeps them from showing up as stray geographic names), and check that each is
   written the same way everywhere and matches the cooperator statement on the cover. No outside database.
   External verification is deferred: no authority exists for organizations, and agencies are renamed.
2. **NWIS station names and site numbers.** Check streamgage names and eight-digit site numbers against the
   most recent NWIS record only (current names, not history). Use only the current USGS water data services
   (the newer Water Data APIs). The legacy NWIS web services must not be used: they are retired or being
   retired and may already be gone. Confirm the exact current service and its terms when this is built.
   This is a new reference source and must be listed under "Consulted" when added.
3. Other candidates raised so far (not committed to): consistent use of hyphens and dashes, abbreviations,
   and citation formatting. These are outside "names" and are noted only so the idea is not lost.

Tier-2 findings are always "candidate, not verified", like everything else here.

## 14. Harvest of names that are not in GNIS or Geolex

Many real names in a report are in no database: a creek that is not in GNIS, a road, an airport, a lodge, an
organization. The harvest finds them in the text. It also compares the forms of each name inside the document,
which finds spelling and capitalization slips that no database could (a figure label "OLD PRARIE ROAD" against
"Old Prairie Road" in the text).

Decisions:

1. **Head words.** A phrase is classed by the word that says what kind of thing it names: "Creek" in Tower
   Creek, "Road" in Old Prairie Road, "Department" or "Service" in an organization name. The geographic head
   words are taken from GNIS itself (the common words that end official names, by feature class), not
   invented. Organization head words are a short hand-written list.
2. **Precision first.** Only phrases with a head word become rows in the worksheet tables. Every other
   capitalized phrase goes to a separate candidates list for a person or an LLM to skim. (On one 92-page report
   about 420 capitalized phrases were not covered by any row; most are headings, citations, and people's names.)
3. **Capitalization.** Forms of a name are compared ignoring case, to decide they are the same name. Then:
   * An ALL-CAPS figure label is not flagged for its capitalization (it is a common figure style), but its
     spelling is still compared with the other forms.
   * A mixed-case oddity ("HaSkell Lake", "Haskell lake", "Tower creek") is flagged against the form the
     document uses most. These are minor findings and are listed under inconsistencies, not in Table 1.
   * Assumption to confirm with a USGS editor: ALL-CAPS figure labels are acceptable.
4. **Reproducible hand-off.** The tool writes a candidates file (CSV): one row per unclassified phrase, with
   phrase, count, pages, an example sentence, and an empty `label` column. A person (for example in a
   spreadsheet) or an LLM fills in the label (place, organization, method, person, noise, ...). The tool reads
   the file back and adds the labeled names to the worksheet. This works with no LLM, keeps the labels for
   audit, and lets two models be compared on the same file. A prompt-only step with no saved file was rejected
   because it cannot be reproduced.
5. **Organizations** are harvested in the same pass but go in the extended tier (decision 13): their own
   category, and checked for consistency only.

Original build order, in small steps, each with tests (Haskell Lake is the first benchmark: it must find Tower Creek,
Lakeland Airport, Peace Pipe Lane, Old Prairie Road, and the "PRARIE" variant, and it must not flag citation
pairs such as "Batten and Lidwin"):

1. Phrase extractor: capitalized runs with counts, pages, and a context sentence.
2. Head-word lists (from GNIS) and the classifier.
3. Compound plurals ("Booth and Buckskin Lakes" into two names, checked against GNIS).
4. Form comparison and the inconsistencies list.
5. The phrase-labels CSV, written and read back.
6. Worksheet integration, including the organization category.

Revised build order (each step uses the one before it). The step numbers match `breadcrumbs_current_state.md`:

1. Extract capitalized runs. Built.
2. Head-word classification. Built.
3. Names implied by lists and pairs, plus the GNIS fixes that everything calls (retry a possessive apostrophe
   without it, keep Mount St. Helens as the one abbreviated Saint, Suggestions to Authors p. 89). Built.
4. Form comparison. Built in simplified form (decision 16): close spellings, an inserted initial, odd capitals,
   and "&" with "and". Not built: a road's base name across type words.
5. The informal-name finding (Suggestions to Authors, p. 88). Built as `informal_names.py` (decisions 15 and 19).
6. The phrase-labels CSV (built as `phrase_labels.py`). The file is per report, named after it, and never overwritten: a rerun keeps existing rows and appends new phrases. It has a `label` column for the reviewer and a `suggested_label` column for an assistant's guess. The labels are recorded but not yet applied to the report. Rejected for now: using the labels to change the report, until the file has been used.
7. The worksheet integration. Built as `harvest_rows.py` (decision 21): four finding types go into Table 1. The
   organization category was not built; organizations stay in the harvest report.
8. The STA8 style check. Built as `nomenclature_style.py` (decision 22). Later: State abbreviations after place names, and organization-abbreviation consistency.

Step 3 (built): a plural list ("Squirrel, Crawling Stone, Booth, and Buckskin Lakes", "Squirrel and Squaw Lakes",
"Potomac and James Rivers") names each water body without spelling it out, so a database scan never sees them.
`find_implied_names` turns each list into singular names and a pair of names that each end in a head word
("Haskell Lake and Tower Creek") into its parts, then checks each implied name against GNIS. On Haskell Lake this
finds Squaw Lake, which GNIS lists as a variant of Amber Lake, in the list "Squirrel and Squaw Lakes" (p. 14). With
no county list it names 11 renamed lakes, so the harvest command takes `--counties` like the draft review.
Known limit: a capitalized word that starts a sentence and is not in the starter list ("Again Booth and Buckskin
Lakes") becomes part of the first name. Dropping leading words silently was rejected because it would hide names
such as "Little Booth Lake".

Status: steps 1 to 8 are built (`name_harvest.py`, `form_comparison.py`, `informal_names.py`, `phrase_labels.py`,
`harvest_rows.py`, and `nomenclature_style.py`, with tests). The harvest writes a
Markdown report (`--markdown-output`), and `draft_review` adds its main findings to Table 1 of the Word worksheet
(decision 21). Counts below are from an earlier run, before the heading fix. On the Haskell Lake
report the classifier
puts Tower Creek (75 uses), Haskell Lake Lodge, Peace Pipe Lane, Lakeland Airport, Noble Lee Memorial Field,
and Old Prairie Road in the geographic-not-in-GNIS group, 34 phrases in the organization group, 7 in the Tribal
group, and 36 as citations, and it sets aside 15 phrases that look like a heading stuck to a GNIS name.
Roads (added after review): GNIS holds no roads, and road names follow patterns ("State Highway 70", "County Highway
D", "U.S. Highway 51", "Interstate 94"). The harvest keeps the number or letter with the name, ends the name there,
splits glued ALL-CAPS map labels after a road word ("OLD PRARIE ROAD" | "STATE HIGHWAY 70"), and gives roads their
own label, `road_name`. No road authority is consulted (county and state road data are on the "not consulted" list),
so every road is for a person to check. Comparing a road's base name across type words
("Peace Pipe Lane" against "Peace Pipe Road"), where maps and reports disagree, is not built.

Ampersands and brackets (added after review): "&" is read as "and" so that "Land Information & Mapping Department"
is found whole, and both spellings share one key. A name written with "&" is listed under "Style flags" in the
report, with the count of "&" and "and" forms. Suggestions to Authors (decision 15) does not discourage an
ampersand in running text: it keeps one that is part of a company, publisher, or taxon-author name. So the flag
means "compare with the organization's official spelling, and be consistent", not "error". Citations are left out
of this flag. A run also ends at an opening bracket, so "Lidar (Vilas County ...)" and "Haskell Lake (Attig, 1985)"
no longer run together.

Known limits: ALL-CAPS figure labels are often glued into one long run. Road words split most of them, and the
close-spelling comparison then finds "OLD PRARIE ROAD" against "Old Prairie Road". A comparison by sliding window,
not by whole phrase, was not built. Figure legends put entries on adjacent lines, so names can join; runs now end
after "Package" ("LAK Package" and "Tower Creek"), and other legend joins are not caught. Roughly 200 phrases
remain unclassified (headings, people, methods, products).

## 15. Style source: Suggestions to Authors, 8th edition (STA8)

`reference/sta8.pdf` is Suggestions to Authors of the Reports of the U.S. Geological Survey, 8th edition (Donlin and
others, 2020, 279 p.). Page numbers below are the printed numbers (PDF page minus 22). In this copy the printed
pages 89 and 90 (the end of chapter 6) carry an "UNDER REVIEW" mark. Rules found only there are marked with a
dagger and should be confirmed against the current edition before a finding is called an error.

STA8 is read by people. No code queries it. Chapter 6 (geographic names) bears directly on a names review:

| Rule | STA8 page | Status in the tools |
|---|---|---|
| USGS must use officially approved geographic names. Authors verify both that a name is approved and that it names the right feature. | 83 | The posture of the tools: check GNIS, leave "which feature" to a person |
| The BGN databases are authoritative for spelling and capitalization, ahead of the GPO Style Manual. | 83 | GNIS spelling check |
| All words of a name are capitalized except articles and prepositions inside it (Fond du Lac, Lake of the Ozarks). Plural forms are capitalized (Potomac and James Rivers, Great Lakes). | 87 | GNIS spelling check. Compound names are step 3 |
| A name that is not officially recognized by the BGN is informal and is not capitalized (Hathaway canyon is informal; Hathaway Creek canyon is acceptable). | 88 | Built (step 5, `informal_names.py`). The harvest's `geographic_not_in_gnis` list is the input. Names ending in a facility word (lodge, airport, field, city) and names with an ALL-CAPS word are skipped. The "Hathaway Creek canyon" pattern is not checked |
| Numbers in names are spelled out (Fourmile Run). | 88 | Not built |
| Some names exist in hyphenated and unhyphenated forms. Use the BGN form. | 88-89 | GNIS spelling check |
| No possessive apostrophe in a geographic name (Sallys Bend; Martha's Vineyard is the exception). † | 89 | Built. The GNIS check retries without the apostrophe and says what GNIS holds (`APOSTROPHE_RULE_NOTE`) |
| No periods in a geographic name, and "Saint" is spelled out (Saint Augustine, not St. Augustine). Mount St. Helens is the one exception. † | 89 | Built through the GNIS spelling check ("St. Louis" becomes "Saint Louis"). Mount St. Helens is handled as the one exception (`STYLE_EXCEPTION_NAMES`) |
| The BGN gives one official name. Other forms are variant or informal. A variant or informal name may follow the official name in parentheses. An official name may not be put in parentheses. † | 89 | Renames and variants are flagged. The parentheses rule is not checked |
| After a capitalized place name, a State is spelled out at first use in each stand-alone part of a publication, then the customary abbreviation is used (Mobile Bay, Ala.), not the two-letter postal code. | 86 | Not built |
| Geographic-geologic names are capitalized (San Andreas Fault, Teapot Dome). Terms of indefinite extent are not. † | 89-90 | Not built |
| A statement of cooperation goes on the cover and title page. | 1 | Not built (extended tier) |
| An abbreviation of an agency or organization name must be used consistently once introduced. | 196 | Not built (extended tier). The harvest's organization list is the input |
| An ampersand is retained when it is part of a company, publisher, or taxon-author name. No rule against it in running text was found. | 107, 204, 225, 235 | Style flag with a neutral note |

Built so far: the apostrophe retry and the Mount St. Helens exception. Cheap, high-value checks to build next from
this table: the informal-name rule (it uses the harvest as is), State abbreviations after place names, and
organization abbreviation consistency.

## 16. Form comparison (harvest step 4) uses rapidfuzz

The harvest compares the written forms of names in `form_comparison.py`. The aim is a simple check that catches most
odd items, not all of them.

- **Library.** `rapidfuzz` (Levenshtein distance) is the one added runtime dependency. Rejected: named-entity
  recognition packages (spaCy, Stanza, Flair, NLTK). They need large model downloads, are trained on prose rather than
  figure labels and ALL-CAPS text, and cannot tell us a name is missing from GNIS.
- **Similar spellings.** Two names within two edits, compared without case, so ALL-CAPS labels are compared by
  spelling only. An inner single-letter initial is dropped first ("Noble F. Lee" against "Noble Lee").
- **Left out on purpose.** A pair where both names are in GNIS (both are real). Names that differ only in a short
  designator or number word ("County Highway D" and "E", "Lake One" and "Two"). Plural list forms ("Lake" and "Lakes").
  Line-break hyphens. Place names with a leading figure panel letter ("G. Tower Creek"). Not built: Lane versus Road.
- **Unusual capitals.** A known name whose key matches but whose written form was never harvested ("Haskell lake").
  Not flagged: ALL-CAPS text, all-lowercase text, text that starts in lowercase, and names that were only ever
  harvested in ALL-CAPS.
- **Known noise.** Headings in sentence case ("Synoptic flow survey"), and legend or panel labels that pair up
  ("A. Layers", "Kh B. Layers"). A person skims the two short report sections.
- **Initials.** A single capital letter and a period ("F.") no longer ends a name, so "Noble F. Lee Memorial Field"
  stays one phrase.
- **Legend joins.** A run now ends after "Package", because legends put entries on adjacent lines ("LAK Package" then
  "Tower Creek represented with"). Other joined legend entries are not caught.

## 17. Journal articles are an intended input, but copies are never stored in the repository

Most biologists publish in journals, so the tools are meant to run on journal articles as well as USGS reports.
A journal article is copyrighted by its publisher, so a copy of one cannot go in the public repository. The plan
is that a user downloads their own copy (a DOI or citation is enough to find it), runs the tool on it, and can
compare the result with expected output kept in the repository.

* **Input.** The tools must work on a PDF that sits only on the user's computer, and must not copy it anywhere.
  The writers already refuse to write beside the source file unless told to.
* **Stored in the repository:** the citation and DOI, the command that was run, and the tool's output (names found,
  rows, counts). Names are facts, not the publisher's text. Output that quotes the article (the harvest's `example`
  column holds about 120 characters of context per phrase) should be shortened or left out for journal articles, so
  that no more than a few short quotations remain. Check this before storing journal output. Not decided: whether
  a switch should turn the context column off.
* **Not stored:** the article PDF, its text, or its figures.
* **Tests** use hand-built text and hand-built documents. A test must not depend on a journal PDF, because a
  contributor may not have one. A test that compares against stored journal output must skip itself cleanly when
  the PDF is absent.
* **USGS reports** remain the examples and the walkthrough, because they are in the public domain apart from
  marked third-party material.
* **Layout.** A journal article differs from a USGS report (two columns, running heads, a different
  reference-list style, no cover pages to skip). `document_reader` was built around USGS reports, so expect to
  adjust it. This is untested, so try a journal PDF early.


## 18. No configuration file for now: run every check, with network checks opt-in

**Decision.** There is no TOML or YAML file that switches checks on and off. Every check runs and the report has one
section per check, so a reviewer skips what they do not need. Checks that use a network service (the planned ITIS
and NWIS/NHD checks) are opt-in command-line flags, off by default, so a run that does not pass the flag never
touches the network. Settings that a run depends on (data-load dates, versions) are to be written in the report
header. Word lists, starting with the flagged-term list, may later move to plain files that a non-programmer can own.

**Why.** An unwanted section costs a reviewer little. The thresholds and word lists are still changing as each
example report teaches something, so a file would freeze guesses. Options multiply the combinations to test.

**Rejected.** A rules file that expresses the logic of a check (it grows into a small language that is hard to test),
and per-user profiles (revisit if other reviewers ask for different behavior).

## 19. Informal names (step 5) and heading detection

**Decision.** STA8 p. 88 (an unofficial name is informal and not capitalized) is applied to place names in the
harvest that GNIS lacks, as candidates only. Names of businesses, facilities, and municipalities (last word lodge,
airport, field, city, and similar) and names that contain an ALL-CAPS word (model labels such as "LAK Lake") are
left out, because they are proper names that the Board on Geographic Names does not govern. Each row shows the
example text and, when one exists, a close GNIS spelling (rapidfuzz, within two edits).

The reader now notes the font of each text block. A short block in a different font size or name than the body
text, not ending like a sentence, is a heading. `ScopedDocument.page_text(mark_headings=True)` adds a period after
each heading line, and only the harvest uses it. This keeps a heading ("Lake Levels") from joining the first word
of the paragraph below it ("Lake water level ..."). The GNIS and Geolex scans keep the unmarked text.

**Rejected.** A rule that skips names whose first and last words match (too narrow). Putting the period into the
stored lines (it would change every other check). A "Hathaway Creek canyon" check (needs the word after the name).

**Known gaps.** A geologic term that looks like a place ("Wisconsin Valley lobe") still appears as a candidate. The
facility word list is incomplete by nature. Documents whose headings use the body font and size are not detected.

## 20. Over-identify: hide nothing the reviewer might need

**Decision.** When a rule would remove or hide a phrase to cut noise (headings, list letters such as "A. Layers",
people, model names), the tools keep the phrase in the report. A reviewer filters. Any rule that does suppress
something must say how many items it set aside.

**Why.** A missed item is worse than a noisy row. Some noise looks the same as a real finding: "K. Hansen" has the
same pattern as the list letter "H. Timing", and the form comparison found a real name mismatch ("K. Hansen" against
"K. Hanson") only because the initials were kept.

**The phrase-labels CSV.** Its `label` and `suggested_label` columns start empty and the program never fills them in.
`suggested_label` has a value only when someone asks an assistant to read the CSV and the document. The labels are
recorded and are not applied to the report (decision 14, item 6).

**Not done, on purpose.** Dropping whole-heading phrases, list letters, rotated map labels, and people. Optional
follow-ups that add findings and hide nothing: rejoin a line-end hyphen before a capital ("Streamflow- Routing"), and
find lake names written without "Lake" in a comma list ("lakes, including Buckskin, Crawling Stone, Broken Bow").

## 21. Harvest findings go into Table 1 of the worksheet, on by default

**Decision.** `draft_review` runs the name harvest and adds four kinds of finding to Table 1, each marked
"NOT VERIFIED": possible informal names, names with a close spelling elsewhere in the document, names written with
unusual capitals, and names implied by lists that GNIS lacks or spells differently (`harvest_rows.py`). They use the
existing categories and columns, and the Source column names the check ("Name harvest: ..."). `--no-harvest` turns
them off, and `--harvest-output FILE` writes the full Markdown report in the same run.

**Rules.** A harvest row is left out if its name already has a row from GNIS, Geolex, or another harvest finding.
Two findings about one name are merged into one row. For a close-spelling pair, the name that is not in GNIS is
listed, or the less common one if neither or both are in GNIS. A long list of official names is cut to three.

**Why.** Table 1 is where authors are asked to act, and these findings ask for the same action. One table means one
pass through the document. The findings are few (about 17 rows on the Haskell Lake report, which has 27 in all), and
they are the most useful part of the harvest for colleagues who read only the Word file.

**Rejected.** A third table (a second pass through the document). Putting roads, facilities, organizations, and
unclassified phrases in the worksheet (hundreds of rows, little signal). Leaving the harvest off by default
(colleagues would not see it).

**Known noise.** Close spellings between list letters and model terms ("Kh B. Layers", "Lake Package" against "LAK
Package"), and state names two edits apart ("South Dakota" against "North Dakota"). Accepted under decision 20.
The two example worksheets in `examples/` were made before this change and do not have these rows.


## 22. Style check from STA8: aquifer and informal-event names, and spelled-out "Mt." and "Ft."

**Decision.** `nomenclature_style.py` checks harvested phrases against three rules that STA8 states, and adds each hit
to the harvest report and to Table 1 as a NOT VERIFIED candidate with the STA8 page in the Source column:

1. Aquifer names are informal, so "Aquifer" and "Aquifer System" at the end of a name are lowercase ("Mahomet
   aquifer"), except for the place name in front (p. 69; p. 70 for the formal versus informal rule).
2. Names of informal geologic events and of the Quaternary climate classification are lowercase: glaciation,
   interglaciation, glacial episode, orogeny, terrane ("Wisconsin glaciation", p. 69).
3. A geographic name has no periods, so "Mt." and "Ft." are spelled out (p. 89, marked under review in our copy).

**Why.** A review of a hydrogeology report (an Illinois river-basin model report) showed that the reviewers made these
fixes by hand. The rules are in STA8, which the repository already holds, so each hit can cite a page. Each is a
small word-list rule in the spirit of decision 20: over-identify and let a person decide.

**Rejected.** Citing the North American Stratigraphic Code (a published journal article, not stored here), and
rules for "aquitard", "Pre-Cambrian", and "Precambrian", which STA8 does not state (they can go in a future word-list
file with a source). Short unit names in tables ("Wadsworth" with no rank word) need a pass against Geolex and are not
built. Aquifer-name consistency and rank (zone, aquifer, aquifer system) is not built.

**Check against the Illinois review (general lessons only).** The tool's Geolex scan matched the form fixes for
Platteville, St. Peter, Maquoketa, Ironton, and a unit that is not in Geolex. It missed short unit names in tables,
the terminology fixes, informal capitalization of terms such as "fault zone", and all aquifer-naming comments. About a
third of that review's comments were editorial (order, figures, added detail). The tool also flags non-geologic phrases
that end in a rank word ("Hydrologic Soil Group"), which is known noise.


## 23. Style sources: STA8 first, STA7 only where STA8 is silent

**Decision.** `reference/` holds two editions of Suggestions to Authors. STA8 (8th edition, 2020) is the source for
a rule. If STA8 says nothing on a subject, STA7 (7th edition) may be used. A rule taken from STA7 says so in its
Source text ("STA7 p. nn") and names STA8's silence in the decision or code that adds it. If STA8 and STA7 disagree,
STA8 is followed.

**Why.** The policy asks for conformance with the most recent edition, and STA8 is the most recent in the
repository. STA7 is longer in some places (it has a full section on naming aquifers and a section on Precambrian
terms, where STA8 has a short aquifer paragraph and no Precambrian guidance), and some reviewers still cite it. Using
it only for gaps keeps the current rules first and still sources the older ones.

**Not done yet.** Rules for "aquitard" (use "confining unit") and "Precambrian" (Archean and Proterozoic) would come
from STA7, because STA8 does not state them. They are not built.

**Page numbers.** STA8: printed page = PDF page minus 22. STA7 page offsets are not recorded here.