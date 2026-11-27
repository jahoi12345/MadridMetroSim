// Entry of share.html, the live ETA page a shared link opens (Viewer.jsx). Its own small bundle: the map
// app (three.js, the intro, the panels) isn't loaded.
import { createRoot } from "react-dom/client";
import { browserLang, setLang } from "../lib/i18n.js";
import Viewer from "./Viewer.jsx";

const lang = new URLSearchParams(location.search).get("lang") || browserLang();
setLang(lang === "es" ? "es" : "en");
document.documentElement.lang = lang === "es" ? "es" : "en";
const token = new URLSearchParams(location.search).get("t") || "";

createRoot(document.getElementById("root")).render(<Viewer token={token} />);
