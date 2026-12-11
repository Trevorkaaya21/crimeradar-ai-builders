// The panel: on a computer a drawer next to the rail at the left edge, open only while a feature is chosen there (Home is the map
// with the From and To bar, and has no panel); its close button goes back Home. On a phone it is a bottom sheet. It holds the
// CONTENT of the screen you are on: the screen's title (with the same icon as its rail item), the top alert, the screen itself and
// the footer. The controls that change the map (MapTools, TopBar) are on the map, so nothing is offered in two places.

import { useEffect, useRef, type ReactNode } from 'react';
import { DEMO_FORCED, useServerState, type Alert } from '../api';
import { useSheet } from '../hooks/useSheet';
import { severityColor } from '../lib/format';
import type { View } from '../lib/nav';
import { Icon, Logo } from './ui';

export type { View } from '../lib/nav';

/** The title, one line under it and the icon of the tab, for the screens that do not have a header of their own. */
const TITLES: Partial<Record<View, { title: string; sub: string; icon: string }>> = {
  explore: { title: 'Crime map', sub: 'See where crimes happen', icon: 'map' },
  directions: { title: 'Go somewhere', sub: 'Find the safest way to get there', icon: 'route' },
  parking: { title: 'Parking', sub: 'Where a car is least likely to be broken into', icon: 'car' },
  assistant: { title: 'Ask CrimeRadar', sub: 'Ask about a trip in plain words', icon: 'message' },
  places: { title: 'Safe places', sub: 'Find a safe place close to you', icon: 'shield' },
  alerts: { title: 'Alerts', sub: 'See warnings near you', icon: 'bell' },
  'ready-check': { title: 'Ready check', sub: 'Is your household prepared?', icon: 'check' },
};

/** Where the data comes from right now: the live API, the saved demo answers, or nothing (the API is asleep or down). */
function ServerPill() {
  const { state } = useServerState();
  const demo = DEMO_FORCED || state === 'demo';
  const live = !demo && state === 'awake';
  const text = demo ? 'Saved demo' : state === 'waking' ? 'Waking up' : state === 'down' ? 'Offline' : state === 'awake' ? 'Live' : 'Connecting';
  const tip = demo ? 'Real answers saved from the CrimeRadar API (open the page without ?demo=1 for live data).'
    : live ? 'Live data from the CrimeRadar API.' : state === 'waking' ? 'The free server is starting; it takes about a minute.' : state === 'down' ? 'The CrimeRadar API did not answer.' : 'Connecting to the CrimeRadar API.';
  return <span className="mode-pill" title={tip}><span className={live ? 'live-dot' : 'live-dot is-offline'} aria-hidden="true" />{text}</span>;
}

interface Props {
  view: View;
  /** The brand goes Home. */
  onHome: () => void;
  alerts: Alert[];
  /** The top alert opens the Alerts screen. */
  onAlerts: () => void;
  children: ReactNode;
}

export default function Panel({ view, onHome, alerts, onAlerts, children }: Props) {
  // On phones the panel is a bottom sheet you drag (hooks/useSheet.ts): Walk with me opens it fully; the other screens
  // open at half height, so the map stays in view.
  const open = view === 'walk';
  const panel = useRef<HTMLElement>(null);
  // A trip starts small: the map leads (like navigating in Apple Maps), with the trip card at the bottom.
  const startSize = open ? 'full' : view === 'trip' ? 'min' : 'peek';
  const { phone, size, setSize, toggle, handleProps } = useSheet(panel, startSize);
  useEffect(() => { setSize(startSize); }, [startSize, setSize]);
  const expanded = phone ? size === 'full' : open;
  // The time bar on the map steps aside while the sheet covers the map (see controls.css).
  useEffect(() => {
    document.body.classList.toggle('panel-expanded', expanded);
    return () => document.body.classList.remove('panel-expanded');
  }, [expanded]);
  // Every screen uses the same scroll area, so a new screen starts at its top (not at the last screen's scroll position).
  const body = useRef<HTMLDivElement>(null);
  useEffect(() => { body.current?.scrollTo({ top: 0 }); panel.current?.scrollTo({ top: 0 }); }, [view]);
  const topAlert = alerts[0];
  const head = TITLES[view];
  const brand = <><Logo /><span className="wordmark">Crime<b>Radar</b></span></>;

  return (
    <aside ref={panel} className={`panel${expanded ? ' is-expanded' : ''}${phone ? ` sheet-${size}` : ''}`} aria-label="CrimeRadar">
      <button className="sheet-handle" type="button" aria-label={size === 'full' ? 'Make the panel smaller' : 'Make the panel bigger'}
        aria-expanded={size === 'full'} {...handleProps} onClick={toggle} />
      <header className="panel-head">
        {/* During a trip the brand is not a button: leaving a trip takes the End trip button. */}
        {view === 'trip'
          ? <div className="brand">{brand}</div>
          : <button className="brand" type="button" title="Home" aria-label="CrimeRadar home" onClick={onHome}>{brand}</button>}
        <span className="head-pills">
          {/* Walk with me needs no server, so it has no pill. */}
          {view !== 'walk' && <ServerPill />}
        </span>
        {/* On a computer: close the panel and go back to the map with the From and To bar. (During a trip, End trip does that.) */}
        {view !== 'trip' && (
          <button className="panel-close" type="button" aria-label="Close the panel and go back to the map" title="Close" onClick={onHome}>
            <Icon name="x" />
          </button>
        )}
      </header>
      {topAlert && (
        <button className="alert-banner" type="button" style={{ '--sev': severityColor(topAlert.severity) } as React.CSSProperties} onClick={onAlerts}>
          <Icon name="alert" className="icon-sm" />
          <span className="banner-text">
            {topAlert.demo && <b className="demo-tag">DEMO</b>}
            {topAlert.headline || topAlert.event}
            {alerts.length > 1 && <small> +{alerts.length - 1} more</small>}
          </span>
        </button>
      )}
      {head && (
        <div className="view-head">
          <span className="view-badge" aria-hidden="true"><Icon name={head.icon} /></span>
          <div>
            <h1>{head.title}</h1>
            <p>{head.sub}</p>
          </div>
        </div>
      )}
      <div className="panel-body" ref={body}>
        {children}
        {/* The safety note is one short line on every screen. The rest, and the map credits, open from it. */}
        <footer className="panel-foot">
          <p><b>CrimeRadar is a helper, not a replacement for official alerts.</b> In danger, call 911.</p>
          <details>
            <summary>About this app and the map credits</summary>
            <p>
              CrimeRadar does not replace emergency services. In danger, call 911 and follow official instructions.
              Map © OpenStreetMap contributors, OpenFreeMap; terrain: AWS Terrain Tiles; crime reports: Seattle Police Department open data;
              routes: OSRM and Valhalla (FOSSGIS); place search: Photon.
            </p>
          </details>
        </footer>
      </div>
    </aside>
  );
}
