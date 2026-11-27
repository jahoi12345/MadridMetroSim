import { useEffect } from "react";
import { useStore } from "./store.js";
import { getJSON } from "./lib/api.js";
import { Tooltip } from "./lib/tooltip.jsx";
import { Toaster, toast } from "./lib/toast.jsx";
import { t } from "./lib/i18n.js";
import TopBar from "./TopBar.jsx";
import MapView from "./map/MapView.jsx";
import Panel from "./panel/Panel.jsx";
import CommandPalette from "./panel/CommandPalette.jsx";
import Intro from "./intro/Intro.jsx";
import Diagram from "./trains/Diagram.jsx";
import TimebarDock from "./TimebarDock.jsx";
import { startTrainLayer } from "./trains/trainLayer.js";
import { useTrains } from "./trains/trainStore.js";
import { startBusLayer } from "./buses/busLayer.js";
import { startBusLines } from "./buses/busLines.js";
import { startCercanias } from "./map/cercanias.js";
import { APP } from "./phone/appMode.js";
import { STATIC_DEMO } from "./demo/flag.js";

const LIVE_REFRESH_MS = 30_000;

export default function App() {
  const network = useStore((s) => s.network);

  // Boot: the network first (everything draws from it), then live boards every 30 s and the trains.
  useEffect(() => {
    let timer;
    (async () => {
      try {
        useStore.getState().setNetwork(await getJSON("/api/network"));
      } catch (err) {
        useStore.setState({ networkError: String(err) });
        toast(t("app.networkError"), { tone: "bad" });
        return;
      }
      startTrainLayer();
      if (!APP) { startBusLayer(); startBusLines(); } // the app shows no buses on the map
      startCercanias();
      // Live times: a toast when they drop out or come back, or their source changes (logger / direct).
      let lastOk = null, lastSource = null;
      const refreshLive = async () => {
        try {
          const live = await getJSON("/api/live");
          useStore.getState().setLive(live);
          if (lastOk === false) toast(t("app.liveBack"), { tone: "good" });
          else if (lastSource && live.source !== lastSource) {
            toast(t(live.source === "logger" ? "app.loggerBack" : "app.loggerStopped"),
              { tone: live.source === "logger" ? "good" : "warn" });
          }
          lastOk = true; lastSource = live.source;
        } catch (err) {
          useStore.setState({ liveError: String(err) });
          if (lastOk !== false) toast(t("app.liveError"), { tone: "bad" });
          lastOk = false;
        }
      };
      await refreshLive();
      timer = setInterval(refreshLive, LIVE_REFRESH_MS);
    })();
    return () => clearInterval(timer);
  }, []);

  // Say when the map (and the station boards with it) switches between live and a replay of the past.
  useEffect(() => useTrains.subscribe((s, prev) => {
    if (s.mode === prev.mode) return;
    if (STATIC_DEMO) return; // the demo is always a replay: nothing to announce, and no live mode to come back to
    if (s.mode === "history") toast(t("app.replaying"));
    else toast(t("app.backToLive"), { tone: "good" });
  }), []);

  return (
    <>
      {!APP && <TopBar />}
      <main className="layout">
        <section className="map-wrap">
          <MapView network={network} />
          {!APP && <TimebarDock />}
          <Diagram />
        </section>
        <Panel />
      </main>
      <Tooltip />
      <Toaster />
      <CommandPalette />
      <Intro />
    </>
  );
}
