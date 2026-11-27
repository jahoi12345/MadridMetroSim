import type { CapacitorConfig } from "@capacitor/cli";

// The app is a native shell around the web app the Oracle server already serves, so a deploy
// updates the app without a rebuild. The phone reaches the server through Tailscale; the
// simulator can't (this Mac isn't on the tailnet), so `npm run sync:sim` points it at the
// SSH tunnel on localhost:8000 instead, and `npm run sync:dev` at the Vite dev server (live reload).
const url = process.env.MADRIDSIM_APP_URL ?? "http://localhost:8000";

const config: CapacitorConfig = {
  appId: "dev.madridmetrosim.app",
  appName: "Madrid Metro",
  webDir: "www",
  server: {
    url,
    cleartext: url.startsWith("http:"),
    // Shown when the server can't be reached (Tailscale off, no signal).
    errorPath: "offline.html",
  },
  ios: {
    // The web app runs edge to edge (viewport-fit=cover) and pads itself by the safe areas.
    contentInset: "never",
    backgroundColor: "#ffffff",
  },
};

export default config;
