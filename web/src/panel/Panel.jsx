import { useEffect, useLayoutEffect, useRef } from "react";
import { useStore } from "../store.js";
import { enter, moveInk } from "../lib/motion.js";
import { useRoute } from "../route/routeStore.js";
import RouteTab from "../route/RouteTab.jsx";
import StationTab from "./StationTab.jsx";
import LoggerTab from "./LoggerTab.jsx";
import GapsTab from "./GapsTab.jsx";
import { useSheet } from "./useSheet.js";
import "./mobile.css";
import { useReach } from "../map/reach.js";
import { useLang, useT } from "../lib/useT.js";
import { ChevronIcon } from "../lib/icons.jsx";
import HomeSheet from "../phone/HomeSheet.jsx";
import { APP, useSheetAsk } from "../phone/appMode.js";
import { haptic } from "../phone/haptics.js";
import { STATIC_DEMO } from "../demo/flag.js";
import NotInDemo from "../demo/NotInDemo.jsx";

const TABS = STATIC_DEMO
  // The static demo: no logger data, so no Data health tab, and the Reliability tab says it is not included.
  ? [["route", RouteTab], ["station", StationTab], ["gaps", NotInDemo]]
  : APP
  // The app (phone/appMode.js) has no tab bar: home, and the route or a station opened from it.
  ? [["home", HomeSheet], ["route", RouteTab], ["station", StationTab]]
  : [["route", RouteTab], ["station", StationTab], ["logger", LoggerTab], ["gaps", GapsTab]];

// All tab bodies stay mounted (so a half-typed route survives a look at another tab); only the
// selected one is shown. Switching fades the new body in and slides the underline across.
// On a phone the panel is a bottom sheet over the map (useSheet); its handle and tab bar drag it.
export default function Panel() {
  const t = useT();
  const lang = useLang();
  const tab = useStore((s) => s.tab);
  const selected = useStore((s) => s.selected);
  const setTab = useStore((s) => s.setTab);
  const revealId = useRoute((s) => s.revealId);
  const ink = useRef(null), buttons = useRef({}), bodies = useRef({});
  const first = useRef(true);
  const sheet = useSheet();

  useLayoutEffect(() => {
    moveInk(ink.current, buttons.current[tab], { instant: first.current });
    if (!first.current) enter(bodies.current[tab]);
    first.current = false;
  }, [tab]);

  // The tab names change width with the language: put the underline back under the current tab.
  useLayoutEffect(() => {
    moveInk(ink.current, buttons.current[useStore.getState().tab], { instant: true });
  }, [lang]);

  useEffect(() => {
    const place = () => moveInk(ink.current, buttons.current[useStore.getState().tab], { instant: true });
    addEventListener("resize", place);
    return () => removeEventListener("resize", place);
  }, []);

  // Something new to read (another tab, a station, route results): bring the sheet up from peek.
  const { raise } = sheet;
  const seen = useRef(false);
  useEffect(() => {
    if (!seen.current) { seen.current = true; return; } // not on first load: the map comes first
    raise();
  }, [tab, selected, revealId, raise]);

  // A travel-time map was started (from the Station tab): lower the sheet so the map shows.
  const { phone, setStop } = sheet;
  useEffect(() => useReach.subscribe((s, prev) => { if (phone && s.opened !== prev.opened) setStop("peek"); }), [phone, setStop]);

  // App mode: the home sheet asks for a height (askSheet); every settle and fresh set of route options is felt.
  useEffect(() => useSheetAsk.subscribe((s) => { if (phone && s.stop) setStop(s.stop); }), [phone, setStop]);
  const settled = useRef(sheet.stop);
  useEffect(() => {
    if (settled.current !== sheet.stop) haptic.tick();
    settled.current = sheet.stop;
  }, [sheet.stop]);
  const reveals = useRef(revealId);
  useEffect(() => {
    if (APP && revealId !== reveals.current) haptic.success();
    reveals.current = revealId;
  }, [revealId]);
  const goHome = () => { haptic.tick(); setTab("home"); sheet.setStop("half"); };

  const toggle = () => sheet.setStop(sheet.stop === "peek" ? "half" : sheet.stop === "half" ? "full" : "peek");
  return (
    <aside className={`panel${sheet.phone ? " sheet" : ""}`} ref={sheet.el} data-stop={sheet.phone ? sheet.stop : undefined}>
      <div className="sheet-head" {...sheet.handlers}>
        {sheet.phone && (
          <button className="sheet-grab" onClick={toggle}
            aria-label={sheet.stop === "full" ? t("panel.sheet.lower") : t("panel.sheet.raise")}><span aria-hidden="true" /></button>
        )}
        {APP && tab !== "home" && (
          <div className="ph-head">
            <button className="ph-back" onClick={goHome}><ChevronIcon />{t("phone.back")}</button>
            <span className="ph-title">{t(`panel.tabs.${tab}`)}</span>
          </div>
        )}
        <nav className="tabs" role="tablist">
          {TABS.map(([id]) => (
            <button key={id} role="tab" aria-selected={tab === id} ref={(b) => { buttons.current[id] = b; }} onClick={() => setTab(id)}>
              {t(`panel.tabs.${id}`)}
            </button>
          ))}
          <span className="tab-ink" aria-hidden="true" ref={ink} />
        </nav>
      </div>
      {TABS.map(([id, Body]) => (
        <div key={id} className="tab-body" id={`tab-${id}`} hidden={tab !== id} ref={(d) => { bodies.current[id] = d; }}>
          <Body active={tab === id} />
        </div>
      ))}
    </aside>
  );
}
