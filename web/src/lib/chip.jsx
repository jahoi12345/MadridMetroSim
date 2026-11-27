import { useStore } from "../store.js";
import { esc } from "./format.js";
import { t } from "./i18n.js";
import { useT } from "./useT.js";

// WCAG relative luminance and contrast ratio of two "#rrggbb" colours.
function luminance(hex) {
  const c = [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16) / 255)
    .map((x) => (x <= 0.03928 ? x / 12.92 : ((x + 0.055) / 1.055) ** 2.4));
  return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2];
}
const contrast = (a, b) => { const [hi, lo] = [luminance(a), luminance(b)].sort((x, y) => y - x); return (hi + 0.05) / (lo + 0.05); };
const DARK_TEXT = "#1c1b19";

// The operator's text colour, unless dark text reads better on that badge: white on Line 1's light
// blue or Line 5's lime is under 2.5:1, while dark text there is 8–9:1.
export function badgeText(bg, fg) {
  return contrast(bg, DARK_TEXT) > contrast(bg, fg) ? DARK_TEXT : fg;
}

function chipStyle(l) {
  const bg = l ? l.color : "#888888", fg = l ? badgeText(bg, l.text_color) : "#ffffff";
  return { background: bg, color: fg, ...(bg.toUpperCase() === "#FFFFFF" ? { boxShadow: `inset 0 0 0 1.5px ${fg}` } : {}) };
}

// A line badge. With onClick it's a button. Metro lines take their colours from the network in the store;
// bus and Cercanías lines aren't there, so those pass `color` / `textColor` (and a `title`) themselves.
export function Chip({ line, onClick, color, textColor, title }) {
  const l = useStore((s) => s.lines[line]);
  const tr = useT();
  const Tag = onClick ? "button" : "span";
  const style = chipStyle(color ? { color, text_color: textColor || "#ffffff" } : l);
  return <Tag className="chip" style={style} title={title ?? tr("common.lineTitle", { line })} onClick={onClick}>{line}</Tag>;
}

// The same badge as an HTML string, for Leaflet tooltips. Lines that aren't Metro pass their own
// `{color, text_color}` (and a title).
export function chipHtml(line, colors, title = t("common.lineTitle", { line })) {
  const st = chipStyle(colors || useStore.getState().lines[line]);
  const css = `background:${st.background};color:${st.color};${st.boxShadow ? `box-shadow:${st.boxShadow};` : ""}`;
  return `<span class="chip" style="${css}" title="${esc(title)}">${esc(line)}</span>`;
}
