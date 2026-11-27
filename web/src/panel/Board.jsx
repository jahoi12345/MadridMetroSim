// A station's live times drawn like Metro de Madrid's platform displays: amber dot-matrix text on
// black, one panel per platform with the next train large and the one after ("siguiente") below.
// The display text itself stays in Spanish, as on the real displays ("Llegando", "Siguiente", "Andén").
// Minutes roll when they change, and when the front train leaves the next one slides up into its place.
import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { Chip } from "../lib/chip.jsx";
import { boardTimes, clock } from "../lib/format.js";
import { EASE_OUT, motionEnabled, slideUp } from "../lib/motion.js";
import { waapi } from "animejs";
import { useT } from "../lib/useT.js";

const ROLL_MS = 220;

// One value of a rolling figure: the new one rises in from below while the old one leaves upwards.
function RollItem({ v, out, onDone }) {
  const el = useRef(null);
  useLayoutEffect(() => {
    if (!motionEnabled()) { if (out) onDone(); return; }
    const a = waapi.animate(el.current, out
      ? { transform: ["translateY(0%)", "translateY(-100%)"], opacity: [1, 0], duration: ROLL_MS * 0.8, ease: EASE_OUT }
      : { transform: ["translateY(100%)", "translateY(0%)"], opacity: [0, 1], duration: ROLL_MS, ease: EASE_OUT });
    if (out) a.then(onDone);
  }, [out]); // eslint-disable-line react-hooks/exhaustive-deps
  return <span ref={el}>{v}</span>;
}

export function Roll({ value }) {
  const [items, setItems] = useState([{ v: value, k: 0 }]);
  const last = useRef(value), next = useRef(1);
  useEffect(() => {
    if (value === last.current) return;
    last.current = value;
    const k = next.current++;
    setItems((it) => [...it.filter((x) => !x.out).map((x) => ({ ...x, out: true })), { v: value, k }]);
  }, [value]);
  const done = (k) => setItems((it) => it.filter((x) => x.k !== k));
  return <span className="roll">{items.map((x) => <RollItem key={x.k} v={x.v} out={x.out} onDone={() => done(x.k)} />)}</span>;
}

// Transit-app style "live" mark: the time comes from the platform display right now.
export const LiveIcon = () => (
  <svg className="live-ico" viewBox="0 0 12 12" aria-hidden="true">
    <path d="M2 10a8 8 0 0 1 8-8" /><path d="M2 10a4.5 4.5 0 0 1 4.5-4.5" /><circle cx="2.4" cy="9.6" r="1.1" />
  </svg>
);

function Minutes({ m }) {
  if (m === 0) return <span className="led-min arriving">Llegando</span>;
  return <span className="led-min"><Roll value={m} /><small>min</small></span>;
}

// One platform's display at time `now` (live, or the replay time).
function Platform({ b, now, live, showPlatform }) {
  const t = useT();
  const { first, second } = boardTimes(b, now);
  const rows = useRef(null), prev = useRef(first);
  // The front train left: what was "siguiente" (or a new train) moves up to the top line.
  useEffect(() => {
    const was = prev.current;
    prev.current = first;
    if (was != null && first != null && was <= 1 && first > was + 1) slideUp(rows.current);
  }, [first]);

  const stale = b.status === "expired" ? t("panel.board.frozen", { time: clock(b.issued_at) }) : t("panel.board.noTrain");
  return (
    <div className={`led${first == null ? " off" : ""}`} title={first == null ? stale : live ? t("panel.board.live") : t("panel.board.then")}>
      <div ref={rows}>
        {showPlatform && <div className="led-platform">Andén {b.platform}</div>}
        <div className="led-row">
          <span className="led-dest">{b.destination}</span>
          {first == null ? <span className="led-min none">Sin información</span>
            : <span className="led-now">{live && <LiveIcon />}<Minutes m={first} /></span>}
        </div>
        {second != null && (
          <div className="led-row second">
            <span className="led-dest">Siguiente</span>
            <Minutes m={second} />
          </div>
        )}
      </div>
    </div>
  );
}

export default function LineBoard({ line, boards, now, live }) {
  const t = useT();
  const sorted = [...boards].sort((a, b) => String(a.platform).localeCompare(String(b.platform)));
  // Two platforms can show the same destination (Line 6 is a loop): then say which platform is which.
  const dests = sorted.map((b) => b.destination);
  const showPlatform = new Set(dests).size < dests.length;
  return (
    <section className="mboard">
      <div className="mboard-head"><Chip line={line} /> {t("panel.board.line", { line })}</div>
      {sorted.map((b) => <Platform key={`${b.platform}|${b.destination}`} b={b} now={now} live={live} showPlatform={showPlatform} />)}
    </section>
  );
}
