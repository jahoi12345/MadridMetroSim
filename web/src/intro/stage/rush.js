// The transition into the UI: your Serie 8000 comes at you down a track that runs at 45 degrees to your view, nose
// first with its headlights on, passes within a couple of metres on your right, and the whole flank sweeps by,
// smeared by a horizontal motion blur. The opener behind it holds until the settling phrase begins, then fades to
// the live UI, which shows through the train's see-through windows and is simply there when the tail has gone
// the screen. Loaded lazily (it carries three.js and the 26 MB model) while the opener plays.
import * as THREE from "three";
import { animate } from "animejs";
import { buildStandIn, TRAIN_LENGTH } from "./standInTrain.js";
import { loadTrainModel } from "./loadModel.js";

const RUSH_MS = 2300;
const BLUR_PX = 60; // horizontal motion blur at full speed
const OVERSCAN = 1.5; // the canvas is this much wider than the screen, so the blur never samples beyond the edge (it would go see-through)
const CAM = { y: 1.5, fov: 60 }; // standing by the track, looking straight ahead; the view widens on a tall screen (see resize)
const PHI = Math.PI / 4; // the track runs at 45 degrees to the view
const DIR = new THREE.Vector3(Math.sin(PHI), 0, Math.cos(PHI)); // the train's direction: to the right, and towards you
const ACROSS = new THREE.Vector3(Math.cos(PHI), 0, -Math.sin(PHI)); // from you across to the track
const MISS = 2.7; // the track's centre line passes this close to you
const PASS_POINT = ACROSS.clone().multiplyScalar(MISS);
const S0 = -70; // the nose starts this far before the point where it passes you
const TAIL_AFTER = 25; // and the rush ends when the tail is this far beyond it
const EASE = 1.5; // slow while it approaches, fast as it goes by
const ERASE_GAP = 0.4; // the track is cut this far behind the tail (m), so no gap shows between the two
const SETTLE_MS = 560; // the settling phrase (sound.js) takes this long from its first note to its last
const REVEAL = [0.985 - SETTLE_MS / RUSH_MS, 0.92]; // the opener fades to the UI from the settling phrase's first note until the tail clears the screen (it passes you at 0.91)
const smooth = (a, b, x) => { const t = Math.min(1, Math.max(0, (x - a) / (b - a))); return t * t * (3 - 2 * t); };
const NS = "http://www.w3.org/2000/svg";
const quiet = new Proxy({}, { get: () => () => {} });

export async function createRush({ canvas, bg, svg, sound = quiet }) {
  const began = performance.now();
  const overlay = bg.parentElement;
  const renderer = new THREE.WebGLRenderer({ canvas, antialias: true, alpha: true });
  renderer.setPixelRatio(1); // it is blurred anyway, and the canvas is wider than the screen
  renderer.setClearColor(0x000000, 0);

  const scene = new THREE.Scene();
  scene.add(new THREE.HemisphereLight(0xffffff, 0x555a63, 1.4));
  const key = new THREE.DirectionalLight(0xffffff, 2.4); // from your side, so the flank facing you is lit
  key.position.set(-6, 10, 14);
  scene.add(key);

  const train = (await loadTrainModel().catch((err) => { console.warn("intro: the train model failed to load, using the stand-in", err); return null; })) ?? buildStandIn();
  const length = train.length ?? TRAIN_LENGTH;
  // Both ends of the real train are cabs; the stand-in's front is its -x end. Turn it so the front leads along DIR.
  const lead = train.kind === "stand-in" ? -1 : 1;
  train.group.rotation.y = Math.atan2(-Math.cos(PHI), Math.sin(PHI)) + (lead > 0 ? 0 : Math.PI);
  scene.add(train.group);

  // Headlights on the front: a warm beam down the track, and the two lamps themselves.
  const spot = new THREE.SpotLight(0xfff0cc, 4000, 150, 0.4, 0.7, 2);
  spot.position.set(lead * length / 2, 1.1, 0);
  spot.target.position.set(lead * (length / 2 + 40), 0.3, 0);
  train.group.add(spot, spot.target);
  const bulbMat = new THREE.MeshBasicMaterial({ color: 0xfffbe6 });
  for (const z of [-0.7, 0.7]) {
    const bulb = new THREE.Mesh(new THREE.SphereGeometry(0.14, 12, 8), bulbMat);
    bulb.position.set(lead * (length / 2 - 0.15), 1.05, z);
    train.group.add(bulb);
  }

  // Rails and sleepers, and a row of lamps beyond them, along the same line the train runs on.
  const track = new THREE.Group();
  track.position.copy(PASS_POINT);
  track.rotation.y = Math.atan2(-Math.cos(PHI), Math.sin(PHI));
  const railMat = new THREE.MeshStandardMaterial({ color: 0x9aa0a8, metalness: 0.7, roughness: 0.4 });
  const ballastMat = new THREE.MeshStandardMaterial({ color: 0x2e3136 });
  const sleeperMat = new THREE.MeshStandardMaterial({ color: 0x4a4d52 });
  const lampMat = new THREE.MeshBasicMaterial({ color: 0xfff2c7 });
  for (const z of [-0.72, 0.72]) {
    const rail = new THREE.Mesh(new THREE.BoxGeometry(340, 0.12, 0.1), railMat);
    rail.position.set(10, 0.07, z);
    track.add(rail);
  }
  const ballast = new THREE.Mesh(new THREE.BoxGeometry(340, 0.06, 3.4), ballastMat);
  ballast.position.set(10, 0.03, 0);
  track.add(ballast);
  const SLEEPERS = 520;
  const sleepers = new THREE.InstancedMesh(new THREE.BoxGeometry(0.26, 0.1, 2.4), sleeperMat, SLEEPERS);
  const tmp = new THREE.Object3D();
  for (let i = 0; i < SLEEPERS; i++) { tmp.position.set(-160 + i * 0.65, 0.09, 0); tmp.updateMatrix(); sleepers.setMatrixAt(i, tmp.matrix); }
  track.add(sleepers);
  // The track is erased just behind the tail: one clipping plane, square to the train and moving with its rear end,
  // cuts away everything the train has left behind (rails, ballast, sleepers and lamps alike), so the train seems
  // to take the track with it. `show` moves the plane.
  renderer.localClippingEnabled = true;
  const erase = new THREE.Plane(DIR.clone(), 0);
  for (const m of [railMat, ballastMat, sleeperMat, lampMat]) m.clippingPlanes = [erase];
  for (let x = -150; x <= 170; x += 15) {
    const lamp = new THREE.Mesh(new THREE.SphereGeometry(0.25, 12, 8), lampMat);
    lamp.position.set(x, 4.5, -4.2);
    track.add(lamp);
  }
  scene.add(track);

  const camera = new THREE.PerspectiveCamera(CAM.fov, 1, 0.05, 400);
  let fov = CAM.fov;
  camera.position.set(0, CAM.y, 0);
  camera.lookAt(0, CAM.y, -10);
  const S1 = length + TAIL_AFTER;
  const tOf = (s) => ((s - S0) / (S1 - S0)) ** (1 / EASE);
  const tPass = tOf(0);
  const resize = () => {
    renderer.setSize(innerWidth * OVERSCAN, innerHeight, false);
    camera.aspect = (innerWidth * OVERSCAN) / innerHeight;
    // On a tall screen the view is only a sliver wide, so the train's face would not show until it was past. Widen it.
    const screenAspect = innerWidth / innerHeight;
    fov = screenAspect < 1 ? Math.min(95, CAM.fov + (1 - screenAspect) * 60) : CAM.fov;
    camera.fov = fov;
    camera.updateProjectionMatrix();
  };

  // The blur is an SVG filter on the canvas: horizontal only, so the livery stripes stay sharp and the doors and
  // windows streak, as they do on a real fast pass.
  const defs = document.createElementNS(NS, "svg");
  defs.setAttribute("width", "0");
  defs.setAttribute("height", "0");
  defs.style.position = "absolute";
  const filter = document.createElementNS(NS, "filter");
  filter.id = "intro-rush-blur";
  filter.setAttribute("x", "-10%"); filter.setAttribute("width", "120%"); filter.setAttribute("y", "0"); filter.setAttribute("height", "100%");
  const blur = document.createElementNS(NS, "feGaussianBlur");
  blur.setAttribute("stdDeviation", "0 0");
  filter.append(blur);
  defs.append(filter);
  overlay.append(defs);

  // t = 0: the nose is far down the track; t = 1: the tail has just gone by.
  const show = (t) => {
    const s = S0 + (S1 - S0) * t ** EASE;
    const half = length / 2;
    train.group.position.set(PASS_POINT.x + (s - half) * DIR.x, 0, PASS_POINT.z + (s - half) * DIR.z);
    erase.constant = -(DIR.dot(PASS_POINT) + s - length - ERASE_GAP); // everything this far behind the tail, and further, is gone
    const stay = 1 - smooth(REVEAL[0], REVEAL[1], t); // the opener holds while the train goes by, then gives way to the UI
    bg.style.opacity = stay.toFixed(3);
    svg.style.opacity = stay.toFixed(3);
    const px = BLUR_PX * smooth(-12, 2, s) * (1 - smooth(S1 - 40, S1 - 6, s)); // sharp while it approaches, smeared as it goes by
    blur.setAttribute("stdDeviation", `${px.toFixed(1)} 0`);
    canvas.style.filter = px > 0.5 ? "url(#intro-rush-blur)" : "none";
    canvas.style.opacity = smooth(0, 0.12, t).toFixed(3); // the track and lamps come up as the approach begins, not before
    renderer.render(scene, camera);
  };

  // Compile the shaders and upload the model now, while the opener plays, so the rush itself doesn't hitch.
  resize();
  renderer.compile(scene, camera);
  // One render with nothing culled, so the whole 94 m train is uploaded now and not as it comes into view.
  const meshes = [];
  scene.traverse((o) => { if (o.isMesh) meshes.push(o); });
  for (const o of meshes) o.frustumCulled = false;
  renderer.render(scene, camera);
  for (const o of meshes) o.frustumCulled = true;
  show(0);
  const onResize = () => { resize(); show(0); };
  addEventListener("resize", onResize);
  console.debug(`intro: the train rush is ready (${train.kind}) after ${Math.round(performance.now() - began)} ms`);

  let anim = null, disposed = false;
  return {
    show,
    play(onEnd) {
      // The sound, on the rush's own progress, and the third part of the intro's one piece: an approach (the opening
      // phrase an octave lower, landing as a chord on A as the nose goes by), the whoosh and a bogie clattering over each rail joint
      // while the flank sweeps past, and the opening phrase settling home as the tail clears and the UI is there
      // (the relief). A low rumble sits under all of it.
      const cues = [
        [0, () => sound.rumble(RUSH_MS)], [0, () => sound.approach(tPass * RUSH_MS)], [tPass - 0.1, () => sound.pass()],
        [0.985 - SETTLE_MS / RUSH_MS, () => sound.settle()],
      ];
      for (let i = 0; i < 12; i++) cues.push([tPass + 0.02 + (i * (0.94 - tPass - 0.02)) / 11, () => sound.clack(0.3 + 0.07 * (i % 3))]);
      cues.sort((a, b) => a[0] - b[0]);
      const p = { t: 0 };
      anim = animate(p, {
        t: 1, duration: RUSH_MS, ease: "linear",
        onUpdate: () => { while (cues.length && p.t >= cues[0][0]) cues.shift()[1](); show(p.t); },
        onComplete: onEnd,
      });
    },
    dispose() {
      if (disposed) return; // the overlay's hand-off and its unmount both call this
      disposed = true;
      anim?.pause();
      removeEventListener("resize", onResize);
      defs.remove();
      scene.traverse((o) => {
        o.geometry?.dispose();
        o.dispose?.();
        for (const m of Array.isArray(o.material) ? o.material : o.material ? [o.material] : []) { m.map?.dispose(); m.dispose(); }
      });
      renderer.dispose();
      renderer.forceContextLoss();
    },
  };
}
