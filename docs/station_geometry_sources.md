# Station geometry sources (3D models, layouts, dimensions)

Research date: 2026-10-22. Goal: find 3D files or exact layout and dimension data for Madrid Metro stations, especially interchanges.

## Summary

Albert Guillaumes Marcer's site is the only source of 3D or CAD geometry for Madrid interchanges:

- schematic drawings for 241 of the 242 Metro stations
- glTF models for 9 stations
- usage permission granted; credit "3D model by Albert Guillaumes Marcer, albertguillaumes.cat/estacions"

No other source gives station geometry. The other sources below add:

- design-standard dimensions: station box widths, platform lengths, corridor and stair flow rates
- real level elevations for some interchanges
- street entrance coordinates

**Suggested approach:** take each station's layout (how corridors, levels and platforms connect) from the Guillaumes drawings and glTFs. Then size it with the design standards below, and place street entrances using the GTFS access points.

## Sources, ranked by usefulness

| # | Source | Format | Coverage | Use |
|---|---|---|---|---|
| 1 | [Guillaumes, *estacions*](https://albertguillaumes.cat/estacions) | PNG drawings, glTF | Drawings for all 41 interchanges; glTF for Alonso Martínez, Argüelles, Av. América, Cuatro Caminos, Nuevos Ministerios, Ópera, Pl. Castilla, Colombia, Sol (pre-2021 layout) | Station layout and levels |
| 2 | [*La ampliación del Metro de Madrid* (Comunidad de Madrid, 1994)](http://www.madrid.org/bvirtual/BVCM006221.pdf) | PDF, 31 MB | Generic design rules ("Criterios de diseño", pp. 86–92) | Official dimensions and flow capacities |
| 3 | [CRTM *Plan de Intercambiadores* (2009)](https://crtm.es/media/g33fslba/plan_intercambiadores_libro_diciembre_2009.pdf) | PDF, 478 pp., raster plans | Moncloa, Pl. Elíptica, Príncipe Pío, Av. América, Pl. Castilla | Real level elevations and box sizes |
| 4 | [Ibarreta Gallego, UPM bachelor's thesis (2025)](https://oa.upm.es/90191/1/TFG_Jul25_Ibarreta_Gallego_Paula.pdf) | PDF, 66 pp. | Types of vestibules, platforms and cross-sections, with example stations | Parametric platform templates; depth statistics |
| 5 | [CRTM GTFS, Metro feed (May 2025)](https://crtm.maps.arcgis.com/sharing/rest/content/items/5c7f2951962540d69ffe8f640d94c246/data); [licence](https://www.crtm.es/licencia-de-uso/) | GTFS | Every station: platform stops per line, plus 520 entrance and lift points (`acc_*`) | Entrance positions only. **No** `pathways.txt`, `levels.txt` or `transfers.txt` |
| 6 | OpenStreetMap (ODbL) | OSM | Moncloa: good (indoor areas, levels −3 to +1, lifts). Av. América: walking network with `layer`. Sol and Príncipe Pío: nearly empty. Nuevos Ministerios and Pl. Castilla: not checked | Hints on how areas connect; no dimensions |
| 7 | Sketchfab | 3D | CC-BY downloads: [Gran Vía](https://sketchfab.com/3d-models/42b6e8a39ed7453280fde12e4d7c7e33), [tunnel section](https://sketchfab.com/3d-models/4a00b39d8f9a4e3cbe50d0ced47edb71). View-only: Esperanza, Pinar del Rey, Callao 1990 | Single platforms; scale unverified; no interchanges |

**Dead ends:**

- Public tender notices: the drawings are inside the tender packages, and no IFC or BIM files are published.
- Metro de Madrid's website blocks automated fetches, so its station pages were not checked.
- No station-depth dataset exists.
- No game recreation has real station interiors.
- No pedestrian-simulation paper models the geometry of a Madrid interchange.
- CRTM's "plano zonal" PDFs show only the area around each station and its entrances.
- The 2025 book *El alma del suburbano madrileño* has plans of the first 42 stations, but it is print only.

## Dimension facts

### Design standards for new lines

Source: 1994 book, pp. 87 and 92 (checked against the PDF).

- **Station length:** 115 m for wide-profile trains (5000 series), 90 m for narrow-profile trains (2000 series), both sized for 6 cars.
- **Distance between platform edges:** 6.41 m wide profile; 5.34 m narrow profile.
- **Platform width:** about 5 m each.
- **Platform height:** 1.05 m above the rail head.
- **Station box:** 15–16 m wide inside; vault 8–10 m high.
- **Corridors:** at least 4 m wide, or 6 m with moving walkways.

**Design capacities** (passengers per minute per metre of width):

| Element | One-way | Two-way |
|---|---|---|
| Corridor | 90 | 70 |
| Stairs, up | 40 | 30 |
| Stairs, down | 50 | 40 |

**Other capacities:**

- Escalator: 1 m wide at 0.6 m/s carries 100 passengers per minute.
- Ticket gate: 15 passengers per minute.
- Exit passage: 40 passengers per minute.

### Classic and narrow-profile stations

Source: UPM thesis, pp. 12 and 31.

- **Platforms:** originally 60 m long, later extended to 90 m. Side platforms are 4 m wide, with 5.3 m between them.
- **Vault:** spans 13–14 m and is about 4 m high above the platform.
- **Train width:** about 2.3–2.4 m on narrow-profile lines (L1–L5 and the Ramal), about 2.8 m on wide-profile lines (L6–L12).

### Platform and span types

Source: UPM thesis, pp. 32–34.

- **L6 single vault with three platforms** (Av. América): spans about 18 m.
- **Twin vaults with a central platform** (Manuel Becerra L6): about 8.5 m each.
- **Twin vaults with one track each** (Alonso Martínez L5/L10): about 6.5 m each.
- **Cut-and-cover stations:** 7–8 m high including the vestibule; platforms 4–5 m wide.

### Depths

Source: UPM thesis, pp. 16–17.

| Built | Average depth |
|---|---|
| 1919–1944 | about 9 m |
| 1945–1995 | 18–25 m |
| 1995 onwards | about 16 m |

Cuatro Caminos L6 is the deepest station, at about 50 m.

### Moncloa levels

Source: CRTM book, p. 400.

| Level | Elevation |
|---|---|
| Bus station (−1) | +651 m |
| Metro hall (−2) | +646 m |
| L6 platforms (−3) | +641 m |

The L6 platforms are about 16 m below the main access level.

## Tracing Albert's 2D drawings (tested 2026-10-22)

`scripts/station3d_drawing.py` rebuilds a station in 3D from Albert's 2D drawing, without his glTF. Each station's readings of its drawing are in `scripts/drawings/<station>.json`. The method:

1. **Fit the view.** The drawing's angle, tilt and scale are fitted to CRTM's tracks (the coloured rails) and to each street entrance's horizontal position in the drawing.
2. **Fit the depths.** Lift shafts give height differences. Each platform level must sit 1.05 m above its track, and stairs rise at about 30°. Albert stretches depth, by about 2× at Cuatro Caminos and 5× at Moncloa.
3. **Lift the pieces.** Floor and stair pieces are cut out by colour and lifted into 3D.

**Two lessons:**

- **Rail positions are precise.** Weight them at least as heavily as the lift shafts. Weighting them lower put Moncloa's platforms 14 m off.
- **Read entrances from the drawing's own direction marks.** At Moncloa, reading the entrances the wrong way round moved everything 100 m along the track. The line 3 terminal arrow and the north arrow settle the orientation.

### Cuatro Caminos vs Albert's glTF

The traced model is a median 2.3 m from the glTF in plan:

| Level | Median plan distance | Traced depth | glTF depth |
|---|---|---|---|
| Line 6 platforms | 1.6 m | −53.9 m | −66.5 m |
| Line 1 platforms | 1.7 m | −9.1 m | −9.7 m |
| Line 6 mezzanine | 1.8 m | −38.6 m | — |
| Ticket hall | 3.1 m | −5.8 m | −5.4 m |
| Line 2 platform | 6.5 m | −7.6 m | −9.7 m |

The weak spots are two small landings fixed only by stair slopes, which are 18–20 m off.

### Moncloa vs the OpenStreetMap model

Moncloa's view is fitted on CRTM's line 6 and the entrances only. CRTM's line 3 track there follows the old terminus loop, about 90 m off. So the comparison doesn't use any OSM data.

**Line 3 check:** the drawing's line 3 rails were not used in the fit. They land a median 1.2 m from OSM's line 3 track.

| OSM ways on… | Within 5 m of a traced floor |
|---|---|
| Metro hall (level −2) | 98% |
| Platforms (level −3) | 99% |
| Bus level (−1) | 47% |

The bus level scores low because the north bus terminal is placed about 38 m off: only one lift fixes its height in the drawing. The Arcipreste de Hita bus floor matches to 2.2 m.

**Depths aren't an independent check.** Moncloa's real depths (bus −6 m, hall −11 m, platforms −16 m) come from the CRTM book, the same source the OSM model uses. The Arcipreste bus and landing depths (−7.2 m, −9 m) are assumed midway between the book's figures.

## Walking graphs from Albert's 3D models (2026-10-22)

Traced drawings looked plausible but weren't usable for walking times: stairs didn't meet floors, line 2's platforms at Cuatro Caminos were wrong, and dense centres were a tangle. The models Albert publishes are now converted directly instead.

**Two steps per station:**

1. **Place the model.** `scripts/station_model_fit.py <station> <model.gltf>` matches each track colour to a line, then fits rotation and offset so the model's rails lie on CRTM's tracks. Scale is fixed at 1, because his models are in metres: Cuatro Caminos' line 1 and 2 platforms are 98 m and 61 m in his model, against 90 m and 60 m built.
2. **Build the walking graph.** `scripts/station_graph_gltf.py scripts/stations/<station>.json frontend/lab/<station>.graph.json`:
   - Samples the walkable surface (floors, passages, stairs) on a 1 m grid and joins neighbouring samples where the step is walkable.
   - Removes the trackbed, which his platform slabs run under.
   - Links each lift shaft to the floors it passes.
   - Finds platforms as strips of floor alongside each line's rails, and names street entrances after CRTM's.
   - Times every route between entrances and platforms, with and without lifts.

**Speeds** (stated assumptions to calibrate against timed transfers):

| Movement | Speed |
|---|---|
| Walking | 1.34 m/s |
| Stairs | 0.55 m/s up, 0.70 m/s down |
| Escalators (rise of 6 m or more), standing | 0.5 m/s |
| Lifts | 40 s waiting and doors, then 1 m/s |

The 3D page's **Walking times** panel draws any route through Albert's model.

**Results for the 9 stations:**

- **Connected:** every station is one connected walkable surface, and every platform pair is reachable on stairs and escalators alone.
- **Platform counts:** they match CRTM's, except two:
  - Avenida de América line 7 shows 4 platforms against CRTM's 3; the middle one is split along its length.
- **Placement:** rails sit 0.4–2.5 m from CRTM's tracks, except:
  - Argüelles line 4 (15.6 m)
  - Plaza de Castilla line 1 (6.1 m)
  - Sol line 3 (4.5 m)
  - Ópera's Ramal (15 m: the model has only a short straight stub of its track, while CRTM's curves towards Príncipe Pío)
- **Depths:** only Cuatro Caminos is corrected. Line 6 is moved from Albert's 62 m to Metro de Madrid's 49 m. The other stations use his depths, which may be stretched the same way. Add `depth_anchors` to their configs as real depths are found.

| Station | Line-to-line, stairs and escalators only (minutes) |
|---|---|
| Cuatro Caminos | 1–2: 0.4–0.9; 1–6: 5.0–5.5; 2–6: 5.4–5.9 |
| Alonso Martínez | 4–5: 1.9–2.3; 4–10: 2.9–3.5; 5–10: 2.5–3.1 |
| Argüelles | 3–4: 0.9–1.4; 3–6: 3.0–3.6; 4–6: 2.7–3.5 |
| Avenida de América | 4–6: 1.1–2.2; 4–7: 3.0–4.1; 4–9: 2.8–3.8; 6–7: 1.5–2.7; 6–9: 2.3–2.8; 7–9: 2.1–2.9 |
| Nuevos Ministerios | 6–8: 3.9–4.1; 6–10: 3.8–5.3; 8–10: 0.4–2.3 |
| Ópera | 2–5: 0.7–0.9; 2–R: 0.2–1.0; 5–R: 0.6–0.8 |
| Plaza de Castilla | 1–9: 3.0–3.7; 1–10: 1.4–2.2; 9–10: 3.1–3.6 |
| Colombia | 8–9: 0.4–0.6 |
| Sol (Albert's 2009–2021 layout) | 1–2: 0.9–1.4; 1–3: 1.2–2.2; 2–3: 0.7–1.1 |

Times are platform to platform. They run from the closest points of the two platforms, and don't include walking along the platform to the right door or waiting for the train.

**Routes are pulled straight.** Each route is found on the 1 m grid and then straightened wherever a straight line stays on walkable ground at the right height and is never steeper than a stair. Without that, the grid's 8 directions make routes zig-zag and about 4% too long. As a safeguard, every straightened time must stay within 87–104% of its grid time.

**Other stations:** a request to Albert for his source models is drafted in `docs/albert_request_draft.md`. Stations he can't provide will be hand-authored in the same form.

## Stations without Albert's 3D models: avenues assessed (2026-10-22)

| Avenue | What it gives | Verdict |
|---|---|---|
| Albert's source models (`docs/albert_request_draft.md`) | Exact 3D models, which the existing converter handles | Best by far; depends on him |
| Hand-author from Albert's drawings into the walking graph | Rooms, corridors, stairs and lifts with levels, connected by construction | The main route for the 29 interchanges; test first on a station with a glTF to measure the error |
| OpenStreetMap indoor | Real geometry at Moncloa (60 indoor features), Chamartín (42) and Pacífico; escalators only at Guzmán el Bueno, Gran Vía and Plaza Elíptica; nothing at most others | Use where it exists; we could also add mapping ourselves (ODbL) |
| Template from CRTM points | Entrance → hall → platform, using CRTM positions, floor numbers and standard stair slopes | Likely enough for the ~204 non-interchange stations; untested |
| Timed walks in stations | Ground-truth times per segment, recorded in GTFS `pathways.txt` form | Needed to calibrate speeds, whichever geometry is used |
| Citymapper / Google / Moovit transfer times | Spot checks of quoted transfer times in the apps | Sanity checks only; their terms bar reuse |
| CRTM tourist map, "short / long transfer" marks | A coarse label per interchange | Cheap check; not yet verified |
| Wikimedia Commons station diagrams (18 interchanges, CC BY-SA) | Plan sketches without scale or levels | Topology hints only |
| Freedom-of-information request to Metro | Plans refused as critical infrastructure (resolution 06-OPEN-00015.6/2024) | Dead end for plans; may work for non-plan facts such as escalator rises or platform lengths |
| Google indoor maps, BIM, digital twins, Sketchfab | — | Dead ends (terms of use, or not public) |

## Hand-authoring stations from Albert's drawings (tested 2026-10-22)

For stations without one of Albert's 3D models. A station is described in `scripts/authored/<station>.json`:

- **Floors:** each hall, corridor or landing is one or more of the drawing's colour pieces, or a hand-drawn outline, assigned to a level by hand.
- **Platforms:** generated, not traced. Each is a straight strip beside its line's rails as drawn, on the side where its pieces lie, with the length of those pieces and a width capped at 5 m.
- **Links:** stairs, escalators, lifts and passages, each between two named floors. A link can name a stair piece of the drawing, or "line:<n>" to land on that line's nearest platform.
- **Entrances:** a CRTM street entrance and the point where its stairs or lift reach a floor.

**Build:**

```
uv run --with pillow --with scipy --with scikit-image python scripts/station_graph_authored.py scripts/authored/<station>.json --overlay overlay.png
```

The build:

- places everything with the drawing's calibration;
- snaps every link end onto its floor, so nothing floats, and reports any end that had to move more than 3 m;
- reports any part of the station left unconnected;
- feeds the same walking-graph builder as the 3D models.

**Edit:** open `frontend/lab/author.html?station=<station>` to add pieces to floors, draw outlines, place links and entrances, and download the file. The 3D page shows the result as "Hand-authored from Albert's drawing", with walking times.

**Test, Cuatro Caminos authored without its 3D model:**

- **Result:** fully connected, with 6 platforms. Line 2 has its side platform and the one between the tracks.
- **Accuracy:** against the walking graph from Albert's 3D model, platform-to-platform and street-to-platform times differ by a median of 16% (worst 26%).
- **Line 6 routes run about 15–23% fast.** Drawn flights are timed at 30°, steeper than his modelled ~24° escalators, and the mezzanine comes out shallower: −38.6 m against about −41.5 m.
- **Street to lines 1 and 2 runs about 9–26% slow.** The entrances start at CRTM's street points rather than his stair tops.
- **Takeaway:** a hand-authored station is good to about ±20%, roughly the spread of walking speeds between people.

**Moncloa, the first station authored without any 3D model** (`scripts/authored/moncloa.json`):

- **Coverage:** fully connected, with 4 platforms (2 each on lines 3 and 6) and 5 street entrances.
- **Depths:** street 0 m, bus level −6 m, hall −11 m, platforms −16 m, all from the CRTM book. The north terminal's upper slab is at street level.
- **Platform position:** independent of OpenStreetMap, the authored platforms sit a median 0.4–2.5 m from OSM's.
- **Hall position:** OSM's hall corridors sit a median 0.4 m from the authored hall, with 86% within 5 m.
- **Walking times, stairs only:**

| Route | Time |
|---|---|
| Line 3 ↔ line 6 | 42–96 s |
| Princesa → platforms | about 2 min |
| Arcipreste de Hita → platforms | about 2¼ min |
| Ejército del Aire entrance → platforms | about 2¾ min |
| North access building → platforms | about 3¼ min |

- **Still uncertain:**
  - The north terminal's bus-level pieces are joined by assumed level passages behind lift shafts.
  - The lift from the bus station to line 3 is left out: its top can't be placed from the drawing.
  - Line 3's track is taken from the drawn rails, because CRTM's follows the old terminus loop.

**Príncipe Pío, authored without a 3D model** (`scripts/authored/principe-pio.json`):

- **Coverage:** fully connected, with 7 platforms and 5 street entrances.
  - The two shared platforms each have line 10 on one face and line 6 on the other, so you change by crossing the platform.
  - The Ramal platform.
  - The Cercanías platforms on two levels: terminal platforms at −0.5 m and the through platform towards Atocha at −4.0 m.
- **Depths:** connection hall −2.6 m, Ramal hall −3.7 m, bus levels −7.5 m and −13.6 m, all from the CRTM book p. 390. The line 6 and 10 platforms come out at −8.8 m; that depth is placed by the drawing, between the two bus levels.
- **Placement:** CRTM's platform points are 0.5–1.7 m (line 6), 1.2–6.9 m (line 10) and 9–11 m (Ramal) from the authored platforms. OSM's Cercanías platforms are a median 1–15 m away (OSM maps no metro platforms here).
- **Walking times, stairs only:**

| Route | Time |
|---|---|
| Line 6 ↔ line 10 | 0–71 s (0 s across the same platform) |
| Lines 6 or 10 ↔ Ramal | 51–120 s |
| Lines 6 or 10 ↔ Cercanías | 68–81 s |
| Street → lines 6 and 10 | about 2–3 min |

- **Still uncertain:**
  - Link ends that move 13–23 m to reach their floor (the build lists them).
  - The bus station to Ramal hall connection is my reading of a ramp.
  - The line 6/10 platform depth has no outside source.

**Builder changes made along the way:**

- Pieces of one floor are now joined automatically across small gaps (40 px by default, settable per floor).
- Lines can have per-station rail colours: Príncipe Pío's line 10 is pure blue.
- Entrances with repeated CRTM names are given by their CRTM position.
- For authored stations, only listed entrances count as street.

**Ópera's Ramal, fixed (2026-10-22).** Albert draws the Ramal's track white, as on the official map, and his lift shafts there in a lighter blue (`7faaff`). The fitter had matched the Ramal to the lift shafts. Now `7faaff` is treated as a lift colour, and a line whose official colour is white matches a white track.

Ópera now has 5 platforms, with the Ramal's 5 m from CRTM's point for it, and 3 working lifts.

| Change (stairs only) | Time |
|---|---|
| Line 2 ↔ line 5 | 41–51 s |
| Line 2 ↔ Ramal | 10–62 s |
| Line 5 ↔ Ramal | 35–48 s |

## Five more interchanges authored (2026-10-22)

Each was authored from Albert's drawing and rebuilt and checked independently. All five are fully connected, with each line's platform count matching CRTM's.

| Station | Lines | Platforms vs CRTM | Depth source | Main caveat |
|---|---|---|---|---|
| Chamartín | 1, 10 | L1 0.4–3.6 m; L10 20–25 m (CRTM's L10 looks off) | None published. L1 anchored at about −26 m from Albert's usual depth stretch | Depths approximate; platforms short where hidden in the drawing |
| Diego de León | 4, 5, 6 | L4 0.5 m; L5 5–10 m; **L6 34–39 m** | None: stair slopes and line 4's track | The drawing enlarges the L5/L6 area, but the tracer has one scale per drawing |
| Plaza Elíptica | 6, 11 | L6 1–14 m; L11 16–29 m (CRTM's L11 disagrees with the entrances) | Assumed depth stretch, L6 at −19.7 m | Several hidden connections are my reading |
| Gran Vía | 1, 5 | 0.5–2.9 m (OSM 2.8–8.4 m) | Original station about 20 m deep (Comunidad de Madrid fact sheet, pre-2018) | The passage to Sol is level and shorter than the published 85 m |
| Plaza de España | 3, 10 | 0.3–0.5 m | None: from the drawing (L10 −26.8 m) | Its east entrance is on a street about 30 m higher; one street level per station. The Noviciado passage is not included |

**Walking-time highlights (stairs only):**

| Station | Change | Time |
|---|---|---|
| Chamartín | L1 ↔ L10 | 63–74 s |
| Diego de León | L4 ↔ L5 | 3–5 min |
| Diego de León | L5 ↔ L6 | about 1.5 min |
| Plaza Elíptica | L6 ↔ L11 | about 4–4.5 min, through a 230 m tunnel |
| Gran Vía | L1 ↔ L5 | 14–148 s |
| Plaza de España | L3 ↔ L10 | 2–7 min, along a 400 m station |

**Fitter change:** `fit_levels` now refits within bounds, with a warning, when a level held only by stair slopes runs away; that happened with Gran Vía's mezzanine. Every existing station's routes are identical.

**Gran Vía fix (2026-10-22):** Line 5's near platform (L5-high) could only be reached by lift. Both L1→L5 stair links targeted `line:5`, which snaps to the nearest Line 5 platform, so both landed on the far one. The near platform's real stairs run from Line 1's west end over a small deck and down a dark flight that piece extraction misses. That link now goes explicitly to `L5-high` (snaps 3.3 m and 5.9 m). Lesson: when a line has two side platforms, `line:<n>` can miss one; a check of all 17 models for lift-only platforms found no others. Exit times are unchanged because the router uses each line's fastest platform.

**Router:** `exit_times.json` now uses 16 walking graphs, giving 202 exit-and-line times, with 941 from the CRTM estimate.

## Five more: Atocha, Legazpi, Pacífico, Callao, Tribunal (2026-10-22)

**Why these five:** Atocha (8th in 2025) and Legazpi (9th) are the only unmodelled stations in Metro's 2025 top ten by entries. Pacífico was 10th in 2024. Callao and Tribunal have no published station figures; I chose them for the lines they join (L3/L5, the 3rd and 4th busiest lines in 2025, and L1/L10, the two busiest). Sources: [Comunidad de Madrid, 2025 record](https://www.comunidad.madrid/node/107917) and the [Metro de Madrid 2024 release](https://www.metromadrid.es/es/nota-de-prensa/2025-01-16/la-comunidad-de-madrid-bate-el-record-historico-de-usuarios-de-metro-con-mas-de-715-millones-de-viajes-en-2024-un-incremento-del-8-respecto-al-ano-anterior).

Each was authored from Albert's drawing in parallel, then I checked it against the overlay. Every station is 100% connected, with each line's platform count matching CRTM's. No platform and no line change needs a lift; `tests/test_station_graphs.py` now checks this for every graph.

| Station | Lines | Depth source | Main caveat |
|---|---|---|---|
| Atocha | 1 + Cercanías (5 platforms) | **BOE, 8 May 2008** (Atocha complex cotas): hall −4, L1 and Cercanías vestibule −9, Cercanías platforms −17 m | Cercanías rows sit 35–45 m south of OSM's (Albert spreads them); the escalator tops are moved about 14 m. Line 1's single straight track left the tilt free, so an OSM Cercanías platform end was added as a control point |
| Legazpi | 3, 6 | None: rails and stair slopes (L3 −5.3, L6 −20.1 m) | Beata vestibule at −1.1 m looks shallow. The platform strips from the rails were 4–5 m off, so the platforms are drawn floors |
| Pacífico | 1, 6 (3 L6 platforms) | None: drawing fit (L1 −7.2, L6 −17.7 m) | Albert's two lift shafts are 50–60% taller than the rails allow, so they're unweighted. The two halls are joined by a 3.5 m ramp |
| Callao | 3, 5 | **Assumed** L3 −9 m, the UPM-thesis average for 1919–44 stations (the drawing alone gave −77 m); L5 then −21.7 m | Several hidden lift feet; the dark flight between L5's platforms is modelled level |
| Tribunal | 1, 10 | None: drawing fit (L1 −16.7, L10 −43.1 m) | The flights from L1's platforms down to the under-track passage are assumed (not drawn). Platforms come out ~15% long. Every flight is timed as stairs |

**Walking times (stairs only):** Callao L3 ↔ L5 117–195 s; Legazpi L3 ↔ L6 84–139 s; Pacífico L1 ↔ L6 98–142 s; Tribunal L1 → L10 123–147 s; Atocha L1 ↔ Cercanías 130–220 s. Street → deep line: Callao L5 2–4 min; Tribunal L10 about 4 min.

**Builder limits met (no code changed):**
- `platform_sets` take only whole pieces.
- Rail-side platform strips can be several metres off in stretched drawings.
- Dark (underside) flights aren't extracted as pieces, so they need explicit px links.

**Router:** `exit_times.json` now uses 21 walking graphs, giving 241 exit-and-line times, with 902 from the CRTM estimate.

## Five more: Méndez Álvaro, Manuel Becerra, Bilbao, Oporto, Embajadores–Acacias (2026-10-23)

**Why these five:** Metro publishes station ridership only for its top ten, all of which are now modelled. I picked these by the lines they join, weighted by 2025 line ridership (L1 112.7M, L10 91.6M, L3 83M, L5 82.5M; L6 is normally the busiest), and by their Cercanías links. Méndez Álvaro has two Cercanías levels and the Estación Sur coach station. Embajadores–Acacias is drawn by Albert as one station, which gives the router's missing L3/C-5 ↔ L5 passage a model.

Every station is 100% connected, with each line's platform count matching CRTM's. No platform and no line change needs a lift.

| Station | Lines | Depth source | Main caveat |
|---|---|---|---|
| Méndez Álvaro | 6 + Cercanías (Pasillo Verde at −0.5 m, C-5) | Renfe: Pasillo Verde platforms at the surface. Line 6 **assumed** −21.5 m (era average; the drawing gives −45 m) | Line 6 platforms 14–20 m from CRTM's points and ~122 m long; C-5 at −4.75 m is doubtful; the straight L6 track leaves the tilt free (one OSM control point added) |
| Manuel Becerra | 2, 6 (3 L6 platforms) | **All assumed**: Albert's usual 2.08× depth stretch for L6 (−25.4 m), era average −9 m for L2 (the drawing alone puts L2 above the street) | Platforms long (L6 ~157 m vs 115 m), so the long L2 ↔ L6 change (191–241 s) probably runs high |
| Bilbao | 1, 4 | Drawing: lifts, rails and slopes agree to ~1 m (L4 −9.1, L1 −12.2 m) | The hall → L1 west-end stair is assumed (hidden behind the lift shafts); the dark flight across L1's tracks is modelled level |
| Oporto | 5, 6 (3 L6 platforms) | Drawing (L5 −8.3, L6 −23.2 m) | The climb over L6's track ends isn't drawn, so side-platform times may be 10–15 s short; L6 platforms ~130 m |
| Embajadores–Acacias | 3, 5 + Cercanías C-5 | Drawing, tilt checked against three OSM level runs (within ~6 m) | One graph for two CRTM stations: `scripts/drawings/embajadores.station.json` adds Acacias' entrance and platforms so the builder can name them. "Acceso RENFE Embajadores" (CRTM level −3) is kept as a street entrance: OSM has one 10 m away |

**Walking times (stairs only):**
- Changes: Bilbao L1 ↔ L4 70–110 s; Oporto L5 ↔ L6 129–187 s; Méndez Álvaro L6 ↔ C-5 69–112 s and L6 ↔ Pasillo Verde 110–145 s; Manuel Becerra L2 ↔ L6 191–241 s; Embajadores L3 ↔ L5 229–307 s and L3 ↔ C-5 101–189 s.
- Street → platform: Embajadores L3 37–63 s; Acacias L5 72–81 s.

**Builder limits met (no code changed):**
- `platform_sets` for line "C" raise a KeyError in `track_colour` even when the colour is configured.
- Graph entrance names come only from the station file.
- The fitter drops tracks more than 220 m from the origin.
- A floor at exactly 0 m counts as street.
- A single straight track leaves the view's tilt free.

**Router:** `exit_times.json` now uses 27 walking-graph station keys (EMBAJADORES and ACACIAS share one graph), giving 273 exit-and-line times, with 870 from the CRTM estimate. CRTM's `ficticio` link points remain in the table but are never used: `network.LINK_MARKERS` filters them out of the router's exits.

## Twenty more stations (2026-10-23)

**Why these twenty:** they are every remaining Metro–Metro interchange (Las Tablas aside), the Metro–Metro Ligero interchanges at Pinar de Chamartín and Colonia Jardín, and the busiest remaining Metro–Cercanías links (Aluche, Laguna, Pirámides, El Casar, Aeropuerto T4). Without station ridership beyond the top ten, I ordered them by the lines they join. They were authored in parallel from Albert's drawings, then I checked each overlay.

Every station is 100% connected, with each Metro line's platform count matching CRTM's. No platform and no line change needs a lift (`tests/test_station_graphs.py`).

**Depth sources:**
- **Real:** Guzmán el Bueno (Line 6 −46 m, Comunidad de Madrid 1994 book p. 60); Pirámides (Line 5 −21 m and both vestibules, Comunidad de Madrid page on the 1999 Cercanías link); El Casar (Line 3 −14 m, Comunidad de Madrid).
- **Assumed** (the drawing alone was implausible): Canal, Mar de Cristal, Ventas, Sainz de Baranda, Gregorio Marañón, Colonia Jardín, Pinar de Chamartín, and Puerta del Sur's Line 12.
- **From the drawing alone:** the rest.

| Station | Notes |
|---|---|
| Canal | Depths assumed: Line 7 at −21.5 m (1945–95 era average; the drawing alone gives −48 m for a cut-and-cover station), which puts Line 2 at −10 m. The Line 2 east ↔ Line 7 change goes back up through the hall. |
| Mar de Cristal | Depths assumed (described as 'muy superficial'; the drawing alone gives L8 −48 m): L8 −20.2 m from Albert's usual depth stretch. No under-track passage is drawn, so the Line 4 east ↔ Line 8 change goes through the hall and may run long. |
| Ventas | Depths assumed: Line 5 −11 m (reached by a ramp from a shallow hall), Line 2 −9 m (1919–44 era average). The two 'Plaza de Toros' entrances are placed by position. |
| Sainz de Baranda | Depths assumed: Line 6 at −18 m (low end of the 1945–95 range; the drawing alone gives −42 m), Line 9 then −24.8 m. Platforms come out long (~130 m), so street → Line 9 (up to ~5 min) probably runs high. Short flights to Line 6 placed from small dark wedges. |
| Casa de Campo | Cross-platform interchange: Line 5's terminal track runs between Line 10's two, so L5 ↔ L10 on the same platform is 0 s. Depth (platforms −31.6 m) from the drawing alone and doubtful; a shallower reading (~−15 m) breaks the lift shafts. Platforms come out ~160 m long. |
| Guzmán el Bueno | Line 6 at −46 m from the Comunidad de Madrid's 1994 book (p. 60); Line 7 above it at −29 m, as OSM has. The west entrances (Los Vascos, Reina Victoria pares) reach Line 7 only along the whole of Line 6: 8–9 min, partly because platforms come out 10–25% long. The corridor under Line 7's tracks is added from OSM. |
| Pueblo Nuevo | Depths from the drawing (street and Line 7 lifts, rails and stairs): Line 5 −16.6 m, Line 7 −27.6 m. The flight from Line 7's central platform up to the distributor is assumed (hidden; the drawing's flow arrow points to it). |
| Aeropuerto T4 | Line 8 and the Cercanías C-1/C-10 island side by side under Terminal 4. The station hall is taken as the terminal floor (−0.45 m); the drawing's other terminal accesses aren't modelled. Line 8 sits 16–17 m from CRTM's points, which look wrong (between the Metro and Cercanías tracks); it fits OSM's tracks. |
| San Bernardo | Shallow: depths from the drawing (Line 4 −6.6 m, Line 2 −9.5 m; Wikipedia agrees Line 4 is the shallower). Line 4's platforms are only the drawn west pieces (~31 m); the part under the Carranza galleries may really be platform too. |
| Pirámides | Real depths from the Comunidad de Madrid page on the 1999 Metro–Cercanías link: Line 5 −21 m, Metro vestibule −11 m, RENFE vestibule −5.9 m. Includes the Cercanías platforms (line C). The RENFE vestibule isn't drawn, so it is a small hand-drawn floor. |
| Núñez de Balboa | Depths from the drawing (stair slopes and Line 9's rails agree): Line 5 −19.5 m, Line 9 −40.9 m. A very long passage joins the lines (L5 ↔ L9 3–4 min). The plaza entrance's stair top sits ~6 m below the fitted street, so the Line 9 end may be up to ~6 m too deep. |
| Goya | Depths from the drawing, held by three street-lift shafts: Line 2 −7.6 m, Line 4 −15.6 m. CRTM's 'Centro Comercial' entrance is left out (its point is ~200 m from the drawn department-store access). |
| Gregorio Marañón | Depths assumed: Line 7 −16 m (post-1995 average; the drawing alone gives −6.4 m), Line 10 −12.2 m. Near-side platforms sit 5–13 m from CRTM's points. No direct stairs join the two far platforms, so that change takes ~139 s; the others 24–48 s. |
| Príncipe de Vergara | Depths from the drawing (two street-lift shafts, rails, stairs): Line 2 −5.7 m (shallow for 1924), Line 9 −20.6 m. Line 2 platforms come out ~68 m against OSM's 90 m. The foot of Line 9's far-platform lift is hidden (13 m passage). |
| Aluche | Line 5 is on a viaduct (+8.9 m) over the vestibules; Cercanías C-5 below at −15.7 m (depths from the drawing). The builder was changed so an elevated platform isn't taken for street. C-5 runs ~27° off OSM's bearing, so its platforms sit 4–20 m from OSM's. |
| Puerta del Sur | Line 10 −15.7 m from the drawing; Line 12 ASSUMED −24 m (its rails alone put it <1 m below Line 10, which it crosses under). Line 12's platforms are drawn only at their ends; the hidden middle is filled along the rails. |
| Colonia Jardín | Line 10 ASSUMED −22 m (Albert's usual depth stretch; the drawing alone gives −39.5 m). Metro Ligero ML2/ML3 platforms are included, but sit 24–40 m north of OSM's: a single straight track left the view's tilt to judgement. |
| Laguna | Depths from the drawing: Line 6 −22.6 m, Cercanías C-5 −26.2 m. Placement is weak: C-5 sits 20–36 m from OSM's tunnel (17° off), and two of Line 6's three platforms are 10–14 m from CRTM's points. Platforms come out long (130–143 m). |
| El Casar | Line 3 at −14 m (Comunidad de Madrid); Cercanías C-3 at grade (−0.5 m, per OSM's level tags); Line 12 −10.4 m from the drawing. Line 3's platforms sit 30–43 m from CRTM's points, which are themselves ~20 m off OSM. The L3/L12 passage under the Cercanías is hidden and modelled as a slope. |
| Pinar de Chamartín | Terminus for Lines 1 and 4 sharing a central platform (0 s change), with Metro Ligero ML1 above the hall. Depths ASSUMED (Albert's usual depth stretch; the drawing alone gives −42.6 m): platforms −22.3 m. CRTM's tracks disagreed with the drawing and OSM, so OSM's axis was used. Platforms come out ~68 m, probably short. |

**Builder change (Aluche):** the walking-graph builder used to count every point above −0.25 m as street, so Aluche's viaduct platform (+8.9 m) became "street".
- Now only points within the tolerance either side of 0 count.
- For hand-authored stations, a stair or escalator sample counts only near a listed entrance top (`street_points`), so a flight passing street level on its way up to a viaduct makes no fake exit. Street-level floors still count (Moncloa's interchange building).
- Every other authored station was rebuilt and compared: all 33 identical (0.0 s on every route). Moncloa lost 12 stair samples from its street set, with no route changing by more than 0.5 s.
- Albert's glTF stations are unaffected: their highest walkable points (+0.9 m) are within their 1.5 m tolerance.

**Builder limits met again (no code changed):**
- `track_colour` raises a KeyError for line "C" or "ML…" tracks, so stand-in line keys were used in a few `scripts/drawings/*.station.json` calibration files. They feed only the fit, not the outputs.
- A single straight track leaves the tilt free, which is the main cause of the weak placements (Laguna, Colonia Jardín, Méndez Álvaro).
- The fitter drops tracks more than 220 m from the origin.

**Router:** `exit_times.json` now uses 47 walking-graph station keys, giving 411 exit-and-line times, with 732 from the CRTM estimate.

## Line 7 batch, 2026-10-28

**What:** the 26 Line 7 stations that had no walking graph, so every Line 7 station now has one: the west end (Pitis to Valdezarza, 7), the centre (Francos Rodríguez to Barrio de la Concepción, 6), the east (Ascao to Estadio Metropolitano, 6) and MetroEste, 7B (Barrio del Puerto to Hospital del Henares, 7). Four workers hand-authored them in parallel from Albert's drawings, the same way as the earlier stations (`scripts/authored/<station>.json`, `scripts/drawings/<station>.json`). I checked each overlay, then integrated them in one go.

**Registered in:** `GRAPHS` in `scripts/build_exit_times.py` (all 26 keys resolve to network stations), `frontend/lab/stations.json`, and copies of the five lab files per station plus `stations.json` in `web/public/lab` (the web build copies them to `web/dist/lab`).

**Method notes:**
- Pitis and Coslada Central include their Cercanías platforms (line C), so they get Line 7 ↔ Cercanías changes. Coslada Central's Renfe street accesses are left out: 2 of CRTM's 5 Line 7 exits have graph times, the other 3 keep the CRTM estimate.
- Most of Line 7 is a single straight track through the station, which leaves the drawing's view fit free along it. Those fits needed control points: platform ends assumed to be 115 m apart (90 m on MetroEste), centred on CRTM's platform point.
- Estadio Metropolitano is the terminus of both sections, Line 7 from Pitis (CRTM branch 7a) and 7B from Hospital del Henares (7b), with a cross-platform change on the central island. Its graph has one platform per face, both line "7" (as the network has it): `L7-C` (north-east face, Line 7) and `L7B-C` (south-west face, 7B). The side platforms face out-of-service tracks and are plain floors.

**Estadio Metropolitano decision:**
- **Carriage hints:** `build_carriage_hints.py` treated a terminus as "mean over the line's platforms", which would mix the two faces. It now uses each section's own face, from `SECTION_PLATFORMS` (CRTM branch → platform ids, read off the drawing): arrivals from Pitis (7a/2) use `L7-C` only, and arrivals from Hospital del Henares (7b/1) use `L7B-C` only. A station on two sections of a line that isn't listed gets no rows for that line, rather than mixed ones. Tres Olivos and Puerta de Arganda are the cases still to come. CRTM's own platform points here couldn't decide the faces: point 773, which 7B arrives at, is nearer `L7-C`.
- **Exit times:** not per section. `exit_times.json` is keyed by line, and the router doesn't say which section it arrives on, so the exit time is the faster face's, Line 7's (`L7-C`). Arriving on 7B takes about 27 s more to every exit, through the gates: Estadio Metropolitano entrance 113 s against 86 s.

**Counts, before → after:**
- `exit_times.json`: 47 → 73 stations with walking graphs; exit-and-line times from graphs 503 → 575, from the CRTM estimate 748 → 681; line changes from graphs 182 → 186.
- `carriage_hints.json`: 46 → 72 graph stations, 166 → 216 directions, 1360 → 1492 graph rows (1194 → 1290 advised). Estimates: 195 → 169 stations considered, 1009 → 874 rows (439 → 399 advised). The 26 stations' 135 estimated rows, 40 of them advised, are replaced by their graph rows.
- The 46 earlier graph stations' rows are unchanged, and so are the other stations' estimates.
- 20 of the 26 get advised hints. The 19 on Line 7 proper all do: a car at most of them; zone only at Las Musas and Estadio Metropolitano. Coslada Central gets 7B zone advice towards Estadio Metropolitano. The other six MetroEste stations get rows but no advice: 7B runs 3-car trains (54 m) on 90 m platforms, so where they stop is unknown, and the best position saves only 6–16 s.

**Doubts:**
- **No published depths:** every depth in the batch is assumed, read from the drawing at Albert's usual depth stretch or set by judgement.
- **Control points:** the single-track view fits rest on the assumed 115 m (90 m) platforms centred on CRTM's points.
- **Estadio Metropolitano** is the weakest station: there is no street reference in the drawing, and its placement rests on one control point.
- **Hospital del Henares:** its entrances fit only to within about 14 m (CRTM's stairs and lift are 55 m apart, against about 25 m drawn).
- **Barrio del Puerto:** the street lift's shaft is unsure, read from a shaft standing in the hall's void.
- **Cartagena:** its Line 7 depth of −33 m is a compromise ('profunda'; Avenida de América's Line 7 is at −39.5 m).
- **Francos Rodríguez** may be deeper: Albert tags it 'profunda', and the drawing alone gives −45 m against the −17.9 m used.

| Station | Notes |
|---|---|
| Pitis | Line 7's terminus, with the Cercanías platforms reached through the Renfe underpass (taken from OSM). Depths assumed from the drawing's lifts and stairs (no published figure): street hall −7.7 m, Metro hall −12.4 m, Line 7 −18.4 m, Cercanías −2 m. The drawing is not one parallel view, so the Renfe side is the weakest part. |
| Arroyofresno | Depths assumed (Albert's usual depth stretch; no published figure): hall −9.4 m, Line 7 −14.9 m. The hall-to-platform lift was left out of the plan fit. |
| Lacoma | Depths assumed (Albert's usual depth stretch; no published figure): hall −11.3 m, Line 7 −16.8 m. The flight down to the far platform is hidden in the drawing and placed by judgement. |
| Avenida de la Ilustración | Deep station; depths assumed from the drawing's lifts and stairs (no published figure): hall −25.6 m, Line 7 −31.8 m. The plan fit is steeper than usual, and flight 26 was left out of it. |
| Peñagrande | Depths assumed (Albert's usual depth stretch; no published figure): hall −6.8 m, Line 7 −15.2 m. The flights down to the far platform are hidden in the drawing and placed by judgement. |
| Antonio Machado | Depths assumed (no published figure): hall −7.5 m, Line 7 −13.0 m. The far platform's lift foot is hidden in the drawing and placed by judgement. |
| Valdezarza | Depths assumed (Albert's usual depth stretch; no published figure): hall −20.9 m, Line 7 −26.7 m. The east entrances sit 12–15 m off CRTM's points, joined to them by level passages. |
| Francos Rodríguez | Depth assumed: Line 7 −17.9 m from Albert's usual 2.08× depth stretch (the drawing alone gives −45 m; Albert tags it 'profunda', so it may be deeper). A mezzanine bridges the tracks 8 m above the platforms; the Moguer stair is at OSM's point (CRTM's is 29 m off, across the tracks). |
| Islas Filipinas | Depth assumed: Line 7 −16 m (post-1995 average; Albert's stretch gives −12.4 m, too low for the mezzanine to clear the trains). *Superseded 2026-11: Line 7 −22.5 m from published figures (see Depth validation).* The north platform comes out 89 m: its west end is hidden under the mezzanine. The back lift's foot is hidden and placed by judgement. |
| Alonso Cano | Depth assumed: Line 7 −17.9 m (1998 cut-and-cover extension; the mezzanine over the tracks needs at least ~17 m). Entrances fitted at OSM's points, 10–19 m from CRTM's, which bring the platforms from 160 m to 118 m; OSM's platforms sit 0.6 m (median) from the authored ones. |
| Cartagena | No lifts. Depth assumed: Line 7 −33 m ('profunda'; Avenida de América's Line 7 is at −39.5 m), reached by three long flights under the vestibule. Placed with CRTM's platform point as a control point; platforms 106 m. |
| Parque de las Avenidas | No lifts. Depth assumed: Line 7 −15 m from Albert's usual depth stretch. The plan scale rests on two control points that assume 115 m platforms around CRTM's platform point; without them the platforms came out ~165 m. |
| Barrio de la Concepción | Depth assumed: Line 7 −23.1 m from Albert's usual depth stretch. Everything is at the platforms' east end; the vestibule is pinned just above the mezzanine, so the Martínez Villergas stair is one long flight. Plan scale from two control points assuming 115 m platforms. |
| Ascao | Depths from the drawing alone (no published figure): vestibule −15.7 m, mezzanine over the tracks −25.8 m, platforms −30.3 m. One entrance, no lift. Line 7's straight track left the scale free, so the platform ends were placed by assumption (115 m, centred between CRTM's and OSM's points). |
| García Noblejas | Depths from the drawing alone: vestibules −5.5 to −6 m, platforms −23.3 m. A vestibule at each end, each with a corridor over the tracks and flights to both side platforms. No lift. |
| Simancas | Depths from the drawing (platforms −20.2 m); the west vestibule (−7 m) and Zaratán corridor (−5.5 m) pinned so both west entrance flights run at a standard slope. OSM's tunnel and stop nodes here are a crude straight line 30–58 m off; CRTM's points agree within 4 m. No lift. |
| San Blas | Depths from the drawing (vestibule −8.1 m, platforms −18.8 m); the mezzanine over the tracks is assumed at −14 m (the drawing alone leaves it too low to clear a train). Platform ends placed by assumption (115 m, centred on CRTM's points); they come out ~130 m. No lift. |
| Las Musas | Depths from the drawing alone: vestibule −4.2 m, mezzanine −10.9 m, platforms −21.7 m. CRTM's track data stops at the station, so only the Pitis half of the rails was fitted. CRTM's impares entrance name has a leading space, kept. No lift. |
| Estadio Metropolitano | Terminus of Line 7 and 7B on one central platform (Line 7 north-east face, 7B south-west face, gates between); the side platforms face out-of-service tracks and are plain floors. Depths assumed (vestibule −6 m, platforms −12.1 m). The view's tilt and scale were set with an assumed control point; placement is weak. Estocolmo is drawn exit only. |
| Barrio del Puerto | MetroEste (7b). Depths from the drawing (no published figure): hall −7.8 m, platforms −15.3 m. The street lift's foot is read from a shaft standing in the hall's void; the north platform's part under the hall is hidden. |
| Coslada Central | MetroEste (7b) with the Renfe link: the Metro unpaid hall leads through the Renfe gates and a flight up to the west Cercanías platform (at grade). The far Cercanías platform (behind a hidden underpass) and Renfe's own street accesses are left out. Depths assumed from Albert's usual stretch (platforms −11.2 m); the Cercanías platform sits ~20 m from OSM's. |
| La Rambla | MetroEste (7b). Platforms placed as 90 m centred on CRTM's points (control points); depths from the drawing: hall −5.4 m, platforms −11.9 m. |
| San Fernando | MetroEste (7b), with a mezzanine over the tracks. Platforms come out 72–83 m (90 m built): the drawing's scale is set by its two entrances. Depths assumed (2.3× stretch): platforms −15.2 m. |
| Jarama | MetroEste (7b). Platforms placed as 90 m centred on CRTM's points; depths from the drawing: hall −5.3 m, platforms −11.6 m. |
| Henares | MetroEste (7b). Platforms placed as 90 m centred on CRTM's points; depths from the drawing: hall −6.6 m, platforms −13.4 m. |
| Hospital del Henares | MetroEste (7b) terminus; only the south track is in regular service, the north platform is modelled but normally unused. Weak placement: CRTM's stairs entrance is 55 m from its lift against ~25 m drawn (entrances fit within ~14 m). Depths assumed (2.3× stretch): platforms −15.1 m. |

## Line 12 batch, 2026-10-28

**What:** the 26 Line 12 (MetroSur) stations that had no walking graph, so with El Casar and Puerta del Sur every Line 12 station now has one: 12A (Parque de Lisboa to Hospital de Móstoles, 7), 12B (Manuela Malasaña to Arroyo Culebro, 7), 12C (Conservatorio to El Bercial, 6) and 12D (El Carrascal to San Nicasio, 6). Four workers hand-authored them in parallel from Albert's drawings, the same way as Line 7 (`scripts/authored/<station>.json`, `scripts/drawings/<station>.json`), and they were integrated in one go.

**Registered in:** `GRAPHS` in `scripts/build_exit_times.py` (all 26 keys resolve to network stations, and every station's graph, lab, authoring and pieces files exist), `frontend/lab/stations.json`, and copies of the five lab files per station plus `stations.json` in `web/public/lab` (the web build copies them to `web/dist/lab`). The six Line 9 centre stations built the same day (Pío XII to Vinateros) were registered later, in the Line 9 batch below.

**Method notes:**
- MetroSur platforms are 115 m long and 4–4.3 m wide (Comunidad de Madrid). Most stations have one straight track and one vestibule at an end of the platforms, which leaves the drawing's view fit free along the track, so the plan scale comes from control points: the drawn platform ends placed 115 m apart, relative to the street lift. Where only two control points let the fit settle on the view turned 180°, as at Pradillo, a row of points along the platform was used.
- Depths: none is published. Most come from the drawing's lifts and stair slopes, used only as depths ("remap": with the rails in the fit, the drawing's depth scale comes out different). At Móstoles Central and Pradillo the drawing alone gives implausible depths (−40 m and −34.5 m), so Albert's usual 2.08× depth stretch is assumed instead.
- Five stations have the Renfe link and a Cercanías platform (line "C"), like Coslada Central and Pitis: Alcorcón Central and Móstoles Central (both Cercanías platforms), and Fuenlabrada Central, Getafe Central and Leganés Central (the one beside the Metro; the others, behind underpasses hidden in the drawing, are left out, with Renfe's own street accesses). Fuenlabrada Central's Paseo de Roma and Ascensor exterior RENFE keep the CRTM estimate. CRTM's "Correspondencia RENFE" point at each of the five is the internal Renfe link, not a street exit, so it is not in the graphs and keeps the CRTM estimate.
- 12B's lift links include level passages of 8–19 m from the lift to the hall, so lift times run 5–15 s longer than a lift alone.

**Special cases:**
- **San Nicasio: walking times, no carriage hints.** As drawn (north up), the platforms run south-east from the vestibule, but CRTM's and OSM's platform points are about 60 m beyond its north-west side. Walking times are about the same either way, but carriage advice could favour the wrong end of the train. `build_carriage_hints.py` lists it in `NO_HINTS`: no rows from the graph, and, because it is a graph station, no estimate either (`tests/test_carriage.py::test_no_hints_station_gets_neither_graph_rows_nor_an_estimate`). Remove it from `NO_HINTS` once its direction is checked, on the platform or against another source.
- **Getafe Central: depths are deep and unverified.** The platforms are at −36.4 m (Renfe hall −19.0 m, Metro hall −27.5 m), read from the drawing's 30° flights at a 1.2–1.35× depth scale. The other stations used Albert's usual 2.1–2.4×, which here would give about half (platforms ~−18 m). Left as authored, so its exit times may run long. Its C-4 island is 12–15 m east of OSM's tracks.
- **Alonso de Mendoza: fitted turned 180°.** The fit is the reverse of Albert's own north arrow and 'sentit' labels: CRTM's and OSM's entrances, which agree within 6 m, are 70–80 m north of their platform points, and the two entrances' layout matches the drawing only this way round. A parallel view turned 180° draws the same picture, so only the labels are in doubt.

**Line 12 ↔ Cercanías changes** (from the graphs, without lifts; mean, with the range over platform pairs): Alcorcón Central 12→C 104 s (101–107), C→12 91 s (87–95); Móstoles Central 179 s (175–183), 158 s (152–165); Fuenlabrada Central 140 s (136–146), 124 s (120–128); Getafe Central 144 s (142–146), 125 s (122–127); Leganés Central 145 s (141–150), 129 s (124–134). At Fuenlabrada, Getafe and Leganés they are to the one Cercanías platform modelled.

**Counts, before → after:**
- `exit_times.json`: 73 → 99 stations with walking graphs; exit-and-line times from graphs 575 → 666, from the CRTM estimate 681 → 610 (71 Line 12 rows move to the graph, 20 are new Cercanías rows, 7 keep the estimate); line changes from graphs 186 → 196 (the five 12↔C pairs, both ways).
- `carriage_hints.json`: 72 → 97 graph stations with rows (San Nicasio is held back; Chamartín still has none), 216 → 266 directions, 1492 → 1636 graph rows (1290 → 1299 advised). Estimates: 169 → 143 stations considered, 874 → 720 rows (399 → 399 advised). The 26 stations' 154 estimated rows, none of them advised (short trains), are replaced by 144 graph rows, 9 of them advised.
- The 73 earlier graph stations' rows are unchanged in both tables, and so are the other stations' exit times and estimates.
- **Carriage advice: 2 of the 26.** Line 12 runs 3-car trains (54 m) on 115 m platforms, so where they stop is not known: the train slides over 66–74 m of platform, and a zone is named only where it holds at every placement. Manuela Malasaña gets 4 advised rows (both directions, the end by the hall, 24 s). Móstoles Central gets 5, arriving from Pradillo (front, 32 s). At the other 23 the stairs come down within reach of the train at some placement, so no zone holds everywhere and the least saving is 2–13 s, under the 20 s threshold. They have rows but no advice. San Nicasio has no rows.

**Doubts:**
- **No published depths:** every depth in the batch is read from the drawing or assumed.
- **Control points:** most plan scales rest on the assumed 115 m platforms. At several stations CRTM's platform points then sit well off the drawn platform centre: 44 m at Julián Besteiro, 40 m at Leganés Central, 15 m at El Carrascal; 74–77% of the way along at Juan de la Cierva and El Bercial, 26% at Conservatorio.
- **Móstoles Central** is the least certain station: all its depths are assumed, and it rests on a reading of a complex drawing.
- **Getafe Central's** depths (above); **San Nicasio's** placement (above).
- **Hospital de Fuenlabrada:** the drawn hall sits 17–20 m south-west of CRTM's entrances, so the Universidad times may run 20–40 s long.

| Station | Notes |
|---|---|
| Parque de Lisboa | MetroSur, with a bridge over the tracks at the vestibule's east end. Depths from the drawing alone (no published figure): hall −3.4 m, platforms −12.8 m. Plan scale from control points assuming 115 m platforms; the Avda. de Leganés flight is drawn cut short and left out of the fit. |
| Alcorcón Central | MetroSur with the Renfe link: the Cercanías C-5 at street level, its two platforms behind Renfe gates, reached from the Metro vestibule by one flight up to the south walkway and by a passage under the tracks to the Renfe north hall (hidden in the drawing, laid out from OSM's level −1 corridors). Depths from the drawing's lifts and flights (no published figure): vestibule −6.3 m, platforms −12.0 m; Cercanías assumed −0.5 m (OSM level 0). |
| Parque Oeste | MetroSur. Depths from the drawing's lifts and stair slopes alone (no published figure), remapped onto the plan fit: hall −9.3 m, platforms −18.6 m. Plan scale from control points assuming 115 m platforms. |
| Universidad Rey Juan Carlos | MetroSur, running north-south here. Depths from the drawing's lifts and stair slopes alone (no published figure), remapped onto the plan fit: hall −10.0 m, platforms −19.9 m. Plan scale from control points assuming 115 m platforms. |
| Móstoles Central | MetroSur beside the Cercanías C-5: both Cercanías platforms open at about street level onto the Renfe halls, joined to the Metro by a passage under the tracks (hidden in the drawing). Depths ALL ASSUMED (Albert's usual 2.08× depth stretch; the drawing alone gives −40 m): platforms −19.3 m, vestibule −9.6 m, passage −2.7 m, Cercanías −0.5 m. The least certain station of the batch, a reading of a complex drawing; the drawn platforms (143 m) are cut to 115 m. |
| Pradillo | MetroSur, with a bridge over the tracks. Depths ASSUMED (Albert's usual 2.08× depth stretch; the drawing alone gives −34.5 m): hall −9.8 m, bridge −16.7 m, platforms −23.7 m. Plan scale from control points along a 115 m platform. |
| Hospital de Móstoles | MetroSur. Depths from the drawing's lifts and stair slopes alone (no published figure), remapped onto the plan fit: hall −5.8 m, platforms −12.5 m. Plan scale from control points along a 115 m platform. |
| Manuela Malasaña | MetroSur. Platforms placed as 115 m from the drawing relative to the street lift (control points); depths from the drawing: hall −6.9 m, platforms −13.6 m. |
| Loranca | MetroSur, with a bridge over the tracks. Platforms placed as 115 m (control points); depths from the drawing: hall −5.9 m, platforms −12.3 m. |
| Hospital de Fuenlabrada | MetroSur, with a long unpaid corridor to the Universidad entrance. Depths ASSUMED (2.3x stretch): hall −6.4 m, platforms −13.2 m. The drawn hall sits ~17–20 m south-west of CRTM's entrances, so Universidad times may run long. |
| Parque Europa | MetroSur. Platforms placed as 115 m (control points); depths from the drawing: hall −7.9 m, platforms −14.8 m. |
| Fuenlabrada Central | MetroSur with the Renfe link: Pº de la Estación and the Metro hall reach the Renfe underpass and a flight up to the Cercanías platform beside the Metro (at grade). The other two Cercanías platforms and Renfe's own accesses (behind a hidden underpass) are left out. Depths ASSUMED (2.3x stretch): hall −11.6 m, platforms −18.7 m; the north platform's flight foot is hidden and assumed. |
| Parque de los Estados | MetroSur. Platforms placed as 115 m (control points); depths from the drawing: hall −6.6 m, platforms −13.4 m. |
| Arroyo Culebro | MetroSur. Platforms placed as 115 m (control points); depths from the drawing: hall −6.8 m, platforms −12.1 m. |
| Conservatorio | Depths from the drawing (no published figure): hall −7.4 m, platforms −14.4 m. Platforms placed from the street lift and a 115 m length; CRTM's platform points sit inside them, 26% from the south-west end. |
| Alonso de Mendoza | Fitted turned 180° against Albert's own north arrow and 'sentit' labels (read with north to the left): CRTM and OSM agree with the fit, which puts the hall at the platforms' north end. Depths from the drawing: hall −10.6 m, platforms −18.4 m. |
| Getafe Central | Line 12 plus the Renfe link: street-level concourse, two flights down to the Renfe hall and the C-4 island platform, one flight down to the Metro hall. Depths from 30° flights are DEEP and unverified: Renfe hall −19.0 m, Metro hall −27.5 m, platforms −36.4 m, read at a 1.2–1.35× depth scale; Albert's usual 2.1–2.4× stretch would give about half (platforms ~−18 m). No lift is drawn between the Renfe and Metro halls. The C-4 island's position is weak (12–15 m east of OSM's tracks). |
| Juan de la Cierva | Depths from the drawing: hall −9.3 m, platforms −16.3 m. Platforms placed from the street lift and a 115 m length; CRTM's platform points sit inside them, 77% along. |
| Los Espartales | Depths from the drawing: hall −6.6 m, platforms −11.8 m (5.2 m between them, a tight fit over the trains). A second flight to the north platform, hidden behind the bridge, is left out. |
| El Bercial | Vestibule at about street level (CRTM level 0), platforms −7.9 m from the drawing. With no street lift, the platforms are placed so CRTM's platform points sit 74% along, as at the other MetroSur stations; the access passage then lands on CRTM's vestibule point. |
| El Carrascal | MetroSur. Depths from the drawing (no published figure): hall −6.6 m, platforms −13.6 m. Placed by the three street accesses with the yaw pinned; CRTM's platform points sit 15 m west of the drawn platform centre. |
| Julián Besteiro | MetroSur. Depths from the drawing (no published figure): hall −7.8 m, platforms −15.8 m. The street flights are drawn short, so the platforms are placed as 115 m from the street lift; CRTM's platform points sit 44 m west of their centre. |
| Casa del Reloj | MetroSur, with a large paid hall over the tracks and two flights to each platform (one seen only through the hall's void). Depths from the drawing (no published figure): hall −7.0 m, platforms −14.0 m. |
| Hospital Severo Ochoa | MetroSur. Depths from the drawing (no published figure): hall −6.6 m, platforms −13.4 m. Placed by the three street accesses (platforms come out 114 m). |
| Leganés Central | MetroSur under the Cercanías C-5, with the Renfe link to the west Cercanías platform (Vías 2-4); the other Cercanías platforms, behind a hidden underpass, are left out, as are Renfe's own accesses. Depths from the drawing: underpass level −5.7 m, Metro hall −13.1 m, platforms −21.2 m. The flight to the east platform is assumed (only its top is drawn). Placed by the street accesses: the platforms sit 40 m north of CRTM's points. |
| San Nicasio | MetroSur. DOUBTFUL PLACEMENT: as drawn (north up) the platforms run south-east from the vestibule, but CRTM's and OSM's platform points are about 60 m beyond the vestibule's north-west side. Walking times are fine either way; no carriage hints until its direction is checked. Depths from the drawing: hall −6.8 m, platforms −12.1 m. |

## Line 9 batch, 2026-10-28

**What:** 22 of the 23 Line 9 stations that had no walking graph: 9A (Mirasierra to Duque de Pastrana, 6), 9B (Pío XII to Vinateros, 6), 9C (Artilleros to Puerta de Arganda, 5; San Cipriano not built) and 9D, the Arganda section (Rivas Urbanizaciones to Arganda del Rey, 5). Four workers hand-authored them in parallel from Albert's drawings, the same way as Lines 7 and 12 (`scripts/authored/<station>.json`, `scripts/drawings/<station>.json`), and they were integrated in one go. Every Line 9 station but San Cipriano now has a graph (28 of 29).

**Registered in:** `GRAPHS` in `scripts/build_exit_times.py` (all 22 keys resolve to network stations, and every station's graph, lab, authoring, pieces, authored and drawing files exist), `frontend/lab/stations.json`, and copies of the five lab files per station plus `stations.json` in `web/public/lab` (the web build copies them to `web/dist/lab`).

**San Cipriano is not built.** The worker couldn't read how the north platform is reached by stairs, and the drawing's flight depths don't fit one set of levels. CRTM's and OSM's entrances also disagree: "San Cipriano, impares" is 193 m apart between the two, "pares" 74 m. Only the CRTM station file (`frontend/lab/san-cipriano.json`) and the OSM extract are kept, for a retry. San Cipriano keeps the CRTM estimate (exit times) and its estimated carriage rows.

**Method notes:**
- Most of Line 9 between Mirasierra and Puerta de Arganda is a single straight track through the station, with a vestibule at one or both ends and a corridor or bridge over the tracks, as on Line 7. The view's yaw and scale were pinned with control points: 115 m platforms centred on CRTM's platform points, and yaw from square corridors or vestibule edges. Several stations have no lifts (Herrera Oria, Barrio del Pilar, Ventilla, Duque de Pastrana and the 9B stations Pío XII to Vinateros), so their depths come from the flights' slopes alone.
- **Cercanías:** Paco de Lucía (Mirasierra-Paco de Lucía) and Puerta de Arganda (Vicálvaro, C-2/C-7) include their Cercanías platforms (line "C"), like Pitis and Coslada Central, so they get Line 9 ↔ Cercanías changes and Cercanías exit rows. At Puerta de Arganda the vestibule's Renfe gates lead to an underpass with a flight and a lift up to each Cercanías platform in service; CRTM's 'Correspondencia RENFE' (level −1) is the internal Renfe link and keeps the CRTM estimate, as at Coslada Central.
- **The Arganda section (CRTM branch 9B)** runs short trains (`BRANCH_TRAINS` "9B": 3 cars, 54 m) on 115 m platforms: two stations in a cutting (Rivas Urbanizaciones, one island; Rivas Futura), two on viaducts with the hall under them (Rivas Vaciamadrid, La Poveda, platforms about +6 m) and the terminus Arganda del Rey (one island face in regular service). Arganda del Rey's fit uses `scripts/drawings/arganda-del-rey.station.json`, CRTM's track extended to the terminus, as El Casar does.
- **Depths:** none is published. The depth scale (drawing pixels per metre of depth, against the plan scale) differs a lot between batches, from 0.78× to 2.2× here; Line 9's are mostly 0.8–1.5×, where earlier batches mostly used Albert's usual 2.1–2.4× stretch. None was changed at integration (table below).

**Puerta de Arganda: a terminus shared by two sections.** Line 9 from Paco de Lucía (CRTM branch 9A) ends on the north-east track, between the side platform (`L9-S`) and the central platform's north-east face (`L9-C`). The Arganda section (9B) uses the south-west track, at the central platform's other face (`L9B-C`), with a cross-platform change, as at Estadio Metropolitano. Like Estadio Metropolitano, the network calls both "9".
- **Carriage hints:** `SECTION_PLATFORMS["PUERTA DE ARGANDA"] = {"9A": ["L9-S", "L9-C"], "9B": ["L9B-C"]}`, checked against the graph's platform ids, the authored file's face names and CRTM's branch keys (`itineraries()` gives 9A/1 Paco de Lucía → Puerta de Arganda and 9B/2 Arganda del Rey → Puerta de Arganda). `tests/test_carriage.py::test_puerta_de_arganda_per_section_faces` holds it. Arrivals from Vicálvaro (9A/1): car 2 of 6 (front) for both exits and for the Cercanías, saving 42–44 s, advised. In practice the hint uses `L9-C` only: the side platform is drawn 75 m long, under 75% of a 108 m train, so it is dropped as incomplete (the row's flag still says "mean over the line's platforms"). Arrivals from Arganda del Rey (9B/2): rear, saving 13 s, not advised (a 54 m train sliding over 65 m of platform).
- **Exit times:** not per section (the table is keyed by line). The graph's times are the faster face's.

**Line 9 ↔ Cercanías changes** (from the graphs, without lifts; mean, with the range over platform pairs): Paco de Lucía 9→C 163 s (147–179), C→9 142 s (126–159); Puerta de Arganda 9→C 140 s (128–162), C→9 124 s (113–144).

**Counts, before → after:**
- `exit_times.json`: 99 → 121 stations with walking graphs; exit-and-line times from graphs 666 → 719, from the CRTM estimate 610 → 561 (49 Line 9 rows move to the graph, 4 are new Cercanías rows, 4 keep the estimate: Puerta de Arganda's 'Terminal Autobús - RENFE' and 'Correspondencia RENFE', Rivas Futura's 'Marie Curie' and 'Ascensor exterior'); line changes from graphs 196 → 200 (the two 9↔C pairs, both ways). Over the 49 moved rows the graph is a median 6 s faster than the estimate (−44 s to +51 s), except Rivas Futura's Concepción Arenal, 80 → 254 s.
- `carriage_hints.json`: 97 → 119 graph stations with rows (San Nicasio is held back; Chamartín still has none), 266 → 308 directions, 1636 → 1726 graph rows (1299 → 1379 advised). Estimates: 143 → 121 stations considered, 720 → 625 rows (399 → 345 advised). The 22 stations' 95 estimated rows, 54 of them advised, are replaced by 90 graph rows, 80 of them advised.
- The 99 earlier graph stations' rows are unchanged in both tables (97 with hint rows), and so are the other stations' exit times and estimates.
- **Carriage advice: 19 of the 22.** The 16 stations on Line 9 proper from Mirasierra to Vicálvaro all get advice, a car at all of them: 74 of 75 rows advised (at Pavones, the rows towards Paco de Lucía save 20–21 s and one is under 20 s). Puerta de Arganda gets 3 advised rows (from Vicálvaro, above). **On the Arganda section, 2 of the 5 get advice**, zone only: Rivas Urbanizaciones (rear towards Arganda del Rey, front towards Puerta de Arganda, 33 s) and Arganda del Rey (front, 38 s). Rivas Futura, Rivas Vaciamadrid and La Poveda have rows but no advice: the 3-car train slides over 68–70 m of platform and the least saving is 12–13 s. Puerta de Arganda's 9B arrivals get no advice either.

**Doubts:**
- **San Cipriano** is not built (above).
- **Rivas Futura** is the weakest station. Only Concepción Arenal is linked, by OSM's footway along the east side to the plaza's Accés, which makes it 254 s (the CRTM estimate was 80 s). CRTM puts its Marie Curie and Ascensor exterior entrances about 230 m from anything drawn, so they are left out of the graph and keep the CRTM estimate (174 s and 177 s), which the router will now prefer. The plan scale comes from assumed 115 m platforms; the drawing's lifts and gates would suggest half that size.
- **Vinateros:** the depth is weakly held, ±5 m. With the rails the platforms come out at −20.8 m (a 0.80× depth scale), but the flights alone suggest −16 m (west) to −25 m (east).
- **Duque de Pastrana:** all depths are assumed. It has no lifts, and the flights alone don't fix the depth scale, so it uses 1.43×, the mean of the batch's other Line 9 drawings: vestibule −7.8 m, platforms −20.1 m.
- **Ventilla:** the yaw comes from the drawing's north arrow only. The flight to the south-west platform is hidden under the vestibule and its course is assumed.
- **Mirasierra:** the drawing puts the street lift and stairs much nearer the platforms than CRTM's entrance points. CRTM's street lift is about 50 m further east than drawn, so the walks start at CRTM's points, with a level passage at the bottom.
- **Puerta de Arganda:** the view is fitted on the Metro alone, with two control points; the Metro rails fit just as well turned 180°. The Cercanías side is not in the fit. Its depths are assumed: street level from the Cercanías rails at grade, then a 0.79× depth scale from the Metro rails and flights. *Superseded 2026-11: Line 9 −11 m from published evidence (see Depth validation).* CRTM's 'Terminal de Autobuses' and 'Terminal Autobús - RENFE' are 5 m apart with one drawn Accés, so the graph has one entrance, named after the first. The second keeps the CRTM estimate (116 s against the graph's 127 s), and the router picks it for trips ending there, without carriage advice. Giving the graph entrance both names would fix this.
- **Rivas Urbanizaciones:** the platform depth is assumed (−6.5 m, 6 m below the hall so the hall clears the far track; the drawing alone gives 3.7 m). The island is placed 22 m south-east of CRTM's platform points so the drawn hall sits on OSM's station building.
- **Rivas Vaciamadrid and La Poveda:** the passage under the viaduct to the far side is hidden in the drawing and assumed.

**Depth scales and platform depths** (depth scale = depth pixels per metre against the plan scale; earlier batches mostly 2.1–2.4×):

| Station | Depth scale | Platforms | From |
|---|---|---|---|
| Mirasierra | 1.47× | −29.1 m | lifts and five flights |
| Paco de Lucía | 1.41× | −18.8 m (Cercanías +5.9 m) | lifts and flights; street hall assumed −0.5 m |
| Herrera Oria | 1.37× | −30.3 m | flights only (no lifts) |
| Barrio del Pilar | 1.48× | −32.2 m | flights only (no lifts) |
| Ventilla | 0.78× | −21.8 m | flights only (no lifts) |
| Duque de Pastrana | 1.43× (assumed) | −20.1 m | the batch's mean (no lifts; flights don't fix it) |
| Pío XII | 1.33× | −21.5 m | rails and flights agree |
| Concha Espina | 1.29× | −26.0 m | flights (remapped) |
| Cruz del Rayo | 1.46× | −29.7 m | rails and flights |
| Ibiza | 2.0–2.2× | −22.7 m | rails and flights agree |
| Estrella | 1.12× | −19.8 m | rails and flights agree |
| Vinateros | 0.80× | −20.8 m (±5 m) | rails; flights disagree |
| Artilleros | 1.03× | −27.6 m | rails and flights agree |
| Pavones | 1.19× | −15.6 m | rails and four flights agree |
| Valdebernardo | 1.01× | −18.4 m | rails and seven flights agree |
| Vicálvaro | 1.41× | −20.7 m | rails and four flights agree |
| Puerta de Arganda | 0.79× | −20.9 m (Cercanías +1.0 m) | Metro rails and flights; all assumed |
| Rivas Urbanizaciones | 1.28× | −6.5 m | assumed (hall clearance) |
| Rivas Futura | 1.38× | −14.2 m | two flights and a lift |
| Rivas Vaciamadrid | 1.84× | +6.4 m (viaduct) | rails, a lift and a flight |
| La Poveda | 1.92× | +6.1 m (viaduct) | rails, a lift and a flight |
| Arganda del Rey | 1.29× | −10.5 m | two flights |

| Station | Notes |
|---|---|
| Mirasierra | Depths from the drawing's lifts and stairs (no published figure): vestibule −21.4 m, platforms −29.1 m, with two landings on the long street stairs. The drawing puts the street lift and stairs much nearer the platforms than CRTM's entrance points (CRTM's street lift is about 50 m further east); the walks start at CRTM's points, with a level passage at the bottom. |
| Paco de Lucía | Line 9's terminus beside the Mirasierra-Paco de Lucía Cercanías station, sharing its street hall (assumed −0.5 m; its way in is level). Depths from the drawing's lifts and stairs: Cercanías +5.9 m (above the street hall), Metro hall −12.4 m, Line 9 −18.8 m. The Cercanías platforms sit a median 0 m (worst 4.3 m) from OSM's. The lift feet under the Cercanías platforms are hidden and joined by short assumed passages. |
| Herrera Oria | Depths from the drawing's stair slopes alone (no lifts, no published figure): west vestibule −2.1 m, bridges over the tracks −25.1 m, platforms −30.3 m, east vestibule −11.6 m. A vestibule at each end, each with a bridge over the tracks and flights to both side platforms. |
| Barrio del Pilar | Depths from the drawing's stair slopes alone (no lifts, no published figure): north vestibule −19.5 m (least certain), platforms −32.2 m, south vestibule −4.5 m. Laid out like Herrera Oria: a vestibule at each end with a bridge over the tracks. The two CRTM 'Ginzo de Limia, pares' entrances are placed by position. |
| Ventilla | Depths from the drawing's stair slopes alone (no lifts, no published figure): vestibule −8.5 m, platforms −21.8 m. The flight to the south-west platform is hidden under the vestibule and its course is assumed. Yaw from the north arrow only. |
| Duque de Pastrana | Depths ASSUMED (no lifts, no published figure; the flights alone don't fix the depth scale): Line 9's usual stretch in these drawings gives the vestibule −7.8 m and the platforms −20.1 m. One entrance, no lift. |
| Pío XII | Depths from the drawing (rails and stair slopes agree): vestibules −5.0/−6.6 m, corridors over the tracks −13.2/−12.7 m, platforms −21.5 m; no published figure. A single straight track left the view's yaw free, so it is pinned by a control point from the square corridors over the tracks. Tracks drawn as single lines, so the platforms are the drawn pieces. Both entrances share CRTM's name 'Avda. de Pío XII'. No lift. |
| Concha Espina | Depths from the drawing's flights alone (remapped; the rails collapse the depth scale): vestibules −5.4/−6.8 m, corridors over the tracks −16.7/−18.1 m, platforms −26.0 m; no published figure. The south vestibule's drawn height is pinned by hand for placement. Yaw pinned by a control point (single straight track). No lift. |
| Cruz del Rayo | Depths from the drawing (rails and stairs; the two ends agree to 1 m): vestibules −4.0/−4.2 m, corridors over the tracks −21.3/−22.0 m, platforms −29.7 m; no published figure. Yaw half-pinned by control points (the four entrances alone give a 15° skew). The south flights (three, with two landings) make street → platform 166–182 s. No lift. |
| Ibiza | Depths from the drawing (rails and stairs agree): vestibule −3.9 m, corridor over the tracks −16.3 m, platforms −22.7 m; no published figure. One entrance and a straight track left yaw and scale free: pinned by a yaw control and the ends of a 115 m platform centred on CRTM's point. No lift. |
| Estrella | Depths from the drawing (rails and stairs agree, −19.8 vs −20.5 m): vestibules −5.3/−6.5 m, corridors over the tracks −9.0/−11.6 m, platforms −19.8 m; no published figure. Yaw half-pinned by control points. The small landings in the east Accés flights are not modelled. No lift. |
| Vinateros | Depths from the drawing with the rails (platforms −20.8 m) but weakly held: the flights alone suggest −16 m (west) to −25 m (east), so ±5 m. The south-east Accés landing is pinned by hand. Yaw half-pinned by control points. No lift. |
| Artilleros | Depths from the drawing (rails and flights agree, flights 28–33°): vestibules −5.6/−4.4 m, landings −12.2/−12.4 m, corridors over the tracks −18.8/−20.9 m, platforms −27.6 m; no published figure. Yaw half-pinned by control points from the corridor crossing the tracks at right angles. The two lower Accés are drawn cut short; the east entrances join the drawn vestibule by 3–7 m passages. No lift. |
| Pavones | Depths from the drawing (rails and all four flights agree at 30°): vestibule −6.8 m, platforms −15.6 m; no published figure. View fixed by control points (115 m platforms centred on CRTM's points, yaw from the vestibule's square edges). Street lift at CRTM's point onto the walkway over the tracks, platform lifts as drawn; the drawn street lift beside the Hacienda de Pavones Accés (no CRTM entrance) and flight 12 by the gates are left out. |
| Valdebernardo | Depths from the drawing (rails and all seven flights agree at 30°): south vestibule −8.9 m, north vestibule −8.6 m, platforms −18.4 m; no published figure. View fixed by control points (115 m platforms centred on CRTM's points). Street lift and two platform lifts at the north vestibule; entrances within 3–8 m of CRTM's points. |
| Vicálvaro | Depths from the drawing (rails and all four flights agree at 30°): upper hall −3.6 m, vestibule −11.2 m, platforms −20.7 m; no published figure. View fixed by control points (115 m platforms centred on CRTM's points). Street lift and two platform lifts; the street lift's foot is 8 m from CRTM's point. |
| Puerta de Arganda | Line 9 (from Paco de Lucía) meets 9B (to Arganda del Rey) across the central platform: Line 9's terminus track is the north-east one (side platform L9-S and central face L9-C), 9B's the south-west one (central face L9B-C). With the Renfe link: the vestibule's Renfe gates lead to an underpass with a flight and a lift up to each Cercanías platform in service (C-2/C-7, at grade). Depths assumed: street level from the Cercanías rails at grade, then the drawing's Metro rails and flights (30°): vestibule −11.5 m, platforms −20.9 m. View fitted on the Metro alone with two control points (the Metro rails fit just as well turned 180°); the Cercanías side is not in the fit. CRTM's 'Terminal de Autobuses' and 'Terminal Autobús - RENFE' (5 m apart, one drawn Accés) are one entrance in the graph, so the second keeps the CRTM estimate. |
| Rivas Urbanizaciones | Line 9B (TFM). One island platform in a cutting; the hall is at street level over the tracks at its north-west end, with a flight and a lift down. Platform depth assumed −6.5 m (6 m below the hall, so the hall clears the far track; the drawing alone gives only 3.7 m); no published figure. Placed as a 115 m island moved 22 m south-east of CRTM's platform points so the drawn hall sits on OSM's station building. CRTM's entrance is about 45 m beyond the drawn Accés, joined by a level passage. |
| Rivas Futura | Line 9B (TFM). Two side platforms in a cutting, 13.5 m below a street-level plaza and hall (from the drawing: both flights at 30°; no published figure). Only Concepción Arenal is linked, by OSM's footway along the east side to the plaza's Accés. WEAK: CRTM puts its Marie Curie and Ascensor exterior entrances about 230 m from anything drawn, so they are left out of the graph and keep CRTM's estimate. Plan scale from 115 m platforms; the drawing's lifts and gates would suggest half that size. Weakest of the batch. |
| Rivas Vaciamadrid | Line 9B (TFM). Elevated: two side platforms on a viaduct, +6.4 m, 6.9 m above a street-level hall under it (from the drawing: the rails, a lift and a flight agree; no published figure). The passage under the viaduct to the far side is hidden in the drawing and assumed. Each platform has a flight and a lift. No Renfe link is drawn. |
| La Poveda | Line 9B (TFM), the same layout as Rivas Vaciamadrid. Elevated: two side platforms on a viaduct, +6.1 m, 6.6 m above a street-level hall under it (from the drawing; no published figure). The passage under the viaduct to the north side is hidden in the drawing and assumed. Each platform has a flight and a lift. |
| Arganda del Rey | Line 9B (TFM) terminus. One island platform with only its east face in regular service (the west track is drawn 'via sense servei habitual'), at −10.5 m. From the island's end, a passage leads to two flights and a lift up to the street-level hall (from the drawing: both flights at 30°; no published figure). CRTM's track stops at its platform points, so for the fit it is extended to the terminus (scripts/drawings/arganda-del-rey.station.json). |

## Depth validation, 2026-11

**Why:** most graph depths were read off Albert's drawings, where the depth stretch varies from station to station. Depth sets the stair, escalator and lift time from street to platform, so it feeds exit times and line changes. This section checks every modelled station's platform depth against independent evidence.

**What "depth" means here:** the street-to-platform vertical in the walking graph: platform floor height minus the median height of the station's street-entrance nodes. For Sol's glTF that street is about −12.5 m (Puerta del Sol; the model's 0 is at the Gran Vía end).

### Sources found

| Key | Source | What it gives | Quality |
|---|---|---|---|
| CM L12 | [Comunidad de Madrid, *La Línea 12 (Metrosur)*](https://www.comunidad.madrid/node/73079) | "Diferencia cota calle-andén" for all 28 MetroSur stations, to the centimetre, plus escalator and lift counts | Official; the best source |
| COAM | I. de Matías, ["La accesibilidad"](https://www.coam.org/media/Default%20Files/fundacion/biblioteca/revista-urbanismo/docs-2/revista-urbanismo-n33-pag48-55.pdf), *Urbanismo* (COAM) no. 33, c.1998, pp. 48–55 | Bar charts of "desnivel entre calle y andenes" for every station on L1 (to 1994), L2–L10 and the 1993–98 extensions | Design-era figures, read off unlabelled bars (about ±1 m). "COAM ×2": read independently by two researchers, who agreed. "COAM": one reading (L1–L6 and L10 charts; the L6 labels are blurry and were mapped by counting) |
| COAM text | J. Alonso, [*Urbanismo* no. 33 pp. 38–47](https://www.coam.org/media/Default%20Files/fundacion/biblioteca/revista-urbanismo/docs-2/revista-urbanismo-n33-pag38-47.pdf); de Matías (above) | Mar de Cristal L4 "once metros", L8 "unos dieciocho"; Islas Filipinas "veinticinco"; Gran Vía L1 lifts "18 m de desnivel"; Peñagrande "muy superficial" | Published text |
| CM 2022, CM L7, CM ML1 | Comunidad de Madrid pages: [Cuatro Caminos 45 m](https://www.comunidad.madrid/node/62891), [Line 7 Valdezarza–Pitis](https://www.comunidad.madrid/node/73065) (Av. de la Ilustración "30 metros"), [El Casar L3 14 m](https://www.comunidad.madrid/node/64066), Metro Ligero tramo I (Pinar de Chamartín ML1 5.5 m) | Single figures | Published |
| Qualitative | Comunidad de Madrid line pages ([L7](https://www.comunidad.madrid/node/73064), [L8](https://www.comunidad.madrid/node/73068), [L9 TFM](https://www.comunidad.madrid/node/73072), [L10](https://www.comunidad.madrid/servicios/transporte/linea-10-metro-madrid), [L11](https://www.comunidad.madrid/node/73077)), urbanrail.net, en.wikipedia | Construction type (between diaphragm walls, mined, viaduct, surface, semi-buried) | Supports order and rough depth only |
| CRTM floor | `NIVEL` of each platform in the CRTM layers | Floor number | Weak: platforms on floor −2 range 5–43 m (median 15.5 m), on −3 7–45 m (median 20.5 m). Shown only where nothing else exists |

**Searched, nothing usable:**

- OSM: the walking extract (`data/osm/cache`) has `level`/`layer` floor numbers on 967 station ways, but no `depth` or `ele` on any station, platform or entrance.
- Spanish Wikipedia station articles: only Cuatro Caminos states a depth.
- Metro de Madrid's site blocks automated fetches.
- The UPM thesis returns HTTP 403.
- No depths were found for Aeropuerto T4, Chamartín L1, Pinar de Chamartín L1/L4, Casa de Campo, Colonia Jardín, Mirasierra, Paco de Lucía, Estadio Metropolitano, the seven MetroEste stations, Legazpi or Embajadores L5/C.

**Coverage:** 107 of the 120 modelled stations have independent evidence; 101 of them have a numeric figure. Before the changes, the graphs agreed with the numeric evidence to a median of 2.5 m over 142 station-lines. 52 of those station-lines were off by more than 25% or 5 m; many of those are small differences on shallow 1919–44 stations, or rest on one chart reading.

### What the evidence says about the method

- **No batch is off as a whole.** The median graph/evidence ratio is 0.95 for the Line 12 batch, 1.04 for Line 7, 1.09 for Line 9 and 1.05 for the October interchanges. The per-batch "depth scale" factors (0.78–2.4×) don't predict the error. Line 9's Barrio del Pilar (1.48×) was 79% too deep, Vinateros (0.80×) 26% too shallow, and Ventilla (0.78×) was right. The errors are per station, so no batch-wide rescale was made.
- **Albert's glTF models are not depth ground truth.** Twelve of their 24 station-lines disagree with the 1998 chart by over 25% or 5 m: Argüelles L6, Avenida de América L4/L6, Nuevos Ministerios L6/L10, Plaza de Castilla L9/L10, Colombia L9, Alonso Martínez L4, and Sol. Their median ratio is 1.07, but the upper quartile is 1.35, the same stretch already corrected at Cuatro Caminos. Their configs (`scripts/stations/`) were not changed here; they are listed as suspect below.
- **Assumed depths held up better than feared.** Getafe Central was the doubtful one, and it was indeed 1.8× too deep.

### Changes (18 stations)

Each station's `real_depths` in `scripts/authored/<station>.json` now gives every level's new depth, with its old depth and source. The new depths come from one of three rules:

- **Most stations:** every level below the street is scaled by one factor that puts the platforms at the published figure. Levels at about street level are kept.
- **A hall or bridge over the tracks** keeps at least 5 m above the platforms, so trains clear it (Getafe Central, Pradillo, Manuela Malasaña, Ascao, Barrio del Pilar). Levels above it are still scaled by the factor.
- **Two stations change only one line:**
  - Núñez de Balboa: the Line 9 end is raised 6.87 m, as its old note said the plaza stair's top sat about 6 m below the street.
  - Plaza de España: the levels below Line 3 are stretched so Line 10 is at −42 m. Line 3 and its halls are unchanged.

Plan positions are untouched, since they come from the drawn levels. Every station was rebuilt and is still 100% connected, and every platform reaches every exit. The only snaps over 3 m are the ones that were already there, at Pueblo Nuevo, Sainz de Baranda, Núñez de Balboa and Plaza de España. Getafe Central's drawing config (`depth_note`, `depth_anchors`; remap mode, so the plan is unaffected) was updated to match. Before copies are kept in the session scratchpad.

| Station | Line | Platforms before → after | Factor | Exit times, mean over exits (s) | Line changes (s) |
|---|---|---|---|---|---|
| Getafe Central | 12, C | L12 36.4 → 19.9; LC 19.0 → 10.4 | 0.55 (hall kept 5 m over the tracks) | L12 203 → 190 (−13); LC 106 → 96 (−10) | 12→C 144 → 141; C→12 125 → 120 |
| Universidad Rey Juan Carlos | 12 | L12 19.9 → 12.6 | 0.63 | L12 88 → 77 (−11) | — |
| Pradillo | 12 | L12 23.7 → 16.2 | 0.69 (bridge 5 m) | L12 115 → 107 (−8) | — |
| Julian Besteiro | 12 | L12 15.8 → 21.3 | 1.35 | L12 94 → 100 (+6) | — |
| Hospital de Fuenlabrada | 12 | L12 13.2 → 18.0 | 1.36 | L12 119 → 130 (+11) | — |
| Manuela Malasaña | 12 | L12 13.6 → 10.0 | 0.74 (hall 5 m) | L12 86 → 82 (−4) | — |
| El Bercial | 12 | L12 7.9 → 5.2 | 0.65 | L12 56 → 54 (−2) | — |
| Ascao | 7 | L7 30.3 → 15.0 | 0.50 (mezzanine 4.5 m kept) | L7 136 → 106 (−30) | — |
| Garcia Noblejas | 7 | L7 23.3 → 15.0 | 0.64 | L7 146 → 135 (−10) | — |
| Antonio Machado | 7 | L7 13.0 → 19.0 | 1.46 | L7 99 → 108 (+9) | — |
| Las Musas | 7 | L7 21.7 → 17.0 | 0.78 | L7 141 → 136 (−6) | — |
| Pueblo Nuevo | 5, 7 | L5 16.6 → 9.4; L7 27.6 → 15.6 | 0.57 | L5 74 → 63 (−11); L7 217 → 196 (−22) | 5→7 129 → 121; 7→5 137 → 124 |
| Barrio del Pilar | 9 | L9 32.2 → 18.0 | 0.56 (bridges 5 m) | L9 163 → 150 (−13) | — |
| Vinateros | 9 | L9 20.8 → 28.0 | 1.35 | L9 126 → 134 (+8) | — |
| Ibiza | 9 | L9 22.7 → 29.0 | 1.28 | L9 142 → 149 (+7) | — |
| Sainz de Baranda | 6, 9 | L6 18.0 → 32.0; L9 24.8 → 44.1 | 1.78 | L6 152 → 172 (+20); L9 206 → 228 (+22) | 6→9 128 → 139; 9→6 142 → 150 |
| Nuñez de Balboa | 5, 9 | L9 40.9 → 34.0 | L9 end raised 6.87 m | L5 246 → 241 (−4); L9 324 → 318 (−6) | 5→9 200 → 197; 9→5 218 → 212 |
| Plaza de España | 10, 3 | L10 26.8 → 42.0 | below L3 stretched 2.09× | L10 150 → 174 (+25); L3 129 → 139 (+10) | 10→3 266 → 303; 3→10 254 → 287 |

The exit times move less than the depths. Stairs keep their drawn plan length, so a shallower level makes a gentler flight rather than a shorter walk; for example Ascao drops 15 m and loses 30 s. Exits that are not in a station's graph keep the CRTM estimate (34 s per floor), so they don't change.

### Suspect, left unchanged

- **El Casar L12:** the official figure is 15.9 m against 10.4 m in the graph. Line 3 (14 m, a 2022 Comunidad figure) sits below Line 12 in the graph, and the L3/L12 link is hidden. Moving L12 alone would reverse their order, so the drawing needs to be re-read. *Resolved in the follow-up below: L12 moved to 15.9 m.*
- **Diego de León:** the chart gives L4 8 m, L5 22 m, L6 34 m. The graph has L4 14 m, L5 23 m and L6 21 m, with L6 above L5, so no single rescale fits. *L4 resolved in the third pass below (6.2 m, Metro's station card); L5/L6 still open.*
- **Puerta de Arganda L9:** the graph has 20.9 m against 11 m. The chart label is 'Vicálvaro Renfe', mapped by order, and the tunnel under Cercanías had only 5 m cover. It is probably about 10 m too deep, but the label mapping is inferred. *Resolved in the follow-up below: 11 m.*
- **Goya L4:** 15.6 m against 6 m. Line 4 crosses Line 2 there, so both can't be 6 m. *Resolved in the third pass: Metro's card puts Line 4's rails 7.35 m down; set to 7.6 m, level with Line 2.*
- **Bilbao:** both lines are about 4 m deep against one reading (0.6×). This is probable but unconfirmed. *Resolved in the third pass: L1 8.5 m, L4 5.35 m (Metro's cards).*
- **Oporto L6 and Legazpi L6:** both are 5–7 m deeper than one reading of the blurry L6 chart. *Third pass: the chart's labels are legible at 6×, so the reading is certain, but there is still one source; unchanged.*
- **Islas Filipinas L7:** 16 m against 20 m (chart) or 25 m (text). *Resolved in the follow-up below: 22.5 m.*
- **Pirámides L5:** two published sources disagree (21 m and 14 m). *Third pass: no new source; unchanged.*
- **Moncloa L6:** the CRTM book gives 16 m and the chart 26 m. Moncloa is on a slope, so the street reference differs. *Settled in the third pass: the 1995 works brochure (rails at 639 m, 18 m of excavation) confirms 16 m.*
- **The seven glTF stations listed above.** *Third pass: Sol and Argüelles L6 changed; Alonso Martínez L4 confirmed; the rest unchanged.*

### Table

Depth is street to platform in metres. Cuatro Caminos is listed once, from the glTF graph the router uses (the hand-authored copy, `cuatro-caminos.authored.graph.json`, is within 1.6 m of it).

| Station | Line | Graph depth (m) | Evidence | Source | Verdict | Action |
|---|---|---|---|---|---|---|
| Aeropuerto T-4 | 8 | 9.6 | CRTM floor -1 | CRTM | no independent evidence | — |
| Aeropuerto T-4 | C | 9.8 | none |  | no independent evidence | — |
| Alcorcon Central | 12 | 12.0 | 14.4 m | CM L12 | agrees (−2.4 m) | — |
| Alcorcon Central | C | 0.5 | none |  | no independent evidence | — |
| Alonso Cano | 7 | 17.9 | 20 m | COAM ×2 | agrees (−2.1 m) | — |
| Alonso de Mendoza | 12 | 18.4 | 17.7 m | CM L12 | agrees (+0.7 m) | — |
| Alonso Martinez | 10 | 29.1 | 32 m | COAM | agrees (−2.9 m) | — |
| Alonso Martinez | 4 | 7.1 | 18 m; Metro card: rails 9.17 m (about 8.1 m platform) | COAM; Metro card | **graph kept**, now with a figure (third pass: Metro's 1944 card agrees with the graph). Follow-up: es.wikipedia gives the order L4 'a escasa profundidad' < L5 'a mayor profundidad' < L10, and Otamendi 1944 calls all L4 stations 'a poca profundidad' (Metro museum sheet); the chart's 18 m is likely misread or misassigned | — |
| Alonso Martinez | 5 | 21.1 | CRTM floor -3 | CRTM | no independent evidence | — |
| Aluche | 5 | −8.9 | viaduct over Av. de los Poblados (comunidad.madrid L10 page) | CM / Urbanismo | consistent | — |
| Aluche | C | 15.7 | none |  | no independent evidence | — |
| Antonio Machado | 7 | 13.0 → **19.0** | 19 m | COAM ×2 | outlier, fixed | rescaled |
| Arganda del Rey | 9 | 10.5 | semi-buried / underground (node/73072) | CM / Urbanismo | consistent | — |
| Argüelles | 3 | 5.9 | 6 m | COAM | agrees (−0.1 m) | — |
| Argüelles | 4 | 8.9 | 9 m | COAM | agrees (−0.1 m) | — |
| Argüelles | 6 | 34.4 → **25.9** | 26 m (chart label legible at 6×); CM 1995: Moncloa's rails at 639 m and a 4% maximum gradient put Argüelles' platforms at most about 30 m down | COAM, CM 1995 | fixed (third pass): the glTF depth is outside the line's own design limits | `depth_anchors` |
| Arroyo Culebro | 12 | 12.1 | 14.5 m | CM L12 | agrees (−2.4 m) | — |
| Arroyofresno | 7 | 14.9 | 16 m | COAM ×2 | agrees (−1.1 m) | — |
| Artilleros | 9 | 27.6 | 25 m | COAM ×2 | agrees (+2.6 m) | — |
| Ascao | 7 | 30.3 → **15.0** | 15 m | COAM ×2 | outlier, fixed | rescaled |
| Atocha | 1 | 9.0 | 9 m (the chart's 'Atocha-Renfe' bar; its 'Atocha' bar, 5 m, is today's Estación del Arte) | COAM | agrees (settled in the Line 1 batch section) | — |
| Atocha | C | 17.0 | none |  | no independent evidence | — |
| Avenida de America | 4 | 23.1 | 17 m | COAM | **suspect**: glTF 5–6 m deeper than the chart on L4 and L6 (L7, L9 agree). Follow-up: es.wikipedia's order L4 < L6 < L7 < L9 matches the glTF (en.wikipedia disagrees); no metres; not changed | — |
| Avenida de America | 6 | 31.1 | 26 m | COAM | **suspect**: see L4 | — |
| Avenida de America | 7 | 39.1 | 36 m (chart 36; urbanrail.net 36 m) | COAM ×2 | agrees (+3.1 m) | — |
| Avenida de America | 9 | 45.1 | 44 m (chart 44; urbanrail.net 44 m) | COAM ×2 | agrees (+1.1 m) | — |
| Avenida de la Ilustracion | 7 | 31.8 | 30 m ('gran profundidad bajo la superficie (30 metros)' (comunidad.madrid node/73065); chart 29) | CM L7 | agrees (+1.8 m) | — |
| Barrio de la Concepcion | 7 | 23.1 | 26 m; 'bastante profunda, tiene cuatro tramos de escalera' (Urbanismo 33) | COAM ×2 | agrees (−2.9 m) | — |
| Barrio del Pilar | 9 | 32.2 → **18.0** | 18 m | COAM ×2 | outlier, fixed | rescaled |
| Barrio del Puerto | 7 | 15.3 | CRTM floor -2 | CRTM | no independent evidence | — |
| Bilbao | 1 | 12.2 → **8.5** | 8 m; Metro card: rails 9.58 m | COAM, Metro card | fixed (third pass): two sources agree | rescaled |
| Bilbao | 4 | 9.1 → **5.35** | 5 m; Metro card: rails 6.40 m | COAM, Metro card | fixed (third pass) | rescaled |
| Callao | 3 | 9.0 | 8 m | COAM | agrees (+1.0 m) | — |
| Callao | 5 | 21.7 | 18 m | COAM | agrees (+3.7 m) | — |
| Canal | 2 | 10.2 | 11 m | COAM | agrees (−0.8 m) | — |
| Canal | 7 | 21.5 | 23 m | COAM ×2 | agrees (−1.5 m) | — |
| Cartagena | 7 | 33.0 | 28 m | COAM ×2 | agrees (+5.0 m) | — |
| Casa de Campo | 10 | 31.6 | CRTM floor -2 | CRTM | no independent evidence | — |
| Casa de Campo | 5 | 31.6 | CRTM floor -2 | CRTM | no independent evidence | — |
| Casa del Reloj | 12 | 14.0 | 12.8 m | CM L12 | agrees (+1.2 m) | — |
| Chamartin | 1 | 26.1 | CRTM floor -4 | CRTM | no independent evidence | — |
| Chamartin | 10 | 13.5 | 18 m | COAM | agrees (−4.5 m); urbanrail.net: L10 on level −2, L1 on level −4 (order agrees) | — |
| Chamartin | C | −0.9 | none |  | no independent evidence | — |
| Colombia | 8 | 10.1 | CRTM floor -2 | CRTM | no independent evidence | — |
| Colombia | 9 | 15.1 | 21 m | COAM ×2 | **suspect**: glTF 6 m shallower than the chart. Follow-up: the Comunidad de Madrid's 2002 Nuevos Ministerios brochure confirms three levels (vestibule, L8, L9 deepest), which agrees with both; no metres; not changed | — |
| Colonia Jardin | 10 | 22.0 | three levels 'debido a la importante profundidad' (CM brochure 37a) | CM / Urbanismo | consistent | — |
| Colonia Jardin | ML2 | 18.1 | none |  | no independent evidence | — |
| Colonia Jardin | ML3 | 18.1 | none |  | no independent evidence | — |
| Concha Espina | 9 | 26.0 | 27 m | COAM ×2 | agrees (−1.0 m) | — |
| Conservatorio | 12 | 14.4 | 16.25 m | CM L12 | agrees (−1.8 m) | — |
| Coslada Central | 7 | 11.2 | CRTM floor -2 | CRTM | no independent evidence | — |
| Coslada Central | C | 0.5 | none |  | no independent evidence | — |
| Cruz del Rayo | 9 | 29.7 | 25 m | COAM ×2 | agrees (+4.7 m) | — |
| Cuatro Caminos | 1 | 7.5 | 8 m | COAM | agrees (−0.5 m) | — |
| Cuatro Caminos | 2 | 7.5 | 9 m | COAM | agrees (−1.5 m) | — |
| Cuatro Caminos | 6 | 48.5 | 45 m (Comunidad de Madrid 2022 and es.wikipedia; COAM chart 49, 'casi 50 m'; urbanrail 48) | CM 2022 | agrees (+3.5 m) | — |
| Diego de Leon | 4 | 13.9 → **6.2** | 8 m; Metro card: rails 7.26 m | COAM, Metro card | fixed (third pass), Line 4's levels only. Before: **suspect**: chart L4 8, L5 22, L6 34; the graph has L4 14, L5 23, L6 21 (L6 above L5): no single rescale fits. Follow-up: no second source for any line, and the drawing (axonometric, no section) doesn't settle L5 vs L6; not changed | set (`real_depths`) |
| Diego de Leon | 5 | 23.1 | 22 m | COAM | agrees (+1.1 m) | — |
| Diego de Leon | 6 | 21.4 | 34 m (label legible at 6×) | COAM | **suspect**: still one source (third pass); Line 6 probably crosses Line 5 near the station, which the model's 1.7 m gap couldn't allow | — |
| Duque de Pastrana | 9 | 20.1 | 19 m | COAM ×2 | agrees (+1.1 m) | — |
| El Bercial | 12 | 7.9 → **5.2** | 5.15 m | CM L12 | outlier, fixed | rescaled |
| El Carrascal | 12 | 13.6 | 14.75 m | CM L12 | agrees (−1.2 m) | — |
| El Casar | 12 | 10.4 → **15.9** | 15.9 m | CM L12 | fixed (follow-up): L12 moved alone to the official figure; it is now 1.9 m below L3 (14 m, a 2022 planning figure), so the hidden L3/L12 passage descends gently towards L12 | moved |
| El Casar | 3 | 14.0 | 14 m ('14 metros de profundidad' (comunidad.madrid node/64066, 2022 design figure)) | CM 2022 | agrees (+0.0 m) | — |
| El Casar | C | 0.5 | none |  | no independent evidence | — |
| Embajadores | 3 | 5.4 | 8 m | COAM | minor: small; chart predates the 2004–07 L3 works | — |
| Embajadores | 5 | 10.2 | none |  | no independent evidence | — |
| Embajadores | C | 20.3 | none |  | no independent evidence | — |
| Estadio Metropolitano | 7 | 12.1 | CRTM floor -2 | CRTM | no independent evidence | — |
| Estrella | 9 | 19.8 | 22 m | COAM ×2 | agrees (−2.2 m) | — |
| Francos Rodriguez | 7 | 17.9 | 16 m; 'cerca de la superficie' (node/73064) | COAM ×2 | agrees (+1.9 m) | — |
| Fuenlabrada Central | 12 | 18.7 | 19 m | CM L12 | agrees (−0.3 m) | — |
| Fuenlabrada Central | C | 0.5 | none |  | no independent evidence | — |
| Garcia Noblejas | 7 | 23.3 → **15.0** | 15 m | COAM ×2 | outlier, fixed | rescaled |
| Getafe Central | 12 | 36.4 → **19.9** | 19.9 m | CM L12 | outlier, fixed | rescaled |
| Getafe Central | C | 19.0 → **10.4** | none |  | moved with the station | rescaled |
| Goya | 2 | 7.6 | 6 m | COAM | minor: small | — |
| Goya | 4 | 15.6 → **7.6** | 6 m; Metro card: rails 7.35 m (6.3 m platform) | COAM, Metro card | fixed (third pass): set level with Line 2 (7.57 m) so the drawn transfer flights don't climb. Before: **suspect**: chart 6 m on both lines; Otamendi 1944 calls the first L4 stations 'a poca profundidad' and Goya L4 had a track link to L2. But the drawing has a corridor at L2's level and two flights down to L4, so L4 can't be at 6 m; no metres; not changed | set (`real_depths`) |
| Gran Via | 1 | 20.0 | 18 m ('ascensores para salvar los 18 m de desnivel'; chart 18) | COAM text | agrees (+2.0 m) | — |
| Gran Via | 5 | 24.6 | 23 m | COAM | agrees (+1.6 m) | — |
| Gregorio Marañon | 10 | 12.2 | 10 m | COAM | agrees (+2.2 m) | — |
| Gregorio Marañon | 7 | 16.0 | 18 m | COAM ×2 | agrees (−2.0 m) | — |
| Guzman el Bueno | 6 | 46.0 | 43 m (chart 43; en.wikipedia 'about 40 m') | COAM | agrees (+3.0 m) | — |
| Guzman el Bueno | 7 | 29.3 | 28 m; the only L7-extension station built fully mined | COAM ×2 | agrees (+1.3 m) | — |
| Henares | 7 | 13.4 | CRTM floor -2 | CRTM | no independent evidence | — |
| Herrera Oria | 9 | 30.3 | 35 m | COAM ×2 | agrees (−4.7 m) | — |
| Hospital de Fuenlabrada | 12 | 13.2 → **18.0** | 18 m | CM L12 | outlier, fixed | rescaled |
| Hospital de Mostoles | 12 | 12.5 | 14.4 m | CM L12 | agrees (−1.9 m) | — |
| Hospital del Henares | 7 | 15.1 | CRTM floor -2 | CRTM | no independent evidence | — |
| Hospital Severo Ochoa | 12 | 13.4 | 15.2 m | CM L12 | agrees (−1.8 m) | — |
| Ibiza | 9 | 22.7 → **29.0** | 29 m | COAM ×2 | outlier, fixed | rescaled |
| Islas Filipinas | 7 | 16.0 → **22.5** | 20 m (chart, ×2) and 25 m (Urbanismo 33 pp.38-47: platforms on the fifth level, 'a una profundidad media de veinticinco metros') | COAM ×2 + COAM text | fixed (follow-up): the old 16 m was assumed; set midway between the two published figures | rescaled |
| Jarama | 7 | 11.6 | CRTM floor -2 | CRTM | no independent evidence | — |
| Juan de la Cierva | 12 | 16.3 | 15.85 m | CM L12 | agrees (+0.5 m) | — |
| Julian Besteiro | 12 | 15.8 → **21.3** | 21.33 m | CM L12 | outlier, fixed | rescaled |
| La Poveda | 9 | −6.1 | surface; Jarama crossed by viaduct (node/73072) | CM / Urbanismo | consistent | — |
| La Rambla | 7 | 11.9 | CRTM floor -2 | CRTM | no independent evidence | — |
| Lacoma | 7 | 16.8 | 20 m | COAM ×2 | agrees (−3.2 m) | — |
| Laguna | 6 | 22.6 | 27 m | COAM | agrees (−4.4 m) | — |
| Laguna | C | 26.2 | none |  | no independent evidence | — |
| Las Musas | 7 | 21.7 → **17.0** | 17 m | COAM ×2 | outlier, fixed | rescaled |
| Leganes Central | 12 | 21.2 | 21.43 m | CM L12 | agrees (−0.2 m) | — |
| Leganes Central | C | 0.5 | none |  | no independent evidence | — |
| Legazpi | 3 | 5.2 | 8 m | COAM | minor: small; chart predates the 2004–07 L3 works | — |
| Legazpi | 6 | 20.1 | 15 m (label legible at 6×) | COAM | **suspect**: still one source (third pass) | — |
| Loranca | 12 | 12.3 | 14 m | CM L12 | agrees (−1.7 m) | — |
| Los Espartales | 12 | 11.8 | 12.12 m | CM L12 | agrees (−0.3 m) | — |
| Manuel Becerra | 2 | 9.0 | 9 m | COAM | agrees (+0.0 m) | — |
| Manuel Becerra | 6 | 25.4 | 26 m | COAM | agrees (−0.6 m) | — |
| Manuela Malasaña | 12 | 13.6 → **10.0** | 10 m; open cut in a trench, false tunnel (urbanrail.net) | CM L12 | outlier, fixed | rescaled |
| Mar de Cristal | 4 | 12.3 | 11 m ('andenes de la Línea 4 a once metros' (Urbanismo 33 pp.38-47); chart 12) | COAM text | agrees (+1.3 m) | — |
| Mar de Cristal | 8 | 20.2 | 18 m ('a unos dieciocho metros' (Urbanismo 33 pp.38-47); chart 18) | COAM text | agrees (+2.2 m) | — |
| Mendez Alvaro | 6 | 21.5 | 21 m | COAM | agrees (+0.5 m) | — |
| Mendez Alvaro | C | 2.6 | none |  | no independent evidence | — |
| Mirasierra | 9 | 29.1 | CRTM floor -2 | CRTM | no independent evidence | — |
| Moncloa | 3 | 16.0 | 8 m | COAM | **suspect**: chart predates the 2006 rebuild | — |
| Moncloa | 6 | 16.0 | 26 m (chart); 16–17 m (CM 1995: rails 'cota 639', '18 m. de excavación total') | COAM, CM 1995 | **graph kept** (third pass: the 1995 works brochure confirms the CRTM book; the chart is wrong here). Before: **suspect**: CRTM book (−16 m from the interchange's main level) against the chart's 26 m (from a street on a slope); conflict. Follow-up: a Comunidad de Madrid document puts the new L3 'al mismo nivel que la estación de la L-6', as the graph has; no metres | — |
| Mostoles Central | 12 | 19.3 | 17.68 m | CM L12 | agrees (+1.6 m) | — |
| Mostoles Central | C | 0.5 | none |  | no independent evidence | — |
| Nuevos Ministerios | 10 | 25.2 | 19 m | COAM | **suspect**: chart puts L10 level with L8 (19), but the 2002 brochure and urbanrail.net put L8 above L10, as the glTF does; not changed | — |
| Nuevos Ministerios | 6 | 35.2 | 25 m (chart); ~30 m (Comunidad de Madrid 2002 brochure, 'discurre a unos 30 m por debajo de la calzada') | COAM, CM 2002 | **suspect**: both sources are shallower than the glTF, but they disagree with each other, and the glTF is consistent: L6 must pass under the L10 and Cercanías tunnels, which are at 20–26 m. A 30 m anchor would leave under 5 m below L10; not changed | — |
| Nuevos Ministerios | 8 | 19.2 | 19 m | COAM | agrees (+0.2 m) | — |
| Nuevos Ministerios | C | 21.2 | none |  | no independent evidence | — |
| Nuñez de Balboa | 5 | 19.5 | 19 m | COAM | agrees (+0.5 m) | — |
| Nuñez de Balboa | 9 | 40.9 → **34.0** | 34 m | COAM ×2 | outlier, fixed | rescaled |
| Opera | 2 | 7.8 | 8 m | COAM | agrees (−0.2 m) | — |
| Opera | 5 | 15.8 | 15 m | COAM | agrees (+0.8 m) | — |
| Opera | R | 7.8 | CRTM floor -2 | CRTM | no independent evidence | — |
| Oporto | 5 | 8.3 | 9 m | COAM | agrees (−0.7 m) | — |
| Oporto | 6 | 23.2 | 16 m (label legible at 6×) | COAM | **suspect**: still one source (third pass). Before: one reading of the blurry L6 chart. Follow-up: es.wikipedia confirms only L6 'a mayor profundidad' than L5; not changed | — |
| Pacifico | 1 | 7.2 | 6 m | COAM | agrees (+1.2 m) | — |
| Pacifico | 6 | 17.7 | 18 m | COAM | agrees (−0.3 m) | — |
| Paco de Lucia | 9 | 18.8 | CRTM floor -2 | CRTM | no independent evidence | — |
| Paco de Lucia | C | −5.9 | none |  | no independent evidence | — |
| Parque de las Avenidas | 7 | 15.0 | 18 m | COAM ×2 | agrees (−3.0 m) | — |
| Parque Lisboa | 12 | 12.8 | 15.13 m | CM L12 | agrees (−2.3 m) | — |
| Parque de los Estados | 12 | 13.4 | 15.5 m | CM L12 | agrees (−2.1 m) | — |
| Parque Europa | 12 | 14.8 | 17 m | CM L12 | agrees (−2.2 m) | — |
| Parque Oeste | 12 | 18.6 | 16.75 m | CM L12 | agrees (+1.9 m) | — |
| Pavones | 9 | 15.6 | 16 m | COAM ×2 | agrees (−0.4 m) | — |
| Peñagrande | 7 | 15.2 | 15 m; 'Es muy superficial', cut-and-cover box (Urbanismo 33 pp.38-47) | COAM ×2 | agrees (+0.2 m) | — |
| Pinar de Chamartin | 1 | 22.3 | CRTM floor -2 | CRTM | no independent evidence | — |
| Pinar de Chamartin | 4 | 22.3 | CRTM floor -2 | CRTM | no independent evidence | — |
| Pinar de Chamartin | ML1 | 5.9 | 5.5 m (Metro Ligero station 5.5 m (comunidad.madrid)) | CM ML1 | agrees (+0.4 m) | — |
| Pio Xii | 9 | 21.5 | 19 m | COAM ×2 | agrees (+2.5 m) | — |
| Piramides | 5 | 21.0 | 14 m (chart 14; but the Comunidad de Madrid 1999 Metro-Cercanías page (the graph's source) gives -21 m) | COAM | **suspect**: two published sources disagree (Comunidad 1999 page 21 m, used; chart 14 m) | — |
| Piramides | C | 15.2 | none |  | no independent evidence | — |
| Pitis | 7 | 18.4 | 15 m | COAM ×2 | agrees (+3.4 m) | — |
| Pitis | C | 2.0 | none |  | no independent evidence | — |
| Plaza de Castilla | 1 | 9.3 | 8 m | COAM | agrees (+1.3 m) | — |
| Plaza de Castilla | 10 | 21.8 | 29 m | COAM | **suspect**: see L9; no source on L10's depth or on its order against L9 | — |
| Plaza de Castilla | 9 | 29.3 | 18 m | COAM ×2 | **graph kept** (follow-up): the Comunidad de Madrid's interchange brochure has the 20 m deep excavation stopping 'a escasos metros de la clave del túnel de línea 9', putting L9's rails well below 20 m, as the glTF has; the chart's L9/L10 bars are likely swapped | — |
| Plaza de España | 10 | 26.8 → **42.0** | 42 m (chart 42; comunidad.madrid: so deep that two lifts reach the platform) | COAM | outlier, fixed | rescaled |
| Plaza de España | 3 | 12.9 | 10 m | COAM | minor: small; chart predates the L3 works | — |
| Plaza Eliptica | 11 | 13.8 | 10 m; built above L6, 'más superficial' (node/73077) | COAM | **suspect**: the chart row has no line; 'más superficial' than L6 agrees with the graph's order | — |
| Plaza Eliptica | 6 | 19.7 | 20 m | COAM | agrees (−0.3 m) | — |
| Pradillo | 12 | 23.7 → **16.2** | 16.25 m | CM L12 | outlier, fixed | rescaled |
| Principe de Vergara | 2 | 5.7 | 8 m | COAM | minor: small (2.3 m) | — |
| Principe de Vergara | 9 | 20.6 | 25 m | COAM ×2 | agrees (−4.4 m) | — |
| Principe Pio | 10 | 8.8 | 11 m | COAM | agrees (−2.2 m) | — |
| Principe Pio | 6 | 8.8 | 11 m | COAM | agrees (−2.2 m) | — |
| Principe Pio | C | 2.3 | none |  | no independent evidence | — |
| Principe Pio | R | 3.7 | CRTM floor -1 | CRTM | no independent evidence | — |
| Pueblo Nuevo | 5 | 16.6 → **9.4** | 9 m | COAM | outlier, fixed | rescaled |
| Pueblo Nuevo | 7 | 27.6 → **15.6** | 16 m | COAM ×2 | outlier, fixed | rescaled |
| Puerta de Arganda | 9 | 20.9 → **11.0** | 11 m (chart label 'Vicálvaro Renfe', mapped by order); Comunidad de Madrid node/73071: the line passes under the Cercanías at this station 'con una cobertura de tan sólo 5 metros', stations placed 'lo más cerca posible de la superficie' | COAM ×2 + CM | fixed (follow-up): the two agree on about 11 m | rescaled (vestibule kept 5 m over the tracks) |
| Puerta de Arganda | C | −1.0 | none |  | no independent evidence | — |
| Puerta del Sur | 10 | 15.7 | L10 is the shallower level (node/73079) | CM / Urbanismo | consistent | — |
| Puerta del Sur | 12 | 24.0 | 22 m | CM L12 | agrees (+2.0 m) | — |
| Rivas Futura | 9 | 14.2 | CRTM floor -2 | CRTM | no independent evidence | — |
| Rivas Urbanizaciones | 9 | 6.5 | semi-buried, flat slab between retaining walls (node/73072) | CM / Urbanismo | consistent | — |
| Rivas Vaciamadrid | 9 | −6.4 | surface station (comunidad.madrid node/73072, en.wikipedia) | CM / Urbanismo | consistent | — |
| Sainz de Baranda | 6 | 18.0 → **32.0** | 35 m | COAM | outlier, fixed | rescaled |
| Sainz de Baranda | 9 | 24.8 → **44.1** | 43 m (chart 43; urbanrail.net 'L-9: 43 m') | COAM ×2 | outlier, fixed | rescaled |
| San Bernardo | 2 | 9.5 | 13 m | COAM | minor: small (3.5 m) | — |
| San Bernardo | 4 | 6.6 | 7 m | COAM | agrees (−0.4 m) | — |
| San Blas | 7 | 18.8 | 17 m | COAM ×2 | agrees (+1.8 m) | — |
| San Fernando | 7 | 15.2 | CRTM floor -2 | CRTM | no independent evidence | — |
| San Nicasio | 12 | 12.1 | 14.37 m | CM L12 | agrees (−2.3 m) | — |
| Simancas | 7 | 20.2 | 23 m | COAM ×2 | agrees (−2.8 m) | — |
| Sol | 1 | 16.9 → **13.0** | 11 m; Metro card: rails 14.24 m | COAM, Metro card | fixed (third pass). Before: **suspect**: glTF, measured from Puerta del Sol (−12.5 m in the model); the 1998 chart is 5–8 m shallower on all three lines. Follow-up: es.wikipedia puts L2 above L1 and L3 'más o menos al mismo nivel que la línea 1', as the glTF has; Otamendi 1919 calls Sol and Gran Vía (18 m) the two 'estaciones profundas', closer to the glTF than to the chart; no metres; not changed | `depth_anchors` |
| Sol | 2 | 9.9 → **6.8** | 5 m; Metro card: rails 8.02 m | COAM, Metro card | fixed (third pass) | `depth_anchors` |
| Sol | 3 | 18.9 → **14.6** | 11 m; Metro card (old station): rails 14.71 m | COAM, Metro card | fixed (third pass): interpolated between L1 and C | `depth_anchors` |
| Sol | C | 34.9 → **27.8** | about 28 m (ROP 2010: 13 m of cover over the cavern crown, 14.45 m inside) | ROP 2010 | fixed (third pass) | `depth_anchors` |
| Tribunal | 1 | 16.7 | 15 m | COAM | agrees (+1.7 m) | — |
| Tribunal | 10 | 43.1 | 41 m | COAM | agrees (+2.1 m) | — |
| Universidad Rey Juan Carlos | 12 | 19.9 → **12.6** | 12.56 m | CM L12 | outlier, fixed | rescaled |
| Valdebernardo | 9 | 18.4 | 15 m | COAM ×2 | agrees (+3.4 m) | — |
| Valdezarza | 7 | 26.7 | 22 m (chart label 'Virgen de la Paloma' (old name inferred from position)) | COAM ×2 | agrees (+4.7 m) | — |
| Ventas | 2 | 9.0 | 9 m | COAM | agrees (+0.0 m) | — |
| Ventas | 5 | 11.0 | 9 m | COAM | agrees (+2.0 m) | — |
| Ventilla | 9 | 21.8 | 20 m | COAM ×2 | agrees (+1.8 m) | — |
| Vicalvaro | 9 | 20.7 | 19 m (chart label 'Ramón Carande' (planning name inferred from order)) | COAM ×2 | agrees (+1.7 m) | — |
| Vinateros | 9 | 20.8 → **28.0** | 28 m | COAM ×2 | outlier, fixed | rescaled |

### Follow-up, 2026-11

A second pass looked for independent evidence on every suspect. Sources searched:
- es.wikipedia station articles;
- Metro de Madrid's "Estaciones con historia" sheets (museosmetromadrid.es; their 1:50 sections are too low-resolution to read);
- the Comunidad de Madrid's scanned "Ampliación del Metro" brochures (comunidad.madrid/node/73100, OCR'd);
- the Comunidad de Madrid's line pages;
- urbanrail.net;
- Revista de Obras Públicas;
- the stations' own drawings.

Only three stations had two sources that agreed, and they were changed in `real_depths` (old value and source kept in each entry). All three rebuilt 100% connected, with every platform reaching every exit; El Casar's three snaps over 3 m (lift feet, 5.1–6.4 m) were already there. Times are from a trial `build_exit_times.py` run:

| Station | Change | Evidence | Exit times, mean over exits (s) | Line changes (s) |
|---|---|---|---|---|
| El Casar | L12 10.4 → 15.9 m; nothing else moves | Comunidad de Madrid's official 15.90 m. Line 3 stays at 14 m (2022 planning figure), so the hidden L3/L12 passage now falls 1.9 m towards L12 instead of rising 3.6 m | L12 110 → 114 | 12→3 124 → 130; 3→12 126 → 131; 12→C 103 → 109; C→12 94 → 99 |
| Puerta de Arganda | L9 20.9 → 11.0 m; vestibule 11.5 → 6.0 m (kept 5 m over the tracks); access concourse 3.1 → 1.6 m | Chart 11 m, and the Comunidad de Madrid's L9 page: the line passes under the Cercanías at this station with 5 m of cover, and stations are as close to the surface as possible | L9 127 → 111; C 115 → 95 | 9→C 140 → 123; C→9 124 → 110 |
| Islas Filipinas | L7 16.0 (assumed) → 22.5 m; halls ×1.41 | Chart 20 m; Urbanismo 33 text: platforms on the fifth level at about 25 m. Set midway | L7 115 → 125 | — |

**Model kept, now supported:**
- Alonso Martínez L4 is the shallowest line (es.wikipedia; Otamendi 1944).
- Plaza de Castilla L9's tunnel crown lies a few metres below a 20 m excavation (Comunidad de Madrid brochure). The chart's L9/L10 bars look swapped.
- These orders agree with the models, but no metres were found:
  - Avenida de América: L4 < L6 < L7 < L9 (es.wikipedia).
  - Colombia: L9 below L8.
  - Chamartín: L10 above L1.
  - Sol: L2 above L1, and L3 level with L1.
  - Nuevos Ministerios: L8 above L10.

**Still unresolved:**
- **Nuevos Ministerios L6:** a new figure, "unos 30 m" below the roadway, sits between the chart (25) and the model (36). The model is left as is, because L6 has to pass under the L10 and Cercanías tunnels, which are at 20–26 m.
- **Diego de León:** no second source for any line, and the drawing has no section that would settle L5 against L6.
- **Goya L4:** the drawing's two flights down from Line 2's level rule out the chart's 6 m.
- **Bilbao, Oporto L6, Legazpi L6, Pirámides L5, Moncloa L6 and Argüelles L6:** order only, or nothing.
- **Sol, metres:** a 1919 text groups Sol with Gran Vía (18 m) as the "deep" stations, which leans towards the model rather than the chart's 11 m.

No glTF station config was changed. Before copies are in the session scratchpad (`w-depths2/before`).

### Third pass, 2026-11: Metro's own station cards

A third pass looked for evidence independent of the 1998 COAM chart, Wikipedia and the brochures used so far.

**New sources:**

| Key | Source | What it gives |
|---|---|---|
| Metro cards | Metro de Madrid's museum, "Estaciones con historia" sheets, `museosmetromadrid.es/wp-content/uploads/2024/10/ficha-<station>.pdf` (`2024/11/` for Diego de León and Alonso Martínez; the list is in the site's `wp-json/wp/v2/media?search=ficha`) | Each sheet reproduces the station's "Ficha de características", Metro's own data card (dated 1944, updated to 1958). It gives a **"Cota de carriles"** (the rails' absolute level) and a **"Cota roja"** (street minus rails, so the rails' depth), hand-written. The scans are about 1,100 px wide, so each figure was read on a 4–5× enlarged crop. Covers the 1919–44 stations only |
| ROP 2010 | J. M. Rodríguez Ortiz et al., "Nueva estación de cercanías de Puerta del Sol-Gran Vía", *Revista de Obras Públicas* no. 3511 (June 2010), [PDF](https://quickclick.es/rop/pdf/publico/2010/2010_junio_3511_06.pdf) | Sol's Cercanías cavern: "El recubrimiento de terreno sobre clave es de unos 13 m a la entrada de la caverna (bajo la Puerta del Sol)"; inside height 14.45 m |
| CM 1995 | Comunidad de Madrid, Line 6 Príncipe Pío–Moncloa works brochure (1995), [15_comprimido.pdf](https://www.comunidad.madrid/docs/assets/2019/06/03/15_comprimido.pdf), linked from [node/73059](https://www.comunidad.madrid/node/73059); scanned, read with OCR | Moncloa's box: "nivel de vía (cota 639)", interchange floor 646.20, bus floor 651, "los 18 m. de excavación total". Line design limits "Pendiente máxima: 4%" and "Kv mínimo: 2.000", with each structure's chainage |
| COAM, re-read | The COAM Line 6 chart rendered at 6× from the PDF | Its station labels are legible at that size. They confirm the earlier mapping by counting: Oporto 16, Legazpi 15, Diego de León 34, Avenida de América 26, Nuevos Ministerios 25, Moncloa 26, Argüelles 26 |

**How the cards were checked:**
- **Read consistently:** at Sol the three cards give rails of 635.02 (Line 1), 641.24 (Line 2) and 634.55 (Line 3) and depths of 14.24, 8.02 and 14.71 m. All three add up to the same street level, 649.26 m. Bilbao's are fainter. Read as rails 685.80 m and depth 9.58 m (Line 1), and 688.93 m and 6.40 m (Line 4), they also give one street level (695.4 m). Line 1's depth could also be read 5.58 m, but that would put Line 1 above Line 4, against Otamendi 1944 and the chart; Line 4's 6.40 m is clear.
- **Against the models:** at Argüelles, the glTF model already agreed with the chart. The cards give rail depths of 7.68 m (Line 3) and 10.46 m (Line 4), against graph platforms of 6.5 m and 9.5 m. So the platform is about 1.0–1.2 m above the rail head, as the 1.05 m design standard says. Every card below is converted that way: platform depth = cota roja − 1.05 m.
- **Station identity:** each card is for the station still in use. Goya IV opened on 24 March 1944, Bilbao IV the same day, Bilbao I in 1919, and Diego de León on Line 4's 1932 branch ("Reformada: No"). Sol III is the Line 3 station before the 2004–06 rebuild. The museum's "Atocha" sheet is today's Estación del Arte.

**Changes (5 stations).** Depths as in the table above (platform minus the median street-entrance node; at Sol the platforms were anchored 13.2, 7.0 and 28 m below Puerta del Sol's entrance tops, which the median puts 0.2 m lower). Each new figure and its source is written into the station's `real_depths` (hand-authored) or `depth_anchors` (glTF), with the old value:

| Station | Line | Before → after (m) | Evidence | How |
|---|---|---|---|---|
| Sol (glTF) | 1 | 16.9 → **13.0** | Metro card: rails 14.24 m; chart 11 | `depth_anchors`: Puerta del Sol street kept at −12, Line 2 −19.0, Line 1 −25.2, Cercanías −40.0; Line 3 interpolated |
| Sol | 2 | 9.9 → **6.8** | card: rails 8.02 m; chart 5 | as above |
| Sol | 3 | 18.9 → **14.6** | 1944 card for the old station: rails 14.71 m (13.7 m platform); es.wikipedia: level with Line 1 | interpolated, keeping the model's 1.6 m below Line 1 |
| Sol | C | 34.9 → **27.8** | ROP 2010: 13 m of cover over the crown under Puerta del Sol, plus about 1 m of lining and 14.45 m inside: about 28 m (±1.5 m) | anchor |
| Bilbao | 1 | 12.2 → **8.5** | card: rails 9.58 m, 4% ramp; chart 8 | piecewise: levels down to Line 4 × 0.587, Line 1 set, levels below × 0.697 (hall 4.0, Luchana 3.6, lift corridor 11.3 m) |
| Bilbao | 4 | 9.1 → **5.35** | card: rails 6.40 m; chart 5 | as above. Line 4 stays above Line 1 (3.15 m, as the cards' rails), and the hall stays 4.5 m over Line 1's platforms (Line 1's tracks run under it in the drawing) |
| Goya | 4 | 15.6 → **7.6** | card: rails 7.35 m (6.3 m platform); chart 6 | set level with Line 2's modelled platforms and transfer corridor (7.57 m) rather than 1.3 m above them, so the drawn flights from that corridor to Line 4 become level instead of climbs; the Díaz Porlier hall, drawn between the two lines, moves to the same level |
| Diego de León | 4 | 13.9 → **6.2** | card: rails 7.26 m; chart 8 | only Line 4's levels move; the hall spans Line 4's tracks, so it is kept 3.2 m above the platforms (−3.0 m), the Line 1 batch rule |
| Argüelles (glTF) | 6 | 34.4 → **25.9** | chart 26, now read from its label; CM 1995: from Moncloa's rails at 639 m, with a 4% maximum gradient and 2,000 m vertical curves over the 376 m between the stations, Argüelles' rails are at or above about 627 m. The cards put Argüelles' street at 658.5–658.7 m, so the platforms can be at most about 30 m deep. The brochure also has 10–20 m of sand over the 8.05 m-high cavern | `depth_anchors`: Line 4 kept (−9.5), Line 6 and its mezzanine (the lifts' −25 stop) up 8.5 m together, the levels between them compressed |

All five rebuilt 100% connected, and every platform reaches every exit. The authored stations' snaps are the same as before (Bilbao's lift feet, 4–5 m, were already there). The lab files were copied to `web/public/lab`. `web/public/lab/sol.graph.json` was the 22 October build; it is now the current one. Before copies are in the session scratchpad (`depth3/before`).

Exit times and line changes, from a trial `build_exit_times.py` run (`--out` to the scratchpad; `exit_times.json` itself is not rebuilt here). Means over the exits the graph has; other exits keep the CRTM estimate. No other station's entry changed.

| Station | Exit times, mean (s) | Line changes (s) |
|---|---|---|
| Sol | L1 115 → 109; L2 74 → 70; L3 113 → 106; C 250 → 237 | 1→C 188 → 182, C→1 201 → 196, 3→C 238 → 230, C→3 251 → 246; Metro–Metro within 3 s |
| Bilbao | L1 107 → 100; L4 158 → 153 | 1→4 96 → 94; 4→1 84 → 85 |
| Goya | L2 103 → 94 (exits via the Díaz Porlier hall); L4 134 → 102 | 2→4 69 → 35; 4→2 73 → 35 |
| Diego de León | L4 246 → 238; L5 220 → 213 and L6 212 → 205 (the west exits pass Line 4's hall) | 4→5 230 → 238, 5→4 239 → 250, 4→6 256 → 264, 6→4 261 → 272 (the extra climb between Line 4 and the deeper lines); 5↔6 unchanged |
| Argüelles | L6 244 → 230; L3, L4 unchanged | 3→6 201 → 170, 6→3 195 → 181, 4→6 183 → 171, 6→4 185 → 170 |

The Line 4–Line 5 flights at Diego de León now drop 14 m over the plan length drawn for 6.5 m, so they are steeper than built and the change times are still on the low side: the real link is a long sloping passage.

**Kept, now with new support:**
- **Alonso Martínez L4:** the card gives rails at 9.17 m, so the platforms are at about 8.1 m. The graph has 7.7 m, which the follow-up's es.wikipedia order already favoured. The chart's 18 m is wrong.
- **Moncloa L6 and L3 (16 m):** CM 1995 puts the rails at 639 m with 18 m of excavation in all, so the platforms are about 16–17 m below the street. The chart's 26 m for Moncloa is wrong. Line 3 is at Line 6's level (follow-up).
- **Argüelles L3/L4:** the cards agree with the glTF model (above).
- **Atocha L1:** already settled in the Line 1 batch section. The table had the chart's Estación del Arte bar; today's Atocha is 9 m, as the graph has.
- **Line order at the glTF stations:** checked against the cards and the follow-up's sources, it is right at every station that has evidence:
  - Sol: L2 above L1 and L3; L3 about level with L1 (cards).
  - Argüelles: L3 < L4 < L6 (cards; CM 1995 puts L6 under L3).
  - Alonso Martínez: L4 < L5 < L10.
  - Avenida de América: L4 < L6 < L7 < L9.
  - Colombia: L8 above L9.
  - Nuevos Ministerios: L8 above L10.
  - Cuatro Caminos: L1/L2 above L6.
  - Plaza de Castilla: L1 above L9.
  - Ópera: L2/R above L5.
  - Still without any source: Plaza de Castilla L10 against L9, and Nuevos Ministerios' Cercanías.

**Still suspect, unchanged:**
- **Diego de León L5/L6:** the chart's labels are now legible, so its 34 m for Line 6 is no longer a counting guess. Line 6 also runs north–south under Francisco Silvela and Line 5 east–west towards Ventas, so they likely cross near the station, which the model's 1.7 m between them couldn't allow. But no second source gives either line's depth, and the drawing shows the passage to Line 5 passing under Line 6. Left as is; it is the first candidate if a figure turns up.
- **Oporto L6 (23.2 m against 16) and Legazpi L6 (20.1 against 15):** the chart reading is now certain, but there is still one source. The nearest new figure is Arganzuela-Planetario's rails, "a una profundidad de 22 m" ([node/73060](https://www.comunidad.madrid/node/73060)), a 2007 station between Legazpi and Méndez Álvaro, and it doesn't constrain Legazpi.
- **Pirámides L5:** the Comunidad page ([node/73057](https://www.comunidad.madrid/node/73057)) is the graph's own source. Its chain is consistent: RENFE vestibule, 5.10 m of escalators to the Metro vestibule, then 30° tunnels "salvan un desnivel de 10 metros", 21 m in all, measured from the Cercanías side. The chart's 14 m may be from Paseo de las Acacias. There is no new source.
- **Nuevos Ministerios L6/L10, Avenida de América L4/L6, Colombia L9, Plaza de Castilla L10:**
  - The 2002 Line 8 brochure ([35_comprimido.pdf](https://www.comunidad.madrid/docs/assets/2017/05/09/35_comprimido.pdf)) gives only Colombia's three levels: "la antigua caverna de la Línea 9" opened into a triple-height space.
  - The interchange leaflets for Avenida de América and Plaza de Castilla give level numbers but no metres.
  - Nuevos Ministerios L6 stays between the chart (25 m) and the brochure ("unos 30 m"), for the reason given in the follow-up.

**Searched, nothing usable:**
- Metro de Madrid's site still blocks automated fetches, including its accessibility PDFs.
- Comunidad de Madrid press releases on the Diego de León (13 lifts, 2022) and Avenida de América (10 lifts) works give no depths or lift rises.
- The contract portal records only metadata.
- Metro's escalator inventory (ALAMYS, c.2000) gives network totals only: mean rise 7.13 m, maximum 16.73 m.
- urbanrail.net adds nothing new.
- The CEDEX journal was unreachable.

## Line 1 batch, 2026-11

**What:** the ten Line 1 stations between Plaza de Castilla and Pacífico that had no walking graph: Valdeacederas, Tetuán, Estrecho, Alvarado, Ríos Rosas, Iglesia, Tirso de Molina, Antón Martín, Estación del Arte and Menéndez Pelayo. They were hand-authored from Albert's 2024 drawings, the same way as Lines 7, 12 and 9 (`scripts/authored/<station>.json`, `scripts/drawings/<station>.json`). The CRTM station files (`frontend/lab/<station>.json`) were made with `scripts/station3d_data.py`. With Plaza de Castilla, Cuatro Caminos, Bilbao, Tribunal, Gran Vía, Sol, Atocha and Pacífico, every Line 1 station from Plaza de Castilla to Pacífico now has a graph.

**Registered in:** not yet. The `GRAPHS` lines and `stations.json` entries are in the session scratchpad (`l1a/registry.txt`), for integration with the rest. The five lab files per station are already copied to `web/public/lab`.

**Depths:** all ten are published. They come from the COAM *Urbanismo* no. 33 chart "Desnivel calle-andenes en estaciones de la Línea 1 (hasta 1994)" (p. 50).
- Every bar was read by pixel. They all fall on whole metres (±0.1 m in the scan), so the ±1 m is the chart's own rounding.
- Readings, north to south: Plaza de Castilla 8, Valdeacederas 7, Tetuán 8, Estrecho 6, Alvarado 6, Cuatro Caminos 8, Ríos Rosas 7, Iglesia 7, Bilbao 8, Tribunal 15, Gran Vía 18, Sol 11, Tirso de Molina 9, Antón Martín 10, Atocha 5, Atocha-Renfe 9, Menéndez Pelayo 5, Pacífico 6, Puente de Vallecas 6, Nueva Numancia 7, Portazgo 20.
- The chart's "Atocha" is today's Estación del Arte (renamed 2019), and its "Atocha-Renfe" is today's Atocha (renamed 2024). So **the depth table above has Atocha L1 on the wrong bar**: today's Atocha should be 9 m, which the graph already has (9.0 m), not 5 m. It is not suspect.

**Method notes:**
- **Platforms:** Line 1's platforms are the drawn pieces as floors, as on Line 9. The authored ones come out 88–106 m long (built about 90 m).
- **Depth rule:** each drawing places the pieces in plan. The platforms are then set to the chart's depth, and the other levels are scaled by the same factor.
  - **Exception, levels over the tracks:** these stations are only 5–10 m deep, so the plain rescale often left a hall, bridge or landing over the tracks 1.5–2.5 m above the platforms. Those levels are kept 3.2 m above the platforms instead, enough for a narrow-profile train (about 3.6 m over the rail) and the slab. This applies to Estrecho, Alvarado, Ríos Rosas, Antón Martín, Estación del Arte and Menéndez Pelayo, and each case is noted in its `real_depths`.
- **View fits:** Valdeacederas, Tetuán, Estrecho, Ríos Rosas and Iglesia have entrances at both ends or a curved track, and fit well. Where the track is straight, earlier batches' fixes were used:
  - **Alvarado:** both Accés are at one end, which left the plan scale free. It is set by two control points, 90 m platforms centred 13 m south of CRTM's platform points, the one place where the control points and both Accés agree.
  - **Estación del Arte:** a yaw control from the north arrow. The rails then fit at a 27° tilt, Albert's usual view.
  - **Tirso de Molina:** the tilt is loose (the rails fit within 3.3–4.1 px at any tilt from 16° to 50°). The free fit is kept.
  - **Menéndez Pelayo:** OSM's north-east street lift (not in CRTM) is a fit control and the street reference.
- **OSM entrance points instead of CRTM's:** used where CRTM's point disagrees with the drawing and OSM's agrees. These are Antón Martín's Magdalena (17 m apart; with CRTM's point the platforms came out 102–106 m) and Tirso de Molina's Magdalena (10 m; from CRTM's point the flight overran its landing and crossed the bridge to the north platform). The graph records the offset as `crtm_m`.
- **Not linked:** Menéndez Pelayo's south-east hall (the Comercio Accés and lift) and its north-east street lift are not graph entrances. OSM has them, but CRTM's access layer doesn't, so there is no exit row to use them. The halls themselves are modelled. Every other CRTM entrance of the ten is in its graph: 29 exits, 2 of them lifts (Iglesia).

**Counts, before → after** (trial builds with the ten `GRAPHS` lines added):
- **`exit_times.json`:**
  - Stations with walking graphs: 122 → 132.
  - Exit-and-line times from graphs: 712 → 743; from the CRTM estimate: 442 → 411 (31 Line 1 rows move to the graph).
  - The graph is a median 59 s faster than the estimate (23–80 s faster). The estimate charges 34 s per CRTM floor, too much for 5–10 m stations. The new times, 41–91 s (median 56 s), are in line with the neighbours already modelled: Plaza de Castilla's Bravo Murillo 45 s, Cuatro Caminos' Maudes 45 s, Tribunal's Tribunal de Cuentas 48 s, Pacífico 46–54 s.
  - Step-free: Iglesia's south-west Ascensor gets a graph step-free route (69 s, west platform only). The north-east one keeps CRTM's flag, because flight 16 down to the east platform is a few steps (CRTM says "restricted").
  - No other station's rows change.
- **`carriage_hints.json`:**
  - Graph stations: 120 → 130; directions 310 → 330.
  - Graph rows: 1721 → 1781, advised 1377 → 1434.
  - The ten stations' 60 estimated rows (40 advised) are replaced by 60 graph rows (57 advised).

**Doubts:**
- **Old-station sections are a reading.** At Ríos Rosas and Iglesia the south end is reached through a passage that the rails are drawn over (under the tracks). The drawings put it only 2–3 m below the platforms, too shallow for a real under-track passage (about 4.5 m).
- **Iglesia:** both street lifts are drawn as tall as street-to-platform, so the north-east and south-west halls are at platform level, as CRTM's step-free flags suggest. Flight 17 is then drawn as one flight across the tracks between them; if it really climbs over the trains, crossings that way are about 10 s longer.
- **Ríos Rosas, Tirso de Molina, Estación del Arte:** each has one Accés drawn several metres above or below the street the fit finds. Santa Engracia and Magdalena slope, and one street level per station can't show it, so those exits may be about 5 s out.
- **Menéndez Pelayo's** east halls each reach only one platform, so the other platform's walk from the north-east exits is 127–137 s, round by the west vestibule.

| Station | Notes |
|---|---|
| Valdeacederas | Platforms −7 m (chart). Two side platforms with a vestibule over the tracks beyond each end and a flight down to each platform from both. Fits well: the south-west Accés lands 3 px from its drawn top. Exits 41–57 s. |
| Tetuán | Platforms −8 m (chart). The same layout on a curve; General Margallo along a long unpaid corridor. Exits 52–65 s. |
| Estrecho | Platforms −6 m (chart); vestibules −2.8 m (clearance). Two Accés at each end; the south-east platform is two flights down with a landing. Flights 17 and 20 placed by hand. Exits 56–72 s. |
| Alvarado | Platforms −6 m (chart). One vestibule at the north end with both Accés; a bridge and two flights to the east platform's bay. Plan scale from two control points (90 m platforms). Exits 57–85 s. |
| Ríos Rosas | Platforms −7 m (chart). North-west vestibule with two Accés; south-east vestibule below platform level through a passage under the tracks; a short flight from the west platform's corridor is assumed. Exits 47–68 s. |
| Iglesia | Platforms −7 m (chart). Three vestibules and two street lifts, all 7 CRTM entrances linked; halls at about platform level (above). Sagunto is at the end of a long corridor (91 s). Exits 51–70 s otherwise. |
| Tirso de Molina | Platforms −9 m (chart). West hall over the tracks. At the east end the Accés lands north of the tracks, a flight crosses to a vestibule over the south platform, and a bridge (−4.8 m, assumed) leads back to the north platform. Exits 55–68 s. |
| Antón Martín | Platforms −10 m (chart). West vestibule (Magdalena along a corridor, Amor de Dios) and east vestibule over the tracks (both Atocha Accés). Magdalena at OSM's point. Exits 61–98 s. |
| Estación del Arte | Platforms −5 m (chart bar "Atocha"). Halls at platform level; the far platform at each end is reached over a bridge (−1.8 m). Yaw control from the north arrow. Exits 42–90 s. |
| Menéndez Pelayo | Platforms −5 m (chart). West vestibule over the tracks; north-east and south-east halls at platform level, their gate corridors clipped out of the platform pieces. Comercio and the street lifts are not in CRTM. Exits 42–64 s to the nearer platform. |

## Line 1 batch B, 2026-11

**What:** six southern Line 1 stations hand-authored from Albert's 2024 drawings, the same way as the Line 1 batch above: Puente de Vallecas, Nueva Numancia, Portazgo, Buenos Aires, Alto del Arenal and Miguel Hernández. Their station files (`frontend/lab/<station>.json`) were made with `scripts/station3d_data.py`. The five lab files per station are copied to `web/public/lab`.

**Registered in:** not yet. The `GRAPHS` lines and `stations.json` entries are in the session scratchpad (`l1b/registry.txt`).

**Not done:** Sierra de Guadalupe, Villa de Vallecas, Congosto, La Gavia, Las Suertes, Valdecarros and Bambú.
- Their CRTM station files exist (`frontend/lab/<station>.json`), and the drawings are downloaded.
- Sierra de Guadalupe's drawing is `img/madrid/vallecas.png`, drawn with the Cercanías platforms.
- Villa de Vallecas was started: `scripts/drawings/villa-de-vallecas.json`, and `.station.json` with OSM's Line 1 tracks, because CRTM has no track segment there. Its view fit is not yet usable, and it has no authored file or registry entry.

**Depths:** all six are published.
- **COAM *Urbanismo* no. 33 Line 1 chart, "hasta 1994":** Puente de Vallecas 6 m, Nueva Numancia 7 m, Portazgo 20 m.
- **COAM *Urbanismo* no. 33 chart for the 1993–98 extensions:**
  - Readings: Buenos Aires 18 m, Alto del Arenal 20 m, Miguel Hernández 15 m. Bar ends were zoomed, and they fall on whole metres.
  - The same chart gives the next stations: Congosto 11 m, "Vallecas Renfe" 14 m (Sierra de Guadalupe, the Cercanías Vallecas interchange) and "Sierra Gador" 22 m (Villa de Vallecas).
  - Sierra Gador is Villa de Vallecas because the Comunidad de Madrid's [Miguel Hernández–Congosto page](https://www.comunidad.madrid/transporte/prolongacion-linea-1-vallecas-villa-tramo-miguel-hernandez-congosto) says Vallecas Villa station was built at Plaza de Sierra Gador.
  - That page has no street-to-platform depths. It gives only absolute levels at Sierra de Guadalupe (platforms 616.72, main floor 623.07) and storey heights.
- La Gavia, Las Suertes, Valdecarros and Bambú (2007) are on neither chart, and nothing was searched for them yet.

**Method notes:**
- **Depth rule:** the same as the batch above. The platforms are set to the published depth, and other levels are scaled by the same factor.
- **Clearance:** levels over the tracks are kept at least 3.2 m above the platforms, as at Nueva Numancia and Puente de Vallecas. At Puente de Vallecas, a corridor the drawing puts 1.35 m under the street is set at −2.5 m.
- **Plan-scale control points:** where the Accés sit at one end and the track is straight, the scale is set by two platform-end control points (90 m platforms), as at Alvarado. This applies to Buenos Aires and Alto del Arenal.
- **Lifts out of the level fit:** at Alto del Arenal the drawn lifts were taken out of the level fit. With them in, the fit made the station 2.6 m deep at 62 px/m.
- **Escalators:** none are drawn (no green arrows), so every flight is stairs.

**Counts** (trial build with the six `GRAPHS` lines added):
- Stations with walking graphs: 132 → 138.
- Exit-and-line times from graphs: 746 → 765 (all 19 Line 1 rows of the six stations).
- No other station's rows change.

**Doubts:**
- **Portazgo:** the drawing's lift shafts and its stairs disagree on depth by about 2×.
- **Alto del Arenal:** three drawn lift shafts against CRTM's one street lift. The reading here is street lift to vestibule, then a lift to each platform; if the shafts run from the street, the lift exit is about 60 s, not 110 s.
- **Miguel Hernández:**
  - The fit is steep (67° tilt).
  - Both drawn lifts land on the central platform, while CRTM flags the side platforms as step-free.
  - Corridor 0 makes the pares and car-park exits long (132–141 s).
- **OSM and CRTM disagree on names:** OSM calls the node at CRTM's "Albufera, pares" point "Aparcamiento".

| Station | Platforms | Source | Exits (fastest platform) | Confidence |
|---|---|---|---|---|
| Puente de Vallecas | −6 m | COAM L1 chart | 43–52 s | medium-high |
| Nueva Numancia | −7 m | COAM L1 chart | 48–64 s | medium-high |
| Portazgo | −20 m | COAM L1 chart | stairs 83–109 s; lifts 60/68 s | medium |
| Buenos Aires | −18 m | COAM 1993–98 chart | 124–126 s | medium |
| Alto del Arenal | −20 m | COAM 1993–98 chart | 122–129 s; lift 110 s | low-medium |
| Miguel Hernández | −15 m | COAM 1993–98 chart | 96–141 s; lift 99 s | low-medium |

## Line 10 batch, 2026-11

**What:** two of the Line 10 stations that had no walking graph, Santiago Bernabéu and Cuzco, hand-authored from Albert's 2024 drawings in the same way as the Line 1 batch (`scripts/authored/<station>.json`, `scripts/drawings/<station>.json`). The CRTM station files were made with `scripts/station3d_data.py`. The other 18 stations (Begoña to Hospital Infanta Sofía, including La Granja) are not done. Their CRTM station files (`frontend/lab/<slug>.json`) and the drawings are ready, and all 20 drawings exist on Albert's site.

**Registered in:** not yet. The `GRAPHS` lines and `stations.json` entries are in the session scratchpad (`l10/registry.txt`). The five lab files per station are already copied to `web/public/lab`.

**Depths:** both come from the COAM *Urbanismo* no. 33 chart "Desnivel entre calle y andenes en estaciones de la Línea 10 (incluye ampliación)". The bars were read by pixel, with gridlines every 5 m at 10.4 px/m:

| Station (chart label) | Depth (m) |
|---|---|
| Fuencarral | 7 |
| Begoña | 20 |
| Chamartín | 18 |
| Plaza de Castilla | 29 |
| Cuzco | 22 |
| Lima (Santiago Bernabéu until 1997) | 22 |
| Nuevos Ministerios | 19 |
| Gregorio Marañón | 10 |
| Alonso Martínez | 32 |
| Tribunal | 41 |
| Plaza de España | 42 |
| Príncipe Pío | 11 |
| Lago | 0 (no bar) |
| Batán | 0 (no bar) |
| Campamento | 7 |
| Empalme | 0 (no bar) |
| Aluche | 0 (no bar) |

Aluche, which has no bar, is on a viaduct, so a missing bar means the station has no descent from the street. That puts Lago and Batán at the surface.

**Method notes:**
- **Platforms:** the drawn pieces, used as floors. The corridors joining each platform end to its flight are drawn in the same piece, so they are clipped out as their own floors (as at Menéndez Pelayo) and joined to the platform by short passages. The platforms come out 115–121 m long (built 115 m).
- **Depth rule:** each drawing places the pieces in plan. The platforms are then set to the chart's depth, and the other levels are scaled by the same factor: 0.798 at Bernabéu, 1.073 at Cuzco.
- **Cuzco's view:** the free fit ran to a 83° tilt, almost a plan view, because the track is straight and there are only two Accés. Albert draws a station's corridors square to its track. The drawn angle between the track and the cross corridors therefore gives the tilt (42–44°) and the yaw (123°). A yaw control fixes the yaw at that value, and the fit then lands at a 42.4° tilt, with the rails within 3.9 px. The drawing alone then puts the platforms 20.5 m deep, against the chart's 22 m.
- **Entrances:**
  - Santiago Bernabéu, Castellana impares: CRTM's point is 37 m south of OSM's door. Its address is "Castellana 101", the same portal CRTM gives Plaza de Lima 300 m away. The drawn Accés lands on OSM's door (within 1 px across the view) and is 30 m off CRTM's point. This exit is added to `network.EXIT_COORDS`.
  - Cuzco: both Accés are at OSM's nodes, 10 m and 17 m from CRTM's points and within the 40 m match, so no `EXIT_COORDS` entry is needed.

**Trial build** (`exit_times.json` with the two `GRAPHS` lines added): stations with walking graphs go from 132 to 134, and all 6 exit rows of the two stations come from the graphs. The new times are long, because both stations are deep and their vestibules are well beyond the platform ends:

| Station | Exit | Time (s) |
|---|---|---|
| Santiago Bernabéu | Plaza de Lima | 154 |
| Santiago Bernabéu | Castellana impares | 169 |
| Santiago Bernabéu | Castellana pares, south | 180 |
| Santiago Bernabéu | Castellana pares, north | 198 |
| Cuzco | Castellana impares | 143 |
| Cuzco | Castellana pares | 170 |

These are the times to the nearer platform. The CRTM estimate was 137–212 s.

**Doubts:**
- At Cuzco, the drawing's "a Tres Olivos" and "a Puerta del Sur" labels contradict its north arrow. CRTM's positions agree with the arrow.
- At both stations, the platform centres come out about 20 m north of CRTM's platform points.
- At Santiago Bernabéu, OSM's second "Castellana Pares" node is 90 m south of CRTM's point and matches nothing in the drawing.

**Follow-up: Fuencarral.** Fuencarral was added the same way.
- **Depth:** platforms −7 m, from the chart.
- **Levels over the tracks:** the landing over the tracks is kept 3.5 m above the platforms for train clearance, and the vestibule is 0.5 m above the landing. The plain rescale would have put the landing only 2.1 m above the platforms.
- **Rails:** CRTM's track layer here has only the pieces south of its platform points. The drawn rails north of the platforms' middle are therefore blanked; otherwise they pulled the view 50 m north.
- **View:** the tilt comes from the square-corridor yaw control, as at Cuzco. The plan scale comes from two platform-end control points, assuming 115 m platforms. The station has one Accés, which left the scale free.
- **Times:** Barrio Sta. Ana is 102 s from the Tres Olivos platform and 122 s from the Puerta del Sur platform. The CRTM estimate was 142 s. The vestibule is about 80 m west of the platforms' north end.

### Line 1 batch B, continued (2026-11, evening)

**Added:** Congosto, Villa de Vallecas, La Gavia, Las Suertes, Valdecarros and Bambú, the same way as above. Their `GRAPHS` lines and `stations.json` entries are in `l1b/registry.txt`, and their lab files are copied to `web/public/lab`. **Sierra de Guadalupe was skipped** (below).

**Depths:**
- Published:
  - Congosto 11 m and Villa de Vallecas 22 m, both from the COAM 1993–98 extensions chart. Villa de Vallecas is the bar "Sierra Gador": the Comunidad de Madrid page says Vallecas Villa was built at Plaza de Sierra Gador.
  - Both agree with the storey heights on the Comunidad de Madrid's Miguel Hernández–Congosto page, within about 1 m.
- Assumed (no figure found in the Comunidad de Madrid project pages, es.wikipedia or news):
  - La Gavia −11.5 m and Las Suertes −11.5 m, from the drawn flights at a 30° slope.
  - Valdecarros −14.2 m, from the drawn flights.
  - Bambú −11.5 m, by analogy with the other 2007 stations.
  - Each is marked ASSUMED in `real_depths`.

**Tracks:** CRTM's Line 1 track is missing or a coarse chord at all six stations, so each has a `scripts/drawings/<station>.station.json`, as El Casar does:
- the CRTM station file, with OSM's two Línea 1 ways;
- sampled every ~10 m (OSM's nodes are 200+ m apart here);
- cut to the straight part through the station.

**Fits:** where both entrances are at one end and the track is straight, the view is pinned by two platform-end control points (90 m platforms).
- **Weighting:** `fit_view`'s robust loss (soft L1) treats a few entrance points as outliers against ~100–200 rail samples, and its yaw scan stops at the first yaw where the rails alone fit. So the entrance and control points are listed 8–25 times in `entrances_px` (noted in each config's `fit_weight_note`).
- **Choosing the placement:** each was found with pinned-yaw and pinned-tilt scans (scratchpad tools `ctlscan.py`, `pinctl.py`).
- **Resulting views:**
  - Congosto: tilt 69°.
  - Villa de Vallecas: tilt 30°.
  - La Gavia: tilt 86°, the bound. Plan checked: 90 m platforms on OSM's track.
  - Las Suertes: tilt 24°.
  - Valdecarros: tilt 42°.
  - Bambú: tilt 32°.

**CRTM points moved, `network.EXIT_COORDS`:**
- **La Gavia:** both exits. CRTM's whole station is 100–135 m north-west of OSM's rails, entrance and lift, which agree with each other and with the drawing.
- **Bambú, Ascensor:** CRTM's point is 43 m off. es.wikipedia lists the lift at the entrance's address, and the drawing has it beside the Accés.
- **Station files:** those stations' `.station.json` files carry the moved points, with CRTM's kept as `crtm_pos`.

**Sierra de Guadalupe, skipped:**
- The drawing (`vallecas.png`, with the Cercanías station) draws the interchange corridor at a different scale from the Metro part.
- The Metro part alone has one entrance in line with the platform ends, so yaw and tilt are free, and `fit_view` runs to its 86° tilt bound with the rails crosswise.
- A consistent view exists at yaw ≈245° and tilt 25–35°, but the config can't hold a tilt.
- Depth 14 m is known (COAM 1993–98 extensions chart, bar "Vallecas Renfe"). The Comunidad de Madrid's absolute levels put the vestibule 6.35 m above the platforms.

| Station | Platforms | Source | Exits (fastest platform) | Confidence |
|---|---|---|---|---|
| Congosto | −11 m | COAM 1993–98 chart | 67–76 s; lift 96 s | medium |
| Villa de Vallecas | −22 m | COAM 1993–98 chart ("Sierra Gador") | 132–160 s; lift 125 s | medium-low |
| La Gavia | −11.5 m | assumed (drawn flights) | 74 s; lift 99 s | medium-low |
| Las Suertes | −11.5 m | assumed (drawn flights) | 98 s; lift 124 s | medium-low |
| Valdecarros | −14.2 m | assumed (drawn flights) | 100 s; lift 125 s | medium-low |
| Bambú | −11.5 m | assumed (analogy) | 107 s; lift 142 s | low-medium |

**Sierra de Guadalupe, follow-up:** a tilt held at 30° (a trial optional `fit_tilt_deg` key in `station3d_drawing.py`, since reverted) didn't help either. With weighting the rails stop fitting. Without it the view fits the rails and points, but the drawn Metro platforms scatter 60 m across the track, and the rails come out about 125° to CRTM's. The drawing's Metro part doesn't match CRTM's geometry, so the station remains unmodelled.

**Follow-up: more stations, 2026-11-12 evening.** Seven more were built and are in the scratchpad registry (`l10/registry.txt`): Begoña, Lago, Aviación Española, Cuatro Vientos, Joaquín Vilumbrales, Hospital Infanta Sofía and La Granja. That makes ten Line 10 stations with Santiago Bernabéu, Cuzco and Fuencarral. In a trial build, stations with walking graphs go from 144 to 154, and every exit row of the ten comes from its graph except La Granja's stair (below).

**Depths:**
- **Published:** Begoña 20 m (COAM chart). Hospital Infanta Sofía 12.6 m and La Granja 26 m come from the Comunidad de Madrid brochure ["El Metro llega a Alcobendas y San Sebastián de los Reyes"](https://www.comunidad.madrid/docs/assets/2017/10/05/46_comprimido.pdf) (2007, one page per Metronorte station). The same brochure gives Montecarmelo 18, Las Tablas 18.6, La Moraleja about 23, Marqués de la Valdavia 22, Manuel de Falla 16, Baunatal 12 and Reyes Católicos 14.5. It gives 90 m platforms at Montecarmelo and Las Tablas, and no figure for Tres Olivos or Ronda de la Comunicación.
- **Not published:** no figure was found for Lago, Aviación Española, Cuatro Vientos or Joaquín Vilumbrales.
  - Aviación Española, Cuatro Vientos and Joaquín Vilumbrales use the drawing's flight slopes at 30°, which give 23.2, 19.5 and 15.1 m. Their lift shafts read about twice as deep, as at Begoña, where the lifts gave 2.1× the chart's figure.
  - Lago is set at 6.5 m. Its hall bridges the electrified tracks; the lifts read 15 m and the flight slopes 4 m.
  - All four are low confidence.

**Method notes:**
- **Track only within 220 m of the origin:** the fit uses only CRTM track within 220 m of the station file's origin. At Begoña the origin is at the La Paz end, 250 m from the platforms, so it was moved to the platforms' midpoint; all positions were shifted to match.
- **Missing track:** Hospital Infanta Sofía has no CRTM track pieces of its own, so its two tramos from Reyes Católicos were added to its station file. Several CRTM track layers stop at the platform points; there, the drawn rails beyond are blanked, as at Fuencarral and La Granja.
- **View fixes:**
  - Free fits often ran to a plan view (tilt 80–86°) or to the mirror view. A yaw control fixes them: corridors are taken as drawn square to the track (or north–south), which sets the tilt and yaw (`yawsolve.py` in the scratchpad tools).
  - At Joaquín Vilumbrales, CRTM's track runs north-north-east, so the drawing's "north up" arrow is wrong; north is to the right in that view.
- **Address points:** where CRTM's entrance points are street addresses, they are left out of the fit. The plan then comes from two platform-end control points (90 m Metronorte platforms, or 115 m elsewhere), and the street is anchored on the rails with the published depth.

**Doubts:**
- **Aviación Española:** the drawing puts the hall at the platforms' north-east end, while CRTM's platform points are 83 m beyond the entrances in that direction, so the platforms come out about 150 m from CRTM's points. Its carriage hints should be held back (`NO_HINTS`) until this is checked.
- **La Granja's stair:** CRTM's point is the address Sepúlveda 1, 43 m from the drawn door, just beyond the 40 m match, so that row keeps the CRTM estimate.

**Not done:**
- **Batán:** the level evidence conflicts. CRTM puts the platforms at −2, OSM's lifts are tagged "0;1", and the drawing shows a walkway across the tracks at platform level.
- **Tres Olivos:** CRTM's 10A and 10B tracks run in one line through the station, while the drawing has them side by side, so the view doesn't fit.
- **Montecarmelo:** built, but CRTM's entrances are addresses 61 m from the drawn door. The graph can't name them, and no EXIT_COORDS entry was added because OSM has no door there.
- **Manuel de Falla and Baunatal:** CRTM's entrance points are addresses and conflict with the drawing; Baunatal's CRTM track also bends at the station where the drawing is straight.
- **Las Tablas, Ronda de la Comunicación, La Moraleja, Marqués de la Valdavia and Reyes Católicos:** not attempted. Their CRTM entrance points are addresses 50–90 m from the platforms, and OSM has no doors for them.

Metronorte needs surveyed door positions before its stations can be graphed.

**Follow-up: doors placed from the drawings.** The coordinator allowed EXIT_COORDS doors placed from a fitted drawing under three conditions:
- the view is anchored by the platforms on CRTM's track, not by the entrances;
- the drawn door lands on the street that CRTM's address names, within about 100 m of the address point;
- the station's notes say the door comes from the drawing, at low-medium confidence.

Three stations met them and are registered:

| Station | Exit | Moved | Note |
|---|---|---|---|
| Montecarmelo | Avda. Monasterio de Silos | 61 m | |
| Montecarmelo | Ascensor | 62 m | |
| Manuel de Falla | Manuel de Falla | 99 m | CRTM's hall point is at the platforms' other end |
| Manuel de Falla | Ascensor | 88 m | |
| Reyes Católicos | Avda. Plaza de Toros | 44 m | |
| Reyes Católicos | Ascensor | 39 m | |

Each override's source is "drawing (Albert Guillaumes, fitted)". The stations' files (`frontend/lab/<slug>.json`) carry the same door positions, with CRTM's in `crtm_pos`, so the graph builder names the entrances. The three stations are in `GRAPH_SLUG` in `tests/test_exit_coords.py`. A trial build has 157 stations with walking graphs, and all six exits are timed from the graphs.

Three stations failed the street condition, so their doors were not moved:
- **La Granja's stair:** the drawn door is 48 m from Calle de Sepúlveda.
- **Ronda de la Comunicación:** the drawn doors are 51–58 m from Ronda de la Comunicación.
- **La Moraleja:** the drawn doors are 68–77 m from Avenida de la Ermita.

Three more stations were not attempted:
- **Baunatal:** the fit doesn't converge, because CRTM's track bends at the station.
- **Marqués de la Valdavia:** it has two vestibules, and its three levels can't be read from the drawing.
- **Las Tablas:** the ML1 stop is drawn in Line 10's colour.

**Tres Olivos sections:** the drawing shows three platform faces:
- **Line 10A:** two tracks, one between the north-east platform and the middle platform's north side.
- **10B:** one track, at the middle platform's south side; the unused track beyond it has no face.
- **Fare gates** run along the middle platform, between its 10A and 10B halves.

That is the layout for a `SECTION_PLATFORMS` entry, once Tres Olivos has a graph.

**Follow-up: block 3.** Two more stations are registered, Baunatal and Marqués de la Valdavia. A trial build has 159 stations with walking graphs. Neither station needed an EXIT_COORDS entry.
- **Baunatal:**
  - **Track:** CRTM's track bends about 24° at the station, so the view is fitted to OSM's Line 10 ways instead. They are sampled every 10 m and averaged into a centre line, in `scripts/drawings/baunatal.station.json`.
  - **Other controls:** OSM's street lift, and 90 m platforms centred 27 m west of CRTM's platform points.
  - **Doors:** the drawn stair lands on Avenida Lomas del Rey, 14 m from CRTM's point. Both exits are timed from the graph.
- **Marqués de la Valdavia:**
  - **Scope:** only the east vestibule, the one near CRTM's hall point, is modelled. The west vestibule (Paseo de la Chopera) is drawn at the bridge's level behind gates, with two short flights, so its levels are unclear.
  - **Doors:** the drawn doors land on Calle de Navarra, not Calle del Marqués de la Valdavia, so they were not moved. The lift (33 m from CRTM's point) is timed from the graph. The stair (43 m) and Paseo de la Chopera keep the CRTM estimate.
- **Las Tablas:** fitted on Line 10 only, with the ML1 stop blanked. The drawn doors land 48–51 m from Calle de Palas de Rey, the street CRTM's address names, so it was not built.
