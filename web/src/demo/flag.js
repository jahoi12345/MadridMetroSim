// True in the static GitHub Pages build (`npm run build:demo`): no backend, every /api/* call is answered from
// the JSON files under public/demo/ (see staticApi.js). Optional chaining: plain node runs some of these modules.
export const STATIC_DEMO = import.meta.env?.VITE_STATIC_DEMO === "1";
// The recorded service day, shown in the banner. Keep in step with scripts/demo/record_day.py --day.
export const DEMO_DAY = "2026-11-18";
export const REPO_URL = "https://github.com/jahoi12345/MadridMetroSim";
