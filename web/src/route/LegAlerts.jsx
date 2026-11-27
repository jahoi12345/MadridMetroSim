// Service alerts on the route card (planner: routing/alerts.py). A bus ride under an EMT alert gets a
// badge that opens the notice (header, when it applies, EMT's PDF map); a ride passing roadworks a
// one-line note; an option the planner ranked lower for an alert says so under its facts. The card is
// a <button>, so the toggles are spans with role="button" that keep their clicks to themselves.
import { useState } from "react";
import { ChevronIcon } from "../lib/icons.jsx";
import { useT } from "../lib/useT.js";
import { alertWhen } from "./legLabels.js";
import "./alerts.css";

export const AlertIcon = ({ className = "" }) => (
  <svg className={`ico al-ico ${className}`.trim()} viewBox="0 0 24 24" aria-hidden="true">
    <path d="M12 4 3 19h18L12 4z" /><path d="M12 10v4M12 16.5v.01" />
  </svg>
);

const SEVERE = { avoid: 2, caution: 1, info: 0 };
const keep = (e) => e.stopPropagation();

// The worst alert on a ride decides its mark in the card's chip row (none for notices shown only).
export function AlertMark({ l }) {
  const top = (l.alerts || [])[0];
  if (!top || !SEVERE[top.severity]) return null;
  return <AlertIcon className={`al-mark ${top.severity}`} />;
}

export function CardAlert({ it }) {
  if (!it.alert_note) return null;
  return <div className="rt-alert"><AlertIcon />{it.alert_note}.</div>;
}

export function LegAlerts({ l }) {
  const t = useT();
  const [open, setOpen] = useState(false);
  const list = l.alerts || [], works = l.roadworks || [];
  if (!list.length && !works.length) return null;
  const top = list[0];
  const toggle = (e) => { e.stopPropagation(); setOpen((o) => !o); };
  return (
    <span className="al">
      {top && (
        <span className={`al-badge ${top.severity}`} role="button" tabIndex={0} aria-expanded={open}
          onClick={toggle} onKeyDown={(e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); toggle(e); } }}>
          <AlertIcon /><span className="al-sum">{top.summary}{list.length > 1 ? t("route.alerts.more", { n: list.length - 1 }) : ""}</span>
          <ChevronIcon className={`al-chev${open ? " open" : ""}`} />
        </span>
      )}
      {open && list.map((a) => (
        <span className="al-body" key={a.alert_id} onClick={keep}>
          <b>{a.header}</b>
          <span className="al-when">{t("route.alerts.notice", { when: alertWhen(a) })}</span>
          {a.description && a.description !== a.header && <span className="al-desc">{a.description}</span>}
          {a.url && <a href={a.url} target="_blank" rel="noopener noreferrer" onClick={keep}>{t("route.alerts.map")}</a>}
        </span>
      ))}
      {works.length > 0 && (
        <span className="al-works" title={works.map((w) => w.description).join("\n")}>
          {t("route.alerts.roadworks", { count: works.length > 1 ? ` (${works.length})` : "", what: works[0].description || works[0].type })}
        </span>
      )}
    </span>
  );
}
