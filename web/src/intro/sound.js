// Sound for the intro, synthesised with Web Audio: oscillators and filtered noise, no audio files. It is written as
// one short piece in three parts, the way a station chime is (see docs/intro-animation-plan.md):
//   the opener states a phrase, calm and left hanging (`statement`);
//   the rush is the approach: the phrase back an octave lower and slower, landing as a chord on A as the train goes by (`approach`);
//   the UI appearing is the departure: the phrase settling back home (`settle`).
// All of it is in C major pentatonic (no note clashes with another), played on a piano-and-harp voice.
// `buildSound` works on any audio context (an OfflineAudioContext too, which is how the cues are level-checked);
// `createSound` makes a real one. Each cue is one method, called at the moment it should start (the opener fires
// them from its timeline, the rush from its progress). Durations are in milliseconds.
const NOTE = (semitones) => 261.6256 * 2 ** (semitones / 12); // semitones above middle C
const SCALE = [0, 2, 4, 7, 9]; // C D E G A
// A scale step, counting up the pentatonic scale: 0 is middle C, 5 the C above it, -5 the C below.
const STEP = (i) => 12 * Math.floor(i / 5) + SCALE[((i % 5) + 5) % 5];

// The phrases, as scale steps. A rises and stops on the sixth (an open ending); B is the same shape coming home.
const A = [5, 7, 8, 9]; // C E G A
const B = [9, 8, 7, 5]; // A G E C
// The tune the network draws to: eight notes, two lines to a note, over the chords C, G, Am, G (the bass on every other
// note). It rises by a leap and repeats a note, then answers a step higher and falls home: a common contour with
// one distinctive jump, the shape that sticks (see docs/intro-animation-plan.md). It ends on E, the third, so the
// phrase that follows (C E G A) takes it up.
const TUNE = [7, 9, 9, 8, 10, 9, 8, 7]; // E A A G | C A G E
const TUNE_VEL = [0.28, 0.34, 0.25, 0.28, 0.37, 0.3, 0.27, 0.25]; // the leaps lean in, the repeated note and the closing notes sit back
const ROOTS = [-5, -2, -1, -2]; // C3 G3 A3 G3
const LEVEL = 0.14; // the loudness of a note struck at full velocity (set by rendering offline: about 0.03 to 0.045 RMS in the openers)

export function buildSound(ctx, { volume = 0.6 } = {}) {
  const master = ctx.createGain();
  master.gain.value = volume;
  const limiter = ctx.createDynamicsCompressor(); // so several cues at once never clip
  limiter.threshold.value = -14;
  limiter.knee.value = 12;
  limiter.ratio.value = 6;
  limiter.attack.value = 0.003;
  limiter.release.value = 0.2;
  master.connect(limiter);
  limiter.connect(ctx.destination);

  // Two seconds of noise from a fixed generator, so every run sounds the same.
  const noise = ctx.createBuffer(1, ctx.sampleRate * 2, ctx.sampleRate);
  const nd = noise.getChannelData(0);
  for (let i = 0, s = 1; i < nd.length; i++) { s = (s * 16807) % 2147483647; nd[i] = (s / 2147483647) * 2 - 1; }

  let closed = false;
  const now = () => ctx.currentTime + 0.01;
  // A gain stage into the master, optionally panned.
  const out = (pan = 0) => {
    const g = ctx.createGain();
    if (pan !== 0 && ctx.createStereoPanner) {
      const p = ctx.createStereoPanner();
      p.pan.value = pan;
      g.connect(p);
      p.connect(master);
    } else g.connect(master);
    return g;
  };
  const filter = (type, f, q = 0.7) => {
    const b = ctx.createBiquadFilter();
    b.type = type;
    b.frequency.value = f;
    b.Q.value = q;
    return b;
  };
  const noiseSource = (t, dur) => {
    const s = ctx.createBufferSource();
    s.buffer = noise;
    s.loop = true;
    s.start(t, (t * 0.37) % 1);
    s.stop(t + dur);
    return s;
  };
  // 0 -> peak -> 0 over `dur`, with the peak a fraction `at` of the way through.
  const hump = (param, t, dur, peak, at = 0.5) => {
    param.setValueAtTime(0.0001, t);
    param.exponentialRampToValueAtTime(peak, t + dur * at);
    param.exponentialRampToValueAtTime(0.0001, t + dur);
  };
  const osc = (type, f, t, dur) => {
    const o = ctx.createOscillator();
    o.type = type;
    o.frequency.setValueAtTime(f, t);
    o.start(t);
    o.stop(t + dur + 0.05);
    return o;
  };
  // A sine partial that is struck and dies away: a 4 ms attack, then an exponential decay over `decay` seconds.
  const ring = (f, t, level, decay, dest) => {
    const g = ctx.createGain(), o = osc("sine", f, t, decay);
    g.gain.setValueAtTime(0.0001, t);
    g.gain.exponentialRampToValueAtTime(level, t + 0.004);
    g.gain.exponentialRampToValueAtTime(0.0001, t + decay);
    o.connect(g); g.connect(dest);
    return o;
  };
  // A few milliseconds of filtered noise: the hammer touching the string.
  const tick = (t, level, type, f, dur, dest) => {
    const g = ctx.createGain(), fl = filter(type, f, 0.8);
    g.gain.setValueAtTime(0.0001, t);
    g.gain.exponentialRampToValueAtTime(level, t + 0.001);
    g.gain.exponentialRampToValueAtTime(0.0001, t + dur);
    noiseSource(t, dur + 0.02).connect(fl);
    fl.connect(g); g.connect(dest);
  };

  // The voice: a hammered or plucked string. The harmonics fall away faster the higher they are, and a second string
  // sits a hair apart. Frequency, start time, loudness, where to send it, and a length factor `k`.
  const piano = (f, t, amp, dest, k) => {
    [[1, 1, 2.2], [2, 0.5, 1.5], [3, 0.26, 1], [4, 0.12, 0.7], [5, 0.06, 0.5]].forEach(([h, level, decay]) => {
      const fh = f * h * Math.sqrt(1 + 0.0003 * h * h);
      ring(fh, t, amp * 0.8 * level, decay * k, dest);
    });
    ring(f * 1.0009, t, amp * 0.45, 2 * k, dest);
    tick(t, amp * 0.12, "lowpass", 1400, 0.012, dest);
  };

  const cues = {
    // One pitched note: a scale step, how hard it is struck (0..1), where it sits in the stereo field, how many
    // milliseconds from now, and a length factor (a long note rings longer).
    note(step, vel = 0.6, pan = 0, delayMs = 0, k = 1) {
      piano(NOTE(STEP(step)), now() + delayMs / 1000, LEVEL * vel, out(pan), k);
    },
    // A run of notes, `gapMs` apart.
    phrase(steps, vel = 0.55, gapMs = 170, pan = 0) {
      steps.forEach((s, i) => cues.note(s, vel, pan, i * gapMs));
    },
    // The home chord, very soft: a fifth and the octave, from the bottom up.
    home(vel = 0.4) {
      [0, 3, 5].forEach((s, i) => cues.note(s, vel, 0, i * 70, 1.2));
    },
    // The opening phrase, left hanging on the sixth. The opener's last word before the train.
    statement(vel = 0.55) {
      cues.phrase(A, vel, 170);
    },
    // The line that has just begun to draw is number `i` (in drawing order) and sits at `pan` across the screen. The
    // lines come in pairs: the first of a pair strikes the tune's note (and, on every other note, the bass chord
    // root under it), the second answers it softly a third or fourth below. So the sixteen lines play the tune once.
    line(i = 0, pan = 0, delayMs = 0) {
      const n = Math.floor(i / 2) % TUNE.length, vel = TUNE_VEL[n];
      if (i % 2 === 0) {
        cues.note(TUNE[n], vel, pan * 0.5, delayMs);
        if (n % 2 === 0) cues.note(ROOTS[n / 2], 0.3, 0, delayMs, 1.3);
      } else cues.note(TUNE[n] - 2, vel * 0.5, pan, delayMs);
    },
    // The approach: the opening phrase comes back an octave lower and slower (C E G, 380 ms apart) and lands as an open
    // chord on A (A3 E4 A4) as the nose goes by (`ms` from now): heavy, not bright, and still waiting for the C that
    // settles it.
    approach(ms = 1180) {
      [[0, 0.3], [2, 0.34], [3, 0.38]].forEach(([s, vel], k) => cues.note(s, vel, -0.2 + 0.1 * k, k * 380, 1.2));
      [-1, 2, 4].forEach((s, k) => cues.note(s, 0.6, 0.1, ms - 60 + k * 30, 1.8));
    },
    // The departure: the opening phrase turned upside down and coming home, ending on a long low-and-high C.
    // The last note lands 560 ms after the first (SETTLE_MS in stage/rush.js).
    settle(vel = 0.6) {
      [[B[0], 0], [B[1], 150], [B[2], 300]].forEach(([s, d]) => cues.note(s, vel, 0, d));
      cues.note(B[3], vel, 0, 560, 1.5);
      cues.note(-5, vel * 0.8, 0, 560, 1.5);
    },
    // Noise swept through a band and across the stereo field: a train going by.
    whoosh(ms = 600, f0 = 300, fMid = 1600, f1 = 300, gain = 0.2, pan0 = 0, pan1 = 0) {
      const t = now(), d = ms / 1000, g = out(), bp = filter("bandpass", f0, 0.9);
      bp.frequency.exponentialRampToValueAtTime(fMid, t + d / 2);
      bp.frequency.exponentialRampToValueAtTime(f1, t + d);
      hump(g.gain, t, d, gain);
      if (ctx.createStereoPanner) {
        const p = ctx.createStereoPanner();
        p.pan.setValueAtTime(pan0, t);
        p.pan.linearRampToValueAtTime(pan1, t + d);
        noiseSource(t, d + 0.05).connect(bp);
        bp.connect(g);
        g.connect(p);
        p.connect(master);
      } else {
        noiseSource(t, d + 0.05).connect(bp);
        bp.connect(g);
        g.connect(master);
      }
    },
    // The rush: a low rumble that builds for `ms` and then stops.
    rumble(ms = 2300) {
      const t = now(), d = ms / 1000, g = out(), lp = filter("lowpass", 110, 0.9), sub = osc("sine", 48, t, d + 0.2), subGain = ctx.createGain();
      lp.frequency.exponentialRampToValueAtTime(300, t + d * 0.8);
      g.gain.setValueAtTime(0.0001, t);
      g.gain.exponentialRampToValueAtTime(0.14, t + d * 0.65);
      g.gain.setValueAtTime(0.14, t + d * 0.85);
      g.gain.exponentialRampToValueAtTime(0.0001, t + d + 0.15);
      subGain.gain.value = 0.5;
      noiseSource(t, d + 0.25).connect(lp);
      lp.connect(g);
      sub.connect(subGain); subGain.connect(g);
    },
    // The train going by: a whoosh from left to right, with a soft thump of displaced air.
    pass() {
      cues.whoosh(520, 260, 1400, 200, 0.2, -0.3, 0.9);
      const t = now(), g = out(), o = osc("sine", 62, t, 0.3);
      g.gain.setValueAtTime(0.0001, t);
      g.gain.setValueAtTime(0.0001, t + 0.1);
      g.gain.exponentialRampToValueAtTime(0.16, t + 0.16);
      g.gain.exponentialRampToValueAtTime(0.0001, t + 0.4);
      o.connect(g);
    },
    // A bogie crossing a rail joint: two quick ticks.
    clack(pan = 0.5) {
      const t = now();
      for (const dt of [0, 0.04]) {
        const g = out(pan), hp = filter("highpass", 1500);
        g.gain.setValueAtTime(0.0001, t + dt);
        g.gain.exponentialRampToValueAtTime(0.14, t + dt + 0.002);
        g.gain.exponentialRampToValueAtTime(0.0001, t + dt + 0.03);
        noiseSource(t + dt, 0.05).connect(hp);
        hp.connect(g);
      }
    },
  };

  return {
    ...cues,
    setMuted(m) { master.gain.setTargetAtTime(m ? 0 : volume, ctx.currentTime, 0.04); },
    // Fade out and let go of the audio device, after `ringMs` if the last notes should be let to ring. Safe to call twice.
    close(ringMs = 0) {
      if (closed) return;
      closed = true;
      master.gain.setTargetAtTime(0, ctx.currentTime + ringMs / 1000, 0.05);
      setTimeout(() => { if (ctx.state !== "closed") ctx.close?.().catch?.(() => {}); }, ringMs + 400);
    },
  };
}

// A real one. Call it from a click or key press, so the browser lets it play.
export function createSound(opts) {
  const ctx = new (window.AudioContext || window.webkitAudioContext)();
  ctx.resume?.();
  return buildSound(ctx, opts);
}
