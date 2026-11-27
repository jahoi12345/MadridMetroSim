"""Run the loggers: one asyncio task per source, each on its own interval, with backoff on errors."""

import asyncio
import logging
import time

import httpx

from madridsim import config
from madridsim.logger import store
from madridsim.logger.emt import EmtLimitReached, EmtLogger
from madridsim.logger.metro import MetroLogger
from madridsim.logger.renfe import renfe_loggers

log = logging.getLogger("madridsim.logger")

MAX_BACKOFF = 600


async def _loop(source, client: httpx.AsyncClient, once: bool) -> None:
    failures = 0
    while True:
        started = time.monotonic()
        try:
            await source.poll(client)
            if failures:
                log.info("%s recovered after %d failures", source.source, failures)
            failures = 0
        except EmtLimitReached as exc:
            log.warning("EMT API limit reached (%s); pausing 15 min", exc)
            failures = 0
            if once:
                return
            await asyncio.sleep(900)
            continue
        except Exception as exc:  # noqa: BLE001
            failures += 1
            log.warning("%s poll failed (%d in a row): %r", source.source, failures, exc)
        if once:
            return
        delay = source.interval if not failures else min(source.interval * 2 ** failures, MAX_BACKOFF)
        await asyncio.sleep(max(0.0, delay - (time.monotonic() - started)))


async def run(sources: list[str], once: bool = False) -> None:
    conn = store.connect()
    loggers = []
    if "metro" in sources:
        loggers.append(MetroLogger(conn))
    if "renfe" in sources:
        loggers += renfe_loggers(conn)
    if "emt" in sources:
        if EmtLogger.enabled():
            loggers.append(EmtLogger(conn))
        else:
            log.info("EMT logger disabled: set EMT_EMAIL, EMT_PASSWORD and EMT_STOPS in .env")
    if "emt_alerts" in sources:
        from madridsim.logger.emt_alerts import EmtAlertsLogger
        loggers.append(EmtAlertsLogger(conn))
    if "traffic" in sources:
        from madridsim.logger.traffic import TrafficIncidentsLogger, TrafficPointsLogger
        loggers += [TrafficPointsLogger(conn), TrafficIncidentsLogger(conn)]
    if "weather" in sources:
        from madridsim.logger.weather import WeatherLogger
        loggers.append(WeatherLogger(conn))
    if "events" in sources:
        from madridsim.logger.events import EventsLogger
        loggers.append(EventsLogger(conn))
    if "bicimad" in sources:
        from madridsim.logger.bicimad import BicimadLogger
        loggers.append(BicimadLogger(conn))
    log.info("logging %s to %s", ", ".join(l.source for l in loggers), config.DB_PATH)
    async with httpx.AsyncClient(headers={"User-Agent": config.USER_AGENT}) as client:
        await asyncio.gather(*(_loop(l, client, once) for l in loggers))
    conn.close()
