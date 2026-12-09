"""skel1: NM Rev1 skeleton geometry - a 1:1 Python port of the game's own bone
math (UNM arcade_bones.cpp = proven twin of func_80012BE0 / func_80012130,
plus skel.c's bone/part hierarchy), with the tables read from the ROM.

GAME FACTS (sources: ultimate-no-mercy arcade_bones.cpp build()/drive(),
mod/src/skel.c setup_nm(), lifted.cpp make_rotation_xyz @0x80010E50):

* 19 body bones, 1-based ids 1..19 == akiport.animfk.BONES order.
  ROM tables (Rev1): OFFS 0x48AD2 19 x (s8 x, s8 y) bind offsets (z = 0);
  ORDER 0x48AF9 19 (parents before children); PARENT 0x48B0D bone -> parent
  (0 = limb root); PART 0x48B40 20 entries, -1 except bones 10/18
  (left/right fingers -> part classes 0/1 with per-build-class scale/shift).
* Bone rotation matrix (func_80010E50), row-major row-vector M, p' = p.M + t:
      M = [ cz*cy, sz*cx + cz*sy*sx, sz*sx - cz*sy*cx
           -sz*cy, cz*cx - sz*sy*sx, cz*sx + sz*sy*cx
            sy,   -cy*sx,            cy*cx            ]
  (the transpose of animfk.rotm under the other convention: the same transform
  R = Rx(a1) @ Ry(a2) @ Rz(a3), angles ABSOLUTE world degrees = raw*360/1024).
  A bone's DRAWN orientation is its OWN R - parent rotations are NOT composed
  into it; only its PLACE is chained:
      place_c = place_p + (off_c - off_p) . M_p + t_p   (row-vector form)
      place   = record place for root bones (PARENT == 0).
  That is the whole engine: absolute per-bone angles + chained places.
* Part mesh of a bone is drawn with v' = (v - off) . R + place (arcade
  mul(part, local) with part = identity + translate(-offx, -offy, 0) for the
  usual part class -1); meshes live in BIND space (bind posed = identity).
  skel.c joins: up to 2 vertex groups of a part may be drawn with a NEIGHBOUR
  bone's matrix instead (JOINS below = func_8000D284 calls in skel.c).
* Whole-wrestler transform: root node matrix = st+0x18 . (Ry(turn) +
  translation = entity place (-x, y, z)); compare bones RELATIVE to it.
"""
import math
import struct

ROM_OFFS = 0x48AD2
ROM_ORDER = 0x48AF9
ROM_PARENT = 0x48B0D
ROM_PART = 0x48B40
DEG = 360.0 / 1024.0
D2R = math.pi / 180.0

NAMES = ["pelvis", "lower_ab", "upper_body", "neck", "head",
         "lower_left_leg", "upper_left_leg", "left_foot", "left_hand",
         "left_fingers", "lower_left_arm", "upper_left_arm",
         "lower_right_leg", "upper_right_leg", "right_foot",
         "lower_right_arm", "right_hand", "right_fingers", "upper_right_arm"]

# part -> bone: part k is bone k (1..19); extra part actors: 20->5 (head),
# 21->20 (2nd head piece), 22->1, 23->2, 24->3 (NM split torso), 25..27 ->
# attachment parents from the descriptor. joins = the two neighbour bones
# whose matrices draw the part's first two vertex groups (skel.c setup_nm):
JOINS = {2: (1, 3), 23: (1, 3), 6: (8, 7), 13: (15, 14), 11: (9, 12),
         16: (17, 19), 1: (0, 14), 22: (7, 14), 5: (0, 3), 3: (0, 5)}
PART_PARENT = {20: 5, 21: 20, 22: 1, 23: 2, 24: 3}


def _tables_at(rom):
    """ROM offset of the OFFS table: Rev1's fixed place, else found by content (the 19 bind
    offsets = animfk.OFFS) - US 1.0 has the same tables 0xA0 later (2026-12-09)."""
    from akiport import animfk
    pat = struct.pack(">38b", *[v for xy in animfk.OFFS for v in xy])
    if rom[ROM_OFFS:ROM_OFFS + 38] == pat:
        return ROM_OFFS
    i = rom.find(pat)
    if i >= 0 and rom.find(pat, i + 1) < 0:
        return i
    return ROM_OFFS


def load(rom):
    """rom = full NM ROM bytes (Rev1, US 1.0 ...) -> tables dict."""
    d = _tables_at(rom) - ROM_OFFS
    offs = struct.unpack_from(">38b", rom, ROM_OFFS + d)
    t = {"offs": [(offs[i * 2], offs[i * 2 + 1]) for i in range(19)],
         "order": list(struct.unpack_from(">19b", rom, ROM_ORDER + d)),
         "parent": list(struct.unpack_from(">19b", rom, ROM_PARENT + d)),
         "part": list(struct.unpack_from(">20b", rom, ROM_PART + d))}
    assert t["offs"][0] == (0, 10) and t["offs"][18] == (-22, 56), "ROM tables"
    assert t["order"][:6] == [1, 2, 3, 4, 5, 7] and t["part"][10] == 0
    return t


def rotation(ax, ay, az):
    """func_80010E50: 4x4 row-major row-vector rotation (t row = identity)."""
    cx, sx = math.cos(ax * D2R), math.sin(ax * D2R)
    cy, sy = math.cos(ay * D2R), math.sin(ay * D2R)
    cz, sz = math.cos(az * D2R), math.sin(az * D2R)
    czsy, szsy = cz * sy, sz * sy
    return [[cz * cy, sz * cx + czsy * sx, sz * sx - czsy * cx, 0.0],
            [-sz * cy, cz * cx - szsy * sx, cz * sx + szsy * cx, 0.0],
            [sy, -cy * sx, cy * cx, 0.0],
            [0.0, 0.0, 0.0, 1.0]]


def rot_set_t(m, x, y, z):
    m[3] = [x, y, z, 1.0]
    return m


def mul(a, b):
    """arcade mul(): o = a . b (row-major, row-vector convention)."""
    return [[((a[r][0] * b[0][c] + a[r][1] * b[1][c]) + a[r][2] * b[2][c])
             + a[r][3] * b[3][c] for c in range(4)] for r in range(4)]


def xform(m, x, y, z):
    """func_80038B20: point (row vector) through a matrix."""
    return (((m[0][0] * x + m[1][0] * y) + m[2][0] * z) + m[3][0],
            ((m[0][1] * x + m[1][1] * y) + m[2][1] * z) + m[3][1],
            ((m[0][2] * x + m[1][2] * y) + m[2][2] * z) + m[3][2])


def bone_frames(t, angles, places):
    """arcade build(): angles/places indexed by bone id 1..19 at [0..18]
    ((a1,a2,a3) deg, (x,y,z) record place - only limb roots' places are read).
    Returns per bone id list index (0 unused): dict(place, R, local, part,
    world); world = part . local = the bone's draw matrix in BIND space."""
    out = [None] * 20
    for i in range(19):
        b = t["order"][i]
        p = t["parent"][b - 1]
        off = t["offs"][b - 1]
        if p:
            po = t["offs"][p - 1]
            px, py, pz = xform(out[p]["local"], off[0] - po[0],
                               off[1] - po[1], 0.0)
        else:
            px, py, pz = places[b - 1]
        local = rotation(*angles[b - 1])
        rot_set_t(local, px, py, pz)
        part = [[1, 0, 0, 0], [0, 1, 0, 0], [0, 0, 1, 0],
                [-float(off[0]), -float(off[1]), 0.0, 1.0]]
        out[b] = {"place": (px, py, pz), "R": [r[:3] for r in local[:3]],
                  "local": local, "part": part, "world": mul(part, local)}
    return out


def euler(R):
    """Angles (a1,a2,a3) deg with rotation(a)[0:3,0:3] == R[:3][:3]
    (R read as the 3x3 of rotation(); principal branch)."""
    r = [list(row[:3]) for row in R[:3]]
    sy = max(-1.0, min(1.0, r[2][0]))
    a2 = math.asin(sy) / D2R
    if abs(math.cos(a2 * D2R)) > 1e-9:
        a1 = math.atan2(-r[2][1], r[2][2]) / D2R
        a3 = math.atan2(-r[1][0], r[0][0]) / D2R
    else:
        a1 = math.atan2(r[1][2], r[1][1]) / D2R
        a3 = 0.0
    return (a1 % 360.0, a2 % 360.0, a3 % 360.0)


def euler_branches(R):
    """Angle triples (deg 0..360) that reproduce rotation() 3x3 == R within
    1e-5, incl. the (a1+180, 180-a2, a3+180) family."""
    w = euler(R)
    ok = []
    for s in (0.0, 1.0):
        c = ((w[0] + 180.0 * s) % 360.0,
             (w[1] if not s else (180.0 - w[1])) % 360.0,
             (w[2] + 180.0 * s) % 360.0)
        M = rotation(*c)
        if all(abs(M[r][k] - R[r][k]) < 1e-5 for r in range(3) for k in range(3)):
            ok.append(c)
    return ok


def rot_y(deg, pos=(0.0, 0.0, 0.0)):
    """func_80010FD4 (turn about y) with the translation row set."""
    c, s = math.cos(deg * D2R), math.sin(deg * D2R)
    return [[c, 0.0, -s, 0.0], [0, 1, 0, 0], [s, 0.0, c, 0.0],
            [pos[0], pos[1], pos[2], 1.0]]


def root_matrix(st, pos, yaw_deg):
    """drive(): root node matrix = st . (Ry + place); pos = (-x, y, z)."""
    return mul(st, rot_y(yaw_deg, pos))


def m16(m):
    return [v for row in m for v in row]


def mtx_fixed(b):
    """N64 Mtx (0x40 B: 16 x s16 int, then 16 x u16 frac) -> 16 floats."""
    hi = struct.unpack_from(">16h", b, 0)
    lo = struct.unpack_from(">16H", b, 32)
    return [h + l / 65536.0 for h, l in zip(hi, lo)]


def inv4(m):
    """Invert a row-vector affine 4x4 (row 3 = translation)."""
    r = [row[:3] for row in m[:3]]
    t = m[3][:3]
    a = [[r[c][rr] for c in range(3)] for rr in range(3)]
    det = (a[0][0] * (a[1][1] * a[2][2] - a[1][2] * a[2][1])
           - a[0][1] * (a[1][0] * a[2][2] - a[1][2] * a[2][0])
           + a[0][2] * (a[1][0] * a[2][1] - a[1][1] * a[2][0]))
    if abs(det) < 1e-12:
        return None

    def cof(i, j):
        mn = [a[r2][:j] + a[r2][j + 1:] for r2 in range(3) if r2 != i]
        s = -1.0 if (i + j) % 2 else 1.0
        return s * (mn[0][0] * mn[1][1] - mn[0][1] * mn[1][0])
    ai = [[cof(j, i) / det for j in range(3)] for i in range(3)]
    ri = [[sum(r[k][c2] * ai[k][j] for k in range(3)) for c2 in range(3)]
          for j in range(3)]
    ti = [-sum(t[k] * ai[k][j] for k in range(3)) for j in range(3)]
    return [[ri[0][0], ri[0][1], ri[0][2], 0.0],
            [ri[1][0], ri[1][1], ri[1][2], 0.0],
            [ri[2][0], ri[2][1], ri[2][2], 0.0],
            [ti[0], ti[1], ti[2], 1.0]]
