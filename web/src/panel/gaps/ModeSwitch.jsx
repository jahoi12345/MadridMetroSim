// Metro | Cercanías | Buses | Scorecard, in the segmented-control markup the route and playback controls use.
// Scorecard is how the planner's own predictions came out (Scorecard.jsx).
import { useT } from "../../lib/useT.js";

const MODES = ["metro", "cercanias", "buses", "scorecard"];

export default function ModeSwitch({ mode, onChange }) {
  const t = useT();
  return (
    <div className="seg rel-mode" id="gap-mode" role="radiogroup" aria-label={t("rel.mode.aria")}
      style={{ "--n": MODES.length, "--i": MODES.indexOf(mode) }}>
      <span className="seg-pill" aria-hidden="true" />
      {MODES.map((m) => (
        <label key={m}>
          <input type="radio" name="gap-mode" value={m} checked={mode === m} onChange={() => onChange(m)} />
          <span>{t(`rel.mode.${m}`)}</span>
        </label>
      ))}
    </div>
  );
}
