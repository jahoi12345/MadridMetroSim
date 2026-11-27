// What an option costs (planner: routing/fares.py, it.fare): the price in the card's facts, the Abono note
// under them, and (open card) the tickets it takes. Plus the results' order toggle: most reliable / cheapest.
import { fmtNum } from "../lib/i18n.js";
import { useT } from "../lib/useT.js";
import { setSort, useRoute } from "./routeStore.js";
import "./fare.css";

export const fmtEuro = (v) => fmtNum(v, { style: "currency", currency: "EUR", minimumFractionDigits: 2, maximumFractionDigits: 2 });

// " · €1.50" in the facts row ("free" for a walk).
export function FarePrice({ it }) {
  const t = useT();
  const f = it.fare;
  if (!f) return null;
  return <> · <b className="rt-fare">{f.total > 0 ? fmtEuro(f.total) : t("route.fare.free")}</b></>;
}

// "Abono A covers it" (an Abono Transporte for that zone or wider); the airport express isn't covered.
export function FareAbono({ it }) {
  const t = useT();
  const f = it.fare;
  if (!f || !f.total || (!f.abono_zone && f.abono_covers)) return null;
  if (!f.abono_covers) {
    const ex = f.abono_excludes || [];
    const what = ex.map((k) => t(`route.fare.excl.${k}`)).join(", ");
    return <div className="meta rt-fare-abono">{f.abono_zone ? t("route.fare.notCoveredZone", { zone: f.abono_zone, what }) : t("route.fare.notCovered", { what })}</div>;
  }
  return <div className="meta rt-fare-abono">{t(f.abono_zone === "A" ? "route.fare.abonoA" : "route.fare.abonoZone", { zone: f.abono_zone })}</div>;
}

// The open card: each ticket and its price.
export function FareTickets({ it }) {
  const t = useT();
  const f = it.fare;
  if (!f || !f.tickets || !f.tickets.length) return null;
  return (
    <div className="rt-fare-tickets meta">
      <span>{t("route.fare.tickets")}</span>
      {f.tickets.map((k, i) => <span key={i} className="nw">{k.what} <b>{fmtEuro(k.price)}</b></span>)}
      {f.estimated && <span>{t("route.fare.estimated")}</span>}
    </div>
  );
}

const SORTS = ["reliable", "cheapest"]; // labels route.sort.<key>

export function SortToggle() {
  const t = useT();
  const sort = useRoute((s) => s.sort);
  return (
    <div className="seg sm rt-sort" role="radiogroup" aria-label={t("route.sort.label")} style={{ "--n": SORTS.length, "--i": SORTS.indexOf(sort) }}>
      <span className="seg-pill" aria-hidden="true" />
      {SORTS.map((k) => (
        <label key={k}>
          <input type="radio" name="rt-sort" value={k} checked={sort === k} onChange={() => setSort(k)} />
          <span>{t(`route.sort.${k}`)}</span>
        </label>
      ))}
    </div>
  );
}
