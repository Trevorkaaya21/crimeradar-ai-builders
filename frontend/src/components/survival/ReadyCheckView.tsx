// Ready Check panel: home address + household toggles → hazard exposure + AI plan + checklist.
// Lives next to the survival features (components/survival/).
//
// Flow:
//   1. User enters an address (place search) OR taps "My location".
//   2. Four household toggles: Kids, Pets, Mobility help, No car.
//   3. POST /api/ready-check → scores, Granite 4 plan, structured checklist.
//   4. Result is saved to localStorage so the plan survives offline.
//   5. Checklist items are individually checkable; a ready-score shows done/total.
//   6. The nearest safe place for the top hazard has a "Get directions" button that
//      triggers the routeTo callback (the same flow as PlacesView).

import { useCallback, useEffect, useRef, useState } from 'react';
import { api, errorMessage, type RcChecklistItem, type RcRecommendation, type ReadyCheckResult } from '../../api';
import { useApp } from '../../context';
import { isAbort } from '../../lib/format';
import { searchPlaces, type Place } from '../../lib/places';
import { kindColor } from '../../lib/hazards';
import type { LatLng } from '../../lib/geo';
import {
  loadReadyCheck, saveReadyCheck, saveReadyCheckChecked,
  type ReadyCheckCache,
} from '../../lib/storage';
import LocationBar from '../LocationBar';
import { Icon, Ring } from '../ui';

// ---- types ------------------------------------------------------------------

interface Household { kids: boolean; pets: boolean; mobilityHelp: boolean; noCar: boolean }
const DEFAULT_HH: Household = { kids: false, pets: false, mobilityHelp: false, noCar: false };
const TOGGLES: { key: keyof Household; label: string; icon: string }[] = [
  { key: 'kids',         label: 'Kids',          icon: 'users'  },
  { key: 'pets',         label: 'Pets',          icon: 'heart'  },
  { key: 'mobilityHelp', label: 'Mobility help', icon: 'walk'   },
  { key: 'noCar',        label: 'No car',        icon: 'car'    },
];

interface Props {
  /** Opens the Directions screen pre-filled with a destination. */
  onRoute: (to: LatLng & { name: string; detail: string; safeKind?: string }) => void;
}

// ---- helpers ----------------------------------------------------------------

const LEVEL_CLASS: Record<string, string> = {
  high: 'rc-level-high', moderate: 'rc-level-moderate', low: 'rc-level-low',
};
const LEVEL_LABEL: Record<string, string> = { high: 'High', moderate: 'Moderate', low: 'Low' };
const METHOD_LABEL: Record<string, string> = {
  model: 'Written by Granite 4', template: 'Template plan', 'template-fallback': 'Template (model draft rejected)',
};
const HAZARD_COLOR: Record<string, string> = {
  tsunami: '#1b6ca8', flood: '#5a8c2a', earthquake: '#7a4a1a', volcano: '#a83220',
};

function hazardColor(h: string) { return HAZARD_COLOR[h] ?? 'var(--brand)'; }

// ---- sub-components ---------------------------------------------------------

function HazardBadge({ level }: { level: string }) {
  return <span className={`rc-badge ${LEVEL_CLASS[level] ?? 'rc-level-low'}`}>{LEVEL_LABEL[level] ?? level}</span>;
}

function ScoreRing({ score, level }: { score: number; level: string }) {
  const color = level === 'high' ? 'var(--high)' : level === 'moderate' ? 'var(--elevated)' : 'var(--low)';
  return <Ring value={score} size={48} stroke={5} color={color} />;
}

function RecommendationCard({ rec, onRoute }: { rec: RcRecommendation; onRoute: Props['onRoute'] }) {
  const [open, setOpen] = useState(false);
  const topPlace = rec.places[0] ?? null;
  const topArea  = rec.areas[0]  ?? null;
  const dest = topPlace ?? topArea;

  return (
    <div className="rc-rec" style={{ '--hc': hazardColor(rec.hazard) } as React.CSSProperties}>
      <div className="rc-rec-head">
        <ScoreRing score={rec.score} level={rec.level} />
        <div className="rc-rec-title">
          <span className="rc-rec-name">{rec.hazardLabel}</span>
          <HazardBadge level={rec.level} />
        </div>
      </div>

      {rec.outlook.length > 0 && (
        <div className="rc-warning" role="alert">
          <Icon name="alert" className="icon-sm" />
          <span>{rec.outlook[0].title}</span>
        </div>
      )}

      {dest && (
        <div className="rc-place-row">
          <span className="kind-dot" style={{ background: topPlace ? kindColor(topPlace.kind) : '#2d8a55' }} aria-hidden="true" />
          <div className="rc-place-info">
            <b>{topPlace ? (topPlace.name || topPlace.kindLabel) : 'Safer area'}</b>
            <span>
              {topPlace ? `${topPlace.kindLabel} · ` : ''}
              {Math.round(dest.distanceM / 100) / 10} km away
            </span>
          </div>
          <button
            className="btn btn-secondary btn-sm"
            type="button"
            onClick={() => onRoute({
              lat: dest.lat, lng: dest.lng,
              name: topPlace ? (topPlace.name || topPlace.kindLabel) : 'Safer area',
              detail: topPlace ? `${topPlace.kindLabel} · safe place for ${rec.hazardLabel}` : (topArea?.reason ?? 'Safer area'),
              safeKind: topPlace?.kind,
            })}
          >
            <Icon name="route" className="icon-sm" />Directions
          </button>
        </div>
      )}

      {rec.advice && (
        <details className="rc-advice" open={open} onToggle={(e) => setOpen((e.currentTarget as HTMLDetailsElement).open)}>
          <summary><Icon name="info" className="icon-sm" />{open ? 'Hide advice' : 'What to do'}</summary>
          <p>{rec.advice}</p>
        </details>
      )}

      {rec.householdNotes.length > 0 && (
        <ul className="rc-notes">
          {rec.householdNotes.map((n, i) => <li key={i}>{n}</li>)}
        </ul>
      )}
    </div>
  );
}

function ChecklistSection({
  items, checked, onChange,
}: {
  items: RcChecklistItem[];
  checked: Record<string, boolean>;
  onChange: (id: string, val: boolean) => void;
}) {
  const done = items.filter((i) => checked[i.id]).length;
  const pct = items.length ? Math.round((done / items.length) * 100) : 0;

  return (
    <section className="rc-checklist-section" aria-label="Preparedness checklist">
      <div className="rc-cl-head">
        <span className="section-title">Checklist</span>
        <span className="rc-score">
          <b>{done}</b>/{items.length} done
          <span className="rc-score-pct" aria-label={`${pct}% complete`}
            style={{ '--pct': `${pct}%` } as React.CSSProperties} />
        </span>
      </div>
      <ul className="rc-cl-list">
        {items.map((item) => (
          <li key={item.id} className={`rc-cl-item${checked[item.id] ? ' is-done' : ''}`}>
            <label>
              <input
                type="checkbox"
                checked={!!checked[item.id]}
                onChange={(e) => onChange(item.id, e.target.checked)}
              />
              <span className="rc-cl-check" aria-hidden="true"><Icon name="check" className="icon-sm" /></span>
              <span className="rc-cl-text">{item.text}</span>
            </label>
            <span className="rc-cl-hazard" style={{ background: hazardColor(item.hazard) }} aria-label={item.hazard} />
          </li>
        ))}
      </ul>
    </section>
  );
}

// ---- address search input ---------------------------------------------------

function AddressInput({ value, onPick }: { value: Place | null; onPick: (p: Place) => void }) {
  const [text, setText] = useState(value?.name ?? '');
  const [results, setResults] = useState<Place[]>([]);
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const seq = useRef(0);

  useEffect(() => { setText(value?.name ?? ''); }, [value]);

  const search = useCallback((q: string) => {
    if (q.length < 3) { setResults([]); return; }
    const mine = ++seq.current;
    setBusy(true);
    searchPlaces(q).then((r) => { if (mine === seq.current) { setResults(r.slice(0, 6)); setBusy(false); } })
                   .catch(() => { if (mine === seq.current) setBusy(false); });
  }, []);

  return (
    <div className="place-field rc-addr-field">
      <span className="marker marker-to" aria-hidden="true" />
      <label className="sr-only" htmlFor="rc-addr">Home address</label>
      <input
        id="rc-addr"
        type="text"
        placeholder="Enter home address…"
        autoComplete="off"
        spellCheck={false}
        value={text}
        onChange={(e) => { setText(e.target.value); setOpen(true); search(e.target.value); }}
        onFocus={() => setOpen(true)}
        onBlur={() => window.setTimeout(() => setOpen(false), 150)}
      />
      {busy && <span className="btn-spinner" aria-hidden="true" />}
      {open && results.length > 0 && (
        <ul className="suggest" role="listbox" aria-label="Address suggestions" onMouseDown={(e) => e.preventDefault()}>
          {results.map((p, i) => (
            <li key={i} role="option" aria-selected={false} onClick={() => { onPick(p); setOpen(false); setResults([]); }}>
              <span className="s-icon"><Icon name="pin" className="icon-sm" /></span>
              <span>
                <div className="s-name">{p.name}</div>
                {p.detail && <div className="s-detail">{p.detail}</div>}
              </span>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

// ---- main component ---------------------------------------------------------

export default function ReadyCheckView({ onRoute }: Props) {
  const { location } = useApp();
  const [hh, setHh] = useState<Household>(DEFAULT_HH);
  const [address, setAddress] = useState<Place | null>(null);
  const [useGps, setUseGps] = useState(false);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [result, setResult] = useState<ReadyCheckResult | null>(null);
  const [checked, setChecked] = useState<Record<string, boolean>>({});

  // Load cached plan and checked state from localStorage.
  const [cache] = useState<ReadyCheckCache | null>(() => loadReadyCheck());
  useEffect(() => {
    if (cache) setChecked(cache.checked ?? {});
  }, [cache]);

  const toggleHh = (key: keyof Household) =>
    setHh((h) => ({ ...h, [key]: !h[key] }));

  const target = useGps ? location : address;

  const run = useCallback(async () => {
    if (!target) return;
    setLoading(true);
    setError(null);
    const ctrl = new AbortController();
    try {
      const r = await api.readyCheck({ lat: target.lat, lng: target.lng, household: hh }, ctrl.signal);
      setResult(r);
      // Preserve existing checked state for items that survive; reset new ones to unchecked.
      setChecked((prev) => {
        const next: Record<string, boolean> = {};
        for (const item of r.checklist) next[item.id] = prev[item.id] ?? false;
        return next;
      });
      // Persist plan + checklist offline.
      saveReadyCheck({
        plan: r.plan,
        addressLabel: 'name' in target ? (target as Place).name : `${target.lat.toFixed(4)}, ${target.lng.toFixed(4)}`,
        savedAt: Date.now(),
        checklist: r.checklist,
        checked: {},       // reset ticks on a fresh run
      });
    } catch (e) {
      if (!isAbort(e)) setError(errorMessage(e, 'ready check'));
    } finally {
      setLoading(false);
    }
  }, [target, hh]);

  const onCheck = useCallback((id: string, val: boolean) => {
    setChecked((prev) => {
      const next = { ...prev, [id]: val };
      saveReadyCheckChecked(next);
      return next;
    });
  }, []);

  const checklist = result?.checklist ?? cache?.checklist ?? [];
  const plan      = result?.plan     ?? cache?.plan     ?? null;
  const donePct   = checklist.length ? Math.round(Object.values(checked).filter(Boolean).length / checklist.length * 100) : 0;

  return (
    <section className="rc-view" aria-label="Household ready check">

      {/* ---- location ---- */}
      <div className="section">
        <div className="section-title">Your home</div>
        <div className="rc-loc-row">
          <AddressInput value={address} onPick={(p) => { setAddress(p); setUseGps(false); }} />
          <button
            className={`btn btn-sm${useGps ? ' btn-primary' : ' btn-secondary'}`}
            type="button"
            disabled={!location}
            title={location ? 'Use your current location' : 'Set your location first'}
            onClick={() => setUseGps((v) => !v)}
          >
            <Icon name="locate" className="icon-sm" />
            {useGps ? 'Using GPS' : 'My location'}
          </button>
        </div>
        {!location && <LocationBar compact />}
      </div>

      {/* ---- household toggles ---- */}
      <div className="section">
        <div className="section-title">Household</div>
        <div className="rc-toggles">
          {TOGGLES.map(({ key, label, icon }) => (
            <label key={key} className="chip">
              <input type="checkbox" checked={hh[key]} onChange={() => toggleHh(key)} />
              <span>
                <Icon name={icon} className="icon-sm" />
                {label}
              </span>
            </label>
          ))}
        </div>
      </div>

      {/* ---- run button ---- */}
      <div className="section">
        <button
          className="btn btn-primary btn-block"
          type="button"
          disabled={!target || loading}
          onClick={run}
          aria-busy={loading}
        >
          {loading ? <><span className="spinner" aria-hidden="true" />Checking…</> : <><Icon name="shield" className="icon-sm" />Check my household's readiness</>}
        </button>
        {error && <p className="form-error" role="alert">{error}</p>}
      </div>

      {/* ---- offline banner ---- */}
      {!result && cache && (
        <div className="rc-offline-banner">
          <Icon name="clock" className="icon-sm" />
          Showing saved plan from {new Date(cache.savedAt).toLocaleDateString()} for {cache.addressLabel}.
          {donePct > 0 && <> You are {donePct}% prepared.</>}
        </div>
      )}

      {/* ---- exposure scores ---- */}
      {result && result.exposure.length > 0 && (
        <div className="section">
          <div className="section-title">Hazard exposure at this location</div>
          <div className="rc-exposure-grid">
            {result.exposure.map((e) => (
              <div key={e.hazard} className="rc-exp-cell">
                <span className="rc-exp-label">{e.hazardLabel}</span>
                <ScoreRing score={e.score} level={e.level} />
                <HazardBadge level={e.level} />
              </div>
            ))}
          </div>
          {!result.location.inRegion && (
            <p className="hint">This location is outside the scored area. Scores may be unavailable.</p>
          )}
        </div>
      )}

      {/* ---- per-hazard recommendations ---- */}
      {result && result.recommendations.length > 0 && (
        <div className="section">
          <div className="section-title">Recommendations</div>
          {result.recommendations.map((rec) => (
            <RecommendationCard key={rec.hazard} rec={rec} onRoute={onRoute} />
          ))}
        </div>
      )}

      {/* ---- plan ---- */}
      {plan && (
        <div className="section">
          <div className="section-title">
            Preparedness plan
            {result && <small>{METHOD_LABEL[result.method] ?? result.method}</small>}
          </div>
          <div className="rc-plan">
            <p>{plan}</p>
          </div>
          {result && !result.check.passed && result.check.flaggedWording.length > 0 && (
            <p className="hint rc-hint-warn">Note: some wording was reviewed by the checker.</p>
          )}
        </div>
      )}

      {/* ---- active outlook items ---- */}
      {result && result.outlook.length > 0 && (
        <div className="section">
          <div className="section-title">Active warnings near you</div>
          <ul className="rc-outlook-list">
            {result.outlook.map((it) => (
              <li key={it.id} className="rc-outlook-item">
                <Icon name="alert" className="icon-sm" />
                <div>
                  <b>{it.title}</b>
                  {it.summary && <p>{it.summary}</p>}
                  <span className="hint">{it.distanceKm} km away · {it.hazardLabel}</span>
                </div>
              </li>
            ))}
          </ul>
        </div>
      )}

      {/* ---- checklist ---- */}
      {checklist.length > 0 && (
        <ChecklistSection items={checklist} checked={checked} onChange={onCheck} />
      )}

      {/* ---- disclaimer ---- */}
      {result && (
        <p className="hint rc-disclaimer">{result.disclaimer}</p>
      )}
    </section>
  );
}
