"""blender -b IN.blend -P debugskin.py -- OUT.blend : per-bone colour + 4 shade quadrants around each bone's own axis."""
import bpy, sys, colorsys
from mathutils import Vector
out = sys.argv[sys.argv.index("--") + 1]
arm = [o for o in bpy.data.objects if o.type == "ARMATURE"][0]
ob = [o for o in bpy.data.objects if o.type == "MESH"][0]
me = ob.data
HUE = {  # left = warm, right = cool, spine/head = neutral-ish
    "pelvis": 0.30, "lower_ab": 0.36, "upper_body": 0.40, "neck": 0.16, "head": 0.16,
    "upper_left_leg": 0.02, "lower_left_leg": 0.06, "left_foot": 0.10,
    "upper_left_arm": 0.88, "lower_left_arm": 0.94, "left_hand": 0.98, "left_fingers": 0.98,
    "upper_right_leg": 0.55, "lower_right_leg": 0.50, "right_foot": 0.45,
    "upper_right_arm": 0.66, "lower_right_arm": 0.72, "right_hand": 0.78, "right_fingers": 0.78, "root": 0.0}
SAT = {"pelvis": 0.55, "lower_ab": 0.6, "upper_body": 0.6, "neck": 0.7, "head": 0.7, "root": 0.0}
SHADE = (1.0, 0.72, 0.48, 0.28)
gname = {g.index: g.name for g in ob.vertex_groups}
vbone = {}
for v in me.vertices:
    if v.groups:
        g = max(v.groups, key=lambda x: x.weight)
        vbone[v.index] = gname[g.group]
ml = {b.name: b.matrix_local.inverted() for b in arm.data.bones}
col = me.color_attributes.new("debug", "FLOAT_COLOR", "CORNER")
# classify in the STANCE pose (NM's bind pose does not face front; the stance does): posed mesh + posed bones
_keep = arm.animation_data.action if arm.animation_data else None
arm.animation_data.action = bpy.data.actions["stance"]
bpy.context.scene.frame_set(1)
dg = bpy.context.evaluated_depsgraph_get()
posed = ob.evaluated_get(dg).to_mesh()
PCO = [v.co.copy() for v in posed.vertices]
PN = [pl.normal.copy() for pl in posed.polygons]
rest = {pb.name: (pb.head.copy(), (pb.tail - pb.head).normalized()) for pb in arm.pose.bones}
arm.animation_data.action = _keep
def side(n):
    """class of a face by its STANCE-pose normal: front (-Y), back (+Y), sides (+-X), top/bottom (+-Z)."""
    comp = {"front": -n.y, "back": n.y, "xpos": n.x, "xneg": -n.x, "top": n.z, "bottom": -n.z}
    return max(comp, key=comp.get)
STY = {"front": (1.0, 1.0), "back": (0.20, 1.0), "xpos": (0.60, 1.0), "xneg": (0.80, 0.30), "top": (0.90, 0.6), "bottom": (0.35, 0.6)}   # (value, sat factor)
for p in me.polygons:
    bs = [vbone.get(i, "root") for i in p.vertices]
    b = max(set(bs), key=bs.count)
    c = sum((PCO[i] for i in p.vertices), Vector()) / len(p.vertices)
    v, sf = STY[side(PN[p.index])]
    r, g, bl = colorsys.hsv_to_rgb(HUE.get(b, 0.0), max(SAT.get(b, 0.85), 0.3) * sf, v)
    for li in p.loop_indices:
        col.data[li].color = (r, g, bl, 1.0)
mat = bpy.data.materials.new("DEBUG_twist")
mat.use_nodes = True
nt = mat.node_tree
bsdf = nt.nodes["Principled BSDF"]
ca = nt.nodes.new("ShaderNodeAttribute"); ca.attribute_name = "debug"
nt.links.new(ca.outputs["Color"], bsdf.inputs["Base Color"])
nt.links.new(ca.outputs["Color"], bsdf.inputs["Emission Color"]) if "Emission Color" in bsdf.inputs else None
if "Emission Strength" in bsdf.inputs: bsdf.inputs["Emission Strength"].default_value = 0.6
bsdf.inputs["Roughness"].default_value = 1.0
me.materials.clear(); me.materials.append(mat)
for p in me.polygons:
    p.material_index = 0
sc0 = bpy.context.scene
sc0.render.engine = "BLENDER_WORKBENCH"
sc0.display.shading.light = "FLAT"
sc0.display.shading.color_type = "VERTEX"
sc0.render.film_transparent = False
for scr in bpy.data.screens:
    for area in scr.areas:
        if area.type == "VIEW_3D":
            for sp in area.spaces:
                if sp.type == "VIEW_3D":
                    sp.shading.type = "SOLID"; sp.shading.color_type = "VERTEX"; sp.shading.light = "FLAT"
bpy.ops.wm.save_as_mainfile(filepath=out)
print("saved", out)
