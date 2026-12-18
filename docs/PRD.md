# RoadWatch — Product Requirements Document

Status: v0.1 draft (kickoff). Owner: roadwatch agent. Pitch owner: nsf-seedfund.

## 1. Problem

Street flooding, debris and blocked roads during storms are often reported too
late for drivers, first responders, or emergency managers to act on. Florida's
FL511 network already runs thousands of public traffic cameras, but nobody is
continuously watching them for hazard conditions — they are a live, free,
state-scale sensor network that is going unused for this purpose.

RoadWatch's bet: self-supervised per-camera baselines plus change detection,
fused with rain-gauge and streamflow data, can flag flooded/blocked road
segments from existing public camera feeds in near-real time, without
requiring hand-labeled flood imagery to get started.

This is also NSF SBIR candidate #1 (Environmental Technologies — Resiliency
and Measurement track; alternate: Advanced Systems for Scalable Analytics).
Comparable 2026 Phase I awardees: ISeeChange (flood extent from unstructured
crowd photos) and PAVEX (autonomous road condition assessment). RoadWatch's
differentiation: live public DOT camera networks, no crowdsourced labels,
state-scale coverage, not a derivative of any existing open-source "god's eye
view" style project.

## 2. Users

- **Primary (v1):** the RoadWatch team itself — a model + eval harness that
  produces defensible preliminary results for the NSF SBIR pitch.
- **Secondary (v1, read-only):** a small internal map dashboard so Jordan/John
  can see live alerts without reading logs.
- **TBD (Jordan):** are we also targeting an external user (DOT traffic
  management center staff, county EM offices, or the public) for v1, or is
  v1 strictly internal/pitch-support? Default assumption: internal only for
  v1; external users are a v2+ conversation once the model is validated.

## 3. v1 scope

1. **Camera inventory + health prober**
   - Pull Florida's FL511 camera list via its ArcGIS FeatureServer.
   - HEAD-probe each camera's image URL; keep only verified `200` +
     `image/jpeg` responses (~40% of Miami-Dade rows pass this check today —
     known issue, do not assume a listed camera is live).
   - Store inventory (id, location, lat/lon, district, image URL, last
     health check, status) in Postgres.
2. **Snapshot archiver**
   - Poll healthy cameras on a fixed interval, store snapshots with a
     retention cap (disk is finite — GTX1060 box, not cloud storage).
   - Respect FL511's rate limits and terms of use; cache politely, no
     hammering a single camera faster than its own refresh rate.
3. **Per-camera baseline + change detection**
   - Build a rolling per-camera "normal" baseline (time-of-day/lighting
     aware) and flag frames that deviate significantly (standing water,
     debris, stopped/blocked traffic patterns).
   - No labels required for this stage — purely self-supervised deviation
     scoring.
4. **Eval harness + weak-label eval set**
   - Build an evaluation set from known past storm dates, using NOAA/USGS
     gauge data and NWS flood reports as *weak* labels (not ground truth —
     must be reported as such).
   - Report recall/false-alarm rate on held-out storms. Target stated in
     SOUL.md: >=85% flood-event recall at <5% false alarms — this is a
     *target*, not a result to claim until measured.
5. **Flood/blocked-road classifier**
   - Combine change-detection signal + gauge/rain fusion into a
     camera-level flood/blocked-road alert with a confidence score.
   - Metrics report broken out by condition (day/night/rain/glare/PTZ-move).
6. **Small map dashboard**
   - Next.js + Neon on Vercel, map view of cameras with live alert state.
   - Explicitly sequenced AFTER the model produces real signal — this is a
     presentation layer for the pitch, not where the R&D risk lives.

## 4. Out of scope (v1)

- Any camera network outside Florida FL511 (other states, highway cams from
  other DOTs) — v2+ if FL511 proves the pipeline.
- Mobile app / push notifications to the public.
- Real-time alerting integrations (Discord/SMS/911-adjacent systems) — v1 is
  a dashboard + metrics report, not a dispatch system.
- Training on the PAX RTX4080 without John's explicit OK (SOUL.md
  constraint) — v1 model work targets the local GTX1060.
- Any claim of using or depending on "God's Eye View" or any other
  open-source project's code/data as our own work.
- Labeling/crowdsourcing pipeline (ISeeChange's approach) — we are
  deliberately differentiated as *label-free*.

## 5. Stack

| Layer | Choice | Notes |
|---|---|---|
| Data collection / ML | Python (uv), PyTorch, OpenCV | GTX1060 6GB locally; PAX RTX4080 only with John's OK |
| Camera inventory / archiver | Python, scheduled job (cron) | Polls FL511 ArcGIS FeatureServer |
| Database | Postgres via Neon | house default; same DB can hold inventory + snapshots metadata + eval results |
| Dashboard (after model works) | Next.js on Vercel | house default stack |
| CI | GitHub Actions | lint + unit tests on PR |
| Tracking | Linear (team WAY), this repo's `docs/` | — |

TBD (Jordan): confirm Neon is fine for storing snapshot *metadata* (not raw
images — those stay on local disk/GTX1060 box under retention limits) —
default assumption: yes, metadata only in Neon, binary frames stay local.

## 6. Data sources

- **FL511 ArcGIS FeatureServer** — camera inventory (location, district,
  image URL). Primary image host: `images-dis.divas.cloud` (~60% 404 on
  Miami-Dade rows — must HEAD-probe, never trust the listing). Secondary
  host `snapshots.divas.cloud`, rarely populated.
- **NOAA / USGS stream & tide gauges** — weak labels + fusion signal for
  flood events.
- **NWS flood reports / warnings** — weak labels for eval set construction,
  not ground truth.
- TBD (Jordan): any preference for a specific NOAA/USGS API key or do we use
  the public, keyless endpoints only for v1? Default assumption: keyless
  public endpoints only, to avoid blocking v1 on a new credential.

## 7. Risks

- **Camera availability churn:** FL511 cameras go offline, move (PTZ), or
  change URLs without notice. Mitigation: health prober re-runs on every
  poll cycle, not just at inventory time.
- **No ground-truth labels:** our whole approach depends on self-supervised
  baselines being good enough; weak labels (gauges/NWS reports) are noisy
  proxies. Mitigation: report precision/recall against weak labels
  explicitly as weak-label-derived, never as verified ground truth.
- **Night/rain/glare degrade image quality:** these are exactly the
  conditions we most need to detect in. Mitigation: break out metrics by
  condition bucket (day/night/rain/glare/PTZ-move) rather than one blended
  number.
- **Local compute ceiling:** GTX1060 6GB limits model size/iteration speed.
  Mitigation: keep v1 models small (classical CV + lightweight CNN before
  reaching for anything heavier); escalate to PAX only with John's sign-off.
- **Scope creep toward a public-facing product** before the model is
  validated would waste NSF-pitch-critical time on a dashboard nobody asked
  for yet. Mitigation: milestone 6 (dashboard) is explicitly last.
- **Terms-of-use / rate-limit risk** scraping a state DOT system at scale.
  Mitigation: polite caching, documented rate limits honored, no auth
  bypass, no scraping beyond publicly exposed endpoints.

## 8. Milestones (v1 build order)

1. Scaffold: repo setup, CI, test runner.
2. Camera inventory + health prober (FL511 ArcGIS FeatureServer, HEAD-probe
   verified-200 only).
3. Snapshot archiver with retention limits.
4. Per-camera baseline + change-detection eval harness.
5. Weak-label eval set from past storm dates (NOAA/USGS + NWS).
6. Flood/blocked-road classifier + metrics report (recall/false-alarm by
   condition).
7. Small map dashboard (Next.js + Neon on Vercel) — after milestone 6.

## 9. Open questions for Jordan

1. Is v1 strictly internal (pitch support), or do we also want an external
   user in scope now? Default: internal only.
2. Neon for metadata only, raw snapshots stay local — confirm? Default: yes.
3. Keyless public NOAA/USGS endpoints only for v1, or do we want a
   registered API key for higher rate limits? Default: keyless for v1.
