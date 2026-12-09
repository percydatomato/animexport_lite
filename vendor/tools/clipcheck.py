"""clipcheck: arm parts inside the torso / head, per frame, from a clip_dump_any.py dump (skinned mesh vertices).
Depth = how far the deepest arm vertex sits inside the CONVEX HULL of torso (upper_body + lower_ab) or head, in rig
units (0.01 = 1 game unit), minus the same part's depth on the first frame (the stance). The hull bulges past the real
chest, so small depths are grazes. Calibrated on live verdicts (verdicts.json): YCSM server v1 "arms go through the
body" = 0.10-0.11; YCSM Claude-online = 0.072 looked fine in game. FAIL > 0.09, WARN > 0.03.
usage: clipcheck.py DUMP.json  (or import: check(dump) -> list of (mesh, frame, part, body, depth))"""
import json, sys
import numpy as np
from scipy.spatial import ConvexHull

ARMS = ["upper_left_arm", "lower_left_arm", "left_hand", "left_fingers",
        "upper_right_arm", "lower_right_arm", "right_hand", "right_fingers"]
BODIES = {"torso": ["upper_body", "lower_ab"], "head": ["head"]}
FAIL_D, WARN_D = 0.09, 0.03


def _depth(P, H):
    eq = H.equations
    return (-(P @ eq[:, :3].T + eq[:, 3])).min(axis=1).max()


def check(dump):
    hits = []
    for mesh, d in dump.items():
        g = np.array(d["groups"])
        frames = sorted(d["frames"], key=int)
        base = None
        for f in frames:
            V = np.array(d["frames"][f])
            cur = {}
            for bn, parts in BODIES.items():
                sel = np.isin(g, parts)
                if sel.sum() < 4:
                    continue
                H = ConvexHull(V[sel])
                for a in ARMS:
                    if bn == "torso" and a.startswith("upper_"):
                        continue   # attached at the shoulder
                    if (g == a).sum():
                        cur[(bn, a)] = float(_depth(V[g == a], H))
            if base is None:
                base = cur
            for (bn, a), v in cur.items():
                ex = v - max(0.0, base.get((bn, a), 0.0))
                if v > 0.01 and ex > WARN_D:
                    hits.append((mesh, int(f), a, bn, round(ex, 3)))
    return hits


if __name__ == "__main__":
    for h in check(json.load(open(sys.argv[1]))):
        print("%s f%d %s -> %s %.3f %s" % (h[0], h[1], h[2], h[3], h[4], "FAIL" if h[4] > FAIL_D else "WARN"))
