// CrimeRadar: the CrimeRadar design and features (Explore, safe Directions, Trip mode with danger alerts)
// plus CrimeRadar's alerts, safe places, hazard outlook and map-first survival mode.

import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { api, errorMessage, type RiskMeta } from './api';
import { AppContext, requestGps, type AppServices, type ToastOpts, type UserLocation } from './context';
import AccountMenu from './components/AccountMenu';
import SignIn from './components/auth/SignIn';
import ReportSheet from './components/reports/ReportSheet';
import AlertsView from './components/alerts/AlertsView';
import AssistantView, { initialChat, type ChatState } from './components/assistant/AssistantView';
import DirectionsView, { initialDir, type DirState, type StartTrip } from './components/directions/DirectionsView';
import HelpSheet from './components/easy/HelpSheet';
import ExploreView from './components/explore/ExploreView';
import MapTools from './components/MapTools';
import NavDock, { type WalkNav } from './components/NavDock';
import { Boot, DangerBanner, PickBanner, Toast, type ToastState } from './components/Overlays';
import Panel from './components/Panel';
import ParkingView, { initialPark, type ParkState } from './components/parking/ParkingView';
import PlacesView from './components/places/PlacesView';
import { ServerBanner } from './components/ServerBanner';
import ReadyCheckView from './components/survival/ReadyCheckView';
import SurvivalView from './components/survival/SurvivalView';
import { useCompanion } from './components/companion/useCompanion';
import TopBar from './components/TopBar';
import TripView from './components/trip/TripView';
import AlertScreen from './components/walk/AlertScreen';
import CheckInOverlay from './components/walk/CheckInOverlay';
import WalkView from './components/walk/WalkView';
import { Floating } from './components/ui';
import { useActiveAlerts, useAlertsStatus, useHazards, useNearestPlaces, useOutlook, useSafeAreas } from './hooks/safety';
import { useMapBoot } from './hooks/useMapBoot';
import { useOverlays } from './hooks/useOverlays';
import { usePassiveAlerts } from './hooks/usePassiveAlerts';
import { useSurvival } from './hooks/useSurvival';
import { useWalk } from './hooks/useWalk';
import { useLive } from './hooks/useLive';
import type { TripPlan } from './hooks/useTripRunner';
import { isDarkHour, seattleClock } from './lib/clock';
import { DangerAlerts, type DangerNotice } from './lib/danger';
import { loadHeatmap } from './lib/heatmap';
import type { LiveMarker } from './lib/map/controller';
import { agoText, crimesAhead, type CrimeAlert } from './lib/reports';
import { clearSession, loadSession, type Session } from './lib/session';
import { DEMO_START, inSeattle, type LatLng } from './lib/geo';
import { closeLayer, openLayer, toggleLayer, useLayer } from './lib/layerStore';
import { SATELLITE_AVAILABLE } from './lib/map/style';
import { HOME, NAV_START, navStep, type NavState, type View } from './lib/nav';
import {
  loadPlaces, loadPrefs, loadTrips, loadUi, newId, savePlaces, savePrefs, saveTrips, saveUi,
  type Prefs, type SavedPlace, type TripRecord, type UiPrefs,
} from './lib/storage';
import { guidanceSteps, levelSpans, routeCoords } from './lib/trip';
import { clockText, secondsLeft } from './lib/walk';

const VIEWS: View[] = ['explore', 'directions', 'parking', 'assistant', 'alerts', 'places', 'trip', 'walk', 'ready-check'];
// The app opens on Home: the map with the From and To bar (Go somewhere). An old link to #/home opens it too.
const viewFromHash = (): View => {
  const v = location.hash.replace(/^#\/?/, '') as View;
  return VIEWS.includes(v) ? v : HOME;
};
let tripSeq = 0;

export default function App() {
  const mapEl = useRef<HTMLDivElement>(null);
  const { booted, error, retry } = useMapBoot(mapEl);
  const ctrl = booted?.ctrl ?? null;

  // ---- API labels (the lenses and the data window); the client retries while the free server wakes up ----
  const [meta, setMeta] = useState<RiskMeta | null>(null);
  useEffect(() => {
    const c = new AbortController();
    api.health(c.signal).catch(() => undefined);
    api.riskMeta(c.signal).then(setMeta).catch(() => undefined);
    return () => c.abort();
  }, []);

  // ---- the crime blocks of the current hour, under every screen that shows none of its own (Crime hotspots switch) ----
  useEffect(() => {
    if (!ctrl) return;
    const c = new AbortController();
    let timer = 0;
    const load = () => {
      const { hour, weekend } = seattleClock();
      loadHeatmap('walk', weekend ? 'weekend' : 'weekday', hour, 'elevated', c.signal)
        .then((fc) => ctrl.setAmbientRisk(fc)).catch(() => undefined);
      // Again at the start of the next hour.
      const now = new Date();
      timer = window.setTimeout(load, (60 - now.getMinutes()) * 60_000 - now.getSeconds() * 1000 + 5_000);
    };
    load();
    return () => { c.abort(); window.clearTimeout(timer); ctrl.setAmbientRisk(null); };
  }, [ctrl]);

  // ---- personal data (this browser only) ----
  const [prefs, setPrefsState] = useState<Prefs>(loadPrefs);
  const [places, setPlacesState] = useState<SavedPlace[]>(loadPlaces);
  const [trips, setTrips] = useState<TripRecord[]>(loadTrips);
  const setPrefs = useCallback((p: Prefs) => { setPrefsState(p); savePrefs(p); }, []);
  const setPlaces = useCallback((l: SavedPlace[]) => { setPlacesState(l); savePlaces(l); }, []);
  const addTrip = useCallback((t: TripRecord) => setTrips((list) => { const next = [t, ...list].slice(0, 20); saveTrips(next); return next; }), []);
  // Screen choices: Easy mode (a short Home, simple words) and the satellite view.
  const [ui, setUi] = useState<UiPrefs>(loadUi);
  const setEasy = useCallback((on: boolean) => setUi((u) => { const next = { ...u, easy: on }; saveUi(next); return next; }), []);

  // ---- toast, pick mode, 3D ----
  const [toast, setToast] = useState<ToastState | null>(null);
  const showToast = useCallback((message: string, opts: ToastOpts = {}) => setToast({ id: Date.now(), message, duration: opts.duration ?? 5000, ...opts }), []);

  // ---- the demo sign-in (the map loads behind the sign-in page) ----
  const [session, setSession] = useState<Session | null>(loadSession);
  const signOut = useCallback(() => { clearSession(); setSession(null); }, []);
  const closeToast = useCallback(() => setToast(null), []);
  const [pickLabel, setPickLabel] = useState<string | null>(null);
  const [threeD, setThreeDState] = useState(true);
  const setThreeD = useCallback((on: boolean) => { setThreeDState(on); ctrl?.set3D(on); }, [ctrl]);
  // The satellite view is a 3D view: turning it on also tilts the map.
  const setSatellite = useCallback((on: boolean) => {
    if (!SATELLITE_AVAILABLE) return;
    setUi((u) => { const next = { ...u, satellite: on }; saveUi(next); return next; });
    if (on && !threeD) setThreeD(true);
  }, [threeD, setThreeD]);
  useEffect(() => { ctrl?.setSatellite(ui.satellite && SATELLITE_AVAILABLE); }, [ctrl, ui.satellite]);
  const startPick = useCallback((label: string, cb: (p: LatLng) => void) => {
    if (!ctrl) return;
    setPickLabel(label);
    ctrl.pick((p) => { setPickLabel(null); cb(p); });
  }, [ctrl]);
  const cancelPick = () => { ctrl?.pick(null); setPickLabel(null); };

  // ---- location ----
  const [userLocation, setUserLocation] = useState<UserLocation | null>(null);
  useEffect(() => { ctrl?.setMe(userLocation); }, [ctrl, userLocation]);
  const locate = useCallback(async () => {
    const l = await requestGps();
    setUserLocation(l);
    return l;
  }, []);
  // Walk with me: the walk keeps the map's "you are here" dot up to date.
  const walk = useWalk({
    onFix: (p) => setUserLocation({ lat: p.lat, lng: p.lng, accuracyM: p.accuracyM, source: p.practice ? 'demo' : 'gps' }),
  });
  useEffect(() => {
    if (!ctrl) return;
    ctrl.onContext = (p) => {
      setUserLocation({ ...p, source: 'map' });
      showToast('Location set here. Alerts and safe places use this point.');
    };
    // If the satellite pictures cannot load, the map falls back to the normal 3D map (the choice is kept).
    ctrl.onSatelliteFailed = () => {
      setUi((u) => ({ ...u, satellite: false }));
      showToast('Satellite pictures are not available right now. Showing the normal 3D map.', { duration: 7000 });
    };
    ctrl.intro(true);
  }, [ctrl, showToast]);

  // ---- danger alerts ----
  const [notice, setNotice] = useState<DangerNotice | null>(null);
  const closeNotice = useCallback(() => setNotice(null), []);
  const danger = useMemo(() => new DangerAlerts(setNotice), []);

  // ---- views ----
  const [view, setViewState] = useState<View>(viewFromHash);
  const viewRef = useRef(view);
  const navRef = useRef<NavState>(NAV_START);
  // One owner for the history (lib/nav.ts): the main screens replace each other, and a trip adds one entry that ending it removes.
  const setView = useCallback((to: View) => {
    const { op, st } = navStep(viewRef.current, to, navRef.current);
    navRef.current = st;
    if (op === 'none') return;
    closeLayer();
    viewRef.current = to;
    setViewState(to);
    const hash = `#/${to}`;
    if (op === 'back') history.back();
    else if (location.hash !== hash) { if (op === 'push') location.hash = hash; else history.replaceState(history.state, '', hash); }
  }, []);
  useEffect(() => {
    // The address changed (Back, Forward or a link): the screen changes, so an open layer closes.
    const on = () => { const v = viewFromHash(); viewRef.current = v; setViewState(v); closeLayer(); };
    window.addEventListener('hashchange', on);
    return () => window.removeEventListener('hashchange', on);
  }, []);
  // At most one layer over the map: the Layers menu, the You menu or the Help sheet (lib/layerStore.ts).
  const layer = useLayer();
  const menuOpen = layer === 'account';
  const helpOpen = layer === 'help';
  const closeMenu = useCallback(() => closeLayer('account'), []);
  const closeHelp = useCallback(() => closeLayer('help'), []);
  // Switching screens from the bar on the map also closes any open layer.
  const go = useCallback((v: View) => { closeLayer(); setView(v); }, [setView]);
  const [dir, setDir] = useState<DirState>(() => initialDir(loadPrefs().mode));
  const [park, setPark] = useState<ParkState>(initialPark);
  const [chat, setChat] = useState<ChatState>(initialChat);
  const [plan, setPlan] = useState<TripPlan | null>(null);
  // A trip address with no trip (a reload, or Forward) goes back to Go somewhere. Leaving the trip screen any other way ends the trip.
  useEffect(() => { if (view === 'trip' && !plan) setView('directions'); }, [view, plan, setView]);
  useEffect(() => { if (view !== 'trip' && plan) { setPlan(null); setNotice(null); } }, [view, plan]);

  // ---- CrimeRadar data ----
  const hazards = useHazards();
  const alertsState = useActiveAlerts(userLocation);

  // ---- live crime alerts: reports from users and live 911 dispatches, for the whole city ----
  const liveMarker = useCallback((a: CrimeAlert): LiveMarker => ({
    id: a.id, lat: a.lat, lng: a.lng, kind: a.source === 'report' ? 'report' : 'crime', title: a.title,
    fresh: Date.now() - Date.parse(a.time) < 30 * 60_000,
    lines: [
      `${agoText(a.time)} · ${a.source === 'report' ? `reported by ${a.report?.reporter ?? 'a user'} (unverified)` : a.source === 'fire' ? 'Seattle Fire 911 dispatch' : 'Seattle Police 911 call'}`,
      a.detail, a.report?.story ? (a.report.story.length > 140 ? `${a.report.story.slice(0, 140)}…` : a.report.story) : null,
      a.avoid ? 'Avoid this spot for now.' : null,
    ].filter((x): x is string => !!x),
  }), []);
  const live = useLive({
    enabled: session !== null, here: userLocation,
    onAlert: (text, a) => showToast(text, { duration: 9000, actionLabel: 'View', onAction: () => { go('alerts'); ctrl?.showLive(liveMarker(a)); } }),
  });
  useEffect(() => {
    if (!ctrl) return;
    const recent = live.crimes.filter((a) => a.source !== 'police').map(liveMarker);
    const other = live.emergencies.map((d): LiveMarker => ({
      id: d.id, lat: d.lat, lng: d.lng, kind: d.kind, title: d.label, fresh: Date.now() - Date.parse(d.time) < 30 * 60_000,
      lines: [`${agoText(d.time)} · Seattle Fire 911 dispatch`, d.detail],
    }));
    ctrl.setLive([...other, ...recent]);
  }, [ctrl, live.crimes, live.emergencies, liveMarker]);
  const reportOpen = layer === 'report';
  const closeReport = useCallback(() => closeLayer('report'), []);
  const { status, error: statusError } = useAlertsStatus(view === 'alerts');
  const survival = useSurvival(alertsState.data, hazards);
  const outlook = useOutlook(view === 'alerts' ? userLocation : null);
  const [placesHazard, setPlacesHazard] = useState<string | null>(null);
  const shownPlacesHazard = placesHazard ?? survival.topHazard ?? 'other';
  const nearest = useNearestPlaces(view === 'places' && !survival.on ? userLocation : null, shownPlacesHazard, 5);
  const safeAreas = useSafeAreas(view === 'places' && !survival.on ? userLocation : null, shownPlacesHazard);
  const [showPlaces, setShowPlaces] = useState(true);
  const [showAreas, setShowAreas] = useState(true);
  const [hazardLayer, setHazardLayer] = useState<string | null>(null);
  const overlays = useOverlays(ctrl, {
    placesMinZoom: view === 'places' || survival.on ? 11.5 : 14.5,
    showPlaces: showPlaces && (view !== 'explore' || survival.on), showAreas: showAreas || survival.on, hazardLayer,
    alertsKey: survival.alerts.map((a) => String(a.id)).join(','),
  });
  usePassiveAlerts(danger, prefs.alerts && !plan && !survival.on, prefs.mode, meta?.grid);

  // Announce new alerts to screen readers.
  const seen = useRef(new Set<string | number>());
  const [announcement, setAnnouncement] = useState('');
  useEffect(() => {
    const fresh = survival.alerts.filter((a) => !seen.current.has(a.id));
    survival.alerts.forEach((a) => seen.current.add(a.id));
    if (fresh.length) setAnnouncement(`New alert${fresh.length > 1 ? 's' : ''}: ${fresh.map((a) => `${a.demo ? 'Demo. ' : ''}${a.event}. ${a.headline ?? ''}`).join(' ')}`);
  }, [survival.alerts]);

  // Walk with me, Alerts, Safe places and Ask follow the Seattle clock for the palette (the crime map, Home, Go somewhere and Parking set
  // their own: the map takes the light of the hour that is chosen). A trip takes the light of its departure.
  useEffect(() => {
    if (ctrl && !survival.on && (view === 'walk' || view === 'alerts' || view === 'places' || view === 'assistant')) ctrl.setDark(isDarkHour(seattleClock().hour));
    if (ctrl && view === 'trip' && plan) ctrl.setDark(isDarkHour(plan.hour ?? seattleClock().hour));
  }, [ctrl, view, plan, survival.on]);

  // Survival ends any normal trip.
  useEffect(() => { if (survival.on && plan) { setPlan(null); if (view === 'trip') setView('directions'); } }, [survival.on]);

  const startTrip = ({ route, plan: scored, simulate, dir: d }: StartTrip) => {
    if (!d.from || !d.to) return;
    const coords = routeCoords(route);
    setPlan({
      id: ++tripSeq, coords, duration: route.durationS, distance: route.distanceKm * 1000, steps: guidanceSteps(route.steps, coords),
      from: { ...d.from }, to: { ...d.to, safe: d.to.kind === 'safe' }, mode: d.mode, hour: scored.departure.hour, simulate,
      level: route.level, score: route.score, spans: levelSpans(coords, route.segments),
    });
    addTrip({
      id: newId(), fromLabel: d.from.name, toLabel: d.to.name, toLat: d.to.lat, toLng: d.to.lng, mode: d.mode,
      departAt: new Date().toISOString(), distanceMeters: Math.round(route.distanceKm * 1000), durationSeconds: Math.round(route.durationS),
      riskScore: route.score ?? null, riskLevel: route.level, choice: scored.preference, createdAt: new Date().toISOString(),
    });
    setView('trip');
  };
  const endTrip = () => { setPlan(null); setNotice(null); setView('directions'); };

  // ---- a crime reported on the road ahead during a trip: go around it ----
  // A live trip re-routes by itself from where you are; a simulated trip offers it. The new route is asked for with the
  // report as an area to avoid (POST /api/routes does that for every crime of the last hours).
  const warnedOnTrip = useRef<{ trip: number; ids: Set<string> }>({ trip: 0, ids: new Set() });
  const rerouting = useRef(false);
  const rerouteTrip = useCallback(async (why: CrimeAlert) => {
    if (!plan || rerouting.current) return;
    // A drive comes from the OSRM car server, not the API: warn, and leave the way to the driver.
    if (plan.mode === 'car') { showToast(`${why.title} reported near the road ahead ${agoText(why.time)}. Keep your doors locked.`, { duration: 9000 }); return; }
    rerouting.current = true;
    const start = !plan.simulate && userLocation ? userLocation : plan.from;
    try {
      const scored = await api.routes({ from: start, to: plan.to, mode: plan.mode, lens: 'walk', leaveAt: 'now', preference: prefs.preference });
      const best = scored.routes.find((r) => r.id === scored.recommendedId) ?? scored.routes[0];
      if (!best || best.live?.some((c) => c.id === why.id && !c.atEnd)) {
        showToast(`${why.title} reported ahead, and there is no way around it. Take care on that stretch.`, { duration: 9000 });
        return;
      }
      const extra = Math.round((best.durationS - plan.duration) / 60);
      startTrip({
        route: best, plan: scored, simulate: plan.simulate,
        dir: {
          from: { name: start === plan.from ? plan.from.name : 'My location', lat: start.lat, lng: start.lng, kind: 'gps' },
          to: { name: plan.to.name, lat: plan.to.lat, lng: plan.to.lng, kind: plan.to.safe ? 'safe' : 'pin' },
          mode: plan.mode, when: { now: true, time: '' },
        },
      });
      showToast(`Re-routed: ${why.title.toLowerCase()} was reported ahead ${agoText(why.time)}.${extra > 0 ? ` The new way adds about ${extra} min.` : ''}`, { duration: 9000 });
    } catch (e) {
      showToast(`${why.title} reported ahead. Could not find a new route: ${errorMessage(e, 'routes')}`, { duration: 9000 });
    } finally {
      rerouting.current = false;
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [plan, userLocation, prefs.preference]);
  useEffect(() => {
    if (view !== 'trip' || !plan || plan.survival) return;
    if (warnedOnTrip.current.trip !== plan.id) warnedOnTrip.current = { trip: plan.id, ids: new Set() };
    const ahead = crimesAhead(plan.coords, live.crimes, plan.simulate ? null : userLocation)
      .filter((a) => !warnedOnTrip.current.ids.has(a.id));
    if (!ahead.length) return;
    for (const a of ahead) warnedOnTrip.current.ids.add(a.id);
    const top = ahead[0];
    try { navigator.vibrate?.([300, 120, 300]); } catch { /* not supported */ }
    if (plan.simulate) {
      showToast(`${top.title} reported on the route ahead ${agoText(top.time)}.`, { duration: 15000, actionLabel: 'Re-route', onAction: () => void rerouteTrip(top) });
    } else {
      void rerouteTrip(top);
    }
  }, [view, plan, live.crimes, userLocation, rerouteTrip, showToast]);

  const routeTo = (to: LatLng & { name: string; detail?: string; safeKind?: string }) => {
    setDir((d) => ({
      ...d,
      from: d.from ?? (userLocation ? { name: 'My location', detail: 'Your location', lat: userLocation.lat, lng: userLocation.lng, kind: 'gps' } : null),
      to: { name: to.name, detail: to.detail, lat: to.lat, lng: to.lng, kind: to.safeKind || to.detail?.includes('safe') ? 'safe' : 'pin', safeKind: to.safeKind },
    }));
    closeLayer('account');
    setView('directions');
  };

  const onDemo = (h: string) => {
    if (!userLocation) {
      setUserLocation({ lat: DEMO_START.lat, lng: DEMO_START.lng, source: 'demo' });
      showToast('DEMO: using Pike Place Market as your location. Set your own with My location or a tap on the map.', { duration: 7000 });
    }
    survival.demo(h);
  };

  const onLocateBtn = () => {
    locate().then((l) => {
      if (!inSeattle(l.lat, l.lng)) showToast('You are outside Seattle. Crime data covers Seattle only; alerts and safe places still work.');
      ctrl?.flyTo(l.lat, l.lng, 15);
    }).catch((e: Error) => showToast(e.message, { actionLabel: 'Pick on map', onAction: () => startPick('Tap the map where you are', (p) => setUserLocation({ ...p, source: 'map' })) }));
  };

  const services: AppServices | null = booted && ctrl ? {
    ctrl, meta, landmarks: booted.landmarks, hazards, toast: showToast,
    location: userLocation, setLocation: setUserLocation, locate, startPick, threeD, setThreeD,
    satellite: ui.satellite, setSatellite, easy: ui.easy, setEasy,
    prefs, setPrefs, places, setPlaces, trips, addTrip,
  } : null;

  // The Walk with me item in the bar shows that a walk is on, and the time to the next check-in.
  const walkOn = walk.state.walking && (walk.state.phase === 'active' || walk.state.phase === 'asking');
  const walkNav: WalkNav | null = walkOn
    ? { practice: walk.practice, left: walk.state.phase === 'active' ? clockText(secondsLeft(walk.state.nextCheckAt, walk.now)) : null }
    : null;
  // Juno, the robot companion on the Walk with me screen, lives here, so her talk stays when you look at another screen.
  // A call with her keeps going on other screens (the navigation bar shows "On call"); a typed talk waits there.
  // Both pause while a check-in prompt is on the screen.
  const phase = walk.state.phase;
  const juno = useCompanion({ paused: phase === 'asking' || phase === 'alerting', away: view !== 'walk' });
  const lastPhase = useRef(phase);
  useEffect(() => {
    if (lastPhase.current === 'idle' && phase === 'active') juno.autoStart();
    if (phase === 'done' && lastPhase.current !== 'done') juno.finish();
    lastPhase.current = phase;
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [phase]);
  // Trip guidance and survival mode own the screen: no navigation bar, and the panel sits at the bottom edge.
  const dockHidden = survival.on || view === 'trip';
  useEffect(() => {
    document.body.dataset.view = view;
    document.body.classList.toggle('no-dock', dockHidden);
    return () => { delete document.body.dataset.view; document.body.classList.remove('no-dock'); };
  }, [view, dockHidden]);

  return (
    <>
      <div ref={mapEl} className="map" role="region" aria-label="Map of Seattle. Long-press or right-click to set your location." />
      <div className="map-vignette" aria-hidden="true" />
      <div className="sr-only" aria-live="assertive" aria-atomic="true">{announcement}</div>
      {!services && <Boot error={error} onRetry={retry} />}
      {services && (
        <AppContext.Provider value={services}>
          <div className={`app${survival.on ? ' in-survival' : ''}`}>
            {survival.on && danger ? (
              <SurvivalView hazard={survival.hazard} hazardLabel={survival.label} alert={survival.alert}
                otherAlerts={survival.alerts.filter((a) => a.id !== survival.alert?.id)} danger={danger} onExit={survival.exit} />
            ) : (
              <Panel view={view} onHome={() => go(HOME)} alerts={survival.alerts} onAlerts={() => go('alerts')}>
                {view === 'walk' && <WalkView walk={walk} juno={juno} />}
                {view === 'explore' && <ExploreView />}
                {view === 'directions' && (
                  <DirectionsView dir={dir} setDir={setDir} onStart={startTrip} hazard={survival.topHazard ?? 'other'}
                    onPark={(near) => { setPark((s) => ({ ...s, near })); setView('parking'); }} />
                )}
                {view === 'parking' && (
                  <ParkingView park={park} setPark={setPark}
                    onDirections={(from, to) => { setDir((d) => ({ ...d, mode: 'car', from, to })); setView('directions'); }} />
                )}
                {view === 'assistant' && <AssistantView chat={chat} setChat={setChat} />}
                {view === 'trip' && plan && danger && <TripView key={plan.id} plan={plan} danger={danger} onExit={endTrip} />}
                {view === 'alerts' && (
                  <AlertsView live={live} onShowLive={(a) => ctrl?.showLive(liveMarker(a))} onReport={() => openLayer('report')}
                    alerts={survival.alerts} state={alertsState}
                    status={status} statusError={statusError} defaultHazard={survival.topHazard ?? hazards[0]?.key ?? 'other'}
                    demoActive={survival.demoActive} onSurvival={survival.start} onDemo={onDemo} onClearDemo={survival.clearDemo}
                    outlook={outlook} hazardLayer={hazardLayer} onHazardLayer={setHazardLayer} layerState={overlays.layerState} />
                )}
                {view === 'places' && (
                  <PlacesView hazard={shownPlacesHazard} onHazard={setPlacesHazard} nearest={nearest} areas={safeAreas}
                    onRoute={routeTo} placesNote={overlays.placesNote} attribution={nearest.attribution ?? overlays.placesAttribution} />
                )}
                {view === 'ready-check' && (
                  <ReadyCheckView onRoute={(to) => { routeTo(to); go('directions'); }} />
                )}
              </Panel>
            )}
            {/* Home is the map with the From and To bar at the top (DirectionsView). The features are on the rail at the left edge
                (NavDock): picking one opens the panel with that feature, and closing the panel goes back Home. Report, Help and You
                are at the top right, and the map tools under them. On a phone the rail is the tab bar and the panel is a sheet. */}
            <TopBar menuOpen={menuOpen} onMenu={() => toggleLayer('account')} onHelp={() => openLayer('help')} hideHelp={survival.on} onReport={() => openLayer('report')} />
            <Floating><AccountMenu open={menuOpen} onClose={closeMenu} onTrip={routeTo} session={session} onSignOut={signOut} /></Floating>
            <MapTools view={view} showAreas={showAreas} onShowAreas={setShowAreas} showPlaces={showPlaces} onShowPlaces={setShowPlaces}
              threeD={threeD} onThreeD={() => setThreeD(!threeD)} onLocate={onLocateBtn} />
            <NavDock view={view} onView={go} onHome={() => go(HOME)} alertCount={survival.alerts.length + live.crimes.filter((a) => a.source !== 'police' && Date.now() - Date.parse(a.time) < 2 * 3600_000).length} walk={walkNav} call={juno.callOn} hidden={dockHidden} />
            <PickBanner label={pickLabel} onCancel={cancelPick} />
            <DangerBanner notice={notice} onClose={closeNotice} />
            <HelpSheet open={helpOpen} onClose={closeHelp} hasPeople={walk.contacts.length > 0}
              onTellPeople={walk.sos} onAddPeople={() => setView('walk')} onSafePlace={() => setView('places')} />
            <CheckInOverlay walk={walk} />
            <AlertScreen walk={walk} />
            <ReportSheet open={reportOpen} onClose={closeReport} name={session?.name ?? ''} onSubmit={live.report} pickActive={pickLabel !== null} />
            <Toast toast={toast} onClose={closeToast} />
          </div>
        </AppContext.Provider>
      )}
      <ServerBanner />
      {!session && <SignIn onSignedIn={setSession} />}
    </>
  );
}
