// The floating tooltip used by charts and the map diagram: showTip(html, mouseEvent) / hideTip().
import { useLayoutEffect, useRef } from "react";
import { create } from "zustand";

const useTip = create(() => ({ html: null, x: 0, y: 0 }));

export const showTip = (html, ev) => useTip.setState({ html, x: ev.clientX, y: ev.clientY });
export const hideTip = () => useTip.setState({ html: null });

export function Tooltip() {
  const { html, x, y } = useTip();
  const ref = useRef(null);
  // Keep it inside the window: flip to the other side of the pointer near the edges.
  useLayoutEffect(() => {
    const el = ref.current;
    if (!el || html == null) return;
    const pad = 12, w = el.offsetWidth, h = el.offsetHeight;
    let left = x + pad, top = y + pad;
    if (left + w > innerWidth - 8) left = x - w - pad;
    if (top + h > innerHeight - 8) top = y - h - pad;
    el.style.left = `${left}px`;
    el.style.top = `${top}px`;
  }, [html, x, y]);
  return <div ref={ref} className="tooltip" role="tooltip" hidden={html == null} dangerouslySetInnerHTML={{ __html: html ?? "" }} />;
}
