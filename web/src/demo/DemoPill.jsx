// Static demo: the top bar's status pill. Says what is being replayed and links to the repository.
import { DEMO_DAY, REPO_URL } from "./flag.js";
import { fmtDate } from "../lib/i18n.js";
import { useT } from "../lib/useT.js";
import "./demo.css";

export default function DemoPill() {
  const t = useT();
  const full = fmtDate(new Date(`${DEMO_DAY}T12:00:00`), { timeZone: undefined, weekday: "short", day: "numeric", month: "long", year: "numeric" });
  const short = fmtDate(new Date(`${DEMO_DAY}T12:00:00`), { timeZone: undefined, day: "numeric", month: "short" });
  return (
    <div className="demo-pill" id="demo-pill">
      <span className="dot" aria-hidden="true" />
      <span className="full">{t("demo.banner", { day: full })}</span>
      <span className="short">{t("demo.bannerShort", { day: short })}</span>
      <a href={REPO_URL} target="_blank" rel="noopener" title={t("demo.repoTitle")}>{t("demo.repo")}</a>
    </div>
  );
}
