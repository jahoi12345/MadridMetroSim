# Intro: click to begin, the network draws itself, then a train rushes at you and past into the UI, with sound

2026-10-22 (final). When the web app first loads in a browser session it waits on a small "Click to begin", then
the real Metro network draws itself, then your Serie 8000 comes at you down a diagonal track with its face
towards you, rushes past on your right, and the live UI is there when it has gone. All of it has sound, made in
the browser, on a piano-and-harp voice.

## What was asked for (the user's words, from the questions)

- A first-load animation with a train, then **an opener that alternates, one per browser session: the network or
  the logo** (the network was chosen first; the logo came back when the user asked for the two to switch).
  `nextOpener()` in `introStore.js` keeps the last one in localStorage.
- After it, **the train rushes at you at about 45 degrees with its face towards you, then goes by, so you see
  more of it than the side**; it fills the screen and that is the transition into the UI.
- **Your real Serie 8000 in 3D**, passing close on your **right**, with **rails and a few lights**.
- **Sound** behind a **"Click to begin"**, **synthesised in the browser**, built on the logic of Japanese train
  chimes, **on the piano** (chosen over bells and koto).
- **At the end of the rush the track disappears behind the train**, not all at once.
- Opener about 4 s, once per browser session, follows light/dark.

## The experience

| Time | What happens |
|------|--------------|
| load | A "Click to begin" (the Metro logo, a button, and a small "Without sound"). Browsers only allow sound after a click or key press, so this is the click. The opener is built and the train is loaded and warmed up behind it. |
| 0 to about 3.5 s | The opener: the lines draw at the exact spots the live map shows them, trains run along them, a note plays per line. |
| then 2.3 s | The rush. The track runs at 45 degrees to your view. The train appears far down it, headlights on, face towards you, slow, and speeds up as it comes. It passes about 2.7 m to your right; the flank sweeps across with a horizontal motion blur. The opener holds while the flank sweeps by, then fades to the live UI from the first note of the settling phrase (74% of the rush) until the tail clears the screen (92%; `REVEAL` in `stage/rush.js`), so the UI shows through the train's see-through windows only at the end and is simply there when the tail has gone. **Everything the train has left behind is erased just behind its tail** (rails, ballast, sleepers and lamps are cut by one clipping plane that moves with the rear end), so the track goes with the train and nothing is left to vanish when the rush ends. |

Skip (button, Escape, Enter) is always on screen, and so is a speaker button once sound is on.

## The sound (all synthesised with Web Audio; no audio files)

### Why it is built this way: how Japanese station chimes work

From the sources read (Wikipedia's "Train melody", AJET's piece on the Yamaha designers, Sonic State's visit to the
composer Minoru Mukaiya, an ITmedia interview with him, Hidden Japan):

- **They replaced an alarm with a nudge.** Departure bells were harsh and urgent; the melodies (from 1989,
  Yamaha, Shinjuku and Shibuya) use piano, bell and harp tones tuned so neighbouring platforms don't clash, and
  aim at a calm tune that tells you whether you can still make it without making you run.
- **Each sound has one job.** A departure melody gives relief once you are aboard; an approach melody keeps you
  alert; the four-note announcement chime ("pin-pon-pan-pon", usually described as a major arpeggio 1-3-5-1) says
  "pay attention"; the door chime is two soft rising tones.
- **Length is set by the platform:** about 7 seconds, the usual stop, at a pace near a heartbeat (a 2008 Tokyo
  Station study reported a 25% drop in rushing injuries; JR Central limits melodies after a fatal 1995 accident,
  so a badly judged tune can make people hurry).
- **They belong to a place and to each other.** Mukaiya (about 200 melodies) visits the station first (is it a
  curve, a tunnel, a hill, an old quarter?), and on some lines the station melodies chain, in the direction of
  travel, into one piece. Each is an intro, a body and an ending, judged only after simulating the real noise.

The sources say nothing about scales or harmony. **The musical reasoning below is this project's own analysis,
not sourced:** triads and five-note scales have no tension, so nothing sounds like an alarm; rising lines lift
attention and a line settling back on its home note reads as finished (relief); bells, vibraphone and harp start
sharp and fade fast, so they cut through noise without sounding urgent; a short, simple, resolving hook can be
heard four times a day without annoyance.

### The line-draw tune (second look: why it is a tune and not a scale run)

The first version gave each line one note of a harp run (C5 up to G6 and back, 85 ms apart, all the same
loudness). That is a flourish, not something you can remember: at 12 notes a second the ear hears a shape, not
intervals, and nothing in it is specific to anything. What the sources and one study say about what sticks:

- **One thing at a time, at a pace you can sing.** A station melody is one line, roughly 7 s, a handful to two
  dozen notes (about 3 a second). A tune only registers below about 6 notes a second, so two lines share a note.
- **A shape everyone already knows, with one distinctive thing in it** (Jakubowski et al. 2016, 3,000 listeners,
  pop only): earworms follow common contours such as rise-then-fall, with a leap or repeated notes that set them
  apart, and are faster than average. Neither bland nor busy.
- **Each station has its own motif, and on some lines (Tozai) the motifs chain into one song** in the direction of
  travel. So the sixteen lines in order play one tune, each line a note of it.
- **Short, simple and resolving** is also the sonic-logo advice (3 to 5 notes, under 3 s; NBC's three chimes).
- **Harmony so neighbours never clash** (Yamaha's 1989 set): all in C major pentatonic.

The tune (`TUNE` in `sound.js`, eight notes at 170 ms, two lines to a note): E A A G | C A G E over the chords
C, G, Am, G (a bass root on every other note: C3 G3 A3 G3). It rises by a leap and repeats a note, then answers a
step higher and falls home, ending on E so the C-E-G-A phrase after it lifts it. The second line of each pair
answers softly a third or fourth below. Each line sounds from the side of the screen it is drawn on (stereo
position from its map position). Its harmony reads I, V, vi, V (a question) and the rush's settling phrase
answers it on C. The tune's composition is this project's own; it has not been checked by ear.

### The piece: one key, one phrase, three jobs

Everything is in **C major pentatonic** (C D E G A), so no two notes clash, played on a piano-and-harp voice
(harmonics that fall away faster the higher they are, two strings a hair apart, a soft hammer tick).

1. **The opener states the phrase, calm and unresolved** (`statement`): C-E-G-A rising and stopping on the sixth.
   A quiet home chord (C, G, C) as the Line 6 ring starts; the sixteen other lines then play a short tune as they
   draw (`line`: below), then the phrase at 2.6 s. The logo opener has the home chord, a low C as the diamond fills,
   one note as the white diamond pops, and the same phrase as the word lands.
2. **The rush is the approach** (`approach`): the opening phrase comes back an octave lower and slower (C4 E4 G4,
   380 ms apart, a little louder each time) and lands as an open chord on A (A3 E4 A4, strummed 30 ms apart) as the
   nose goes by: heavy, not bright, and still waiting for the C that settles it. Under it a soft rumble, one whoosh
   with a thump as the nose passes, and a quiet clatter at each rail joint. (The user chose this one, called
   `phrase`, from four by ear. The first version was a climb of three rising triads quickening to a bright E6 at
   the nose, which they did not like; a soft door chime and a soft swelling A minor chord were also tried and
   dropped. An earlier version had a Doppler horn and a loud rumble; they sounded like an alarm and were dropped.)
3. **The UI appearing is the departure, the relief** (`settle`): the phrase turned upside down (A-G-E-C) and coming
   home, the last note landing as the tail clears and ringing out, with a low C under it, over the live UI. The
   audio is kept open 2.4 s after the rush for this (`RING_MS` in `Intro.jsx`).

- **Controls:** the speaker button mutes and unmutes; "Without sound" at the start skips it altogether (and a
  replay from the palette then stays silent); Skip fades it out. Volume is 0.6 (`&introVolume=`).
- **Checked:** every cue, each phrase and the whole opener and rush were rendered offline (no broken values,
  nothing clipping; the pitches are right; opener 0.036 RMS / 0.24 peak, rush 0.045 RMS / 0.38 peak). **Not
  checked by ear by me;** the user compared bells, piano and koto by ear and chose the piano. Levels are
  constants in `web/src/intro/sound.js` (`LEVEL`, and the first gain in each effect).

## Behaviour

- **Plays:** on the first load of a browser session (`sessionStorage`), never automatically when the system
  asks for reduced motion. If storage is blocked it plays every load rather than never.
- **Replay and debug:** `?intro` (or `?intro=network`) plays it (it still waits on "Click to begin" so sound
  works); `?intro=rush` plays just the rush; `?intro=off` blocks the automatic play. `&introSpeed=0.3` slows the
  opener; `&introFreeze=1800` shows the opener paused at 1800 ms (a huge value jumps to its end and hands over to
  the rush); `&introRush=0.47` shows the rush paused at that progress (0.47 is the face coming at you; 0.5 the
  nose passing; 0.88 the tail leaving); both paused-frame options skip the click and the sound;
  `&introVolume=0.3`. **Cmd/Ctrl+K**, then type "intro", replays without a reload. To see a paused rush frame
  un-blurred, set the `.intro-3d` canvas's `style.filter` to `none` in the console.
- **Boot:** the overlay is in the first render, so the half-built map is never seen. The opener waits up to 2 s
  for the network data; if the server is down it holds a moment and goes straight to the train.
- **Weight:** three.js and the train model load lazily and are ready about 0.3 s after they start; if they can't
  (no WebGL, no model file), the opener just fades out into the UI. Without `train.glb` a stand-in train is used.

## The train model

`scripts/convert_train_model.py` bakes the SketchUp COLLADA export (`Metro Madrid Serie 8000 4º`, a full 6-car
formation, 113 m, 726k triangles) into `web/public/intro/train.glb` (26.5 MB). Re-run it with
`uv run python scripts/convert_train_model.py` if the source changes. It is scaled to 3.7 m tall for the scene.
**The rush leaves out the yellow interior handrails and the bogies** (they were 75% of the triangles and are not
visible from track level), so it draws about 180k triangles; with all 726k a frame took seconds, with 180k the
rush ran at the screen's full rate (541 frames in 4.5 s, longest gap 9 ms). The hidden materials are named in
`stage/loadModel.js`. The file itself is still 26.5 MB: the converter could drop those parts too (about 15 MB),
or share the repeated cars (about 10 MB).

## How it's built

No new dependencies: Anime.js 4.5 for the opener's and the rush's timing, three.js 0.186 for the train, Web
Audio for the sound.

- `web/src/intro/introStore.js`: which intro plays, the session gate, `playIntro()`.
- `web/src/intro/Intro.jsx`: the overlay (the click, the background, SVG, canvas, speaker, Skip) and the hand-offs.
- `web/src/intro/sound.js`: the sound engine: the scale, the phrases, the piano voice and the effects.
- `web/src/intro/variants/{network,common}.js`: the opener (with its sound cues on its timeline).
- `web/src/intro/stage/{rush,loadModel,standInTrain}.js`: the rush, the model loader, the fallback train.
- `web/src/intro/intro.css`; one line each in `main.jsx`, `App.jsx` and `CommandPalette.jsx`.

## Known limits

- **Phones:** a tall screen is only a sliver wide, so the train's face shows for a moment before it sweeps by
  (the view is widened a little to help). The pass itself works.
- **Frame rate on other machines** is unmeasured; it ran at full rate on the one this was built on, with the
  lighter model.
- The model's doors are baked into the body, so they don't open here; the windows are see-through glass.
- The first-load model is 26.5 MB (it loads while the opener plays); see the options above to shrink it.

## Done when

The opener hands over to the rush and the UI appears behind it; Click to begin, Without sound, the speaker
button, Skip, the session gate and the palette replay work; the rush looks right on a desktop in light and dark;
no console errors; the build passes. Nothing is committed.
