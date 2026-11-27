"""The server's shared state under load and failure: first builds are single-flight (requests wait for the one
running), failed rebuilds back off, the caches are bounded, the madridsim logs reach uvicorn's stream, bad
bodies are 400s, and the router model of a day is built once and written atomically."""

import logging
import threading
import time
from datetime import date
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from madridsim.api import server
from madridsim.routing import model as model_mod
from madridsim.routing.model import Model

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture
def fresh(monkeypatch):
    """No build running or failed, no calibration yet."""
    monkeypatch.setattr(server, "_refreshing", {})
    monkeypatch.setattr(server, "_refresh_failed", {})
    monkeypatch.setitem(server._dists_cache, "value", None)
    monkeypatch.setitem(server._dists_cache, "at", 0.0)


def _wait_idle(key, timeout=5.0):
    end = time.time() + timeout
    while key in server._refreshing and time.time() < end:
        time.sleep(0.01)
    assert key not in server._refreshing


def test_requests_wait_for_the_startup_calibration_instead_of_building_their_own(fresh, monkeypatch):
    builds, release = [], threading.Event()

    def slow_build():
        builds.append(1)
        release.wait(5)
        server._dists_cache["value"], server._dists_cache["at"] = "calibrated", time.time()

    monkeypatch.setattr(server, "_build_distributions", slow_build)
    server._warm_distributions()  # the startup thread: running, value still None
    got = []
    threads = [threading.Thread(target=lambda: got.append(server._distributions())) for _ in range(4)]
    for t in threads:
        t.start()
    time.sleep(0.1)
    release.set()
    for t in threads:
        t.join(5)
    assert builds == [1] and got == ["calibrated"] * 4


def test_a_failing_rebuild_backs_off_instead_of_retrying_every_request(fresh, monkeypatch):
    tries = []

    def broken():
        tries.append(time.time())
        raise RuntimeError("database is locked")

    monkeypatch.setattr(server, "_build_distributions", broken)
    with pytest.raises(RuntimeError):
        server._distributions()  # the first request builds, and fails
    assert len(tries) == 1 and server._refresh_failed["distributions"][1] == server.RETRY_FIRST_S
    for _ in range(3):  # within the backoff: no new calibration, a 503 meanwhile
        with pytest.raises(HTTPException) as exc:
            server._distributions()
        assert exc.value.status_code == 503
    assert len(tries) == 1
    # a stale value refreshing in the background: the same backoff, then the next try, then a doubled wait
    monkeypatch.setitem(server._dists_cache, "value", "old")
    server._refresh_failed["distributions"] = (time.time() - server.RETRY_FIRST_S - 1, server.RETRY_FIRST_S)
    assert server._distributions() == "old"
    _wait_idle("distributions")
    assert len(tries) == 2 and server._refresh_failed["distributions"][1] == 2 * server.RETRY_FIRST_S
    assert server._distributions() == "old"
    _wait_idle("distributions")
    assert len(tries) == 2
    # a success clears the failure
    monkeypatch.setattr(server, "_build_distributions", lambda: server._dists_cache.update(value="new", at=time.time()))
    server._refresh_failed["distributions"] = (0.0, server.RETRY_MAX_S)
    server._refresh_in_background("distributions", server._build_distributions)
    _wait_idle("distributions")
    assert server._dists_cache["value"] == "new" and "distributions" not in server._refresh_failed


def test_the_backoff_is_capped():
    assert min(server.RETRY_MAX_S, server.RETRY_FIRST_S * 2 ** 10) == 600


def test_first_regularity_build_is_single_flight(fresh, monkeypatch):
    builds, release = [], threading.Event()

    def slow_build(key):
        builds.append(key)
        release.wait(5)
        server._regularity_cache[key] = (time.time(), {"since": None, "lines": {}})

    monkeypatch.setattr(server, "_build_regularity", slow_build)
    monkeypatch.setattr(server, "_regularity_cache", {})
    got = []
    threads = [threading.Thread(target=lambda: got.append(server.regularity_grid("metro", "1"))) for _ in range(3)]
    for t in threads:
        t.start()
    time.sleep(0.1)
    release.set()
    for t in threads:
        t.join(5)
    assert builds == [("metro", 14)] and len(got) == 3


def test_madridsim_logs_get_a_handler_once(monkeypatch, capsys):
    pkg = logging.getLogger("madridsim")
    monkeypatch.setattr(logging.getLogger(), "handlers", [])  # as under uvicorn: the root has none
    monkeypatch.setattr(pkg, "handlers", [])
    monkeypatch.setattr(pkg, "level", logging.NOTSET)
    server._setup_logging()
    server._setup_logging()  # a second startup (tests, reload) adds nothing
    assert len(pkg.handlers) == 1 and pkg.getEffectiveLevel() == logging.INFO
    logging.getLogger("madridsim.scorecard").info("scorecard run: %s", {"scored": 3})
    line = capsys.readouterr().err
    assert "INFO:" in line and "madridsim.scorecard: scorecard run: {'scored': 3}" in line
    monkeypatch.setattr(pkg, "handlers", [])
    monkeypatch.setattr(logging.getLogger(), "handlers", [logging.NullHandler()])
    server._setup_logging()  # logging configured elsewhere: left alone, so no line twice
    assert pkg.handlers == []


def test_cache_is_bounded_and_expires(monkeypatch):
    c = server._Cache(ttl=60, maxsize=3)
    for k in "abc":
        c.put(k, k.upper())
    assert c.get("a")[1] == "A"  # now the most recent
    c.put("d", "D")
    assert "b" not in c and all(k in c for k in "acd") and len(c) == 3
    now = time.time()
    monkeypatch.setattr(server.time, "time", lambda: now + 61)
    assert c.get("a") is None and len(c) == 2
    c.drop(lambda k: k == "c")
    assert "c" not in c
    assert server._geocode_cache.maxsize == 2000 and server._geocode_cache.ttl == 86400
    assert server._headway_cache.maxsize and server._reliability_cache.maxsize


def test_a_failed_geocode_is_not_cached(monkeypatch):
    calls = []

    def flaky(*a, **k):
        calls.append(1)
        if len(calls) == 1:
            raise server.httpx.ConnectError("down")
        return SimpleNamespace(raise_for_status=lambda: None,
                               json=lambda: [{"name": "Calle X", "display_name": "Calle X, Centro, Madrid",
                                              "lat": "40.41", "lon": "-3.70"}])

    monkeypatch.setattr(server.httpx, "get", flaky)
    monkeypatch.setattr(server, "load_network", lambda: SimpleNamespace(stations={}))
    monkeypatch.setattr(server, "_geocode_cache", server._Cache(ttl=86400, maxsize=10))
    assert server.places("calle x")["results"] == []
    assert server.places("calle x")["results"][0]["name"] == "Calle X"  # tried again, not an empty answer for a day
    assert server.places("calle x")["results"][0]["name"] == "Calle X"
    assert len(calls) == 2


def test_evaluate_with_prefs_not_an_object_is_a_400():
    c = TestClient(server.app)
    body = {"from": {"lat": 40.4168, "lon": -3.7038}, "to": {"lat": 40.453, "lon": -3.6883}, "rides": [], "prefs": "slow"}
    r = c.post("/api/evaluate", json=body)
    assert r.status_code == 400 and "prefs" in r.json()["detail"]


def test_systemd_units_treat_sigterm_as_a_clean_stop():
    setup = (ROOT / "scripts" / "server" / "setup.sh").read_text()
    assert setup.count("SuccessExitStatus=143") == 2


def test_a_days_model_is_built_once_and_written_atomically(tmp_path, monkeypatch):
    builds, release = [], threading.Event()

    def slow_build(day):
        builds.append(day)
        release.wait(5)
        return Model(day.isoformat(), "weekday", {}, [], {}, {}, [])

    monkeypatch.setattr(model_mod, "CACHE_DIR", tmp_path)
    monkeypatch.setattr(model_mod, "_sources_mtime", lambda: 0.0)
    monkeypatch.setattr(model_mod, "build_model", slow_build)
    monkeypatch.setattr(model_mod, "_models", {})
    day = date(2030, 1, 7)
    got = []
    threads = [threading.Thread(target=lambda: got.append(model_mod.get_model(day))) for _ in range(4)]
    for t in threads:
        t.start()
    time.sleep(0.1)
    release.set()
    for t in threads:
        t.join(5)
    assert len(builds) == 1 and len(got) == 4 and all(m is got[0] for m in got)
    assert [p.name for p in tmp_path.iterdir()] == [f"model_v{model_mod.MODEL_VERSION}_2030-01-07.pkl"]  # no .tmp left
    monkeypatch.setattr(model_mod, "_models", {})
    assert model_mod.get_model(day).service_date == "2030-01-07" and len(builds) == 1  # read back from the pickle
