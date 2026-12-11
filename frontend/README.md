# CrimeRadar frontend

**Live:** hosted free on GitHub Pages; installable — see below · saved answers: add `?demo=1`.

The CrimeRadar app: a map of Seattle with a panel on the left. It runs on the CrimeRadar API in `backend/`.
You choose a time and a lens, and the map shows the risk of each block. You plan a trip, find parking or ask a question in plain words.
Every answer comes from the API. The app computes no scores of its own.

React, TypeScript, Vite and MapLibre GL JS. The map uses OpenFreeMap tiles. No API key is needed.

| ![The crime map at 3 PM: the time card with the Day Dial, the lens keys and the highlights](docs/img/explore.jpg) | ![Go somewhere: three routes, the reason for the recommendation and the level of each](docs/img/directions.jpg) |
|---|---|
| **Crime map.** The time card (four keys and the Day Dial), the lens keys and the highlights. | **Go somewhere.** Three routes, a reason, and the level of each. |
| ![Parking near Lumen Field: pins P1 to P3 and a card for each lot](docs/img/parking.jpg) | ![Ask: a question in plain words, the answer, and the result of the number checker](docs/img/assistant.jpg) |
| **Parking.** Pins P1 to P3 and the reason for each lot. | **Ask.** Every number in the answer is checked against the API. |

<img src="docs/img/phone.jpg" alt="The crime map on a phone: the sheet with the time card, and the bar of seven tabs" width="260">

*The pictures use the saved answers (`?demo=1`) and a clock fixed at 9:41 PM in Seattle. On a phone the panel is a sheet and the tabs are a bar.*

## Run it

You need Node 24 (Node 22.18 or newer also works).

```bash
cd frontend
npm ci
npm run dev        # http://localhost:5173
```

The app calls the hosted API at `https://crimeradar-0dvf.onrender.com`. The free host sleeps when idle.
The first request can take about a minute. The app shows "Waking up the server…" and tries again by itself.

| You want | Do this |
|---|---|
| Use a local API | `VITE_API_BASE=http://localhost:8000 npm run dev` (see [backend/README.md](../backend/README.md)) |
| Use the saved answers (no server, the same every time) | Open `http://localhost:5173/?demo=1` |
| Turn on the satellite view | Set `VITE_SATELLITE_TILES` and `VITE_SATELLITE_ATTRIBUTION` (off by default, see below) |

If the API does not answer after the wake-up wait, the app uses the saved answers and says so in a note on the map.
The saved answers are real answers from the API, recorded by `demo-ui/scripts/record_demo_data.py`. They are in `public/demo-data/`.

## Install it on a phone or tablet

CrimeRadar is an installable web app: once it is hosted (HTTPS), it can live on the home screen like an app, full screen,
with its own icon. No app store, no Xcode, and nothing expires.

| Device | How |
|---|---|
| iPhone, iPad | Open the site in **Safari**, tap **Share**, then **Add to Home Screen** |
| Android | Open it in **Chrome**, tap **⋮**, then **Install app** (or **Add to Home screen**) |
| Mac, Windows | In **Chrome** or **Edge**, click the install icon at the right of the address bar |

The pieces: `public/manifest.webmanifest` (name, colors, `display: standalone`), the icons in `public/icons/` (made from the
radar mark; the maskable one keeps the mark inside Android's safe circle), the iOS tags in `index.html`, and `public/sw.js`.
The service worker keeps only the app's own files, so the app opens without a connection. It never keeps answers from the
CrimeRadar API, map tiles, search, routes or Juno's voice model. It runs in production builds only. To ship a change to people
who installed the app, change nothing: hashed file names update themselves. Bump `CACHE` in `sw.js` only if you change how it caches.

## Test and build

```bash
npm test           # 122 unit tests, node --test (needs type stripping: Node 22.18+)
npm run typecheck  # tsc --noEmit
npm run build      # typecheck, then a production build in dist/
python -I scripts/contrast.py   # 84 color pairs against WCAG AA
```

CI runs the same four commands for every pull request (the `frontend` job in `.github/workflows/ci.yml`).

## The screens

| Tab | What it does | API |
|---|---|---|
| Home | Greeting, the time card, one sentence about the map at that hour, and buttons for the three tasks | `/api/risk/meta`, `/api/risk/heatmap` |
| Crime map | The time card (four keys and the Day Dial), the lens keys (Walk, Park, Home), highlights, "About the numbers" | `/api/risk/meta`, `/api/risk/heatmap` |
| Go somewhere | Up to 3 routes for walking or cycling, a reason for the recommendation, a better time to leave, a leave-later chart, turn-by-turn guidance with danger alerts | `/api/routes`, `/api/routes/timeline` |
| Parking | Up to 3 public lots near a destination, ranked by car break-ins during your stay | `/api/parking` |
| Ask | A chat in plain words. Every number in an answer is checked against the scoring API | `/api/assistant`, `/api/assistant/status` |
| Walk with me | Check-ins, a practice walk, an alert with Call 911, Text and Call buttons, and a voice call with the companion. It runs in the browser | none |
| Safe places | Nearby places to go in a hazard, and safe areas | `/api/safe-places`, `/api/safe-areas`, `/api/hazards` |
| Alerts | Active alerts for your place, the outlook, and the hazard map | `/api/alerts/*`, `/api/outlook`, `/api/hazard-*` |

`simulator.html` is the disaster simulator demo page (`/api/simulate/*`). It started from the demo UI.

## What the app shows and what it does not

The team principles are in the [root README](../README.md#principles-and-honest-limits). The app follows them like this:

- **Fair.** Scores describe blocks and routes at a time. The app never ranks or labels neighborhoods, or the people in them.
  There is no neighborhood ranking: the API has no such number, and the principle says no.
- **Honest labels.** Each screen says "A low score means fewer reports, not that a place is safe". "About the numbers" shows the data window,
  the percentile rules for the levels, and the share of reports the city hides (from `/api/risk/meta`).
- **Free and open source only.** OpenFreeMap tiles, MapLibre GL JS and AWS terrain tiles. No key. The satellite view is off unless you set a tile URL you may use.
- **Private.** Trip points and questions go to the CrimeRadar API in POST bodies, never in a URL. Your places and settings stay in your browser.
  Walk with me runs in the browser and sends nothing to the CrimeRadar server. On a call, Juno hears you with Whisper (tiny, English,
  MIT license) run on your own device: your voice never leaves it. The model (about 40 MB) downloads once from Hugging Face.
  Only where Whisper cannot run does she use the browser's own speech recognition (Chrome sends that to Google).
- **Third parties the browser calls directly:** OpenFreeMap and AWS Terrain Tiles (map pictures), Photon and Nominatim (the names you type in a search box,
  with a bias to downtown Seattle, never your location), and the OSRM service of FOSSGIS (the walk to a safe place in a hazard).
- **Juno's voice.** Juno has one voice: Kokoro-82M (Apache-2.0), a natural voice made on your own device with kokoro-js.
  No text leaves the device. The model is downloaded once from Hugging Face the first time Juno talks (326 MB with a graphics chip,
  92 MB without), then kept in the browser's cache. Until it is ready, or in a browser that cannot run it, Juno answers in writing.
  On a computer that makes speech slower than it plays, she prepares a whole line before she speaks, so there are no gaps.

## Folder map

```
frontend/
  src/
    api.ts              typed client for every endpoint, wake-up retry, saved answers
    App.tsx             the shell: map, panel, tabs, trip, survival mode
    components/         one folder per screen (explore, directions, parking, assistant, walk, places, alerts, trip, survival, dial)
    hooks/              map boot, trip runner, passive alerts, walk, survival
    lib/                plain functions that tests can import (blocks, clock, dial, insights, trip, danger, geo) and the map controller
    styles/             app.css, theme.css and the rest; team.css is loaded last
    simulator/          the disaster simulator page
  public/demo-data/     saved API answers for ?demo=1
  tests/                node --test files
  scripts/contrast.py   the contrast check
  docs/                 DESIGN.md, USER_GUIDE.md, DEVELOPMENT.md
```

## Known gaps

- **The dial has no hourly curve.** The API gives the busiest hour for each lens and day type, but not a score for each hour.
  The wedges of the Day Dial are the same size. A `GET /api/risk/hourly` endpoint would let them show the shape of the day.
- **Passive danger alerts** use the blocks of the heatmap for the hour you look at, so they are only as fresh as the last answer.
- **Untested on real devices.** The screens are checked at 1280, 768, 414, 375 and 320 px in a browser, and by hand with the keyboard.
  They are not yet tested on real phones or with a screen reader. Walk with me uses `sms:` links that need a phone.
- **No component tests.** The unit tests cover the plain functions (grid math, clock, dial angles, insights text, trip guidance, danger alerts, Walk with me).
  The screens are checked by hand and with browser pictures.

## Credits

Type: Fraunces and Atkinson Hyperlegible Next, from Fontsource (SIL Open Font License 1.1).
Voice: Kokoro-82M by hexgrad (Apache-2.0), run with kokoro-js and Transformers.js (Apache-2.0). Ear: Whisper tiny.en by OpenAI (MIT).
Map: MapLibre GL JS (BSD-3-Clause), OpenFreeMap, OpenMapTiles, OpenStreetMap contributors (ODbL), terrain from Mapzen and AWS Terrain Tiles.
Crime reports: Seattle Police Department open data (through the API).
The API client, the saved answers and the simulator page came from the demo UI.
