"""Download CRTM GTFS feeds into data/gtfs/<mode>/."""

import io
import json
import time
import zipfile

import httpx

from madridsim import config


def download_feed(mode: str, client: httpx.Client) -> dict:
    url = config.CRTM_ITEM_URL.format(item=config.CRTM_GTFS_ITEMS[mode])
    resp = client.get(url, follow_redirects=True, timeout=300)
    resp.raise_for_status()
    target = config.GTFS_DIR / mode
    target.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(io.BytesIO(resp.content)) as zf:
        for member in zf.namelist():
            # Feeds are flat; refuse anything that would escape the target directory.
            name = member.rsplit("/", 1)[-1]
            if not name.endswith(".txt"):
                continue
            (target / name).write_bytes(zf.read(member))
    meta = {"mode": mode, "url": url, "downloaded_at": time.time(), "bytes": len(resp.content)}
    (target / "_download.json").write_text(json.dumps(meta, indent=2))
    return meta


def download_layer(service: str, layer: int, client: httpx.Client, page: int = 1000) -> dict:
    """Fetch a whole ArcGIS FeatureServer layer as GeoJSON (WGS84), following pagination."""
    url = config.CRTM_LAYER_URL.format(service=service, layer=layer)
    features, offset = [], 0
    while True:
        params = {"where": "1=1", "outFields": "*", "outSR": 4326, "f": "geojson",
                  "resultOffset": offset, "resultRecordCount": page}
        resp = client.get(url, params=params, timeout=120)
        resp.raise_for_status()
        body = resp.json()
        batch = body.get("features", [])
        features += batch
        exceeded = body.get("exceededTransferLimit") or (body.get("properties") or {}).get("exceededTransferLimit")
        if not exceeded or not batch:
            break
        offset += len(batch)
    return {"type": "FeatureCollection", "features": features}


def download_layers(client: httpx.Client) -> None:
    config.LAYERS_DIR.mkdir(parents=True, exist_ok=True)
    for mode, (service, layers) in config.CRTM_LAYERS.items():
        for name, layer_id in layers.items():
            fc = download_layer(service, layer_id, client)
            (config.LAYERS_DIR / f"{mode}_{name}.geojson").write_text(json.dumps(fc))
            print(f"{mode}_{name:12s} {len(fc['features']):5d} features")


def download_all(modes: list[str] | None = None) -> None:
    modes = modes or list(config.CRTM_GTFS_ITEMS)
    with httpx.Client(headers={"User-Agent": config.USER_AGENT}) as client:
        for mode in modes:
            meta = download_feed(mode, client)
            print(f"{mode:14s} {meta['bytes'] / 1e6:7.1f} MB -> {config.GTFS_DIR / mode}")
        download_layers(client)
    from madridsim.routing import walk

    if not walk.NPZ.exists():
        print("walking network (OpenStreetMap, Madrid): downloading, ~3 min ...")
        walk.download()
        print(f"walking network -> {walk.NPZ}")
