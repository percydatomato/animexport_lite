"""twistmeasure: split a joint's parent-relative rotation (movecheck relmats: M_par^T @ M_kin,
which equals the world relative rotation conjugated into the child's rest frame) into
  twist = rotation about the CHILD'S OWN bone segment axis (pivot -> child pivot in the
          rest/stance skeleton, i.e. the bone-table offset difference - a fixed local vector)
  swing = everything else (the bend; it carries the axis along).
No stance reference: the decomposition is per row; the stance skeleton is only used to get
distal (childless) joint axes by extension.  Functions only - see test_movecheck2.py."""
import math
import numpy as np

PAR = {0: None, 1: 0, 2: 1, 3: 2, 4: 3, 5: 6, 6: 0, 7: 5, 8: 10, 9: 8, 10: 11, 11: 2,
       12: 13, 13: 0, 14: 12, 15: 18, 16: 15, 17: 16, 18: 2}
CANON_CHILD = {0: 1, 2: 3}          # multi-child joints: spine continuation axis


def children():
    ch = {}
    for c, p in PAR.items():
        if p is not None:
            ch.setdefault(p, []).append(c)
    return ch


def quat_of(M):
    """Unit quaternion (w, x, y, z) of a rotation matrix (3x3 or 4x4), Shepperd."""
    M = np.asarray(M, float)[:3, :3]
    tr = np.trace(M)
    if tr > 0:
        s = math.sqrt(tr + 1.0) * 2
        w = 0.25 * s
        x = (M[2, 1] - M[1, 2]) / s
        y = (M[0, 2] - M[2, 0]) / s
        z = (M[1, 0] - M[0, 1]) / s
    elif M[0, 0] > M[1, 1] and M[0, 0] > M[2, 2]:
        s = math.sqrt(1.0 + M[0, 0] - M[1, 1] - M[2, 2]) * 2
        w = (M[2, 1] - M[1, 2]) / s
        x = 0.25 * s
        y = (M[0, 1] + M[1, 0]) / s
        z = (M[0, 2] + M[2, 0]) / s
    elif M[1, 1] > M[2, 2]:
        s = math.sqrt(1.0 + M[1, 1] - M[0, 0] - M[2, 2]) * 2
        w = (M[0, 2] - M[2, 0]) / s
        x = (M[0, 1] + M[1, 0]) / s
        y = 0.25 * s
        z = (M[1, 2] + M[2, 1]) / s
    else:
        s = math.sqrt(1.0 + M[2, 2] - M[0, 0] - M[1, 1]) * 2
        w = (M[1, 0] - M[0, 1]) / s
        x = (M[0, 2] + M[2, 0]) / s
        y = (M[1, 2] + M[2, 1]) / s
        z = 0.25 * s
    q = np.array([w, x, y, z], float)
    return q / np.linalg.norm(q)


def qmul(a, b):
    c = np.cross(a[1:], b[1:])
    return np.array([a[0] * b[0] - np.dot(a[1:], b[1:]),
                     a[0] * b[1] + b[0] * a[1] + c[0],
                     a[0] * b[2] + b[0] * a[2] + c[1],
                     a[0] * b[3] + b[0] * a[3] + c[2]], float)


def twist_deg(R, axis):
    """Signed twist (deg, (-180, 180]) of rotation R about the (fixed-in-its-frame) unit
    `axis` given in the SAME frame as R: q = q_twist * q_swing with q_twist about axis."""
    q = quat_of(R)
    a = np.asarray(axis, float)
    a = a / np.linalg.norm(a)
    t = math.degrees(2.0 * math.atan2(float(np.dot(q[1:], a)), q[0]))
    return (t + 180.0) % 360.0 - 180.0


def swing_deg(R, axis):
    """Bend angle (deg, 0..180) = angle of the swing part q_twist^* q (the part that
    carries the axis; it maps axis -> R axis)."""
    q = quat_of(R)
    a = np.asarray(axis, float)
    a = a / np.linalg.norm(a)
    s = float(np.dot(q[1:], a))
    qt = np.array([q[0], s * a[0], s * a[1], s * a[2]], float)
    n = np.linalg.norm(qt)
    if n < 1e-12:
        return 2.0 * math.degrees(math.atan2(np.linalg.norm(q[1:]), q[0]))
    qt /= n
    qs = qmul([qt[0], -qt[1], -qt[2], -qt[3]], q)
    return 2.0 * math.degrees(math.atan2(np.linalg.norm(qs[1:]), abs(qs[0])))


def joint_axes(t, mats_stance, places_stance):
    """Per joint k: unit vector in joint k's OWN rest frame pointing along its bone
    segment (k's pivot -> its child's pivot).  Limb joints (one child): the bone-table
    offset difference offs[child] - offs[k] - pose independent, since the game places
    pos_child = pos_k + M_k (offs_child - offs_k).  Multi-child joints (pelvis, chest):
    CANON_CHILD (spine line).  Childless joints (head, feet, fingers): the parent's
    segment direction at stance (extended down the chain), carried into the joint's own
    frame with the stance matrices."""
    offs, ch = t["offs"], children()
    axes = [None] * 19
    for k in range(19):
        d = None
        kids = sorted(ch.get(k, []))
        if kids:
            c = CANON_CHILD[k] if k in CANON_CHILD and CANON_CHILD[k] in kids else kids[0]
            v = np.array([offs[c][0] - offs[k][0], offs[c][1] - offs[k][1], 0.0])
            if np.linalg.norm(v) > 1e-9:
                d = v
        if d is None:                       # childless: extend the parent's segment at
            a = PAR[k]                      # stance, outward (parent -> k -> this joint)
            while a is not None:
                v = np.array(places_stance[k], float) - np.array(places_stance[a], float)
                if np.linalg.norm(v) > 1e-6:
                    u = v / np.linalg.norm(v)
                    d = np.array(mats_stance[k], float).T @ u
                    break
                a = PAR[a]
        if d is None:
            d = np.array([0.0, 1.0, 0.0])
        axes[k] = d / np.linalg.norm(d)
    return axes


def twists_row(rel_row, axes):
    """Parent-relative twist (deg, signed) of all 19 joints of one relmats row (raw, rest-roll
    included - use twists_row_rel for the checker)."""
    return [twist_deg(rel_row[k], axes[k]) for k in range(19)]


def twists_row_rel(rel_row, rel0_row, axes):
    """Twist (deg, signed) RELATIVE TO THE STANCE: D = rel0^T @ rel per joint, then the
    swing-twist split of D about the child's segment axis. Cancels the rest roll each NM
    bone frame carries (hands ~90 deg even in stance); stance -> all 0. Pelvis (root, no
    parent) returns 0 (skipped)."""
    out = []
    for k in range(19):
        if PAR[k] is None:
            out.append(0.0)
            continue
        out.append(twist_deg(np.array(rel0_row[k], float).T @ np.array(rel_row[k], float), axes[k]))
    return out


def swings_row_rel(rel_row, rel0_row, axes):
    out = []
    for k in range(19):
        if PAR[k] is None:
            out.append(0.0)
            continue
        out.append(swing_deg(np.array(rel0_row[k], float).T @ np.array(rel_row[k], float), axes[k]))
    return out


def swings_row(rel_row, axes):
    return [swing_deg(rel_row[k], axes[k]) for k in range(19)]


def stance_axis_local(mats_stance, k, axis_world):
    """Carry a world stance direction into joint k's own frame (for external axes)."""
    return np.array(mats_stance[k], float).T @ np.array(axis_world, float)
