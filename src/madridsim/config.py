"""Paths, source URLs and polling settings. Override via environment or .env."""

import os
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[2]
load_dotenv(ROOT / ".env")

DATA_DIR = Path(os.environ.get("MADRIDSIM_DATA", ROOT / "data"))
GTFS_DIR = DATA_DIR / "gtfs"
RAW_DIR = DATA_DIR / "raw"
DB_PATH = DATA_DIR / "logger.sqlite"
# The web app served at / and /static/: the React build (web/dist, made by `npm --prefix web run build`)
# when it exists, otherwise the original plain-JS frontend/. MADRIDSIM_FRONTEND=frontend forces the old one.
WEB_DIST_DIR = ROOT / "web" / "dist"
_FRONTEND = os.environ.get("MADRIDSIM_FRONTEND", "web")
FRONTEND_DIR = WEB_DIST_DIR if _FRONTEND == "web" and (WEB_DIST_DIR / "index.html").exists() else ROOT / "frontend"

# CRTM open data portal item IDs (https://data-crtm.opendata.arcgis.com, search "GTFS").
CRTM_GTFS_ITEMS = {
    "metro": "5c7f2951962540d69ffe8f640d94c246",
    "emt": "868df0e58fca47e79b942902dffd7da0",
    "cercanias": "1a25440bf66f499bae2657ec7fb40144",
    "metro_ligero": "aaed26cc0ff64b0c947ac0bc3e033196",
    "interurbanos": "885399f83408473c8d815e40c5e702b7",
    "urbanos": "357e63c2904f43aeb5d8a267a64346d8",
}
CRTM_ITEM_URL = "https://crtm.maps.arcgis.com/sharing/rest/content/items/{item}/data"

# CRTM network layers (current infrastructure; the Metro GTFS lags behind and is missing Line 3).
# mode -> (FeatureServer, {layer name: layer id})
CRTM_LAYERS = {
    "metro": ("M4_Red", {"estaciones": 0, "accesos": 1, "vestibulos": 2, "andenes": 3, "tramos": 4}),
    "metro_ligero": ("M10_Red", {"estaciones": 0, "accesos": 1, "vestibulos": 2, "andenes": 3, "tramos": 4}),
}
CRTM_LAYER_URL = "https://services5.arcgis.com/UxADft6QPcvFyDU1/arcgis/rest/services/{service}/FeatureServer/{layer}/query"
LAYERS_DIR = DATA_DIR / "layers"

# Unofficial: the endpoint behind Metro de Madrid's platform displays (whole network per call).
METRO_TELEINDICADORES_URL = "https://serviciosapp.metromadrid.es/servicios/rest/teleindicadores"
RENFE_TRIP_UPDATES_URL = "https://gtfsrt.renfe.com/trip_updates.pb"
RENFE_VEHICLE_POSITIONS_URL = "https://gtfsrt.renfe.com/vehicle_positions.pb"
EMT_BASE_URL = "https://openapi.emtmadrid.es/"

METRO_INTERVAL = int(os.environ.get("METRO_INTERVAL", 30))
RENFE_INTERVAL = int(os.environ.get("RENFE_INTERVAL", 30))
EMT_INTERVAL = int(os.environ.get("EMT_INTERVAL", 60))

EMT_EMAIL = os.environ.get("EMT_EMAIL", "")
EMT_PASSWORD = os.environ.get("EMT_PASSWORD", "")
EMT_STOPS = [s.strip() for s in os.environ.get("EMT_STOPS", "").split(",") if s.strip()]

# EMT service alerts (GTFS-RT, anonymous, not in EMT's docs: poll gently). See logger/emt_alerts.py.
EMT_ALERTS_URL = "https://openapi.emtmadrid.es/v1/bus/servicealerts/proto"
EMT_ALERTS_INTERVAL = int(os.environ.get("EMT_ALERTS_INTERVAL", 180))

# Madrid city road traffic (Informo, CC BY 4.0). See logger/traffic.py. The measuring-point feed schedules
# itself from the file's Last-Modified (~every 5 min); TRAFFIC_KEEPALIVE_S bounds how long an unchanged
# point goes without a stored row.
TRAFFIC_PM_URL = "https://informo.madrid.es/informo/tmadrid/pm.xml"
TRAFFIC_INCIDENTS_URL = "https://informo.madrid.es/informo/tmadrid/incid_aytomadrid.xml"
TRAFFIC_INCIDENTS_INTERVAL = int(os.environ.get("TRAFFIC_INCIDENTS_INTERVAL", 300))
TRAFFIC_KEEPALIVE_S = int(os.environ.get("TRAFFIC_KEEPALIVE_S", 900))
# Points within ~150 m of an EMT bus route, built by `madridsim traffic-points` (shipped with the code:
# deploy.sh does not copy data/).
TRAFFIC_POINTS_FILE = Path(__file__).resolve().parent / "logger" / "traffic_points.csv"

# BiciMAD public bikes: the operator's open GBFS 2.3 feed (no key; see logger/bicimad.py and routing/bicimad.py).
BICIMAD_GBFS_URL = os.environ.get("BICIMAD_GBFS_URL", "https://madrid.publicbikesystem.net/customer/gbfs/v2/")
BICIMAD_INTERVAL = int(os.environ.get("BICIMAD_INTERVAL", 180))  # station_status, one request per poll
BICIMAD_INFO_INTERVAL = int(os.environ.get("BICIMAD_INFO_INTERVAL", 86400))  # station_information

# Public holidays run the Sunday timetable; coverage and the router count them as Sundays. By default the
# city of Madrid's official calendar (national + Comunidad + Madrid-city days, 2013-2027; see madridsim/holidays.py,
# refresh with `madridsim refresh-holidays`). HOLIDAYS (YYYY-MM-DD, comma-separated) adds dates;
# HOLIDAYS_CALENDAR=0 drops the official calendar so only HOLIDAYS counts.
from madridsim import holidays as _holidays  # noqa: E402

HOLIDAYS = {s.strip() for s in os.environ.get("HOLIDAYS", "").split(",") if s.strip()}
if os.environ.get("HOLIDAYS_CALENDAR", "1") != "0":
    HOLIDAYS |= _holidays.holiday_dates()

USER_AGENT ="MadridMetroSim/0.1 (research logger; polite polling)"
