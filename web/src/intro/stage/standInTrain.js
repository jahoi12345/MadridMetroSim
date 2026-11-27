// A stand-in Metro train built in code, used until a real model is dropped into web/public/intro/train.glb.
// Three cars with real door openings and sliding door panels, windows, an interior with benches and light
// strips, bogies and wheels, on a track beside a platform. Units are metres, Y up, the train runs along X
// and is centred on the origin with its floor on y = 0 (the same frame the converted model is placed in).
import * as THREE from "three";
import { RoundedBoxGeometry } from "three/examples/jsm/geometries/RoundedBoxGeometry.js";

const CAR_L = 17, CAR_W = 2.8, GAP = 0.5, FLOOR = 0.95, WALL_TOP = 3.4;
const DOORS = [-5.6, 0, 5.6]; // door centres along a car
const DOOR_OPEN = 0.65; // how far each panel slides
export const TRAIN_LENGTH = 3 * CAR_L + 2 * GAP;

export function buildStandIn() {
  const root = new THREE.Group();
  const doors = [], glassMats = [], lightMats = [], lights = [];
  const std = (color, extra = {}) => new THREE.MeshStandardMaterial({ color, roughness: 0.6, metalness: 0.1, side: THREE.DoubleSide, ...extra });
  const M = {
    body: std(0xf1f2f0), red: std(0xe8112d), blue: std(0x0039a6), floor: std(0x6d7178), dark: std(0x23262b), wheel: std(0x2b2e33, { metalness: 0.6 }),
    seat: std(0x0039a6, { roughness: 0.8 }), door: std(0xe6e8eb), pole: std(0xc9ccd1, { metalness: 0.7 }),
    glass: std(0x1a2433, { roughness: 0.15, metalness: 0.5, transparent: true, opacity: 0.7, emissive: 0xffe3a3, emissiveIntensity: 0 }),
    light: new THREE.MeshStandardMaterial({ color: 0xffffff, emissive: 0xfff2c7, emissiveIntensity: 0 }),
    tail: new THREE.MeshStandardMaterial({ color: 0xff3b30, emissive: 0xff1a10, emissiveIntensity: 0 }),
    rail: std(0x8a8f96, { metalness: 0.8 }), ballast: std(0x4a4d52), platform: std(0x9a9ea5), edge: std(0xf2c200),
  };
  glassMats.push(M.glass);
  lightMats.push(M.light, M.tail);

  const box = (w, h, d, x, y, z, material, parent) => {
    const m = new THREE.Mesh(new THREE.BoxGeometry(w, h, d), material);
    m.position.set(x, y, z);
    parent.add(m);
    return m;
  };

  const buildCar = (ox) => {
    const g = new THREE.Group();
    g.position.x = ox;
    root.add(g);
    box(CAR_L, 0.2, CAR_W - 0.1, 0, FLOOR - 0.1, 0, M.floor, g);
    const roof = new THREE.Mesh(new RoundedBoxGeometry(CAR_L, 0.4, CAR_W, 3, 0.16), M.body);
    roof.position.set(0, WALL_TOP + 0.1, 0);
    g.add(roof);
    for (const e of [-1, 1]) box(0.1, WALL_TOP - FLOOR, CAR_W - 0.1, e * (CAR_L / 2 - 0.05), (WALL_TOP + FLOOR) / 2, 0, M.body, g);

    for (const s of [1, -1]) {
      const z = s * (CAR_W / 2 - 0.05);
      const cuts = [-CAR_L / 2, ...DOORS.flatMap((d) => [d - 0.7, d + 0.7]), CAR_L / 2];
      for (let i = 0; i < cuts.length; i += 2) { // the wall between doors: body, a red band, a window, the top
        const w = cuts[i + 1] - cuts[i], cx = (cuts[i] + cuts[i + 1]) / 2;
        box(w, 1.25, 0.1, cx, 1.225, z, M.body, g);
        box(w, 0.4, 0.115, cx, 1.2, z, M.red, g);
        box(w, 0.1, 0.115, cx, 1.62, z, M.blue, g);
        box(w, 1.1, 0.06, cx, 2.4, z, M.glass, g);
        box(w, 0.45, 0.1, cx, 3.175, z, M.body, g);
        if (w > 3) for (const bx of [-1, 1]) { // benches along the wall, with backs
          box(w - 0.5, 0.45, 0.5, cx, FLOOR + 0.225, s * (CAR_W / 2 - 0.35), M.seat, g);
          box(w - 0.5, 0.5, 0.08, cx, FLOOR + 0.7, s * (CAR_W / 2 - 0.12), M.seat, g);
          break;
        }
      }
      for (const d of DOORS) {
        box(1.4, 0.4, 0.1, d, 0.8, z, M.body, g); // sill
        box(1.4, 0.4, 0.1, d, 3.2, z, M.body, g); // lintel
        for (const side of [-1, 1]) { // two sliding panels, just outside the wall so they slide over it
          const panel = box(DOOR_OPEN, 2.0, 0.06, d + side * (DOOR_OPEN / 2), 2.0, s * (CAR_W / 2 + 0.02), M.door, g);
          box(0.35, 1.0, 0.02, 0, 0.35, 0.03, M.glass, panel);
          doors.push({ mesh: panel, x0: panel.position.x, dx: side * (DOOR_OPEN - 0.02) });
        }
        for (const side of [-1, 1]) { // a pole beside the door
          const pole = new THREE.Mesh(new THREE.CylinderGeometry(0.03, 0.03, WALL_TOP - FLOOR, 8), M.pole);
          pole.position.set(d + side * 0.9, (WALL_TOP + FLOOR) / 2, s * (CAR_W / 2 - 0.25));
          g.add(pole);
        }
      }
    }
    for (const lz of [-0.55, 0.55]) box(CAR_L - 2, 0.04, 0.22, 0, WALL_TOP - 0.05, lz, M.light, g); // ceiling light strips
    const lamp = new THREE.PointLight(0xfff0cc, 0, 24, 1.2);
    lamp.position.set(0, WALL_TOP - 0.4, 0);
    g.add(lamp);
    lights.push(lamp);
    for (const bx of [-5.8, 5.8]) { // bogies
      box(2.2, 0.3, 1.9, bx, 0.62, 0, M.dark, g);
      for (const wx of [-0.9, 0.9]) for (const wz of [-0.8, 0.8]) {
        const wheel = new THREE.Mesh(new THREE.CylinderGeometry(0.46, 0.46, 0.14, 24), M.wheel);
        wheel.rotation.x = Math.PI / 2;
        wheel.position.set(bx + wx, 0.46, wz);
        g.add(wheel);
      }
    }
  };
  const centres = [-(CAR_L + GAP), 0, CAR_L + GAP];
  centres.forEach(buildCar);
  for (const bx of [-(CAR_L + GAP) / 2, (CAR_L + GAP) / 2]) box(GAP + 0.3, 2.6, 2.3, bx, 2.1, 0, M.dark, root); // bellows
  for (const lz of [-0.8, 0.8]) {
    box(0.08, 0.22, 0.3, -TRAIN_LENGTH / 2 - 0.02, 1.2, lz, M.light, root); // headlights
    box(0.08, 0.2, 0.28, TRAIN_LENGTH / 2 + 0.02, 1.2, lz, M.tail, root); // tail lights
  }

  // The track, a platform on the far side, and the ground.
  const world = new THREE.Group();
  for (const rz of [-0.72, 0.72]) box(120, 0.14, 0.12, 0, 0.07, rz, M.rail, world);
  box(120, 0.1, 3.6, 0, 0.05, 0, M.ballast, world);
  const sleepers = new THREE.InstancedMesh(new THREE.BoxGeometry(0.3, 0.1, 2.2), M.dark, 100);
  const tmp = new THREE.Object3D();
  for (let i = 0; i < 100; i++) { tmp.position.set(-60 + i * 1.2, 0.1, 0); tmp.updateMatrix(); sleepers.setMatrixAt(i, tmp.matrix); }
  world.add(sleepers);
  box(120, 1.0, 6, 0, 0.5, -4.9, M.platform, world);
  box(120, 0.02, 0.35, 0, 1.01, -2.2, M.edge, world);

  const anchors = {
    door: new THREE.Vector3(0, 2.0, 1.45), bogie: new THREE.Vector3(5.8, 0.55, 1.0),
    window: new THREE.Vector3(-2.8, 2.4, 1.45), lighting: new THREE.Vector3(0, 3.3, 0.55),
  };
  return { group: root, world, doors, glassMats, lightMats, lights, anchors, kind: "stand-in", length: TRAIN_LENGTH, width: CAR_W };
}
