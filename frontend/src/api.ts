// Typed client for the CrimeRadar API (backend/app/routers). Shapes follow the backend code and /openapi.json.
//
// The free hosting plan sleeps when idle, so the first request can take about a minute. While the server
// wakes up, network errors and gateway errors (502/503/504 without a JSON body) are retried with backoff
// for up to WAKE_LIMIT_MS, and `useServerState` tells the UI to show "Waking up the server…" instead of
// an error. Point queries are POSTs with JSON bodies: coordinates never go into a URL.

import { useSyncExternalStore } from 'react';
import type { FeatureCollection, Geometry, LineString, Point, Polygon } from 'geojson';
import { fetchWithTimeout } from './lib/format';

export const API_BASE = String(import.meta.env.VITE_API_BASE || 'https://crimeradar-0dvf.onrender.com').replace(/\/+$/, '');

// ---------------------------------------------------------------- server state (waking up)

export type ServerState = 'unknown' | 'waking' | 'awake' | 'down' | 'demo';
let serverState: ServerState = 'unknown';
let wakingSince = 0;
const listeners = new Set<() => void>();

function setServerState(next: ServerState) {
  if (next === serverState) return;
  if (next === 'waking') wakingSince = Date.now();
  serverState = next;
  for (const l of listeners) l();
}

const subscribe = (cb: () => void) => { listeners.add(cb); return () => { listeners.delete(cb); }; };

export function useServerState(): { state: ServerState; since: number } {
  const state = useSyncExternalStore(subscribe, () => serverState);
  return { state, since: wakingSince };
}

const WAKE_LIMIT_MS = 110_000;
const REQUEST_TIMEOUT_MS = 60_000;

export class ApiError extends Error {
  constructor(message: string, readonly status: number | null) { super(message); }
  /** True when the server cannot be reached or a dataset is not built (503). */
  get unavailable() { return this.status === null || this.status === 404 || this.status === 503; }
}

const cap = (s: string) => s.charAt(0).toUpperCase() + s.slice(1);

/** A short message in plain words for a failed request. */
export function errorMessage(e: unknown, what: string): string {
  if (e instanceof ApiError) {
    if (e.status === null) return `Can't reach the CrimeRadar server for ${what}. Check the connection and try again.`;
    if (e.status === 503) return `${cap(what)}: not available on the server right now (${e.message}).`;
    return e.message || `Could not load ${what}.`;
  }
  if (e instanceof DOMException && e.name === 'TimeoutError') return `The server took too long to answer for ${what}. Try again.`;
  return `Could not load ${what}${e instanceof Error && e.message ? ` (${e.message})` : ''}.`;
}

const sleep = (ms: number, signal?: AbortSignal) => new Promise<void>((resolve, reject) => {
  // The abort listener is removed when the wait ends (it was left on the signal after every retry).
  const onAbort = () => { window.clearTimeout(t); reject(signal?.reason ?? new DOMException('Aborted', 'AbortError')); };
  const t = window.setTimeout(() => { signal?.removeEventListener('abort', onAbort); resolve(); }, ms);
  signal?.addEventListener('abort', onAbort, { once: true });
});

/** The backend's `detail` in plain words: a string is safe to show; a validation list is summarised. */
function detailText(body: unknown, status: number): string {
  const detail = (body as { detail?: unknown } | null)?.detail;
  if (typeof detail === 'string') return detail;
  if (Array.isArray(detail)) {
    const first = detail[0] as { loc?: unknown[]; msg?: string } | undefined;
    const field = first?.loc?.slice(1).join('.');
    return `Some inputs are not valid${field ? ` (${field}: ${first?.msg ?? 'invalid'})` : ''}.`;
  }
  if (status === 429) return 'The server is busy. Try again in a moment.';
  if (status >= 500) return `The server had a problem (HTTP ${status}). Try again in a moment.`;
  return `The server answered HTTP ${status}.`;
}

// ---------------------------------------------------------------- offline demo mode (saved answers)
//
// Real answers recorded from the live API (scripts/record_demo_data.py -> public/demo-data/). They are used
// when the page is opened with ?demo=1, or automatically when the API can't be reached after the wake-up
// wait (venue wifi, a sleeping server). The banner always says so.

export const DEMO_FORCED = typeof window !== 'undefined'
  && (new URLSearchParams(window.location.search).has('demo') || /[#&?]demo=1/.test(window.location.hash));

export interface DemoIndex { recordedAt: string; api: string; dataAsOf: string | null; files: string[] }
let demoIndex: Promise<DemoIndex | null> | null = null;
export function loadDemoIndex(): Promise<DemoIndex | null> {
  demoIndex ??= fetch(`${import.meta.env.BASE_URL}demo-data/index.json`).then((r) => (r.ok ? r.json() : null)).catch(() => null);
  return demoIndex;
}

/** Which saved answer stands in for a request, or null when there is none. */
export function demoKey(path: string, init: RequestInit = {}): string | null {
  const [route, query = ''] = path.split('?');
  const q = new URLSearchParams(query);
  let body: Record<string, unknown> = {};
  try { body = init.body ? JSON.parse(String(init.body)) : {}; } catch { body = {}; }
  const hazard = typeof body.hazard === 'string' ? body.hazard : q.get('hazard') ?? '';
  switch (route) {
    case '/api/risk/meta': return 'risk_meta';
    case '/api/data/status': return 'data_status';
    case '/api/risk/heatmap': return `heatmap_${['walk', 'park', 'home'].includes(q.get('lens') ?? '') ? q.get('lens') : 'walk'}`;
    case '/api/routes': return 'routes';
    case '/api/routes/timeline': return 'timeline';
    case '/api/parking': return 'parking';
    case '/api/assistant/status': return 'assistant_status';
    case '/api/assistant': {
      const m = String(body.message ?? '').toLowerCase();
      if (/\b(where (should|can|do) i park|parking|park (near|by|around|close to))\b/.test(m)) return 'assistant_parking';
      if (/^(how is|how's|what about|is [a-z])/.test(m) && !/\b(from|to)\b/.test(m)) return 'assistant_area';
      return 'assistant_route';
    }
    case '/api/alerts/active': return 'alerts_active';
    case '/api/alerts': return 'alerts_areas';
    case '/api/alerts/status': return 'alerts_status';
    case '/api/hazards': return 'hazards';
    case '/api/safe-places': return 'safe_places';
    case '/api/safe-places/nearest': return `nearest_${hazard || 'earthquake'}`;
    case '/api/hazard-zones': return 'hazard_zones';
    case '/api/outlook': return 'outlook';
    case '/api/hazard-grid': return `hazard_grid_${hazard || 'flood'}`;
    case '/api/safe-areas': return `safe_areas_${hazard || 'tsunami'}`;
    case '/api/simulate/presets': return 'sim_presets';
    case '/api/simulate': return `sim_${hazard}`;
    default: return null;
  }
}

async function savedAnswer<T>(path: string, init: RequestInit): Promise<T | null> {
  const index = await loadDemoIndex();
  const key = demoKey(path, init);
  if (!index || !key || !index.files.includes(key)) return null;
  const r = await fetch(`${import.meta.env.BASE_URL}demo-data/${key}.json`).catch(() => null);
  return r && r.ok ? (r.json() as Promise<T>) : null;
}

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  if (DEMO_FORCED) {
    const saved = await savedAnswer<T>(path, init);
    if (saved) { setServerState('demo'); return saved; }
    throw new ApiError('Not in the saved demo answers: open the page without ?demo=1 for live data.', 404);
  }
  try {
    return await liveRequest<T>(path, init);
  } catch (e) {
    // The API can't be reached at all: fall back to the saved answers so a demo can go on.
    if (e instanceof ApiError && e.status === null) {
      const saved = await savedAnswer<T>(path, init);
      if (saved) { setServerState('demo'); return saved; }
    }
    throw e;
  }
}

async function liveRequest<T>(path: string, init: RequestInit = {}): Promise<T> {
  const started = Date.now();
  let attempt = 0;
  const signal = init.signal ?? undefined;
  for (;;) {
    let response: Response;
    try {
      response = await fetchWithTimeout(`${API_BASE}${path}`, init, REQUEST_TIMEOUT_MS);
    } catch (e) {
      if (signal?.aborted) throw e;
      // Network error or timeout: the free server is probably asleep (its proxy answers without CORS headers).
      if (Date.now() - started < WAKE_LIMIT_MS) {
        setServerState('waking');
        await sleep(Math.min(8000, 1500 * 2 ** attempt++), signal);
        continue;
      }
      setServerState('down');
      throw new ApiError('network error', null);
    }
    const isJson = (response.headers.get('content-type') ?? '').includes('json');
    if (response.ok) {
      setServerState('awake');
      return response.json() as Promise<T>;
    }
    // A gateway error without a JSON body comes from the host while the app starts: retry.
    if ([502, 503, 504].includes(response.status) && !isJson && Date.now() - started < WAKE_LIMIT_MS) {
      setServerState('waking');
      await sleep(Math.min(8000, 1500 * 2 ** attempt++), signal);
      continue;
    }
    setServerState('awake');
    const body = isJson ? await response.json().catch(() => null) : null;
    throw new ApiError(detailText(body, response.status), response.status);
  }
}

const get = <T>(path: string, signal?: AbortSignal) => request<T>(path, { signal });
const post = <T>(path: string, body: unknown, signal?: AbortSignal) => request<T>(path, {
  method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body), signal,
});

/** Bounding box [west, south, east, north]. */
export type BBox = [number, number, number, number];
const bboxParam = (bbox: BBox, digits = 4) => bbox.map((v) => v.toFixed(digits)).join(',');
const round = (v: number, digits: number) => Math.round(v * 10 ** digits) / 10 ** digits;
const pt = (p: { lat: number; lng: number }, digits = 5) => ({ lat: round(p.lat, digits), lng: round(p.lng, digits) });

// ---------------------------------------------------------------- scoring: meta, heatmap

export type Lens = 'walk' | 'park' | 'home';
export type DayType = 'weekday' | 'weekend';
export type Level = 'low' | 'elevated' | 'high';
export type RouteLevel = Level | 'unknown';

export interface RiskMeta {
  model: string;
  dataAsOf: string | null;
  history: { from: string; to: string; years: number };
  /** The blocks of the model: a block is `dLat` tall and `dLng` wide, and its number is row * 100 + column. */
  grid?: { lat0: number; lng0: number; dLat: number; dLng: number; rows: number; cols: number };
  lenses: { key: Lens; label: string; levels: { elevated: number; high: number }; redactedShare: number; peakHour: Record<DayType, number> }[];
}

export type Heatmap = FeatureCollection<Polygon, { cell: number; intensity: number; level: Level; score: number }>
  & { lens: Lens; dayType: DayType; hour: number };

// ---------------------------------------------------------------- routes

export type Mode = 'walk' | 'bike' | 'car';
export type Preference = 'fastest' | 'balanced' | 'safer';
export type Role = 'best' | 'mid' | 'worst';

export interface TripBody {
  from: { lat: number; lng: number };
  to: { lat: number; lng: number };
  mode: Mode;
  lens?: Lens;
  leaveAt: string;
  preference: Preference;
}

export interface Evidence {
  incidents: number;
  radiusM: number;
  window: string;
  topOffenses: { offense: string; count: number }[];
}

export interface RouteOption {
  id: string;
  role: Role;
  tags: string[];
  source: string;
  minutes: number;
  durationS: number;
  distanceKm: number;
  extraMinutes: number;
  arriveAt: string;
  withinLimit: boolean;
  exposure: number | null;
  exposureVsFastestPercent: number | null;
  score: number | null;
  level: RouteLevel;
  matched: number;
  evidence: Evidence | null;
  hotspots: { lat: number; lng: number; alongM: number }[];
  segments: { level: RouteLevel; coordinates: [number, number][] }[];
  steps: { instruction: string; distanceM: number; lat: number; lng: number }[];
  geometry: LineString;
  /** Crimes of the last hours within 80 m of the route (user reports, 911 "scenes of violence"). Trips that start now only. */
  live?: LiveOnRoute[];
}

export interface LiveOnRoute { id: string; source: 'report' | 'fire'; label: string; lat: number; lng: number; time: string; avoid: boolean; distanceM: number; minutesAgo: number; atEnd: boolean }

export interface BetterTime { leaveAt: string; label: string; exposureDropPercent: number }

export interface TripPlan {
  mode: Mode;
  lens: Lens;
  preference: Preference;
  departure: { at: string; label: string; dayType: DayType; hour: number };
  recommendedId: string;
  fastestId: string;
  lowestExposureId: string | null;
  maximumAllowedMinutes: number | null;
  explanation: string;
  routes: RouteOption[];
  betterTime: BetterTime | null;
  dataNotes: string[];
  model: { version: string; dataAsOf: string | null };
  /** Only in assistant answers to "when should I leave". */
  timeline?: TimelinePoint[];
  /** Why a live crime report changed (or could not change) the recommendation, or null. */
  liveNote?: string | null;
}

export interface TimelinePoint { leaveAt: string; label: string; exposure: number | null; score: number | null; level: RouteLevel | null }
export interface Timeline { lens: Lens; recommendedId?: string | null; routes: { id?: string; index: number; minutes: number; points: TimelinePoint[] }[] }

// ---------------------------------------------------------------- parking

export interface ParkingSpot {
  id: string; name: string; type: string; lat: number; lng: number;
  fee: string | null; access: string | null; capacity: number | string | null; osmRef: string | null;
  walkMinutes: number; walkMeters: number; score: number; level: Level; vsAveragePercent: number;
  evidence: Evidence; reason: string;
}
export interface ParkingResult {
  arriveAt: string; arriveLabel: string; leaveLabel: string; stayMinutes: number; radiusM: number;
  candidates: number; source: 'osm-lots' | 'street-blocks'; spots: ParkingSpot[]; dataNotes: string[]; attribution: string | null;
}
export interface ParkingBody { near: { lat: number; lng: number }; arriveAt: string; stayMinutes: number; radiusM?: number; limit?: number }

// ---------------------------------------------------------------- assistant

export interface AssistantPlace { name: string; lat: number; lng: number; source: string }
export interface AreaReport {
  known: boolean; lens: Lens; level: Level; score: number; dayType: DayType; hour: number;
  busiestHour: number; quietestHour: number; evidence: Evidence;
}
export interface AssistantAnswer {
  answer: string;
  intent: string;
  context: Record<string, unknown>;
  method: 'model' | 'template' | 'template-fallback';
  check: { passed: boolean; checkedNumbers: number; unsupported: unknown[]; flaggedWording: unknown[] };
  attempts: number;
  places?: { from?: AssistantPlace; to?: AssistantPlace };
  plan?: TripPlan;
  parking?: ParkingResult;
  area?: AreaReport;
}
export interface AssistantStatus { model: string | null; llmAvailable: boolean; writer: string }

// ---------------------------------------------------------------- hazards, safe places and alerts

export interface Hazard { key: string; label: string; placeKinds: string[] }

export interface SafePlaceProps {
  id: string | number; name: string; kind: string; kindLabel: string;
  address: string | null; phone: string | null; openingHours: string | null; source: string | null;
}
export type SafePlacesData = FeatureCollection<Point, SafePlaceProps> & { truncated?: boolean; attribution?: string };
export interface NearestPlace extends SafePlaceProps { lat: number; lng: number; distanceM: number }
export interface NearestPlaces { hazard: string | null; places: NearestPlace[]; attribution?: string }

export interface Alert {
  id: string | number; source: string; event: string; hazard: string; hazardLabel: string;
  severity: string; urgency: string | null; certainty: string | null;
  headline: string | null; description: string | null; instruction: string | null;
  areaDesc: string | null; sender: string | null;
  effective: string | null; expires: string | null; url: string | null;
  magnitude: number | null; distanceKm: number | null;
  /** Set only on alerts simulated in this browser (never from the API). */
  demo?: boolean;
}
export interface Incident { id: string | number; type: string; hazard: string; time: string | null; distanceKm: number | null }
export interface ActiveAlerts {
  location: { lat: number; lng: number } | null;
  alerts: Alert[];
  incidents: Incident[];
  survival: boolean;
  topHazard: string | null;
  updatedAt: string | null;
}
export type AlertAreas = FeatureCollection<Geometry, {
  id: string; event: string; hazard: string; severity: string; headline: string | null; expires: string | null;
}>;
export interface AlertsStatus {
  sources: {
    source: string; name: string; lastAttemptAt: string | null; lastSuccessAt: string | null; lastError: string | null;
    lastCount: number | null; newestItemAt: string | null; active: number; total: number;
  }[];
  updatedAt: string | null;
}

export interface OutlookItem {
  id: string | number; hazard: string; hazardLabel: string; level: string; title: string; summary: string | null;
  validFrom: string | null; validTo: string | null; confidence: string | null;
  sources: { name: string | null; url: string | null; observed: string | null }[]; distanceKm: number;
}
export interface Outlook {
  location: { inRegion: boolean; exposure: { hazard: string; hazardLabel: string; score: number; level: string }[] };
  outlook: OutlookItem[];
  updatedAt: string | null;
  attribution: string;
  disclaimer: string;
}
export type HazardGrid = FeatureCollection<Polygon, { cellId: number; score: number; level: string }> & { note?: string; attribution?: string };
export type HazardZones = FeatureCollection<Geometry, { id: string | number; hazard: string; kind: string; level: string; name: string | null }> & { attribution?: string };
export interface SafeArea { cellId: number; lat: number; lng: number; distanceM: number; score: number; level: string; reason: string }
export interface SafeAreaPlace extends NearestPlace { reason: string; score: number | null; level: string | null }
export interface SafeAreas {
  hazard: string; hazardLabel: string; advice: string | null;
  location: { inRegion: boolean; score: number | null; level: string | null };
  areas: SafeArea[]; places: SafeAreaPlace[]; note: string; disclaimer: string; attribution: string;
}
/** Hazards with an exposure grid (worst-to-safest layer). */
export const SCORED_HAZARDS = ['tsunami', 'flood', 'earthquake', 'volcano'];

// ---------------------------------------------------------------- ready check

export interface RcHazardExposure { hazard: string; hazardLabel: string; score: number; level: string }
export interface RcSafeArea { cellId: number; lat: number; lng: number; distanceM: number; score: number; level: string; reason: string }
export interface RcSafePlace { id: number; name: string; kind: string; kindLabel: string; lat: number; lng: number; distanceM: number; reason: string; score: number | null; level: string | null; address: string | null }
export interface RcOutlookItem { id: string | number; hazard: string; hazardLabel: string; level: string; title: string; summary: string | null; distanceKm: number }
export interface RcRecommendation {
  hazard: string; hazardLabel: string; score: number; level: string; advice: string | null;
  householdNotes: string[]; areas: RcSafeArea[]; places: RcSafePlace[]; outlook: RcOutlookItem[];
}
export interface RcChecklistItem { id: string; text: string; hazard: string }
export interface RcCheck { passed: boolean; checkedNumbers: number; unsupported: string[]; flaggedWording: string[] }
export interface ReadyCheckResult {
  location: { lat: number; lng: number; cellId: number | null; inRegion: boolean };
  household: { kids: boolean; pets: boolean; mobilityHelp: boolean; noCar: boolean };
  exposure: RcHazardExposure[];
  recommendations: RcRecommendation[];
  outlook: RcOutlookItem[];
  plan: string;
  method: 'model' | 'template' | 'template-fallback';
  attempts: number;
  check: RcCheck;
  checklist: RcChecklistItem[];
  rejectedDraft?: { text: string; check: RcCheck };
  note: string;
  disclaimer: string;
}
export interface ReadyCheckBody {
  lat: number; lng: number;
  household?: { kids?: boolean; pets?: boolean; mobilityHelp?: boolean; noCar?: boolean };
}

// ---------------------------------------------------------------- the client

// ---- crime reports from users, and the live feed (reports + live 911 dispatches) ----
export type ReportType = 'assault' | 'robbery' | 'shooting' | 'theft' | 'car' | 'harassment' | 'vandalism' | 'suspicious' | 'other';
export interface CrimeReport {
  id: string; type: ReportType; typeLabel: string; lat: number; lng: number; place: string | null; story: string;
  avoid: boolean; reporter: string; createdAt: string; expiresAt: string; photoUrl: string | null; flags: number;
  /** Only on this device: the reports server could not be reached when it was made. */
  localOnly?: boolean;
}
export interface NewReport { type: ReportType; lat: number; lng: number; place?: string; story: string; avoid: boolean; reporter?: string; photo?: string | null }
export type DispatchKind = 'crime' | 'fire' | 'traffic' | 'hazmat' | 'rescue' | 'other';
export interface Dispatch { id: string; source: 'fire'; kind: DispatchKind; label: string; detail: string; lat: number; lng: number; time: string }
export interface PoliceCall { id: string; source: 'police'; kind: 'crime'; label: string; detail: string | null; priority: number | null; lat: number; lng: number; time: string }
export interface LiveFeed {
  reports: CrimeReport[]; dispatches: Dispatch[]; police: PoliceCall[]; updatedAt: string;
  sources: Record<'reports' | 'fire' | 'police', { name: string; note: string; checkedAt?: string | null }>;
}

/** A path the API returns (like a report's photo) as a full URL. */
export const apiUrl = (path: string) => (path.startsWith('http') ? path : `${API_BASE}${path}`);

export const api = {
  health: (signal?: AbortSignal) => get<{ status: string; crimeData: boolean; backendData: boolean }>('/api/health', signal),

  live: (signal?: AbortSignal) => get<LiveFeed>('/api/live', signal),
  createReport: (body: NewReport) => post<{ report: CrimeReport; deleteToken: string }>('/api/reports', body),
  flagReport: (id: string) => post<{ flags: number; hidden: boolean }>(`/api/reports/${encodeURIComponent(id)}/flag`, {}),
  removeReport: (id: string, token: string) => post<{ removed: boolean }>(`/api/reports/${encodeURIComponent(id)}/remove`, { token }),

  riskMeta: (signal?: AbortSignal) => get<RiskMeta>('/api/risk/meta', signal),
  heatmap: (lens: Lens, dayType: DayType, hour: number, minLevel: Level, signal?: AbortSignal) =>
    get<Heatmap>(`/api/risk/heatmap?lens=${lens}&dayType=${dayType}&hour=${hour}&minLevel=${minLevel}`, signal),

  routes: (body: TripBody, signal?: AbortSignal) => post<TripPlan>('/api/routes', { ...body, from: pt(body.from), to: pt(body.to) }, signal),
  timeline: (body: TripBody & { hours: number; stepMinutes: 15 | 30 | 60 }, signal?: AbortSignal) =>
    post<Timeline>('/api/routes/timeline', { ...body, from: pt(body.from), to: pt(body.to) }, signal),
  parking: (body: ParkingBody, signal?: AbortSignal) => post<ParkingResult>('/api/parking', { ...body, near: pt(body.near) }, signal),

  assistant: (message: string, context: Record<string, unknown> | null, signal?: AbortSignal) =>
    post<AssistantAnswer>('/api/assistant', { message, context }, signal),
  assistantStatus: (signal?: AbortSignal) => get<AssistantStatus>('/api/assistant/status', signal),

  hazards: (signal?: AbortSignal) => get<{ hazards: Hazard[] }>('/api/hazards', signal),
  safePlaces: (bbox: BBox, kinds: string[], signal?: AbortSignal) => {
    const params = new URLSearchParams({ bbox: bboxParam(bbox, 5) });
    if (kinds.length) params.set('kinds', kinds.join(','));
    return get<SafePlacesData>(`/api/safe-places?${params}`, signal);
  },
  nearestSafePlaces: (lat: number, lng: number, hazard: string, limit = 5, signal?: AbortSignal) =>
    post<NearestPlaces>('/api/safe-places/nearest', { ...pt({ lat, lng }, 4), hazard, limit }, signal),
  activeAlerts: (lat: number, lng: number, signal?: AbortSignal) =>
    post<ActiveAlerts>('/api/alerts/active', pt({ lat, lng }, 3), signal),
  alertAreas: (bbox: BBox, signal?: AbortSignal) => get<AlertAreas>(`/api/alerts?bbox=${bboxParam(bbox)}`, signal),
  alertsStatus: (signal?: AbortSignal) => get<AlertsStatus>('/api/alerts/status', signal),

  outlook: (lat: number, lng: number, signal?: AbortSignal) => post<Outlook>('/api/outlook', pt({ lat, lng }, 3), signal),
  hazardGrid: (hazard: string, signal?: AbortSignal) =>
    get<HazardGrid>(`/api/hazard-grid?hazard=${encodeURIComponent(hazard)}&level=high,moderate&factors=false`, signal),
  hazardZones: (hazard: string, bbox: BBox, signal?: AbortSignal) =>
    get<HazardZones>(`/api/hazard-zones?hazard=${encodeURIComponent(hazard)}&bbox=${bboxParam(bbox)}`, signal),
  safeAreas: (lat: number, lng: number, hazard: string, signal?: AbortSignal) =>
    post<SafeAreas>('/api/safe-areas', { ...pt({ lat, lng }, 4), hazard, limit: 3 }, signal),

  readyCheck: (body: ReadyCheckBody, signal?: AbortSignal) =>
    post<ReadyCheckResult>('/api/ready-check', { ...body, lat: round(body.lat, 5), lng: round(body.lng, 5) }, signal),
};

/** Shared with the simulator page, so it gets the same wake-up handling. */
export const apiRequest = { get, post };
