"""chaincheck.py - shared chain-joined guard for Blender pose writers (run inside Blender).
A written arm/leg pose must keep the chain welded: child head == parent tail.
  import:  sys.path.append(os.path.expanduser("~/armrules1")); import chaincheck
  call after keyframing, BEFORE save:  chaincheck.guard(obj, frames)
FAIL = arm/leg joint gap > FAIL_TOL (0.002); hand->fingers gap only WARNs (the user's approved
NM_headpunch_swing4 fist keeps the fingers bone 0.019 off the hand tail on purpose; blend2rom
will drop that offset when a ROM is built)."""
FAIL_TOL = 0.002
WARN_TOL = 0.002
PAIRS = [(("upper_right_arm", "lower_right_arm"), ("lower_right_arm", "right_hand"),
          ("upper_left_arm", "lower_left_arm"), ("lower_left_arm", "left_hand"),
          ("upper_right_leg", "lower_right_leg"), ("lower_right_leg", "right_foot"),
          ("upper_left_leg", "lower_left_leg"), ("lower_left_leg", "left_foot")),
         (("right_hand", "right_fingers"), ("left_hand", "left_fingers"))]


def gaps(obj, frame):
    import bpy
    from mathutils import Vector
    bpy.context.scene.frame_set(frame)
    pb, bn = obj.pose.bones, obj.data.bones
    out = []
    for group in PAIRS:
        for p, c in group:
            if p not in pb or c not in pb:
                continue
            tail = pb[p].matrix @ Vector((0, bn[p].length, 0))
            out.append((p + "->" + c, (tail - pb[c].head).length))
    return out


def guard(obj, frames, strict=True):
    worst = {}
    for f in frames:
        for name, g in gaps(obj, f):
            if g > worst.get(name, (-1, None))[0]:
                worst[name] = (g, f)
    bad = []
    for name, (g, f) in sorted(worst.items()):
        tol = WARN_TOL if "fingers" in name else FAIL_TOL
        tag = "WARN" if ("fingers" in name and g > tol) else ("FAIL" if g > tol else "ok")
        print("CHAINCHECK %s %-34s max gap %.4f at f%d" % (tag, name, g, f))
        if tag == "FAIL":
            bad.append((name, g, f))
    if bad and strict:
        raise RuntimeError("chain NOT joined (child head != parent tail): %s" % bad)
    return worst
