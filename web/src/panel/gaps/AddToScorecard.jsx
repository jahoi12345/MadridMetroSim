// "Add to scorecard" for a planned trip (to wire into the route results): tracks the trip at the time it was
// planned for and replays it at once on the logged history (scorecardApi.js). Usage:
//   <AddToScorecard from={from} to={to} depart={result.depart} arriveBy={arriveBy} />
// from/to: {lat, lon, name}; depart / arriveBy: Unix seconds (arriveBy for an arrive-by plan). Optional
// `label` names the trip ("Home → Work"); `className` styles the button; `onAdded(out)` after it's added.
// PinRoute: "I'd take this one" on a route option, or "Check my route on the scorecard" for a route you built;
// it pins the route to the trip (adding the trip at the plan's time if needed), to compare with our pick.
import { useEffect, useState } from "react";
import { useStore } from "../../store.js";
import { toast } from "../../lib/toast.jsx";
import { t } from "../../lib/i18n.js";
import { useT } from "../../lib/useT.js";
import { addToScorecard, findPin, loadScorecardTrips, pinRoute, ridesOf, tripTiming, useScorecardTrips } from "./scorecardApi.js";

// Open Reliability › Scorecard (where the trip's replay shows).
export function openScorecard() {
  const st = useStore.getState();
  st.setGapMode("scorecard");
  st.setTab("gaps");
}

export default function AddToScorecard({ from, to, depart, arriveBy, label, className = "cm-link", onAdded }) {
  const tr = useT();
  const [busy, setBusy] = useState(false);
  if (!from || !to) return null;
  const add = async () => {
    setBusy(true);
    try {
      const timing = tripTiming({ depart, arriveBy });
      const out = await addToScorecard({ from, to, label, ...timing });
      toast(t("rel.sc.add.added", { at: out.tracked.at_time }), { tone: "good" });
      onAdded?.(out);
    } catch (err) {
      toast(t("rel.sc.add.failed", { err: err.message }), { tone: "bad" });
    } finally {
      setBusy(false);
    }
  };
  return (
    <button type="button" className={className} onClick={add} disabled={busy} title={tr("rel.sc.add.buttonTitle")}>
      {tr("rel.sc.add.button")}
    </button>
  );
}

// Pin a route to its trip on the scorecard. it: the itinerary (planner option or /api/evaluate's); source "option" |
// "own"; depart / arriveBy: the plan's times (the trip is added at them when it isn't on the scorecard yet).
// inButton: rendered inside an option card (a <button>), so it's a span with the button role, as "Edit as my own route".
export function PinRoute({ it, from, to, depart, arriveBy, source, inButton = false, className = "cm-link" }) {
  const tr = useT();
  const data = useScorecardTrips((s) => s.data);
  const [busy, setBusy] = useState(false);
  useEffect(() => { if (!useScorecardTrips.getState().data) loadScorecardTrips().catch(() => {}); }, []);
  if (!from || !to || !it) return null;
  const rides = ridesOf(it);
  if (!rides.length) return null;
  const pinned = findPin(data, from, to, rides);
  const stop = (e) => { e.stopPropagation(); e.preventDefault(); };
  const act = async (e) => {
    stop(e);
    if (busy) return;
    if (pinned) { openScorecard(); return; }
    setBusy(true);
    try {
      const out = await pinRoute({ from, to, rides, source, summary: it.summary, timing: tripTiming({ depart, arriveBy }) });
      toast(t(out.added ? "rel.sc.pin.addedTrip" : "rel.sc.pin.added"), { tone: "good" });
    } catch (err) {
      toast(t("rel.sc.pin.failed", { err: err.message }), { tone: "bad" });
    } finally {
      setBusy(false);
    }
  };
  const text = busy ? tr("rel.sc.pin.adding") : pinned ? tr("rel.sc.pin.pinned") : tr(`rel.sc.pin.${source}`);
  const title = pinned ? tr("rel.sc.pin.pinnedTitle") : tr(source === "own" ? "rel.sc.pin.ownTitle" : "rel.sc.pin.optionTitle");
  const cls = `${className} sc-pin${pinned ? " on" : ""}`;
  if (inButton) {
    return (
      <span className={cls} role="button" tabIndex={0} title={title} aria-disabled={busy || undefined}
        onClick={act} onKeyDown={(e) => { if (e.key === "Enter" || e.key === " ") act(e); }}>{text}</span>
    );
  }
  return <button type="button" className={cls} title={title} disabled={busy} onClick={act}>{text}</button>;
}
