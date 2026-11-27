"""Travel preferences for one request: walking speed, fewer changes, less walking, modes to avoid, step-free.

They change three things, and nothing shared: the planner works on a view of the day's model (`view`), the
Monte Carlo on a per-request copy of the Distributions (`Prefs.dists`), and the ranking through each option's
`pref_penalty_min` (`penalize`; alerts.rank_key adds it to the alert penalty). The defaults are today's
behaviour exactly: `view` returns the model itself and `dists` the Distributions given.

- walk_speed (m/s, default the model's 1.30): every walk and every in-station time (street to platform, line
  changes, street transfers) is scaled by 1.30 / speed, and the simulation's walking speeds are centred on it.
  In-station times include lift waits, which don't depend on your pace; scaling them too is an approximation.
- fewer_changes: each change ranks as if CHANGE_PENALTY_MIN slower (RAPTOR already returns the fastest journey
  for each number of vehicles, so the options with fewer changes are among the candidates).
- less_walking: each minute walked ranks as if WALK_PENALTY_PER_MIN minutes more, and a second search starts and
  ends only at stops within LESS_WALK_ACCESS_M, so options with a short walk and a bus are found.
- avoid: modes ("emt", "cercanias") not to ride: the view drops their routes from routes_by_stop.
- step_free: only entrances, line changes and stops reachable without stairs or escalators (see `access_info`,
  `change_info`). Each walk and change of the plan says how it is step-free and on what evidence; steps not
  verified rank as if UNVERIFIED_PENALTY_MIN slower. No lift outage feed exists, so a lift out of service isn't
  known; the plan's note (STEP_FREE_NOTE) says where the step-free data comes from.
- bicimad: also offer BiciMAD bike legs (routing/bicimad.py: bike only, bike to the train, train then bike). Off by
  default; not with step_free. It changes neither the view nor the Distributions.
"""

import csv
import math
from dataclasses import dataclass, field, replace
from functools import lru_cache

from madridsim import config
from madridsim import i18n
from madridsim.i18n import tr
from madridsim.routing import transfers
from madridsim.routing.model import Model, TransferWalk

DEFAULT_SPEED = transfers.WALK_SPEED_MS  # 1.30 m/s, the model's (montecarlo.Distributions.walk_speed_mean)
SPEEDS = {"slow": 1.0, "normal": DEFAULT_SPEED, "fast": 1.6}  # the UI's presets
MIN_SPEED, MAX_SPEED = 0.5, 2.2
MODES = ("emt", "cercanias", "metro_ligero", "metro")
CHANGE_PENALTY_MIN = 5.0
WALK_PENALTY_PER_MIN = 1.0
LESS_WALK_ACCESS_M = 500
UNVERIFIED_PENALTY_MIN = 10.0
PARTIAL_PENALTY_MIN = 5.0

STEP_FREE_NOTE = ("Step-free: entrances, lifts and line changes come from the station walking models (lift and "
                  "level routes) where a station has one, else from CRTM's accessible-entrance flags and Renfe's "
                  "accessible-station flags; EMT buses are low-floor. Street kerbs and slopes aren't modelled")


@dataclass(frozen=True)
class Prefs:
    walk_speed: float = DEFAULT_SPEED
    fewer_changes: bool = False
    less_walking: bool = False
    avoid: frozenset = field(default_factory=frozenset)
    step_free: bool = False
    bicimad: bool = False

    def __post_init__(self):
        object.__setattr__(self, "walk_speed", min(MAX_SPEED, max(MIN_SPEED, float(self.walk_speed))))
        object.__setattr__(self, "avoid", frozenset(m for m in self.avoid if m in MODES))

    @classmethod
    def from_params(cls, walk_speed: float | str | None = None, fewer_changes: bool = False, less_walking: bool = False,
                    avoid: str | list | None = None, step_free: bool = False, bicimad: bool = False) -> "Prefs":
        """From the API's query parameters: walk_speed in m/s or a preset name (slow / normal / fast), avoid a
        comma-separated list of modes ("bus" is EMT)."""
        if isinstance(walk_speed, str):
            walk_speed = walk_speed.strip().lower()
            walk_speed = (SPEEDS.get(walk_speed) or float(walk_speed)) if walk_speed else None
        modes = avoid.split(",") if isinstance(avoid, str) else (avoid or [])
        modes = {"emt" if m.strip().lower() in ("bus", "emt") else m.strip().lower() for m in modes if m.strip()}
        return cls(walk_speed or DEFAULT_SPEED, bool(fewer_changes), bool(less_walking), frozenset(modes), bool(step_free),
                   bool(bicimad))

    @property
    def walk_factor(self) -> float:
        """Walking and in-station times are multiplied by this (1 at the model's speed)."""
        return DEFAULT_SPEED / self.walk_speed

    def is_default(self) -> bool:
        return self == Prefs()

    def public(self) -> dict:
        """For the plan's response (and the scorecard's request record)."""
        return {"walk_speed": round(self.walk_speed, 2), "fewer_changes": self.fewer_changes,
                "less_walking": self.less_walking, "avoid": sorted(self.avoid), "step_free": self.step_free,
                "bicimad": self.bicimad}

    def dists(self, d):
        """The Monte Carlo parameters for this request: walking speeds centred on walk_speed, spread in
        proportion. A copy; `d` (shared) is not changed. At the default speed, `d` itself."""
        if math.isclose(self.walk_speed, d.walk_speed_mean):
            return d
        k = self.walk_speed / d.walk_speed_mean
        return replace(d, walk_speed_mean=self.walk_speed, walk_speed_sd=d.walk_speed_sd * k)


# ---------- step-free evidence ----------

@lru_cache(maxsize=1)
def _renfe_accessible() -> dict[str, str]:
    """Cercanías stop id (the model's "C:<id>") -> GTFS wheelchair_boarding ("1" accessible, "2" not)."""
    path = config.GTFS_DIR / "cercanias" / "stops.txt"
    try:
        with open(path, encoding="utf-8-sig", newline="") as f:
            return {f"C:{r['stop_id']}": (r.get("wheelchair_boarding") or "").strip() for r in csv.DictReader(f)}
    except OSError:
        return {}


HOW_TEXT = {"lift": "lift", "level": "level access", "ramp": "ramp"}
HOW_TEXT_ES = {"lift": "ascensor", "level": "acceso a nivel", "ramp": "rampa"}
LEVELS = ("model", "official", "partial", "unverified")  # how sure: station model, an operator's flag, ...


def _info(seconds, level, text, **extra) -> dict:
    return {"seconds": seconds, "level": level, "text": text, **extra}


def access_info(stop, access: tuple[float, float, str]) -> dict | None:
    """How access point `access` (a Stop.access entry) of a stop is step-free between the street and the
    platform: {seconds, level, text, how, source}, or None (not step-free, or nothing says it is)."""
    label = access[2]
    if stop.mode == "emt":
        return _info(0, "official", tr("Bus stop: EMT buses are low-floor", "Parada de autobús: los autobuses EMT son de piso bajo"),
                     how="level", source="emt")
    if label == transfers.STOP_LABEL:  # the stop's own point
        if stop.mode == "cercanias":
            if _renfe_accessible().get(stop.id) == "1":
                return _info(transfers.ENTRY_S["cercanias"], "official",
                             tr(f"Renfe marks {stop.name} accessible", f"Renfe marca {stop.name} como accesible"),
                             how="level", source="renfe")
            return None
        if stop.mode == "metro_ligero":  # kept only for street-level stops (model._rail_stations)
            return _info(transfers.ENTRY_S["metro_ligero"], "official",
                         tr("Street-level tram stop (CRTM: the whole Metro Ligero network is accessible)",
                            "Parada de tranvía a pie de calle (CRTM: toda la red de Metro Ligero es accesible)"),
                         how="level", source="crtm")
        return None
    sf = transfers.stepfree_exit(stop.mode, stop.station_key, stop.line, access, getattr(stop, "section", None))
    if not sf:
        return None
    if stop.mode == "cercanias" and sf["source"] != "graph" and _renfe_accessible().get(stop.id) != "1":
        return None  # a CRTM flag on a Metro exit says nothing about Renfe's platforms
    how = sf.get("how", "lift")
    if sf["source"] == "graph":
        if how == "lift":
            text = tr(f"Lift at exit {label} (from the station model)", f"Ascensor en la salida {label} (según el modelo de la estación)")
        else:
            text = tr(f"Level route from exit {label} (from the station model)",
                      f"Recorrido a nivel desde la salida {label} (según el modelo de la estación)")
        if sf.get("platforms") == "some":
            return _info(sf["seconds"], "partial", text + tr(f": it reaches only some of the {_line(stop)} platforms, "
                                                             "so it may serve the other direction",
                                                             f": solo llega a algunos andenes de {_line(stop)}, "
                                                             "así que puede ser el del otro sentido"), how=how, source="graph")
        return _info(sf["seconds"], "model", text, how=how, source="graph")
    text = tr(f"CRTM marks exit {label} accessible ({HOW_TEXT.get(how, how)})",
              f"El CRTM marca la salida {label} como accesible ({HOW_TEXT_ES.get(how, how)})")
    if sf.get("graph") == "no_route":
        return _info(sf["seconds"], "unverified", text + tr("; the station model shows no step-free route from it",
                                                            "; el modelo de la estación no muestra ningún recorrido sin escalones desde ella"),
                     how=how, source="crtm")
    return _info(sf["seconds"], "official", text, how=how, source="crtm")


def _line(stop) -> str:
    if stop.mode == "cercanias":
        return "Cercanías"
    return tr(f"Line {stop.line}", f"la línea {stop.line}") if stop.mode == "metro" else f"{stop.line}"


def change_info(a, b, kind: str, seconds: float | None = None) -> dict | None:
    """How a change between two stops' platforms in one station (kind "interchange", or Renfe's own minimum
    transfer, "transfer") is step-free: {seconds, level, text, status}, or None (not possible step-free).
    A street walk between stations ("walk") is judged by its exit and entrance (`access_info`)."""
    if kind == "transfer":
        renfe = _renfe_accessible()
        if renfe.get(a.id) == "1" and renfe.get(b.id) == "1":
            return _info(seconds, "official", tr("Renfe marks the station accessible; the change itself isn't verified",
                                                 "Renfe marca la estación como accesible; el transbordo en sí no está verificado"),
                         status="renfe")
        return None
    got = transfers.interchange_stepfree(a.station_key, a.mode, a.line, b.mode, b.line)
    if got is None:
        return None
    sec, status, fig = got
    if status == "station_model":
        lift = fig.get("how") == "lift"
        return _info(sec, "model", tr(f"{'Lift' if lift else 'Level'} route between the platforms (from the station model)",
                                      f"Recorrido {'con ascensor' if lift else 'a nivel'} entre los andenes (según el modelo "
                                      "de la estación)"), status=status)
    if status == "station_model_some":
        return _info(sec, "partial", tr("Step-free only between some of the platforms (station model): it depends on "
                                        "the direction you arrive from and leave towards",
                                        "Sin escalones solo entre algunos andenes (modelo de la estación): depende del "
                                        "sentido en que llegas y en el que sales"), status=status)
    covered = transfers.table_line(b.mode, b.line) in transfers._exit_times().get(a.station_key, {}).get(
        "changes_stepfree", {}).get(transfers.table_line(a.mode, a.line), {})
    why = (tr("the station model finds no lift route between these platforms (its drawn lifts may be incomplete)",
              "el modelo de la estación no encuentra ningún recorrido con ascensor entre estos andenes (puede que le "
              "falten ascensores)")
           if covered else tr("no station model covers it", "ningún modelo de estación lo cubre"))
    return _info(sec, "unverified", tr(f"Step-free change not verified: {why}; CRTM lists accessible entrances here",
                                       f"Transbordo sin escalones no verificado: {why}; el CRTM indica accesos accesibles aquí"),
                 status=status)


def street_change_info(a, b, i: int, j: int) -> dict | None:
    """A street walk between stops out through exit i of a and in through entrance j of b, step-free."""
    out, inn = access_info(a, a.access[i]), access_info(b, b.access[j])
    if not out or not inn:
        return None
    level = max(out["level"], inn["level"], key=LEVELS.index)
    return _info(out["seconds"] + inn["seconds"], level,
                 tr(f"Out: {out['text']}. In: {inn['text']}", f"Salida: {out['text']}. Entrada: {inn['text']}"), out=out, inn=inn)


# ---------- the model, seen with the preferences ----------

@dataclass
class PrefModel(Model):
    """A Model seen with preferences: walk and in-station times scaled, and for step-free only the access points
    and changes that are (see `view`). `base` is the model it was made from."""
    prefs: Prefs = field(default_factory=Prefs)
    base: Model | None = None
    # step-free: stop id -> access_info per (kept) access point; (from stop, to stop) -> change_info
    access_sf: dict = field(default_factory=dict)
    change_sf: dict = field(default_factory=dict)


_views: dict = {}


def view(model: Model, prefs: Prefs | None) -> Model:
    """The model as the planner should see it with these preferences: the model itself when walk speed and
    step-free are at their defaults; else a cached PrefModel. The day's model is never changed."""
    if prefs is None or (math.isclose(prefs.walk_speed, DEFAULT_SPEED) and not prefs.step_free and not prefs.avoid):
        return model
    # per language too: a step-free view keeps its changes' texts (change_sf)
    key = (id(model), round(prefs.walk_speed, 3), prefs.step_free, prefs.avoid, i18n.current() if prefs.step_free else "")
    hit = _views.get(key)
    if hit and hit[0] is model:
        return hit[1]
    v = _build_view(model, Prefs(walk_speed=prefs.walk_speed, step_free=prefs.step_free, avoid=prefs.avoid))
    if len(_views) >= 8:
        _views.pop(next(iter(_views)))
    _views[key] = (model, v)
    return v


def _build_view(model: Model, prefs: Prefs) -> PrefModel:
    """Avoided modes: their routes leave routes_by_stop (RAPTOR, the backup search and a route you specify only
    board what's listed there; route indices stay as they are) and their stops lose their access points (no walk
    to them). Walking speed: every walk and in-station time scaled. Step-free: only the access points and changes
    `access_info` and `change_info` accept, with their step-free times."""
    f = prefs.walk_factor
    stops, keep_index, access_sf = {}, {}, {}
    routes_by_stop = model.routes_by_stop
    if prefs.avoid:
        routes_by_stop = {sid: [(ri, pos) for ri, pos in rs if model.routes[ri].mode not in prefs.avoid]
                          for sid, rs in model.routes_by_stop.items()}
    for sid, s in model.stops.items():
        if s.mode in prefs.avoid:
            stops[sid] = replace(s, access=[], hours=[])
            continue
        if not prefs.step_free:
            stops[sid] = s
            continue
        infos = [access_info(s, a) for a in s.access]
        kept = [i for i, inf in enumerate(infos) if inf]
        keep_index[sid] = {i: n for n, i in enumerate(kept)}
        access_sf[sid] = [infos[i] for i in kept]
        stops[sid] = replace(s, access=[s.access[i] for i in kept],
                             hours=[s.hours[i] if i < len(s.hours) else None for i in kept])
    change_sf: dict = {}
    footpaths: dict = {}
    for a_id, paths in model.footpaths.items():
        if model.stops[a_id].mode in prefs.avoid:
            continue  # an avoided stop is never boarded or left, and has no step-free access (keep_index)
        out = []
        for b_id, sec, kind, metres in paths:
            if model.stops[b_id].mode in prefs.avoid:
                continue
            if isinstance(sec, TransferWalk):
                opts = []
                if not prefs.step_free and math.isclose(f, 1.0):
                    out.append((b_id, sec, kind, metres))
                    continue
                for o in sec.options:
                    out_s, street_s, in_s = o[4], o[5] - o[4], o[0] - o[5]
                    i, j = o[2], o[3]
                    if prefs.step_free:
                        a_inf = access_sf[a_id][keep_index[a_id][i]] if i in keep_index[a_id] else None
                        b_inf = access_sf[b_id][keep_index[b_id][j]] if j in keep_index[b_id] else None
                        if not a_inf or not b_inf:
                            continue
                        out_s, in_s = a_inf["seconds"], b_inf["seconds"]
                        i, j = keep_index[a_id][i], keep_index[b_id][j]
                    opts.append(((out_s + street_s + in_s) * f, o[1], i, j, out_s * f, (out_s + street_s) * f, o[6], o[7]))
                if opts:
                    opts.sort(key=lambda o: o[0])
                    out.append((b_id, TransferWalk(opts), kind, opts[0][1]))
                continue
            if prefs.step_free:
                inf = change_info(model.stops[a_id], model.stops[b_id], kind, sec)
                if inf is None:
                    continue
                change_sf[(a_id, b_id)] = inf
                sec = inf["seconds"] if inf["seconds"] is not None else sec
            out.append((b_id, sec * f, kind, metres))
        if out:
            footpaths[a_id] = out
    assumptions = list(model.assumptions)
    if prefs.step_free:
        assumptions.append(STEP_FREE_NOTE)
    return PrefModel(model.service_date, model.day_type, stops, model.routes, routes_by_stop, footpaths,
                     assumptions, prefs=prefs, base=model, access_sf=access_sf, change_sf=change_sf)


def walk_factor(model) -> float:
    p = getattr(model, "prefs", None)
    return p.walk_factor if p else 1.0


def step_free(model) -> bool:
    p = getattr(model, "prefs", None)
    return bool(p and p.step_free)


def scaled(seconds: float, model) -> float:
    """seconds at the model's walking speed (unchanged, type and all, at the default)."""
    f = walk_factor(model)
    return seconds if f == 1.0 else seconds * f


def entry_seconds(model, stop, access: tuple[float, float, str] | str | None) -> float:
    """Street to platform through `access` (a Stop.access entry or an exit name) as the model's preferences see
    it: the step-free route's time on a step-free view, scaled to the walking speed."""
    if step_free(model) and access is not None:
        match = access if isinstance(access, tuple) else next((a for a in stop.access if a[2] == access), None)
        inf = access_info(stop, match) if match else None
        if inf:
            return scaled(inf["seconds"], model)
    return scaled(transfers.entry_seconds(stop.mode, stop.station_key, stop.line, access, getattr(stop, "section", None)), model)


# ---------- the plan's options ----------

def annotate(it: dict, model, base_model=None) -> None:
    """Step-free labels on a step-free plan's walks and changes (leg["step_free"]: {level, text}), and the
    option's summary (it["step_free"]: verified when every step is from a station model or an operator's flag,
    with the steps that aren't). `model`: the step-free view (its kept access points), else any model (a route
    you specify: steps that aren't step-free say so)."""
    base = getattr(model, "base", None) or base_model or model
    legs = it["legs"]
    rides = [k for k, l in enumerate(legs) if l["type"] == "ride"]
    steps = []
    for k, leg in enumerate(legs):
        inf = None
        if leg["type"] == "walk" and rides and (k < rides[0] or k > rides[-1]):
            sid = legs[rides[0]]["from_stop"] if k < rides[0] else legs[rides[-1]]["to_stop"]
            stop = base.stops.get(sid)
            if stop:
                label = leg.get("via") or transfers.STOP_LABEL
                acc = next((a for a in stop.access if a[2] == label), None)
                if acc is None and label == transfers.STOP_LABEL and stop.mode == "emt":
                    acc = (stop.lat, stop.lon, label)
                inf = access_info(stop, acc) if acc else None
                where = tr(f"{stop.name}, exit {leg['via']}: ", f"{stop.name}, salida {leg['via']}: ") if leg.get("via") else f"{stop.name}: "
                leg["step_free"] = _public(inf, where)
                steps.append(leg["step_free"])
        elif leg["type"] == "transfer":
            prev = next((legs[r] for r in reversed(rides) if r < k), None)
            nxt = next((legs[r] for r in rides if r > k), None)
            a = base.stops.get(prev["to_stop"]) if prev else None
            b = base.stops.get(nxt["from_stop"]) if nxt else None
            if a and b:
                if leg.get("kind") == "walk":
                    ia = next((i for i, x in enumerate(a.access) if x[2] == (leg.get("via_from") or transfers.STOP_LABEL)), None)
                    ib = next((i for i, x in enumerate(b.access) if x[2] == (leg.get("via_to") or transfers.STOP_LABEL)), None)
                    inf = street_change_info(a, b, ia, ib) if ia is not None and ib is not None else None
                else:
                    inf = (model.change_sf.get((a.id, b.id)) if isinstance(model, PrefModel) else None) or \
                        change_info(a, b, leg.get("kind", "interchange"), leg.get("seconds"))
                leg["step_free"] = _public(inf, tr(f"Change at {a.name}: ", f"Transbordo en {a.name}: ") if leg.get("kind") != "walk" else "")
                steps.append(leg["step_free"])
    not_ok = [s["text"] for s in steps if s["level"] in ("unverified", "partial", "no")]
    it["step_free"] = {"verified": not not_ok and bool(steps), "possible": all(s["level"] != "no" for s in steps),
                       "unverified": not_ok,
                       "penalty_min": sum(UNVERIFIED_PENALTY_MIN if s["level"] in ("unverified", "no") else
                                          PARTIAL_PENALTY_MIN if s["level"] == "partial" else 0 for s in steps)}


def _public(inf: dict | None, where: str) -> dict:
    if inf is None:
        return {"level": "no", "text": f"{where}{tr('no step-free way known', 'no se conoce ningún camino sin escalones')}"}
    return {"level": inf["level"], "text": inf["text"]}


def penalize(it: dict, prefs: Prefs | None) -> None:
    """The option's ranking penalty for the preferences (pref_penalty_min, minutes, with the reasons), set only
    when there is one, so default plans are unchanged."""
    if not prefs:
        return
    pen, why = 0.0, []
    changes = max(0, it.get("vehicles", 0) - 1)
    if prefs.fewer_changes and changes:
        pen += CHANGE_PENALTY_MIN * changes
        why.append(i18n.plural(changes, "{n} change", "{n} changes", "{n} transbordo", "{n} transbordos"))
    if prefs.less_walking:
        walk_min = sum(l.get("metres", 0) for l in it["legs"]
                       if l["type"] == "walk" or (l["type"] == "transfer" and l.get("kind") == "walk")) / prefs.walk_speed / 60
        if walk_min >= 0.5:
            pen += WALK_PENALTY_PER_MIN * walk_min
            why.append(tr(f"{round(walk_min)} min walking", f"{round(walk_min)} min a pie"))
    if prefs.step_free and it.get("step_free", {}).get("penalty_min"):
        pen += it["step_free"]["penalty_min"]
        why.append(tr("step-free steps not verified", "pasos sin escalones no verificados"))
    if pen:
        it["pref_penalty_min"] = round(pen, 1)
        it["pref_reason"] = ", ".join(why)
