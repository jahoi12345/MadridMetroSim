import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { useStore } from "./store.js";
import { useTrains } from "./trains/trainStore.js";
import { getJSON } from "./lib/api.js";
import { ago, clock, isActive } from "./lib/format.js";
import { openPalette } from "./panel/CommandPalette.jsx";
import { LANGS, has } from "./lib/i18n.js";
import { useT } from "./lib/useT.js";
import { STATIC_DEMO } from "./demo/flag.js";
import DemoPill from "./demo/DemoPill.jsx";

const FEEDS_REFRESH_MS = 60_000;
const clockNow = () => clock(Date.now() / 1000);

// The data feeds' health, for the island's details (the Data health tab has the full picture).
function useFeeds() {
  const [feeds, setFeeds] = useState(null);
  useEffect(() => {
    const load = () => getJSON("/api/status").then((st) => setFeeds(st.sources)).catch(() => setFeeds(null));
    load();
    const t = setInterval(load, FEEDS_REFRESH_MS);
    return () => clearInterval(t);
  }, []);
  return feeds;
}

// The live status as a small island (Kokonut's Status Island): "● Live · 16:31" at rest; on hover,
// tap or focus it opens downwards into the details. The open card is always laid out at full size
// and clipped to the pill when closed, so opening animates clip-path only (no layout per frame).
function StatusIsland() {
  const t = useT();
  const live = useStore((s) => s.live);
  const error = useStore((s) => s.liveError);
  const onMap = useTrains((s) => s.onMap);
  const feeds = useFeeds();
  const [open, setOpen] = useState(false);
  const [, tick] = useState(0);
  const pill = useRef(null), island = useRef(null);
  // Re-render every 10 s so the clock and "18s ago" keep moving between refreshes.
  useEffect(() => {
    const t = setInterval(() => tick((n) => n + 1), 10_000);
    return () => clearInterval(t);
  }, []);
  // Closed, the island is clipped to the pill's own size. Measured after each render and whenever the
  // pill resizes (on phones it drops the clock, so turning the phone changes its width without a render).
  useLayoutEffect(() => {
    const p = pill.current, el = island.current.parentElement; // the slot: it keeps the pill's room in the bar
    const measure = () => {
      el.style.setProperty("--pill-w", `${p.offsetWidth}px`);
      el.style.setProperty("--pill-h", `${p.offsetHeight}px`);
    };
    measure();
    const ro = new ResizeObserver(measure);
    ro.observe(p);
    return () => ro.disconnect();
  });
  useEffect(() => {
    if (!open) return;
    const close = (e) => { if (!island.current.contains(e.target)) setOpen(false); };
    document.addEventListener("pointerdown", close);
    return () => document.removeEventListener("pointerdown", close);
  }, [open]);

  // On phones the pill shows the short label (no clock: the phone shows the time), leaving room for the title.
  let tone = "", label = t("top.status.connecting"), short = label;
  if (error && !live) { tone = "bad"; label = t("top.status.unavailable"); short = t("top.status.unavailableShort"); }
  else if (live) { tone = live.source === "logger" ? "ok" : "warn"; label = t("top.status.live", { time: clockNow() }); short = t("top.status.liveShort"); }
  const feedName = (f) => (has(`top.feed.${f.source}`) ? t(`top.feed.${f.source}`) : f.source);
  const reporting = live ? live.boards.filter(isActive).length : 0;
  const troubled = (feeds || []).filter((f) => f.state === "failing" || f.state === "stopped");
  const hover = matchMedia("(hover: hover) and (pointer: fine)").matches;

  return (
    <div className="island-slot">
      <div ref={island} className={`island${open ? " open" : ""}`} tabIndex={0} role="button" aria-expanded={open}
        aria-label={t("top.status.label")}
        // With a mouse, hovering opens it (a click then keeps it open); on touch a tap toggles it;
        // from the keyboard, focus opens it. Otherwise the hover/focus open and the click toggle cancel out.
        onClick={() => setOpen((o) => (hover ? true : !o))}
        onMouseEnter={() => hover && setOpen(true)} onMouseLeave={() => hover && setOpen(false)}
        onFocus={(e) => { if (e.currentTarget.matches(":focus-visible")) setOpen(true); }} onBlur={() => setOpen(false)}
        onKeyDown={(e) => { if (e.key === "Escape") { setOpen(false); e.currentTarget.blur(); } }}>
        <div ref={pill} className={`live-pill ${tone}`} id="live-pill"><span className="dot" /><span id="live-text"><span className="pill-full">{label}</span><span className="pill-short">{short}</span></span></div>
        <dl className="island-body">
          {error && !live && <><dt>{t("top.status.problem")}</dt><dd>{error}</dd></>}
          {live && <>
            <dt>{t("top.status.reporting")}</dt><dd>{t("top.status.reportingValue", { n: reporting, total: live.boards.length })}</dd>
            <dt>{t("top.status.updated")}</dt><dd>{ago(live.polled_at)}</dd>
            <dt>{t("top.status.timesFrom")}</dt><dd title={t(live.source === "logger" ? "top.status.fromLoggerTitle" : "top.status.fromDirectTitle")}>{t(live.source === "logger" ? "top.status.fromLogger" : "top.status.fromDirect")}</dd>
          </>}
          <dt>{t("top.status.onMap")}</dt><dd>{onMap}</dd>
          <dt>{t("top.status.feeds")}</dt>
          <dd className={troubled.length ? "bad" : undefined}>{!feeds ? "–" : troubled.length
            ? troubled.map((f) => t(f.state === "failing" ? "top.status.feedTrouble" : "top.status.feedStopped", { feed: feedName(f) })).join(", ")
            : t("top.status.allCollecting")}</dd>
        </dl>
      </div>
    </div>
  );
}

// ES | EN: the UI's language, remembered in the settings (store.js); until chosen, the browser's. On phones
// the two pills fold into one "ES/EN" button that switches to the other language.
function LangSwitch() {
  const t = useT();
  const lang = useStore((s) => s.settings.lang);
  const setSetting = useStore((s) => s.setSetting);
  const other = LANGS.find((l) => l !== lang) || LANGS[0];
  const switchTo = (l) => t("common.lang.switchTo", { name: t(`common.lang.${l}`) });
  return (
    <>
      <div className="lang-switch" role="group" aria-label={t("common.lang.label")}>
        {LANGS.map((l) => (
          <button key={l} lang={l} aria-pressed={lang === l} title={switchTo(l)}
            onClick={() => setSetting("lang", l)}>{l.toUpperCase()}</button>
        ))}
      </div>
      <button className="lang-toggle" lang={other} aria-label={switchTo(other)} title={switchTo(other)}
        onClick={() => setSetting("lang", other)}>
        {LANGS.map((l, i) => <span key={l}>{i > 0 && "/"}<b className={l === lang ? "on" : undefined}>{l.toUpperCase()}</b></span>)}
      </button>
    </>
  );
}

export default function TopBar() {
  const t = useT();
  const key = navigator.platform.startsWith("Mac") ? "⌘K" : "Ctrl K";
  return (
    <header className="topbar">
      <div className="brand">
        <img className="logo-img" src={`${import.meta.env.BASE_URL}metro-logo.svg`} alt="" aria-hidden="true" />
        <div>
          <h1>Madrid Metro Sim</h1>
          <p className="sub">{t(STATIC_DEMO ? "demo.tagline" : "top.tagline")}</p>
        </div>
      </div>
      <div className="topbar-right">
        <button className="search-btn" onClick={openPalette} aria-label={t("top.searchLabel")} title={t("top.searchTitle", { key })}>
          <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M11 4a7 7 0 1 0 0 14a7 7 0 1 0 0-14M20 20l-4.2-4.2" /></svg>
          <span>{t("top.search")}</span><kbd>{key}</kbd>
        </button>
        <LangSwitch />
        {STATIC_DEMO ? <DemoPill /> : <StatusIsland />}
      </div>
    </header>
  );
}
