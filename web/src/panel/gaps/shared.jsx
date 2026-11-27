// Helpers the Reliability modes share: how numbers read, the lead sentence, and the notes about the data.
import { fmtMin } from "../../lib/format.js";
import { fmtDate, fmtNum, fmtPct, t } from "../../lib/i18n.js";
import { useT } from "../../lib/useT.js";

export const GAPS_REFRESH_MS = 60_000;
export const MIN_LINE_N = 50; // a line needs this many before it's ranked most/least regular

// Missing values print a grey dash; zero prints 0.
export const Dash = () => <span className="rel-dash">–</span>;
export const min = (s) => (s == null ? <Dash /> : t("rel.chart.min", { v: fmtMin(s) }));
export const fix2 = (v) => fmtNum(v, { minimumFractionDigits: 2, maximumFractionDigits: 2 });
export const cvText = (cv) => (cv == null ? <Dash /> : fix2(cv));

// Observed gap ÷ timetabled gap as a signed percentage ("+8%", "−13%", "0%").
function pctVs(ratio) {
  if (ratio == null) return null;
  return Math.round((ratio - 1) * 100);
}
export function vsCell(ratio) {
  const p = pctVs(ratio);
  if (p == null) return <Dash />;
  return p > 0 ? `+${fmtPct(p / 100)}` : p < 0 ? `−${fmtPct(-p / 100)}` : fmtPct(0);
}

export const windowWords = (h) => ([6, 24, 168, 720].includes(h) ? t(`rel.windowWords.${h}`) : t("rel.windowWords.other", { n: h }));

// "Most regular: Line 2. Least regular: Line 6 (its gaps vary 2.5× as much)." from the rows shown,
// leaving out lines with too few gaps to rank fairly. `name` words a line ("Line 6", "Bus 27").
export function overall(lines, name = (l) => t("rel.lineName", { line: l })) {
  const ranked = lines.filter((l) => l.n >= MIN_LINE_N && l.cv != null && l.cv > 0);
  if (ranked.length < 2) return null;
  const best = ranked.reduce((a, b) => (b.cv < a.cv ? b : a));
  const worst = ranked.reduce((a, b) => (b.cv > a.cv ? b : a));
  if (best === worst) return null;
  const left = lines.length - ranked.length;
  const x = fmtNum(worst.cv / best.cv, { minimumFractionDigits: 1, maximumFractionDigits: 1 });
  return t("rel.overall", { best: name(best.line), worst: name(worst.line), x })
    + (left ? ` ${t("rel.tooFewGaps", { n: left })}` : "");
}

// Says how much data there is when the logs cover less than the chosen window (10 minutes of slack).
// `since` is the first logged poll, `now` the server's clock, both in epoch seconds.
export function DataWindowNote({ since, now, hours }) {
  const tr = useT();
  if (since == null || since <= now - hours * 3600 + 600) return null;
  const span = now - since;
  const dur = span < 3600 ? tr("rel.underHour") : span < 36 * 3600 ? tr("rel.hours", { n: Math.round(span / 3600) }) : tr("rel.days", { n: Math.round(span / 86400) });
  const when = new Date(since * 1000);
  const time = fmtDate(when, { timeZone: undefined, hour: "2-digit", minute: "2-digit" });
  const day = when.toDateString() === new Date(now * 1000).toDateString() ? tr("rel.today") : tr("rel.onDay", { d: fmtDate(when, { timeZone: undefined, day: "numeric", month: "short" }) });
  return <p className="meta rel-note">{tr("rel.dataWindow", { day, time, dur })}</p>;
}

export const NoData = ({ children }) => <div className="empty">{children}</div>;
