"""Check names against a state's bulk GNIS GeoPackage (local, no network at lookup time).

This module supports the names-review work. It provides:

* any state (downloaded once from the public National Map S3 bucket),
* variant-to-official lookup, so a renamed feature is reported with its current
  official name and the Board on Geographic Names (BGN) decision date,
* a county filter, and a flag when the same name belongs to several features,
* abbreviation handling ("St." -> "Saint", GNIS style),
* a screen for flagged (potentially derogatory) words.

Nothing here is "verified." Every result is a CANDIDATE with a provenance stamp.
A zero-hit result means "not in GNIS", which is a finding for a human, not an error.

The GeoPackage is a SQLite file, so the standard-library ``sqlite3`` module is
used (no GIS packages needed). Tables used:

* ``DomesticNames``: official names (feature_id, feature_name, feature_class,
  county_name, bgn_date, bgn_authority_desc). ``county_name`` holds only ONE county.
* ``Gaz_InCounties``: every county a feature lies in (about 7 percent of Wisconsin features span
  more than one). County filtering uses this table.
* ``Gaz_Names``: all names including variants. ``feature_name_official`` is a
  code: 1 means official, 2 or more means a variant.

Command line::

    python -m usgs_names_review.gnis_state_checker WI "Haskell Lake" "Squaw Lake" --counties Vilas,Oneida
"""

from __future__ import annotations

import argparse
import dataclasses
import datetime
import hashlib
import pathlib
import re
import shutil
import sqlite3
import urllib.request
import zipfile
from collections.abc import Callable, Mapping, Sequence

from usgs_names_review import data_locations

# --- Constants ---------------------------------------------------------------

BUCKET_BASE_URL: str = "https://prd-tnm.s3.amazonaws.com/"
GPKG_KEY_TEMPLATE: str = "StagedProducts/GeographicNames/FullModel/Gazetteer_{state_code}_GPKG.zip"
GPKG_FILE_TEMPLATE: str = "Gazetteer_{state_code}_GPKG.gpkg"
DEFAULT_DATA_DIRECTORY: pathlib.Path = data_locations.DATA_ROOT / "gnis"
VALID_STATE_CODES: frozenset[str] = frozenset(
    "AL AK AZ AR CA CO CT DE DC FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS MO MT NE NV NH NJ NM "
    "NY NC ND OH OK OR PA RI SC SD TN TX UT VT VA WA WV WI WY PR GU VI AS MP".split()
)

OFFICIAL_NAME_CODE: int = 1
DOWNLOAD_TIMEOUT_SECONDS: int = 60
BYTES_PER_MEGABYTE: int = 1024 * 1024
HASH_PREFIX_LENGTH: int = 12
HASH_CHUNK_BYTES: int = 1024 * 1024

# GNIS spells these words out. Applied to both the query and the indexed names.
ABBREVIATION_EXPANSIONS: dict[str, str] = {"st": "saint", "mt": "mount", "ft": "fort"}

# Starting list only. A names-review owner should maintain this list and cite its source.
FLAGGED_TERMS: tuple[str, ...] = ("squaw",)
# Style rules from Suggestions to Authors, 8th ed. (see design/design_decisions.md, decision 15).
APOSTROPHE_RULE_NOTE: str = (
    "Written with an apostrophe, but GNIS spells this name without one. Suggestions to Authors (8th ed., p. 89, "
    "marked under review in our copy) says possessive apostrophes are not used in geographic names."
)
STYLE_EXCEPTION_NAMES: frozenset[str] = frozenset({"Mount St. Helens"})
STYLE_EXCEPTION_NOTE: str = (
    "Suggestions to Authors (8th ed., p. 89) names Mount St. Helens as the one exception to spelling out Saint."
)
STYLE_RULE_NOTES: frozenset[str] = frozenset({APOSTROPHE_RULE_NOTE})

STATUS_OFFICIAL: str = "official"
STATUS_VARIANT: str = "variant"
STATUS_NOT_IN_GNIS: str = "not_in_gnis"

CANDIDATE_MARKER: str = "CANDIDATE (human verification required)"


# --- Name handling (pure functions) --------------------------------------------


def normalize_basic(raw_name: str) -> str:
    """Lowercase and tidy a name without expanding abbreviations.

    Standardizes curly apostrophes and dashes, drops periods, and collapses whitespace.
    Diacritics are kept because a reviewer cares about them.

    Args:
        raw_name: The name as written.

    Returns:
        The tidied, lowercase name.
    """
    lowered = raw_name.strip().lower()
    apostrophes_standardized = lowered.replace("\u2019", "'").replace("\u2018", "'")
    dashes_standardized = apostrophes_standardized.replace("\u2014", "-").replace("\u2013", "-")
    periods_removed = dashes_standardized.replace(".", "")
    return re.sub(r"\s+", " ", periods_removed).strip()


def expand_abbreviations(basic_name: str) -> str:
    """Expand abbreviated words (St, Mt, Ft) to the GNIS spelling.

    Args:
        basic_name: A name already passed through ``normalize_basic``.

    Returns:
        The name with whole-word abbreviations expanded.
    """
    expanded_words = [ABBREVIATION_EXPANSIONS.get(word, word) for word in basic_name.split(" ")]
    return " ".join(expanded_words)


def normalize_for_match(raw_name: str) -> str:
    """Normalize a name for comparison against GNIS.

    Args:
        raw_name: The name as written or as stored in GNIS.

    Returns:
        A comparison string: tidied, lowercase, abbreviations expanded.
    """
    return expand_abbreviations(normalize_basic(raw_name))


def find_flagged_terms(name: str) -> list[str]:
    """Return any flagged words found in a name.

    Args:
        name: The name to screen.

    Returns:
        The flagged terms present (lowercase), in the order of ``FLAGGED_TERMS``.
    """
    lowered = name.lower()
    return [term for term in FLAGGED_TERMS if term in lowered]


def build_s3_key(state_code: str) -> str:
    """Build the S3 object key for a state's GNIS GeoPackage zip.

    Args:
        state_code: Two-letter postal code (case-insensitive).

    Returns:
        The S3 key.

    Raises:
        ValueError: If the code is not a known state, district, or territory code.
    """
    normalized_code = state_code.strip().upper()
    if normalized_code not in VALID_STATE_CODES:
        raise ValueError(f"Unknown state code: {state_code!r}")
    return GPKG_KEY_TEMPLATE.format(state_code=normalized_code)


# --- Data structures -------------------------------------------------------------


@dataclasses.dataclass(frozen=True)
class GnisNameRecord:
    """One GNIS name (official or variant) with the feature it belongs to.

    Attributes:
        feature_id: GNIS feature id.
        name: The name string as stored.
        is_official: True if this is the feature's official name.
        official_name: The feature's official name (equals ``name`` when official).
        feature_class: GNIS feature class (Lake, Stream, Civil, ...).
        county_name: Primary county name, if recorded.
        counties: Every county the feature lies in (primary county first).
        bgn_date: BGN decision date (YYYY-MM-DD) of the official name, if recorded.
        bgn_authority: Description of the BGN authority, if recorded.
        normalized: ``normalize_for_match(name)``, cached for lookup.
        state_codes: Postal codes of the state files that hold this feature (a river that crosses
            states is one feature listed in several files). Empty when the state is unknown.
    """

    feature_id: int
    name: str
    is_official: bool
    official_name: str
    feature_class: str
    county_name: str
    counties: tuple[str, ...]
    bgn_date: str
    bgn_authority: str
    normalized: str
    state_codes: tuple[str, ...] = ()


@dataclasses.dataclass
class CheckResult:
    """The outcome of checking one name.

    Attributes:
        query_name: The name as queried.
        status: ``official``, ``variant``, or ``not_in_gnis``.
        official_matches: Records where the name is an official GNIS name.
        variant_matches: Records where the name is a variant of another official name.
        counties: Distinct counties of the matched features.
        feature_classes: Distinct feature classes of the matched features.
        needs_location_check: True when more than one feature matches, so a person must
            decide which one the report means.
        flagged_terms: Flagged words found in the query.
        notes: Plain-language notes for the reviewer.
        provenance: Provenance stamp.
    """

    query_name: str
    status: str
    official_matches: list[GnisNameRecord]
    variant_matches: list[GnisNameRecord]
    counties: list[str]
    feature_classes: list[str]
    needs_location_check: bool
    flagged_terms: list[str]
    notes: list[str]
    provenance: str


# --- Loading ---------------------------------------------------------------------


def load_state_records(geopackage_path: pathlib.Path, state_code: str = "") -> list[GnisNameRecord]:
    """Load official and variant names from a state GNIS GeoPackage.

    Variants whose feature has no official record are skipped (they cannot be tied to
    a current name).

    Args:
        geopackage_path: Path to the state's ``.gpkg`` file.
        state_code: Two-letter postal code stored on each record (empty if unknown).

    Returns:
        All official records followed by all variant records.
    """
    record_state_codes = (state_code.strip().upper(),) if state_code.strip() else ()
    read_only_uri = f"{geopackage_path.resolve().as_uri()}?mode=ro"
    connection = sqlite3.connect(read_only_uri, uri=True)
    try:
        official_rows = connection.execute(
            "SELECT feature_id, feature_name, feature_class, county_name, bgn_date, "
            "bgn_authority_desc FROM DomesticNames"
        ).fetchall()
        variant_rows = connection.execute(
            "SELECT g.feature_id, g.feature_name, d.feature_name, d.feature_class, "
            "d.county_name, d.bgn_date, d.bgn_authority_desc "
            "FROM Gaz_Names AS g JOIN DomesticNames AS d ON d.feature_id = g.feature_id "
            "WHERE g.feature_name_official != ?",
            (OFFICIAL_NAME_CODE,),
        ).fetchall()
        county_rows = connection.execute(
            "SELECT feature_id, county_name FROM Gaz_InCounties ORDER BY feature_id, county_sequence"
        ).fetchall()
    finally:
        connection.close()

    counties_by_feature_id: dict[int, list[str]] = {}
    for feature_id, county_name in county_rows:
        if county_name:
            counties_by_feature_id.setdefault(int(feature_id), []).append(county_name)

    def counties_for(feature_id: int, primary_county: str | None) -> tuple[str, ...]:
        """All counties of a feature; falls back to the primary county."""
        listed = counties_by_feature_id.get(int(feature_id))
        if listed:
            return tuple(listed)
        return (primary_county,) if primary_county else ()

    records: list[GnisNameRecord] = []
    for feature_id, name, feature_class, county_name, bgn_date, bgn_authority in official_rows:
        records.append(
            GnisNameRecord(
                feature_id=int(feature_id),
                name=name or "",
                is_official=True,
                official_name=name or "",
                feature_class=feature_class or "",
                county_name=county_name or "",
                counties=counties_for(feature_id, county_name),
                bgn_date=_date_only(bgn_date),
                bgn_authority=bgn_authority or "",
                normalized=normalize_for_match(name or ""),
                state_codes=record_state_codes,
            )
        )
    for feature_id, name, official_name, feature_class, county_name, bgn_date, bgn_authority in variant_rows:
        records.append(
            GnisNameRecord(
                feature_id=int(feature_id),
                name=name or "",
                is_official=False,
                official_name=official_name or "",
                feature_class=feature_class or "",
                county_name=county_name or "",
                counties=counties_for(feature_id, county_name),
                bgn_date=_date_only(bgn_date),
                bgn_authority=bgn_authority or "",
                normalized=normalize_for_match(name or ""),
                state_codes=record_state_codes,
            )
        )
    return records


def _date_only(raw_timestamp: str | None) -> str:
    """Return the date part of an ISO timestamp, or an empty string."""
    if not raw_timestamp:
        return ""
    return str(raw_timestamp)[:10]


def merge_records_across_states(record_lists: Sequence[Sequence[GnisNameRecord]]) -> list[GnisNameRecord]:
    """Combine records from several state files, counting a shared feature once.

    A feature that lies in several states (a river, a boundary lake) is stored in each state's
    file with the same feature id. This keeps one record per feature id, name, and official flag,
    and gathers the state codes of every file that held it.

    Args:
        record_lists: One list of records per state file.

    Returns:
        The merged records, in first-seen order.
    """
    merged_by_key: dict[tuple[int, str, bool], GnisNameRecord] = {}
    for records in record_lists:
        for record in records:
            key = (record.feature_id, record.name, record.is_official)
            existing = merged_by_key.get(key)
            if existing is None:
                merged_by_key[key] = record
                continue
            combined_states = tuple(sorted(set(existing.state_codes) | set(record.state_codes)))
            merged_by_key[key] = dataclasses.replace(existing, state_codes=combined_states)
    return list(merged_by_key.values())


def compute_file_hash_prefix(file_path: pathlib.Path) -> str:
    """Return the first characters of a file's SHA-256 hash.

    Args:
        file_path: File to hash.

    Returns:
        A short hex digest used in provenance stamps.
    """
    digest = hashlib.sha256()
    with file_path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(HASH_CHUNK_BYTES), b""):
            digest.update(chunk)
    return digest.hexdigest()[:HASH_PREFIX_LENGTH]


# --- Download ----------------------------------------------------------------------


def _fetch_remote_size_bytes(object_key: str) -> int:
    """Ask S3 for an object's size (HTTP HEAD)."""
    request = urllib.request.Request(f"{BUCKET_BASE_URL}{object_key}", method="HEAD")
    with urllib.request.urlopen(request, timeout=DOWNLOAD_TIMEOUT_SECONDS) as response:
        return int(response.headers.get("Content-Length", "0"))


def _fetch_to_file(object_key: str, destination_path: pathlib.Path) -> None:
    """Download an S3 object to a local file."""
    urllib.request.urlretrieve(f"{BUCKET_BASE_URL}{object_key}", destination_path)


def ensure_state_geopackage(
    state_code: str,
    data_directory: pathlib.Path = DEFAULT_DATA_DIRECTORY,
    fetch_function: Callable[[str, pathlib.Path], None] = _fetch_to_file,
    size_function: Callable[[str], int] = _fetch_remote_size_bytes,
) -> pathlib.Path:
    """Return the path to a state's GeoPackage, downloading it if absent.

    The download size is printed first. Only the ``.gpkg`` member of the zip is extracted,
    under its bare file name.

    Args:
        state_code: Two-letter postal code.
        data_directory: Folder that holds (or will hold) the GeoPackage.
        fetch_function: Function that downloads ``(object_key, destination_path)``.
            Replaceable for tests.
        size_function: Function returning the remote size in bytes. Replaceable for tests.

    Returns:
        Path to the ``.gpkg`` file.

    Raises:
        ValueError: If the state code is unknown.
        FileNotFoundError: If the downloaded zip contains no ``.gpkg`` file.
    """
    object_key = build_s3_key(state_code)
    normalized_code = state_code.strip().upper()
    geopackage_path = data_directory / GPKG_FILE_TEMPLATE.format(state_code=normalized_code)
    if geopackage_path.exists():
        return geopackage_path

    data_directory.mkdir(parents=True, exist_ok=True)
    size_megabytes = size_function(object_key) / BYTES_PER_MEGABYTE
    print(f"Downloading {normalized_code} GNIS GeoPackage ({size_megabytes:.1f} MB zip)...")
    zip_path = data_directory / pathlib.Path(object_key).name
    fetch_function(object_key, zip_path)
    with zipfile.ZipFile(zip_path) as archive:
        geopackage_members = [name for name in archive.namelist() if name.lower().endswith(".gpkg")]
        if not geopackage_members:
            raise FileNotFoundError(f"No .gpkg file found in {zip_path.name}")
        with archive.open(geopackage_members[0]) as source, geopackage_path.open("wb") as target:
            shutil.copyfileobj(source, target)
    return geopackage_path


# --- Index and lookup ------------------------------------------------------------


class GnisIndex:
    """In-memory index of a state's GNIS names for exact (normalized) lookup."""

    def __init__(
        self,
        records: Sequence[GnisNameRecord],
        state_code: str,
        source_path: pathlib.Path,
        extra_source_paths: Sequence[pathlib.Path] = (),
    ) -> None:
        """Build the index.

        Args:
            records: Official and variant records (for one state, or merged from several).
            state_code: Two-letter postal code of the state, or a label for several states
                such as ``"IA, IL, WI"``.
            source_path: The GeoPackage the records came from (for provenance).
            extra_source_paths: Further GeoPackages when the records come from several states.
        """
        self.state_code: str = state_code.strip().upper()
        self.source_path: pathlib.Path = source_path
        self.source_paths: list[pathlib.Path] = [source_path, *extra_source_paths]
        self.file_hash_prefix: str = compute_file_hash_prefix(source_path) if source_path.exists() else "unavailable"
        self._file_descriptions: list[str] = [
            f"{path.name} (sha256={compute_file_hash_prefix(path) if path.exists() else 'unavailable'})"
            for path in self.source_paths
        ]
        self._records_by_name: dict[str, list[GnisNameRecord]] = {}
        for record in records:
            self._records_by_name.setdefault(record.normalized, []).append(record)
        # Used by the document scanner: the longest name (in words) and every first word.
        self.max_name_words: int = max((len(key.split(" ")) for key in self._records_by_name), default=1)
        self.first_words: frozenset[str] = frozenset(key.split(" ")[0] for key in self._records_by_name)

    def official_records(self) -> list[GnisNameRecord]:
        """Return every official-name record in the index.

        Returns:
            The official records (variant names are left out), in no particular order.
        """
        return [record for records in self._records_by_name.values() for record in records if record.is_official]

    def records_for_key(self, normalized_key: str) -> list[GnisNameRecord]:
        """Return the records stored under a normalized name (empty list if none).

        Args:
            normalized_key: A name already passed through ``normalize_for_match``.

        Returns:
            The official and variant records with that normalized name.
        """
        return list(self._records_by_name.get(normalized_key, []))

    @classmethod
    def from_geopackage(cls, geopackage_path: pathlib.Path, state_code: str) -> "GnisIndex":
        """Build an index straight from a GeoPackage file.

        Args:
            geopackage_path: Path to the state ``.gpkg`` file.
            state_code: Two-letter postal code of the state.

        Returns:
            A ready-to-query index.
        """
        return cls(load_state_records(geopackage_path, state_code), state_code, geopackage_path)

    @classmethod
    def from_geopackages(cls, geopackage_paths_by_state: Mapping[str, pathlib.Path]) -> "GnisIndex":
        """Build one index from several state files.

        A feature that lies in several states is counted once. The index label lists the states in
        alphabetical order.

        Args:
            geopackage_paths_by_state: Two-letter state code to that state's ``.gpkg`` path.

        Returns:
            A ready-to-query index over all the states.

        Raises:
            ValueError: If no state is given.
        """
        if not geopackage_paths_by_state:
            raise ValueError("At least one state GeoPackage is required.")
        ordered_states = sorted(code.strip().upper() for code in geopackage_paths_by_state)
        paths_in_order = [geopackage_paths_by_state[code] for code in sorted(geopackage_paths_by_state)]
        record_lists = [
            load_state_records(path, code) for code, path in zip(ordered_states, paths_in_order, strict=True)
        ]
        label = ", ".join(ordered_states)
        return cls(merge_records_across_states(record_lists), label, paths_in_order[0], paths_in_order[1:])

    def check(self, query_name: str, counties: Sequence[str] | None = None) -> CheckResult:
        """Check one name.

        Args:
            query_name: The name as written in the report.
            counties: Optional county names (without "County") that bound the study area.
                If matches exist in the state but none fall in these counties, the
                unfiltered matches are returned and a note says so.

        Returns:
            A ``CheckResult``. Never "verified": always a candidate for human review.
        """
        notes: list[str] = []
        normalized_query = normalize_for_match(query_name)
        if normalized_query != normalize_basic(query_name):
            notes.append("Abbreviation expanded to GNIS spelling (for example St -> Saint).")

        matches = list(self._records_by_name.get(normalized_query, []))
        if not matches and "'" in normalized_query:
            matches = list(self._records_by_name.get(normalized_query.replace("'", ""), []))
            if matches:
                notes.append(APOSTROPHE_RULE_NOTE)
        if counties and matches:
            wanted = {county.strip().casefold() for county in counties}
            in_counties = [record for record in matches if wanted & {county.casefold() for county in record.counties}]
            if in_counties:
                matches = in_counties
            else:
                found_in = sorted({county for record in matches for county in record.counties})
                notes.append(f"No match in the requested counties. Found only in: {', '.join(found_in)}.")

        official_matches = [record for record in matches if record.is_official]
        variant_matches = [record for record in matches if not record.is_official]

        if official_matches:
            status = STATUS_OFFICIAL
            if variant_matches:
                other_names = sorted({record.official_name for record in variant_matches})
                notes.append(f"Also a variant name of another feature: {', '.join(other_names)}.")
            reported = official_matches
        elif variant_matches:
            status = STATUS_VARIANT
            for record in variant_matches:
                decision = f" (BGN decision {record.bgn_date})" if record.bgn_date else ""
                counties_text = " and ".join(record.counties) if record.counties else "county unknown"
                notes.append(
                    f"Variant name. Official name is '{record.official_name}' "
                    f"({record.feature_class}, {counties_text}){decision}."
                )
            reported = variant_matches
        else:
            status = STATUS_NOT_IN_GNIS
            notes.append(
                "No official or variant entry in this state's GNIS file. Roads, facilities, "
                "and many local names are not in GNIS."
            )
            reported = []

        distinct_feature_ids = {record.feature_id for record in reported}
        needs_location_check = len(distinct_feature_ids) > 1
        if needs_location_check:
            notes.append(
                f"{len(distinct_feature_ids)} different features share this name. "
                "A person must decide which one the report means."
            )

        return CheckResult(
            query_name=query_name,
            status=status,
            official_matches=official_matches,
            variant_matches=variant_matches,
            counties=sorted({county for record in reported for county in record.counties}),
            feature_classes=sorted({record.feature_class for record in reported if record.feature_class}),
            needs_location_check=needs_location_check,
            flagged_terms=find_flagged_terms(query_name),
            notes=notes,
            provenance=self._build_provenance(query_name),
        )

    def _build_provenance(self, query_name: str) -> str:
        """Build the provenance stamp for one lookup."""
        timestamp = datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")
        return (
            f"source=GNIS {self.state_code} state gazetteer (DomesticNames, Gaz_Names); "
            f"file={'; '.join(self._file_descriptions)}; "
            f"query='{query_name}'; method=local exact match on normalized name; "
            f"retrieved={timestamp}; status={CANDIDATE_MARKER}"
        )


def to_summary_row(result: CheckResult) -> dict[str, str]:
    """Flatten a result into strings for a CSV or table row.

    Args:
        result: A check result.

    Returns:
        A dict of column name to text.
    """
    official_names = sorted({record.official_name for record in result.official_matches + result.variant_matches})
    bgn_dates = sorted(
        {record.bgn_date for record in result.official_matches + result.variant_matches if record.bgn_date}
    )
    return {
        "name": result.query_name,
        "gnis_status": result.status,
        "gnis_official_name": "; ".join(official_names),
        "gnis_feature_classes": "; ".join(result.feature_classes),
        "gnis_counties": "; ".join(result.counties),
        "gnis_bgn_decision_dates": "; ".join(bgn_dates),
        "needs_location_check": "yes" if result.needs_location_check else "no",
        "flagged_terms": "; ".join(result.flagged_terms),
        "notes": " ".join(result.notes),
        "provenance": result.provenance,
    }


# --- Command line ----------------------------------------------------------------


def main() -> None:
    """Check one or more names from the command line and print the results."""
    parser = argparse.ArgumentParser(description="Check names against a state's GNIS file.")
    parser.add_argument("state_code", help="Two-letter state code, for example WI")
    parser.add_argument("names", nargs="+", help="Names to check")
    parser.add_argument("--counties", default="", help="Comma-separated county names")
    parser.add_argument("--data-directory", type=pathlib.Path, default=DEFAULT_DATA_DIRECTORY)
    arguments = parser.parse_args()

    geopackage_path = ensure_state_geopackage(arguments.state_code, arguments.data_directory)
    index = GnisIndex.from_geopackage(geopackage_path, arguments.state_code)
    counties = [county for county in arguments.counties.split(",") if county.strip()]
    for name in arguments.names:
        result = index.check(name, counties or None)
        print(f"## {name}: {result.status}")
        for record in result.official_matches + result.variant_matches:
            kind = "official" if record.is_official else f"variant of '{record.official_name}'"
            counties_text = " + ".join(record.counties)
            print(f"   {record.name} | {record.feature_class} | {counties_text} | {kind} | {record.bgn_date}")
        if result.flagged_terms:
            print(f"   FLAGGED TERMS: {', '.join(result.flagged_terms)}")
        for note in result.notes:
            print(f"   note: {note}")


if __name__ == "__main__":
    main()
