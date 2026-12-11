# CrimeRadar

**Seattle crime data, filtered for what you're doing and when.**

CrimeRadar suggests walking routes and parking spots using only the crimes that matter for that
activity, at that hour, and says what the data can't tell you. When something serious happens, it
switches to survival mode and guides you to a safe place.

- **Every day**, it compares up to three routes for the time you travel and recommends the safest
  *reasonable* one: never a long detour for a tiny gain, and every choice explained in one sentence.
- **Parking**, it ranks nearby lots by car break-ins during your stay, plus the walk to the door.
- **Ask in plain words**: "Is it safe to walk from Pike Place to Capitol Hill at 10pm?" The trip
  assistant answers, and a **number checker** makes sure every number in the answer came from the
  scoring API, not from the language model's imagination.
- **In an emergency** (earthquake, flood, tsunami, wildfire, chemical leak, an attack), it picks up
  official alerts and points you to the nearest suitable safe place.
- **Before it happens**, it watches free NASA, NOAA and USGS feeds for calamities that may be coming,
  and shows which areas are most and least exposed.

Everything runs on **free, open data and open-source software**. No paid APIs, no API keys.

**Try the live API:** [crimeradar-0dvf.onrender.com/docs](https://crimeradar-0dvf.onrender.com/docs)
(interactive docs; data freshness at [/api/data/status](https://crimeradar-0dvf.onrender.com/api/data/status)).
It runs on a free plan that sleeps when idle, so the first visit after a quiet spell takes about a minute.
**Open the app:** the team app from [frontend/](frontend/), hosted free on GitHub Pages
(add `?demo=1` for the saved answers, with no server). **Install it like an app:** on iPhone or iPad, open it in Safari and tap
Share, then Add to Home Screen; on Android, Chrome's menu, then Install app. The earlier stand-in UI is kept in [demo-ui/](demo-ui/).

| 84% of reports can't happen to someone walking | After 8pm, crimes against walkers cluster |
|---|---|
| ![Share of reports by lens](presentation/charts/01_lens_mix.png) | ![Walk-lens crimes after 8pm](presentation/charts/06_walk_night_map.png) |
| **1,000 simulated trips: when the route changes** | **Backtest: recommended routes passed fewer real crimes** |
| ![Route changes across 1,000 trips](backend/eval/output/01_route_changes.png) | ![Backtest of recommended vs fastest routes](backend/eval/output/02_backtest.png) |

> CrimeRadar is a decision aid, not a guarantee of safety, and not a replacement for 911 or
> official emergency alerts. Scores describe reported crime at a place and time; they must never be
> used to label a neighborhood or the people who live there.

---

## Contents

- [What CrimeRadar does](#what-crimeradar-does)
- [Does it work? The proof](#does-it-work-the-proof)
- [How it works](#how-it-works)
- [Data sources](#data-sources)
- [Models](#models)
- [Run it locally](#run-it-locally)
- [Repository layout and who owns what](#repository-layout-and-who-owns-what)
- [API](#api)
- [Principles and honest limits](#principles-and-honest-limits)
- [Skills this project shows](#skills-this-project-shows)
- [Team](#team)

---

## What CrimeRadar does

### 1. Lenses: only the crimes that matter for what you're doing

A raw crime map is mostly parked cars and buildings: 84% of reports can't happen to someone walking.
CrimeRadar sorts every offense into a **lens** ([transform/seeds/offense_lenses.csv](transform/seeds/offense_lenses.csv)):

| Lens | Counts | Peak hour |
|---|---|---|
| **Walk** | robbery, assault, purse-snatching, pickpocketing, sexual offenses, kidnapping | 8pm |
| **Park** | theft from a car, car theft, stolen car parts | 6pm |
| **Home** | burglary | 4am |

Each lens peaks at a different hour, so the map, the routes and the parking advice change with the
lens and the time you choose.

### 2. Routes: the safest reasonable way, for the time you travel

`POST /api/routes` returns up to three walking or cycling routes (R1 to R3), each scored for the
moment you will pass each block, not for the day as a whole.

- **Recommended, fastest and most exposed** are tagged, and the recommended route comes first.
- **A real reason** for the pick, for example: *"This walking route adds 2 min to the fastest option
  (14 min instead of 12 min) and has 31% lower crime exposure."*
- **Detour rules:** a slower route is recommended only if it fits your time limit (walking: the smaller
  of 25% or 5 extra minutes) and cuts exposure by at least 15%. Presets: fastest, balanced, safer.
- **A route built to avoid hot blocks:** besides the usual alternatives, CrimeRadar asks the routing
  engine for a detour around the riskiest blocks of the fastest route, so there is a real lower-risk
  option to compare.
- **Evidence:** how many walker crimes were actually reported within 60 m of each route in the last
  12 months, on the same kind of day and within an hour of when you would pass, and the most common
  types.
- **Red, orange and green sections** for the map, and a "leave later" hint when leaving within three
  hours would cut exposure by 20% or more.

### 3. Leave-at slider and heatmap

- `POST /api/routes/timeline`: how each route's exposure changes if you leave later, for the time
  slider.
- `GET /api/risk/heatmap`: block-level risk for any lens, weekday or weekend, and hour.
- `GET /api/risk/meta`: lens labels, level thresholds, the data window and how much the city redacts,
  for honest labels in the app.

### 4. Parking: where your car is least likely to be broken into

`POST /api/parking` ranks public lots near your destination (from OpenStreetMap) by car break-ins and
thefts during the hours you'll be parked, plus the walk from the lot to the door at that hour. For
example, near Lumen Field on a Saturday evening: *"Surface lot, 140 m west: 75% fewer car break-in and
theft reports than the average spot within 600 m at this time, 2 min walk."* With no mapped lots
nearby, it ranks street blocks instead.

### 5. Trip assistant, with a number checker

`POST /api/assistant` answers trip questions in plain words:

- *"Walk from Pike Place to Capitol Hill at 10pm?"*, then *"What if I leave at 7?"*, *"By bike?"*
- *"When should I leave for Volunteer Park?"*, *"How is Pioneer Square at night?"*,
  *"Where should I park near Lumen Field?"*

How it stays honest:

1. Rules (and, when needed, a local language model) read the question; place names are looked up in a
   built-in Seattle list, then in Photon (OpenStreetMap search). Only the place name is sent, never your
   location.
2. The **scoring API** produces every number: minutes, percentages, report counts, times.
3. A **free local model** (Qwen3 4B in [Ollama](https://ollama.com), on the server, nothing sent to an
   AI company) writes a short answer using only those facts.
4. The **number checker** pulls every number, percent, distance, clock time and route name out of the
   answer and looks for it among the facts. It also blocks stigmatizing or overclaiming wording such as
   "dangerous area" or "40% safer".
5. If the draft fails, the model rewrites it once with the problems listed; if it fails again, a
   template answer built only from facts is shown. Every response says which writer was used and what
   the checker found.

Without a model, templates write every answer, so the assistant always works.

### 6. Survival mode: alerts, safe places and hazard zones

- **Official alerts** from the National Weather Service, USGS earthquakes, FEMA IPAWS (Wireless
  Emergency Alerts) and Seattle Fire 911 dispatches, refreshed in the background
  (`POST /api/alerts/active` for where you are).
- **A hazard classifier** labels alert text that has no official event code (flood, earthquake,
  attack and so on) and its severity.
- **Safe places** matched to the hazard: emergency hubs and assembly points for an earthquake, high
  ground for a tsunami, underground stations for an air raid (349 places from the City of Seattle and
  OpenStreetMap).
- **Official hazard zones**: FEMA flood zones, Seattle landslide and liquefaction areas, Washington DNR
  tsunami inundation and the USGS Mount Rainier lahar zone (2,815 polygons).

### 7. Hazard outlook: what may be coming, and where is safest

- Free feeds are watched in the background for calamities that may be coming: NASA EONET, GDACS
  (UN / European Commission), tsunami.gov, NOAA storm, rainfall and river outlooks, the NWS, USGS and
  Open-Meteo forecasts and air quality.
- `POST /api/outlook` says what may be coming near you; `GET /api/outlook/areas` draws the affected
  areas.
- Every Seattle block has an exposure score (0 to 100) for tsunami, flood, earthquake and volcano,
  from official hazard zones and elevation: `GET /api/hazard-grid` shows the worst and safest areas.
- `POST /api/safe-areas` tells you where to go: the nearest low-exposure blocks and suitable safe
  places.

### 8. Disaster simulator: a digital twin for demos

`POST /api/simulate`: choose where you are, where a calamity happens and how big it is (an earthquake,
tsunami, flood, wildfire with wind, chemical leak or air raid). The simulator draws the severe and
moderate zones, says whether you are inside them, picks a suitable safe place, and routes you there
avoiding the severe zone, with step-by-step guidance such as *"Head southeast · 430 m · 6 min"*.
`GET /api/simulate/presets` has six ready-made demo scenarios, and every scenario has a share link.
Results are labeled as simulations: explainable rules of thumb, not official hazard modelling.

### 9. Live crime alerts: reports from users and Seattle's 911 dispatches

- **Report a crime** (the button beside Help): what happened, where (your location or a tap on the map), a photo,
  whether others should avoid the spot, and what happened in your own words. Every user sees it for 24 hours,
  marked unverified. Photos lose their GPS and camera metadata; three "not accurate" marks hide a report.
- **Live 911:** Seattle Fire's real-time 911 dispatches (every 5 minutes: fires, crashes, rescues, gas leaks and
  "scenes of violence") and Seattle Police 911 crime calls (the city publishes these a few days late). Medical calls
  and calls about homes or people in crisis are never shown. Nobody can hear 911 calls: these are the city's text logs.
- **Alerts for everyone:** the app checks the live feed every 30 seconds and alerts you to new crimes near you.
  The Alerts screen lists crime alerts first, then calamity alerts.
- **Routes change:** `POST /api/routes` asks for a route around every crime of the last 3 hours and moves the
  recommendation off any route that passes one. During a trip, a crime reported on the road ahead re-routes you.
- **Demo sign-in:** the app opens on a sign-in page with the demo account filled in. There are no server accounts.

On a free host without a persistent disk, user reports last until the server restarts.

---

## Does it work? The proof

**The data** (Nov 2025 to Oct 2026; `make charts` redraws these):

- 84% of reports are crimes that can't happen to someone walking; 16% can (the walk lens).
- Each lens peaks at a different hour: walk 8pm, park 6pm, home (burglary) 4am.
- Walker crimes run 38% higher on weekend nights than weeknights.
- Only 57% of reports are filed within a day of the crime, and 91% within 14 days.
- The city hides the location of about 15% of reports (40% of walk-lens crimes) to protect victims.

**1,000 simulated trips** (walking and cycling, all hours, real streets, local routing;
[backend/eval/output/RESULTS.md](backend/eval/output/RESULTS.md)):

| Question | Answer |
|---|---|
| How often does the recommendation differ from the fastest route? | 30% of trips |
| How much exposure does that save? | 40% on those trips (median 36%) |
| What does it cost? | 1.5 extra minutes on those trips, 5 at most |
| **Backtest:** with a model built only from data before Nov 2025, did recommended routes pass fewer *real* walker crimes over the next 12 months? | **Yes: 36% fewer** (95% CI 22% to 48%) on the trips where the route changed |
| Does the model rank risk sensibly? | Spearman 0.57 between predicted exposure and future crimes |
| Is it fair? | Detours are spread out (no neighborhood's share of route length moves more than 0.3 points), and trips starting in high-crime neighborhoods pay no extra minutes. **But they get less relief**: there is often no lower-crime street within the time limit. We report this plainly. |

---

## How it works

```mermaid
flowchart LR
    SPD["Seattle Police API<br/>data.seattle.gov"] -->|"daily: last 90 days<br/>weekly: full refresh"| BRONZE[("Bronze<br/>raw Parquet")]
    BRONZE -->|"dbt staging"| SILVER["Silver<br/>typed, cleaned, lenses"]
    SILVER -->|"dbt marts"| GOLD[("Gold<br/>DuckDB warehouse")]
    GOLD --> TABLEAU["Tableau CSVs"]
    GOLD --> CHARTS["Slide charts"]
    GOLD -->|"incidents.parquet"| API["FastAPI backend<br/>risk model, routes, parking,<br/>assistant, survival mode"]
    OSM["OpenStreetMap + Seattle open data<br/>safe places, parking, hazard zones"] -->|"build scripts"| API
    FEEDS["NWS, USGS, FEMA IPAWS,<br/>Seattle Fire 911"] -->|"background refresh"| API
    OUTLOOK["NASA EONET, GDACS, tsunami.gov,<br/>NOAA, Open-Meteo"] -->|"background refresh"| API
    TERRAIN["AWS Terrain Tiles"] -->|"build script"| API
    ROUTING["OSRM + Valhalla routing<br/>Photon search"] <--> API
    LLM["Ollama (local model)"] <--> API
    API -->|"JSON /api/..."| WEB["React + MapLibre app"]
    CRON["GitHub Actions<br/>every day 17:30 UTC"] -.->|"runs"| SPD
```

| Layer | Choice |
|---|---|
| Data pipeline | Python, Socrata API with paging and retries, dbt + DuckDB, Parquet, pytest, GitHub Actions |
| Backend | Python 3.12, FastAPI, DuckDB, NumPy, shapely, httpx; **no database server**: data files load into memory at startup |
| Risk model | Per-block incidents per year x hour-of-week pattern, per lens, on a ~220 m grid ([details](#models)) |
| AI | Qwen3 4B in Ollama (local, free) with JSON-constrained output; scikit-learn classifier for alerts |
| Routing and search | OSRM and Valhalla (FOSSGIS community servers, or self-hosted with Docker), Photon (komoot) |
| Frontend | React, TypeScript, Vite, plain CSS, MapLibre GL JS, OpenFreeMap tiles (3D columns with MapLibre, no deck.gl) |
| Hosting (free, no card) | Backend: Render free web service, data published daily by GitHub Actions to a GitHub Release. Frontend: Vercel Hobby or Cloudflare Pages |

**The data pipeline in detail** ([docs/data-pipeline.md](docs/data-pipeline.md)):

- **Ingest** (`pipeline/ingest.py`): the city replaces its whole dataset every day, so there is no
  "changed since yesterday" query. Each run re-downloads every row whose offense or report date is in
  the last 90 days (catching late reports and corrections), and once a week it re-downloads all
  history. History starts on Jan 1 two years ago: about 229,000 rows, a 10 MB file.
- **Transform** (`transform/`, dbt + DuckDB): bronze → silver → gold, with 30 data tests.
- **Export** (`pipeline/export.py`): CSVs for Tableau and Parquet files for the backend
  ([data contract](docs/data-contract.md)).
- **Charts** (`pipeline/charts.py`): six slide-ready charts in `presentation/charts/`.

**Always the latest data:**
- The Seattle Police Department republishes its crime data once a day on data.seattle.gov (around
  16:00 UTC); there is no live feed of individual crime reports, so daily is as fresh as it gets.
- Every day at 18:00 UTC a GitHub Actions workflow runs the pipeline above (ingest, dbt build with
  its tests, export) and publishes the result to the GitHub Release `data-latest`. Each run downloads
  only the last 90 days (everything once a week). The hosted API downloads those files whenever it
  starts and checks for newer ones every hour; if anything fails, the previous data keeps being served.
  (A server with its own disk can instead run the pipeline itself: `CRIMERADAR_AUTO_REFRESH=1`.)
- The risk model rebuilds itself as soon as new files appear, using every report up to 14 days before
  the city's publish date (newer days are still filling in), so routes, parking, the assistant and the
  heatmap always reflect the newest complete data. `GET /api/data/status` shows the data date, the
  last run and the next one.
- Real-time incidents come from Seattle Fire 911 dispatches and the alert feeds, refreshed every few
  minutes. The GitHub Actions workflow still refreshes the data daily for the charts and Tableau.

**Privacy:**
- Locations travel in request bodies, never in URLs, and the access log redacts coordinates.
- Nothing about a trip or a question is stored; follow-up questions work because the app sends the
  previous answer's context back.
- The language model runs on our server; no question goes to an AI company.

---

## Data sources

All free and open.

| Data | Source | Used for |
|---|---|---|
| Crime reports since Jan 1 two years ago | [Seattle Police Department, SPD Crime Data](https://data.seattle.gov/d/tazs-3rd5) | Lenses, charts, risk model, routes, parking |
| Weather and hazard alerts | [National Weather Service API](https://www.weather.gov/documentation/services-web-api) | Survival mode |
| Earthquakes | [USGS real-time feeds](https://earthquake.usgs.gov/earthquakes/feed/) | Survival mode |
| Wireless Emergency Alerts archive | [FEMA OpenFEMA IPAWS](https://www.fema.gov/openfema-data-page/ipaws-archived-alerts-v1) | Live alerts; hazard classifier training |
| Real-time 911 dispatches | [Seattle Fire Real Time 911](https://data.seattle.gov/d/kzjm-xkqj) | Nearby incidents |
| Safe places, parking | City of Seattle open data (emergency hubs, fire, police, hospitals, community centres); © [OpenStreetMap](https://www.openstreetmap.org/copyright) contributors (ODbL) | Safe places, parking search |
| Hazard zones | FEMA National Flood Hazard Layer; Seattle Environmentally Critical Areas; Washington DNR tsunami inundation; USGS Mount Rainier lahar | Survival mode |
| Natural events, global disasters | [NASA EONET](https://eonet.gsfc.nasa.gov/), [GDACS](https://www.gdacs.org/) | Outlook |
| Tsunami messages; storm, rainfall and river outlooks | [tsunami.gov](https://www.tsunami.gov/), NOAA SPC, WPC and NWPS | Outlook |
| Forecasts, air quality | [Open-Meteo](https://open-meteo.com/) (free for non-commercial use) | Outlook |
| Elevation | [AWS Terrain Tiles](https://registry.opendata.aws/terrain-tiles/) (Mapzen) | Exposure scores, high ground, simulator |
| Routing, search | [OSRM](https://project-osrm.org/) and [Valhalla](https://github.com/valhalla/valhalla) (FOSSGIS servers), [Photon](https://photon.komoot.io/) | Routes, place names |
| Map pictures | [OpenFreeMap](https://openfreemap.org/), OpenMapTiles, © [OpenStreetMap](https://www.openstreetmap.org/copyright) contributors (ODbL) | Frontend map |
| Type | Fraunces and Atkinson Hyperlegible Next, from [Fontsource](https://fontsource.org/) (SIL Open Font License 1.1) | Frontend |

---

## Models

**Crime risk model** (`backend/app/scoring/riskmodel.py`, model version `grid-lens-v1`). For each lens:

1. **Where:** located incidents per year in each ~220 m x 225 m block over the last two full years,
   lightly blurred with the 8 neighbouring blocks (the city snaps locations to the block).
2. **When:** the city-wide share of that lens's incidents in each weekday or weekend hour, from reports
   with a known time. A block with enough reports of its own gets its own hourly pattern, pulled toward
   the city's.
3. **Intensity** = incidents per year in the block x how much busier that hour is than an average hour.

The model uses the two years ending 14 days before the city's latest publish date and rebuilds itself
after every daily refresh. Route exposure is the sum over 25 m steps of (step length x intensity of the block at the time you
reach it). Levels: elevated from the 75th percentile of block-hours, high from the 95th. When the data
team's segment model (`risk_by_segment_hour.parquet`) is ready, it can replace steps 1 to 3 behind the
same interface.

**Hazard classifier** (`backend/ml/hazard/`, [model card](backend/ml/hazard/MODEL_CARD.md)).
- Reads emergency messages with no official event code and returns the kind of calamity and its
  severity.
- Trained on about 58,000 real FEMA IPAWS alerts with TF-IDF features and a calibrated linear SVM:
  macro-F1 0.69 on alerts from 2023 onward, against 0.44 for keyword matching.
- Clear terms decide rare hazards ("aftershock", "eruption", "air raid"); text with no emergency words
  returns "other" instead of a guess; an official event code always wins.

**Hazard exposure scores** (`backend/app/hazard_exposure.py`, built by `backend/scripts/build_outlook_grid.py`):
a transparent formula from official hazard-zone overlap and elevation for every ~220 m block. It is a
relative score from 0 to 100, not a probability.

**Trip assistant** (`backend/app/assistant/`): rules + Qwen3 4B for understanding, the scoring API for
every number, the number checker for every answer. See [feature 5](#5-trip-assistant-with-a-number-checker).

---

## Run it locally

**Data pipeline** (no account or key needed; optional settings in `.env.example`):

```bash
make setup      # once: creates .venv and installs everything
make refresh    # download, build, test, export and draw charts (about 3 minutes the first time)
make test       # Python tests + a dbt build on synthetic data
make docs       # dbt docs with the lineage graph at http://localhost:8080
```

**Backend** (after `make refresh`):

```bash
.venv/bin/pip install -r backend/requirements.txt
.venv/bin/python backend/scripts/build_safe_places.py     # safe places + parking (OpenStreetMap)
.venv/bin/python backend/scripts/build_hazard_zones.py    # official hazard zones
.venv/bin/python backend/scripts/build_outlook_grid.py    # elevation + hazard exposure per block
.venv/bin/uvicorn --app-dir backend app.main:app --reload # API docs at http://localhost:8000/docs
.venv/bin/python -m pytest -q backend                     # offline tests
```

Optional:
- **Trip assistant with a model:** install [Ollama](https://ollama.com) and run `ollama pull qwen3:4b`.
  Without it, templates write the answers.
- **Hazard classifier:** train it with `backend/ml/hazard/train_hazard_model.py`; until then
  `/api/hazard/*` answers 503 and alerts fall back to official codes.
- **Local routing for heavy use** (the 1,000-trip simulation): `backend/routing/docker-compose.yml`
  runs OSRM and Valhalla on a Seattle OpenStreetMap extract.

More in [backend/README.md](backend/README.md).

**Frontend** (uses the hosted API, so it needs no backend and no data):

```bash
cd frontend
npm ci
npm run dev                    # http://localhost:5173 (add ?demo=1 for saved answers)
npm test && npm run build      # unit tests, typecheck and production build
```

To use a local backend, run `VITE_API_BASE=http://localhost:8000 npm run dev`. More in [frontend/README.md](frontend/README.md).

---

## Repository layout and who owns what

| Folder | Owner | What lives there |
| --- | --- | --- |
| `pipeline/`, `transform/`, `presentation/` | A: data and ML | Ingestion, dbt models, exports, charts, the risk model |
| `backend/` | B: backend and AI | Scoring API, parking, AI trip assistant and number checker, trip simulation, survival mode |
| `frontend/` | C: frontend and product | The app: map, time card with the Day Dial, lens keys, route cards, parking, trip assistant, Walk with me ([README](frontend/README.md)) |
| `docs/` | everyone | Pipeline design, [data contract](docs/data-contract.md), [Tableau guide](docs/tableau.md) |

```
backend/
  app/
    scoring/      risk model, routing client, detour rules, trip planning, parking
    assistant/    question parsing, place lookup, local model, facts, number checker, writer
    routers/      the API endpoints
    geodata.py    safe places, parking lots and hazard zones in memory
    alerts_*.py   alert feeds, background refresher, survival-mode rules
    outlook_*.py  outlook feeds, threshold rules, background refresher
    simulation/   disaster simulator: hazard models, guidance, danger-aware routes, terrain
    hazard_*.py   hazard classifier and the shared hazard list
  scripts/        build safe places, parking, hazard zones and the per-block exposure grid
  ml/hazard/      classifier training code and model card
  eval/           the 1,000-trip simulation and its results
  routing/        self-hosted OSRM + Valhalla (Docker)
  deploy/         Render image, data publishing, full Docker image
  tests/          offline tests with synthetic data
```

**Working together:** a branch and a pull request for every change, reviewed by one teammate. CI
runs the tests on every pull request. Never commit `.env` or anything in `data/`.

---

## API

Interactive docs at `/docs` when the backend runs. All paths start with `/api`.

| Method and path | What it returns |
|---|---|
| `POST /routes` | Up to 3 routes scored for the departure time, the recommended one first, with reasons, evidence and map sections |
| `POST /routes/timeline` | Exposure of each route for later departures (time slider) |
| `GET /risk/heatmap?lens=&dayType=&hour=` | Block-level risk as GeoJSON |
| `GET /risk/meta` | Lenses, thresholds, data window, redaction shares |
| `POST /parking` | Parking spots ranked for your stay |
| `POST /assistant` | The trip assistant's answer, the facts behind it and the number checker's result |
| `POST /alerts/active` | Official alerts and nearby 911 incidents for a point, and whether survival mode should start |
| `GET /live` | User crime reports, live Seattle Fire 911 dispatches and recent SPD 911 crime calls, for the whole city |
| `POST /reports` · `GET /reports` · `GET /reports/{id}/photo` | Report a crime · the reports of the last 24 hours · a report's photo |
| `POST /reports/{id}/flag` · `POST /reports/{id}/remove` | Mark a report as not accurate · remove your own report |
| `GET /alerts?bbox=` · `GET /alerts/status` | Alerts on the map · feed health |
| `POST /hazard/classify` · `GET /hazard/model` | Hazard type and severity for alert text · model info |
| `GET /hazards` | Hazards and the kinds of safe place for each |
| `GET /safe-places?bbox=` · `POST /safe-places/nearest` | Safe places on the map · the best ones for a hazard near you |
| `GET /hazard-zones?bbox=&hazard=` | Official hazard zones as GeoJSON |
| `POST /outlook` · `GET /outlook/areas?bbox=` · `GET /outlook/sources` | Calamities that may be coming near you · their areas · feed health |
| `GET /hazard-grid?hazard=` · `POST /safe-areas` | Worst and safest blocks for a hazard · where to go from where you are |
| `POST /simulate` · `GET /simulate/presets` | A simulated calamity with zones, a safe place and a route · demo scenarios |
| `GET /health` · `GET /data/status` | Status and loaded files · data date, last and next daily refresh |

---

## Principles and honest limits

- **Safest reasonable route.** No detour beyond your time limit, detours only for a meaningful gain,
  and always a reason.
- **Honest data:**
  - Police data shows *reported* crime, not all crime, and partly reflects where police patrol.
  - The city hides the location of about 40% of walk-lens crimes to protect victims, so they are not
    on the map or in the scores.
  - Reports from the last 14 days are still arriving, so they are not used.
  - A low score means fewer reports, not that a place is safe. Every answer carries these notes.
- **Fair.** Scores describe routes at a time, never neighborhoods or the people in them; the assistant
  blocks wording that does otherwise, and the simulation reports who benefits less.
- **Private.** Locations are used only for the request in hand, never stored or logged.
- **Not a replacement** for 911, Wireless Emergency Alerts or instructions from authorities.

---

## Skills this project shows

Incremental ELT with API paging and retries · medallion architecture (bronze, silver, gold) · dbt
models, seeds, macros, tests and lineage docs · DuckDB and Parquet · data quality testing with dbt
and pytest · CI and scheduled pipelines with GitHub Actions · data storytelling with matplotlib and
Tableau · REST API design with FastAPI · spatial analysis with shapely · routing with OSRM and
Valhalla · explainable risk scoring · a backtest and fairness audit · grounding a local language model
with a number checker · text classification with scikit-learn · Docker · handling sensitive data
responsibly (redaction, reporting delays, honest labels, no location logging) · a React and TypeScript
app on MapLibre with WCAG-checked colors and keyboard use.

---

## Team

Trevor Kkaaya.
