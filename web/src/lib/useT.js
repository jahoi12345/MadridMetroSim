// React side of lib/i18n.js: `const t = useT()` in a component gives t(key, vars) in the current language
// and re-renders the component when the language changes. Values may be React elements
// (t("route.walkTo", { dest: <b>{name}</b> })): the parts come back keyed, ready to render.
import { Fragment, createElement, useMemo } from "react";
import { useStore } from "../store.js";
import { t as translate } from "./i18n.js";

const keyed = (r) => (Array.isArray(r)
  ? r.map((p, i) => (p !== null && typeof p === "object" ? createElement(Fragment, { key: i }, p) : p))
  : r);

// t() outside a hook (an event handler, a helper called from render) with rich values keyed too.
export const tx = (key, vars) => keyed(translate(key, vars));

export function useLang() {
  return useStore((s) => s.settings.lang);
}

export function useT() {
  const lang = useLang();
  // A new function per language, so memoized children that take `t` re-render too.
  return useMemo(() => (key, vars) => keyed(translate(key, vars, lang)), [lang]);
}
