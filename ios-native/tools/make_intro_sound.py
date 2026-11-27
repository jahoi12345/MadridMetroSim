"""Renders the native intro's soundtrack to MadridMetro/Intro/intro_full.caf (opener + rush) and intro_rush.caf.

The same piece as the web intro (web/src/intro/sound.js and the cue times in variants/network.js and
stage/rush.js), rendered once instead of synthesised live: the opener's home chord, the sixteen lines playing the
network's tune, the opening phrase left hanging; then the rush: a rumble that builds, the phrase back an octave lower
and slower landing as a chord on A as the nose goes by, a whoosh, the clack of the bogies, and the phrase coming home.
    uv run python ios-native/tools/make_intro_sound.py"""
import os, subprocess, wave
import numpy as np

SR = 44100
NOTE = lambda s: 261.6256 * 2 ** (s / 12)
SCALE = [0, 2, 4, 7, 9]
STEP = lambda i: 12 * (i // 5) + SCALE[i % 5]
A, B = [5, 7, 8, 9], [9, 8, 7, 5]
TUNE = [7, 9, 9, 8, 10, 9, 8, 7]
TUNE_VEL = [0.28, 0.34, 0.25, 0.28, 0.37, 0.3, 0.27, 0.25]
ROOTS = [-5, -2, -1, -2]
LEVEL = 0.14
RUSH_MS = 2300
OPENER_MS = 3400  # the rush starts after the opener's phrase
rng = np.random.default_rng(7)


class Track:
    def __init__(self, seconds):
        self.l = np.zeros(int(seconds * SR))
        self.r = np.zeros(int(seconds * SR))

    def add(self, sig, t, pan=0.0):
        i = int(t * SR)
        n = min(len(sig), len(self.l) - i)
        if n <= 0:
            return
        gl, gr = np.sqrt((1 - pan) / 2), np.sqrt((1 + pan) / 2)
        self.l[i:i + n] += sig[:n] * gl
        self.r[i:i + n] += sig[:n] * gr

    def piano(self, step, t, vel, pan=0.0, k=1.0):
        f, amp = NOTE(STEP(step)), LEVEL * vel
        n = int(2.6 * k * SR)
        tt = np.arange(n) / SR
        sig = np.zeros(n)
        for h, level, decay in [(1, 1, 2.2), (2, 0.5, 1.5), (3, 0.26, 1), (4, 0.12, 0.7), (5, 0.06, 0.5)]:
            fh = f * h * np.sqrt(1 + 0.0003 * h * h)
            sig += amp * 0.8 * level * np.exp(-6.9 * tt / (decay * k)) * np.sin(2 * np.pi * fh * tt)
        sig += amp * 0.45 * np.exp(-6.9 * tt / (2 * k)) * np.sin(2 * np.pi * f * 1.0009 * tt)
        sig *= np.minimum(1, tt / 0.004)
        self.add(sig, t, pan)

    def noise(self, seconds, cutoff_lp=None, cutoff_hp=None):
        x = rng.uniform(-1, 1, int(seconds * SR))
        if cutoff_lp is not None:  # one-pole low-pass, cutoff may vary over time
            c = np.broadcast_to(cutoff_lp, x.shape)
            a = 1 - np.exp(-2 * np.pi * c / SR)
            y, out = 0.0, np.empty_like(x)
            for i in range(len(x)):
                y += a[i] * (x[i] - y)
                out[i] = y
            x = out
        if cutoff_hp is not None:
            a = np.exp(-2 * np.pi * cutoff_hp / SR)
            out, prev_x, prev_y = np.empty_like(x), 0.0, 0.0
            for i in range(len(x)):
                prev_y = a * (prev_y + x[i] - prev_x)
                prev_x = x[i]
                out[i] = prev_y
            x = out
        return x


def opener(tr, t0=0.0):
    for k, s in enumerate([0, 3, 5]):  # home chord as the ring starts
        tr.piano(s, t0 + 0.25 + k * 0.07, 0.4, 0, 1.2)
    for i in range(16):  # sixteen lines, two to a note of the tune
        at = t0 + (800 + i * 85) / 1000
        n = (i // 2) % len(TUNE)
        pan = -0.5 + i / 15
        if i % 2 == 0:
            tr.piano(TUNE[n], at, TUNE_VEL[n], pan * 0.5)
            if n % 2 == 0:
                tr.piano(ROOTS[n // 2], at, 0.3, 0, 1.3)
        else:
            tr.piano(TUNE[n] - 2, at, TUNE_VEL[n] * 0.5, pan)
    for k, s in enumerate(A):  # the opening phrase, left hanging
        tr.piano(s, t0 + 2.6 + k * 0.17, 0.55)


def rush(tr, t0):
    d = RUSH_MS / 1000
    # Rumble: low-passed noise and a 48 Hz hum, building, then gone.
    n = int((d + 0.25) * SR)
    tt = np.arange(n) / SR
    env = np.interp(tt, [0, d * 0.65, d * 0.85, d + 0.15, d + 0.25], [0.001, 0.14, 0.14, 0.001, 0])
    lp = np.interp(tt, [0, d * 0.8, d + 0.25], [110, 300, 300])
    tr.add(env * (tr.noise(d + 0.25, cutoff_lp=lp) * 2.5 + 0.5 * np.sin(2 * np.pi * 48 * tt)), t0)
    # Approach: C E G an octave lower, 380 ms apart, landing as a chord on A as the nose passes.
    for k, (s, vel) in enumerate([(0, 0.3), (2, 0.34), (3, 0.38)]):
        tr.piano(s, t0 + k * 0.38, vel, -0.2 + 0.1 * k, 1.2)
    t_pass = 1.18
    for k, s in enumerate([-1, 2, 4]):
        tr.piano(s, t0 + t_pass - 0.06 + k * 0.03, 0.6, 0.1, 1.8)
    # The pass: a band of noise swept up and down, left to right, and a thump of air.
    w = 0.52
    tw = np.arange(int(w * SR)) / SR
    sweep = tr.noise(w, cutoff_lp=np.interp(tw, [0, w / 2, w], [260, 1400, 200]), cutoff_hp=150)
    hump = np.sin(np.pi * tw / w) ** 2 * 0.5
    tr.add(sweep * hump * 1.6, t0 + t_pass - 0.23, -0.3)
    tr.add(sweep * hump * 1.6, t0 + t_pass - 0.23 + 0.12, 0.9)
    tt = np.arange(int(0.4 * SR)) / SR
    tr.add(np.interp(tt, [0, 0.1, 0.16, 0.4], [0, 0, 0.16, 0]) * np.sin(2 * np.pi * 62 * tt), t0 + t_pass - 0.23)
    # Clacks: the bogies over a rail joint, two quick ticks each.
    for i in range(12):
        at = t0 + d * (0.53 + i * (0.94 - 0.53) / 11)
        for dt in (0, 0.04):
            tick = tr.noise(0.03, cutoff_hp=1500) * np.exp(-np.arange(int(0.03 * SR)) / (0.006 * SR)) * 0.14
            tr.add(tick, at + dt, 0.3 + 0.07 * (i % 3))
    # Settle: the phrase coming home, ending on a long low-and-high C.
    ts = t0 + (0.985 * RUSH_MS - 560) / 1000
    for s, dms in [(B[0], 0), (B[1], 150), (B[2], 300)]:
        tr.piano(s, ts + dms / 1000, 0.6)
    tr.piano(B[3], ts + 0.56, 0.6, 0, 1.5)
    tr.piano(-5, ts + 0.56, 0.48, 0, 1.5)


def write(tr, name):
    mix = np.stack([tr.l, tr.r], 1)
    mix *= 0.8 / max(1e-6, np.abs(mix).max())
    fade = int(0.08 * SR)
    mix[-fade:] *= np.linspace(1, 0, fade)[:, None]
    wav = f"/tmp/{name}.wav"
    with wave.open(wav, "wb") as w:
        w.setnchannels(2); w.setsampwidth(2); w.setframerate(SR)
        w.writeframes((mix * 32767).astype("<i2").tobytes())
    out = os.path.join(os.path.dirname(__file__), "..", "MadridMetro", "Intro", f"{name}.caf")
    subprocess.run(["afconvert", "-f", "caff", "-d", "aac", "-b", "128000", wav, out], check=True)
    os.remove(wav)
    print(os.path.normpath(out))


full = Track(OPENER_MS / 1000 + RUSH_MS / 1000 + 2.2)
opener(full)
rush(full, OPENER_MS / 1000)
write(full, "intro_full")
short = Track(RUSH_MS / 1000 + 2.2)
rush(short, 0)
write(short, "intro_rush")
