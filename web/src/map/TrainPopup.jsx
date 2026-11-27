// The popup on a clicked train (like Mini Tokyo 3D's): its line and destination in the line's colour,
// the next stop, and Follow, which keeps the map centred on the train until you drag the map.
// React renders into the Leaflet popup's element; the train layer moves the popup with the train.
import { useEffect, useMemo, useRef } from "react";
import { createPortal } from "react-dom";
import L from "leaflet";
import { lineColor, useStore } from "../store.js";
import { whenMap } from "../lib/map.js";
import { badgeText } from "../lib/chip.jsx";
import { useTrains } from "../trains/trainStore.js";
import { bindTrainPopup, selectTrain, setFollowing, trainLatLng } from "../trains/trainLayer.js";
import { popIn } from "../lib/motion.js";
import { CloseIcon } from "../lib/icons.jsx";
import { useT } from "../lib/useT.js";

// Room the popup needs around its train (it sits above it, centred) and the strip the control column
// covers on the right. Leaflet's autoPan would re-pan on every move, so the map shifts once on open.
const POPUP_W = 240, POPUP_H = 190, EDGE = 12, CONTROLS_W = 60;
function fitPopup(map, ll) {
  const p = map.latLngToContainerPoint(ll), size = map.getSize();
  const left = p.x - POPUP_W / 2 - EDGE, right = p.x + POPUP_W / 2 + CONTROLS_W - size.x, top = p.y - POPUP_H - EDGE;
  const dx = left < 0 ? left : right > 0 ? right : 0, dy = top < 0 ? top : 0;
  if (dx || dy) map.panBy([dx, dy]);
}

export default function TrainPopup() {
  const t = useT();
  const { selected, following, info } = useTrains();
  const el = useMemo(() => document.createElement("div"), []);
  const popup = useRef(null);

  useEffect(() => {
    popup.current = L.popup({
      className: "train-popup", closeButton: false, autoClose: false, closeOnClick: false, autoPan: false, offset: [0, -8],
    }).setContent(el);
    bindTrainPopup(popup.current);
    return () => bindTrainPopup(null);
  }, [el]);

  useEffect(() => {
    whenMap().then((map) => {
      if (selected == null) { map.closePopup(popup.current); return; }
      if (!map.hasLayer(popup.current)) {
        const ll = trainLatLng(selected);
        popup.current.setLatLng(ll || map.getCenter()).openOn(map); // the train layer keeps it on the train
        popIn(el.parentElement?.parentElement);
        if (ll) fitPopup(map, ll);
      }
    });
  }, [selected, el]);

  if (selected == null || !info) return null;
  const color = lineColor(info.line);
  return createPortal(
    <div className="tp">
      <div className="tp-head" style={{ background: color, color: badgeText(color, "#ffffff") }}>
        <b>{t("map.popup.line", { line: info.line })}</b><span>→ {info.dest}</span>
      </div>
      <div className="tp-body">
        <div>{t(info.eta ? "map.popup.nextStopIn" : "map.popup.nextStopNow", { name: <b>{info.next}</b>, n: info.eta })}</div>
        <div className="meta">{t("map.popup.estimated")}</div>
        <div className="tp-actions">
          <button className={`tp-follow${following ? " on" : ""}`} aria-pressed={following} onClick={() => setFollowing(!following)}>
            {t(following ? "map.popup.following" : "map.popup.follow")}
          </button>
          <button onClick={() => useStore.getState().selectStation(info.nextKey)}>{t("map.popup.nextStation")}</button>
          <button className="tp-close" aria-label={t("common.close")} onClick={() => selectTrain(null)}><CloseIcon /></button>
        </div>
      </div>
    </div>,
    el,
  );
}
