import { useEffect, useRef } from "react";

// Run `load` now and every `ms` while `active` (a tab that's showing), and again whenever `deps` change.
export function usePoll(load, ms, active, deps = []) {
  const fn = useRef(load);
  fn.current = load;
  useEffect(() => {
    if (!active) return;
    fn.current();
    const t = setInterval(() => fn.current(), ms);
    return () => clearInterval(t);
  }, [active, ms, ...deps]); // eslint-disable-line react-hooks/exhaustive-deps
}
