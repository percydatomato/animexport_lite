"""pairblend_free: blender -b A.blend -P pairblend_free.py -- B.blend OUT.blend; B placed in BLENDER space by env PAIR_YAW (deg about Z), PAIR_TX, PAIR_TY (Blender units) - for unpaired moves (running ground attacks vs a lying man).
transform x_A = TY x_B + TT (TY = yaw 180, TT = (-0.1, 0, -75.7), record space, column vectors)."""
import bpy, sys, math
from mathutils import Matrix
argv = sys.argv[sys.argv.index("--") + 1:]
BFILE, OUT = argv[0], argv[1]
S = 0.01
AX = Matrix(((1, 0, 0, 0), (0, 0, -1, 0), (0, 1, 0, 0), (0, 0, 0, 1)))
C = Matrix.Scale(S, 4) @ Matrix.Rotation(math.pi, 4, "Z") @ AX
import os
YAW = math.radians(float(os.environ.get("PAIR_YAW", "90")))
TXY = (float(os.environ.get("PAIR_TX", "0")), float(os.environ.get("PAIR_TY", "0")))
with bpy.data.libraries.load(BFILE, link=False) as (src, dst):
    dst.objects = list(src.objects)
    dst.actions = list(src.actions)
new = []
for o in dst.objects:
    o.name = "B_" + o.name
    bpy.context.scene.collection.objects.link(o)
    new.append(o)
for a in dst.actions:
    a.name = "B_" + a.name
rigB = [o for o in new if o.type == "ARMATURE"][0]
rigB.matrix_world = Matrix.Translation((TXY[0], TXY[1], 0)) @ Matrix.Rotation(YAW, 4, "Z")   # Blender space, free placement
for o in new:
    if o.type == "MESH":
        o.parent = rigB
        for m in o.modifiers:
            if m.type == "ARMATURE":
                m.object = rigB
rigA = [o for o in bpy.data.objects if o.type == "ARMATURE" and not o.name.startswith("B_")][0]
acts = [a for a in bpy.data.actions if not a.name.startswith("B_") and "stance" not in a.name.lower()]
bacts = [a for a in bpy.data.actions if a.name.startswith("B_") and "stance" not in a.name.lower()]
rigA.animation_data.action = acts[0]
rigB.animation_data_create(); rigB.animation_data.action = bacts[0]
sc = bpy.context.scene
sc.frame_end = max(int(acts[0].frame_range[1]), int(bacts[0].frame_range[1]))
bpy.ops.file.pack_all()
bpy.ops.wm.save_as_mainfile(filepath=OUT)
print("saved", OUT, acts[0].name, bacts[0].name, sc.frame_end)
