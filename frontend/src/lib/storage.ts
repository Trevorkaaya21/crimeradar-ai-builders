// Personal data kept in this browser only (localStorage).
// CrimeRadar has no accounts: places, preferences and trip history never leave the device.

import type { Level, Mode, Preference } from '../api';
import { isRunning, type Fix, type WalkState } from './walk';

/** `preference` is how much of a detour a person accepts for a safer route: fastest, balanced or safer (the API's own three choices). */
export interface Prefs { mode: Mode; preference: Preference; alerts: boolean }
export type SavedKind = 'home' | 'work' | 'saved';
export interface SavedPlace { id: string; kind: SavedKind; label: string; address: string; lat: number; lng: number }
export interface TripRecord {
  id: string; fromLabel: string; toLabel: string; toLat: number; toLng: number; mode: Mode;
  departAt: string; distanceMeters: number; durationSeconds: number; riskScore: number | null; riskLevel: Level | 'unknown';
  choice: string; createdAt: string;
}

const KEY = {
  prefs: 'crimeradar.prefs.v1', places: 'crimeradar.places.v1', trips: 'crimeradar.trips.v1',
  ui: 'crimeradar.ui.v1', contacts: 'crimeradar.contacts.v1', walkPrefs: 'crimeradar.walkprefs.v1', walk: 'crimeradar.walk.v1',
  readyCheck: 'crimeradar.readycheck.v1',
};
export const DEFAULT_PREFS: Prefs = { mode: 'walk', preference: 'balanced', alerts: true };

export function readJson<T>(key: string, fallback: T): T {
  try {
    const raw = localStorage.getItem(key);
    return raw ? (JSON.parse(raw) as T) : fallback;
  } catch {
    return fallback;
  }
}

export function writeJson(key: string, value: unknown) {
  try {
    localStorage.setItem(key, JSON.stringify(value));
  } catch {
    // storage blocked or full: the setting lasts for this visit only
  }
}

export function loadPrefs(): Prefs {
  // An older version saved a slider from 0 (fastest) to 1 (safest): it becomes the nearest of the three choices.
  const saved = readJson<Partial<Prefs> & { safetyWeight?: number }>(KEY.prefs, {});
  const p = { ...DEFAULT_PREFS, ...saved };
  const fromSlider = (w: number): Preference => (w <= 0.25 ? 'fastest' : w <= 0.65 ? 'balanced' : 'safer');
  return {
    mode: (['walk', 'bike', 'car'] as const).includes(p.mode) ? p.mode : 'walk',
    preference: (['fastest', 'balanced', 'safer'] as const).includes(p.preference) ? p.preference
      : Number.isFinite(saved.safetyWeight) ? fromSlider(saved.safetyWeight as number) : 'balanced',
    alerts: p.alerts !== false,
  };
}
export const savePrefs = (p: Prefs) => writeJson(KEY.prefs, p);

export const loadPlaces = (): SavedPlace[] => readJson<SavedPlace[]>(KEY.places, []).filter((p) => p && Number.isFinite(p.lat));
export const savePlaces = (list: SavedPlace[]) => writeJson(KEY.places, list);

export const loadTrips = (): TripRecord[] => readJson<TripRecord[]>(KEY.trips, []);
export const saveTrips = (list: TripRecord[]) => writeJson(KEY.trips, list.slice(0, 20));

export const newId = () => `${Date.now().toString(36)}${Math.random().toString(36).slice(2, 7)}`;

/** A new home or work replaces the old one (as on the class server). */
export function upsertPlace(list: SavedPlace[], place: Omit<SavedPlace, 'id'>): SavedPlace[] {
  const rest = place.kind === 'saved' ? list : list.filter((p) => p.kind !== place.kind);
  return [...rest, { ...place, id: newId() }];
}

// ---------- screen choices ----------

/** easy: a short Home screen and simple words. satellite: real aerial pictures under the 3D map (only when a tile URL is set). */
export interface UiPrefs { easy: boolean; satellite: boolean }
export const DEFAULT_UI: UiPrefs = { easy: true, satellite: false };
export function loadUi(): UiPrefs {
  const u = { ...DEFAULT_UI, ...readJson<Partial<UiPrefs>>(KEY.ui, {}) };
  return { easy: u.easy !== false, satellite: u.satellite === true };
}
export const saveUi = (u: UiPrefs) => writeJson(KEY.ui, u);

// ---------- Walk with me ----------

export interface Contact { id: string; name: string; phone: string }
export const MAX_CONTACTS = 5;
export interface WalkDest { name: string; lat: number; lng: number }

export interface WalkPrefs {
  /** Minutes between check-ins. */
  intervalMin: number;
  /** Ask when the phone has not moved for this many minutes (0 = off). */
  stoppedMin: number;
  /** Loud alarm when nobody answers. */
  alarm: boolean;
  /** The person read and accepted the limits of the web version. */
  understood: boolean;
}
export const DEFAULT_WALK_PREFS: WalkPrefs = { intervalMin: 10, stoppedMin: 3, alarm: true, understood: false };
export const INTERVAL_CHOICES = [5, 10, 15, 30];
export const STOPPED_CHOICES = [3, 5, 0];

export function loadContacts(): Contact[] {
  return readJson<Contact[]>(KEY.contacts, [])
    .filter((c) => c && typeof c.name === 'string' && typeof c.phone === 'string' && c.name && c.phone)
    .slice(0, MAX_CONTACTS)
    .map((c) => ({ id: String(c.id || newId()), name: c.name.slice(0, 40), phone: c.phone.slice(0, 20) }));
}
export const saveContacts = (list: Contact[]) => writeJson(KEY.contacts, list.slice(0, MAX_CONTACTS));

export function loadWalkPrefs(): WalkPrefs {
  const p = { ...DEFAULT_WALK_PREFS, ...readJson<Partial<WalkPrefs>>(KEY.walkPrefs, {}) };
  return {
    intervalMin: INTERVAL_CHOICES.includes(p.intervalMin) ? p.intervalMin : DEFAULT_WALK_PREFS.intervalMin,
    stoppedMin: STOPPED_CHOICES.includes(p.stoppedMin) ? p.stoppedMin : DEFAULT_WALK_PREFS.stoppedMin,
    alarm: p.alarm !== false,
    understood: p.understood === true,
  };
}
export const saveWalkPrefs = (p: WalkPrefs) => writeJson(KEY.walkPrefs, p);

/** A walk in progress survives a page reload, so a phone that restarts does not forget it. */
export interface StoredWalk { state: WalkState; practice: boolean; dest: WalkDest | null; fix: Fix | null }
const WALK_MAX_AGE_MS = 12 * 60 * 60 * 1000;
export function loadWalkSession(): StoredWalk | null {
  const s = readJson<StoredWalk | null>(KEY.walk, null);
  if (!s || !s.state || !isRunning(s.state)) return null;
  if (!Number.isFinite(s.state.startedAt) || Date.now() - (s.state.startedAt as number) > WALK_MAX_AGE_MS) return null;
  return { state: s.state, practice: s.practice === true, dest: s.dest ?? null, fix: s.fix ?? null };
}
export const saveWalkSession = (s: StoredWalk) => writeJson(KEY.walk, s);
export function clearWalkSession() {
  try { localStorage.removeItem(KEY.walk); } catch { /* storage blocked: nothing to clear */ }
}

// ---------- Ready Check ----------

export interface RcChecklistState {
  /** id -> checked */
  checked: Record<string, boolean>;
}

export interface ReadyCheckCache {
  /** The plan text shown when offline. */
  plan: string;
  /** Short address label entered by the user. */
  addressLabel: string;
  /** Epoch ms when the check was last run. */
  savedAt: number;
  /** Serialised checklist items for offline display. */
  checklist: { id: string; text: string; hazard: string }[];
  /** Which checklist item ids are ticked. */
  checked: Record<string, boolean>;
}

export function loadReadyCheck(): ReadyCheckCache | null {
  return readJson<ReadyCheckCache | null>(KEY.readyCheck, null);
}

export function saveReadyCheck(cache: ReadyCheckCache) {
  writeJson(KEY.readyCheck, cache);
}

export function saveReadyCheckChecked(checked: Record<string, boolean>) {
  const existing = loadReadyCheck();
  if (existing) writeJson(KEY.readyCheck, { ...existing, checked });
}
