"""Tests for geolex_client.

A fake API (a few hand-written pages) stands in for the network.

Run from the repository root::

    python -m pytest -q
"""

from __future__ import annotations

import json
import pathlib

import pytest

from usgs_names_review import geolex_client as geolex

PAGE_ONE_URL = geolex.API_URL
PAGE_TWO_URL = geolex.API_URL + "?page=2"


def unit_record(unit_id: int, name: str, usages: list[tuple[str, list[str]]]) -> dict:
    """Build one API-style unit record."""
    return {
        "id": unit_id,
        "unit_name": name,
        "age_description": ["Ordovician"],
        "usages": [{"usage": usage, "states": states} for usage, states in usages],
        "url": f"https://ngmdb.usgs.gov/Geolex/Units/{name.replace(' ', '')}_{unit_id}.html",
    }


UNIT_RECORDS = [
    unit_record(
        1,
        "Oneota",
        [
            ("Oneota Dolomite of Prairie du Chien Group", ["MN", "IA", "WI"]),
            ("Oneota Formation of Prairie du Chien Group", ["WI"]),
        ],
    ),
    unit_record(2, "Wonewoc", [("Wonewoc Formation of Elk Mound Group", ["WI"]), ("Wonewoc Formation", ["IA"])]),
    unit_record(3, "Jordan", [("Jordan Sandstone", ["MN", "IA", "WI"])]),
    unit_record(4, "Jordan", [("Jordan Formation", ["NM"])]),
    unit_record(5, "Copper Falls", [("Copper Falls Formation", ["MI", "WI"])]),
    unit_record(6, "Mount Simon", [("Mount Simon Sandstone of Dresbach Group", ["MN", "WI"])]),
    unit_record(7, "St. Peter", [("St. Peter Sandstone", ["MN", "WI"])]),
    unit_record(8, "Cooper", [("Cooper Formation", ["GA", "SC"])]),
    unit_record(9, "Wildcat Lake", [("Wildcat Lake Member of Copper Falls Formation", ["WI"])]),
]


@pytest.fixture()
def index(tmp_path: pathlib.Path) -> geolex.GeolexIndex:
    """An index built through the real cache path (download, save, load)."""
    pages = {
        PAGE_ONE_URL: {"count": len(UNIT_RECORDS), "next": PAGE_TWO_URL, "previous": None, "results": UNIT_RECORDS[:5]},
        PAGE_TWO_URL: {"count": len(UNIT_RECORDS), "next": None, "previous": PAGE_ONE_URL, "results": UNIT_RECORDS[5:]},
    }
    cache_path = tmp_path / "geolex" / "units.json"
    geolex.download_all_units(
        cache_path, fetch_json=lambda url: pages[url], sleep=lambda seconds: None, progress=lambda text: None
    )
    return geolex.GeolexIndex.from_cache(cache_path)


# --- pure helpers -----------------------------------------------------------------------------------


def test_user_agent_has_no_contact_when_the_variable_is_unset(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(geolex.CONTACT_ENVIRONMENT_VARIABLE, raising=False)
    assert geolex.build_user_agent() == geolex.USER_AGENT_BASE


def test_user_agent_ignores_a_blank_contact(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(geolex.CONTACT_ENVIRONMENT_VARIABLE, "   ")
    assert geolex.build_user_agent() == geolex.USER_AGENT_BASE


def test_user_agent_includes_the_contact_when_the_variable_is_set(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(geolex.CONTACT_ENVIRONMENT_VARIABLE, "reviewer@example.org")
    assert geolex.build_user_agent() == f"{geolex.USER_AGENT_BASE}; contact: reviewer@example.org"


def test_normalize_unit_key_treats_abbreviations_alike() -> None:
    assert geolex.normalize_unit_key("Mt. Simon") == geolex.normalize_unit_key("Mount Simon")
    assert geolex.normalize_unit_key("Saint Peter") == geolex.normalize_unit_key("St. Peter")
    assert geolex.normalize_unit_key("  Prairie  du Chien ") == "prairie du chien"


def test_split_rank() -> None:
    assert geolex.split_rank("Oneota Formation") == ("Oneota", "Formation")
    assert geolex.split_rank("Jordan sandstone") == ("Jordan", "sandstone")
    assert geolex.split_rank("Oneota") == ("Oneota", None)
    assert geolex.split_rank("Formation") == ("Formation", None)


def test_usage_core_removes_the_parent_unit() -> None:
    assert geolex.usage_core("Oneota Dolomite of Prairie du Chien Group") == "Oneota Dolomite"
    assert geolex.usage_core("Jordan Sandstone Member of Trempealeau Formation") == "Jordan Sandstone Member"
    assert geolex.usage_core("Jordan Sandstone") == "Jordan Sandstone"


# --- download ------------------------------------------------------------------------------------------


def test_download_follows_next_links_and_saves_a_cache(tmp_path: pathlib.Path) -> None:
    calls: list[str] = []
    sleeps: list[float] = []
    pages = {
        PAGE_ONE_URL: {"count": 3, "next": PAGE_TWO_URL, "results": UNIT_RECORDS[:2]},
        PAGE_TWO_URL: {"count": 3, "next": None, "results": UNIT_RECORDS[2:3]},
    }

    def fake_fetch(url: str) -> dict:
        calls.append(url)
        return pages[url]

    cache_path = tmp_path / "units.json"
    saved = geolex.download_all_units(cache_path, fake_fetch, sleeps.append, 0.4, lambda text: None)
    assert saved == 3
    assert calls == [PAGE_ONE_URL, PAGE_TWO_URL]
    assert sleeps == [0.4]  # a pause between pages, none after the last
    document = json.loads(cache_path.read_text(encoding="utf-8"))
    assert document["count"] == 3 and len(document["units"]) == 3
    assert not cache_path.with_suffix(".tmp").exists()


def test_download_retries_after_an_error(tmp_path: pathlib.Path) -> None:
    attempts = {"count": 0}
    sleeps: list[float] = []

    def flaky_fetch(url: str) -> dict:
        attempts["count"] += 1
        if attempts["count"] < 3:
            raise OSError("temporary failure")
        return {"count": 1, "next": None, "results": UNIT_RECORDS[:1]}

    geolex.download_all_units(tmp_path / "units.json", flaky_fetch, sleeps.append, 0.0, lambda text: None)
    assert attempts["count"] == 3
    assert sleeps == [geolex.RETRY_BACKOFF_SECONDS, 2 * geolex.RETRY_BACKOFF_SECONDS]


def test_download_gives_up_after_the_maximum_attempts(tmp_path: pathlib.Path) -> None:
    def always_fails(url: str) -> dict:
        raise OSError("down")

    with pytest.raises(OSError):
        geolex.download_all_units(tmp_path / "units.json", always_fails, lambda s: None, 0.0, lambda t: None)
    assert not (tmp_path / "units.json").exists()


def test_download_rejects_an_incomplete_list(tmp_path: pathlib.Path) -> None:
    page = {"count": 5, "next": None, "results": UNIT_RECORDS[:2]}
    with pytest.raises(ValueError, match="reported 5"):
        geolex.download_all_units(tmp_path / "units.json", lambda url: page, lambda s: None, 0.0, lambda t: None)
    assert not (tmp_path / "units.json").exists()


def test_ensure_cache_downloads_only_when_missing(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[pathlib.Path] = []
    monkeypatch.setattr(geolex, "download_all_units", lambda path, *a, **k: calls.append(path) or path.write_text("{}"))
    cache_path = tmp_path / "units.json"
    geolex.ensure_geolex_cache(cache_path)
    geolex.ensure_geolex_cache(cache_path)
    assert calls == [cache_path]
    geolex.ensure_geolex_cache(cache_path, refresh=True)
    assert len(calls) == 2


# --- checks ------------------------------------------------------------------------------------------------


def test_usage_ok_when_the_written_name_is_a_recorded_usage_for_the_state(index: geolex.GeolexIndex) -> None:
    result = index.check_unit("Oneota Dolomite", "MN")
    assert result.status == geolex.STATUS_USAGE_OK
    assert result.state_usages == ["Oneota Dolomite of Prairie du Chien Group"]


def test_usage_differs_when_only_other_forms_are_recorded_for_the_state(index: geolex.GeolexIndex) -> None:
    result = index.check_unit("Oneota Formation", "MN")
    assert result.status == geolex.STATUS_USAGE_DIFFERS
    assert any("Oneota Dolomite" in note for note in result.notes)
    # The same written name is fine in Wisconsin.
    assert index.check_unit("Oneota Formation", "WI").status == geolex.STATUS_USAGE_OK


def test_no_usage_for_state(index: geolex.GeolexIndex) -> None:
    result = index.check_unit("Wonewoc Formation", "MN")
    assert result.status == geolex.STATUS_NO_USAGE_FOR_STATE
    assert result.other_states == ["IA", "WI"]


def test_capitalization_difference_is_reported(index: geolex.GeolexIndex) -> None:
    assert index.check_unit("Jordan sandstone", "MN").status == geolex.STATUS_CASE_DIFFERS


def test_abbreviation_difference_is_a_usage_difference(index: geolex.GeolexIndex) -> None:
    result = index.check_unit("Mt. Simon Sandstone", "MN")
    assert result.status == geolex.STATUS_USAGE_DIFFERS
    assert "Mount Simon Sandstone of Dresbach Group" in " ".join(result.notes)
    assert index.check_unit("Mount Simon Sandstone", "MN").status == geolex.STATUS_USAGE_OK


def test_short_form_reports_the_state_usages(index: geolex.GeolexIndex) -> None:
    result = index.check_unit("Oneota", "MN")
    assert result.status == geolex.STATUS_SHORT_FORM
    assert result.state_usages == ["Oneota Dolomite of Prairie du Chien Group"]


def test_unknown_unit_offers_close_spellings(index: geolex.GeolexIndex) -> None:
    result = index.check_unit("Cooper Falls Formation", "WI")
    assert result.status == geolex.STATUS_UNIT_UNKNOWN
    assert result.closest_names == ["Copper Falls"]
    assert any("Possible spelling" in note for note in result.notes)


def test_units_sharing_a_name_are_flagged(index: geolex.GeolexIndex) -> None:
    result = index.check_unit("Jordan Sandstone", "MN")
    assert result.status == geolex.STATUS_USAGE_OK
    assert len(result.units) == 2
    assert any("2 Geolex units share this name" in note for note in result.notes)


def test_provenance_marks_the_result_as_a_candidate(index: geolex.GeolexIndex) -> None:
    result = index.check_unit("Oneota Dolomite", "mn")
    assert result.state == "MN"
    assert geolex.CANDIDATE_MARKER in result.provenance
    assert "units.json" in result.provenance
