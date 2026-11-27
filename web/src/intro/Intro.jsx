// The intro overlay: a "Click to begin" (so the browser allows sound), then a timed opener (the network drawing
// itself, or the logo: they take turns), then your train rushes past the screen and the live UI is there when it has gone.
// See docs/intro-animation-plan.md. Everything is torn down when it ends.
import { useEffect, useRef, useState } from "react";
import { animate } from "animejs";
import { endIntro, useIntro } from "./introStore.js";
import { createSound } from "./sound.js";
import { network } from "./variants/network.js";
import { logo } from "./variants/logo.js";
import "./intro.css";
import { useT } from "../lib/useT.js";
const RING_MS = 2400; // after the rush the last notes are left to ring out over the UI before the audio is closed

export default function Intro() {
  const on = useIntro((s) => !!s.variant);
  const run = useIntro((s) => s.run);
  return on ? <Overlay key={run} /> : null;
}

const SpeakerIcon = ({ off }) => (
  <svg viewBox="0 0 24 24" aria-hidden="true" className="ico">
    <path d="M4 9v6h4l5 4V5L8 9z" />
    {off ? <path d="M17 9l4 6M21 9l-4 6" /> : <path d="M16.5 8.5a5 5 0 010 7M19 6a8.5 8.5 0 010 12" />}
  </svg>
);

function Overlay() {
  const t = useT();
  const [gating, setGating] = useState(useIntro.getState().gate);
  const [sounding, setSounding] = useState(false); // sound is on for this run
  const [muted, setMuted] = useState(false);
  const root = useRef(null);
  const api = useRef({ begin() {}, leave() {}, mute() {} });

  useEffect(() => {
    const el = root.current;
    const { variant, speed, freeze, rush: freezeRush, gate, volume, soundChoice } = useIntro.getState();
    const q = (s) => el.querySelector(s);
    const w = innerWidth, h = innerHeight;
    q(".intro-svg").setAttribute("viewBox", `0 0 ${w} ${h}`);
    let dead = false, started = false, tl = null, rush = null, snd = null;

    // Whatever the openers and the rush ask for, it reaches the sound if there is one, and is ignored if not.
    const sound = new Proxy({}, { get: (_, cue) => (...args) => snd?.[cue]?.(...args) });

    // The 3D part (three.js, the 26 MB model) loads and warms up while the opener plays; null if it can't.
    const rushReady = import("./stage/rush.js")
      .then(({ createRush }) => createRush({ canvas: q(".intro-3d"), bg: q(".intro-bg"), svg: q(".intro-svg"), sound }))
      .catch((err) => { console.warn("intro: the train rush couldn't start", err); return null; });
    rushReady.then((r) => { if (dead) r?.dispose(); else rush = r; });

    // `ring`: how long the sound is left to ring on after the overlay has gone (the rush's ending note).
    const leave = (ms = 250, ring = 0) => {
      if (dead) return;
      dead = true;
      tl?.pause();
      snd?.close(ring);
      const finish = () => { rush?.dispose(); endIntro(); };
      if (ms <= 0) finish();
      else animate(el, { opacity: [1, 0], duration: ms, ease: "outQuad", onComplete: finish });
    };

    const startRush = async () => {
      if (dead) return;
      const r = await rushReady;
      if (dead) return;
      if (!r) { leave(); return; }
      el.dataset.phase = "rush";
      if (freezeRush != null) r.show(freezeRush);
      else r.play(() => leave(0, RING_MS));
    };

    const startOpener = () => {
      if (!started || !tl) return;
      tl.speed = speed;
      if (freeze == null) tl.play(); else tl.seek(freeze);
    };

    const begin = (withSound) => {
      if (started || dead) return;
      started = true;
      setGating(false);
      useIntro.setState({ soundChoice: withSound });
      if (withSound) {
        try { snd = createSound({ volume }); setSounding(true); } catch (err) { console.warn("intro: no sound", err); }
      }
      if (variant === "rush") startRush(); else startOpener();
    };

    if (variant !== "rush") {
      (variant === "logo" ? logo : network)({ svg: q(".intro-svg"), bg: q(".intro-bg"), w, h, done: startRush, sound })
        .then(({ tl: t }) => { if (dead) return; tl = t; startOpener(); })
        .catch((err) => { console.warn("intro: the opener failed", err); started = true; startRush(); });
    }
    // Replayed from a click or key press (the palette, the switch), so sound is allowed without asking again.
    if (!gate) begin(soundChoice !== false && freeze == null && freezeRush == null); // (no sound for a paused frame)

    api.current = { begin, leave, mute: (m) => { snd?.setMuted(m); setMuted(m); } };
    const onKey = (e) => {
      if (e.repeat) return;
      if (e.key === "Escape") { e.preventDefault(); leave(); }
      else if (e.key === "Enter") {
        e.preventDefault();
        if (!started) begin(true); else leave();
      }
    };
    document.addEventListener("keydown", onKey);
    q(gate ? ".intro-begin" : ".intro-skip").focus({ preventScroll: true });
    return () => {
      document.removeEventListener("keydown", onKey);
      dead = true;
      tl?.pause();
      snd?.close();
      rush?.dispose();
    };
  }, []);

  return (
    <div className="intro" ref={root} data-phase="opener">
      <div className="intro-bg" />
      <svg className="intro-svg" aria-hidden="true" />
      <canvas className="intro-3d" aria-hidden="true" />
      {gating && (
        <div className="intro-gate">
          <img src={`${import.meta.env.BASE_URL}metro-logo.svg`} alt="" width="84" />
          <button className="intro-begin" onClick={() => api.current.begin(true)}><SpeakerIcon /> {t("intro.begin")}</button>
          <button className="intro-nosound" onClick={() => api.current.begin(false)}>{t("intro.noSound")}</button>
        </div>
      )}
      <div className="intro-controls">
        {sounding && (
          <button className="intro-mute" aria-label={t(muted ? "intro.soundOn" : "intro.soundOff")} aria-pressed={muted} onClick={() => api.current.mute(!muted)}>
            <SpeakerIcon off={muted} />
          </button>
        )}
        <button className="intro-skip" onClick={() => api.current.leave()}>{t("intro.skip")}</button>
      </div>
    </div>
  );
}
