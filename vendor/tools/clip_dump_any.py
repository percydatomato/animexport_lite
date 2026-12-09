"""blender -b X.blend -P clip_dump_any.py -- OUT.json [ACTION]
Per armature-skinned mesh: vertex -> its strongest bone group, faces, and the evaluated (skinned) vertex positions on
every frame of the rig's action (ACTION if given, else the rig's active action). Input for clipcheck.py."""
import bpy, json, sys
args = sys.argv[sys.argv.index("--") + 1:]
out, act = args[0], (args[1] if len(args) > 1 else None)
res = {}
dg = bpy.context.evaluated_depsgraph_get()
for o in bpy.data.objects:
    if o.type != "MESH":
        continue
    rig = next((m.object for m in o.modifiers if m.type == "ARMATURE" and m.object), None)
    if rig is None or not rig.animation_data:
        continue
    if act and act in bpy.data.actions:
        rig.animation_data.action = bpy.data.actions[act]
    a = rig.animation_data.action
    if a is None:
        continue
    names = {g.index: g.name for g in o.vertex_groups}
    grp = []
    for v in o.data.vertices:
        gs = sorted(v.groups, key=lambda g: -g.weight)
        grp.append(names.get(gs[0].group, "") if gs else "")
    f0, f1 = int(a.frame_range[0]), int(a.frame_range[1])
    frames = {}
    for f in range(f0, f1 + 1):
        bpy.context.scene.frame_set(f)
        e = o.evaluated_get(dg); m = e.to_mesh()
        frames[f] = [list(e.matrix_world @ v.co) for v in m.vertices]
        e.to_mesh_clear()
    res[o.name] = {"rig": rig.name, "action": a.name, "groups": grp, "frames": frames}
    print("CLIPDUMP", o.name, rig.name, a.name, f0, f1)
json.dump(res, open(out, "w"))
