// Which intro is playing (if any) and when one starts by itself. Plain functions so main.jsx can start it
// before React renders, and the ⌘K palette can replay it.
import { create } from "zustand";
import { APP } from "../phone/appMode.js";

// [id, name]. `network` and `logo` are the openers (each followed by the train's rush); `rush` skips the opener and
// plays just the rush past the screen.
export const VARIANTS = [
  ["network", "The network draws itself, then the train rushes past"],
  ["logo", "The Metro logo draws itself, then the train rushes past"],
  ["rush", "Train rush only"],
];
const OPENERS = ["network", "logo"]; // the openers take turns
const SESSION_KEY = "madridsim.intro"; // sessionStorage: it has played in this browser session
const LAST_KEY = "madridsim.introLast"; // localStorage: the opener that played last, so the next one is the other

// The opener whose turn it is; remembers it. The network opener first, and whenever storage is blocked.
export function nextOpener() {
  try {
    const next = OPENERS[(OPENERS.indexOf(localStorage.getItem(LAST_KEY)) + 1) % OPENERS.length];
    localStorage.setItem(LAST_KEY, next);
    return next;
  } catch {
    return OPENERS[0];
  }
}
const VOLUME = 0.6;

// gate: wait on a "Click to begin" first (browsers only allow sound after a click or key press); soundChoice:
// what was chosen there (null = not asked yet, so a replay from a click plays with sound); volume: 0 to 1;
// speed / freeze / rush: debugging (opener rate, opener paused at this many ms, rush paused at this progress).
export const useIntro = create(() => ({ variant: null, speed: 1, freeze: null, rush: null, gate: false, volume: VOLUME, soundChoice: null, run: 0 }));
export const playIntro = (variant = nextOpener(),{ speed = 1, freeze = null, rush = null, gate = false } = {}) =>
  useIntro.setState((s) => ({ variant, speed, freeze, rush, gate, run: s.run + 1 }));
export const endIntro = () => useIntro.setState({ variant: null });

// On load: ?intro plays the opener whose turn it is, ?intro=network or ?intro=logo a particular one, ?intro=rush just the rush (for debugging: &introSpeed=0.25,
// &introFreeze=1800, &introRush=0.5, &introVolume=0.3); otherwise it plays once per browser session, and never
// automatically when the system asks for reduced motion. Either way it starts on a "Click to begin", unless a
// paused frame was asked for.
// The iOS app (phone/appMode.js): the full intro on the very first launch, then the train rush alone on
// every launch ("short", the default) or nothing ("off", chosen in the home sheet's settings). No "Click to
// begin": the app's web view may start sound by itself, and Web Audio there keeps quiet when the phone is muted.
const APP_INTRO_KEY = "madridsim.appIntro";
const APP_SEEN_KEY = "madridsim.appIntroSeen";
export function appIntroMode() {
  try { return localStorage.getItem(APP_INTRO_KEY) === "off" ? "off" : "short"; } catch { return "short"; }
}
export function setAppIntroMode(mode) {
  try { localStorage.setItem(APP_INTRO_KEY, mode); } catch { /* not remembered */ }
}
function startAppIntro() {
  let seen = false;
  try { seen = !!localStorage.getItem(APP_SEEN_KEY); localStorage.setItem(APP_SEEN_KEY, "1"); } catch { seen = true; }
  if (matchMedia("(prefers-reduced-motion: reduce)").matches) return;
  if (!seen) playIntro("network");
  else if (appIntroMode() === "short") playIntro("rush");
}

export function startIntroOnLoad() {
  const q = new URLSearchParams(location.search);
  if (APP && !q.has("intro")) { startAppIntro(); return; }
  if (q.has("volume") || q.has("introVolume")) useIntro.setState({ volume: Math.min(1, Math.max(0, Number(q.get("introVolume") ?? q.get("volume")) || 0)) });
  if (q.has("intro")) {
    const v = q.get("intro");
    if (["0", "off", "no", "false"].includes(v)) return;
    const num = (key) => (q.has(key) ? Math.min(1e6, Math.max(0, Number(q.get(key)) || 0)) : null);
    const freeze = num("introFreeze"), rush = num("introRush") === null ? null : Math.min(1, num("introRush"));
    playIntro(VARIANTS.some(([id]) => id === v) ? v : nextOpener(),
      { speed: Number(q.get("introSpeed")) || 1, freeze, rush, gate: freeze === null && rush === null });
    return;
  }
  if (matchMedia("(prefers-reduced-motion: reduce)").matches) return;
  try {
    if (sessionStorage.getItem(SESSION_KEY)) return;
    sessionStorage.setItem(SESSION_KEY, "1");
  } catch { /* storage blocked: play every load rather than never */ }
  playIntro(nextOpener(), { gate: true });
}
