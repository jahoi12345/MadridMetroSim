// The intro's train: the OBJ from tools/glb_to_obj.py -> MadridMetro/Intro/train.usdz (macOS SceneKit + ModelIO).
//   swift tools/convert_train.swift <dir with train.obj> MadridMetro/Intro/train.usdz
import Foundation
import ModelIO
import SceneKit
import SceneKit.ModelIO

let args = CommandLine.arguments
guard args.count == 3 else { print("usage: convert_train.swift <obj dir> <out.usdz>"); exit(1) }
let obj = URL(fileURLWithPath: args[1]).appendingPathComponent("train.obj")
let out = URL(fileURLWithPath: args[2])
let asset = MDLAsset(url: obj)
asset.loadTextures()
let scene = SCNScene(mdlAsset: asset)
var tris = 0
scene.rootNode.enumerateHierarchy { n, _ in
    tris += n.geometry?.elements.reduce(0) { $0 + $1.primitiveCount } ?? 0
}
let ok = scene.write(to: out, options: nil, delegate: nil, progressHandler: nil)
print("\(tris) triangles; wrote \(ok) -> \(out.path)")
