// How a change of screen changes the browser history, so Back stays short and predictable.
// Home is Go somewhere: the map with the From and To bar, because CrimeRadar is a navigation app first. The other screens work like
// tabs: from Home, a screen adds one entry (Back returns to Home); from screen to screen, the entry is replaced (no pile of entries).
// Trip guidance is a flow: it adds one entry, and ending it removes that entry. Pure functions, so they can be tested
// (tests/nav.test.ts).

export type View = 'home' | 'explore' | 'directions' | 'parking' | 'assistant' | 'alerts' | 'places' | 'trip' | 'walk' | 'ready-check';
export type HistoryOp = 'none' | 'push' | 'replace' | 'back';

/** The screen the app opens on, and the one Back returns to: From and To on the map. ('home' is an old link to it.) */
export const HOME: View = 'directions';

export interface NavState {
  /** The entry under the current screen is Home, because a screen was opened from Home. */
  fromHome: boolean;
  /** Trip guidance added an entry that ending the trip should remove. */
  inTrip: boolean;
}

export const NAV_START: NavState = { fromHome: false, inTrip: false };

export function navStep(from: View, to: View, st: NavState): { op: HistoryOp; st: NavState } {
  if (from === to) return { op: 'none', st };
  if (to === 'trip') return { op: 'push', st: { ...st, inTrip: true } };
  if (from === 'trip' && st.inTrip) {
    // Ending the flow removes its entry. The screen under it is Home (Go somewhere).
    return to === HOME
      ? { op: 'back', st: { ...st, inTrip: false } }
      : { op: 'replace', st: { ...st, inTrip: false } };
  }
  if (to === HOME) return st.fromHome ? { op: 'back', st: { ...st, fromHome: false } } : { op: 'replace', st };
  if (from === HOME) return { op: 'push', st: { ...st, fromHome: true } };
  return { op: 'replace', st };
}
