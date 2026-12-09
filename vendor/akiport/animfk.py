"""anim1: the 19-bone FK convention of an AkiAnimation stream frame (NM Rev1).

CONVENTION - frozen 2026-11-26 on the PAUSED-game capture
/srv/wwf/pj64bridge/anim1_paused.jsonl (10 paused_stable poses; evidence
numbers in reports/anim1.md, test in tests/test_anim_fk.py):

* Frame = 0x62 B stream row (endpose.FIELDS layout). The 19 four-byte words
  at WORD_OFFS (FIELDS rotation entries in table order) are the bone
  rotations in BONES order. Word bits: a1 = bits 0-9 -> Rx, a2 = bits 10-19
  -> Ry, a3 = bits 20-29 -> Rz; angle_deg = raw * 360/1024 EXACTLY (decode
  fn 0x80013600 mul.d, no offset, no sign-mag, no facing term - record
  angles are absolute world; converged record == row on 54/54 fields of
  rock_bottom, 0 fields at +180 - the M4 "+180 when |delta_0|>~120" flip is
  a transient of the blend loop only (0-4 fields seen per live pose), never
  a decode variant).
* M(bone) = Rx(a1) @ Ry(a2) @ Rz(a3) (row-major).
* Root word 0x04 (OverallMove) = ABSOLUTE (x, y, z) record-space pelvis
  position, SIGN-MAGNITUDE fields bits 0-10/11-21/22-31 (engine decode fn
  0x80013600 @0x80013794, proven anim2 on the live capture + records; the
  old 10-bit (x, h, z) view and "0x80079F10 accumulator" note are
  superseded - scratch is 0x80069F10, written verbatim, never accumulated).
  y is the pelvis height in half world units (row y=87 -> world 174).
* Positions (record space: anchor-relative, world axes, scale EXACTLY 1 -
  all 11 chain-pair lengths = bind length 1.0000 in all 10 poses):
      pelvis = (x, y, z) of the root word       [absolute, anim2 settled]
      6 moved bones = pelvis + Move/2           (3-byte sign-mag fields)
      chain:  pos_child = pos_parent + M_parent @ (OFFS_child - OFFS_parent)
  Single PARENT matrix (no chain product), z-component of OFFS is 0, no
  facing rotation of angles or offsets.
* Joint records 0x800A1130 + ent*11532 (19 x 124 B): slot 0 = root record
  (angles 0, pos ~ anchor x-flipped); slot b = BONE b-1 (+0x00 float angles
  (a1,a2,a3) deg, +0x0C float pos). upper_right_arm (bone 18, word 18) has
  NO slot, so lower_right_arm's parent is absent from the record array.
  Player 2 = streams 0x80299010/0x802990A0, player 1 = 0x80299130/0x802991C0
  (buffer->player map; P2 record NOT at +11532 - all zeros, base open).
* Exported world joints (player+0x120) are NOT this space: per-bone table
  scale 0.44..1.03 (builder tables 0x80047FB8/0x80047FCC) and held-victim
  IK (leg lengths vary only while held: sd 0.10 vs 0.03) - A3 items.

Skeleton block: NM Rev 1 ROM 0x48ad2, 80 B: 0..38 19 s8 (x,y) joint offsets
(OFFS, z = 0, block order), 39..58 processing order, 59..78 parents (1-based,
0 = none). Block order == the 19 joint triples at player+0x120 == the FIELDS
4-byte entries minus OverallMove == WORD_OFFS order.
"""
import math

from .endpose import FIELDS

DEG = 360.0 / 1024.0

# (skeleton/RAM name, FIELDS name of its rotation word, Move field or None)
BONES = [
    ("pelvis", "Crotch", None),
    ("lower_ab", "LowerAb", "LowerAbMove"),
    ("upper_body", "UpperBody", "UpperBodyMove"),
    ("neck", "Neck", None),
    ("head", "Head", None),
    ("lower_left_leg", "LowerLeftLeg", None),
    ("upper_left_leg", "UpperLeftLeg", "LeftLegMove"),
    ("left_foot", "LeftFoot", None),
    ("left_hand", "LeftHand", None),
    ("left_fingers", "LeftFingers", None),
    ("lower_left_arm", "LowerLeftArm", None),
    ("upper_left_arm", "UpperLeftArm", "LeftArmMove"),
    ("lower_right_leg", "LowerRightLeg", None),
    ("upper_right_leg", "UpperRightLeg", "RightLegMove"),
    ("right_foot", "RightFoot", None),
    ("lower_right_arm", "LowerRightArm", None),
    ("right_hand", "RightHand", None),
    ("right_fingers", "RightFingers", None),
    ("upper_right_arm", "UpperRightArm", "RightArmMove"),
]
OFF_AT = {n: o for o, s, w, n in FIELDS}
PARENTS = [-1, -1, -1, 2, 3, 6, -1, 5, 10, 8, 11, -1, 13, -1, 12, 18, 15, 16, -1]
OFFS = [(0, 10), (0, 23), (0, 35), (0, 58), (0, 72), (9, -31), (9, 6),
        (9, -74), (24, 7), (24, -4), (24, 29), (22, 56), (-9, -31), (-9, 6),
        (-9, -74), (-24, 29), (-24, 7), (-24, -4), (-22, 56)]
# block bytes 39..58 (1-based -> 0-based): parents always precede children
PROCESS = [0, 1, 2, 3, 4, 6, 5, 7, 11, 10, 8, 9, 13, 12, 14, 18, 15, 16, 17]
# rotation word offsets: the FIELDS 4-byte entries in table order
WORD_OFFS = [o for o, s, w, n in FIELDS if s == 4 and n != "OverallMove"]
MOVE_OFFS = {i: OFF_AT[mv] for i, (_s, _n, mv) in enumerate(BONES) if mv}

CONVENTION = {
    "angle_unit_deg": DEG,
    "field_order": "a1=bits0-9 Rx, a2=bits10-19 Ry, a3=bits20-29 Rz",
    "order": "Rx @ Ry @ Rz", "transpose": False, "offset": 0,
    "flip": "none (M4 +180 is a transient of the blend loop)",
    "chain": "pos_c = pos_p + M_parent @ (OFFS_c - OFFS_p)",
    "root": "pelvis=root(x,y,z) sign-mag 11/11/10; moved=pelvis+Move/2; scale 1; no facing",
}


def smag(b):
    return -(b & 0x7F) if b & 0x80 else b


def angles(word):
    """The three raw 10-bit rotation values (a1, a2, a3) of a bone word."""
    return (word & 0x3FF, (word >> 10) & 0x3FF, (word >> 20) & 0x3FF)


def root_xyz(word):
    """The root word's (x, y, z) - engine decode (anim2): sign-magnitude
    fields at bits 0-10 / 11-21 / 22-31, ABSOLUTE record-space pelvis
    position (half world units); see akiport.animroot ENGINE RULE.
    (The old (x, h, z) 10-bit view of the same 4 bytes is superseded.)"""
    def sm(v, sb):
        return -(v & (sb - 1)) if v & sb else v & (sb - 1)
    return (sm(word & 0x7FF, 0x400), sm((word >> 11) & 0x7FF, 0x400),
            sm(word >> 22, 0x200))


def decode_frame(fr):
    """-> (angles19 [(a1,a2,a3) raw], root (x,h,z), moves{bone:(x,y,z)})."""
    ang = [angles(int.from_bytes(fr[o:o + 4], "big")) for o in WORD_OFFS]
    root = root_xyz(int.from_bytes(fr[0x04:0x08], "big"))
    moves = {i: tuple(smag(b) for b in fr[o:o + 3])
             for i, o in MOVE_OFFS.items()}
    return ang, root, moves


def _axis(k, t):
    c, s = math.cos(t), math.sin(t)
    if k == 0:
        return [[1, 0, 0], [0, c, -s], [0, s, c]]
    if k == 1:
        return [[c, 0, s], [0, 1, 0], [-s, 0, c]]
    return [[c, -s, 0], [s, c, 0], [0, 0, 1]]


def _mmul(A, B):
    return [[sum(A[i][t] * B[t][j] for t in range(3)) for j in range(3)]
            for i in range(3)]


def rotm(a):
    """M = Rx(a1) @ Ry(a2) @ Rz(a3) for a raw 10-bit triple."""
    M = _axis(0, a[0] * DEG * math.pi / 180.0)
    M = _mmul(M, _axis(1, a[1] * DEG * math.pi / 180.0))
    M = _mmul(M, _axis(2, a[2] * DEG * math.pi / 180.0))
    return M


def fk_positions(ang, root, moves):
    """19 bone positions in record space (anchor-relative, world axes,
    scale 1): pelvis (0, h/2, 0) [root x/z rule = A2], 6 moved bones
    pelvis + Move/2, chain bones pos_p + M_parent @ (OFFS_c - OFFS_p)."""
    M = [rotm(a) for a in ang]
    pos = [None] * 19
    pos[0] = [float(root[0]), float(root[1]), float(root[2])]
    for i, mv in moves.items():
        pos[i] = [pos[0][k] + mv[k] / 2.0 for k in range(3)]
    for i in PROCESS:
        p = PARENTS[i]
        if p < 0 or i in moves:
            continue
        dx = OFFS[i][0] - OFFS[p][0]
        dy = OFFS[i][1] - OFFS[p][1]
        pos[i] = [pos[p][k] + M[p][k][0] * dx + M[p][k][1] * dy
                  for k in range(3)]
    return pos
