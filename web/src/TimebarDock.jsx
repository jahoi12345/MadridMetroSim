// The playback pill floats over the bottom of the map on a desktop (the zero-height anchor sits on the
// map's bottom edge, so the pill stays clear of the line diagram under it); on a phone it's folded into a
// small button on the map that opens it as a strip (the map gets the screen, and replay is one tap away).
import { useEffect, useState } from "react";
import Timebar from "./trains/Timebar.jsx";
import { useTrains } from "./trains/trainStore.js";
import { PHONE } from "./panel/useSheet.js";
import { useT } from "./lib/useT.js";
import { STATIC_DEMO } from "./demo/flag.js";

export default function TimebarDock() {
  const t = useT();
  const [phone, setPhone] = useState(() => matchMedia(PHONE).matches);
  const [open, setOpen] = useState(false);
  const mode = useTrains((s) => (STATIC_DEMO ? "history" : s.mode)); // the demo is always a replay
  useEffect(() => {
    const mq = matchMedia(PHONE), f = () => setPhone(mq.matches);
    mq.addEventListener("change", f);
    return () => mq.removeEventListener("change", f);
  }, []);
  if (!phone) return <div className="timebar-anchor"><Timebar /></div>;
  return (
    <div className={`timebar-dock${open ? " open" : ""}`}>
      <button className={`timebar-fab${mode === "history" ? " replay" : ""}`} aria-expanded={open} onClick={() => setOpen((o) => !o)}>
        <span className="dot" aria-hidden="true" />{t(mode === "history" ? "trains.tb.replay" : "trains.tb.live")}
        <svg viewBox="0 0 24 24" aria-hidden="true"><path d={open ? "M6 15l6-6 6 6" : "M6 9l6 6 6-6"} /></svg>
      </button>
      <Timebar />
    </div>
  );
}
