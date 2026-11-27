// Contours of the travel-time map (reach.js): the server's raster of whole minutes per 200 m cell, smoothed, cut
// into "within N min" regions by marching squares and drawn as filled bands with an isoline at each edge, like the
// contour lines of a topographic map. Pure functions on plain arrays, no DOM, so they can be checked in Node.

// The steps of a map with this limit: every 5 min up to 45, every 10 beyond (the last is the limit itself), and
// the ones that get a thicker, labelled line (like a topographic map's index contours).
export function levelsFor(max) {
  const step = max <= 45 ? 5 : 10;
  const levels = [];
  for (let m = step; m < max - 1e-9; m += step) levels.push(m);
  levels.push(max);
  const every = max === 45 ? 15 : 10; // 45: 15, 30, 45; 30: 10, 20, 30; 60: every line
  return { levels, major: levels.map((m, i) => i === levels.length - 1 || m % every === 0) };
}

// Minutes per cell as floats, NaN where not reached, lightly smoothed (a normalized 3x3 binomial blur over the
// reached cells only, twice): the whole-minute steps and 200 m cells become gentle slopes, while the edge of what
// is reached stays where it is.
export function smoothField(bytes, rows, cols, unreached, passes = 2) {
  let a = new Float32Array(rows * cols);
  for (let i = 0; i < a.length; i++) a[i] = bytes[i] === unreached ? NaN : bytes[i];
  const K = [1, 2, 1];
  for (let p = 0; p < passes; p++) {
    const b = new Float32Array(a.length);
    for (let r = 0; r < rows; r++) {
      for (let c = 0; c < cols; c++) {
        const i = r * cols + c;
        if (Number.isNaN(a[i])) { b[i] = NaN; continue; }
        let s = 0, w = 0;
        for (let dr = -1; dr <= 1; dr++) {
          const rr = r + dr;
          if (rr < 0 || rr >= rows) continue;
          for (let dc = -1; dc <= 1; dc++) {
            const cc = c + dc;
            if (cc < 0 || cc >= cols) continue;
            const v = a[rr * cols + cc];
            if (Number.isNaN(v)) continue;
            const k = K[dr + 1] * K[dc + 1];
            s += k * v; w += k;
          }
        }
        b[i] = s / w;
      }
    }
    a = b;
  }
  return a;
}

// The field padded with a ring of NaN, so every contour closes.
export function padField(field, rows, cols) {
  const W = cols + 2, H = rows + 2, p = new Float32Array(W * H).fill(NaN);
  for (let r = 0; r < rows; r++) p.set(field.subarray(r * cols, (r + 1) * cols), (r + 1) * W + 1);
  return { p, W, H };
}

// Marching squares: the closed rings bounding "within `level`" (value <= level) on a padded field, in padded grid
// coordinates (x = column, y = row, a cell's centre at integers). Where a reached cell meets an unreached one the
// line runs halfway between them, so every level's edge of the reached area is the same line.
// Each ring is a flat [x0, y0, x1, y1, ...] array; holes come out as rings too (draw with the even-odd rule).
export function contourRings({ p, W, H }, level) {
  const inside = (v) => v <= level; // NaN -> false
  const pts = new Map(); // edge key -> [x, y]
  const point = (key) => {
    let q = pts.get(key);
    if (q) return q;
    const e = key >> 1, x = e % W, y = (e - x) / W, vert = key & 1;
    const a = p[y * W + x], b = vert ? p[(y + 1) * W + x] : p[y * W + x + 1];
    let t = Number.isNaN(a) || Number.isNaN(b) ? 0.5 : (level - a) / (b - a);
    t = t < 0 ? 0 : t > 1 ? 1 : t;
    q = vert ? [x, y + t] : [x + t, y];
    pts.set(key, q);
    return q;
  };
  const segA = [], segB = [];
  const ends = new Map(); // edge key -> the (up to two) segments touching it
  const add = (ka, kb) => {
    const s = segA.length;
    segA.push(ka); segB.push(kb);
    for (const k of [ka, kb]) { const l = ends.get(k); if (l) l.push(s); else ends.set(k, [s]); }
  };
  for (let y = 0; y < H - 1; y++) {
    for (let x = 0; x < W - 1; x++) {
      const tl = p[y * W + x], tr = p[y * W + x + 1], bl = p[(y + 1) * W + x], br = p[(y + 1) * W + x + 1];
      const c = (inside(tl) << 3) | (inside(tr) << 2) | (inside(br) << 1) | inside(bl);
      if (c === 0 || c === 15) continue;
      const T = (y * W + x) * 2, B = ((y + 1) * W + x) * 2, L = (y * W + x) * 2 + 1, R = (y * W + x + 1) * 2 + 1;
      switch (c) {
        case 1: case 14: add(L, B); break;
        case 2: case 13: add(B, R); break;
        case 3: case 12: add(L, R); break;
        case 4: case 11: add(T, R); break;
        case 6: case 9: add(T, B); break;
        case 7: case 8: add(T, L); break;
        case 5: case 10: { // saddle: decide by the mean of the reached corners
          const vs = [tl, tr, br, bl].filter((v) => !Number.isNaN(v));
          const centre = inside(vs.reduce((s, v) => s + v, 0) / vs.length) ? 1 : 0;
          // c=5 (tr, bl inside): joined through the centre -> T-L and B-R; c=10 (tl, br): joined -> L-B and T-R
          if ((c === 5) === !!centre) { add(T, L); add(B, R); } else { add(L, B); add(T, R); }
          break;
        }
      }
    }
  }
  const used = new Uint8Array(segA.length), rings = [];
  for (let s0 = 0; s0 < segA.length; s0++) {
    if (used[s0]) continue;
    used[s0] = 1;
    const start = segA[s0], ring = [...point(start)];
    let k = segB[s0];
    while (k !== start) {
      ring.push(...point(k));
      const next = ends.get(k).find((s) => !used[s]);
      if (next === undefined) break; // can't happen on a padded field; stop rather than loop
      used[next] = 1;
      k = segA[next] === k ? segB[next] : segA[next];
    }
    if (ring.length >= 6) rings.push(ring);
  }
  return rings;
}

// Chaikin's corner cutting on a closed ring, `n` times: the cell-sized zigzags become curves.
export function smoothRing(ring, n = 2) {
  let a = ring;
  for (let it = 0; it < n; it++) {
    const m = a.length, b = new Array(m * 2);
    for (let i = 0; i < m; i += 2) {
      const j = (i + 2) % m, x0 = a[i], y0 = a[i + 1], x1 = a[j], y1 = a[j + 1];
      b[i * 2] = 0.75 * x0 + 0.25 * x1; b[i * 2 + 1] = 0.75 * y0 + 0.25 * y1;
      b[i * 2 + 2] = 0.25 * x0 + 0.75 * x1; b[i * 2 + 3] = 0.25 * y0 + 0.75 * y1;
    }
    a = b;
  }
  return a;
}

// Area of a ring in cells (absolute), to drop specks.
export function ringArea(ring) {
  let s = 0;
  for (let i = 0, m = ring.length; i < m; i += 2) {
    const j = (i + 2) % m;
    s += ring[i] * ring[j + 1] - ring[j] * ring[i + 1];
  }
  return Math.abs(s) / 2;
}

// Every level's rings, smoothed: [{level, major, rings: [[x, y, ...], ...]}], in padded grid coordinates.
export function contours(bytes, rows, cols, unreached, max, minArea = 0.6) {
  const { levels, major } = levelsFor(max);
  const padded = padField(smoothField(bytes, rows, cols, unreached), rows, cols);
  return levels.map((level, i) => ({
    level, major: major[i],
    rings: contourRings(padded, level).filter((r) => ringArea(r) >= minArea).map((r) => smoothRing(r)),
  }));
}

// A sequential ramp of n colours through the anchors (hex), evenly in OKLab, so the steps look evenly spaced.
export function ramp(anchors, n) {
  const labs = anchors.map(hexToOklab);
  return Array.from({ length: n }, (_, i) => {
    const t = n === 1 ? 0 : (i / (n - 1)) * (labs.length - 1);
    const k = Math.min(labs.length - 2, Math.floor(t)), f = t - k;
    return oklabToHex(labs[k].map((v, j) => v + (labs[k + 1][j] - v) * f));
  });
}

const toLin = (c) => (c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4);
const toSrgb = (c) => (c <= 0.0031308 ? 12.92 * c : 1.055 * c ** (1 / 2.4) - 0.055);
function hexToOklab(hex) {
  const h = hex.trim().replace("#", "");
  const [r, g, b] = [0, 2, 4].map((i) => toLin(parseInt(h.slice(i, i + 2), 16) / 255));
  const l = Math.cbrt(0.4122214708 * r + 0.5363325363 * g + 0.0514459929 * b);
  const m = Math.cbrt(0.2119034982 * r + 0.6806995451 * g + 0.1073969566 * b);
  const s = Math.cbrt(0.0883024619 * r + 0.2817188376 * g + 0.6299787005 * b);
  return [0.2104542553 * l + 0.793617785 * m - 0.0040720468 * s, 1.9779984951 * l - 2.428592205 * m + 0.4505937099 * s,
    0.0259040371 * l + 0.7827717662 * m - 0.808675766 * s];
}
function oklabToHex([L, A, B]) {
  const l = (L + 0.3963377774 * A + 0.2158037573 * B) ** 3, m = (L - 0.1055613458 * A - 0.0638541728 * B) ** 3,
    s = (L - 0.0894841775 * A - 1.291485548 * B) ** 3;
  const rgb = [4.0767416621 * l - 3.3077115913 * m + 0.2309699292 * s, -1.2684380046 * l + 2.6097574011 * m - 0.3413193965 * s,
    -0.0041960863 * l - 0.7034186147 * m + 1.707614701 * s];
  return "#" + rgb.map((c) => Math.round(Math.min(1, Math.max(0, toSrgb(c))) * 255).toString(16).padStart(2, "0")).join("");
}
