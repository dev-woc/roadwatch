"""FDOT district lookup, derived from FL511's COUNTY value.

FL511's ArcGIS FeatureServer has no district field (confirmed against the
live schema, 2026-12-22) -- district is derived here from county name using
FDOT's county-to-district table: https://www.fdot.gov/rightofway/divisions.shtm
"""

from __future__ import annotations

_DISTRICT_COUNTIES: dict[int, tuple[str, ...]] = {
    1: (
        "Charlotte",
        "Collier",
        "DeSoto",
        "Glades",
        "Hardee",
        "Hendry",
        "Highlands",
        "Lee",
        "Manatee",
        "Okeechobee",
        "Polk",
        "Sarasota",
    ),
    2: (
        "Alachua",
        "Baker",
        "Bradford",
        "Clay",
        "Columbia",
        "Dixie",
        "Duval",
        "Gilchrist",
        "Hamilton",
        "Lafayette",
        "Levy",
        "Madison",
        "Nassau",
        "Putnam",
        "St. Johns",
        "Suwannee",
        "Taylor",
        "Union",
    ),
    3: (
        "Bay",
        "Calhoun",
        "Escambia",
        "Franklin",
        "Gadsden",
        "Gulf",
        "Holmes",
        "Jackson",
        "Jefferson",
        "Leon",
        "Liberty",
        "Okaloosa",
        "Santa Rosa",
        "Wakulla",
        "Walton",
        "Washington",
    ),
    4: ("Broward", "Indian River", "Martin", "Palm Beach", "St. Lucie"),
    5: (
        "Brevard",
        "Flagler",
        "Lake",
        "Marion",
        "Orange",
        "Osceola",
        "Seminole",
        "Sumter",
        "Volusia",
    ),
    6: ("Miami-Dade", "Monroe"),
    7: ("Citrus", "Hernando", "Hillsborough", "Pasco", "Pinellas"),
}


def _normalize(name: str) -> str:
    return " ".join(name.strip().lower().replace("-", " ").split())


_COUNTY_TO_DISTRICT: dict[str, int] = {
    _normalize(county): district
    for district, counties in _DISTRICT_COUNTIES.items()
    for county in counties
}


def normalize_county(raw_county: str) -> str:
    """Canonicalize a raw FL511 COUNTY value for lookup and deduplication.

    Strips whitespace, lowercases, and treats hyphens as spaces, so
    "Miami-Dade", "Miami Dade", and "miami  dade " all normalize the same.
    """
    return _normalize(raw_county)


def get_district(raw_county: str | None) -> int | None:
    """Look up the FDOT district for a raw FL511 COUNTY value.

    District is derived from county, never supplied by the source. Returns
    None for missing or unrecognized counties rather than guessing.
    """
    if not raw_county:
        return None
    return _COUNTY_TO_DISTRICT.get(_normalize(raw_county))
