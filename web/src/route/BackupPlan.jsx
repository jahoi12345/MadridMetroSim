// A ride's backup plan on the route card (planner: routing/backup.py): the chance of missing it, what
// that costs, a better option from there if there is one, and whether the change before it is worth
// hurrying for. The card is a <button>, so nothing here takes clicks.
import { alternativeText, cardBackupText, hurryText, missText } from "./backupLabels.js";
import { useLang } from "../lib/useT.js";
import "./backup.css";

const RunIcon = () => (
  <svg className="ico bk-ico" viewBox="0 0 24 24" aria-hidden="true">
    <circle cx="14" cy="4.5" r="1.5" /><path d="M7 21l3.5-5 2.5 2V13l-3-3 4-2 3 3h3M9.5 8.5 6 10l-1 3" />
  </svg>
);

export function LegBackup({ l }) {
  useLang(); // the texts are in the UI's language: re-render when it changes
  const b = l.backup;
  if (!b) return null;
  return (
    <span className="bk">
      {b.hurry && <span className="bk-hurry"><RunIcon />{hurryText(b.hurry)}</span>}
      <span className="bk-miss">{missText(l, b)}</span>
      {b.alternative && <span className="bk-alt">{alternativeText(b.alternative)}</span>}
    </span>
  );
}

export function CardBackup({ it }) {
  useLang();
  const text = cardBackupText(it);
  return text ? <div className="bk-card"><RunIcon />{text}</div> : null;
}
