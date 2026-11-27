// Static demo: stands in for the views that need the live server and its logged data.
import { useT } from "../lib/useT.js";
import "./demo.css";

export default function NotInDemo() {
  const t = useT();
  return <div className="demo-note"><h3>{t("demo.notAvailable")}</h3><p className="meta">{t("demo.notAvailableBody")}</p></div>;
}
