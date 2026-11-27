// Route preferences: walking speed, fewer changes, less walking, modes to avoid and step-free, as a chip
// beside "When" that opens a panel (like When's). Kept in the settings store (store.js routePrefs,
// localStorage) and sent with every plan (routeStore.planRoute: routePrefParams). A change plans again.
// Also the card's bits that show what the preferences did: each walk's and change's step-free evidence
// (leg.step_free) and why an option ranks lower (pref_penalty_min / pref_reason).
import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { DEFAULT_ROUTE_PREFS, WALK_SPEED_DEFAULT, useStore } from "../store.js";
import { enter } from "../lib/motion.js";
import { ChevronIcon } from "../lib/icons.jsx";
import { fmtNum } from "../lib/i18n.js";
import { useT } from "../lib/useT.js";
import { planRoute, useRoute } from "./routeStore.js";
import "./prefs.css";

const SlidersIcon = () => (
  <svg className="ico" viewBox="0 0 24 24" aria-hidden="true"><path d="M4 6h10M18 6h2M4 12h4M12 12h8M4 18h12M20 18h0" /><circle cx="16" cy="6" r="2" /><circle cx="10" cy="12" r="2" /><circle cx="18" cy="18" r="2" /></svg>
);

// [key, speed]; labels route.prefs.<key>.
const SPEEDS = [["slow", 1.0], ["normal", WALK_SPEED_DEFAULT], ["fast", 1.6]];
// Toggles: labels route.prefs.<key>, help route.prefs.<key>Help.
const TOGGLES = ["fewerChanges", "lessWalking", "avoidBus", "avoidCercanias", "stepFree", "bicimad"];
const REPLAN_MS = 400;

const preset = (v) => SPEEDS.find(([, s]) => Math.abs(s - v) < 0.001);
const speedText = (v) => fmtNum(v, { minimumFractionDigits: 2, maximumFractionDigits: 2 });
function speedLabel(v, t) {
  const p = preset(v);
  if (p && p[0] !== "normal") return t(`route.prefs.${p[0]}Walker`);
  return Math.abs(v - WALK_SPEED_DEFAULT) < 0.001 ? null : t("route.prefs.walkAt", { v: speedText(v) });
}

// The chip's text: what's switched on, or "Preferences".
function summary(p, t) {
  const on = [speedLabel(p.walkSpeed, t), ...TOGGLES.filter((k) => p[k]).map((k) => t(`route.prefs.${k}`))].filter(Boolean);
  return on.length ? on.join(" · ") : t("route.prefs.chip");
}

export function RoutePrefs() {
  const t = useT();
  const prefs = useStore((s) => s.routePrefs);
  const setPref = useStore((s) => s.setRoutePref);
  const [open, setOpen] = useState(false);
  const panel = useRef(null), timer = useRef(0);
  useLayoutEffect(() => { if (open) enter(panel.current); }, [open]);
  useEffect(() => () => clearTimeout(timer.current), []);

  const change = (key, value) => {
    setPref(key, value);
    clearTimeout(timer.current);
    timer.current = setTimeout(() => { const r = useRoute.getState(); if (r.from && r.to) planRoute(); }, REPLAN_MS);
  };
  const changed = Object.keys(DEFAULT_ROUTE_PREFS).some((k) => prefs[k] !== DEFAULT_ROUTE_PREFS[k]);
  const p = preset(prefs.walkSpeed);
  return (
    <>
      <div className="rt-when-row">
        <button className={`rt-chip rt-prefs-chip${changed ? " on" : ""}`} aria-expanded={open} aria-controls="rt-prefs-panel" onClick={() => setOpen((o) => !o)}>
          <SlidersIcon /><span className="rt-prefs-sum">{summary(prefs, t)}</span><ChevronIcon className="chev" />
        </button>
      </div>
      <div className="rt-when-panel rt-prefs" id="rt-prefs-panel" ref={panel} hidden={!open}
        onKeyDown={(e) => { if (e.key === "Escape") setOpen(false); }}>
        <div className="rt-prefs-speed">
          <span className="rt-prefs-h">{t("route.prefs.walkingSpeed")}</span>
          <div className="seg sm" role="radiogroup" aria-label={t("route.prefs.walkingSpeed")} style={{ "--n": SPEEDS.length, "--i": p ? SPEEDS.indexOf(p) : -1 }}>
            {p && <span className="seg-pill" aria-hidden="true" />}
            {SPEEDS.map(([k, v]) => (
              <label key={k}>
                <input type="radio" name="rt-speed" value={k} checked={!!p && p[0] === k} onChange={() => change("walkSpeed", v)} />
                <span>{t(`route.prefs.${k}`)}</span>
              </label>
            ))}
          </div>
          <div className="rt-prefs-slider">
            <input type="range" min="0.8" max="1.8" step="0.05" value={prefs.walkSpeed} aria-label={t("route.prefs.sliderLabel")}
              onChange={(e) => change("walkSpeed", Math.round(Number(e.target.value) * 100) / 100)} />
            <output className="meta">{t(Math.abs(prefs.walkSpeed - WALK_SPEED_DEFAULT) < 0.001 ? "route.prefs.speedAverage" : "route.prefs.speed", { v: speedText(prefs.walkSpeed) })}</output>
          </div>
        </div>
        <div className="rt-prefs-toggles">
          {TOGGLES.map((key) => (
            <label key={key} className="rt-prefs-toggle">
              <input type="checkbox" checked={prefs[key]} onChange={(e) => change(key, e.target.checked)} />
              <span><b>{t(`route.prefs.${key}`)}</b><small>{t(`route.prefs.${key}Help`)}</small></span>
            </label>
          ))}
        </div>
        {changed && <button className="rt-prefs-reset" onClick={() => { for (const [k, v] of Object.entries(DEFAULT_ROUTE_PREFS)) change(k, v); }}>{t("route.prefs.reset")}</button>}
      </div>
    </>
  );
}

const LEVELS = ["model", "official", "partial", "unverified", "no"]; // route.prefs.level.<level>

// Under a walk or change of a step-free plan: how this station step is step-free, and on what evidence.
export function LegStepFree({ l }) {
  const t = useT();
  if (!l.step_free) return null;
  const { level, text } = l.step_free;
  return <span className={`rt-sf ${level}`}><i>{LEVELS.includes(level) ? t(`route.prefs.level.${level}`) : level}</i>{text}</span>;
}

// On a card: why the preferences rank it lower, and (step-free) whether every step is backed by data.
export function CardPrefs({ it }) {
  const t = useT();
  const sf = it.step_free;
  return (
    <>
      {sf && (sf.verified
        ? <div className="rt-sf-sum ok">{t("route.prefs.sfVerified")}</div>
        : <div className="rt-sf-sum warn">{t("route.prefs.sfUnverified", { n: sf.unverified.length })}</div>)}
      {it.pref_penalty_min > 0 && <div className="meta rt-pref-why">{t("route.prefs.rankedAs", { n: Math.round(it.pref_penalty_min), why: it.pref_reason })}</div>}
    </>
  );
}
