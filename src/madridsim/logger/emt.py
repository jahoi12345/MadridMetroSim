"""EMT Madrid bus arrival estimates via the MobilityLabs API (free account required).

Login:    GET  v1/mobilitylabs/user/login/          headers: email, password -> data[0].accessToken
Arrivals: POST v2/transport/busemtmad/stops/{id}/arrives/  header: accessToken
Response codes: "80" + "token" = expired token, "80" = stop disabled, "98" = API limit reached.
"""

import asyncio
import json
import time

import httpx

from madridsim import config
from madridsim.logger import store


class EmtLimitReached(RuntimeError):
    pass


def arrival_rows(poll_id: int, polled_at: float, stop_id: str, body: dict) -> list[tuple]:
    rows = []
    for item in (body.get("data") or [{}])[0].get("Arrive", []) or []:
        coords = ((item.get("geometry") or {}).get("coordinates") or [None, None])[:2]
        lon, lat = (coords + [None, None])[:2]
        rows.append((
            poll_id, polled_at, stop_id, str(item.get("line") or ""), item.get("destination"),
            str(item.get("bus")) if item.get("bus") is not None else None,
            item.get("estimateArrive"), item.get("DistanceBus"),
            lat if isinstance(lat, (int, float)) else None, lon if isinstance(lon, (int, float)) else None,
        ))
    return rows


class EmtLogger:
    source = "emt"

    def __init__(self, conn, stops: list[str] | None = None):
        self.conn = conn
        self.stops = stops if stops is not None else config.EMT_STOPS
        self.token: str | None = None

    @property
    def interval(self) -> int:
        return config.EMT_INTERVAL

    @staticmethod
    def enabled() -> bool:
        return bool(config.EMT_EMAIL and config.EMT_PASSWORD and config.EMT_STOPS)

    async def login(self, client: httpx.AsyncClient) -> None:
        resp = await client.get(
            config.EMT_BASE_URL + "v1/mobilitylabs/user/login/",
            headers={"email": config.EMT_EMAIL, "password": config.EMT_PASSWORD},
            timeout=20,
        )
        resp.raise_for_status()
        body = resp.json()
        token = (body.get("data") or [{}])[0].get("accessToken")
        if not token:
            raise RuntimeError(f"EMT login failed: code={body.get('code')} {body.get('description')}")
        self.token = token

    async def _stop(self, client: httpx.AsyncClient, stop_id: str) -> None:
        polled_at = time.time()
        status = None
        try:
            if not self.token:
                await self.login(client)
            url = config.EMT_BASE_URL + f"v2/transport/busemtmad/stops/{stop_id}/arrives/"
            payload = {"stopId": stop_id, "Text_EstimationsRequired_YN": "Y"}
            resp = await client.post(url, headers={"accessToken": self.token}, json=payload, timeout=20)
            status = resp.status_code
            resp.raise_for_status()
            body = resp.json()
            code, desc = str(body.get("code")), str(body.get("description"))
            if code == "80" and "token" in desc.lower():
                self.token = None
                raise RuntimeError("EMT token expired")
            if code == "98":
                raise EmtLimitReached(desc)
            raw_path = store.append_raw_line(
                self.source, polled_at, json.dumps({"polled_at": polled_at, "stop_id": stop_id, "body": body}).encode()
            )
        except Exception as exc:  # noqa: BLE001
            store.record_poll(self.conn, self.source, polled_at, False, status, error=f"stop {stop_id}: {exc!r}"[:500])
            self.conn.commit()
            raise
        rows = arrival_rows(0, polled_at, stop_id, body)
        latency = int((time.time() - polled_at) * 1000)
        poll_id = store.record_poll(self.conn, self.source, polled_at, True, status, len(rows), latency, raw_path=raw_path)
        self.conn.executemany(
            "INSERT INTO emt_arrivals (poll_id, polled_at, stop_id, line, destination, bus_id, estimate_s, distance_m,"
            " lat, lon) VALUES (?,?,?,?,?,?,?,?,?,?)", [(poll_id, *r[1:]) for r in rows])
        self.conn.commit()

    async def poll(self, client: httpx.AsyncClient) -> None:
        # Spread stop requests across the interval rather than bursting.
        gap = self.interval / max(len(self.stops), 1)
        errors = []
        for stop_id in self.stops:
            try:
                await self._stop(client, stop_id)
            except EmtLimitReached:
                raise
            except Exception as exc:  # noqa: BLE001 - one bad stop shouldn't stop the round
                errors.append(exc)
            await asyncio.sleep(gap * 0.9)
        if errors and len(errors) == len(self.stops):
            raise errors[0]
