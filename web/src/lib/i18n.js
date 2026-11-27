// The UI's languages: Spanish and English. A small in-house module (no dependency): dictionaries in
// web/src/i18n/{en,es}.js, grouped by area ("route.legs.walkTo"), and `t(key, vars)` to read them in the
// current language. Kept free of React and the store so plain node can run the label modules that use it
// (tests/test_backup.py, tests/test_service_alerts.py run route/backupLabels.js and route/legLabels.js);
// React components use `useT()` from ./useT.js instead, which re-renders them when the language changes.
//
// A dictionary value is
//   - a string with {placeholders}: t("route.walkTo", { m: 300, dest: "Sol" });
//   - plural forms { one, other } (and optionally zero), picked by vars.n with Intl.PluralRules;
//   - a function (vars) => string, for grammar a template can't say.
// A key missing in Spanish falls back to English (and warns once in development).
import en from "../i18n/en.js";
import es from "../i18n/es.js";

const DICTS = { en, es };
export const LANGS = ["es", "en"];
const LOCALE = { es: "es-ES", en: "en-GB" };
export const TZ = "Europe/Madrid";

let current = "en";
const listeners = new Set();

export const getLang = () => current;
// The Intl locale of the current language (es-ES, en-GB: 24-hour clocks in both).
export const locale = () => LOCALE[current];

export function setLang(lang) {
  if (!DICTS[lang] || lang === current) return;
  current = lang;
  for (const f of listeners) f(lang);
}
// Call f(lang) whenever the language changes; returns the unsubscribe function. For imperative code
// (map layers, popups) that bakes text in and has to redraw it.
export function onLang(f) {
  listeners.add(f);
  return () => listeners.delete(f);
}

// es* → Spanish, anything else English.
export function browserLang() {
  try {
    const langs = navigator.languages?.length ? navigator.languages : [navigator.language];
    return /^es\b/i.test(langs[0] || "") ? "es" : "en";
  } catch {
    return "en";
  }
}

const DEV = !!(import.meta.env && import.meta.env.DEV);
const warned = new Set();

function lookup(dict, key) {
  let v = dict;
  for (const part of key.split(".")) {
    if (v == null || typeof v !== "object") return undefined;
    v = v[part];
  }
  return v;
}

const rules = {};
export function pluralForm(n, lang = current) {
  rules[lang] ||= new Intl.PluralRules(LOCALE[lang]);
  return rules[lang].select(n);
}

// Fill {name} placeholders. With only strings and numbers it returns a string; when a value is anything
// else (a React element) it returns an array of parts, which useT() keys for React.
export function format(template, vars) {
  if (!vars || !template.includes("{")) return template;
  const parts = template.split(/\{(\w+)\}/);
  let rich = false;
  for (let i = 1; i < parts.length; i += 2) {
    const v = vars[parts[i]];
    if (v === undefined) parts[i] = `{${parts[i]}}`;
    else {
      parts[i] = v;
      if (v !== null && typeof v === "object") rich = true;
    }
  }
  if (!rich) return parts.join("");
  return parts.filter((p) => p !== "" && p !== null && p !== false);
}

function resolve(value, vars, lang) {
  if (typeof value === "function") return value(vars || {}, lang);
  if (value && typeof value === "object") {
    const n = Number(vars?.n ?? 0);
    const form = n === 0 && value.zero != null ? "zero" : pluralForm(n, lang);
    value = value[form] ?? value.other;
  }
  return typeof value === "string" ? format(value, vars) : value;
}

// The text for `key` in the current language (or `lang`).
export function t(key, vars, lang = current) {
  let value = lookup(DICTS[lang], key);
  if (value === undefined && lang !== "en") {
    if (DEV && !warned.has(`${lang}:${key}`)) {
      warned.add(`${lang}:${key}`);
      console.warn(`i18n: no ${lang} text for "${key}", using English`);
    }
    value = lookup(DICTS.en, key);
  }
  if (value === undefined) {
    if (DEV && !warned.has(`en:${key}`)) { warned.add(`en:${key}`); console.warn(`i18n: unknown key "${key}"`); }
    return key;
  }
  return resolve(value, vars, lang);
}

// True when the key exists (in the current language or English): for optional texts such as a mapping
// of API codes.
export const has = (key) => lookup(DICTS[current], key) !== undefined || lookup(DICTS.en, key) !== undefined;

// ---------- numbers, dates and times in the current locale ----------

const nf = {};
const fmtCache = (opts) => {
  const k = `${current}|${JSON.stringify(opts || {})}`;
  return (nf[k] ||= new Intl.NumberFormat(locale(), opts));
};
// 1,234.5 / 1.234,5 (Spanish groups from five digits: 1000, 12.345).
export const fmtNum = (n, opts) => (n == null || Number.isNaN(n) ? "–" : fmtCache(opts).format(n));
// A share 0..1 as a whole percentage: "95%" / "95 %".
export const fmtPct = (p, digits = 0) => fmtNum(p, { style: "percent", maximumFractionDigits: digits, minimumFractionDigits: 0 });

const df = {};
function dateFmt(opts) {
  const k = `${current}|${JSON.stringify(opts)}`;
  return (df[k] ||= new Intl.DateTimeFormat(locale(), opts));
}
const toDate = (ts) => (ts instanceof Date ? ts : new Date(ts * 1000)); // ts: unix seconds, or a Date
// "08:21" in Madrid (tz: null for the browser's own time zone).
export const fmtClock = (ts, tz = TZ) => dateFmt({ hour: "2-digit", minute: "2-digit", ...(tz ? { timeZone: tz } : {}) }).format(toDate(ts));
// "28 Oct" / "28 oct".
export const fmtDay = (ts, tz = TZ) => dateFmt({ day: "numeric", month: "short", ...(tz ? { timeZone: tz } : {}) }).format(toDate(ts));
// Any Intl.DateTimeFormat options, in Madrid unless they say otherwise.
export const fmtDate = (ts, opts = {}) => dateFmt({ timeZone: TZ, ...opts }).format(toDate(ts));
// "a, b and c" / "a, b y c".
export const fmtList = (items, type = "conjunction") => new Intl.ListFormat(locale(), { style: "long", type }).format(items);
