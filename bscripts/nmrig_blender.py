"""Blender: rig.json (nmrig_export) -> armature + skinned textured mesh + one action per anim.
run: blender -b -P nmrig_blender.py -- OUTDIR NAME
NM record space (x = wrestler-left, y = up, z = front) -> Blender (-x, z, y), facing -Y, 1 unit = 1 cm.
Every vertex has weight 1.0 on exactly one bone (NM parts are rigid; seams use the
neighbour bone, exactly as the game draws them). 15 fps = NM stored frame rate."""
import json
import os
import sys

import bpy
from mathutils import Matrix, Vector

argv = sys.argv[sys.argv.index("--") + 1:]
OUT, NAME = argv[0], argv[1]
D = json.load(open(os.path.join(OUT, "rig.json")))
S = 0.01
AX = Matrix(((1, 0, 0, 0), (0, 0, -1, 0), (0, 1, 0, 0), (0, 0, 0, 1)))
C = Matrix.Scale(S, 4) @ Matrix.Rotation(3.141592653589793, 4, "Z") @ AX   # faces -Y = Blender front view
CI = C.inverted()

bpy.ops.wm.read_factory_settings(use_empty=True)
sc = bpy.context.scene
sc.render.fps = int(D.get("fps", 15))

NAMES = D["bones"]
ANAT = {1: 0, 2: 1, 3: 2, 7: 1, 14: 1, 12: 3, 19: 3}     # parent id 0 in the ROM table -> anatomical
par = {}
for b in range(1, 20):
    p = D["parent"][b - 1]
    par[b] = p if p > 0 else ANAT.get(b, 0)
heads = {b: C @ Vector((D["offs"][b - 1][0], D["offs"][b - 1][1], 0.0)) for b in range(1, 20)}
kids = {b: [c for c in range(1, 20) if par[c] == b] for b in range(1, 20)}

arm_d = bpy.data.armatures.new(NAME + "_rig")
arm = bpy.data.objects.new(NAME + "_rig", arm_d)
sc.collection.objects.link(arm)
bpy.context.view_layer.objects.active = arm
bpy.ops.object.mode_set(mode="EDIT")
eb = {}
r = arm_d.edit_bones.new("root")
r.head, r.tail = Vector((0, 0, 0)), Vector((0, 0.2, 0))
eb[0] = r
for b in sorted(range(1, 20), key=lambda x: (x != 1, x)):
    e = arm_d.edit_bones.new(NAMES[b - 1])
    e.head = heads[b]
    ch = kids[b]
    if len(ch) == 1 and (heads[ch[0]] - heads[b]).length > 0.01:
        e.tail = heads[ch[0]]
    else:
        d = heads[b] - heads[par[b]] if par[b] else Vector((0, 0, 0.1))
        if d.length < 0.01:
            d = Vector((0, 0, 0.1))
        e.tail = heads[b] + d.normalized() * 0.06
    eb[b] = e
for b in range(1, 20):
    eb[b].parent = eb[par[b]]
bpy.ops.object.mode_set(mode="OBJECT")

# one mesh, a material per part texture, a vertex group per bone
verts, faces, uvs, mats, vg = [], [], [], [], []
mat_list = []
for m in D["meshes"]:
    base = len(verts)
    verts += [tuple(C @ Vector(v)) for v in m["pos"]]
    vg += m["bone"]
    mi = len(mat_list)
    mat_list.append(m)
    for f in m["faces"]:
        faces.append(tuple(base + i for i in f))
        uvs.append([m["uv"][i] for i in f])
        mats.append(mi)
me = bpy.data.meshes.new(NAME)
me.from_pydata(verts, [], faces)
uvl = me.uv_layers.new(name="UVMap")
for poly, fu in zip(me.polygons, uvs):
    poly.material_index = mats[poly.index]
    poly.use_smooth = False
    for li, uv in zip(poly.loop_indices, fu):
        uvl.data[li].uv = uv
for m in mat_list:
    mat = bpy.data.materials.new(m["name"])
    mat.use_nodes = True
    nt = mat.node_tree
    bsdf = nt.nodes["Principled BSDF"]
    bsdf.inputs["Roughness"].default_value = 0.8
    tx = nt.nodes.new("ShaderNodeTexImage")
    tx.image = bpy.data.images.load(os.path.join(OUT, "textures", m["tex"]))
    tx.interpolation = "Closest"
    nt.links.new(tx.outputs["Color"], bsdf.inputs["Base Color"])
    nt.links.new(tx.outputs["Alpha"], bsdf.inputs["Alpha"])
    if hasattr(mat, "surface_render_method"):
        mat.surface_render_method = "DITHERED"
    mat.use_backface_culling = False
    me.materials.append(mat)
ob = bpy.data.objects.new(NAME, me)
sc.collection.objects.link(ob)
groups = {0: ob.vertex_groups.new(name="root")}
for b in range(1, 20):
    groups[b] = ob.vertex_groups.new(name=NAMES[b - 1])
for i, b in enumerate(vg):
    groups[b].add([i], 1.0, "REPLACE")
ob.parent = arm
mod = ob.modifiers.new("Armature", "ARMATURE")
mod.object = arm

# actions: game draw matrix W (row vectors, bind space) -> deform C W^T C^-1
rest = {b: arm_d.bones[NAMES[b - 1]].matrix_local.copy() for b in range(1, 20)}
rest[0] = arm_d.bones["root"].matrix_local.copy()
order = [1, 2, 3, 4, 5, 7, 14, 6, 8, 13, 15, 12, 19, 11, 9, 10, 16, 17, 18]
arm.animation_data_create()
for pb in arm.pose.bones:
    pb.rotation_mode = "QUATERNION"
first = None
for an in D["anims"]:
    act = bpy.data.actions.new(an["name"])
    act.use_fake_user = True
    arm.animation_data.action = act
    for fi, fr in enumerate(an["frames"]):
        pose = {0: rest[0]}
        for b in order:
            T = Matrix(fr[b - 1]).transposed()
            pose[b] = C @ T @ CI @ rest[b]
            p = par[b]
            local_rest = rest[p].inverted() @ rest[b]
            basis = local_rest.inverted() @ pose[p].inverted() @ pose[b]
            pb = arm.pose.bones[NAMES[b - 1]]
            loc, rot, _s = basis.decompose()
            pb.location, pb.rotation_quaternion = loc, rot
            pb.keyframe_insert("location", frame=fi + 1)
            pb.keyframe_insert("rotation_quaternion", frame=fi + 1)
    first = first or act
    print("action", an["name"], len(an["frames"]))
arm.animation_data.action = first
sc.frame_start, sc.frame_end = 1, max(len(D["anims"][0]["frames"]), 1)
bpy.ops.file.pack_all()
sys.path.append(os.path.dirname(os.path.abspath(__file__)))
import chaincheck                                          # chain must stay joined (<0.002)
chaincheck.guard(arm, range(1, sc.frame_end + 1))
bpy.ops.wm.save_as_mainfile(filepath=os.path.join(OUT, NAME + ".blend"))
if os.environ.get("NMRIG_GLB") == "1":
    bpy.ops.export_scene.gltf(filepath=os.path.join(OUT, NAME + ".glb"),
                              export_animation_mode="ACTIONS")
print("saved", NAME)
