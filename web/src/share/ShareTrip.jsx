// "Share ETA" on a planned option: makes a link (POST /api/share) that opens the live ETA page
// (share/Viewer.jsx) and offers it to copy or send. The card itself is a <button>, so the trigger is a
// span with role="button" (like the card's other links) and the sheet is a portal on <body>.
import { useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { withLang } from "../lib/api.js";
import { CloseIcon } from "../lib/icons.jsx";
import { fmtClock } from "../lib/i18n.js";
import { useT } from "../lib/useT.js";
import { useRoute } from "../route/routeStore.js";
import { shareBody, shareMessage } from "./shareCore.js";
import "./share.css";

const HIDE_START_M = 200; // api/share.py HIDE_START_M

const ShareIcon = () => (
  <svg className="ico" viewBox="0 0 24 24" aria-hidden="true"><path d="M12 15V3M8 7l4-4 4 4M5 12v7a2 2 0 002 2h10a2 2 0 002-2v-7" /></svg>
);

async function createShare(it, destination) {
  const r = await fetch(withLang("/api/share"), {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(shareBody(it, destination)),
  });
  if (!r.ok) {
    let msg = `${r.status}`;
    try { msg = (await r.json()).detail || msg; } catch { /* not JSON */ }
    throw new Error(msg);
  }
  return r.json();
}

export default function ShareTrip({ it, destination }) {
  const t = useT();
  const to = useRoute((s) => s.to);
  const dest = destination ?? to?.name ?? null;
  const [open, setOpen] = useState(false);
  const [state, setState] = useState(null); // {loading} | {error} | {link}
  const made = useRef(null); // the link made for this option (one per card: reopening reuses it)

  const start = (e) => {
    e.stopPropagation();
    e.preventDefault();
    setOpen(true);
    if (made.current && made.current.expires_at > Date.now() / 1000 + 60) { setState({ link: made.current }); return; }
    setState({ loading: true });
    createShare(it, dest).then((link) => { made.current = link; setState({ link }); }, (err) => setState({ error: err.message }));
  };

  return (
    <>
      <span className="sh-trigger" role="button" tabIndex={0} onClick={start}
        onKeyDown={(e) => { if (e.key === "Enter" || e.key === " ") start(e); }}>
        <ShareIcon />{t("share.button")}
      </span>
      {open && createPortal(<Sheet state={state} dest={dest} arrive={it.planned?.arrive} onClose={() => setOpen(false)} />, document.body)}
    </>
  );
}

function Sheet({ state, dest, arrive, onClose }) {
  const t = useT();
  const [copied, setCopied] = useState(false);
  const panel = useRef(null);
  useEffect(() => {
    const key = (e) => { if (e.key === "Escape") onClose(); };
    document.addEventListener("keydown", key);
    panel.current?.focus();
    return () => document.removeEventListener("keydown", key);
  }, [onClose]);
  const link = state?.link;
  const copy = async () => {
    try { await navigator.clipboard.writeText(link.url); setCopied(true); setTimeout(() => setCopied(false), 1600); } catch { /* no clipboard: the field is selectable */ }
  };
  const send = () => navigator.share?.({ title: t("share.title"), text: shareMessage(dest, arrive), url: link.url }).catch(() => {});
  return (
    <div className="sh-backdrop" onClick={(e) => { e.stopPropagation(); onClose(); }}>
      <div className="sh-sheet" role="dialog" aria-modal="true" aria-labelledby="sh-title" tabIndex={-1} ref={panel}
        onClick={(e) => e.stopPropagation()}>
        <div className="sh-head">
          <h2 id="sh-title">{t("share.title")}</h2>
          <button className="sh-close" aria-label={t("share.close")} onClick={onClose}><CloseIcon /></button>
        </div>
        <p className="sh-intro">{t("share.intro")}</p>
        {state?.loading && <p className="meta" aria-live="polite">{t("share.creating")}</p>}
        {state?.error && <p className="sh-err" role="alert">{t("share.failed", { error: state.error })}</p>}
        {link && (
          <>
            <div className="sh-link">
              <input readOnly value={link.url} aria-label={t("share.title")} onFocus={(e) => e.target.select()} />
              <button className="sh-btn" onClick={copy}>{copied ? t("share.copied") : t("share.copy")}</button>
            </div>
            {typeof navigator !== "undefined" && navigator.share && <button className="sh-btn sh-wide" onClick={send}>{t("share.shareVia")}</button>}
            <p className="sh-note"><b>{t("share.tailnet")}</b></p>
            <p className="meta">{t("share.expires", { clock: fmtClock(link.expires_at) })} {t("share.privacy", { m: HIDE_START_M })}</p>
          </>
        )}
      </div>
    </div>
  );
}
