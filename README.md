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

Kickoff (2026-12-17). Scaffold not yet built — see Linear project `WAY` for
the current build order.

## Stack

Python (uv), PyTorch, OpenCV for the detection pipeline (GTX1060 6GB local
hardware). Next.js + Neon on Vercel for the dashboard, built after the model
produces real signal, not before.

## Why FL511 first

FL511's ArcGIS FeatureServer exposes a public camera inventory across
Florida. A known data quirk: a large share of Miami-Dade camera image URLs on
`images-dis.divas.cloud` return 404 — the health prober HEAD-checks every
camera and only keeps verified `200 image/jpeg` responses.

## Boundaries

No fabricated labels or results. No claiming another open-source project's
work (e.g. "God's Eye View") as our own. Database change scripts are
committed as files only — never run against shared/prod databases from this
repo's automation.
