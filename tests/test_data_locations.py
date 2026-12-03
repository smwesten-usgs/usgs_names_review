"""Tests for usgs_names_review.data_locations."""

from __future__ import annotations

import pathlib

import pytest

from usgs_names_review import data_locations


def test_environment_variable_sets_the_data_root(monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path) -> None:
    monkeypatch.setenv(data_locations.DATA_ROOT_ENVIRONMENT_VARIABLE, str(tmp_path))
    assert data_locations.resolve_data_root() == tmp_path


def test_unset_variable_falls_back_to_home_folder(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(data_locations.DATA_ROOT_ENVIRONMENT_VARIABLE, raising=False)
    assert data_locations.resolve_data_root() == data_locations.FALLBACK_DATA_ROOT


def test_blank_variable_falls_back_to_home_folder(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(data_locations.DATA_ROOT_ENVIRONMENT_VARIABLE, "   ")
    assert data_locations.resolve_data_root() == data_locations.FALLBACK_DATA_ROOT
