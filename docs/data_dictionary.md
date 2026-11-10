# Data Dictionary: USGS Earthquake Catalog (raw)

**Source:** [USGS Earthquake Catalog API](https://earthquake.usgs.gov/fdsnws/event/1/) · **Scope:** magnitude 2.5+, 2024-01-01 to 2025-12-31 · **Snapshot:** downloaded 2026-11-09 · **Size:** 54,424 rows × 22 columns · **Grain:** one row per seismic event

| # | Column | Type | Meaning | Missing (snapshot) |
|---|---|---|---|---|
| 1 | `time` | datetime, UTC | When the event happened (ISO 8601) | 0 |
| 2 | `latitude` | number | Degrees, -90 to 90 | 0 |
| 3 | `longitude` | number | Degrees, -180 to 180 | 0 |
| 4 | `depth` | number | Depth below the surface, km | 0 |
| 5 | `mag` | number | Magnitude | 0 |
| 6 | `magType` | category | Magnitude scale (mb, ml, mww, md, …) | 0 |
| 7 | `nst` | number | Stations used to locate the event | 2,855 |
| 8 | `gap` | number | Largest azimuthal gap between stations, degrees | 2,861 |
| 9 | `dmin` | number | Distance to the nearest station, degrees | 2,944 |
| 10 | `rms` | number | Travel-time residual, seconds | 1 |
| 11 | `net` | category | Network that contributed the preferred data | 0 |
| 12 | `id` | text | Unique event ID: primary key for dedup and UPSERT | 0 |
| 13 | `updated` | datetime, UTC | When USGS last changed the event | 0 |
| 14 | `place` | text | Free-text location, e.g. "44 km S of Ugashik, Alaska" | 0 |
| 15 | `type` | category | earthquake, mining explosion, ice quake, … | 0 |
| 16 | `horizontalError` | number | Location uncertainty, km | 3,424 |
| 17 | `depthError` | number | Depth uncertainty, km | 1 |
| 18 | `magError` | number | Magnitude uncertainty | 3,226 |
| 19 | `magNst` | number | Stations used for the magnitude | 2,989 |
| 20 | `status` | category | reviewed or automatic | 0 |
| 21 | `locationSource` | category | Network that computed the location | 0 |
| 22 | `magSource` | category | Network that computed the magnitude | 0 |

## Notes for cleaning (Phase 3)

- 442 rows are not earthquakes (`type` ≠ `earthquake`); keep them in the raw layer, filter them from the star schema.
- `place` comes in several formats: "distance direction of locality, region", region-only names ("Reykjanes Ridge"), US state names instead of a country ("…, Alaska"), and named events ("2025 Kamchatka Peninsula, Russia Earthquake").
- Events are revised after publication: always keep the version with the latest `updated`.
- Compare regions using magnitude 4.5+ only, because small events are over-represented where regional networks are dense.
