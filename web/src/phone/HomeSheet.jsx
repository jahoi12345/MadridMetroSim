// The app's home sheet (app mode only): "Where to?", Home and Work one tap away, and the live
// departures from the stations nearest you, Citymapper style. Tapping a station opens its boards.
import { useEffect, useRef, useState } from "react";
import { useStore } from "../store.js";
import { useRoute, setPoint, planRoute, startFromMyLocation } from "../route/routeStore.js";
import { usePlaces } from "../route/places.js";
import { locate, showLocation } from "../lib/locate.js";
import { getMap } from "../lib/map.js";
import { boardTimes, lineOrder } from "../lib/format.js";
import { Chip } from "../lib/chip.jsx";
import { HomeIcon, WorkIcon, ChevronIcon } from "../lib/icons.jsx";
import { toast } from "../lib/toast.jsx";
import { useT } from "../lib/useT.js";
import { playIntro, appIntroMode, setAppIntroMode } from "../intro/introStore.js";
import { askSheet } from "./appMode.js";
import { haptic } from "./haptics.js";

const NEAR_N = 3; // stations listed
const NEAR_MAX_M = 1500;
const WALK_M_PER_MIN = 1.3 * 60 / 1.25; // the router's 1.3 m/s, over a typical street detour of 1.25
const TICK_MS = 15_000; // countdowns move between the 30 s live refreshes
const RELOCATE_MS = 120_000; // where you are, again, while the app stays open

// Metres between two points (equirectangular: plenty at city scale).
function metres(a, b) {
  const k = Math.PI / 180, x = (b.lon - a.lon) * k * Math.cos(((a.lat + b.lat) / 2) * k), y = (b.lat - a.lat) * k;
  return 6_371_000 * Math.hypot(x, y);
}

// Centre the map on you in the part of it the sheet leaves showing.
function showHere(pos) {
  const map = getMap();
  if (!map) return;
  const zoom = Math.max(map.getZoom(), 15);
  showLocation(pos, { centre: false });
  const sheet = document.querySelector(".panel.sheet");
  const top = sheet ? new DOMMatrix(getComputedStyle(sheet).transform).m42 : innerHeight;
  const centre = map.unproject(map.project([pos.lat, pos.lon], zoom).add([0, (innerHeight - top) / 2]), zoom);
  map.setView(centre, zoom);
}

// Your position: located on open, when the app comes back to the front, and every couple of minutes.
function useHere() {
  const [here, setHere] = useState({ status: "finding", pos: null });
  useEffect(() => {
    let alive = true;
    const find = async () => {
      try {
        const pos = await locate();
        if (!alive) return;
        setHere({ status: "ok", pos });
      } catch {
        if (alive) setHere((h) => (h.pos ? h : { status: "off", pos: null }));
      }
    };
    find();
    const timer = setInterval(find, RELOCATE_MS);
    const onShow = () => { if (document.visibilityState === "visible") find(); };
    document.addEventListener("visibilitychange", onShow);
    return () => { alive = false; clearInterval(timer); document.removeEventListener("visibilitychange", onShow); };
  }, []);
  const retry = () => { setHere({ status: "finding", pos: null }); locate().then((pos) => { showHere(pos); setHere({ status: "ok", pos }); }, () => setHere({ status: "off", pos: null })); };
  return [here, retry];
}

function useNow() {
  const [now, setNow] = useState(Date.now() / 1000);
  useEffect(() => {
    const id = setInterval(() => setNow(Date.now() / 1000), TICK_MS);
    return () => clearInterval(id);
  }, []);
  return now;
}

// One direction of one line at a station: the next two trains.
function DepartureRow({ b, now, t }) {
  const { first, second } = boardTimes(b, now);
  return (
    <div className="ph-dep">
      <Chip line={b.line} />
      <span className="ph-dest">{b.destination}</span>
      <span className="ph-mins">
        {first == null ? <span className="ph-none">–</span> : first === 0 ? <b className="ph-now">{t("phone.now")}</b> : <b>{first}</b>}
        {second != null && <span className="ph-second">{second}</span>}
        {first != null && first > 0 && <small>min</small>}
      </span>
    </div>
  );
}

function Nearby() {
  const t = useT();
  const stations = useStore((s) => s.network?.stations);
  const boardsByStation = useStore((s) => s.boardsByStation);
  const live = useStore((s) => s.live);
  const [here, retry] = useHere();
  const now = useNow();
  // Centre the map on the first fix, once the network is drawn (drawing it sets its own view).
  const centred = useRef(false);
  useEffect(() => {
    if (centred.current || !here.pos || !stations) return;
    centred.current = true;
    requestAnimationFrame(() => showHere(here.pos));
  }, [here.pos, stations]);

  if (here.status === "finding") return <p className="ph-note">{t("phone.finding")}</p>;
  if (here.status === "off") {
    return <p className="ph-note">{t("phone.locationOff")} <button className="ph-link" onClick={() => { haptic.tick(); retry(); }}>{t("phone.retry")}</button></p>;
  }
  if (!stations) return null;
  const near = stations
    .map((s) => ({ s, m: metres(here.pos, s) }))
    .filter((x) => x.m <= NEAR_MAX_M)
    .sort((a, b) => a.m - b.m)
    .slice(0, NEAR_N);
  if (!near.length) return <p className="ph-note">{t("phone.noneNear")}</p>;

  return near.map(({ s, m }) => {
    const boards = (boardsByStation[s.key] || [])
      .filter((b) => boardTimes(b, now).first != null)
      .sort((a, b) => lineOrder(a.line, b.line) || boardTimes(a, now).first - boardTimes(b, now).first);
    return (
      <section key={s.key} className="ph-station">
        <button className="ph-station-head" onClick={() => { haptic.tick(); useStore.getState().selectStation(s.key, false); }}>
          <span className="ph-station-name">{s.name}</span>
          <span className="ph-walk">{t("phone.walk", { n: Math.max(1, Math.round(m / WALK_M_PER_MIN)) })}</span>
          <ChevronIcon />
        </button>
        {boards.length ? boards.map((b) => <DepartureRow key={`${b.line}|${b.platform}|${b.destination}`} b={b} now={now} t={t} />)
          : <p className="ph-note small">{live ? t("phone.noLive") : t("phone.finding")}</p>}
      </section>
    );
  });
}

function Settings() {
  const t = useT();
  const trains = useStore((s) => s.settings.trains);
  const [intro, setIntro] = useState(appIntroMode);
  const pick = (m) => { haptic.tick(); setAppIntroMode(m); setIntro(m); };
  return (
    <details className="ph-settings" onToggle={(e) => { if (e.currentTarget.open) { haptic.tick(); askSheet("full"); } }}>
      <summary>{t("phone.settings")}</summary>
      <div className="ph-set-row">
        <span>{t("phone.intro")}</span>
        <div className="ph-seg" role="radiogroup">
          {["short", "off"].map((m) => (
            <button key={m} role="radio" aria-checked={intro === m} className={intro === m ? "on" : ""} onClick={() => pick(m)}>
              {t(m === "short" ? "phone.introShort" : "phone.introOff")}
            </button>
          ))}
        </div>
      </div>
      <button className="ph-link ph-set-row" onClick={() => { haptic.press(); playIntro("network"); }}>{t("phone.introFull")}</button>
      <label className="ph-set-row">
        <span>{t("phone.trains")}</span>
        <input type="checkbox" className="ph-switch" checked={trains} onChange={(e) => { haptic.tick(); useStore.getState().setSetting("trains", e.target.checked); }} />
      </label>
    </details>
  );
}

// Trips start from where you are: the place becomes B, and A is your location unless one is already set.
function goTo(p) {
  useStore.getState().setTab("route");
  setPoint("to", p);
  if (useRoute.getState().from) planRoute({ auto: true });
  else startFromMyLocation();
}

export default function HomeSheet() {
  const t = useT();
  const saved = usePlaces((s) => s.saved);

  const whereTo = () => {
    haptic.press();
    useStore.getState().setTab("route");
    askSheet("full");
    if (!useRoute.getState().from) startFromMyLocation();
    requestAnimationFrame(() => document.getElementById("rt-to")?.focus());
  };
  const slot = (key, Icon) => {
    const label = t(`route.quick.${key}`);
    const p = saved[key];
    return (
      <button key={key} className="ph-place" onClick={() => {
        haptic.press();
        if (p) goTo(p);
        else { useStore.getState().setTab("route"); toast(t("phone.saveHint", { label }), { tone: "info" }); }
      }}>
        <Icon /><span>{p ? label : t("phone.setPlace", { label })}</span>
      </button>
    );
  };

  return (
    <div className="ph-home">
      <button className="ph-where" onClick={whereTo}>
        <svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="11" cy="11" r="7" /><path d="M20 20l-4-4" /></svg>
        {t("phone.whereTo")}
      </button>
      <div className="ph-places">{slot("home", HomeIcon)}{slot("work", WorkIcon)}</div>
      <h2 className="ph-h">{t("phone.nearby")}</h2>
      <Nearby />
      <Settings />
    </div>
  );
}
