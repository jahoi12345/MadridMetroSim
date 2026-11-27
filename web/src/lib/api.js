import { getLang } from "./i18n.js";
import { STATIC_DEMO } from "../demo/flag.js";
import { installStaticApi } from "../demo/staticApi.js";

// Static demo build: /api/* is answered from recorded JSON (demo/staticApi.js), so every fetch path works unchanged.
if (STATIC_DEMO) installStaticApi();

// An /api URL with the UI's language (lang=es), for the endpoints that write sentences server-side (plan
// notes, alert notes, step-free texts, commute headlines, ...). English is the server's default, so English
// URLs stay as they were; endpoints without sentences ignore the parameter.
export function withLang(url) {
  const lang = getLang();
  if (lang === "en" || !url.startsWith("/api/") || /[?&]lang=/.test(url)) return url;
  return `${url}${url.includes("?") ? "&" : "?"}lang=${lang}`;
}

export async function getJSON(url) {
  const r = await fetch(withLang(url));
  if (!r.ok) throw new Error(`${url}: ${r.status} ${await r.text()}`);
  return r.json();
}
