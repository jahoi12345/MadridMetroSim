// Formatting helpers shared by the panel, tooltips and map, in the UI's language (lib/i18n.js).
import { fmtClock, fmtNum, t } from "./i18n.js";

export const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
export const fmtMin = (s) => (s == null ? "–" : fmtNum(s / 60, { minimumFractionDigits: 1, maximumFractionDigits: 1 }));

export const lineOrder = (a, b) => {
  const k = (n) => [n.startsWith("ML") ? 1 : 0, n === "R" ? 99 : parseInt(n.replace("ML", ""), 10) || 0];
  const [a1, a2] = k(a), [b1, b2] = k(b);
  return a1 - b1 || a2 - b2;
};

const fixed = (x, d) => fmtNum(x, { minimumFractionDigits: d, maximumFractionDigits: d });

export function ago(ts) {
  if (!ts) return t("common.ago.never");
  const s = Math.max(0, Date.now() / 1000 - ts);
  if (s < 60) return t("common.ago.s", { n: Math.round(s) });
  if (s < 3600) return t("common.ago.min", { n: Math.round(s / 60) });
  if (s < 86400) return t("common.ago.h", { n: fixed(s / 3600, 1) });
  return t("common.ago.days", { n: fixed(s / 86400, 1) });
}

export function bytes(n) {
  if (n < 1e6) return t("common.bytes.kb", { n: fixed(n / 1e3, 0) });
  if (n < 1e9) return t("common.bytes.mb", { n: fixed(n / 1e6, 1) });
  return t("common.bytes.gb", { n: fixed(n / 1e9, 2) });
}

// The browser's own clock time (the live status, replay times): "16:31".
export const clock = (ts) => fmtClock(ts, null);

// What a platform display means right now: minutes to the nearest train and the one after (null when
// there's none). Displays usually fill only one of their two fields; when "próximo" is blank,
// "siguiente" is the NEAREST train, not a second one (about 40% of boards; checked against later polls),
// though the API still marks those boards "none". A time more than 2 minutes past its predicted
// arrival is stale (displays keep their last value after the last train), as on the server.
// Minutes are worked out here from the issue time at `now`, so boards count down between refreshes
// and can show any replay time; a display without an issue time falls back to the server's reading.
const EXPIRE_S = 120;
export function boardTimes(b, now = Date.now() / 1000) {
  if (!b.issued_at) {
    return b.status === "arriving" || b.status === "countdown" ? { first: b.next_now, second: b.following_now } : { first: null, second: null };
  }
  const nearest = b.next_min ?? b.following_min; // a blank "próximo" leaves the nearest train in "siguiente"
  if (nearest == null) return { first: null, second: null };
  const at = b.issued_at + nearest * 60;
  if (now - at > EXPIRE_S) return { first: null, second: null };
  const mins = (t) => Math.max(0, Math.round((t - now) / 60));
  const second = b.next_min != null && b.following_min != null ? mins(b.issued_at + b.following_min * 60) : null;
  return { first: mins(at), second };
}

// A board is "active" when it has a current prediction.
export const isActive = (b) => boardTimes(b).first != null;

export const dark = matchMedia("(prefers-color-scheme: dark)").matches;

// A colour token from styles.css (e.g. "--ink"), for drawing on the map in the current theme.
export const themeColor = (name) => getComputedStyle(document.documentElement).getPropertyValue(name).trim();
