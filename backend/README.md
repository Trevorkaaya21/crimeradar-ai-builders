# Backend (team member B)

The scoring API: route options, trade-offs, parking search, and the AI trip assistant with its
number checker. Planned stack: FastAPI, pytest, Docker, hosted on Render's free tier.

## Data you get from the pipeline

Run `make refresh` from the repo root (or download the `crimeradar-data` artifact from the latest
"Daily data refresh" run), then read the Parquet files in `data/exports/app/`.
Their columns are listed in [docs/data-contract.md](../docs/data-contract.md).

## Alerts and hazard classifier

Official alerts and survival mode for a location, and a classifier for emergency text that has no
official code. No database: alerts live in memory in the API process.

| Method | Path | What it returns |
| --- | --- | --- |
| POST | `/api/alerts/active` | Body `{"lat": .., "lng": ..}`: alerts covering the point (most severe first), Seattle Fire incidents within 1 km in the last 2 hours, `survival` and `topHazard` |
| GET | `/api/alerts?bbox=west,south,east,north` | Active alerts in the box as GeoJSON (polygons, or epicenter points for earthquakes) |
| GET | `/api/alerts/status` | Per feed: last attempt, last success, last error, items in the last fetch, active and stored counts |
| POST | `/api/hazard/classify` | Body `{"text": ".."}`: hazard, confidence, CAP severity and which layer decided (`model`, `rules` or `abstain`) |
| GET | `/api/hazard/model` | Model version, training date, threshold and test metrics |

The point query is a POST so coordinates never appear in a URL or the access log. Request text sent
to the classifier is never logged or stored.

**How it runs.** Starting the app (`.venv/bin/uvicorn --app-dir backend app.main:app`) starts a
background refresher: USGS every minute, NWS every 2 minutes, Seattle Fire every 5 minutes and IPAWS
every hour; a failing feed backs off up to 30 minutes and shows its error in `/api/alerts/status`.
After each successful fetch the store is saved to `data/backend/alerts_snapshot.json`, and the next
start loads it, so a restart has alerts before the first fetch finishes. With `CRIMERADAR_OFFLINE=1`
(set in every test) the refresher never starts and nothing calls the network. To fetch everything
once and write the snapshot: `PYTHONPATH=backend .venv/bin/python -m app.alerts_store`.

Survival mode is on when an alert covering the point is Severe or Extreme, Immediate or Expected,
and a real (Actual) message. Each alert's hazard comes from its EAS/SAME code or NWS event name
(`app/hazard_taxonomy.py`); only alerts without a usable code fall back to the classifier, and only
when it is at least 50% confident.

**Sources** (free, no keys; requests send only the project User-Agent):

- National Weather Service API, `api.weather.gov` (active alerts for WA, plus zone shapes). US
  government work, public domain.
- USGS earthquake feed, M2.5+ in the past day. Public domain; credit the U.S. Geological Survey.
- FEMA OpenFEMA `IpawsArchivedAlerts` (alerts sent through IPAWS, archived with a delay). "This
  product uses the Federal Emergency Management Agency's OpenFEMA API, but is not endorsed by FEMA."
- Seattle Fire Real-Time 911 Dispatch (`data.seattle.gov`, dataset `kzjm-xkqj`), City of Seattle
  open data. Medical, test and admin calls are never shown.

**The classifier model.** `ml/hazard/output/hazard_model.joblib` (about 65 MB) is git-ignored. Put a
trained copy there, point `HAZARD_MODEL_PATH` at one, or set `HAZARD_MODEL_URL` to have the API
download it on first use (never in offline mode). Without it the hazard endpoints answer 503 and
uncoded alerts get hazard `other`. Loading it takes a few seconds and a few hundred MB of memory.
What it was trained on, how well it does and where it fails: [ml/hazard/MODEL_CARD.md](ml/hazard/MODEL_CARD.md).

**Retraining**, from the repo root (needs the root requirements for pandas; about 60,000 messages):

```bash
SSL_CERT_FILE=$(.venv/bin/python -m certifi) .venv/bin/python backend/ml/hazard/fetch_ipaws.py  # to data/ipaws/
.venv/bin/python backend/ml/hazard/train_hazard_model.py  # writes ml/hazard/output/
```

Commit the new `metrics.json` with any change to the model; never commit the `.joblib`. Load the model
with the same scikit-learn version it was trained with (see `metrics.json`).

## Safe places, hazard zones and parking data

Survival mode and the scoring API read four files that the backend builds itself into
`data/backend/` (`config.backend_data()`, git-ignored, never committed). `app/geodata.py` loads them
once, reloads them when they change, and holds the query helpers (places near a point or in a box,
nearest suitable places for a hazard, parking near a point, hazard zones at a point, along a line or
in a box, zone footprints). Its docstring is the file contract: columns, CRS (WGS84 lon/lat) and the
rules below.

### Build

Both scripts need the network (free public services, no keys); tests never do.

```bash
export CRIMERADAR_DATA_DIR=$PWD/data            # or wherever the shared data folder is
.venv/bin/python backend/scripts/build_safe_places.py    # ~1 min: safe places + parking
.venv/bin/python backend/scripts/build_hazard_zones.py   # ~2 min: hazard zones + footprints
```

| File | What | Built by |
| --- | --- | --- |
| `safe_places.parquet` | shelters, hubs, hospitals, police, fire stations, community centres, underground stations, ... (points) | `build_safe_places.py` |
| `parking.parquet` | public OSM parking lots: name, parking type, capacity, fee, access (points; areas as centers) | `build_safe_places.py` |
| `hazard_zones.parquet` | official hazard-zone polygons (GeoParquet, WKB MultiPolygon, ~2 m simplified) | `build_hazard_zones.py` |
| `hazard_zone_footprints.parquet` | one dissolved outline per zone kind (~10 m) | `build_hazard_zones.py` |
| `sources.json` | every source with its licence, attribution, status, count and fetch time | both |

When a source fails, the script keeps that source's rows from the previous build and exits with code 2.
Overpass mirrors are tried in order (`--overpass-url` overrides them); `--bbox` builds another area.

### Rules

- OSM tags: hospitals without an emergency department, private or military places, bus, picnic and
  weather shelters, and non-public bunkers are skipped. Underground stations are rail stations with
  `station=subway`, `location=underground`, a negative `level` (not `layer`) or a name in
  `scripts/underground_stations.csv`; monorail and funicular stations never count.
- `social_shelter` (homeless and supportive housing) is never offered as a disaster refuge: it is
  shown only when asked for by name.
- An OSM place is hidden when an official place of the same kind (assembly points and emergency hubs
  count as one) is within 150 m.
- Nearest places: within 2 km the hazard's better-ranked kinds win (`HAZARD_PLACE_KINDS`), then
  distance; further places follow by distance. Distances are straight-line.
- Parking: `amenity=parking` with `parking` = surface, multi-storey, underground or untagged; lots with
  `access=private` or `access=no` are skipped.

### Endpoints

| Method and path | What |
| --- | --- |
| `GET /api/hazards` | hazard keys, labels and suitable place kinds, best first |
| `GET /api/safe-places?bbox=w,s,e,n&kinds=` | GeoJSON points in the box (at most 2000, closest to the center first) |
| `POST /api/safe-places/nearest` | body `{"lat", "lng", "hazard", "kinds", "limit"}`; `Cache-Control: no-store`, so the location never appears in a URL or a cache |
| `GET /api/hazard-zones?bbox=&hazard=&kind=` | simplified (~5 m) zone polygons as GeoJSON, low to high level |

Every response carries `attribution` (one display line) and `sources` (licence per source). The two
data endpoints answer 503 until the files are built.

### Sources, licences and required attribution

| Data | Source | Licence | Attribution to show |
| --- | --- | --- | --- |
| Safe places, parking | OpenStreetMap via the Overpass API | ODbL 1.0 | "© OpenStreetMap contributors" with a link to openstreetmap.org/copyright, wherever places or parking are shown |
| Emergency hubs, fire stations, police precincts, hospitals, community centres | City of Seattle open GIS (ArcGIS) | City of Seattle Open Data Policy, as is | "City of Seattle Open Data" |
| Tsunami inundation (Seattle Fault M7.5, Cascadia M9 L1) | Washington Geological Survey (WA DNR), published by the City of Seattle | public data, as is | "Washington Geological Survey (WA DNR), via City of Seattle Open Data" |
| Liquefaction, known and potential landslides, steep slopes, flood-prone areas | City of Seattle Environmentally Critical Areas | City of Seattle Open Data Policy, as is | "City of Seattle Open Data" |
| 1 % and 0.2 % annual-chance flood zones | FEMA National Flood Hazard Layer | US public domain | "FEMA National Flood Hazard Layer" |
| Mount Rainier lahar and post-lahar sediment zones | USGS, compiled by the Washington Geological Survey, published by the City of Seattle | US public domain / public data | "USGS and Washington Geological Survey, via City of Seattle Open Data" |

Hazard zones are for preparedness, not official warnings; the app must say so and point to official
alerts and evacuation routes.

## Local routing

The app calls free routing servers: OSRM for the fastest route and alternatives, Valhalla for the
"safer detour" that avoids the riskiest blocks. The public FOSSGIS servers are fine for a few
requests; for heavy use (the trip simulation) run them locally with Docker, on a Seattle
OpenStreetMap extract from [BBBike](https://download.bbbike.org/osm/bbbike/Seattle/) (about 70 MB,
updated weekly; data © OpenStreetMap contributors, ODbL). Everything lands in `data/routing/`,
which is git-ignored.

```bash
./backend/routing/fetch_osm.sh                               # once: download the extract
docker compose -f backend/routing/docker-compose.yml up -d   # first start builds the graphs (~3 min)
export OSRM_URL=http://localhost:5050 VALHALLA_URL=http://localhost:8002
docker compose -f backend/routing/docker-compose.yml down    # stop
```

This starts OSRM with the foot and bicycle profiles behind one nginx address that keeps the public
server's paths (`/routed-foot/...`, `/routed-bike/...`), and Valhalla on port 8002. It uses about
1.2 GB of memory (graph builds peak higher). To use a Geofabrik extract instead, set `SEATTLE_PBF_URL` (a Washington extract
works but is bigger and slower to build). Run `./backend/routing/fetch_osm.sh --refresh` and
delete `data/routing/osrm-*` and `data/routing/valhalla/valhalla_tiles*` to rebuild with new map data.

## 1,000-trip simulation

`backend/eval/trip_simulation.py` checks that the route scoring actually helps. It samples 1,000
synthetic trips between Seattle blocks with regular report activity (80% walking 0.5 to 3 km, 20%
cycling 1 to 5 km, all hours, weekdays and weekends), runs the real `plan_trip` on each (balanced,
walk lens), and then:

- **Backtest:** rebuilds the risk model from data before the analysis window start
  (`RiskModel(history_end=...)`), plans the same trips with it, and counts the walk-lens crimes that
  actually happened in the next 12 months within 60 m of each route, on the same kind of day and
  within an hour of when the traveller passes. Recommended vs fastest, with bootstrap intervals.
- **Fairness:** which neighborhoods recommended routes avoid, whether detours concentrate on a few,
  and whether trips from high-crime neighborhoods pay more extra minutes.

```bash
export CRIMERADAR_DATA_DIR=/path/to/data OSRM_URL=http://localhost:5050 VALHALLA_URL=http://localhost:8002
.venv/bin/python backend/eval/trip_simulation.py --trips 1000 --seed 42 --workers 8   # ~20 s locally
```

The same seed gives the same trips and results. Outputs go to `backend/eval/output/`: `summary.json`,
`RESULTS.md` (findings, method and limitations), `trips.csv`, `sample.csv` and four slide charts
(1920x1080 PNG and SVG). Without local servers it falls back to the public ones, throttled to one
request per second on one worker (about an hour), and runs without the safer detour if Valhalla
does not answer.

**Latest results** (seed 42, local OSRM and Valhalla, data to Nov 2026;
[full write-up](eval/output/RESULTS.md)):

- The recommendation changed on **30%** of trips. Crime exposure fell **12%** per trip on average
  (**40%** when the route changed) for **0.5** extra minutes per trip (**1.6** when it changed, at most 5).
- **Backtest:** where the pre-November-2025 model changed the route, the recommended route passed
  **36% fewer** real walker crimes over the following year (0.99 vs 1.54 per trip; 95% CI 22% to 48%
  fewer). Predicted exposure and actual future crimes correlate well (Spearman 0.57).
- **Fairness:** detours move little route length (46 km of about 2,500) and spread over many
  neighborhoods, and trips from high-crime neighborhoods pay no more time. But they keep more of their
  risk: 79% of their high-risk trips stay high-risk after the recommendation, against 25% to 36%
  elsewhere, and several of the most avoided neighborhoods are in South Seattle and the
  Chinatown/International District.
- Limits: redacted locations (about 40% of walk-lens reports), reporting delays, the ~220 m grid,
  and synthetic travellers.

## Hosting for free on Render (no card)

The API runs on Render's free web service plan, which needs no payment method: if a free limit is
ever reached, Render suspends the service instead of billing. (Hugging Face now charges for Docker
Spaces, and Google Cloud Run needs a card on file.)

```
GitHub Actions, daily at 18:00 UTC (.github/workflows/publish-data.yml, free on public repos)
   ingest -> dbt build -> export; Mondays also safe places, hazard zones and the exposure grid
   -> uploads the files + manifest.json (sha256 of each) to the release "data-latest"
Render free web service (backend/deploy/Dockerfile.render, 512 MB)
   on start: downloads the newest files from that release (~15 MB, app/data_download.py)
   while awake: checks again every hour
```

**Live:** https://crimeradar-0dvf.onrender.com (docs at `/docs`).

**Create the service (once):** Render Dashboard → **New → Web Service** → **Public Git Repository**
`https://github.com/Trevorkaaya21/crimeradar` → Language **Docker** → Dockerfile path
`backend/deploy/Dockerfile.render`, Docker build context `.` → Instance type **Free** → Health check
path `/api/health` → Deploy. No environment variables are needed; the Dockerfile sets them.

What to expect on the free plan:

- It sleeps after 15 minutes without visitors; the next visit takes about a minute to wake it (open
  `/api/health` a minute before a demo).
- 750 free hours a month; a sleeping service uses none.
- The hazard classifier is not deployed (its model needs more than 512 MB): `/api/hazard/*` answers
  503 and alerts use their official event codes. Peak memory without it: about 360 MB.
- The assistant uses the template writer (`ASSISTANT_LLM=off`). To use the local LLM instead, pull
  `granite4:micro` with Ollama (default) or set `OLLAMA_MODEL=qwen3:4b` for the previous default.
- To redeploy after a merge, click **Manual Deploy → Deploy latest commit** in the Render dashboard.

The full image with the pipeline and the classifier (`backend/deploy/Dockerfile`, bundled by
`build_space.py`) still works on any Docker host with 1 GB or more.

## Disaster simulator

A "digital twin" demo mode: drop a test calamity on Seattle and a person somewhere near it, and the
API says whether they are in danger, what to do, which safe place to go to and how to get there.
**Every result is a simulation, not a real alert**, and every response says so. Code:
`app/routers/simulate.py` (endpoint, destination choice, route scoring) and `app/simulation/`
(hazard models, guidance text, routing, terrain, presets). No database and nothing stored.

| Method | Path | What it returns |
| --- | --- | --- |
| POST | `/api/simulate` | Body `{"hazard", "origin": {lat, lng}, "event": {lat, lng, size?, params?}, "mode": "walk" or "drive"}`: severe and moderate zones (GeoJSON), their growth over time, grid cells hit, the person's status, action, guidance steps, destination and alternatives, a route with `avoidsDanger`, `dangerM` and a `nav` line ("Head southeast · 430 m · 6 min"), a timeline and `share.hash`. `Cache-Control: no-store` |
| GET | `/api/simulate/presets` | Six demo scenarios (each with its request body and share hash) and per-hazard slider specs |

`size` is the magnitude for an earthquake (M3 to M9.5) and a radius in meters for everything else
(50 m to 50 km). `params`: `windDeg` (direction the wind blows from) and `windKmh` for wildfire,
hazmat, storm, air quality and volcano; `scenario` (`cascadia` or `seattle_fault`) for a tsunami;
`depthM` for a flood. The models are simple and explainable on purpose; each response repeats its own
in `scenario.model`, and the endpoint's docstring lists them all.

**Share links.** The page keeps the whole scenario in the URL fragment, for example
`#h=tsunami&o=47.5868,-122.34&e=47.605,-122.375&s=15000&m=walk&sc=cascadia` (`share.hash`). Browsers
never send a fragment to a server, so a link replays a scenario while the server stores nothing.
Point inputs reach the API only in POST bodies, never in a URL.

**Data it uses.** Safe places and official hazard zones through `app/geodata.py` (tsunami inundation
for both scenarios, liquefaction for earthquakes, FEMA and City flood zones, lahar zones), so build
them first (see above); without them the simulator still answers with model rings and no destination.
Flood and tsunami also use ground elevation per grid cell (`app.scoring.riskmodel.GRID`) from AWS
Terrain Tiles (Mapzen terrarium, Open Data on AWS, free, no key): about 24 tiles at zoom 12, sampled
9 times per cell, cached in `data/backend/simulator_terrain_z12.json` (git-ignored, about 150 KB).
They are fetched on the first flood or tsunami request (about 10 s), or ahead of time with
`PYTHONPATH=backend .venv/bin/python -m app.simulation.terrain`. Offline (tests) nothing is fetched;
without terrain those two hazards fall back to rings. Show "Terrain: Mapzen / AWS Terrain Tiles" when
terrain is used, and the OpenStreetMap attribution in `scenario.sources` when places are shown.

**Routing.** The shared `Router` (`app/scoring/routing.py`): OSRM routes and detours, plus Valhalla
with the severe zone as `exclude_polygons` when the person starts outside it and its outline is under
9.5 km. The candidate with the least distance inside the zones wins (meters + 25 x severe meters + 4 x
moderate meters); a straight line, flagged as `straight_line`, when no server answers.

**Privacy.** Coordinates are used for the request only: never stored or logged. Routing servers get the
two end points and the zone outline, nothing else.

## Outlook (upcoming calamities)

What may be coming in the next ~72 hours, where in Seattle is worst and safest for a hazard, and
where to go. No database: the outlook lives in memory in the API process, the exposure grid is a
Parquet file built ahead of time.

| Method | Path | What it returns |
| --- | --- | --- |
| POST | `/api/outlook` | Body `{"lat", "lng"}`: outlook items whose area covers or is within 25 km of the point (most serious first, with `distanceKm`), the point's grid cell and its exposure per hazard, `updatedAt`, `attribution`, `disclaimer`. `Cache-Control: no-store` |
| GET | `/api/outlook/areas?bbox=w,s,e,n` | Current outlook areas as GeoJSON MultiPolygons (~20 m simplified), most serious last |
| GET | `/api/outlook/sources` | Every outlook, zone and terrain source: licence, attribution, last fetch, last success, status, message, item count |
| GET | `/api/hazard-grid?hazard=&bbox=&level=&factors=` | Exposure (0-100, high/moderate/low) of every land cell for `tsunami`, `flood`, `earthquake` or `volcano` as GeoJSON cell polygons, worst to safest, with the factors behind each score (`factors=false` for a ~200 KB response instead of ~3 MB) |
| POST | `/api/safe-areas` | Body `{"lat", "lng", "hazard", "limit"}`: the nearest low-exposure areas for the hazard (at least 400 m apart) and the best suitable safe places that lie in low-exposure cells, ranked like `/api/safe-places/nearest`; hazards without a grid get the nearest suitable places. `Cache-Control: no-store` |

Levels: `watch` (possible), `likely` (expected or forecast to cross an official threshold), `imminent`
(official warning or already happening). Model-only forecasts (Open-Meteo) never go above `likely`.
Earthquakes are never forecast: the only earthquake item is the USGS aftershock notice after an M5+
quake within 150 km. Exposure scores compare cells with each other; they are not probabilities. The
formula is in `app/hazard_exposure.py`; the per-source rules (NWS wind and heat criteria, USGS Seattle
landslide rain thresholds, EPA PM2.5 categories, NWS flood stages) are in `app/outlook_sources.py`.

**Refresh.** Starting the app starts the outlook refresher next to the alerts refresher: tsunami.gov
every 5 minutes, NWS every 10, USGS every 15, NWPS, EONET, GDACS and SPC every 30, WPC and Open-Meteo
every hour; a failing source backs off up to an hour and keeps its items until they expire. After each
fetch the outlook is saved to `data/backend/outlook_snapshot.json` and loaded on the next start. With
`CRIMERADAR_OFFLINE=1` nothing is fetched. One pass by hand:

```bash
SSL_CERT_FILE=$(.venv/bin/python -m certifi) PYTHONPATH=backend .venv/bin/python -m app.outlook_store
```

**Build the exposure grid** (after `build_hazard_zones.py` and `build_safe_places.py`; ~15 s, needs the
network for terrain tiles, which are cached in `data/backend/terrain_cache/`):

```bash
.venv/bin/pip install -r backend/requirements.txt   # Pillow decodes the terrain tiles
.venv/bin/python backend/scripts/build_outlook_grid.py                 # terrain + exposure
.venv/bin/python backend/scripts/build_outlook_grid.py --skip-terrain  # rescore after new zones or places
```

| File | What |
| --- | --- |
| `cell_terrain.parquet` | per grid cell: median and min land elevation, 90th percentile slope, water share, inside the city limits (`app/grid_terrain.py`, readable by any feature that needs ground height) |
| `cell_hazard_exposure.parquet` | per land cell and hazard: score, level, zone factor, elevation, in-city flag and the factors as JSON (`app/hazard_exposure.py`) |

The grid is the app-wide one (`app.scoring.riskmodel.GRID`). City hazard layers stop at the city
limits, so safe areas are only picked inside the city.

### Sources, licences and attribution

All free, no keys; requests send only the project User-Agent.

| Source | Used for | Licence | Attribution to show |
| --- | --- | --- | --- |
| NASA EONET | open wildfires, volcanoes, storms, floods nearby | NASA open data | "NASA Earth Observatory Natural Event Tracker (EONET)" |
| GDACS | international disaster alerts near the region | free public information | "Global Disaster Alert and Coordination System (GDACS)" |
| NOAA tsunami.gov (NTWC Atom + CAP) | tsunami warnings, advisories, watches for Washington | US public domain | "NOAA / National Weather Service" |
| NWS API (`api.weather.gov`) | watches and future or expected warnings | US public domain | "NOAA / National Weather Service" |
| NWS National Water Prediction Service | river gauges vs official flood stages | US public domain | "NOAA / NWS National Water Prediction Service, USGS" |
| NOAA SPC convective outlooks, WPC excessive rainfall outlooks | days 1-3 | US public domain | "NOAA Storm Prediction Center", "NOAA Weather Prediction Center" |
| Open-Meteo forecast and air quality (CAMS) | heat, wind, landslide rain, PM2.5 | data CC BY 4.0; **the free API is for non-commercial use only** (self-host the open-source server otherwise) | "Weather data by Open-Meteo.com" with a link; air quality also credits the Copernicus Atmosphere Monitoring Service |
| USGS earthquake catalog | aftershock notices only | US public domain | "U.S. Geological Survey" |
| AWS Terrain Tiles (terrarium) | elevation and slope per cell | open data on AWS (USGS 3DEP, SRTM, ETOPO1 and others) | "Terrain Tiles: Mapzen, USGS 3DEP, NASA SRTM, NOAA ..." (see `sources.json`) |
| Seattle City Council districts | city limits for the in-city flag | City of Seattle Open Data Policy | "City of Seattle Open Data" |

Every outlook response carries the attribution of the sources it shows. The outlook is not an official
warning; the app must say so (every response has `disclaimer`) and point to official alerts.

## Daily data refresh

`app/data_refresh.py` keeps the hosted API on the newest crime data without a restart:

- Once a day (`CRIMERADAR_REFRESH_AT`, default 17:45 UTC, after the city's ~16:00 UTC update) and soon
  after start-up when the data is older than `CRIMERADAR_REFRESH_STALE_HOURS` (26), it runs the data
  team's pipeline unchanged: `python -m pipeline ingest`, `dbt build`, `python -m pipeline export`.
- The ingest step downloads only the last 90 days (everything once a week) and skips the run when the
  city has published nothing new.
- `scoring.riskmodel.get_model()` notices the new files and rebuilds the model on the next request; the
  refresh warms it straight away. The live model uses reports up to 14 days before the publish date.
- A failed step leaves the previous files in place; `GET /api/data/status` reports the error, the data
  date and the next run.
- It is off unless `CRIMERADAR_AUTO_REFRESH=1` (the full image in `backend/deploy/Dockerfile` sets it; the Render service gets its data from GitHub Actions instead). Run it once by hand with
  `PYTHONPATH=backend .venv/bin/python -m app.data_refresh`.

## Trip assistant evaluation

`backend/eval/assistant_eval.py` generates 100 questions with known answers, answers them on the real data
and corrupts each answer four ways (a changed number, an invented percentage, a wrong time, stigmatizing or
overclaiming wording). Latest results ([ASSISTANT_EVAL.md](eval/output/ASSISTANT_EVAL.md)): questions
understood 100%, follow-ups 100%, false alarms on correct answers 0%, wrong answers caught 99.5% (398 of
400); with the local model (`granite4:micro`; set `OLLAMA_MODEL=qwen3:4b` to use qwen3), 99 of 100
drafts passed and 1 fell back to the fact template.

## Demo kit and frontend hand-off

- `backend/deploy/warmup.sh`: wakes the free servers and checks every demo feature (run 5 minutes before).
- [`API_GUIDE.md`](API_GUIDE.md): every endpoint the app needs, what to show from each response.
- `backend/deploy/examples/`: real responses to build screens against without the server.
- `backend/deploy/crimeradar.postman_collection.json`: every endpoint with a working example
  (regenerate with `backend/deploy/make_postman.py`).
