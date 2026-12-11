# CrimeRadar demo UI (temporary)

**Replaced:** this stand-in is superseded by the team app in [`frontend/`](../frontend).
This stand-in is kept for reference and can still be run locally (below).

A map-first web app for showcase demos of the CrimeRadar API, while the team app in
[`frontend/`](../frontend) is being built. It is a **temporary stand-in**: when the team app lands, use
that instead. It calls the live API directly and has no backend of its own.

| Explore | Directions |
|---|---|
| ![Explore: block risk map](docs/explore.jpg) | ![Directions: three scored routes](docs/directions.jpg) |
| **Parking** | **Trip assistant** |
| ![Parking near Lumen Field](docs/parking.jpg) | ![Trip assistant with a follow-up](docs/assistant.jpg) |
| **Simulator** | |
| ![Simulator: wildfire scenario](docs/simulator.jpg) | |

## What it does, and which endpoints it uses

| View | What you see | API |
|---|---|---|
| Explore | 3D Seattle map with block risk for a lens (Walk / Park / Home), weekday or weekend and hour; flat blocks or 3D columns; "Play the day"; data window, redacted share and "a low score means fewer reports, not safe" | `GET /api/risk/heatmap`, `GET /api/risk/meta` |
| Directions | From / To with place search (Photon), walk or bike, leave now or at a time, fastest / balanced / safer. Up to 3 routes drawn green / orange / red with an inner stripe for the level of each stretch, cards R1-R3 with minutes, extra minutes, score, tags, reports along the route and a **Why?**; a better time to leave; data notes | `POST /api/routes` |
| Leave-at timeline | Chart and slider of crime exposure by departure time over the next 6 hours; "Use this time" re-plans the trip | `POST /api/routes/timeline` |
| Parking | P1-P3 near a destination for your arrival time and stay, with walk minutes, reason, evidence and the OpenStreetMap attribution | `POST /api/parking` |
| Trip assistant | Chat with follow-ups ("What if I leave at 11?", "By bike?"), the number checker badge, and the answer's routes, parking or area on the map | `POST /api/assistant`, `GET /api/assistant/status` |
| Alerts | Official alerts for your location, nearby incidents, feed freshness, the 72-hour outlook, the worst-to-safest hazard layer and official hazard zones | `POST /api/alerts/active`, `GET /api/alerts`, `GET /api/alerts/status`, `POST /api/outlook`, `GET /api/hazard-grid`, `GET /api/hazard-zones` |
| Safe places | Nearest suitable places for a hazard, "where to go" areas, places on the map | `GET /api/hazards`, `POST /api/safe-places/nearest`, `GET /api/safe-places`, `POST /api/safe-areas` |
| Survival mode | Turns on for a qualifying alert, from the Alerts view, or with **DEMO** (a fake alert marked DEMO that never leaves the browser): the map shows the way to the nearest safe place with a direction chip ("Head south-east · 430 m · 6 min"), the sheet has instructions, checklist and numbers | the safety endpoints above; walking route from the public OSRM foot server |
| Simulator (`simulator.html`) | Drop a simulated calamity and yourself on the map; presets and shareable links (the scenario lives in the URL hash) | `POST /api/simulate`, `GET /api/simulate/presets` |

Point queries are POSTs with JSON bodies, so coordinates never appear in a URL.

**Waking up the server.** The live API runs on a free plan that sleeps when idle; the first request can
take about a minute. The client retries network and gateway errors with backoff for up to about 110
seconds and shows "Waking up the server…" instead of an error.

## Run it

Needs Node 22.12 or newer.

```bash
cd demo-ui
npm ci
npm run dev          # http://localhost:5173 (main app) and /simulator.html
npm run build        # typecheck + production build into dist/ (both pages)
npm run preview      # serve the build on http://localhost:4173
```

The API base is `VITE_API_BASE` (default: the live API at `https://crimeradar-0dvf.onrender.com`). To use
a local backend, start it from the repo root and point the UI at it:

```bash
CRIMERADAR_DATA_DIR=$PWD/data .venv/bin/uvicorn --app-dir backend app.main:app --port 8000
VITE_API_BASE=http://localhost:8000 npm run dev      # in demo-ui/
```

If localhost connections time out on macOS (firewall prompts for some binaries), bind to the loopback
address: `npm run dev -- --host 127.0.0.1` or `npm run preview -- --host 127.0.0.1`.

## Host it on Render (free static site, no card)

Create a **Static Site** from the public repo with these settings:

| Setting | Value |
|---|---|
| Branch | the branch with `demo-ui/` |
| Root directory | (leave empty) |
| Build command | `cd demo-ui && npm ci && npm run build` |
| Publish directory | `demo-ui/dist` |
| Environment | `NODE_VERSION=22` (optional: `VITE_API_BASE` to use another API) |

Both pages are built: `/` (index.html) and `/simulator.html`. The app uses hash routes (`#/directions`),
so no rewrite rules are needed.

## Notes and limits

- Free and open source only, no API keys: OpenFreeMap tiles, AWS Terrain Tiles, Photon / Nominatim place
  search, the public OSRM foot server for survival routing, MapLibre GL, React and Vite.
- The older UI's neighborhood ranking depended on endpoints that no longer exist, so it was dropped
  rather than faked. Saved places, accounts and trip history were dropped too.
- Map data © OpenStreetMap contributors (ODbL), tiles by OpenFreeMap; crime data from the Seattle Police
  Department's open data. CrimeRadar is a decision aid, **not a replacement for 911 or official alerts**.

## Offline demo mode (saved answers)

For a showcase where the wifi or the free server might let you down, the app carries real answers saved
from the live API in `public/demo-data/` (about 5 MB): the scripted trip from Pike Place to Capitol Hill,
parking at Lumen Field, the three lenses, the assistant's route, area and parking questions, safe places,
the outlook and all six simulator presets.

- Open the page with **`?demo=1`** to use only the saved answers (a yellow banner says so).
- Without it, the app uses the live API and switches to the saved answers by itself if the API can't be
  reached after the wake-up wait; it goes back to live data as soon as the server answers.
- Re-record before a showcase: `python3 demo-ui/scripts/record_demo_data.py` (then rebuild).
