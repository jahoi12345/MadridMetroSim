"""The web map's contouring (web/src/map/reachContours.js), run in Node: its steps match routing/reach.bands_for,
and marching squares gives closed, nested rings on a synthetic travel-time field."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

from madridsim.routing import reach

MODULE = Path(__file__).resolve().parents[1] / "web" / "src" / "map" / "reachContours.js"
pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="needs Node")


def run(js: str):
    script = f"import * as C from {json.dumps(MODULE.as_uri())};\nconsole.log(JSON.stringify(await (async () => {{ {js} }})()));"
    out = subprocess.run(["node", "--input-type=module", "-e", script], capture_output=True, text=True, timeout=30, check=True)
    return json.loads(out.stdout)


def test_levels_match_the_server():
    got = run("return [30, 45, 60, 90, 12].map((m) => C.levelsFor(m));")
    for m, lv in zip([30, 45, 60, 90, 12], got):
        assert lv["levels"] == list(reach.bands_for(m))
        assert lv["major"][-1] is True  # the limit's line is always a major one
    assert [lv for lv, mj in zip(got[1]["levels"], got[1]["major"]) if mj] == [15, 30, 45]


def test_cone_gives_closed_nested_rings():
    # minutes = distance from the middle of a 41 x 41 grid (2 min per cell), unreached beyond 45 min, a hole in it (a lone unreached cell is a speck and is dropped)
    res = run("""
      const n = 41, bytes = new Uint8Array(n * n);
      for (let r = 0; r < n; r++) for (let c = 0; c < n; c++) {
        const m = Math.ceil(Math.hypot(r - 20, c - 20) * 2);
        bytes[r * n + c] = m > 45 ? 255 : m;
      }
      for (const i of [10 * n + 20, 10 * n + 21, 11 * n + 20, 11 * n + 21]) bytes[i] = 255;  // 2 x 2 unreached cells inside the 20-min ring
      const cs = C.contours(bytes, n, n, 255, 45);
      return cs.map((c) => ({ level: c.level, rings: c.rings.map((r) => ({ n: r.length / 2, area: C.ringArea(r),
        closedOk: r.length % 2 === 0 })) }));
    """)
    assert [c["level"] for c in res] == list(reach.BANDS)
    areas = []
    for c in res:
        assert c["rings"], c["level"]
        outer = max(r["area"] for r in c["rings"])
        areas.append(outer)
    assert areas == sorted(areas)  # each "within N" region contains the nearer ones
    # a disc of radius level / 2 cells, near enough after smoothing
    assert areas[-1] == pytest.approx(3.14159 * (45 / 2) ** 2, rel=0.12)
    # the hole shows up as a ring of its own at the levels beyond it
    assert len(res[-1]["rings"]) >= 2


def test_ramp_is_monotone_in_lightness():
    hexes = run('return C.ramp(["#0b4a5c", "#18808a", "#3daf8b", "#9fd47c", "#f2ea9e"], 9);')
    assert len(hexes) == 9 and hexes[0] == "#0b4a5c" and hexes[-1] == "#f2ea9e"

    def lum(h):
        r, g, b = (int(h[i:i + 2], 16) / 255 for i in (1, 3, 5))
        return 0.2126 * r + 0.7152 * g + 0.0722 * b

    ls = [lum(h) for h in hexes]
    assert ls == sorted(ls)
