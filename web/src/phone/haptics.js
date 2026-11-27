// Haptics in the iOS app, through Capacitor's Haptics plugin (ios-app/ installs @capacitor/haptics; the
// native bridge exposes it as window.Capacitor.Plugins.Haptics, so the web app needs no dependency).
// In a browser every call does nothing.
//   tick:    a sheet settling at a stop, a choice made (light)
//   press:   a button that starts something (medium)
//   success: route options are ready
//   warn:    something failed (no location, no route)
const plugin = () => {
  try { return window.Capacitor?.Plugins?.Haptics || null; } catch { return null; }
};
const call = (f) => { const h = plugin(); if (h) Promise.resolve().then(() => f(h)).catch(() => {}); };

export const haptic = {
  tick: () => call((h) => h.impact({ style: "LIGHT" })),
  press: () => call((h) => h.impact({ style: "MEDIUM" })),
  success: () => call((h) => h.notification({ type: "SUCCESS" })),
  warn: () => call((h) => h.notification({ type: "WARNING" })),
};
