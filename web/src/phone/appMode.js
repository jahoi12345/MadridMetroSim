// The iOS app (ios-app/, a Capacitor shell that loads this same web app from the server) runs it in
// "app mode": a live-only interface for using it on the move. No top bar, replay, Data health or
// Reliability; a home sheet with "Where to?", Home/Work and departures near you instead. ?app in the
// address bar turns it on in a browser too, for working on it without the simulator.
// Imported first in main.jsx, so the class is on <html> before anything renders.
import { create } from "zustand";

export const APP = (() => {
  try {
    return !!window.Capacitor?.isNativePlatform?.() || new URLSearchParams(location.search).has("app");
  } catch {
    return false;
  }
})();

if (APP) document.documentElement.classList.add("app-mode");

// Requests for the bottom sheet from inside it (Panel.jsx owns the sheet and acts on them).
// stop: "peek" | "half" | "full"; n is bumped so the same stop can be asked for twice.
export const useSheetAsk = create(() => ({ stop: null, n: 0 }));
export const askSheet = (stop) => useSheetAsk.setState((s) => ({ stop, n: s.n + 1 }));
