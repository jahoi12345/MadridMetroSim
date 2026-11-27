// ⌘K / Ctrl+K: one search box for stations (open the board), lines (open the diagram) and places
// (route there). Opened from the keyboard many times a day, so it appears instantly, unanimated.
import { STATIC_DEMO } from "../demo/flag.js";
import { useEffect, useMemo, useRef, useState } from "react";
import { create } from "zustand";
import { useStore } from "../store.js";
import { getJSON } from "../lib/api.js";
import { Chip } from "../lib/chip.jsx";
import { lineOrder } from "../lib/format.js";
import { planRoute, setPoint, useRoute } from "../route/routeStore.js";
import { playIntro, VARIANTS } from "../intro/introStore.js";
import { useT } from "../lib/useT.js";

const MAX_STATIONS = 6, PLACES_DELAY_MS = 250;

export const usePalette = create(() => ({ open: false }));
export const openPalette = () => usePalette.setState({ open: true });
const close = () => usePalette.setState({ open: false });

// Accents and case don't matter: "atocha" finds "Atocha", "principe pio" finds "Príncipe Pío".
const fold = (s) => s.normalize("NFD").replace(/[̀-ͯ]/g, "").toLowerCase();

function Palette() {
  const t = useT();
  const network = useStore((s) => s.network);
  const [q, setQ] = useState("");
  const [places, setPlaces] = useState([]);
  const [active, setActive] = useState(0);
  const input = useRef(null);

  useEffect(() => { input.current.focus(); }, []);

  // Addresses from the server, once typing pauses.
  useEffect(() => {
    if (q.trim().length < 3) { setPlaces([]); return; }
    const t = setTimeout(() => {
      getJSON(`/api/places?q=${encodeURIComponent(q.trim())}`).then((d) => {
        // Stations are already listed above; the geocoder can return the same address twice.
        const seen = new Set();
        setPlaces(d.results.filter((r) => r.kind !== "station" && !seen.has(`${r.name}|${r.detail}`) && seen.add(`${r.name}|${r.detail}`)).slice(0, 4));
      }).catch(() => setPlaces([]));
    }, PLACES_DELAY_MS);
    return () => clearTimeout(t);
  }, [q]);

  const items = useMemo(() => {
    const f = fold(q.trim());
    if (!f) return [];
    // "intro", "replay" or a variant's name (in either language): play the intro again, without reloading.
    const intros = f.length < 3 ? [] : VARIANTS.filter(([id, label]) => fold(`intro replay play repetir ver ${label} ${t(`intro.variants.${id}`)}`).includes(f))
      .map(([id]) => ({ kind: "intro", key: `i${id}`, id, label: t("panel.palette.playIntro", { name: t(`intro.variants.${id}`) }), hint: t("panel.palette.replay") }));
    if (!network) return intros;
    // "line 6" or "línea 6", whatever the language.
    const lines = network.lines.map((l) => l.name).filter((n) => fold(`line ${n}`).includes(f) || fold(`linea ${n}`).includes(f) || fold(n) === f).sort(lineOrder)
      .map((n) => ({ kind: "line", key: `l${n}`, line: n, label: t("panel.palette.line", { line: n }), hint: t("panel.palette.openDiagram") }));
    const stations = network.stations
      .filter((s) => fold(s.name).includes(f))
      .sort((a, b) => fold(a.name).indexOf(f) - fold(b.name).indexOf(f) || a.name.localeCompare(b.name))
      .slice(0, MAX_STATIONS)
      .map((s) => ({ kind: "station", key: `s${s.key}`, station: s, label: s.name, hint: t(STATIC_DEMO ? "demo.stationHint" : "panel.palette.departures") }));
    const addresses = places.map((p, i) => ({ kind: "place", key: `p${i}`, place: p, label: p.name, hint: p.detail || t("panel.palette.routeHere") }));
    return [...stations, ...lines, ...addresses, ...intros];
  }, [q, network, places, t]);

  useEffect(() => { setActive(0); }, [q]);

  const choose = (it) => {
    if (!it) return;
    if (it.kind === "intro") { close(); playIntro(it.id); return; }
    const st = useStore.getState();
    if (it.kind === "station") st.selectStation(it.station.key);
    else if (it.kind === "line") st.openDiagram(it.line);
    else {
      setPoint("to", { lat: it.place.lat, lon: it.place.lon, name: it.place.name });
      st.setTab("route");
      if (useRoute.getState().from) planRoute({ auto: true });
    }
    close();
  };

  const onKey = (e) => {
    if (e.key === "Escape") close();
    else if (e.key === "ArrowDown") { e.preventDefault(); setActive((a) => Math.min(items.length - 1, a + 1)); }
    else if (e.key === "ArrowUp") { e.preventDefault(); setActive((a) => Math.max(0, a - 1)); }
    else if (e.key === "Enter") { e.preventDefault(); choose(items[active]); }
  };

  return (
    <div className="palette-backdrop" onMouseDown={(e) => { if (e.target === e.currentTarget) close(); }}>
      <div className="palette" role="dialog" aria-label={t("panel.palette.dialog")}>
        <input ref={input} value={q} onChange={(e) => setQ(e.target.value)} onKeyDown={onKey}
          placeholder={t("panel.palette.placeholder")} aria-label={t("panel.palette.placeholder")} />
        {items.length > 0 && (
          <ul role="listbox">
            {items.map((it, i) => (
              <li key={it.key} role="option" aria-selected={i === active} className={i === active ? "active" : ""}
                onMouseEnter={() => setActive(i)} onMouseDown={(e) => { e.preventDefault(); choose(it); }}>
                <span className="pal-kind">{it.kind === "line" ? <Chip line={it.line} /> : it.kind === "station"
                  ? <span className="pal-chips">{it.station.lines.slice(0, 3).map((l) => <Chip key={l} line={l} />)}</span>
                  : <span className="pal-pin" aria-hidden="true">{it.kind === "intro" ? "▶" : "⌖"}</span>}</span>
                <span className="pal-label">{it.label}</span>
                <span className="pal-hint">{it.hint}</span>
              </li>
            ))}
          </ul>
        )}
        {q.trim() && !items.length && <p className="pal-empty">{t("panel.palette.empty")}</p>}
        <p className="pal-foot">{t("panel.palette.foot", { up: <kbd>↑</kbd>, down: <kbd>↓</kbd>, enter: <kbd>{t("panel.palette.enterKey")}</kbd>, esc: <kbd>Esc</kbd> })}</p>
      </div>
    </div>
  );
}

export default function CommandPalette() {
  const open = usePalette((s) => s.open);
  useEffect(() => {
    const onKey = (e) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") { e.preventDefault(); usePalette.setState({ open: !usePalette.getState().open }); }
    };
    addEventListener("keydown", onKey);
    return () => removeEventListener("keydown", onKey);
  }, []);
  return open ? <Palette /> : null;
}
