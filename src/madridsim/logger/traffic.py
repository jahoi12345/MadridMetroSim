"""Madrid city road traffic (Ayuntamiento de Madrid / Informo, open data CC BY 4.0, no key).

Two feeds, polled by two loggers:

* traffic_pm - https://informo.madrid.es/informo/tmadrid/pm.xml, ~2.2 MB (~250 kB gzipped on the wire),
  rewritten every ~5 min. <fecha_hora> is the measurement time in Madrid local time ("27/10/2026 1:25:02");
  the file appears ~5 min later (Last-Modified). 4,904 <pm> measuring points: idelem, descripcion,
  intensidad (veh/h), ocupacion (%), carga (0-100), nivelServicio (0-3), error (N/S, sometimes empty),
  st_x/st_y (UTM zone 30N, ETRS89, decimal COMMA), plus velocidad (km/h, M-30 points only),
  accesoAsociado, intensidadSat, subarea. -1 means "no value" and is stored as NULL.

  The raw XML is NOT archived (it would be ~630 MB/day). Only points within ~150 m of an EMT bus route are
  kept: the list is precomputed into logger/traffic_points.csv by `madridsim traffic-points` (EMT GTFS shapes,
  build_point_set). A point's row is written only when its values change, and at least every
  TRAFFIC_KEEPALIVE_S (15 min), so its value at time t is its latest row at or before t, provided
  traffic_snapshots has every ~5-min snapshot in between (a missing snapshot = a logging gap, not "no change").
  The poller fetches with If-None-Match / If-Modified-Since and schedules the next fetch from Last-Modified,
  so it reads each snapshot once, ~20 s after it is published, and skips a file whose fecha_hora is unchanged.

* traffic_incidents - https://informo.madrid.es/informo/tmadrid/incid_aytomadrid.xml, ~110 kB, ~113
  <Incidencia> (works, closures, accidents): stored deduplicated like the EMT alerts (logger/seen.py), the raw
  XML archived only when it changes.

Point locations are also published monthly (CKAN 202468-0-intensidad-trafico, pmed_ubicacion_MM-YYYY.csv,
latin-1, ';'-separated: tipo_elem, distrito, id, cod_cent, nombre, utm_x, utm_y, longitud, latitud); only
tipo_elem/distrito are taken from it, coordinates come from pm.xml (utm_to_latlon). History: see
`history_resources` (not downloaded).
"""

from __future__ import annotations

import csv
import email.utils
import logging
import math
import re
import time
import xml.etree.ElementTree as ET
from collections import defaultdict
from datetime import datetime
from pathlib import Path

import httpx

from madridsim import config
from madridsim.logger import store
from madridsim.logger.seen import content_hash, snapshot_poll, upsert_seen

try:
    from zoneinfo import ZoneInfo
    _MADRID = ZoneInfo("Europe/Madrid")
except Exception:  # noqa: BLE001  (Python < 3.9 / no tz database: fall back to the host's local time)
    _MADRID = None

log = logging.getLogger("madridsim.logger")

PM_SOURCE, INCIDENTS_SOURCE = "traffic_pm", "traffic_incidents"
PM_MAX_BYTES = 20_000_000
INCIDENTS_MAX_BYTES = 5_000_000
PM_PERIOD_S = 300  # the feed's own cadence
PM_LAG_S = 20  # fetch this long after the expected publication
PM_RETRY_S = 60  # file not updated yet: look again this soon
CKAN_PACKAGE_URL = "https://datos.madrid.es/api/3/action/package_show?id={id}"
LOCATIONS_PACKAGE = "202468-0-intensidad-trafico"
HISTORY_PACKAGE = "208627-0-transporte-ptomedida-historico"

# -- coordinates ---------------------------------------------------------------------------------------------

_A, _F = 6378137.0, 1 / 298.257222101  # GRS80 (ETRS89); WGS84 differs by < 0.1 mm here
_K0, _E0 = 0.9996, 500000.0
_N = _F / (2 - _F)
_AA = _A / (1 + _N) * (1 + _N ** 2 / 4 + _N ** 4 / 64)
_BETA = (_N / 2 - 2 * _N ** 2 / 3 + 37 * _N ** 3 / 96, _N ** 2 / 48 + _N ** 3 / 15, 17 * _N ** 3 / 480)
_DELTA = (2 * _N - 2 * _N ** 2 / 3 - 2 * _N ** 3, 7 * _N ** 2 / 3 - 8 * _N ** 3 / 5, 56 * _N ** 3 / 15)


def decimal(text: str | None) -> float | None:
    """'436004,103195086' or '436004.10' -> float; None for empty or junk."""
    text = (text or "").strip().replace(",", ".")
    try:
        return float(text)
    except ValueError:
        return None


def utm_to_latlon(x: float, y: float, zone: int = 30) -> tuple[float, float]:
    """UTM (northern hemisphere) easting/northing in metres -> (lat, lon) degrees (Krüger series, ~mm)."""
    xi = y / (_K0 * _AA)
    eta = (x - _E0) / (_K0 * _AA)
    xi_p, eta_p = xi, eta
    for j, b in enumerate(_BETA, 1):
        xi_p -= b * math.sin(2 * j * xi) * math.cosh(2 * j * eta)
        eta_p -= b * math.cos(2 * j * xi) * math.sinh(2 * j * eta)
    chi = math.asin(math.sin(xi_p) / math.cosh(eta_p))
    lat = chi + sum(d * math.sin(2 * j * chi) for j, d in enumerate(_DELTA, 1))
    lon = math.radians(zone * 6 - 183) + math.atan2(math.sinh(eta_p), math.cos(xi_p))
    return math.degrees(lat), math.degrees(lon)


# -- time ----------------------------------------------------------------------------------------------------

def local_epoch(dt: datetime, fold: int = 0) -> int:
    """A naive Madrid local datetime -> epoch seconds. fold=1 picks the second 02:xx of the October change."""
    if _MADRID is None:
        return int(time.mktime(dt.timetuple()))
    return int(dt.replace(tzinfo=_MADRID, fold=fold).timestamp())


def parse_fecha_hora(text: str, fold: int = 0) -> int:
    """'27/10/2026 1:25:02' (Madrid local) -> epoch s."""
    return local_epoch(datetime.strptime(text.strip(), "%d/%m/%Y %H:%M:%S"), fold)


def parse_iso_local(text: str | None) -> int | None:
    """'2026-03-14T01:09:12.0000000' (Madrid local, 7-digit fraction) -> epoch s; None if empty/bad."""
    m = re.match(r"\s*(\d{4}-\d{2}-\d{2})[T ](\d{2}:\d{2}:\d{2})", text or "")
    if not m:
        return None
    return local_epoch(datetime.strptime(f"{m.group(1)} {m.group(2)}", "%Y-%m-%d %H:%M:%S"))


# -- pm.xml --------------------------------------------------------------------------------------------------

def _int(text: str | None) -> int | None:
    """Integer reading; negative ('-1' = no value) and junk -> None."""
    text = (text or "").strip()
    if not text.lstrip("-").isdigit():
        return None
    v = int(text)
    return v if v >= 0 else None


def parse_pm(payload: bytes) -> tuple[str, list]:
    """(fecha_hora text, [point dict]) with id, descripcion, x, y (UTM floats or None), intensidad, ocupacion,
    carga, nivel, velocidad (int or None), error (0 = N, 1 = S, None = empty)."""
    if len(payload) > PM_MAX_BYTES:
        raise ValueError("pm.xml too large")
    root = ET.fromstring(payload)
    if root.tag != "pms":
        raise ValueError(f"unexpected root element {root.tag!r}")
    fecha = (root.findtext("fecha_hora") or "").strip()
    if not fecha:
        raise ValueError("pm.xml without fecha_hora")
    points = []
    for pm in root.iter("pm"):
        pid = (pm.findtext("idelem") or "").strip()
        if not pid.isdigit():
            continue
        points.append({
            "id": int(pid),
            "descripcion": (pm.findtext("descripcion") or "").strip() or None,
            "x": decimal(pm.findtext("st_x")), "y": decimal(pm.findtext("st_y")),
            "intensidad": _int(pm.findtext("intensidad")), "ocupacion": _int(pm.findtext("ocupacion")),
            "carga": _int(pm.findtext("carga")), "nivel": _int(pm.findtext("nivelServicio")),
            "velocidad": _int(pm.findtext("velocidad")),
            "error": {"N": 0, "S": 1}.get((pm.findtext("error") or "").strip().upper()),
        })
    return fecha, points


_VALUES = ("intensidad", "ocupacion", "carga", "nivel", "velocidad", "error")


def reading(p: dict) -> tuple | None:
    """The stored values of one point, or None when it carries no data at all (blank error flag and every value
    -1). error=S points are kept, marked error=1; ~26 points with a blank flag and description are kept with
    error NULL (they read 0, so they cost only keepalive rows)."""
    vals = tuple(p[k] for k in _VALUES)
    if p["error"] is None and all(v is None for v in vals[:-1]):
        return None
    return vals


# -- the point set near bus routes ---------------------------------------------------------------------------

_LAT0 = 40.42
_KX, _KY = 111_320 * math.cos(math.radians(_LAT0)), 110_540


def _xy(lat: float, lon: float) -> tuple[float, float]:
    return lon * _KX, lat * _KY


def _seg_dist(px, py, ax, ay, bx, by) -> float:
    dx, dy = bx - ax, by - ay
    seg2 = dx * dx + dy * dy
    t = 0.0 if seg2 == 0 else max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / seg2))
    return math.hypot(px - (ax + t * dx), py - (ay + t * dy))


def bus_shapes(gtfs_dir: Path | None = None) -> dict:
    """EMT GTFS: line short name -> [[(lat, lon), ...] per shape]."""
    d = (gtfs_dir or config.GTFS_DIR) / "emt"

    def rows(name):
        with open(d / name, encoding="utf-8-sig", newline="") as f:
            yield from csv.DictReader(f)

    short = {r["route_id"]: r["route_short_name"] for r in rows("routes.txt")}
    line_of = {}
    for t in rows("trips.txt"):
        if t.get("shape_id") and t["route_id"] in short:
            line_of[t["shape_id"]] = short[t["route_id"]]
    pts = defaultdict(list)
    for r in rows("shapes.txt"):
        if r["shape_id"] in line_of:
            pts[r["shape_id"]].append((int(r["shape_pt_sequence"]), float(r["shape_pt_lat"]), float(r["shape_pt_lon"])))
    out = defaultdict(list)
    for sid, p in pts.items():
        out[line_of[sid]].append([(lat, lon) for _, lat, lon in sorted(p)])
    return dict(out)


def build_point_set(points: list, shapes: dict, buffer_m: float = 150.0, locations: dict | None = None) -> list:
    """Measuring points (parse_pm output) within buffer_m of any bus shape -> [{id, lat, lon, dist_m, lines,
    tipo, distrito, descripcion}] sorted by id; `lines` is ';'-joined line names within the buffer."""
    cell = buffer_m
    grid = defaultdict(list)
    for line, polylines in shapes.items():
        for pl in polylines:
            xy = [_xy(lat, lon) for lat, lon in pl]
            for (ax, ay), (bx, by) in zip(xy, xy[1:]):
                for cx in range(int(min(ax, bx) // cell), int(max(ax, bx) // cell) + 1):
                    for cy in range(int(min(ay, by) // cell), int(max(ay, by) // cell) + 1):
                        grid[(cx, cy)].append((ax, ay, bx, by, line))
    locations = locations or {}
    out = []
    for p in points:
        if p["x"] is None or p["y"] is None:
            continue
        lat, lon = utm_to_latlon(p["x"], p["y"])
        px, py = _xy(lat, lon)
        best, near = math.inf, set()
        gx, gy = int(px // cell), int(py // cell)
        for cx in (gx - 1, gx, gx + 1):
            for cy in (gy - 1, gy, gy + 1):
                for ax, ay, bx, by, line in grid.get((cx, cy), ()):
                    d = _seg_dist(px, py, ax, ay, bx, by)
                    if d <= buffer_m:
                        near.add(line)
                        best = min(best, d)
        if near:
            loc = locations.get(p["id"], {})
            out.append({"id": p["id"], "lat": round(lat, 6), "lon": round(lon, 6), "dist_m": round(best, 1),
                        "lines": ";".join(sorted(near, key=lambda s: (not s.isdigit(), s.zfill(5)))),
                        "tipo": loc.get("tipo"), "distrito": loc.get("distrito"), "descripcion": p["descripcion"]})
    return sorted(out, key=lambda r: r["id"])


def read_locations(path: Path) -> dict:
    """pmed_ubicacion_MM-YYYY.csv -> {id: {"tipo", "distrito"}}."""
    raw = Path(path).read_bytes()
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = raw.decode("latin-1")
    out = {}
    for r in csv.DictReader(text.splitlines(), delimiter=";"):
        rid = (r.get("id") or "").strip()
        if rid.isdigit():
            d = (r.get("distrito") or "").strip()
            out[int(rid)] = {"tipo": (r.get("tipo_elem") or "").strip() or None, "distrito": int(d) if d.isdigit() else None}
    return out


POINT_COLUMNS = ("id", "lat", "lon", "dist_m", "lines", "tipo", "distrito", "descripcion")


def write_points(points: list, path: Path | None = None) -> Path:
    path = Path(path or config.TRAFFIC_POINTS_FILE)
    with open(path, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, POINT_COLUMNS)
        w.writeheader()
        w.writerows(points)
    return path


def load_points(path: Path | None = None) -> dict:
    """{id: {lat, lon, dist_m, lines, tipo, distrito, descripcion}} from traffic_points.csv ({} if missing)."""
    path = Path(path or config.TRAFFIC_POINTS_FILE)
    if not path.exists():
        return {}
    out = {}
    with open(path, encoding="utf-8", newline="") as f:
        for r in csv.DictReader(f):
            out[int(r["id"])] = {"lat": float(r["lat"]), "lon": float(r["lon"]), "dist_m": float(r["dist_m"]),
                                 "lines": r["lines"], "tipo": r["tipo"] or None,
                                 "distrito": int(r["distrito"]) if r["distrito"] else None,
                                 "descripcion": r["descripcion"] or None}
    return out


# -- loggers -------------------------------------------------------------------------------------------------

class TrafficPointsLogger:
    """pm.xml -> traffic_readings (change-only + 15-min keepalive) and traffic_snapshots, for the kept points."""

    source = PM_SOURCE

    def __init__(self, conn, points: dict | None = None):
        self.conn = conn
        self.points = load_points() if points is None else points
        if not self.points:
            log.warning("traffic: no measuring points in %s; run `madridsim traffic-points`", config.TRAFFIC_POINTS_FILE)
        self.etag = self.last_modified = None
        self.fecha = None
        self.feed_ts = None
        self.last = {}  # point id -> (ts written, values)
        self.next_in = PM_RETRY_S
        conn.executemany(
            "INSERT OR REPLACE INTO traffic_points (id, lat, lon, dist_m, lines, tipo, distrito, descripcion)"
            " VALUES (?,?,?,?,?,?,?,?)",
            [(pid,) + tuple(p[c] for c in POINT_COLUMNS[1:]) for pid, p in self.points.items()])
        conn.commit()

    @property
    def interval(self) -> int:
        return self.next_in

    def _schedule(self) -> None:
        """Next fetch: PM_LAG_S after the next expected publication (the last Last-Modified + 5 min); if that
        is already past (the file is late), look again in PM_RETRY_S."""
        self.next_in = PM_RETRY_S
        if self.last_modified:
            try:
                due = email.utils.parsedate_to_datetime(self.last_modified).timestamp() + PM_PERIOD_S + PM_LAG_S
            except (TypeError, ValueError):
                return
            wait = due - time.time()
            if wait > 0:
                self.next_in = int(min(PM_PERIOD_S, max(5, wait)))

    def rows(self, ts: int, points: list) -> list:
        """Rows to write for one snapshot: kept points whose values changed or are due a keepalive."""
        out = []
        for p in points:
            if p["id"] not in self.points:
                continue
            vals = reading(p)
            if vals is None:
                continue
            prev = self.last.get(p["id"])
            if prev is not None and prev[1] == vals and ts - prev[0] < config.TRAFFIC_KEEPALIVE_S:
                continue
            self.last[p["id"]] = (ts, vals)
            out.append((p["id"], ts) + vals)
        return out

    async def poll(self, client: httpx.AsyncClient) -> None:
        polled_at = time.time()
        status = None
        headers = {}
        if self.etag:
            headers["If-None-Match"] = self.etag
        if self.last_modified:
            headers["If-Modified-Since"] = self.last_modified
        try:
            resp = await client.get(config.TRAFFIC_PM_URL, headers=headers, timeout=60)
            status = resp.status_code
            if status == 304:
                store.record_poll(self.conn, self.source, polled_at, True, status, 0, int((time.time() - polled_at) * 1000))
                self.conn.commit()
                self._schedule()
                return
            resp.raise_for_status()
            fecha, points = parse_pm(resp.content)
            ts = None
            if fecha != self.fecha:
                ts = parse_fecha_hora(fecha)
                if self.feed_ts is not None and ts <= self.feed_ts:  # the repeated hour when clocks go back
                    ts = max(parse_fecha_hora(fecha, fold=1), self.feed_ts + 1)
        except Exception as exc:  # noqa: BLE001
            store.record_poll(self.conn, self.source, polled_at, False, status, error=repr(exc)[:500])
            self.conn.commit()
            self.next_in = PM_RETRY_S
            raise
        latency = int((time.time() - polled_at) * 1000)
        self.etag, self.last_modified = resp.headers.get("etag"), resp.headers.get("last-modified")
        if ts is None:  # same snapshot as last time (published late, or no conditional-GET support)
            store.record_poll(self.conn, self.source, polled_at, True, status, 0, latency)
            self.conn.commit()
            self._schedule()
            return
        rows = self.rows(ts, points)
        self.conn.executemany("INSERT OR IGNORE INTO traffic_readings VALUES (?,?,?,?,?,?,?,?)", rows)
        self.conn.execute("INSERT OR REPLACE INTO traffic_snapshots (ts, polled_at, n_points, n_kept, n_rows)"
                          " VALUES (?,?,?,?,?)",
                          (ts, polled_at, len(points), sum(1 for p in points if p["id"] in self.points), len(rows)))
        store.record_poll(self.conn, self.source, polled_at, True, status, len(rows), latency)
        self.conn.commit()
        self.fecha, self.feed_ts = fecha, ts
        self._schedule()


def parse_incidents(payload: bytes) -> dict:
    """{id_incidencia: traffic_incidents columns} from incid_aytomadrid.xml."""
    if len(payload) > INCIDENTS_MAX_BYTES:
        raise ValueError("incidents response too large")
    root = ET.fromstring(payload)
    if root.tag != "Incidencias":
        raise ValueError(f"unexpected root element {root.tag!r}")

    def flag(el, tag):
        return {"S": 1, "N": 0}.get((el.findtext(tag) or "").strip().upper())

    def num(el, tag):
        t = (el.findtext(tag) or "").strip()
        return int(t) if t.lstrip("-").isdigit() else None

    out = {}
    for el in root.iter("Incidencia"):
        iid = (el.findtext("id_incidencia") or "").strip()
        if not iid:
            continue
        txt = lambda tag: (el.findtext(tag) or "").strip() or None  # noqa: E731
        lat, lon = decimal(el.findtext("latitud")), decimal(el.findtext("longitud"))
        if (lat is None or lon is None) and decimal(el.findtext("utm_x")) and decimal(el.findtext("utm_y")):
            lat, lon = utm_to_latlon(decimal(el.findtext("utm_x")), decimal(el.findtext("utm_y")))
        out[iid] = {
            "codigo": txt("codigo"), "cod_tipo": txt("cod_tipo_incidencia"), "nom_tipo": txt("nom_tipo_incidencia"),
            "starts_at": parse_iso_local(el.findtext("fh_inicio")), "ends_at": parse_iso_local(el.findtext("fh_final")),
            "prevista": flag(el, "incid_prevista"), "planificada": flag(el, "incid_planificada"),
            "estado": num(el, "incid_estado"), "tipoincid": num(el, "tipoincid"),
            "descripcion": txt("descripcion"), "lat": lat, "lon": lon,
            "es_obras": flag(el, "es_obras"), "es_accidente": flag(el, "es_accidente"),
            "es_contaminacion": flag(el, "es_contaminacion"),
        }
    return out


class TrafficIncidentsLogger:
    """incid_aytomadrid.xml -> traffic_incidents (deduplicated, first_seen/last_seen)."""

    source = INCIDENTS_SOURCE

    def __init__(self, conn):
        self.conn = conn
        self._last_digest = None

    @property
    def interval(self) -> int:
        return config.TRAFFIC_INCIDENTS_INTERVAL

    async def poll(self, client: httpx.AsyncClient) -> None:
        polled_at = time.time()
        status = None
        try:
            resp = await client.get(config.TRAFFIC_INCIDENTS_URL, timeout=30)
            status = resp.status_code
            resp.raise_for_status()
            incidents = parse_incidents(resp.content)
        except Exception as exc:  # noqa: BLE001
            store.record_poll(self.conn, self.source, polled_at, False, status, error=repr(exc)[:500])
            self.conn.commit()
            raise
        latency = int((time.time() - polled_at) * 1000)
        digest = content_hash(incidents)
        raw_path = None
        if digest != self._last_digest:
            raw_path = store.archive_raw(self.source, polled_at, resp.content, "xml")
            self._last_digest = digest
        upsert_seen(self.conn, "traffic_incidents", "id", incidents, polled_at)
        store.record_poll(self.conn, self.source, polled_at, True, status, len(incidents), latency, raw_path=raw_path)
        self.conn.commit()


def active_traffic_incidents(conn, ts: float | None = None, max_age_s: float = 1800) -> list:
    """Incidents listed in the feed snapshot describing `ts` (see logger/seen.py), as dicts of the
    traffic_incidents columns. Not filtered by start/end: the feed lists many works whose fh_final is in the
    past (or equals fh_inicio) yet are still announced, so being listed is the better signal."""
    snap = snapshot_poll(conn, INCIDENTS_SOURCE, ts, max_age_s)
    if snap is None:
        return []
    cur = conn.execute("SELECT * FROM traffic_incidents WHERE first_seen<=? AND last_seen>=? ORDER BY id", (snap, snap))
    names = [d[0] for d in cur.description]
    return [dict(zip(names, r)) for r in cur.fetchall()]


def history_resources(client: httpx.Client | None = None) -> list:
    """Monthly history ZIPs of every measuring point at 15-min resolution, from Madrid's open data portal
    (CKAN package 208627-0-transporte-ptomedida-historico, CC BY, since 2013, ~80-100 MB per month, e.g.
    .../download/09-2026.zip; the month before is added each month). Returns [{"name", "url", "size"}] from the
    package metadata only; nothing is downloaded. A later backfill would fetch one month, read its CSV
    (id, fecha, tipo_elem, intensidad, ocupacion, carga, vmed, error, periodo_integracion: check the
    package's own structure document first) and keep the ids in traffic_points.csv."""
    own = client is None
    client = client or httpx.Client(headers={"User-Agent": config.USER_AGENT}, timeout=30)
    try:
        resp = client.get(CKAN_PACKAGE_URL.format(id=HISTORY_PACKAGE))
        resp.raise_for_status()
        res = resp.json()["result"]["resources"]
    finally:
        if own:
            client.close()
    return [{"name": r.get("name"), "url": r.get("url"), "size": r.get("size")} for r in res
            if (r.get("format") or "").upper() == "ZIP"]
