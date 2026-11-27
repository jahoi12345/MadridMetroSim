# Transfer-time estimates from station geometry

## Problem

The router and the Monte Carlo model started with flat defaults (`src/madridsim/routing/transfers.py`):

| Time | Flat default | Now (2026-10-27) |
|---|---|---|
| Street (exit) to platform, Metro | 90 s | Per exit and line: walking graph or CRTM estimate |
| Street to platform, Metro Ligero | 30 s | Per exit and line at the 14 stations with CRTM exits; 30 s at surface stops |
| Street to platform, Cercanías | 90 s | Per exit at the 22 stations whose walking graph draws Cercanías (2026-10-28; Embajadores and Acacias share one graph); 90 s elsewhere |
| Line to line, same station | 240 s | Per pair of lines from the walking graphs (all Metro interchanges) |

Real times vary a lot. Some changes are a few metres across a shared platform, while others (Nuevos Ministerios to Line 8, Avenida de América between Lines 4 and 9, Príncipe Pío) take several minutes with stairs. Transfer times aren't published, so they have to be estimated.

## Data available

From the CRTM layers (`data/layers/metro_*.geojson`), already downloaded:

- **Platforms (`andenes`):** position (x, y), depth level (`NIVEL`, for example -2 or -4), direction, and the ticket hall code they connect to.
- **Ticket halls (`vestibulos`):** position, level, opening hours, turnstile type.
- **Exits (`accesos`):** position, level, the ticket hall they lead to (`CODIGOVESTIBULOCTM`), opening hours, accessibility.
- **Track segments:** where each line's track passes through the station (now used for the station dots).

## Model

Treat each transfer as a short walk through the station's internal structure:

```
exit --(street level to hall)--> ticket hall --(hall to platform)--> platform
platform A --(platform to hall or direct link)--> hall --(hall to platform)--> platform B
```

For each hop:

1. **Horizontal distance:** straight-line distance between the two points (exit, hall, platform), times a corridor factor of about 1.3–1.5 for indirect passages.
2. **Vertical distance:** difference in `NIVEL` × about 5 m per level. Climbed at a slower effective speed (stairs/escalators: about 0.4–0.6 m/s vertical) plus a fixed overhead per level change (finding the stairs, queueing at escalators: about 10 s).
3. **Fixed costs:** turnstiles (entry only, about 5 s), plus the platform length. You arrive at one end of a 90–115 m platform, so on average there's about 30 m extra to the connecting stairs.

```
time = corridor × horizontal / walk_speed + Σ level_changes × (5 m / vertical_speed + 10 s) + fixed
```

The **same-platform special case**: where two lines share a platform or are stacked with a direct link (some interchanges have this), the estimate collapses to well under a minute. Detect it when the two platforms are less than about 15 m apart horizontally and at the same level.

**Step-free variant:** using lifts (the exits flagged accessible, and hall-to-platform lifts) gives a second, usually longer, time for accessible routing.

## Uncertainty

Each estimate becomes a distribution, not a number: lognormal around the estimate, with a spread reflecting confidence (wider where the geometry is ambiguous, such as several halls or a missing level). The Monte Carlo model already samples interchange and entry times with a lognormal factor (`Distributions.fixed_sd`), so per-station spreads plug straight in.

## Calibration and validation

- **Ground truth:** timed transfers at the 20–30 busiest interchanges (Sol, Avenida de América, Nuevos Ministerios, Príncipe Pío, Plaza de Castilla, Moncloa…). Fit the corridor factor, vertical speed and fixed costs to these, then apply them everywhere.
- **Sanity checks:** compare against Metro de Madrid's journey planner where it shows a transfer time, and against walking-time signs inside stations.
- **Indirect signal from logs:** Metro boards don't show transfers, so the logs don't help directly. They do pin down waiting time, which removes it as a confounder when timing transfers.

## Street to platform: implemented (2026-10-22)

`entry_seconds(mode, station_key, line, exit)` in `routing/transfers.py` looks up `routing/exit_times.json`. The router passes the stop's station and line, and the exit it walks to, so choosing between exits takes the walk inside the station into account.

**Where each time comes from** (built by `scripts/build_exit_times.py`):

- **The station's walking graph** (11 modelled stations at the time): 140 exit-and-line times, on stairs and escalators, or by lift for a lift exit.
- **The CRTM estimate** (everything else): 1,003 times, at 34 s per floor number from the street to the platform's floor, plus 0.59 s per straight-line metre from the exit through the best ticket hall to the nearest platform of the line.
  - Fitted on the modelled stations.
  - Median error 48 s on stations left out of the fit, against 65–69 s for a single flat figure.
  - Weakest at deep stations, because a floor number isn't a depth, and at long corridors.

**Fallbacks:**

- **Exit not in the table:** the station and line's middle exit time.
- **Station not in the table, or another mode:** the old flat defaults.

**Rebuild the table** after adding or changing a walking graph.

**Known gap:** Sol's graph entrances were never matched to CRTM names, so Sol uses the CRTM estimate. Its CRTM data is incomplete and gives low times (22–69 s).

## Observed transfer times (Citymapper)

`src/madridsim/routing/citymapper_transfers.csv` holds transfer times read from the Citymapper app (10 so far, observed 2026-10-22).

**What each row records:**

- **The change:** the station and the two lines, using the network's station keys.
- **Direction:** the stop the first train arrives from and the stop the second leaves towards.
- **Our predictions:** the walking-graph estimate under the current speeds (1.34 m/s walking, 0.5 m/s standing on escalators) and under the fitted speeds (1.0 m/s flat, 0.78 m/s on stairs and escalators).

**Caveats:**

- Citymapper shows whole minutes, with 1 minute as its least.
- Its figure may include some allowance beyond walking.

**Uses:**

- **A per-station override for `metro_interchange_seconds()`:** look up `(station_key, from_line, to_line)`, optionally with the direction.
- **Calibration data:** for the walking speeds.

**Calibration so far:**

| Speeds | Match Citymapper's minute | Mean error |
|---|---|---|
| Fitted | 7 of 10 | ~0.4 min |
| Current | 5 of 10 | ~0.7 min |

Avenida de América comes out short under both, which points at that station's model rather than the speeds.

## Line changes and the other modes: implemented (2026-10-27)

`scripts/build_exit_times.py` also writes, into the same `exit_times.json`:

- **`changes`:** platform to platform per station and ordered pair of lines, from the walking graph without lifts.
  - The router's stops are per station and line, not per direction, so the time is the **mean over the two lines' platform pairs**, with the range kept as `min`/`max`.
  - Covers every Metro line pair at every interchange (all 38 have a graph), plus Metro–Cercanías at the 21 graphs that draw Cercanías (22 stations, 2026-10-28) and Metro–Metro Ligero at Colonia Jardín and Pinar de Chamartín.
  - Metro–Metro: 126 pairs, 29–345 s, median 122 s. Against the 10 Citymapper observations: mean absolute error 38 s, against 84 s for the flat 240 s.
- **Metro Ligero exits:** the CRTM estimate on the Metro Ligero layers (same formula, not fitted on them), or the graph at Colonia Jardín and Pinar de Chamartín. `surface_lines` marks lines whose platforms are all at street level.
- **Cercanías exits (line `C`):** from the graphs only, for the station's exits that lead to the Cercanías platforms. Cercanías has no CRTM layers, so there is nothing to estimate from elsewhere.

In the router model (`routing/model.py`, `_rail_stations`):

- **Metro Ligero stops** join the network station of the same name. Underground ones are entered through its exits only; surface stops (and the 42 with no exits listed) also through their own point, at the flat 30 s.
- **Cercanías stops** join a station only where its graph draws them: the graph's exits plus their own GTFS point at the flat 90 s (Renfe's own entrances are in no layer). Elsewhere (Sol, Nuevos Ministerios, Chamartín...) they stay lone points and changes to the Metro walk on the street as before.
- **Changes** between stops of one station (or of stations joined underground) are `interchange` footpaths from `interchange_seconds()`, for any pair of modes.

**Fallbacks:**

- **Metro–Metro without a graph:** 240 s. Only Noviciado's passage to Plaza de España (Line 2 to Lines 3/10).
- **Other modes without a graph:** up to a street exit both use (not a lift) and back down. Only Las Tablas (Line 10 – ML1): 99 s.

**Limits:**

- Graph times are pure walking at the graph speeds (1.34 m/s, 0.5 m/s on escalators) from the best point on the platform: no allowance for crowds or for alighting at the wrong end.
- No direction: a change whose platform pairs differ a lot (Príncipe Pío 6–10: 0–71 s) gets their mean.

## Open questions

- Which ticket hall each platform uses isn't explicit for every station. The nearest hall at a compatible level may be wrong at large stations.
- Exits closed at night (`HORACIERRE`) should be excluded after closing; 65 exits list 12:30, which is probably 00:30.
- The accessibility codes (S, A, R, N) need confirming on the ground.
