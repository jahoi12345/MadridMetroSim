// The page a shared live ETA link opens (/static/share.html?t=<token>): the trip on a map, where the traveller
// probably is now, and when they should arrive. GET /api/share/<token> every POLL_MS gives the trip's best
// timeline (the phone's own progress, else the plan re-timed with the live displays, else the plan); between
// polls the dot moves along it by the clock (shareCore.position, the server's rule).
import { useEffect, useMemo, useRef, useState } from "react";
import L from "leaflet";
import "leaflet/dist/leaflet.css";
import "../styles.css";
import "./share.css";
import { fmtClock, t } from "../lib/i18n.js"; // the language is set once, at load (share/main.jsx)
import { ago, lineName, phaseOf, phaseText, position, stepText } from "./shareCore.js";

const POLL_MS = 20_000;
const OSM = "https://tile.openstreetmap.org/{z}/{x}/{y}.png";
const BIKE = "#1a9e5a";

const legColor = (l) => (l.type === "ride" ? l.color || "#555" : l.kind === "bike" ? BIKE : "#7a7770");

export default function Viewer({ token }) {
  const [data, setData] = useState(null);
  const [err, setErr] = useState(null); // "gone" | "error"
  const [now, setNow] = useState(Date.now() / 1000);
  const skew = useRef(0); // server clock - this device's clock

  useEffect(() => {
    let stop = false, timer = 0;
    const load = async () => {
      try {
        const r = await fetch(`/api/share/${encodeURIComponent(token)}${document.documentElement.lang === "es" ? "?lang=es" : ""}`);
        if (r.status === 404) { setErr("gone"); return; }
        if (!r.ok) throw new Error(String(r.status));
        const d = await r.json();
        skew.current = d.now - Date.now() / 1000;
        if (!stop) { setData(d); setErr(null); }
      } catch {
        if (!stop) setErr("error");
      }
      if (!stop) timer = setTimeout(load, POLL_MS);
    };
    if (token) load(); else setErr("gone");
    const tick = setInterval(() => setNow(Date.now() / 1000 + skew.current), 1000);
    return () => { stop = true; clearTimeout(timer); clearInterval(tick); };
  }, [token]);

  if (err === "gone") return <div className="shv"><p className="shv-msg">{t("share.gone")}</p></div>;
  if (!data) return <div className="shv"><p className="shv-msg">{err ? t("share.error") : t("share.loading")}</p></div>;
  return <Trip data={data} now={now} stale={err === "error"} />;
}

function Trip({ data, now, stale }) {
  const legs = data.itinerary.legs, tl = data.timeline;
  const pos = useMemo(() => {
    const p = position(legs, tl.times, now);
    if (data.position?.status === "ended" && p.status !== "arrived") p.status = "ended";
    return p;
  }, [legs, tl.times, now, data.position?.status]);
  const dest = data.destination;
  const mins = Math.max(0, Math.round((tl.eta - now) / 60));
  const ageNow = tl.progress_age_s != null ? tl.progress_age_s + (now - data.now) : null;

  let doing;
  if (pos.status === "upcoming") doing = t("share.leavesAt", { clock: fmtClock(tl.times[0][0]) });
  else if (pos.status === "arrived") doing = t("share.arrived");
  else if (pos.status === "ended") doing = t("share.ended");
  else doing = phaseText(pos, legs, dest);

  return (
    <div className="shv">
      <TripMap legs={legs} point={pos.status === "ended" ? null : pos.point} label={t("share.you")} />
      <section className="shv-card" aria-live="polite">
        <p className="shv-dest">{dest ? t("share.heading", { dest }) : t("share.headingNoDest")}</p>
        <div className="shv-eta">
          <span className="lbl">{t("share.arrives")}</span>
          <span className="clock">{fmtClock(tl.eta)}</span>
          {pos.status !== "arrived" && pos.status !== "ended" && <span className="in">{t("share.inMin", { n: mins })}</span>}
        </div>
        <p className="shv-now">{doing}</p>
        <p className={`shv-src ${tl.source}`}><span className="dot" />{t(`share.source.${tl.source}`, { ago: ago(ageNow) })}</p>
        {stale && <p className="shv-missed">{t("share.error")}</p>}
        {data.missed_count > 0 && <p className="shv-missed">{t("share.missed", { n: data.missed_count })}</p>}
        <ol className="shv-steps" aria-label={t("share.steps")}>
          {legs.map((l, i) => {
            const cls = i < pos.leg || pos.status === "arrived" ? "done" : i === pos.leg && pos.status === "underway" ? "now" : "";
            return (
              <li key={i} className={cls}>
                <span className="sw" style={{ background: legColor(l) }} />
                <span className="tx">{stepText(l, dest)}</span>
                <span className="tm">{fmtClock(tl.times[i][0])}</span>
              </li>
            );
          })}
          <li className={pos.status === "arrived" ? "now" : ""}>
            <span className="sw" style={{ background: "var(--accent)" }} />
            <span className="tx">{dest || t("share.destination")}</span>
            <span className="tm">{fmtClock(tl.eta)}</span>
          </li>
        </ol>
        <p className="shv-foot"><b>{data.note}</b> {t("share.expiresAt", { clock: fmtClock(data.expires_at) })}</p>
      </section>
    </div>
  );
}

function TripMap({ legs, point, label }) {
  const el = useRef(null), map = useRef(null), you = useRef(null);
  useEffect(() => {
    const m = map.current = L.map(el.current, { zoomControl: false, attributionControl: true });
    L.tileLayer(OSM, { maxZoom: 19, attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a>' }).addTo(m);
    L.control.zoom({ position: "topright" }).addTo(m);
    const all = [];
    for (const l of legs) {
      if (!l.path?.length) continue;
      all.push(...l.path);
      const ride = l.type === "ride", bike = l.kind === "bike";
      if (ride) L.polyline(l.path, { color: "#fff", weight: 8, opacity: 0.9 }).addTo(m);
      L.polyline(l.path, { color: legColor(l), weight: ride ? 5 : 4, opacity: 0.95, dashArray: ride || bike ? null : "2 7", lineCap: "round" })
        .bindTooltip(ride ? lineName(l) : phaseOf(l) === "bike" ? "BiciMAD" : "").addTo(m);
    }
    const last = legs[legs.length - 1]?.path?.slice(-1)[0];
    if (last) L.marker(last, { icon: L.divIcon({ className: "", html: '<div class="shv-flag"></div>', iconSize: [20, 20] }), keyboard: false }).addTo(m);
    const fit = () => {
      m.invalidateSize();
      if (all.length) m.fitBounds(L.latLngBounds(all), { padding: [30, 30], maxZoom: 16 });
      else m.setView([40.4168, -3.7038], 13);
    };
    fit();
    const ro = new ResizeObserver(() => m.invalidateSize());
    ro.observe(el.current);
    const id = requestAnimationFrame(fit); // after the first layout
    return () => { cancelAnimationFrame(id); ro.disconnect(); m.remove(); };
  }, [legs]);
  useEffect(() => {
    const m = map.current;
    if (!m) return;
    if (!point) { you.current?.remove(); you.current = null; return; }
    if (!you.current) {
      you.current = L.marker(point, { icon: L.divIcon({ className: "", html: '<div class="shv-you"></div>', iconSize: [24, 24] }), keyboard: false, zIndexOffset: 1000 })
        .bindTooltip(label).addTo(m);
    } else you.current.setLatLng(point);
  }, [point, label]);
  return <div className="shv-map" ref={el} role="img" aria-label="map" />;
}
