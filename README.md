# usgs_names_review

[Work in progress] Python tools and LLM steering documents to help conduct a USGS names review.

Nothing these tools produce is "verified". They produce candidate names and flags with provenance,
and a person confirms every name. The code here is partially based on earlier work of my colleague A.L.

This code shows that an approach like this can be useful in reducing the amount of work involved in a names review. However, it also demonstrates that there is really only so much that can be scripted... 

## Install (development)

The package needs Python 3.13 or newer. Its only third-party dependencies are `pymupdf`,
`python-docx` and `rapidfuzz` (plus `pytest` for the tests), so a small dedicated environment is enough.

Create the environment with mamba and install the package in editable mode:

```
mamba create -n usgs_names_review python=3.13 pip
mamba run -n usgs_names_review python -m pip install -e .[test]
mamba run -n usgs_names_review python -m pytest
```

Or activate it first:

```
mamba activate usgs_names_review
python -m pip install -e .[test]
python -m pytest
```

If the environment lives outside mamba's default environments folder, create and use it by prefix
instead of by name:

```
mamba create -p C:\path\to\envs\usgs_names_review python=3.13 pip
mamba run -p C:\path\to\envs\usgs_names_review python -m pip install -e .[test]
```

Without mamba, a plain virtual environment works too:

```
python -m venv .venv
.venv\Scripts\python.exe -m pip install -e .[test]
```

## Data

GNIS state files and the Geolex unit cache are downloaded on first use. They are stored in the folder
named by the environment variable `USGS_NAMES_REVIEW_DATA`, or `~/.usgs_names_review/data` if it is
not set.

## Make a first draft

```
python -m usgs_names_review.draft_review report.pdf WI --counties Vilas,Oneida --skip-pages 1,2,3 ^
    --title "Report title" --output report_names_review_worksheet.docx
```

Give one state or several (`IA,IL,WI`). With a county list (a small study area), a name that several GNIS
features share goes to Table 1 for a person to resolve. With no county list (a large study area), a
correctly spelled shared name goes to Table 2 with a note saying how many features share it.

Every publication has a few small uncaught slips (misspelled names, inconsistent capitalization,
outdated official names). These tools aim to find some of them early, so a reviewer's time goes to the
judgment calls. The output is a draft Word document in the two-table FSP layout. It covers GNIS names,
geologic names checked against Geolex, and a screen for flagged terms. It does not cover names inside
raster figures, names that are not in GNIS, or Tribal and biologic names.

By default the draft also runs the name harvest (next section) and adds its main findings to Table 1, each marked
NOT VERIFIED: possible informal names, close spellings, unusual capitals, and names implied by lists. Roads,
facilities, organizations, and other names that no database holds are not rows. Add `--harvest-output FILE` to
write the full harvest report in the same run, or `--no-harvest` to leave the harvest rows out.

## Find names that are not in GNIS

`draft_review` only sees names that GNIS or Geolex hold. The name harvest looks for the rest (roads, airports,
local creeks, organizations), checks names implied by lists such as "Booth and Buckskin Lakes", and compares
the report with itself (close spellings, odd capitals):

```
python -m usgs_names_review.name_harvest report.pdf WI --counties Vilas,Oneida --skip-pages 1,2,3 ^
    --markdown-output report_name_harvest.md
```

The result is a Markdown file. Read the sections on spelling variants, unusual capitals, implied names, and
place names that GNIS lacks first, and the possible informal names (capitalized names that GNIS lacks; see
Suggestions to Authors, p. 88). It is a screen, so it will miss some names and report some that are fine. The
tools prefer to over-identify: nothing is hidden because it looks unlikely to matter.

Capitalized phrases that no rule could sort (headings, people, models, odd place names) stay in the report as
`unclassified`. To work through them in a spreadsheet, add `--labels-csv`:

```
python -m usgs_names_review.name_harvest report.pdf WI --markdown-output report_name_harvest.md --labels-csv
```

This writes `report_unclassified_phrase_labels.csv` next to the Markdown file. Each row is a phrase with its
count, pages, and an example. The `label` column is for you, and the `suggested_label` column is for an assistant.
Both start empty, and the program never fills them in. Filling in `label` has no effect on the Markdown report or
the Word worksheet: nothing reads the labels except a check that each one is in the allowed set. Label phrases only
if you want a record of your decisions, or want to hand the file to an assistant. If you ask an assistant (an LLM, for example) to help, give it the CSV and the PDF
and ask it to fill `suggested_label` from the allowed labels listed in `phrase_labels.py`. A file that already
exists is never overwritten: a rerun keeps your rows and adds new phrases at the end.

## Run the walkthrough

After the environment exists and the package is installed (the steps under "Install"), run the annotated
walkthrough from the repository root:

```
python examples/walkthrough_haskell_lake.py
```

It reviews the Haskell Lake report in `examples/haskell_lake/` from start to finish: first the Word worksheet
for names that GNIS and Geolex know, then the harvest of names they do not. Read the script top to bottom,
because each step is explained in comments. It writes two files to a scratch folder, `walkthrough_output/`,
in the folder you ran it from:

* `sir20205024_names_review_worksheet.docx`: start with Table 1.
* `sir20205024_name_harvest.md`: start with the sections named above.

The first run downloads the Wisconsin GNIS file and the Geolex unit list, which takes a few minutes. To keep
that data in a specific place, set `USGS_NAMES_REVIEW_DATA` first (see "Data"). Results can differ slightly
from the files in `examples/`, because GNIS is refreshed every other month.

## Geolex requests

The Geolex download identifies itself as `usgs_names_review (research use)`. To let the server's
operators reach you, set `USGS_NAMES_REVIEW_CONTACT` (for example to an e-mail address) before
downloading. It is added to the User-Agent text and is never stored in the code.

## Layout

- `src/usgs_names_review/`: the modules (PDF reader, GNIS and Geolex checks, the name harvest and its checks,
  figure pages, Word writer)
- `tests/`: pytest tests
- `examples/`: two published reports with the review worksheets the tools produce from them, and the
  annotated walkthrough script
- `design/`: design decisions, the coding and environment expectations, and a current-state note
- `reference/`: *Suggestions to Authors*, 8th edition (the style source for the rules the tools check) and the 7th
  edition (used only where the 8th is silent)
- `steering/names_review_procedure.md`: draft procedure for an assistant or a person
