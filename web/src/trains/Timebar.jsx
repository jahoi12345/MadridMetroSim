// The playback pill over the map: Live, play/pause, speed, service day, the clock, and under them the
// day's slider with its logged intervals. The clock and the slider position are written by the train
// layer's frame loop (bindTimebar), so React only re-renders on mode/play/speed/day changes.
import { useEffect, useLayoutEffect, useMemo, useRef } from "react";
import { useTrains } from "./trainStore.js";
import { bindTimebar, setMode, setSpeed, togglePlay, changeDay, sliderInput, sliderRelease } from "./trainLayer.js";
import { ChevronIcon, PauseIcon, PlayIcon } from "../lib/icons.jsx";
import { motionEnabled } from "../lib/motion.js";
import { fmtDate, t as translate } from "../lib/i18n.js";
import { useT } from "../lib/useT.js";
import { STATIC_DEMO } from "../demo/flag.js";

const SPEEDS = [1, 10, 60, 300];
const HOUR_TICKS = [6, 12, 18, 24];
const DIGIT_MS = 150;

const dayLabel = (d) => fmtDate(new Date(`${d}T12:00:00`), { timeZone: undefined, weekday: "short", day: "numeric", month: "short" });

// The train layer writes its label ("Live · 17:42", "08:12:30", "08:12:30 · no data") to
// `.textContent` of whatever it was bound to. It's bound to this instead of an element, so the clock can
// show the digits as cells and let a digit that changes rise into place. Only the digits that change at
// a calm pace do: the seconds at 1×, the minutes up to 60×, and nothing while the slider is dragged
// (every frame would restart the move).
function paintClock(root, text, scrubbing) {
  if (!root) return;
  const m = /(\d{2}):(\d{2})(?::(\d{2}))?/.exec(text);
  const chars = m ? [...m[1], ...m[2], ...(m[3] || "--")] : Array(6).fill("–");
  const t = useTrains.getState(), live = t.mode === "live", calm = !scrubbing;
  const minutes = calm && (live || t.speed <= 60), seconds = calm && t.playing && t.speed === 1;
  const rolls = [calm, calm, minutes, minutes, seconds, seconds];
  root.classList.toggle("no-sec", !m || !m[3]);
  const noData = translate("trains.tb.noData");
  root.closest(".timebar").querySelector(".tb-note").textContent = text.endsWith(` · ${noData}`) ? noData : "";
  root.querySelector(".tb-sr").textContent = text;
  root.querySelectorAll(".tb-digits i").forEach((el, i) => {
    if (el.textContent === chars[i]) return;
    el.textContent = chars[i];
    if (rolls[i] && motionEnabled()) {
      el.animate([{ opacity: 0, transform: "translateY(40%)" }, { opacity: 1, transform: "translateY(0)" }],
        { duration: DIGIT_MS, easing: "cubic-bezier(0.23, 1, 0.32, 1)" });
    }
  });
}

export default function Timebar() {
  const t = useT();
  const { mode, playing, speed, tl } = useTrains();
  const barRef = useRef(null);
  const timeRef = useRef(null);
  const sliderRef = useRef(null);
  const scrubbing = useRef(false);
  const timeline = tl && tl.days.length ? tl : null;

  const clock = useMemo(() => {
    let last = "";
    return {
      get textContent() { return last; },
      set textContent(text) { last = text; paintClock(timeRef.current, text, scrubbing.current); },
    };
  }, []);
  useEffect(() => bindTimebar({ time: clock, slider: sliderRef.current }), [clock]);

  // "change" fires when the slider is released (React's onChange fires on every input).
  useEffect(() => {
    const el = sliderRef.current;
    const release = () => { scrubbing.current = false; sliderRelease(); };
    el.addEventListener("change", release);
    return () => el.removeEventListener("change", release);
  }, []);

  // The map legend sits just above the pill, so tell the stylesheet how tall it is (two rows when narrow).
  useLayoutEffect(() => {
    const root = document.documentElement, bar = barRef.current;
    const ro = new ResizeObserver(() => root.style.setProperty("--tb-h", `${Math.ceil(bar.getBoundingClientRect().height)}px`));
    ro.observe(bar);
    return () => { ro.disconnect(); root.style.removeProperty("--tb-h"); };
  }, []);

  // In live mode the slider rests at the end of the day.
  useLayoutEffect(() => {
    const el = sliderRef.current;
    if (mode === "live" && timeline) el.value = el.max;
  }, [mode, timeline]);

  const span = timeline ? timeline.end - timeline.start : 1;
  const live = mode === "live";
  return (
    <div className={`timebar${live ? "" : " history"}`} id="timebar" ref={barRef}>
      <div className="tb-row">
        {!STATIC_DEMO && <button className="tb-live" id="tb-live" aria-pressed={String(live)} title={t("trains.tb.backToLive")} onClick={() => setMode("live")}>
          <span className="dot"></span>{t(live ? "trains.tb.live" : "trains.tb.goLive")}
        </button>}
        <button className="tb-play" id="tb-play" aria-label={t(playing ? "trains.tb.pause" : "trains.tb.play")} onClick={togglePlay}>
          {playing ? <PauseIcon /> : <PlayIcon />}
        </button>
        <div className="seg sm" id="tb-speed" role="radiogroup" aria-label={t("trains.tb.speed")}
          style={{ "--n": SPEEDS.length, "--i": Math.max(0, SPEEDS.indexOf(speed)) }}>
          <span className="seg-pill" aria-hidden="true" />
          {SPEEDS.map((s) => (
            <label key={s}>
              <input type="radio" name="tb-speed" value={s} checked={speed === s} onChange={() => setSpeed(s)} />
              <span>{s}×</span>
            </label>
          ))}
        </div>
        <span className="tb-break" aria-hidden="true" />
        <label className="tb-day">
          <select id="tb-day" aria-label={t("trains.tb.serviceDay")} disabled={!tl || !tl.days.length}
            value={timeline ? timeline.day : ""} onChange={(e) => changeDay(e.target.value).catch(() => {})}>
            {timeline
              ? timeline.days.slice().reverse().map((d) => <option key={d} value={d}>{dayLabel(d)}</option>)
              : tl ? <option value="">{t("trains.tb.noHistory")}</option> : null}
          </select>
          <ChevronIcon />
        </label>
        <span className="tb-time num no-sec" id="tb-time" ref={timeRef}>
          <span className="tb-digits" aria-hidden="true"><i>–</i><i>–</i>:<i>–</i><i>–</i><span className="tb-sec">:<i>–</i><i>–</i></span></span>
          <span className="tb-sr"></span>
        </span>
      </div>
      <div className="tb-track" id="tb-track">
        <span className="tb-note" aria-hidden="true"></span>
        <div className="tb-intervals" id="tb-intervals">
          {timeline && timeline.intervals.map(([a, b], i) => (
            <i key={i} style={{ left: `${(100 * (a - timeline.start)) / span}%`, width: `${Math.max(0.3, (100 * (b - a)) / span)}%` }}></i>
          ))}
          {timeline && HOUR_TICKS.map((h) => (
            <b key={h} style={{ left: `${(100 * (h - 4)) / 24}%` }}>{String(h % 24).padStart(2, "0")}</b>
          ))}
        </div>
        <input type="range" id="tb-slider" ref={sliderRef} step="1" defaultValue="1" aria-label={t("trains.tb.time")}
          min={timeline ? Math.round(timeline.start) : 0} max={timeline ? Math.round(timeline.end) : 1}
          disabled={!timeline} onInput={(e) => { scrubbing.current = true; sliderInput(+e.target.value); }} />
      </div>
    </div>
  );
}
