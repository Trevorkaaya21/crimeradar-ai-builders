# CrimeRadar API guide (for the frontend)

Everything the app needs, with real examples. Interactive docs with "Try it out":
**https://crimeradar-0dvf.onrender.com/docs**.

- **Base URL:** `https://crimeradar-0dvf.onrender.com` (local: `http://localhost:8000`). CORS allows any origin.
- **Mock data:** real responses for every screen are in [`deploy/examples/`](deploy/examples/), so you can
  build without the server. **Postman:** import [`deploy/crimeradar.postman_collection.json`](deploy/crimeradar.postman_collection.json).
- **Free server wake-up:** after 15 idle minutes the first request can take about a minute. Retry network
  errors and 502/503/504 without a JSON body for up to ~2 minutes and show "Waking up the server…".
- **Locations go in POST bodies**, never in URLs (privacy): every endpoint that takes a point is a POST.
- **Times** are Seattle local, ISO `2026-11-29T22:00` or `"now"`.
- **Coordinates:** request bodies use `{lat, lng}`; GeoJSON in responses uses `[lng, lat]` as GeoJSON does.
- **Errors:** `422` bad input (message in `detail`), `502` routing service failed (show the message),
  `503` data not loaded yet (retry). Messages are written to be shown to people as they are.

## Map: risk by block (lens switcher + time slider)

| Call | Use |
|---|---|
| `GET /api/risk/meta` | Lens labels, level thresholds, data window, how much the city redacts, peak hours ([example](deploy/examples/risk_meta.json)) |
| `GET /api/risk/heatmap?lens=walk&dayType=weekend&hour=21&minLevel=elevated` | GeoJSON polygons (~220 m blocks) with `level` (low/elevated/high), `score` 0-100, `intensity` ([example](deploy/examples/heatmap_walk_weekend_21h.json)) |

Lenses: `walk` (crimes against people on foot), `park` (car break-ins and thefts), `home` (burglary).
`minLevel=elevated` keeps the response small (~200 KB); `low` returns every block (~1 MB). Always show
the labels from `risk/meta`, including "a low score means fewer reports, not that a place is safe".

## Route cards

`POST /api/routes` ([example](deploy/examples/routes_pike_to_capitol_hill_10pm.json))

```json
{"from": {"lat": 47.6097, "lng": -122.3422}, "to": {"lat": 47.6192, "lng": -122.3202},
 "mode": "walk", "lens": "walk", "leaveAt": "2026-11-29T22:00", "preference": "balanced"}
```

Returns up to 3 routes, **the recommended one first**, plus `explanation` (one sentence, show it on "Why?"),
`betterTime` (a later departure with ≥20% less exposure, or null), `dataNotes` (show under the cards).
Each route:

| Field | Show it as |
|---|---|
| `id` | R1 / R2 / R3 pill |
| `role` | color: `best` green, `mid` orange, `worst` red |
| `tags` | chips: Recommended, Fastest, Least crime exposure, Over your time limit, Avoids the riskiest blocks |
| `minutes`, `extraMinutes`, `arriveAt`, `distanceKm` | card header |
| `score` (0-100), `level` | ring or badge |
| `evidence.incidents`, `evidence.topOffenses`, `evidence.window` | "6 walker crimes reported within 60 m in the last 12 months…" |
| `geometry` | GeoJSON LineString for the map |
| `segments` | stretches with `level`: draw high stretches thicker/red |
| `hotspots` (first 8), `hotspotsTotal` | dots on the riskiest blocks |
| `steps` | turn-by-turn list (`instruction`, `distanceM`, `lat`, `lng`) |

`POST /api/routes/timeline` (same body + `hours`, `stepMinutes`) returns, for the **same routes and ids**, the
exposure for each departure time: use it for the "leave at" slider ([example](deploy/examples/timeline_pike_to_capitol_hill.json)).

## Parking

`POST /api/parking` with `{"near": {lat, lng}, "arriveAt": "...", "stayMinutes": 120}` returns `spots` P1-P3
with `name`, `type`, `walkMinutes`, `reason` (one sentence), `evidence`, `fee`, `access`, and an
`attribution` line to show (OpenStreetMap) ([example](deploy/examples/parking_lumen_field_6pm.json)).

## Trip assistant

`POST /api/assistant` with `{"message": "...", "context": <previous answer's context or null>}`
([example](deploy/examples/assistant_route_question.json)).

- Show `answer`. Send the returned `context` back with the next message so follow-ups work
  ("what if I leave at 11?", "by bike?"). The server stores nothing.
- Show the checker badge from `check`: `passed`, `checkedNumbers` (e.g. "✓ 7 numbers checked") and `method`
  (`model`, `template` or `template-fallback`).
- Draw what came back: `plan` (same shape as `/api/routes`), `parking` (same as `/api/parking`) or `area`.
- `intent` is one of `route`, `best_time`, `area`, `parking`, `help`.

## Survival mode, alerts, safe places

| Call | Use |
|---|---|
| `POST /api/alerts/active` `{lat, lng}` | Official alerts covering the point, nearby 911 fire/medical calls, `survival` (true = switch to survival mode), `topHazard` ([example](deploy/examples/alerts_active_downtown.json)) |
| `GET /api/alerts?bbox=w,s,e,n` | Alert areas as GeoJSON for the map |
| `GET /api/hazards` | Hazard keys, labels and the kinds of safe place for each |
| `POST /api/safe-places/nearest` `{lat, lng, hazard, limit}` | Best places to go for that hazard, nearest first ([example](deploy/examples/safe_places_nearest_earthquake.json)) |
| `GET /api/safe-places?bbox=` | All safe places in view |
| `GET /api/hazard-zones?bbox=&hazard=` | Official flood / landslide / liquefaction / tsunami / lahar zones |
| `POST /api/outlook` `{lat, lng}` | Calamities that may be coming near the point + exposure scores for that block ([example](deploy/examples/outlook_sodo.json)) |
| `GET /api/hazard-grid?hazard=flood&level=high&factors=false` | Worst and safest blocks for a hazard (use a bbox or `level=high`: the full grid is ~3 MB) |
| `POST /api/safe-areas` `{lat, lng, hazard}` | Where to go: nearest low-exposure blocks and suitable places |

Show "Not a replacement for 911 or official alerts" wherever survival mode appears.

## Disaster simulator

`GET /api/simulate/presets` returns six demo scenarios, each with a ready request body and a share hash
([example](deploy/examples/simulate_presets.json)). `POST /api/simulate` returns the severe and moderate
zones (GeoJSON), the person's status, a safe `destination`, a `route` that avoids the severe zone with
`nav.summary` ("Head north · 2.3 km · 30 min") and `steps`, and a `disclaimer` to show
([example](deploy/examples/simulate_tsunami_preset.json)).

## Freshness

`GET /api/data/status` gives the date of the crime data (`dataAsOf`) and when it last refreshed; show
"Data as of …" somewhere in the app. Crime data refreshes daily; the newest 14 days are left out because
reports are still arriving.

The team app that uses all of this is in [`frontend/`](../frontend/).
