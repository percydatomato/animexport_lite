"""pairblend_ground: like pairblend.py but for GROUND-SPECIAL pairs (People's Elbow 0x3E3D/0x3E3E): A and B face the SAME way, B's anchor ahead of A by PAIR_DZ along record z (live capture fks1 2026-12-02: 126-130 u; default -128).
x_A = x_B + (0, 0, PAIR_DZ) (record space, no yaw)."""
import bpy, sys, math
from mathutils import Matrix
argv = sys.argv[sys.argv.index("--") + 1:]
BFILE, OUT = argv[0], argv[1]
S = 0.01
AX = Matrix(((1, 0, 0, 0), (0, 0, -1, 0), (0, 1, 0, 0), (0, 0, 0, 1)))
C = Matrix.Scale(S, 4) @ Matrix.Rotation(math.pi, 4, "Z") @ AX
import os
DZ = float(os.environ.get("PAIR_DZ", "-128"))
T = Matrix(((1, 0, 0, 0), (0, 1, 0, 0), (0, 0, 1, DZ), (0, 0, 0, 1)))   # same facing, B ahead by -DZ (live capture)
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
rigB.matrix_world = C @ T @ C.inverted()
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
