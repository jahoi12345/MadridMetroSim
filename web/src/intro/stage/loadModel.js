// Loads web/public/intro/train.glb when it exists (made by scripts/convert_train_model.py from the SketchUp
// COLLADA export) and stands it in the frame the rush uses: as tall as the stand-in (3.7 m), centred on the
// origin, floor on y = 0, running along X with the logo side towards +z. Returns null when there is no model,
// and the stand-in train is used instead.
import * as THREE from "three";
import { GLTFLoader } from "three/examples/jsm/loaders/GLTFLoader.js";

const url = `${import.meta.env.BASE_URL}intro/train.glb`;
const HEIGHT = 3.7;
// Material names in train.glb: the handrails, and the two aluminium textures the bogies use.
const HIDDEN = new Set(["Color_D04", "__Metal_Aluminum_Anodized_1", "__Metal_Aluminum_Anodized_1_0"]);

// The dev server answers a missing file with the app's index.html, so check the content type too.
async function exists() {
  try {
    const r = await fetch(url, { method: "HEAD" });
    return r.ok && !(r.headers.get("content-type") || "").includes("text/html");
  } catch { return false; }
}

export async function loadTrainModel() {
  if (!(await exists())) return null;
  const gltf = await new GLTFLoader().loadAsync(url);
  const model = gltf.scene;
  // The converter also bakes crease edges (a line-art look); the rush doesn't use them, so don't upload them.
  const edges = [];
  model.traverse((o) => { if (o.isLineSegments) edges.push(o); });
  for (const o of edges) { o.geometry.dispose(); o.removeFromParent(); }
  model.updateMatrixWorld(true);
  const box = new THREE.Box3().setFromObject(model);
  const size = box.getSize(new THREE.Vector3()), centre = box.getCenter(new THREE.Vector3());
  const s = HEIGHT / size.y;
  model.scale.setScalar(s);
  model.position.set(-centre.x * s, -box.min.y * s, -centre.z * s);
  // (measured above with everything in, so the train stands at the same height as before)
  // Leave out the parts a track-level pass can't show: the yellow interior handrails (41% of all the triangles,
  // seen only dimly through the windows) and the bogies (34%, below the skirt). That is 726k triangles down to
  // about 180k, which a laptop GPU can draw at full rate.
  const unseen = [];
  model.traverse((o) => { if (o.isMesh && HIDDEN.has(o.material?.name)) unseen.push(o); });
  for (const o of unseen) { o.geometry.dispose(); o.removeFromParent(); }
  const group = new THREE.Group();
  group.add(model);
  return { group, kind: "model", length: size.x * s, width: size.z * s, height: HEIGHT };
}
