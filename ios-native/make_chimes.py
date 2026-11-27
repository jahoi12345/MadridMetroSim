"""Renders the trip chimes (leave now, train arriving, your stop is next) to MadridMetro/Sounds/*.caf.

The same piano-and-harp voice and C major pentatonic phrases as the web intro (web/src/intro/sound.js), so the app
has one sound identity: a struck string whose harmonics die away faster the higher they are, a second string a
hair sharp, and a short hammer tick. Run with: python3 make_chimes.py (needs macOS's afconvert)."""
import math, random, struct, subprocess, wave, os

SR = 44100
NOTE = lambda semis: 261.6256 * 2 ** (semis / 12)
SCALE = [0, 2, 4, 7, 9]
STEP = lambda i: 12 * (i // 5) + SCALE[i % 5]


def piano(buf, f, t, amp, k=1.0):
    start = int(t * SR)
    parts = [(1, 1, 2.2), (2, 0.5, 1.5), (3, 0.26, 1), (4, 0.12, 0.7), (5, 0.06, 0.5)]
    voices = [(f * h * math.sqrt(1 + 0.0003 * h * h), amp * 0.8 * lv, d * k) for h, lv, d in parts]
    voices.append((f * 1.0009, amp * 0.45, 2 * k))
    for fh, level, decay in voices:
        n = int(decay * SR)
        for i in range(n):
            j = start + i
            if j >= len(buf):
                break
            tt = i / SR
            env = min(1.0, tt / 0.004) * math.exp(-6.9 * tt / decay)  # to -60 dB over `decay`
            buf[j] += level * env * math.sin(2 * math.pi * fh * tt)
    rnd = random.Random(7)  # the hammer: a few ms of low-passed noise
    y = 0.0
    for i in range(int(0.012 * SR)):
        y += 0.2 * ((rnd.random() * 2 - 1) - y)
        j = start + i
        if j < len(buf):
            buf[j] += amp * 0.12 * math.exp(-i / (0.004 * SR)) * y


def render(name, notes, length):
    buf = [0.0] * int(length * SR)
    for step, t, vel, k in notes:
        piano(buf, NOTE(STEP(step)), t, 0.5 * vel, k)
    peak = max(abs(x) for x in buf) or 1
    gain = 0.85 / peak
    fade = int(0.05 * SR)
    for i in range(fade):
        buf[-1 - i] *= i / fade
    wav = f"/tmp/{name}.wav"
    with wave.open(wav, "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(SR)
        w.writeframes(b"".join(struct.pack("<h", int(max(-1, min(1, x * gain)) * 32767)) for x in buf))
    out = os.path.join(os.path.dirname(__file__), "MadridMetro", "Sounds", f"{name}.caf")
    subprocess.run(["afconvert", "-f", "caff", "-d", "LEI16@44100", wav, out], check=True)
    os.remove(wav)
    print(out)


# Leave now: the intro's opening phrase, rising and left open (C E G A).
render("leave", [(5, 0.0, 0.55, 1), (7, 0.15, 0.6, 1), (8, 0.30, 0.65, 1), (9, 0.45, 0.8, 1.3)], 2.4)
# Train arriving: a station ding-dong, G then the C above, twice as quick as a platform chime.
render("arriving", [(8, 0.0, 0.8, 1), (10, 0.22, 0.85, 1.2)], 2.0)
# Your stop is next: the phrase coming home (A G E C), with the soft home chord under the last note.
render("stopnext", [(9, 0.0, 0.6, 1), (8, 0.15, 0.55, 1), (7, 0.30, 0.55, 1), (5, 0.45, 0.75, 1.3), (0, 0.45, 0.3, 1.3), (3, 0.52, 0.25, 1.3)], 2.6)
