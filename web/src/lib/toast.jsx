// Small notices for things that happen in the background (Sonner-style): toast("Live times are back",
// {tone: "good"}). They stack in the bottom-right corner, leave on their own after a few
// seconds, wait while hovered or while the tab is hidden, and exit faster than they enter.
import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { create } from "zustand";
import { waapi } from "animejs";
import { EASE_OUT, motionEnabled } from "./motion.js";
import { CloseIcon } from "./icons.jsx";
import { useT } from "./useT.js";

const SHOW_MS = 4500;
const ENTER_MS = 220, EXIT_MS = 150;
const MAX = 3;

const useToasts = create(() => ({ items: [] }));
let nextId = 1;

// tone: "info" | "good" | "warn" | "bad". A toast with the same text as one showing replaces it.
export function toast(text, { tone = "info" } = {}) {
  const items = useToasts.getState().items.filter((t) => t.text !== text);
  useToasts.setState({ items: [...items, { id: nextId++, text, tone }].slice(-MAX) });
}
const remove = (id) => useToasts.setState({ items: useToasts.getState().items.filter((t) => t.id !== id) });

function Toast({ t, paused }) {
  const tr = useT();
  const el = useRef(null);
  const [leaving, setLeaving] = useState(false);
  const left = useRef(SHOW_MS);

  useLayoutEffect(() => {
    if (motionEnabled()) waapi.animate(el.current, { opacity: [0, 1], transform: ["translateY(8px)", "translateY(0px)"], duration: ENTER_MS, ease: EASE_OUT });
  }, []);

  // Count down only while it can be read: not while hovered or with the tab in the background.
  useEffect(() => {
    if (paused || leaving) return;
    const start = Date.now();
    const timer = setTimeout(() => setLeaving(true), left.current);
    return () => { clearTimeout(timer); left.current -= Date.now() - start; };
  }, [paused, leaving]);

  useEffect(() => {
    if (!leaving) return;
    if (!motionEnabled()) { remove(t.id); return; }
    // Leaves by the edge it came from.
    waapi.animate(el.current, { opacity: [1, 0], transform: ["translateY(0px)", "translateY(8px)"], duration: EXIT_MS, ease: EASE_OUT })
      .then(() => remove(t.id));
  }, [leaving, t.id]);

  return (
    <div ref={el} className={`toast ${t.tone}`} role="status">
      <span className="toast-dot" aria-hidden="true" />
      <span>{t.text}</span>
      <button className="toast-x" aria-label={tr("common.dismiss")} onClick={() => setLeaving(true)}><CloseIcon /></button>
    </div>
  );
}

export function Toaster() {
  const items = useToasts((s) => s.items);
  const [hovered, setHovered] = useState(false);
  const [hidden, setHidden] = useState(document.hidden);
  useEffect(() => {
    const f = () => setHidden(document.hidden);
    document.addEventListener("visibilitychange", f);
    return () => document.removeEventListener("visibilitychange", f);
  }, []);
  return (
    <div className="toaster" aria-live="polite" onMouseEnter={() => setHovered(true)} onMouseLeave={() => setHovered(false)}>
      {items.map((t) => <Toast key={t.id} t={t} paused={hovered || hidden} />)}
    </div>
  );
}
