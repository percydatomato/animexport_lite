"""blender -b X.blend -P import_dump.py -- OUT.json : everything the IMPORT side needs in one pass:
the scene["animexport_v2"] metadata (or null), per rig the action name/frame range/armature OBJECT
matrix, and per frame of its action the 19 NM bones' deform matrices (armature space, same as
dump_pose.py -> usable by the blend2rom logic)."""
import bpy
import json
import sys

out = sys.argv[sys.argv.index("--") + 1]
NAMES = ["pelvis", "lower_ab", "upper_body", "neck", "head", "lower_left_leg", "upper_left_leg",
         "left_foot", "left_hand", "left_fingers", "lower_left_arm", "upper_left_arm",
         "lower_right_leg", "upper_right_leg", "right_foot", "lower_right_arm", "right_hand",
         "right_fingers", "upper_right_arm"]
sc = bpy.context.scene
meta = None
v = sc.get("animexport_v2")
if v:
    try:
        meta = json.loads(v)
    except ValueError:
        meta = None
res = {"meta": meta, "rigs": {}}
for o in bpy.data.objects:
    if o.type != "ARMATURE" or not o.animation_data or not o.animation_data.action:
        continue
    a = o.animation_data.action
    f0, f1 = int(a.frame_range[0]), int(a.frame_range[1])
    rest = {b.name: b.matrix_local.inverted() for b in o.data.bones}
    frames = []
    for f in range(f0, f1 + 1):
        sc.frame_set(f)
        frames.append([[x for r in (o.pose.bones[n].matrix @ rest[n]) for x in r] for n in NAMES])
    res["rigs"][o.name] = dict(action=a.name, first=f0, last=f1, nf=f1 - f0 + 1,
                               matrix=[float(x) for r in o.matrix_world for x in r],
                               scale=[float(x) for x in o.scale],
                               frames=frames)
    print("DUMP", o.name, a.name, f0, f1)
json.dump(res, open(out, "w"))
