"""Tests for county -> FDOT district derivation."""

from __future__ import annotations

import pytest

from roadwatch.districts import get_district, normalize_county

# The 55 distinct raw COUNTY values actually returned by the live FL511
# FeatureServer (returnDistinctValues=true on COUNTY), captured 2026-12-22.
# Includes the known quirks: trailing spaces, and both "Miami-Dade" and
# "Miami Dade" spellings.
LIVE_COUNTY_VALUES = {
    "Alachua": 2,
    "Baker": 2,
    "Bay ": 3,
    "Brevard": 5,
    "Broward": 4,
    "Charlotte": 1,
    "Citrus": 7,
    "Clay": 2,
    "Collier": 1,
    "Columbia": 2,
    "Desoto ": 1,
    "Dixie": 2,
    "Duval": 2,
    "Escambia ": 3,
    "Flagler": 5,
    "Gadsden ": 3,
    "Gulf ": 3,
    "Hamilton": 2,
    "Hernando": 7,
    "Hillsborough": 7,
    "Holmes ": 3,
    "Indian River": 4,
    "Jackson ": 3,
    "Jefferson": 3,
    "Lake": 5,
    "Lee": 1,
    "Leon ": 3,
    "Levy": 2,
    "Madison": 2,
    "Manatee": 1,
    "Marion": 5,
    "Martin": 4,
    "Miami Dade": 6,
    "Miami-Dade": 6,
    "Monroe": 6,
    "Nassau": 2,
    "Okaloosa ": 3,
    "Okeechobee": 1,
    "Orange": 5,
    "Osceola": 5,
    "Palm Beach": 4,
    "Pasco": 7,
    "Pinellas": 7,
    "Polk": 1,
    "Santa Rosa ": 3,
    "Sarasota": 1,
    "Seminole": 5,
    "St. Johns": 2,
    "St. Lucie": 4,
    "Sumter": 5,
    "Suwannee": 2,
    "Taylor": 2,
    "Volusia": 5,
    "Walton ": 3,
    "Washington ": 3,
}


def test_live_county_count_is_55() -> None:
    assert len(LIVE_COUNTY_VALUES) == 55


@pytest.mark.parametrize("raw_county", sorted(LIVE_COUNTY_VALUES))
def test_all_live_county_spellings_map_to_expected_district(raw_county: str) -> None:
    assert get_district(raw_county) == LIVE_COUNTY_VALUES[raw_county]


def test_miami_dade_and_miami_space_dade_normalize_the_same() -> None:
    assert normalize_county("Miami-Dade") == normalize_county("Miami Dade")
    assert get_district("Miami-Dade") == get_district("Miami Dade") == 6


def test_desoto_variants_normalize_the_same() -> None:
    assert normalize_county("Desoto ") == normalize_county("DeSoto")
    assert get_district("Desoto ") == get_district("DeSoto") == 1


def test_unknown_county_returns_none() -> None:
    assert get_district("Not A Real County") is None


@pytest.mark.parametrize("raw_county", [None, ""])
def test_missing_county_returns_none(raw_county: str | None) -> None:
    assert get_district(raw_county) is None


def test_every_fdot_district_is_reachable() -> None:
    counties_by_district: dict[int, list[str]] = {}
    for raw_county, district in LIVE_COUNTY_VALUES.items():
        counties_by_district.setdefault(district, []).append(raw_county)
    assert set(counties_by_district) == {1, 2, 3, 4, 5, 6, 7}
