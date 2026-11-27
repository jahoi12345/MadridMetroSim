import { useStore } from "../store.js";
import ModeSwitch from "./gaps/ModeSwitch.jsx";
import MetroGaps from "./gaps/MetroGaps.jsx";
import CercaniasGaps from "./gaps/CercaniasGaps.jsx";
import BusGaps from "./gaps/BusGaps.jsx";
import Scorecard from "./gaps/Scorecard.jsx";
import "./reliability.css";
import { useT } from "../lib/useT.js";

// The Reliability tab: a mode switch and the Window control, then one body per mode. All bodies stay
// mounted (so each keeps what it last loaded) and only the chosen mode's is shown and polling.
export default function GapsTab({ active }) {
  const t = useT();
  const mode = useStore((s) => s.gapMode);
  const setGapMode = useStore((s) => s.setGapMode);
  const hours = useStore((s) => s.gapHours);
  const setGapHours = useStore((s) => s.setGapHours);
  return (
    <>
      <ModeSwitch mode={mode} onChange={setGapMode} />
      {mode !== "scorecard" && <div className="controls">
        <label>{t("rel.window")}
          <select id="gap-hours" value={hours} onChange={(e) => setGapHours(+e.target.value)}>
            {[6, 24, 168, 720].map((h) => <option key={h} value={h}>{t(`rel.last.${h}`)}</option>)}
          </select>
        </label>
      </div>}
      <div hidden={mode !== "metro"}><MetroGaps active={active && mode === "metro"} hours={hours} /></div>
      <div hidden={mode !== "cercanias"}><CercaniasGaps active={active && mode === "cercanias"} hours={hours} /></div>
      <div hidden={mode !== "buses"}><BusGaps active={active && mode === "buses"} hours={hours} /></div>
      <div hidden={mode !== "scorecard"}><Scorecard active={active && mode === "scorecard"} /></div>
    </>
  );
}
