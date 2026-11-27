import "./phone/appMode.js"; // first: app mode is decided before anything reads it
import { createRoot } from "react-dom/client";
import "leaflet/dist/leaflet.css";
import "./styles.css";
import "./app.css";
import "./phone/phone.css";
import App from "./App.jsx";
import { startIntroOnLoad } from "./intro/introStore.js";

startIntroOnLoad(); // before the first render, so the intro covers the app from the first paint

createRoot(document.getElementById("root")).render(<App />);
