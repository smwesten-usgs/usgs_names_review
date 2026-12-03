# Expectations for code generation

* prefer simple and explicit to clever and compact, always
* prefer python written using the PEP-8 style guide when possible, and unless contradicted by other preferences in this document
* prefer longer, more expressive variable names to short, possibly confusing names
* need to generate complete documentation using Google-style docstrings for all significant functions and classes
* use Python's pathlib to other pathing solutions in Python
* use typing hints always
* generate clear tests for all significant functions
* prefer working in small, easily (human) digestible steps to complicated multistep approaches
* prefer long, expressive CONSTANTS to magic numbers (example: use PI = 3.141592654 rather than just plopping pi in as a number)
* prefer Python fstrings to enable more concise and readable string formatting
* keep the repository self-contained: do not point at files elsewhere on a local drive. If reference material is needed, copy it into the repo (when licensing allows).
* keep personal details (names, e-mail addresses, local paths) out of code, comments, and documents. Make such settings configurable through environment variables.

# Expectations for CLI interactions

* use the existing mamba environment `usgs_names_review` for all Python execution. It is created as described in the README.
* run Python through mamba by environment name:

  mamba run -n usgs_names_review python <script.py>
  mamba run -n usgs_names_review python -m pytest -q
  mamba run -n usgs_names_review python -m usgs_names_review.draft_review --help

  (The environment lives under mamba's default environments folder, so `-n` works. If it is ever moved
  elsewhere, use `-p <full path to the environment>` instead.)
* do NOT use the `py313` environment or any other environment for this project. Install only into `usgs_names_review`, so that what the project depends on stays known and minimal.
* do not attempt to load (e.g. 'pip install') packages into the base python environment
* project dependencies belong in `pyproject.toml` (runtime dependencies, plus the `test` and `dev` extras). Install with `pip install -e ".[test,dev]"` inside the environment. In PowerShell, quote the extras.
* before calling work done, run (inside the environment): `python -m ruff format`, `python -m ruff check`, and `python -m pytest -q`
* remember that we are on Windows using Powershell; do not expect Linux commands to work
* because we are on Windows, escaping of quotes, concatenations, and line continuations: && is likely to fail
* PLEASE write a short Python script instead of working directly with Powershell or DOS CLI. Failure to do this will almost always end with:
  "PowerShell doesn't accept &&. Per the project's own guidance (prefer a short Python script over fragile shell chaining
  on Windows), let me write a tiny temp verification script and run it."
* PowerShell gotchas: `>` redirection writes UTF-16; `Set-Content -Encoding utf8` adds a BOM; heredocs do not work; `python -` waits for stdin and hangs the shell; .NET file calls resolve relative paths from a different folder than the shell's current folder (use absolute paths). Set `PYTHONIOENCODING=utf-8` when printing special characters.
* for reading PDFs, use PyMuPDF with `import pymupdf` (the older `import fitz` name is deprecated). Prefer it over pypdf, which can silently corrupt some digits into control characters. pandoc CANNOT read PDF input (it only produces PDF).
* periodically, please prompt the user to see whether it is time to write to a memory file (breadcrumbs). Breadcrumbs go in `design/` and should record decisions of significance, not an exhaustive blow-by-blow account.
* record only significant design decisions in `design/design_decisions.md`: the decision, the reason, and what was rejected.
* do not commit, push, or change git configuration unless the user asks.
* never call the legacy NWIS web services (they are retired or being retired). If USGS water data are needed, use only the current USGS Water Data APIs, and ask the user first.
