"""anim3 A4: pose maths on top of the frozen animfk convention.

Everything operates on per-bone WORLD rotation matrices (animfk.rotm of the
word triplets), so blending/turning is done on rotations, never per Euler
component (F8: per-component blends between far-apart triplets warp the arms
- the same orientation has many triplets). Re-encoding to a word triplet
always picks the triplet CLOSEST to a reference triplet (the previous frame
of the same bone), which is what keeps consecutive X/Z steps under the M4
flip threshold (never > 120 deg = 341 raw units).

Conventions (frozen, see akiport/animfk): M = Rx(a1) @ Ry(a2) @ Rz(a3),
angle_deg = raw * 360/1024, word bits a1=0-9, a2=10-19, a3=20-29, flags
bits 30-31 are preserved from the source word. Root word edits go through
animroot.set_root_engine ONLY (ROOT-EDIT RULE: consecutive root change
< ~40 record units).

Public API:
    decode_mats(frame)              19 world matrices of a frame
    encode_mat(M, ref)              rotation -> raw triplet closest to ref
    slerp_mats(A, B, t)             per-bone quaternion blend of two poses
    blend_frames(a, b, t, refs..)   full frame blend (quaternion poses,
                                 root lerped + written via set_root_engine)
    turn_frame(frame, deg, pivot)   turn the WHOLE pose about the vertical
                                 (y) axis: every bone matrix pre-multiplied
                                 by Ry(deg), Move vectors rotated, root x/z
                                 rotated about pivot ('pelvis' = keep) -
                                 rigid: bone lengths and relative angles
                                 unchanged (animrotate.py is not; rejected)
    raise_bone(frame, bone, deg, axis) set a bone's direction IN BODY/
                                 BONE SPACE: M_bone @= R_axis(deg), the
                                 welded child chain follows rigidly
    turn_yaw(frame) / pose_yaw      yaw (deg) of a pose = Crotch matrix yaw
"""
import math

from . import animfk
from .animroot import set_root_engine

DEG = animfk.DEG                     # deg per raw 10-bit unit
M4_RAW = 341                         # 120 deg in raw units (M4 threshold)

# bone index -> child indices (chained bones only)
_CHILDREN = {}
for _c, _p in enumerate(animfk.PARENTS):
    if _p >= 0:
        _CHILDREN.setdefault(_p, []).append(_c)
BONE_AT = {nm: i for i, (nm, _w, _m) in enumerate(animfk.BONES)}


def subtree(i):
    """Bone i and every chained descendant (indices, parent first)."""
    out = [i]
    for c in _CHILDREN.get(i, ()):
        out.extend(subtree(c))
    return out


def cd(x, y):
    """Signed cyclic raw difference x - y wrapped to (-512, 512]."""
    return (x - y + 512) % 1024 - 512


# ---------------------------------------------------------------- matrices
def mmul(A, B):
    return [[sum(A[i][k] * B[k][j] for k in range(3)) for j in range(3)]
            for i in range(3)]


def mT(A):
    return [[A[j][i] for j in range(3)] for i in range(3)]


def eye():
    return [[1.0, 0, 0], [0, 1.0, 0], [0, 0, 1.0]]


def axis_mat(k, rad):
    return animfk._axis(k, rad)


def dec_to_raw(d):
    return d / DEG


def raw_to_dec(a):
    return a * DEG


# ---------------------------------------------------------------- encode
def decode_mats(frame):
    """The 19 world rotation matrices of one 0x62 frame."""
    ang, _root, _moves = animfk.decode_frame(frame)
    return [animfk.rotm(a) for a in ang]


def _mat_deg_err(A, B):
    """Approximate max axis angle (deg) between two rotation matrices:
    err = acos((tr(A^T B) - 1)/2)."""
    tr = sum(animfk._mmul(mT(A), B)[i][i] for i in range(3))
    return math.degrees(math.acos(max(-1.0, min(1.0, (tr - 1.0) / 2.0))))


def _branches(M):
    """The two (a1,a2,a3) degree branches with Rx(a1)@Ry(a2)@Rz(a3) = M:
    the principal one and the equivalent (a1+180, 180-a2, a3+180)."""
    b2 = math.degrees(math.asin(max(-1.0, min(1.0, M[0][2]))))
    a1 = math.degrees(math.atan2(-M[1][2], M[2][2]))
    a3 = math.degrees(math.atan2(-M[0][1], M[0][0]))
    return [(a1, b2, a3), (a1 + 180.0, 180.0 - b2, a3 + 180.0)]


def _lock_branches(M, ref):
    """skel4: near gimbal lock (|M02| ~ 1) _branches divides atan2 by
    cos(b2) ~ 0 and returns an ARBITRARY (a1, a3): a 1e-6 deg matrix
    perturbation moves them >20 deg, and encode_mat then "reproduces" a
    matrix 20+ deg off M (stock DVD wrist rows sit exactly at a2 = 270).
    Only b2 = +-90 and the invariants a3-a1 (M02<0) / a1+a3 (M02>0) are
    determined there - from M10/M11 of Rx(a1)Ry(+-90)Rz(a3), which stay
    clean at lock. Returns degree branches in _branches' format ([] when
    not near lock, so normal behaviour is untouched)."""
    m02 = float(M[0][2])
    if abs(m02) < 1.0 - 1e-6:
        return []
    inv = math.degrees(math.atan2(M[1][0], M[1][1]))
    sgn = -1.0 if m02 < 0 else 1.0
    a3 = ref[2] * animfk.DEG
    a1 = a3 - inv if sgn < 0 else inv - a3
    b2 = 90.0 * sgn
    return [(a1, b2, a3), (a1 + 180.0, 180.0 - b2, a3 + 180.0)]


def _wrap_round(raw, ref):
    """Integer raw value wrapped to the 1024-wrap closest to ref."""
    return int(round(ref + ((raw - ref + 512) % 1024) - 512)) % 1024


def encode_mat(M, ref=(0, 0, 0), tol=0.35):
    """(a1,a2,a3) raw 10-bit for rotation matrix M, the equivalent triplet
    closest to ref (maximised on X/Z - the M4 components - then Y)."""
    cands = [tuple(_wrap_round(dec_to_raw(d), r)
                   for d, r in zip(br, ref))
             for br in _branches(M) + _lock_branches(M, ref)]
    if _mat_deg_err(animfk.rotm(tuple(ref)), M) < 0.01:
        return tuple(ref)                   # ref itself reproduces M (exact
    out, best = None, None                  # round trips, gimbal lock)
    for c in cands:
        err = _mat_deg_err(animfk.rotm(c), M)
        if err > tol:
            continue
        cost = (max(abs(cd(c[0], ref[0])), abs(cd(c[2], ref[2]))),
                abs(cd(c[1], ref[1])))
        if best is None or cost < best:
            best, out = cost, c
    if out is None:                      # numerically degenerate: closest br
        out = cands[0]
    return out


# ---------------------------------------------------------------- frame io
def frame_words(frame):
    """The 19 raw bone words of a frame."""
    return [int.from_bytes(frame[o:o + 4], "big") for o in animfk.WORD_OFFS]


def put_words(frame, words):
    out = bytearray(frame)
    for o, w in zip(animfk.WORD_OFFS, words):
        out[o:o + 4] = w.to_bytes(4, "big")
    return bytes(out)


def _word(flags_word, a):
    return ((flags_word & 0xC0000000)
            | ((a[2] & 0x3FF) << 20) | ((a[1] & 0x3FF) << 10) | (a[0] & 0x3FF))


def _set_moves(frame, moves):
    out = bytearray(frame)
    for i, mv in moves.items():
        o = animfk.MOVE_OFFS[i]
        for k in range(3):
            v = max(-127, min(127, int(round(mv[k]))))
            out[o + k] = (0x80 | -v) if v < 0 else v
    return bytes(out)


def ref_list(frame):
    """The native triplets of a frame - the reference list to encode against
    when a blend should reproduce this frame byte-exactly at t = 0/1."""
    return list(animfk.decode_frame(frame)[0])


def frames_refs(frames):
    """Per-frame reference lists: frame i is encoded against frame i-1
    (frame 0 against itself) - M4-friendly chain of references."""
    return [ref_list(frames[0])] + [ref_list(f) for f in frames[1:]]


# ---------------------------------------------------------------- blend
def _m2q(M):
    """Quaternion (w, x, y, z) of a rotation matrix (Shepperd's method)."""
    tr = M[0][0] + M[1][1] + M[2][2]
    if tr > 0:
        s = math.sqrt(tr + 1.0) * 2
        return (0.25 * s, (M[2][1] - M[1][2]) / s, (M[0][2] - M[2][0]) / s,
                (M[1][0] - M[0][1]) / s)
    if M[0][0] > M[1][1] and M[0][0] > M[2][2]:
        s = math.sqrt(1 + M[0][0] - M[1][1] - M[2][2]) * 2
        return ((M[2][1] - M[1][2]) / s, 0.25 * s, (M[0][1] + M[1][0]) / s,
                (M[0][2] + M[2][0]) / s)
    if M[1][1] > M[2][2]:
        s = math.sqrt(1 + M[1][1] - M[0][0] - M[2][2]) * 2
        return ((M[0][2] - M[2][0]) / s, (M[0][1] + M[1][0]) / s, 0.25 * s,
                (M[1][2] + M[2][1]) / s)
    s = math.sqrt(1 + M[2][2] - M[0][0] - M[1][1]) * 2
    return ((M[1][0] - M[0][1]) / s, (M[0][2] + M[2][0]) / s,
            (M[1][2] + M[2][1]) / s, 0.25 * s)


def _q2m(q):
    w, x, y, z = q
    n = math.sqrt(x * x + y * y + z * z + w * w)
    w, x, y, z = w / n, x / n, y / n, z / n
    return [[1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
            [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
            [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)]]


def _qdot(a, b):
    return sum(p * q for p, q in zip(a, b))


def slerp_q(a, b, t):
    if _qdot(a, b) < 0:
        b = tuple(-v for v in b)
    d = max(-1.0, min(1.0, _qdot(a, b)))
    if d > 0.999999:
        return [p + t * (q - p) for p, q in zip(a, b)]
    th = math.acos(d)
    s = math.sin(th)
    w0, w1 = math.sin((1 - t) * th) / s, math.sin(t * th) / s
    return [w0 * p + w1 * q for p, q in zip(a, b)]


def slerp_mats(A, B, t):
    """Per-bone quaternion blend of two poses (19 matrices each)."""
    out = []
    for Ma, Mb in zip(A, B):
        out.append(_q2m(slerp_q(_m2q(Ma), _m2q(Mb), t)))
    return out


def lerp_root(a, b, t):
    return tuple(a[k] + t * (b[k] - a[k]) for k in range(3))


def lerp_moves(a, b, t):
    keys = set(a) | set(b)
    out = {}
    for i in keys:
        va, vb = a.get(i, (0, 0, 0)), b.get(i, (0, 0, 0))
        out[i] = tuple(va[k] + t * (vb[k] - va[k]) for k in range(3))
    return out


def blend_frames(a, b, t, refs=None, root="lerp"):
    """Frame a blended toward frame b by t (0..1) with QUATERNION per-bone
    blending. refs = the 19 reference triplets to re-encode against (use the
    previous produced frame so consecutive X/Z steps stay small; at t = 0
    with refs = ref_list(a) the result is byte-exact a, ditto t = 1/b).
    root: 'lerp' = linear root written with set_root_engine (check the
    <~40/frame rule by the caller), 'a'/'b' = keep that frame's native root."""
    angA, rootA, mvA = animfk.decode_frame(a)
    angB, rootB, mvB = animfk.decode_frame(b)
    if refs is None:
        refs = angA
    A = [animfk.rotm(x) for x in angA]
    B = [animfk.rotm(x) for x in angB]
    mats = slerp_mats(A, B, t)
    words = frame_words(a)
    for i in range(19):
        words[i] = _word(words[i], encode_mat(mats[i], refs[i]))
    out = put_words(a, words)
    mv = lerp_moves(mvA, mvB, t) if (mvA or mvB) and t else (mvB if t == 1 else mvA)
    out = _set_moves(out, mv)
    if root == "a":
        return out
    r = rootB if root == "b" else lerp_root(rootA, rootB, t)
    return set_root_engine(out, *[int(round(v)) for v in r])


# ---------------------------------------------------------------- turn
def turn_mats(mats, deg):
    """Every world matrix pre-multiplied by Ry(deg) - rigid whole-pose turn
    about the vertical axis (bone lengths / relative angles unchanged)."""
    R = axis_mat(1, math.radians(deg))
    return [mmul(R, M) for M in mats]


def turn_vec(v, deg, pivot=(0.0, 0.0)):
    """(x, z) rotated by deg about pivot (record-space y is untouched)."""
    c, s = math.cos(math.radians(deg)), math.sin(math.radians(deg))
    dx, dz = v[0] - pivot[0], v[2] - pivot[1]
    return (pivot[0] + c * dx + s * dz, v[1], pivot[1] - s * dx + c * dz)


def turn_frame(frame, deg, refs=None, root="keep"):
    """Turn a WHOLE pose about the vertical axis through the pelvis: the 19
    bone matrices (Ry pre-multiply), the 6 Move vectors, and - if
    root != 'keep' - the root x/z about that pivot (x, z) point.
    root='keep' = pelvis-pivot turn (the pelvis itself stays put).
    refs = per-bone previous triplets for the re-encode (M4 rule)."""
    ang, r0, mv = animfk.decode_frame(frame)
    if refs is None:
        refs = ang
    mats = turn_mats([animfk.rotm(x) for x in ang], deg)
    words = frame_words(frame)
    for i in range(19):
        words[i] = _word(words[i], encode_mat(mats[i], refs[i]))
    out = put_words(frame, words)
    mv2 = {i: turn_vec(v, deg) for i, v in mv.items()}   # vectors, not points
    out = _set_moves(out, mv2)
    if root != "keep":
        nx, ny, nz = turn_vec(r0, deg, root)
        out = set_root_engine(out, int(round(nx)), int(round(ny)),
                              int(round(nz)))
    return out


# ---------------------------------------------------------------- raise
def _bone_index(bone):
    return bone if isinstance(bone, int) else BONE_AT[bone]


def raise_bone(frame, bone, deg, axis=2, weld=True, refs=None):
    """Set a bone's direction IN BONE SPACE: M_bone <- M_bone @ R_axis(deg)
    (axis 0/1/2 = the bone's own local Rx/Ry/Rz; for the DVD arms, axis 2 on
    the upper arms is exactly the old 'component c' shift the user liked,
    because Rz is the innermost factor of Rx@Ry@Rz). With weld=True the
    chained descendants keep their relative rotation (subtree rotates as
    one rigid piece about the bone's joint); without it only this bone
    moves. Positions follow through the FK chain automatically."""
    i = _bone_index(bone)
    ang, _r0, _mv = animfk.decode_frame(frame)
    if refs is None:
        refs = ang
    M = animfk.rotm(ang[i])
    R = axis_mat(axis, math.radians(deg))
    Q = mmul(M, R)                       # new matrix of the bone itself
    W = mmul(mmul(M, R), mT(M))          # the world rotation Q = W @ M
    mats = [animfk.rotm(x) for x in ang]
    idxs = subtree(i) if weld else [i]
    for j in idxs:
        mats[j] = Q if j == i else mmul(W, mats[j])
    words = frame_words(frame)
    for j in idxs:
        words[j] = _word(words[j], encode_mat(mats[j], refs[j]))
    return put_words(frame, words)


def _rot_from_to(a, b):
    """Shortest-arc rotation matrix taking unit a onto unit b (minimal
    twist: axis a x b, Rodrigues' formula)."""
    a, b = _vunit(a), _vunit(b)
    c = sum(p * q for p, q in zip(a, b))
    if c > 1.0 - 1e-9:
        return eye()
    if c < -1.0 + 1e-9:
        p = [1.0, 0, 0] if abs(a[0]) < 0.9 else [0, 1.0, 0]
        ax = _vunit(_vcross(a, p))
        k = [[0, -ax[2], ax[1]], [ax[2], 0, -ax[0]], [-ax[1], ax[0], 0]]
        return [[2 * ax[i] * ax[j] - (1.0 if i == j else 0.0) for j in range(3)]
                for i in range(3)]
    v = _vcross(a, b)
    k = [[0, -v[2], v[1]], [v[2], 0, -v[0]], [-v[1], v[0], 0]]
    kk = [[sum(k[i][t] * k[t][j] for t in range(3)) for j in range(3)]
          for i in range(3)]
    f = (1.0 - c) / sum(x * x for x in v)
    return [[(1.0 if i == j else 0.0) + k[i][j] + f * kk[i][j]
             for j in range(3)] for i in range(3)]


def _vunit(v):
    n = math.sqrt(sum(c * c for c in v))
    return [c / n for c in v]


def _vcross(a, b):
    return [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2],
            a[0] * b[1] - a[1] * b[0]]


def aim_bone(frame, bone, dir_body, weld=True, refs=None):
    """BODY-SPACE AIM (anim4c): point the bone's long axis (joint toward its
    first chained child) at the BODY-space direction dir_body = (x, y, z)
    (anim4e body frame via body_axes: +Y up, -Z the figure's TRUE facing,
    +X outward on the side the *_right_* bones are on). The bone is turned
    by the SHORTEST-ARC rotation from its current direction (minimal twist -
    no roll about the aimed axis), with weld=True the subtree follows as one
    rigid piece (same weld rule as raise_bone). Returns the new frame."""
    i = _bone_index(bone)
    ang, _r0, _mv = animfk.decode_frame(frame)
    if refs is None:
        refs = ang
    d = _vunit(_to_record(frame, list(dir_body) + [0.0] * (3 - len(dir_body))))
    W = _rot_from_to(bone_dir(frame, i), d)
    mats = [animfk.rotm(x) for x in ang]
    idxs = subtree(i) if weld else [i]
    for j in idxs:
        mats[j] = mmul(W, mats[j])
    words = frame_words(frame)
    for j in idxs:
        words[j] = _word(words[j], encode_mat(mats[j], refs[j]))
    return put_words(frame, words)


def arm_shape(frame):
    """FK shape metrics of the RIGHT arm (anim4c wave checks), in BODY
    space (yaw taken out per frame): dict of
      elbow      interior elbow angle deg (shoulder-elbow-wrist; 180 = arm
                 straight, the guard stance has ~79)
      fa_up      forearm direction vs body-up (deg)
      hand_fa    hand direction vs forearm direction (deg, wrist droop)
      sweep      signed wave angle (deg, about the body-FORWARD axis:
                 forearm away from straight-up, + = toward the head)
      elbow_sh   FK elbow height above the shoulder (record u, + = above)
      wrist_sh   FK wrist height above the shoulder
      wrist_el   FK wrist height above the elbow"""
    pos = animfk.fk_positions(*animfk.decode_frame(frame))
    sh, el = pos[BONE_AT["upper_right_arm"]], pos[BONE_AT["lower_right_arm"]]
    wr, ha = pos[BONE_AT["right_hand"]], pos[BONE_AT["right_fingers"]]

    def v(a, b):
        return _vunit([a[k] - b[k] for k in range(3)])
    up = [0.0, 1.0, 0.0]
    _f, _fw, outward = body_axes(frame)
    head = [-c for c in outward]     # toward the head = inward, off the
    #                                    right-named side's midline
    fa = v(wr, el)
    acos = lambda t: math.degrees(math.acos(max(-1.0, min(1.0, t))))
    s = sum(p * q for p, q in zip(fa, head))
    return dict(
        elbow=acos(sum(p * q for p, q in zip(v(sh, el), v(wr, el)))),
        fa_up=acos(sum(p * q for p, q in zip(fa, up))),
        hand_fa=acos(sum(p * q for p, q in zip(v(ha, wr), fa))),
        sweep=math.degrees(math.atan2(s, sum(p * q for p, q in zip(fa, up)))),
        elbow_sh=el[1] - sh[1], wrist_sh=wr[1] - sh[1], wrist_el=wr[1] - el[1])


def _euler(M):
    """(a1, a2, a3) deg with animfk.rotm convention M = Rx(a1)@Ry(a2)@Rz(a3)
    (principal branch, same extraction as encode's _branches)."""
    b2 = math.degrees(math.asin(max(-1.0, min(1.0, M[0][2]))))
    return (math.degrees(math.atan2(-M[1][2], M[2][2])), b2,
            math.degrees(math.atan2(-M[0][1], M[0][0])))


def _rot_axis(axis, rad):
    """Rotation matrix by rad about a world-space unit axis (Rodrigues)."""
    a = _vunit(axis)
    c, s = math.cos(rad), math.sin(rad)
    t = 1.0 - c
    x, y, z = a
    return [[t * x * x + c, t * x * y - s * z, t * x * z + s * y],
            [t * x * y + s * z, t * y * y + c, t * y * z - s * x],
            [t * x * z - s * y, t * y * z + s * x, t * z * z + c]]


def body_axes(M_or_frame):
    """THE BODY FRAME (anim4e - the ONE place pose_yaw becomes directions).
    Returns (up, forward, outward) unit record-space vectors:
      up      = +Y;
      forward = the figure's TRUE facing: the pelvis local +Z (ground truth
                tests/test_body_frame.py: guard fists 22.7 u IN FRONT of the
                shoulders, striking hands and running roots travel this way,
                hands-to-face on this side of the head);
      outward = from the body midline toward the side the bones NAMED
                *_right_* are on (right shoulder - left shoulder dot
                outward = +42.1 u stance; the stock 0x441d stick-up raises
                the right-named arm and it reads as THE ROCK's right hand).
    Ground truth BEFORE anim4e used the OPPOSITE forward ("facing = local
    -Z"), which put the guard fists 22.7 u behind the chest and made every
    keep-it-in-front rule push the arm behind the figure.
    ENGINE HANDEDNESS (stated per anim4e): forward x up = outward, so
    up x forward = -outward = the figure's LEFT side - the body frame is the
    MIRROR of the right-hand-rule reading (the old frame was wrong the same
    way; only its forward label flipped). Body-space specs (aim, set_arm
    dir/hinge) mean: +Y up, -Z forward (TRUE), +X outward (right-named side)."""
    if not isinstance(M_or_frame, list):
        M_or_frame = decode_mats(M_or_frame)
    r = math.radians(pose_yaw(M_or_frame))
    return ([0.0, 1.0, 0.0],
            [-math.sin(r), 0.0, math.cos(r)],       # forward = -(local -Z)
            [-math.cos(r), 0.0, -math.sin(r)])      # outward = forward x up


def _to_record(frame, v):
    """Body-space direction -> record space: x OUT + y UP - z FORWARD
    (body -Z = the figure's true facing; anim4e body_axes is the one source)."""
    up, fwd, out = body_axes(frame)
    return [v[0] * out[k] + v[1] * up[k] - v[2] * fwd[k] for k in range(3)]


def _to_body(frame, v):
    """Record-space vector -> body-space components (inverse of
    _to_record): (v.outward, v.up, -v.forward)."""
    up, fwd, out = body_axes(frame)
    return [sum(v[k] * out[k] for k in range(3)),
            sum(v[k] * up[k] for k in range(3)),
            -sum(v[k] * fwd[k] for k in range(3))]


def elbow_local(frame, side="right"):
    """HINGE decomposition (anim4d) of one elbow: the bone-space rotation of
    lower_<side>_arm RELATIVE to upper_<side>_arm, L = M_upper^T M_lower,
    Euler-decomposed L = Rx(flex) Ry(twist) Rz(sideways) exactly along the
    rig's measured axes (axis 0 flex/extend, axis 1 forearm twist, axis 2
    the anatomically IMPOSSIBLE sideways swing). Returns dict flex, twist,
    sideways (deg; the stance guard is flex ~ -101, twist ~ 0, sideways ~ 0
    and interior elbow angle = 180 + flex), hinge: unit FLEX-AXIS direction
    (the lower arm's own local X) in BODY space (anim4e body_axes: +Y up,
    -Z TRUE forward, +X outward right-named side), sign canonicalised to
    the front half (hinge_front >= 0), hinge_front = dot(hinge, TRUE body
    forward)."""
    u = BONE_AT["upper_%s_arm" % side]
    lo = BONE_AT["lower_%s_arm" % side]
    mats = decode_mats(frame)
    flex, tw, sd = _euler(mmul(mT(mats[u]), mats[lo]))
    h = _vunit([mats[lo][r][0] for r in range(3)])
    hb = _to_body(frame, h)
    if hb[2] > 0.0:
        hb = [-c for c in hb]
    return dict(flex=flex, twist=tw, sideways=sd, hinge=hb, hinge_front=-hb[2])


def set_arm(frame, side, dir_body, elbow, twist=0.0, roll=0.0,
            hinge_body=None, refs=None):
    """ARM HINGE KEY (anim4d): set the arm by anatomy, never by free aim of
    the forearm. dir_body = BODY-space unit direction the upper arm points
    (= where the ELBONE points; anim4e body_axes: +Y up, -Z TRUE forward,
    +X outward on the arm's own named side);
    elbow = interior elbow angle deg (180 straight; a human hinge can only
    reach ~0-180, the tool just sets the flex Euler = elbow - 180);
    twist = forearm twist deg (rig axis 1); roll = extra whole-arm roll deg
    about the upper-arm axis AFTER the hinge solve. hinge_body: optional
    BODY-space direction to aim the elbow FLEX AXIS at (e.g. (0,0,-1) =
    body forward = bend in the frontal plane); the roll is then SOLVED so
    the hinge axis points there, and `roll` is added. The hinge is a LINE,
    so +-target are two poses 180 deg of roll apart (forearm up vs down):
    anim4e picks the branch by MEASUREMENT - the one whose forearm ends
    nearer vertical (fa_up smaller) - not by the raw-hinge sign, which
    flipped between wave keys as the elbow elevation passed ~30 deg and
    put whole keys on the forearm-DOWN side (slerp then swung the hinge
    through sideways). The forearm/hand chain WELDS onto the set lower arm
    (never aimed freely), so sideways (axis 2) is 0 BY CONSTRUCTION.
    Returns (frame, info) with info = dict(hinge, hinge_front) measured
    after the set."""
    i = BONE_AT["upper_%s_arm" % side]
    lo = BONE_AT["lower_%s_arm" % side]
    ang, _r0, _mv = animfk.decode_frame(frame)
    if refs is None:
        refs = ang
    d = _to_record(frame, dir_body)
    W = _rot_from_to(bone_dir(frame, i), d)

    def _build(ht):
        mats = decode_mats(frame)
        for j in subtree(i):
            mats[j] = mmul(W, mats[j])
        total_roll = float(roll)
        if ht is not None:
            h = _vunit([mats[lo][r][0] for r in range(3)])
            p = lambda v: [v[k] - sum(v[t] * d[t] for t in range(3)) * d[k]
                           for k in range(3)]
            hp, tp = p(h), p(ht)
            try:
                hp = _vunit(hp)
                tp = _vunit(tp)
            except ZeroDivisionError:
                hp = tp = None
            if hp is not None:
                cr = _vcross(hp, tp)
                total_roll += math.degrees(math.atan2(
                    sum(cr[k] * d[k] for k in range(3)),
                    sum(hp[k] * tp[k] for k in range(3))))
        if total_roll:
            R = _rot_axis(d, math.radians(total_roll))
            for j in subtree(i):
                mats[j] = mmul(R, mats[j])
        L = mmul(axis_mat(0, math.radians(float(elbow) - 180.0)),
                 axis_mat(1, math.radians(float(twist))))
        M_new = mmul(mats[i], L)
        T = mmul(M_new, mT(mats[lo]))
        for j in subtree(lo):
            mats[j] = mmul(T, mats[j])
        return mats

    def _fa_up(mats):
        fa = [-mats[lo][r][1] for r in range(3)]   # elbow->hand long axis
        n = math.sqrt(sum(c * c for c in fa))
        return -sum(c * [0.0, 1.0, 0.0][k] for k, c in enumerate(fa)) / n

    cands = [None]
    if hinge_body is not None:
        ht = _to_record(frame, hinge_body)
        cands = [ht, [-c for c in ht]]
    mats, best = None, None
    for ht in cands:
        m2 = _build(ht)
        score = _fa_up(m2) if hinge_body is not None else 0.0
        if best is None or score < best:
            mats, best = m2, score
    words = frame_words(frame)
    for j in subtree(i):
        words[j] = _word(words[j], encode_mat(mats[j], refs[j]))
    out = put_words(frame, words)
    e = elbow_local(out, side)
    return out, e


def palm_normal(frame, side="right"):
    """Unit PALM NORMAL of one hand in BODY space (anim4d): the hand bone's
    local X-axis (axis 0) component perpendicular to the finger direction,
    computed in RECORD space then turned by _to_body (anim4e: the old
    version turned the axis but not the finger direction - mixed spaces).
    The rig has no palm geometry; right_hand axis 1 is the finger twist,
    axis 0 is the deterministic palm-normal candidate - a fixed choice,
    never the argmax of 0/2, which flips between poses)."""
    h = BONE_AT["%s_hand" % side]
    f = BONE_AT["%s_fingers" % side]
    pos = animfk.fk_positions(*animfk.decode_frame(frame))
    hd = _vunit([pos[f][k] - pos[h][k] for k in range(3)])
    M = decode_mats(frame)[h]
    v = [M[r][0] for r in range(3)]
    perp = [v[k] - sum(v[t] * hd[t] for t in range(3)) * hd[k]
            for k in range(3)]
    return _to_body(frame, _vunit(perp))


def roll_hand(frame, side, deg, refs=None):
    """Roll one hand about the finger direction (rig twist axis 1 of the
    hand bone, anim4c axis facts: hand dir moves 0.2 deg = a pure roll)."""
    return raise_bone(frame, "%s_hand" % side, deg, axis=1, weld=True,
                      refs=refs)


def point_palm_front(frame, side="right", refs=None):
    """Roll the hand about the finger direction so the palm normal (see
    palm_normal) faces the body FRONT as well as the roll DOF allows
    (anim4d wave: palm toward the front). Returns (frame, palm_normal)."""
    h = "%s_hand" % side
    front = _to_record(frame, [0.0, 0.0, -1.0])

    # simpler direct computation:
    def _pa(fr):
        pos = animfk.fk_positions(*animfk.decode_frame(fr))
        hw = pos[BONE_AT[h]]
        fng = pos[BONE_AT[side + "_fingers"]]
        hd = _vunit([fng[k] - hw[k] for k in range(3)])
        M = decode_mats(fr)[BONE_AT[h]]
        v = [M[r][0] for r in range(3)]
        perp = [v[k] - sum(v[t] * hd[t] for t in range(3)) * hd[k]
                for k in range(3)]
        return _vunit(perp)       # record space, axis-0 candidate (fixed)

    def frontness(fr):
        return sum(a * b for a, b in zip(_pa(fr), front))
    p = _pa(frame)
    M = decode_mats(frame)[BONE_AT[h]]
    axis = _vunit([M[r][1] for r in range(3)])   # bone-own twist axis
    pr = lambda v: [v[k] - sum(v[t] * axis[t] for t in range(3)) * axis[k]
                    for k in range(3)]
    try:
        pp, tp = _vunit(pr(p)), _vunit(pr(front))
    except ZeroDivisionError:
        return frame, _vunit(_to_body(frame, p))
    cr = _vcross(pp, tp)
    theta = math.degrees(math.atan2(sum(cr[k] * axis[k] for k in range(3)),
                                    sum(pp[k] * tp[k] for k in range(3))))
    out, best_f, best_d = frame, frontness(frame), 0.0
    for d in (theta, -theta, theta + 180.0, theta - 180.0):
        fr = roll_hand(frame, side, d, refs=refs)
        f = frontness(fr)
        if f > best_f:
            out, best_f, best_d = fr, f, d
    if best_d:                       # one refinement step
        p2 = _pa(out)
        cr = _vcross(pr(p2), tp)
        d2 = math.degrees(math.atan2(sum(cr[k] * axis[k] for k in range(3)),
                                     sum(pr(p2)[k] * tp[k] for k in range(3))))
        fr = roll_hand(out, side, d2, refs=refs)
        if frontness(fr) > best_f:
            out, best_f = fr, frontness(fr)
    return out, _vunit(_to_body(out, _pa(out)))


def arm_hinge_metrics(frame, side="right"):
    """Per-frame anim4d CHECK metrics (one-person raised-arm wave), BODY
    space unless noted: elbow (interior deg), sideways/twist/hinge_front
    (elbow_local), elbow_dir (unit shoulder->elbow, body), elbow_back
    (=-dot(elbow_dir, TRUE body forward): + = elbow faces behind),
    elbow_front_u (=dot(elbow-shoulder, TRUE forward): -5 = the joint sits
    5 u BEHIND the shoulder's frontal plane), fa_up (forearm vs up deg),
    wrist_head (FK wrist height above the head joint, record u), hand_az
    (side lean of the HAND above the shoulder: degrees(atan2(body-x, up));
    anim4e body +X = the arm's own named side, so + = leaning OUTWARD -
    the wave amplitude read-out)."""
    pos = animfk.fk_positions(*animfk.decode_frame(frame))
    sh = pos[BONE_AT["upper_%s_arm" % side]]
    el = pos[BONE_AT["lower_%s_arm" % side]]
    wr = pos[BONE_AT["%s_hand" % side]]
    ha = pos[BONE_AT["%s_fingers" % side]]
    hd = pos[BONE_AT["head"]]
    e = elbow_local(frame, side)
    _up, front, _out = body_axes(frame)
    acos = lambda t: math.degrees(math.acos(max(-1.0, min(1.0, t))))
    dse = [el[k] - sh[k] for k in range(3)]
    edir = _vunit(dse)
    fa = _vunit([wr[k] - el[k] for k in range(3)])
    eb = _to_body(frame, edir)
    hand = _to_body(frame, [ha[k] - sh[k] for k in range(3)])
    return dict(
        elbow=acos(-sum(edir[k] * fa[k] for k in range(3))),
        sideways=e["sideways"], twist=e["twist"], hinge_front=e["hinge_front"],
        hinge=e["hinge"], elbow_dir=eb,
        elbow_back=-sum(edir[k] * front[k] for k in range(3)),
        elbow_front_u=sum(dse[k] * front[k] for k in range(3)),
        fa_up=acos(fa[1]), wrist_head=wr[1] - hd[1],
        hand_az=math.degrees(math.atan2(hand[0], hand[1])))


def _pre_yaw(mats, deg):
    R = axis_mat(1, math.radians(deg))
    return [mmul(R, M) for M in mats]


def split_body_yaw(mats_or_frame):
    """(body_mats, yaw): every world matrix pre-multiplied by Ry(pose_yaw),
    i.e. rotations expressed IN BODY SPACE (relative to the pelvis facing
    yaw, pose_yaw(body_mats) = 0). apply_body_yaw(mats, yaw) is the exact
    inverse, so split/apply round-trips and a blend of body poses carries NO
    whole-body turn: the yaw travels as ONE separate angle."""
    if not isinstance(mats_or_frame, list):
        mats_or_frame = decode_mats(mats_or_frame)
    y = pose_yaw(mats_or_frame)
    return _pre_yaw(mats_or_frame, y), y


def apply_body_yaw(mats, yaw):
    """Body-space matrices -> world matrices facing `yaw` (one rigid turn of
    the whole pose; no bone takes its own path through the turn)."""
    return _pre_yaw(mats, -yaw)


def blend_body_frames(a, b, t, refs=None, root="lerp", yaw=None):
    """Frame a blended toward frame b by t with the YAW SEPARATED from the
    pose (anim3b rule 1): the 19 bones are quaternion-slerped in BODY space
    (split_body_yaw of each side) and the whole-body yaw is interpolated as
    ONE shortest-path angle applied AFTER the pose blend. Endpoints are
    byte-exact like blend_frames (refs = previous produced frame); Move
    vectors blend in body space and are turned back at yaw(t); root per the
    `root` flag exactly as blend_frames.
    yaw (anim3c): if given, this ABSOLUTE facing (deg) replaces the
    interpolation at this t - the caller owns the yaw schedule (e.g. a
    capped deg/frame turn); the body-space pose blend is unaffected."""
    angA, rootA, mvA = animfk.decode_frame(a)
    angB, rootB, mvB = animfk.decode_frame(b)
    if refs is None:
        refs = angA
    bA, yA = split_body_yaw([animfk.rotm(x) for x in angA])
    bB, yB = split_body_yaw([animfk.rotm(x) for x in angB])
    yt = (yaw if yaw is not None
          else yA + t * ((yB - yA + 180.0) % 360.0 - 180.0))
    wm = apply_body_yaw(slerp_mats(bA, bB, t), yt)
    words = frame_words(a)
    for i in range(19):
        words[i] = _word(words[i], encode_mat(wm[i], refs[i]))
    out = put_words(a, words)
    if yaw is None and t <= 0.0:
        mv = mvA
    elif yaw is None and t >= 1.0:
        mv = mvB
    else:
        mb = lerp_moves({i: turn_vec(v, yA) for i, v in mvA.items()},
                        {i: turn_vec(v, yB) for i, v in mvB.items()}, t)
        mv = {i: turn_vec(v, -yt) for i, v in mb.items()}
    out = _set_moves(out, mv)
    if root == "a":
        return out
    r = rootB if root == "b" else lerp_root(rootA, rootB, t)
    return set_root_engine(out, *[int(round(v)) for v in r])


# ---------------------------------------------------------------- metrics
def bone_dir(M_or_frame, bone):
    """Unit FK direction of the bone's own segment (its joint toward the
    first chained child) in record space, e.g. thigh or upper-arm axis."""
    if not isinstance(M_or_frame, list):
        pos = animfk.fk_positions(*animfk.decode_frame(M_or_frame))
    else:
        raise ValueError("bone_dir needs a frame (root/moves also required)")
    i = _bone_index(bone)
    ch = _CHILDREN.get(i, ())
    if not ch:
        raise ValueError("bone %r has no chained child" % (bone,))
    v = [pos[ch[0]][k] - pos[i][k] for k in range(3)]
    n = math.sqrt(sum(c * c for c in v))
    return [c / n for c in v]


def pitch_below_horizon(v):
    """Deg a direction vector makes with straight DOWN (0 = hanging straight
    down, 90 = horizontal) - the thigh-kick / arm-raise metric."""
    return math.degrees(math.acos(max(-1.0, min(1.0, -v[1]))))


def foot_heights(frame, floor=0.0):
    """FK (left_foot, right_foot) height above `floor` (record y units,
    floor = record y of the mat: the stance feet sit ~14 above y = 0)."""
    pos = animfk.fk_positions(*animfk.decode_frame(frame))
    return (pos[BONE_AT["left_foot"]][1] - floor,
            pos[BONE_AT["right_foot"]][1] - floor)


# ---------------------------------------------------------------- yaw
def pose_yaw(M_or_frame, bone=0):
    """Geometric yaw (deg) of a bone's local -Z axis in record space,
    projected on x/z. PURE NUMBER - unchanged by the anim4e frame fix;
    ground truth (body_axes) says local -Z is the figure's BACK (facing =
    local +Z), so read this as the BACK-facing yaw. turn_frame(deg) shifts
    this yaw by -deg (Ry pre-multiply)."""
    if not isinstance(M_or_frame, list):
        M_or_frame = decode_mats(M_or_frame)
    i = _bone_index(bone)
    M = M_or_frame[i]
    fx, fz = -M[0][2], -M[2][2]
    return math.degrees(math.atan2(fx, -fz))


# ---------------------------------------------------------------- checks
def max_step(frames, comp=(0, 2)):
    """The largest cyclic consecutive raw jump in components `comp`
    (default X and Z - the M4 flip components) over a frame list."""
    prev = None
    worst = 0
    for f in frames:
        ang = animfk.decode_frame(f)[0]
        if prev is not None:
            for i in range(19):
                for k in comp:
                    worst = max(worst, abs(cd(ang[i][k], prev[i][k])))
        prev = ang
    return worst


def max_root_step(frames):
    """Largest consecutive root change (record units, per-axis max)."""
    prev = None
    worst = 0.0
    for f in frames:
        r = animfk.decode_frame(f)[1]
        if prev is not None:
            worst = max(worst, max(abs(a - b) for a, b in zip(r, prev)))
        prev = r
    return worst


# ------------------------------------------------------- CLEARANCE RULE (anim3d)
# The partner file of a throw is PART OF THE MOVE: when the attacker stops
# falling with the victim, the victim's own path must clear him.
# CLEARANCE RULE (general): from the release frame on, EVERY frame the
# minimum distance victim-bones -> attacker torso/legs >= MIN_CLEARANCE u
# (checked per frame by clearance(); tests call it on the produced ROM).
MIN_CLEARANCE = 6.0                                        # record units
VICTIM_BONES = (0, 1, 2, 3, 4, 5, 6, 7, 12, 13, 14)        # spine, head, legs
ATTACKER_TORSO_LEGS = (0, 1, 2, 5, 6, 7, 12, 13, 14)       # torso + legs


def min_distance(attacker_frame, victim_frame,
                 att_bones=ATTACKER_TORSO_LEGS, vic_bones=VICTIM_BONES):
    """Min bone-POINT distance victim<->attacker in the shared record space
    (both files FK in ONE space - anim3d contact proof: held victim hands
    5-18 u from the attacker's shoulders on every carry frame)."""
    pa = animfk.fk_positions(*animfk.decode_frame(attacker_frame))
    pv = animfk.fk_positions(*animfk.decode_frame(victim_frame))
    return min(math.sqrt(sum((pv[i][k] - pa[j][k]) ** 2 for k in range(3)))
               for i in vic_bones for j in att_bones)


def clearance(attacker_frames, victim_frames, release, min_d=MIN_CLEARANCE):
    """CLEARANCE RULE check from the RELEASE frame on:
    -> (ok, per_frame [(fr, minD), ...]) - ok iff EVERY frame from `release`
    to the last common frame has min distance >= min_d. Frames where the two
    are legitimately in contact (carrying) are BEFORE the release."""
    n = min(len(attacker_frames), len(victim_frames))
    per = [(k, min_distance(attacker_frames[k], victim_frames[k]))
           for k in range(release, n)]
    return all(md >= min_d for _k, md in per), per
