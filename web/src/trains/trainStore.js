// Timebar state shared by the React timebar/diagram and the imperative train layer. The layer's
// own `tr` object stays the source of truth for the frame loop; this mirrors only what React shows,
// and changes a few times per interaction rather than every frame (tau isn't here: the loop writes
// the time label and slider position straight to the DOM).
import { create } from "zustand";

export const useTrains = create(() => ({
  mode: "live", // or "history"
  playing: false,
  speed: 60,
  tl: null, // last /api/timeline response (also when it has no days)
  routesReady: false, // /api/routes loaded (the diagram needs them)
  onMap: 0, // trains currently drawn on the map
  selected: null, // id of the train whose popup is open
  following: false, // keep the map centred on the selected train
  info: null, // the selected train's line, destination and next stop (refreshed twice a second)
}));
