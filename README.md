# RoadWatch 🌊

Flood / road-hazard detection from public DOT traffic cameras, starting with
Florida's FL511 network.

RoadWatch watches thousands of public, uncalibrated FL511 traffic cameras and
flags likely street flooding, debris, and blocked roads in near-real time —
without requiring hand-labeled flood imagery. It's NSF SBIR candidate #1
(Environmental Technologies — Resiliency/Measurement track).

See [docs/PRD.md](docs/PRD.md) for full scope, data sources, risks, and
milestones.

## Status

Kickoff (2026-12-17). Camera inventory + health prober (WAY-229) is built —
see Linear project `WAY` for the current build order.

## Stack

Python (uv), PyTorch, OpenCV for the detection pipeline (GTX1060 6GB local
hardware). Next.js + Neon on Vercel for the dashboard, built after the model
produces real signal, not before.

## Camera inventory + health prober

Run it with:

```
uv run python -m roadwatch.probe_cameras
```

Options: `--output PATH` (default: the live camera inventory DB,
`data/camera_inventory.sqlite3`, on a full run; see below for partial runs),
`--report PATH` (default `data/probe_report.json` on a full run,
`data/probe_report.partial.json` on a partial run; see below), `--workers N`
(default 8), `--timeout SECONDS` (default 10), `--limit N` (probe only the
first `N` *usable* listed cameras — rows skipped for bad coordinates don't
count against it — and mark the report `"partial": true`).

This fetches Florida's FL511 camera listing from its public ArcGIS
FeatureServer, HEAD-probes every camera's image URL, and stores only
verified cameras (`200` + `image/jpeg`) in a local SQLite file. A failed
fetch or zero verified cameras leaves any existing inventory untouched and
exits non-zero, regardless of `--output` or `--limit`.

**Partial runs (`--limit`) and the default inventory.** A `--limit` run is
exploratory by nature, so it's never allowed to silently overwrite the full
production inventory: if `--limit` makes the run partial and no `--output`
is given, the report is still written but the inventory write is skipped
entirely, with a notice on stderr, and the process exits 0. Pass an explicit
`--output` on a partial run to write that subset somewhere deliberately. A
full run (no `--limit`, or `--limit` at or above the usable camera count)
always writes to `--output`, defaulting to `data/camera_inventory.sqlite3`
when `--output` is omitted. The report is protected the same way: an
explicit `--report` always wins, but when it's omitted a partial run writes
to `data/probe_report.partial.json` instead of the default
`data/probe_report.json`, so a partial run never clobbers the last full
run's report.

**Skipped rows.** A small number of FL511 rows can have a missing, null,
non-numeric, or non-finite latitude or longitude. Such rows are skipped
before probing (reason `invalid_coordinates`) rather than crashing the run
or being stored with a fabricated coordinate. The report's
`full_listing_count` includes skipped rows; `listed` is the number of
cameras actually probed (post-`--limit`); `skipped` and `skipped_rows` give
the count and details. Skipped rows alone never make a run `"partial"`.

Notes:

- **District is derived, not supplied.** FL511's FeatureServer has no
  district field; `roadwatch.districts` maps each camera's `COUNTY` value to
  its FDOT district using FDOT's county-to-district table. Unknown counties
  map to `None`, never a guess.
- **`ID` is not unique.** FL511's `ID` field repeats across rows (2,717
  distinct values across 4,057 rows as of 2026-12-22) — the inventory keys
  each camera on `OBJECTID_1` and keeps `ID` as a non-unique `source_id`.
- **A `200` is availability, not freshness.** The prober only proves the
  image URL currently returns `200 image/jpeg`; it says nothing about how
  recent that frame is.
- **A malformed HEAD response is a rejection, not a crash.** A response that
  fails at the HTTP protocol level (e.g. a garbled status line) is rejected
  with reason `malformed_response` rather than raising and aborting the
  batch; a bad or out-of-range port or a malformed URL (e.g. unparseable
  IPv6) is rejected as `invalid_url` without attempting a network call.
- **A read failure while fetching the FL511 listing raises `FL511Error`.**
  A connection error, a read timeout, or a response body truncated short of
  its declared `Content-Length` are all wrapped into `FL511Error` rather
  than leaking the underlying `OSError`/`http.client.HTTPException`.
- **A live run (2026-12-22, commit `1d165b481f24dbb10f37aae8d312d96b325469fb`)**
  against the full listing: 4,057 cameras listed and probed, 3,660
  verified, 397 rejected (404 × 396, network error × 1), 0 invalid URLs, 0
  skipped rows, Miami-Dade 340/389 verified — in ~64s with 16 workers.
  Numbers will drift as FL511's listing changes; don't treat this as a
  standing baseline.

## FL511 terms

FL511 content is "for individual use only and is not available for re-sale
or re-use" without FDOT's written consent
([fl511.com/privacy](https://fl511.com/privacy)). This doesn't block running
the health prober, but **settle re-use terms with FDOT before the snapshot
archiver (WAY-230) starts storing images.**

## Why FL511 first

FL511's ArcGIS FeatureServer exposes a public camera inventory across
Florida. A known data quirk: a meaningful share of Miami-Dade camera image
URLs on `images-dis.divas.cloud` return 404 — the health prober HEAD-checks
every camera and only keeps verified `200 image/jpeg` responses.

## Boundaries

No fabricated labels or results. No claiming another open-source project's
work (e.g. "God's Eye View") as our own. Database change scripts are
committed as files only — never run against shared/prod databases from this
repo's automation.
