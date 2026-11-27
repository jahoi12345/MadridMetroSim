// The logger coverage grid: days logged per (day type × service hour), against a target.
import { hideTip, showTip } from "../lib/tooltip.jsx";
import { esc } from "../lib/format.js";
import { fmtDate as fmtIntl, has, t } from "../lib/i18n.js";
import { useT } from "../lib/useT.js";

// Day types and the API's band labels ("AM peak", ...) in the UI's language.
const dayLabel = (dt) => (has(`health.cov.day.${dt}`) ? t(`health.cov.day.${dt}`) : dt);
const dayShort = (dt) => (has(`health.cov.dayShort.${dt}`) ? t(`health.cov.dayShort.${dt}`) : dt);
const bandLabel = (label) => (has(`health.cov.band.${label}`) ? t(`health.cov.band.${label}`) : label);
const hh = (h) => String(h % 24).padStart(2, "0");
const covLevel = (days, target) => (days <= 0 ? 0 : Math.min(5, Math.ceil((5 * days) / target)));
const fmtDate = (iso) => fmtIntl(new Date(`${iso}T12:00:00`), { timeZone: undefined, day: "numeric", month: "short" });

function cellTip(c, cov) {
  const short = cov.target_days - c.days;
  const dates = c.dates.slice(-8).map(fmtDate).join(", ") + (c.dates.length > 8 ? ", …" : "");
  return `<b>${esc(dayLabel(c.day_type))} ${hh(c.hour)}:00–${hh(c.hour + 1)}:00</b><br>
    ${t("health.cov.tipDays", { n: c.days, target: cov.target_days })} · ${short > 0 ? t("health.cov.tipMore", { n: short }) : t("health.cov.tipMet")}
    ${c.dates.length ? `<br>${dates}` : ""}`;
}

export default function Coverage({ cov }) {
  const tr = useT();
  const col = (h) => cov.hours.indexOf(h) + 2; // column 1 holds the row labels
  const hourRow = cov.day_types.length + 2;

  const legend = [0, 1, 2, 3, 4, 5].map((l) => {
    const lo = l === 0 ? 0 : Math.floor(((l - 1) * cov.target_days) / 5) + 1;
    const hi = Math.floor((l * cov.target_days) / 5);
    const text = l === 0 ? "0" : l === 5 ? `${cov.target_days}+` : lo === hi ? `${lo}` : `${lo}–${hi}`;
    return <span key={l}><i className={`cov-swatch lvl-${l}`} />{text}</span>;
  });

  return (
    <>
      <h2>{tr("health.cov.title")}</h2>
      <p className="meta">{tr("health.cov.intro", { met: <b>{cov.cells_met}</b>, total: cov.cells_total, target: cov.target_days,
        hours: cov.hours_logged, days: cov.days_logged, min: cov.min_minutes })}</p>
      <div className="cov" style={{ "--cols": cov.hours.length }} onMouseLeave={hideTip} onMouseMove={(e) => {
        const cell = e.target.closest(".cov-cell");
        if (!cell) return hideTip();
        const c = cov.cells.find((x) => x.day_type === cell.dataset.dt && x.hour === +cell.dataset.h);
        showTip(cellTip(c, cov), e);
      }}>
        {cov.bands.map((b) => (
          <div key={b.label} className="cov-band" title={bandLabel(b.label)} style={{ gridArea: `1 / ${col(b.start)} / 2 / ${col(b.end)}` }}>{bandLabel(b.label)}</div>
        ))}
        {cov.day_types.map((dt, i) => {
          const row = i + 2; // row 1 holds the band labels
          return [
            <div key={dt} className="cov-label" style={{ gridArea: `${row} / 1` }}>{dayShort(dt)}</div>,
            ...cov.hours.map((h) => {
              const c = cov.cells.find((x) => x.day_type === dt && x.hour === h);
              return (
                <div key={`${dt}-${h}`} className={`cov-cell lvl-${covLevel(c.days, cov.target_days)}`} style={{ gridArea: `${row} / ${col(h)}` }}
                  data-dt={dt} data-h={h} aria-label={tr("health.cov.cellAria", { day: dayLabel(dt), hour: hh(h), n: c.days })}>
                  {c.days || ""}
                </div>
              );
            }),
          ];
        })}
        {cov.hours.filter((h) => (h - 6) % 3 === 0).map((h) => (
          <div key={`h${h}`} className="cov-hour" style={{ gridRow: hourRow, gridColumn: `${col(h)} / span 2` }}>{hh(h)}h</div>
        ))}
      </div>
      <div className="cov-legend"><span className="meta">{tr("health.cov.legend")}</span>{legend}</div>
      {cov.needed.length ? (
        <p className="meta">{tr("health.cov.next", { list: <>{cov.needed.map((n, i) => (
          <span key={i}>{i ? ", " : ""}<b>{dayShort(n.day_type)} {hh(n.hour)}h</b> ({n.days})</span>
        ))}</> })}</p>
      ) : <p className="meta">{tr("health.cov.done")}</p>}
    </>
  );
}
