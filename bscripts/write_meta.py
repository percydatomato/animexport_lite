"""blender -b X.blend -P write_meta.py -- META.json : stamp animexport metadata into the scene
custom properties (scene["animexport_v2"]) and save the blend. META.json carries everything the
ROM side knows (mode, rom name/md5/path, per-role ids/rec/header/toki1, placement); the rig and
action names + armature OBJECT matrices are read here so they match what was actually saved."""
import bpy
import json
import sys

meta_path = sys.argv[sys.argv.index("--") + 1]
meta = json.load(open(meta_path))

rigs = {}
for o in bpy.data.objects:
    if o.type != "ARMATURE" or not o.animation_data or not o.animation_data.action:
        continue
    a = o.animation_data.action
    rigs[o.name] = dict(action=a.name,
                        first=int(a.frame_range[0]), last=int(a.frame_range[1]),
                        matrix=[float(x) for r in o.matrix_world for x in r],
                        scale=[float(x) for x in o.scale])
meta["rigs"] = rigs
# per-role armature name: single -> the one rig is A; pair -> names starting "B_" are role B
names = sorted(rigs)
if meta.get("mode") == "pair":
    groups = {"A": [n for n in names if not n.startswith("B_")],
              "B": [n for n in names if n.startswith("B_")]}
else:
    groups = {"A": names}
for role, r in groups.items():
    if len(r) == 1 and role in meta.get("roles", {}):
        meta["roles"][role]["armature"] = r[0]
        meta["roles"][role]["action"] = rigs[r[0]]["action"]

sc = bpy.context.scene
sc["animexport_v2"] = json.dumps(meta)
bpy.ops.wm.save_mainfile()
print("META saved to", bpy.data.filepath)
