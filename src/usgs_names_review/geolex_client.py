"""Check geologic unit names against the USGS Geolex lexicon, using a local copy.

Geolex (https://ngmdb.usgs.gov/Geolex/) has a JSON API that the NGMDB's own Geologic Names Check
script uses: ``https://ngmdb.usgs.gov/connect/apiv1/geolex/units/``. Unfiltered it returns every unit
(about 16,700), 100 per page. This module downloads that list once into a cache file, then answers
questions from the cache, so a review needs no network and is repeatable.

Each unit has a name ("Copper Falls"), an age, and usages: the full names used for it ("Copper Falls
Formation") with the states that use each one. That is what a names review needs: usage differs by state.

What the check can and cannot say:

* It says whether the written name matches a recorded usage for the study-area state, differs from
  it (and what the recorded usages are), has no recorded usage in that state, or is not in Geolex
  (with close spellings, which catches typos such as "Cooper Falls").
* "Not recorded for this state" reflects Geolex coverage. A person judges whether it is an error.
* Nothing here is "verified". Every result is a candidate with a provenance stamp.

The API is not advertised on the Geolex pages. The download is slow on purpose (a pause between pages).

Command line::

    python -m usgs_names_review.geolex_client --state MN "Oneota Formation" "Wonewoc Formation" "Cooper Falls Formation"
    python -m usgs_names_review.geolex_client --refresh      # download the full list again
"""

from __future__ import annotations

import argparse
import dataclasses
import datetime
import difflib
import json
import os
import pathlib
import re
import time
import urllib.request
from collections.abc import Callable, Sequence

from usgs_names_review import data_locations

# --- Constants -------------------------------------------------------------------------

API_URL: str = "https://ngmdb.usgs.gov/connect/apiv1/geolex/units/"
USER_AGENT_BASE: str = "usgs_names_review (research use)"
CONTACT_ENVIRONMENT_VARIABLE: str = "USGS_NAMES_REVIEW_CONTACT"
REQUEST_TIMEOUT_SECONDS: int = 60
REQUEST_DELAY_SECONDS: float = 0.4  # pause between pages, to be polite to the server
MAXIMUM_ATTEMPTS: int = 4
RETRY_BACKOFF_SECONDS: float = 2.0
PROGRESS_EVERY_PAGES: int = 20
DEFAULT_CACHE_PATH: pathlib.Path = data_locations.DATA_ROOT / "geolex" / "geolex_units.json"
CLOSE_MATCH_CUTOFF: float = 0.88
MAXIMUM_CLOSE_MATCHES: int = 3

# Words that end a formal unit name. Compared case-insensitively.
RANK_WORDS: frozenset[str] = frozenset(
    {
        "formation",
        "member",
        "group",
        "supergroup",
        "sandstone",
        "limestone",
        "dolomite",
        "shale",
        "siltstone",
        "conglomerate",
        "quartzite",
        "marl",
        "suite",
        "complex",
    }
)
ABBREVIATION_EXPANSIONS: dict[str, str] = {"saint": "st", "mt": "mount", "ft": "fort"}
PARENT_SUFFIX_PATTERN: re.Pattern[str] = re.compile(
    r" of (?:the )?[A-Z][\w.' -]*? (?:Group|Supergroup|Formation|Member|Suite|Complex)$"
)

STATUS_USAGE_OK: str = "usage_ok"
STATUS_CASE_DIFFERS: str = "case_differs"
STATUS_USAGE_DIFFERS: str = "usage_differs_for_state"
STATUS_NO_USAGE_FOR_STATE: str = "no_usage_for_state"
STATUS_SHORT_FORM: str = "short_form"
STATUS_UNIT_UNKNOWN: str = "unit_unknown"

CANDIDATE_MARKER: str = "CANDIDATE (human verification required)"


# --- Data structures -------------------------------------------------------------------------


@dataclasses.dataclass(frozen=True)
class GeolexUsage:
    """One recorded usage of a unit.

    Attributes:
        usage: The full usage text, for example "Oneota Dolomite of Prairie du Chien Group".
        states: Postal codes of the states that use it.
    """

    usage: str
    states: tuple[str, ...]


@dataclasses.dataclass(frozen=True)
class GeolexUnit:
    """A Geolex unit.

    Attributes:
        unit_id: Geolex id (the number in the unit page URL).
        name: Unit name without a rank, for example "Oneota".
        ages: Age descriptions.
        usages: Recorded usages.
        url: The unit page.
    """

    unit_id: int
    name: str
    ages: tuple[str, ...]
    usages: tuple[GeolexUsage, ...]
    url: str


@dataclasses.dataclass
class GeolexCheck:
    """The outcome of checking one written geologic name.

    Attributes:
        query_name: The name as written.
        state: State code the usage was checked for.
        status: One of the ``STATUS_*`` constants.
        units: Geolex units whose name matches (usually one; some names belong to several units).
        state_usages: Recorded usage texts for the state.
        other_states: States with recorded usage of the unit other than ``state``.
        closest_names: Close unit names when the unit is unknown (possible typos).
        notes: Plain-language notes for the reviewer.
        provenance: Provenance stamp.
    """

    query_name: str
    state: str
    status: str
    units: list[GeolexUnit]
    state_usages: list[str]
    other_states: list[str]
    closest_names: list[str]
    notes: list[str]
    provenance: str


# --- Name handling (pure functions) --------------------------------------------------------------


def normalize_unit_key(text: str) -> str:
    """Normalize a unit name for comparison.

    Lowercases, drops periods, collapses spaces, and treats Saint/St, Mt/Mount, and Ft/Fort alike.

    Args:
        text: A unit name without a rank, as written or as stored.

    Returns:
        A comparison key.
    """
    words = re.sub(r"\s+", " ", text.lower().replace(".", "")).strip().split(" ")
    return " ".join(ABBREVIATION_EXPANSIONS.get(word, word) for word in words)


def split_rank(written_name: str) -> tuple[str, str | None]:
    """Split a written name into the unit name and its rank word.

    Args:
        written_name: For example "Oneota Formation" or "Jordan sandstone" or "Oneota".

    Returns:
        ``(unit_part, rank_word)``; the rank is None when the name has no rank word.
    """
    words = written_name.split()
    if len(words) >= 2 and words[-1].lower().rstrip(".") in RANK_WORDS:
        return " ".join(words[:-1]), words[-1]
    return " ".join(words), None


def usage_core(usage_text: str) -> str:
    """Remove a trailing "of <Parent Group>" from a usage text.

    Args:
        usage_text: For example "Oneota Dolomite of Prairie du Chien Group".

    Returns:
        "Oneota Dolomite" (or the text unchanged if no parent unit is named).
    """
    return PARENT_SUFFIX_PATTERN.sub("", usage_text).strip()


# --- Download and cache -------------------------------------------------------------------------------


def build_user_agent() -> str:
    """Build the User-Agent text sent with each Geolex API request.

    The server's operators can use a contact address to reach whoever is making requests. The
    address is never stored in the code: set the environment variable ``USGS_NAMES_REVIEW_CONTACT``
    (for example to an e-mail address) to include it.

    Returns:
        ``"usgs_names_review (research use)"``, followed by ``"; contact: <value>"`` when the
        environment variable is set and not blank.
    """
    contact = os.environ.get(CONTACT_ENVIRONMENT_VARIABLE, "").strip()
    if not contact:
        return USER_AGENT_BASE
    return f"{USER_AGENT_BASE}; contact: {contact}"


def _fetch_json(url: str) -> dict:
    """Fetch one API page as JSON."""
    request = urllib.request.Request(url, headers={"User-Agent": build_user_agent()})
    with urllib.request.urlopen(request, timeout=REQUEST_TIMEOUT_SECONDS) as response:
        return json.loads(response.read().decode("utf-8"))


def _fetch_with_retries(
    url: str,
    fetch_json: Callable[[str], dict],
    sleep: Callable[[float], None],
) -> dict:
    """Fetch a page, retrying with a growing pause after an error."""
    for attempt in range(1, MAXIMUM_ATTEMPTS + 1):
        try:
            return fetch_json(url)
        except Exception:  # noqa: BLE001 (network errors vary; the last one is re-raised)
            if attempt == MAXIMUM_ATTEMPTS:
                raise
            sleep(RETRY_BACKOFF_SECONDS * attempt)
    raise RuntimeError("unreachable")


def download_all_units(
    cache_path: pathlib.Path = DEFAULT_CACHE_PATH,
    fetch_json: Callable[[str], dict] = _fetch_json,
    sleep: Callable[[float], None] = time.sleep,
    delay_seconds: float = REQUEST_DELAY_SECONDS,
    progress: Callable[[str], None] = print,
) -> int:
    """Download every Geolex unit and save it to a cache file.

    Args:
        cache_path: Where to write the JSON cache.
        fetch_json: Function that returns the JSON for a URL (replaceable for tests).
        sleep: Pause function (replaceable for tests).
        delay_seconds: Pause between pages.
        progress: Function that receives progress messages.

    Returns:
        The number of units saved.

    Raises:
        ValueError: If the number of units received differs from the count the API reports.
    """
    units: list[dict] = []
    url: str | None = API_URL
    expected_count: int | None = None
    page_number = 0
    while url:
        payload = _fetch_with_retries(url, fetch_json, sleep)
        expected_count = payload.get("count", expected_count)
        units.extend(payload.get("results", []))
        url = payload.get("next")
        page_number += 1
        if page_number % PROGRESS_EVERY_PAGES == 0:
            progress(f"Geolex: {page_number} pages, {len(units)} units")
        if url:
            sleep(delay_seconds)
    if expected_count is not None and len(units) != expected_count:
        raise ValueError(f"Received {len(units)} units but the API reported {expected_count}")

    cache_path.parent.mkdir(parents=True, exist_ok=True)
    document = {
        "retrieved_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
        "source": API_URL,
        "count": len(units),
        "units": units,
    }
    temporary_path = cache_path.with_suffix(".tmp")
    temporary_path.write_text(json.dumps(document), encoding="utf-8")
    temporary_path.replace(cache_path)
    progress(f"Geolex: saved {len(units)} units to {cache_path}")
    return len(units)


def load_units(cache_path: pathlib.Path = DEFAULT_CACHE_PATH) -> tuple[list[GeolexUnit], str]:
    """Load units from the cache file.

    Args:
        cache_path: The cache written by ``download_all_units``.

    Returns:
        ``(units, retrieved_utc)``.
    """
    document = json.loads(cache_path.read_text(encoding="utf-8"))
    units = [
        GeolexUnit(
            unit_id=int(item["id"]),
            name=item.get("unit_name") or "",
            ages=tuple(item.get("age_description") or ()),
            usages=tuple(
                GeolexUsage(usage["usage"], tuple(usage.get("states") or ())) for usage in item.get("usages") or ()
            ),
            url=item.get("url") or "",
        )
        for item in document["units"]
    ]
    return units, document.get("retrieved_utc", "unknown")


# --- Index and check ----------------------------------------------------------------------------------------


class GeolexIndex:
    """In-memory index of Geolex units for name checks."""

    def __init__(self, units: Sequence[GeolexUnit], retrieved_utc: str, source_name: str) -> None:
        """Build the index.

        Args:
            units: All units.
            retrieved_utc: When the cache was downloaded.
            source_name: Cache file name, for provenance stamps.
        """
        self.retrieved_utc = retrieved_utc
        self.source_name = source_name
        self.unit_count = len(units)
        self._by_key: dict[str, list[GeolexUnit]] = {}
        for unit in units:
            self._by_key.setdefault(normalize_unit_key(unit.name), []).append(unit)
        self._keys = list(self._by_key)

    @classmethod
    def from_cache(cls, cache_path: pathlib.Path = DEFAULT_CACHE_PATH) -> "GeolexIndex":
        """Build an index from the cache file."""
        units, retrieved = load_units(cache_path)
        return cls(units, retrieved, cache_path.name)

    def units_named(self, unit_name: str) -> list[GeolexUnit]:
        """Return the units whose name equals ``unit_name`` (rank word not included)."""
        return list(self._by_key.get(normalize_unit_key(unit_name), []))

    def closest_names(self, unit_name: str) -> list[str]:
        """Return up to three unit names that are spelled almost like ``unit_name``."""
        keys = difflib.get_close_matches(
            normalize_unit_key(unit_name), self._keys, n=MAXIMUM_CLOSE_MATCHES, cutoff=CLOSE_MATCH_CUTOFF
        )
        return [self._by_key[key][0].name for key in keys]

    def check_unit(self, written_name: str, state_code: str) -> GeolexCheck:
        """Check a written geologic name against the usages recorded for a state.

        Args:
            written_name: The name as it appears, for example "Oneota Formation" or "Wonewoc".
            state_code: Postal code of the study-area state, for example "MN".

        Returns:
            A ``GeolexCheck``. A candidate for review, not a verification.
        """
        state = state_code.strip().upper()
        cleaned = re.sub(r"\s+", " ", written_name).strip()
        unit_part, rank = split_rank(cleaned)
        units = self.units_named(unit_part)
        notes: list[str] = []
        provenance = self._provenance(cleaned, state)

        if not units:
            closest = self.closest_names(unit_part)
            notes.append("No unit with this name in Geolex.")
            if closest:
                notes.append(f"Possible spelling of: {', '.join(closest)}.")
            return GeolexCheck(cleaned, state, STATUS_UNIT_UNKNOWN, [], [], [], closest, notes, provenance)

        all_usages = [usage for unit in units for usage in unit.usages]
        state_usages = sorted({usage.usage for usage in all_usages if state in usage.states})
        other_states = sorted({s for usage in all_usages for s in usage.states} - {state})
        if len(units) > 1:
            notes.append(f"{len(units)} Geolex units share this name. A person must decide which one is meant.")

        if rank is None:
            status = STATUS_SHORT_FORM
            notes.append("Written without a rank word (short form).")
        elif not state_usages:
            status = STATUS_NO_USAGE_FOR_STATE
            notes.append(f"Geolex records no usage of this unit in {state}.")
            if other_states:
                notes.append(f"Recorded in: {', '.join(other_states)}.")
        else:
            cores = {usage_core(usage) for usage in state_usages}
            if cleaned in cores:
                status = STATUS_USAGE_OK
            elif cleaned.casefold() in {core.casefold() for core in cores}:
                status = STATUS_CASE_DIFFERS
                notes.append("Matches a recorded usage except for capitalization.")
            else:
                status = STATUS_USAGE_DIFFERS
                notes.append(f"Recorded usages for {state}: {'; '.join(state_usages)}.")
        return GeolexCheck(cleaned, state, status, units, state_usages, other_states, [], notes, provenance)

    def _provenance(self, query_name: str, state: str) -> str:
        """Build the provenance stamp for one check."""
        return (
            f"source=USGS Geolex API cache ({self.unit_count} units); file={self.source_name}; "
            f"downloaded={self.retrieved_utc}; query='{query_name}'; state={state}; "
            f"method=exact unit-name match, usage compared for the state; status={CANDIDATE_MARKER}"
        )


def ensure_geolex_cache(
    cache_path: pathlib.Path = DEFAULT_CACHE_PATH,
    refresh: bool = False,
) -> pathlib.Path:
    """Return the cache path, downloading the full unit list first if needed.

    Args:
        cache_path: Cache file location.
        refresh: Download again even if the cache exists.

    Returns:
        The cache path.
    """
    if refresh or not cache_path.exists():
        download_all_units(cache_path)
    return cache_path


# --- Command line ----------------------------------------------------------------------------------------------


def main() -> None:
    """Check geologic names from the command line (downloads the cache on first use)."""
    parser = argparse.ArgumentParser(description="Check geologic names against Geolex.")
    parser.add_argument("names", nargs="*", help="Names to check, for example 'Oneota Formation'")
    parser.add_argument("--state", default="", help="Study-area state code, for example MN")
    parser.add_argument("--refresh", action="store_true", help="Download the full unit list again")
    parser.add_argument("--cache", type=pathlib.Path, default=DEFAULT_CACHE_PATH)
    arguments = parser.parse_args()

    cache_path = ensure_geolex_cache(arguments.cache, arguments.refresh)
    if not arguments.names:
        return
    if not arguments.state:
        parser.error("--state is required when checking names")
    index = GeolexIndex.from_cache(cache_path)
    for name in arguments.names:
        result = index.check_unit(name, arguments.state)
        print(f"## {name}: {result.status}")
        for unit in result.units:
            print(f"   unit {unit.unit_id} {unit.name} ({'; '.join(unit.ages)}) {unit.url}")
        for note in result.notes:
            print(f"   note: {note}")


if __name__ == "__main__":
    main()
