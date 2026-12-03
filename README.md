# usgs_names_review

[Work in progress] Python tools and LLM steering documents to help conduct a USGS names review.

Nothing these tools produce is "verified". They produce candidate names and flags with provenance,
and a person confirms every name.

## Install (development)

The package needs Python 3.13 or newer. Its only third-party dependencies are `pymupdf` and
`python-docx` (plus `pytest` for the tests), so a small dedicated environment is enough.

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

## Geolex requests

The Geolex download identifies itself as `usgs_names_review (research use)`. To let the server's
operators reach you, set `USGS_NAMES_REVIEW_CONTACT` (for example to an e-mail address) before
downloading. It is added to the User-Agent text and is never stored in the code.

## Layout

- `src/usgs_names_review/`: the modules (PDF reader, GNIS and Geolex checks, figure pages, Word writer)
- `tests/`: pytest tests
- `examples/`: two published reports with the review worksheets the tools produce from them
- `design/`: design decisions, the coding and environment expectations, and a current-state note
- `steering/names_review_procedure.md`: draft procedure for an assistant or a person
