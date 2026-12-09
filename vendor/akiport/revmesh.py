"""15u: put a Revenge body's MESHES on a No Mercy BodyType's own part list.

15r gave BodyType `bt` its own 20-entry MODEL list (the BT-keyed table);
this module fills such a list with the Revenge body itself: the 14 limb
parts map 1:1 (verified same-frame by 15k/15u: boxes agree, uniform scale
1.0), and the 3 Revenge torso meshes are SPLIT by vertex position onto the
six No Mercy halves - Pelvis R/L at x=0, Waist/Chest F/B at z=0 - the same
planes the stock No Mercy halves' own vertices show (Pelvis R all x<=0,
Pelvis L all x>=0, Waist/Chest Front all z>=0, Back mostly z<0, like stock
Waist Back's 4 z>0 verts). The (Ci8Palette, texture) pairs are the Revenge
Ci4 tiles painted with the CAPTURED finished palettes (the ROM part
palettes hold placeholder skin ramps - 15m), reusing revbody's paint path
(load_pal_json + remap_palette + build_ci8*).

15u2 (proven by the reviewer's play-tested bisect ROMs, roms/bisect/v23_*):
F1 the mesh header's byte 2 is the PLAIN face count (no 0x80 flag; only
   byte 1 carries 0x80). nfaces|0x80 made the game read 147 faces -> NaN.
F2 byte 3 = vertex WELDS (see WELD_NEIGHBOURS below). Revenge's torso weld
   bytes copied onto the split halves (0x99 with 15 verts < 9+9) -> NaN on
   selecting the costume; Revenge's thigh welds (0x98) into the SPLIT
   pelvis -> hard lock when the legs draw. See WELD semantics below.
F3 a paletted tile must fit 2 KB of TMEM: a Ci8 tile over 2048 texel bytes
   draws green/transparent. Such tiles are written as Ci4 at full size
   (header w-1,h-1,00,10,01,01,log2w,log2h; bisect ROM P/W); the palette
   file stays the 512 B Ci8 one (the game adds 16 x SkinColor to the 0-15
   indices). A >2 KB tile needing more than 16 colours is refused.
F4 NM attire only SWAPS MODELS - the body tile is reused and the attire is
   painted into it at runtime - so on a Revenge-mesh body every attire item
   draws garbage (bisect ROMs T-V). The record's attire bytes + colour
   bytes must all be 0 (zero_attire; --record). Limitation: changing c4's
   attire in the Mall locks the game.
F5 the split halves keep the Revenge mesh's orientation and bytes 4-7
   (mirroring the back halves the NM way made them spiky - bisect ROM Q/R).

15u4 (v25, play-test findings on v24):
F1 the slot-5 (chest BACK) collar SNAPs collapsed the collar patches into
   the x=+-5 plane -> the skin neck quad showed as a square from behind;
   reverted (SNAP keeps only the slot-4 front pair; slot 5 byte 3 stays 0).
F2 the forearm sleeve cuff ring (y 3-4) sat ABOVE the palm's y=6 wrist
   ring seam -> an orange skin band at the wrist; the cuff ring moves down
   6 over the glove cuff (EXT table).
F3 the oversized block boots / never-drawn imported feet: root-caused -
   the foot-slot mesh is game-GENERATED from the group-1 boot template
   1116 (nv43+6 dup rows) for every Boots byte value; the imported
   4C5D/4C64 are never DMA'd (their textures are). Structural (build
   group 1); needs a code patch or user decision - NOT fixed in v25.
F4 the 15u3 limb welds thinned calf/elbow when animated: dropped the four
   limb welds and created the stock-style joint overlap instead (OVERLAP
   table: the seam-coincident ring moves +8 into the neighbour).

WELD semantics (W1, proven on stock No Mercy group-1 meshes 110C-111D by
vertex-position coincidence, tools/w1_weld_probe.py / w1b_overlap.py):
header byte 3 = (nA << 4) | nB. Part vertices [0,nA) weld to neighbour A
and [nA,nA+nB) to neighbour B - the rings sit at the FRONT of the vertex
list, A first, then B (stock Pelvis R A0: verts 0-9 = R Upper Leg's hip
ring; Pelvis L 0A: verts 0-9 = L Upper Leg's; Waist 67: 0-5 = a Chest
ring, 6-12 = a Pelvis ring; Lower Leg 76: 0-6 Upper Leg, 7-12 Foot;
Lower Arm 77: 0-6 Upper Arm, 7-13 Hand). The ring vertices coincide with
vertices of the neighbour by POSITION (any order inside the neighbour -
not the parent's last N, not by index). Stock Upper Leg/Upper Arm/Hand/
Foot declare 0: the hip/elbow seam is welded from the pelvis/lower-arm
side. So the split halves get rings computed the stock way (reweld_half:
pelvis halves weld to the thighs, waist halves to chest + pelvis halves),
the Revenge thighs' 0x98/0x97 are ZEROED (they referenced the unsplit
Revenge pelvis; No Mercy stock puts that weld on the pelvis side), and
the forearms keep their Revenge 0x87/0x77 (their neighbours - upper arm,
hand - are copied byte-identical). Neck gap: the Revenge chest declares
no weld and the head/neck mesh is not in the part list, so the chest
halves stay byte3 = 0 (open limitation).

Space: the new 20-entry model list and palette list go into the SECOND dead
function, ROM 0x35FC0-0x3634F (912 B, RAM 0x800353C0, prologue addiu
sp,sp,-0xb8, epilogue jr ra / addiu sp,sp,0xb8 at 0x3633C/0x36340, tail
nops to 0x3634F; the next function starts at 0x36350). The first dead
function has only 48 B spare (0xDDF8-0xDE27) - two 0x2C lists do not fit.
apply() PROVES the function dead before writing it (15q find_refs + j and
branch-target scans + a u32-word scan over both loaded pages) and writes
the same `jr ra; nop` guard as 0xDAEC.

Safety: the writes are the two lists + guard words in the proven-dead
function, the BT-table entry [bt], pal pointer-table slot [pal_group],
pal_map[bt], and the record's attire bytes. The model map (the BUILD
GROUP, hard limit 0-10) is untouched. MenuGuard refuses anything that
changes what a CAW-menu BodyType draws; the new palette group must be one
no menu BodyType selects (this ROM + stock).
"""

import math
import struct

from . import bodies, bodygroup, codepatch
from .bodytex import (build_ci4, build_ci8, build_ci8_palette,
                      remap_palette, tile_indices)
from .model import Model

Refusal = bodygroup.Refusal

DEAD2_LO, DEAD2_HI = 0x35FC0, 0x36350       # second dead function, ROM
DEAD2_RAM = codepatch.rom_to_ram(DEAD2_LO)  # 0x800353C0
DEAD2_WORDS = {DEAD2_LO: 0x27BDFF48,        # addiu sp,sp,-0xb8
               0x3633C: 0x03E00008,         # jr ra
               0x36340: 0x27BD00B8}         # addiu sp,sp,0xb8
DEAD2_TAIL_NOP = (0x36344, 3)               # three nops to the next fn

# the torso split: Revenge part -> ((NM half A, plane, side), (NM half B, ..))
# NM halves: Pelvis R x<0, Pelvis L x>0; Waist/Chest Front z>0, Back z<0
# 15u5 (LIVE, tools/u5_live_seams.py, v25 RAM): the game never sets node
# matrices for the three BACK/LEFT torso halves (their rows stay raw +
# IDENTITY -> they pose at unposed model coords, a "t-shirt" near the feet
# in our render and no posed back wall in the body: the left hip had no
# pelvis wall at all -> hips 5.3-8.5, and the back collar was absent ->
# neck skin showing). FIX: import the UNSPLIT Revenge torso into the three
# slots the game DOES pose (0 PelvisR, 2 WaistF, 4 ChestF; counts 41/42,
# 32/32, 42/48 <= 127) and make the never-posed slots (1, 3, 5) degenerate
# 3-vert/1-face collapsed triangles (invisible wherever the game draws them).
TORSO_SPLIT = {0: ((0, 0, -1), (1, 0, +1)),     # Pelvis    -> x=0
               1: ((2, 2, +1), (3, 2, -1)),     # Stomach   -> z=0
               2: ((4, 2, +1), (5, 2, -1))}     # Chest     -> z=0
TORSO_FULL = {0: 0, 1: 2, 2: 4}                 # 15u5: unsplit -> posed slot
TORSO_EMPTY = (1, 3, 5)                         # 15u5: degenerate slots

MAX_VERTS = MAX_FACES = 127                   # the u7 header counts

# 15u2/W1: byte-3 weld neighbours per torso half slot, from the STOCK No
# Mercy group-1 meshes (Pelvis R A0 -> slot 14, Pelvis L 0A -> slot 7,
# Waist F 67 -> slot 4 + the pelvis halves, Waist B 67 -> slot 5 + the
# pelvis halves; ring A welds to the CHILD part, ring B to the PARENT, like
# stock). The thigh slots (7, 14) get byte 3 = 0 (stock NM declares 0
# there; the Revenge 0x98/0x97 referenced the unsplit Revenge pelvis and
# hard-locked).
WELD_NEIGHBOURS = {}                  # 15u5: torso welds dropped too - the
# live relative child/parent transforms (bend 4-6 deg, pivot far off-mesh)
# show the matrix path does NOT rotate adjacent parts about a shared joint,
# so any welded ring drifts open; overlap + radial press (GROW) instead.
WELD_LIMBS = {}                         # 15u4: limb welds dropped (F4)
OVERLAP = {6: 7, 13: 14, 11: 12, 16: 19}    # slot -> neighbour to overlap
OVERLAP_DELTA = (0, 16, 0)              # 15u5b: stock's 16-unit overlap
                                        # (15u4/F4: stock shin/thigh do 16)
NECK_FID = 0x14FF                       # NM's own neck part (code imm at 0x1987C)
NECK = "neck"                           # neighbour sentinel in WELD tables
WELD_ZERO = tuple(i for i in range(20) if i != 4)  # 15u5: byte 3 = 0
# everywhere except the chest-front -> neck weld (slot 4, ring A).

# 15u5b (v26 LIVE re-check, exhibition pose - bends 35-87 deg): presses of
# 2-3 with an 8-unit overlap still showed holes (user) - the drift at deep
# bends is bigger. v27: overlap 16 (stock's value), and the outer tube's
# rim gets clearance PAST the inner tube (hem hangs over the wall, no
# background line of sight): boot cuff +4 out, forearm cuff -3 IN (hug
# the upper arm: live gap 2.9/3.4 with the cuff 3 loose over the arm),
# pelvis hip socket ring +4, chest bottom block +4. EXT_UP raises the
# chest collar block (y >= 63) +4 so the coat collar surrounds the skin
# neck quad (its top edge 65 -> 69 above the quad top; head-Neck 3.16 is
# the game's own head/neck parts, out of reach).
# 15u5c (v27 live + user reference images): the chest hem +4 push made the
# BACK band worse (live 3.86 -> 5.02, background visible = line of sight
# under the lifted hem at 17 deg lean). v28: instead of pushing the chest
# bottom block out, EXT drops it 8 DOWN into the waist tube (axial overlap
# like the stock 16-unit joints: hem rings end at y 31..40, waist top rim
# 48 -> the coat wall hangs OUTSIDE the waist wall with 8+ axial cover at
# any lean; radial contact not required, cover is).
GROW = {6: ((-28, 100, 4),), 13: ((-28, 100, 4),),  # knee: boot cuff ring
        11: ((40, 60, -3),), 16: ((40, 60, -3),),   # elbow: cuff hugs in
        0: ((19, 100, 2), (-9, -3, 4))}             # pelvis top + hip rings
EXT_UP = {4: (1, 63, (0, 4, 0))}                    # 15u5b: collar up 4

# 15u3/A2+E1: position snaps (UVs and faces untouched, all moves <= 6.4):
# the FRONT collar verts onto the neck mesh's ring (RAM collar-neck gap 4.12).
# 15u4/F1: the slot-5 (back collar) snaps are REVERTED; the front (slot 4)
# snap + byte3 0x20 neck weld stay (front closed, back shows the coat).
# 15u5: the hip-seam snaps on the pelvis HALVES (slots 0/1) are dropped -
# the unsplit pelvis contains both hip rings natively (the snaps existed to
# close near-misses between the two half meshes and the thighs).
SNAP = {4: (((7, 62, 2), (5, 59, 0)), ((-7, 62, 2), (-5, 59, 0))),
        # 15u5c (user image c): the coat-crotch notch on his left - live gap
        # pair ThighL (3,-5,10) vs PelvisR (9,4,15): the pelvis crotch verts
        # (y 4, ABOVE the hip-socket press band -9..-3) hang 2 off the thigh
        # tops; pull both toward the crotch centre (moves 4.9).
        0: (((9, 4, 15), (7, 0, 13)), ((-9, 4, 15), (-7, 0, 13)))}

# 15u4/F2 (tools/u4_f2_wrist.py, renders 15u4_wrist_L/R.png): the palm
# slots (9/17, y -8..6) draw skin faces up to their y=6 wrist ring while
# the forearm SLEEVE cuff ring sits at y 3-4 -> an orange skin band shows
# at the wrist (v24 AND v23 frames f_016). Fix: extend the sleeve over the
# glove cuff - move every forearm vert at y <= 4 down 6 (cuff ring to
# y -3..-2, overlapping the palm tube; sleeve radius > palm radius, so the
# palm is hidden; overlap, no weld, no degenerate face).
EXT = {11: (1, 4, (0, -6, 0)), 16: (1, 4, (0, -6, 0)),   # axis, limit, delta
       4: (1, 48, (0, -8, 0))}    # 15u5c: chest bottom block down into waist

# 15u2/F4: attire + colour bytes that must be 0 on the record of a
# body-mesh BodyType (NM attire only swaps MODELS -> garbage on a Revenge
# body; proven by bisect ROMs T-V). EntranceAttire is NOT touched.
ATTIRE_ZERO = ["RingAttire", "RingAttireColor1", "RingAttireColor2",
               "UpperAttire", "UpperAttireColor1", "UpperAttireColor2",
               "Gloves", "GlovesColor", "Wristband", "WristbandColor",
               "LeftElbowPad", "LeftElbowPadColor", "RightElbowPad",
               "RightElbowPadColor", "LeftKneePad", "LeftKneePadColor",
               "RightKneePad", "RightKneePadColor", "Boots",
               "BootsColor1", "BootsColor2"]


def prove_dead2(d):
    """Refuse unless ROM 0x35FC0 is exactly the dead function of the 15t
    note and NOTHING references it: find_refs (jal, lui/load pairs, u32
    pointer words in the code page) plus j-target and branch-target scans
    over the code page plus a u32-word scan over both loaded pages."""
    for off, want in DEAD2_WORDS.items():
        got = struct.unpack_from(">I", d, off)[0]
        if got != want:
            raise Refusal(f"{off:#x}: word {got:08X}, expected the dead "
                          f"function's {want:08X} - not the untouched "
                          f"function at ROM {DEAD2_LO:#x}")
    off, n = DEAD2_TAIL_NOP
    if tuple(struct.unpack_from(">%dI" % n, d, off)) != (0,) * n:
            raise Refusal(f"{off:#x}: expected the function's tail nops")
    lo, hi = DEAD2_RAM, codepatch.rom_to_ram(DEAD2_HI)
    refs = codepatch.find_refs(d, lo, hi)
    if refs:
        raise Refusal(f"the dead function range {lo:#010x}-{hi:#010x} is "
                      f"already referenced: "
                      + ", ".join(f"{r['kind']}@{r['at']:#x}" for r in refs))
    for off in range(codepatch.CODE_LO, codepatch.CODE_HI - 4, 4):
        w = struct.unpack_from(">I", d, off)[0]
        op = w >> 26
        ram = codepatch.rom_to_ram(off)
        if op == 0x03:                        # j
            t = (ram & 0xF0000000) | ((w & 0x03FFFFFF) << 2)
            if lo <= t < hi:
                raise Refusal(f"j@{off:#x} targets {t:#010x} inside the "
                              f"dead function")
        if op in (0x04, 0x05, 0x06, 0x07) or 0x14 <= op <= 0x17:
            imm = w & 0xFFFF
            imm -= 0x10000
            t = ram + 4 + imm * 4
            if lo <= t < hi and not DEAD2_LO <= off < DEAD2_HI:
                raise Refusal(f"branch@{off:#x} targets {t:#010x} inside "
                              f"the dead function")
    for off in range(codepatch.CODE_LO, 0x1BD150 - 4, 4):
        v = struct.unpack_from(">I", d, off)[0]
        if lo <= v < hi:
            raise Refusal(f"u32 word {off:#x} = {v:#010x} points inside the "
                          f"dead function")
    return {"lo": lo, "hi": hi}


def split_half(m, plane, sign):
    """A Model file (bytes) holding the faces of `m` whose centroid sits on
    side `sign` of the model-space axis `plane` (0=x, 2=z), verts reindexed.
    Same header (scale / influence / offsets / texsize) as the source."""
    pts = m.positions
    keep = [f for f in m.faces
            if ((sum(pts[i][plane] for i in f) / 3.0) >= 0) == (sign > 0)]
    used = sorted({i for f in keep for i in f})
    if len(used) > MAX_VERTS or len(keep) > MAX_FACES:
        raise Refusal(f"split half of model {m.fid:#04X}: {len(used)} verts "
                      f"/ {len(keep)} faces over the {MAX_VERTS}/{MAX_FACES} "
                      f"limit")
    remap = {v: k for k, v in enumerate(used)}
    out = bytearray(8 + 8 * len(used) + 3 * len(keep))
    out[0:8] = m.data[0:8]
    out[1] = len(used) | 0x80
    out[2] = len(keep)                       # F1: byte 2 is PLAIN, no 0x80
    for k, v in enumerate(used):
        out[8 + 8 * k:16 + 8 * k] = m.data[8 + 8 * v:16 + 8 * v]
    o = 8 + 8 * len(used)
    for f in keep:
        out[o:o + 3] = bytes(remap[i] for i in f)
        o += 3
    return bytes(out)


def snap_positions(blob, moves):
    """Rewrite whole-vertex POSITIONS (s8 coords against the header's
    16 * offset words, unit 1): every vertex at an `old` position gets the
    `new` one; UVs, faces and the header untouched. Refuses unless each
    `old` matches exactly one vertex and the new coord fits s8."""
    m = Model(blob, 0)
    if m.data[0] & 0x7F:
        raise Refusal("snap: unit != 1 not supported")
    off = [b - 0x100 if b >= 0x80 else b for b in m.data[4:7]]
    want = {tuple(o): tuple(n) for o, n in moves}
    out = bytearray(blob)
    seen = {o: 0 for o in want}
    for i in range(m.nverts):
        p = m.positions[i]
        if p in want:
            seen[p] += 1
            coord = [c - 16 * off[k] for k, c in enumerate(want[p])]
            if not all(-0x80 <= c <= 0x7F for c in coord):
                raise Refusal(f"snap {p}: coord {coord} does not fit s8")
            o = 8 + 8 * i
            for k, c in enumerate(coord):
                out[o + k] = c & 0xFF
    for o, n in seen.items():
        if n != 1:
            raise Refusal(f"snap {o}: {n} vertices at that position, want 1")
    chk = Model(bytes(out), 0)
    old = [tuple(x) for x in m.positions]
    want_all = [want.get(p, p) for p in old]
    if chk.nverts != m.nverts or \
            [tuple(x) for x in chk.positions] != want_all:
        raise Refusal("snap: positions did not change as expected")
    return bytes(out)


def move_positions(blob, moves):
    """15u4: move EVERY vertex whose position is a key of `moves` by the
    delta value (s8-checked). Unlike snap_positions this is position ->
    DELTA and duplicates are expected and moved together (cuff/seam rings
    contain repeated positions)."""
    m = Model(blob, 0)
    if m.data[0] & 0x7F:
        raise Refusal("move: unit != 1 not supported")
    off = [b - 0x100 if b >= 0x80 else b for b in m.data[4:7]]
    out = bytearray(blob)
    hit = 0
    for i in range(m.nverts):
        p = m.positions[i]
        if p in moves:
            d = moves[p]
            coord = [p[k] - 16 * off[k] + d[k] for k in range(3)]
            if not all(-0x80 <= c <= 0x7F for c in coord):
                raise Refusal(f"move {p}+{d}: coord {coord} does not fit s8")
            o = 8 + 8 * i
            for k, c in enumerate(coord):
                out[o + k] = c & 0xFF
            hit += 1
    if not hit:
        raise Refusal("move: no vertex at any of the wanted positions")
    chk = Model(bytes(out), 0)
    want = [tuple(p[k] + moves.get(p, (0, 0, 0))[k] for k in range(3))
            for p in m.positions]
    if [tuple(x) for x in chk.positions] != want:
        raise Refusal("move: positions did not change as expected")
    return bytes(out)


def move_positions_below(blob, axis, limit, delta):
    """15u4/F2: move EVERY vertex with position[axis] <= limit by delta."""
    m = Model(blob, 0)
    if m.data[0] & 0x7F:
        raise Refusal("move: unit != 1 not supported")
    off = [b - 0x100 if b >= 0x80 else b for b in m.data[4:7]]
    out = bytearray(blob)
    hit = 0
    for i in range(m.nverts):
        p = m.positions[i]
        if p[axis] <= limit:
            coord = [p[k] - 16 * off[k] + delta[k] for k in range(3)]
            if not all(-0x80 <= c <= 0x7F for c in coord):
                raise Refusal(f"move y<={limit} {p}: coord {coord} "
                              f"does not fit s8")
            o = 8 + 8 * i
            for k, c in enumerate(coord):
                out[o + k] = c & 0xFF
            hit += 1
    if not hit:
        raise Refusal(f"move: no vertex at or below axis {axis} = {limit}")
    chk = Model(bytes(out), 0)
    want = [tuple(p[k] + (delta[k] if p[axis] <= limit else 0)
                  for k in range(3)) for p in m.positions]
    if [tuple(x) for x in chk.positions] != want:
        raise Refusal("move: positions did not change as expected")
    return bytes(out)


def move_positions_above(blob, axis, limit, delta):
    """15u5b: move EVERY vertex with position[axis] >= limit by delta."""
    m = Model(blob, 0)
    if m.data[0] & 0x7F:
        raise Refusal("move: unit != 1 not supported")
    off = [b - 0x100 if b >= 0x80 else b for b in m.data[4:7]]
    out = bytearray(blob)
    hit = 0
    for i in range(m.nverts):
        p = m.positions[i]
        if p[axis] >= limit:
            coord = [p[k] - 16 * off[k] + delta[k] for k in range(3)]
            if not all(-0x80 <= c <= 0x7F for c in coord):
                raise Refusal(f"move y>={limit} {p}: coord {coord} "
                              f"does not fit s8")
            o = 8 + 8 * i
            for k, c in enumerate(coord):
                out[o + k] = c & 0xFF
            hit += 1
    if not hit:
        raise Refusal(f"move: no vertex at or above axis {axis} = {limit}")
    chk = Model(bytes(out), 0)
    want = [tuple(p[k] + (delta[k] if p[axis] >= limit else 0)
                  for k in range(3)) for p in m.positions]
    if [tuple(x) for x in chk.positions] != want:
        raise Refusal("move: positions did not change as expected")
    return bytes(out)


def move_band_radial(blob, lo, hi, push):
    """15u5/GROW: press the ring of vertices with lo <= y <= hi radially
    OUTWARD from that ring's own centre, by `push` (integer units,
    s8-checked). Faces/UVs untouched."""
    m = Model(blob, 0)
    if m.data[0] & 0x7F:
        raise Refusal("grow: unit != 1 not supported")
    off = [b - 0x100 if b >= 0x80 else b for b in m.data[4:7]]
    pts = m.positions
    ring = [i for i, p in enumerate(pts) if lo <= p[1] <= hi]
    if not ring:
        raise Refusal(f"grow: no vertex in y band {lo}..{hi}")
    c0 = sum(pts[i][0] for i in ring) / len(ring)
    c2 = sum(pts[i][2] for i in ring) / len(ring)
    out = bytearray(blob)
    moved = 0
    for i in ring:
        p = pts[i]
        ux, uz = p[0] - c0, p[2] - c2
        nu = math.sqrt(ux * ux + uz * uz)
        if nu < 1e-6:
            continue
        dx, dz = round(ux / nu * push), round(uz / nu * push)
        coord = [p[k] - 16 * off[k] + (dx, 0, dz)[k] for k in range(3)]
        if not all(-0x80 <= c <= 0x7F for c in coord):
            raise Refusal(f"grow {p}+({dx},0,{dz}): coord {coord} does "
                          "not fit s8")
        o = 8 + 8 * i
        for k, c in enumerate(coord):
            out[o + k] = c & 0xFF
        moved += 1
    if not moved:
        raise Refusal("grow: no ring vertex off the ring centre")
    chk = Model(bytes(out), 0)
    if chk.nverts != m.nverts:
        raise Refusal("grow: vertex count changed")
    return bytes(out)


def degenerate_model(src_blob):
    """15u5: a valid, invisible stand-in for the never-posed torso slots:
    header from `src_blob`, 3 vertices at ONE position (the source's first
    vertex row copied) + 1 zero-area face -> nothing rasterizes wherever
    the game draws it."""
    out = bytearray(src_blob[0:8])
    out[1] = 3 | 0x80
    out[2] = 1                                # plain face count (F1)
    out[3] = 0
    row = src_blob[8:16]
    out += row * 3
    out += bytes((0, 1, 2))
    m = Model(bytes(out), 0)
    if len({tuple(p) for p in m.positions}) != 1 or m.nfaces != 1:
        raise Refusal("degenerate model did not build as intended")
    return bytes(out)


def reweld_half(blob, neigh_a, neigh_b):
    """Set a half-mesh's byte 3 = (nA << 4) | nB and reorder its vertices so
    ring A is [0,nA) and ring B is [nA,nA+nB): ring A = the vertices whose
    position coincides with a vertex of any part of `neigh_a`, ring B = the
    remaining vertices coinciding with `neigh_b` (W1 semantics: see the
    module docstring). Faces are reindexed like split_half does."""
    m = Model(blob, 0)
    pts = m.positions
    set_a = {p for nb in neigh_a for p in Model(nb, 0).positions}
    set_b = {p for nb in neigh_b for p in Model(nb, 0).positions}
    ring_a = [i for i, p in enumerate(pts) if p in set_a]
    in_a = set(ring_a)
    ring_b = [i for i, p in enumerate(pts) if p in set_b and i not in in_a]
    if neigh_a and not ring_a:
        raise Refusal("reweld: no vertex coincides with the declared "
                      "neighbour A - wrong neighbour or wrong split frame")
    if neigh_b and not ring_b:
        raise Refusal("reweld: no vertex coincides with the declared "
                      "neighbour B")
    if len(ring_a) > 15 or len(ring_b) > 15:
        raise Refusal(f"reweld: weld rings {len(ring_a)}+{len(ring_b)} do "
                      f"not fit the byte-3 nibbles")
    rest = [i for i in range(m.nverts)
            if i not in in_a and i not in set(ring_b)]
    order = ring_a + ring_b + rest
    remap = {v: k for k, v in enumerate(order)}
    out = bytearray(len(blob))
    out[0:8] = blob[0:8]
    out[3] = (len(ring_a) << 4) | len(ring_b)
    for k, v in enumerate(order):
        o = 8 + 8 * v
        out[8 + 8 * k:16 + 8 * k] = blob[o:o + 8]
    fo = 8 + 8 * m.nverts
    for k, f in enumerate(m.faces):
        out[fo + 3 * k:fo + 3 * k + 3] = bytes(remap[i] for i in f)
    return bytes(out)


def resolve_costume(rv, costume):
    """CostumeDefs[costume] -> (BodyType, flag, def ROM, 17 model FTIDs,
    17 (palette, texture) pairs)."""
    target, _unk, bt_byte, pairs = bodies.rev_costume_def(rv, costume)
    bt, flag = bt_byte & 0x7F, bt_byte >> 7
    defs_tab, _runs = bodies.rev_body_defs(rv)
    if defs_tab != bodies.RV_BODYTYPEDEFS:
        raise Refusal(f"located BodyTypeDefs at {defs_tab:#x}, expected "
                      f"{bodies.RV_BODYTYPEDEFS:#x}")
    def_off = codepatch.ram_to_rom(struct.unpack_from(
        ">I", rv.rom.data, bodies.RV_BODYTYPEDEFS + bt * 4)[0])
    models = bodies._u16s(rv.rom.data, def_off, 17)
    if struct.unpack_from(">H", rv.rom.data, def_off + 34)[0] != 0:
        raise Refusal(f"BodyTypeDef {bt} at {def_off:#x} has no 0 terminator")
    return bt, flag, def_off, models, pairs


def convert(rv, costume, neck_blob=None):
    """The 17 Revenge meshes -> 20 No Mercy part-slot meshes.

    Returns {"bt", "flag", "def", "pairs" (17 x (pal, tex)),
             "models": {nm_slot: (bytes, src_rev_slot)},
             "src": [17 x (model FTID, pal, tex)]}.
    `neck_blob` is NM's own neck part (NECK_FID) - required to weld the
    chest-front ring A to it (15u3).
    """
    bt, flag, def_off, models, pairs = resolve_costume(rv, costume)
    src = [(models[i], pairs[i][0], pairs[i][1]) for i in range(17)]
    out = {}
    for rv_i, nm_i in enumerate(bodies.REV_TO_NM):
        if nm_i is None:
            continue
        data = rv.read_file(models[rv_i])
        m = Model(data, models[rv_i])
        if m.nverts > MAX_VERTS or m.nfaces > MAX_FACES:
            raise Refusal(f"Revenge model {models[rv_i]:#04X}: {m.nverts} "
                          f"verts / {m.nfaces} faces over the limit")
        out[nm_i] = (data, rv_i)
    for rv_i, nm_i in sorted(TORSO_FULL.items()):
        data = rv.read_file(models[rv_i])
        m = Model(data, models[rv_i])
        if m.nverts > MAX_VERTS or m.nfaces > MAX_FACES:
            raise Refusal(f"Revenge torso model {models[rv_i]:#04X}: "
                          f"{m.nverts} verts / {m.nfaces} faces over limit")
        out[nm_i] = (data, rv_i)               # 15u5: UNSPLIT torso
    for rv_i, nm_i in sorted(TORSO_FULL.items()):
        out[2 * rv_i + 1] = (degenerate_model(out[nm_i][0]), rv_i)
    # 15u3: position snaps first (hip seam, collar -> neck), then byte 3.
    # Zero the slots stock NM leaves at 0 (thighs: Revenge's 0x98/0x97
    # referenced the UNSPLIT pelvis and hard-locked; chest back), re-weld
    # the four torso halves and the limb slots whose seams coincide
    # (rings found by position coincidence).
    for nm_i, moves in sorted(SNAP.items()):
        blob, rv_i = out[nm_i]
        out[nm_i] = (snap_positions(blob, moves), rv_i)
    # 15u4/F4: drop the limb welds and create the stock-style joint
    # OVERLAP instead - every vertex of a limb's seam ring (the positions
    # it shares with the neighbour, exactly what 15u3 welded) moves +8 into
    # the thigh / upper arm. Both tubes then overlap around the joint, so
    # the front AND back stay closed while animated, without dual-bound
    # ring verts (the thinning cause).
    for nm_i, nb_i in sorted(OVERLAP.items()):
        blob, rv_i = out[nm_i]
        ring = {p for p in Model(out[nb_i][0], 0).positions}
        moves = {p: OVERLAP_DELTA for p in ring if p in
                 set(Model(blob, 0).positions)}
        if not moves:
            raise Refusal(f"overlap slot {nm_i}: no seam-coincident vertex "
                          f"with slot {nb_i}")
        out[nm_i] = (move_positions(blob, moves), rv_i)
    # 15u4/F2: extend the forearm sleeve cuffs down over the glove cuffs
    for nm_i, (axis, limit, delta) in sorted(EXT.items()):
        blob, rv_i = out[nm_i]
        out[nm_i] = (move_positions_below(blob, axis, limit, delta), rv_i)
    # 15u5b: raise the chest collar block over the skin neck quad
    for nm_i, (axis, limit, delta) in sorted(EXT_UP.items()):
        blob, rv_i = out[nm_i]
        out[nm_i] = (move_positions_above(blob, axis, limit, delta), rv_i)
    # 15u5/GROW: press/hang the outer tube's rim rings over the inner
    # tube (15u5b: deeper values from the v26 live re-check + user's eyes).
    for nm_i, rings in sorted(GROW.items()):
        blob, rv_i = out[nm_i]
        for lo, hi, push in rings:
            blob = move_band_radial(blob, lo, hi, push)
        out[nm_i] = (blob, rv_i)
    for nm_i in WELD_ZERO:
        blob, rv_i = out[nm_i]
        b = bytearray(blob)
        b[3] = 0
        out[nm_i] = (bytes(b), rv_i)
    welds = dict(WELD_NEIGHBOURS)
    if neck_blob is None:
        raise Refusal("convert: neck part blob required for the chest-front "
                      "weld (15u3)")
    welds[4] = ((NECK,), ())
    welds.update(WELD_LIMBS)
    for nm_i, (na, nb) in sorted(welds.items()):
        blob, rv_i = out[nm_i]
        out[nm_i] = (reweld_half(blob, [neck_blob if k is NECK else out[k][0]
                                        for k in na],
                                 [neck_blob if k is NECK else out[k][0]
                                  for k in nb]), rv_i)
    return {"bt": bt, "flag": flag, "def": def_off, "pairs": pairs,
            "models": out, "src": src}


def tile_pair(rv, pal_fid, tex_fid, pal_words):
    """One Revenge (Ci4Palette, Ci4Texture) -> (Ci8Palette bytes, texture
    bytes) painted with the captured finished colours. Tiles up to 2048
    texels go out as Ci8 (the 15m path); a BIGGER paletted tile must stay
    Ci4 at full size (F3: two Ci8 pages do not fit the 2 KB TMEM - bisect
    X/Y drew green, W played): its 4bpp data is w*h/2 bytes <= 2 KB."""
    got = tile_indices(rv, pal_fid, tex_fid)
    if got is None:
        raise Refusal(f"Revenge texture {tex_fid:#04X} not readable")
    pw, px, w, h = got
    ov = pal_words.get(tex_fid)
    if ov is None:
        raise Refusal(f"texture {tex_fid:#04X} has no captured palette in "
                      f"--pal-json: the ROM palette holds placeholder skin "
                      f"colours (15m), painting with it would paint skin "
                      f"red")
    pw = list(ov)
    new_idx, new_pal = remap_palette(px, pw)
    tdata = rv.read_file(tex_fid)
    if w * h > 2048:
        if len(new_pal) > 16:
            raise Refusal(f"texture {tex_fid:#04X}: the {w}x{h} tile needs "
                          f"{len(new_pal)} colours - over the 16 a Ci4 "
                          f"tile (the only kind that fits 2 KB) can carry")
        if w & (w - 1) or h & (h - 1) or w < 2:
            raise Refusal(f"texture {tex_fid:#04X}: {w}x{h} is not a power "
                          f"of two - no Ci4 header size encoding")
        header = bytes([w - 1, h - 1, 0x00, 0x10, 0x01, 0x01,
                        w.bit_length() - 1, h.bit_length() - 1])
        return (build_ci8_palette(new_pal),
                header + build_ci4(new_idx, w, h))
    header = tdata[0:2] + struct.pack(">H", 256) + tdata[4:8]
    return build_ci8_palette(new_pal), build_ci8(new_pal, new_idx, header)


def zero_attire(dstw, record, bt):
    """F4: zero the attire + colour bytes of appearance record `record`,
    which must be a record of BodyType `bt`. NM attire only swaps MODELS
    (the body tile is painted at runtime), so attire draws garbage on a
    Revenge-mesh body (bisect ROMs T-V). EntranceAttire is not touched.
    Limitation: setting any of these again in the Mall locks the game."""
    from .writer import NM_APPEAR_IDX
    app = bytearray(dstw.proj.costume_file())
    nrec = len(app) // 38
    if not 0 <= record < nrec:
        raise Refusal(f"appearance record {record} out of range "
                      f"(0-{nrec - 1})")
    base = record * 38
    got = app[base + NM_APPEAR_IDX["BodyType"]]
    if got != bt:
        raise Refusal(f"record {record} has BodyType {got}, not {bt}: "
                      f"--record must name a record that draws BodyType {bt}")
    zeroed = []
    for fld in ATTIRE_ZERO:
        i = NM_APPEAR_IDX[fld]
        if app[base + i]:
            zeroed.append((fld, app[base + i]))
        app[base + i] = 0
    if not dstw.replace_file(1, bytes(app)):
        raise Refusal("the costume file did not fit after zeroing attire")
    return {"record": record, "zeroed": zeroed}


def _selections(d, tab):
    """Per BodyType: (model map value, palette map value, 20 model FTIDs,
    20 palette FTIDs) as the code resolves them in THIS rom."""
    bt_tab, keyed = bodygroup.bt_state(d)
    m_ptrs = bodygroup.table_ptrs(d, tab["model_ptrs"], bodygroup.MODEL_SLOTS)
    p_ptrs = bodygroup.table_ptrs(d, tab["pal_ptrs"], bodygroup.pal_cap(d, tab))
    mv, pv = (bodygroup._u16s(d, tab["model_map"], tab["map_len"]),
              bodygroup._u16s(d, tab["pal_map"], tab["map_len"]))
    bts = bodygroup._u32s(d, bt_tab, tab["map_len"]) if keyed else [0] * 32
    out = []
    for bt in range(tab["map_len"]):
        entry = bts[bt]
        off = (codepatch.ram_to_rom(entry) if entry
               else codepatch.ram_to_rom(m_ptrs[mv[bt]]))
        ft = bodygroup._u16s(d, off, bodygroup.LIST_PARTS)
        pft = bodygroup._u16s(d, codepatch.ram_to_rom(p_ptrs[pv[bt]]),
                              bodygroup.LIST_PARTS)
        out.append((mv[bt], pv[bt], tuple(ft), tuple(pft)))
    return out


def apply(dstw, src, costume=62, bt=23, pal_group=22, pal_words=None,
          record=None, guard=None):
    """Write the Revenge costume `costume` body as BodyType `bt`'s own mesh
    + palette lists in the second dead function, and zero the attire bytes
    of appearance record `record` (F4 - required). `dstw` is only written
    out after every check has passed. Returns the report dict."""
    nm = dstw.proj
    d = dstw.data
    if not 0 <= bt <= 63:
        raise Refusal(f"BodyType {bt} out of range (0-63)")
    if record is None:
        raise Refusal("body-mesh-import needs --record N: a body-mesh "
                      "BodyType's record must have its attire/colour bytes "
                      "zeroed (F4 - attire draws garbage on a Revenge body)")
    tab = bodygroup.locate(d)
    if tab["map_len"] not in (bodygroup.MAP_LEN_EXT, bodygroup.MAP_LEN_EXT2):
        raise Refusal("the body maps are the stock 24-entry ones: run "
                      "body-relocate, body-mesh-table and "
                      "body-bodytype-extend first")
    if bt >= tab["map_len"]:
        raise Refusal(f"BodyType {bt} is past this ROM's "
                      f"{tab['map_len']}-entry body maps")
    bt_tab, keyed = bodygroup.bt_state(d)
    if not keyed:
        raise Refusal("the model table is not BodyType-keyed: run "
                      "body-mesh-table first")
    if pal_group >= bodygroup.pal_cap(d, tab):
        raise Refusal(f"palette group {pal_group} is past the "
                      f"{bodygroup.pal_cap(d, tab)} pointer slots")
    if struct.unpack_from(">I", d, tab["pal_ptrs"] + 4 * pal_group)[0]:
        raise Refusal(f"palette pointer slot {pal_group} is already in use")
    if guard is not None:
        guard.check_textures(d, bt, pal_group, "body-mesh-import")
    dead = prove_dead2(d)

    conv = convert(src, costume, nm.read_file(NECK_FID))
    cur_pv = struct.unpack_from(">H", d, tab["pal_map"] + 2 * bt)[0]
    rep = {"costume": costume, "rev_bt": conv["bt"], "rev_flag": conv["flag"],
           "bodytype": bt, "pal_group": pal_group, "pal_from": cur_pv,
           "bt_table": bt_tab, "layout": dead}

    before = _selections(d, tab)

    # convert the tiles first: a missing captured palette aborts before
    # anything is written
    pairs = {}
    for nm_i, (_bytes, rv_i) in sorted(conv["models"].items()):
        pal, tex = conv["pairs"][rv_i]
        pairs[nm_i] = tile_pair(src, pal, tex, pal_words)

    writes = {"bt_entry": {bt: (dead["lo"] + 8, None)},
              "pal_map": {bt: pal_group}}
    if guard is not None:
        guard.check(d, tab, writes, "body-mesh-import")

    blobs = [(conv["models"][i][0], True) for i in range(20)]
    for i in range(20):
        pal_blob, tex_blob = pairs[i]
        blobs += [(pal_blob, True), (tex_blob, True)]
    fids = dstw.append_files(blobs)
    model_fid = fids[:20]
    pal_fid = {i: fids[20 + 2 * i] for i in range(20)}
    for i in range(20):
        if fids[20 + 2 * i + 1] != pal_fid[i] + 1:
            raise RuntimeError(f"palette/texture pair not consecutive for "
                               f"part {i}")

    # the two lists in the proven-dead function, behind the same guard as
    # the first dead function
    codepatch.write_guard(d, DEAD2_LO)
    m_list = DEAD2_LO + 8
    p_list = -(-(m_list + bodygroup.LIST_STRIDE) // 8) * 8
    if p_list + bodygroup.LIST_STRIDE > 0x3633C:
        raise Refusal("the two lists would reach the dead function's "
                      "jr ra tail")
    dstw.write_rom_bytes(m_list,
                         struct.pack(">%dH" % bodygroup.LIST_PARTS,
                                     *model_fid) + b"\x00\x00\x00\x00",
                         "15u BodyType model list (dead function 2)")
    dstw.write_rom_bytes(p_list,
                         struct.pack(">%dH" % bodygroup.LIST_PARTS,
                                     *[pal_fid[i] for i in range(20)])
                         + b"\x00\x00\x00\x00",
                         "15u palette group list (dead function 2)")
    m_ram, p_ram = (codepatch.rom_to_ram(m_list), codepatch.rom_to_ram(p_list))
    old_entry = struct.unpack_from(">I", d, bt_tab + 4 * bt)[0]
    dstw.write_rom_bytes(bt_tab + 4 * bt, struct.pack(">I", m_ram),
                         f"BodyType-keyed model table entry {bt}")
    dstw.write_rom_bytes(tab["pal_ptrs"] + 4 * pal_group,
                         struct.pack(">I", p_ram),
                         f"body palette pointer slot {pal_group}")
    dstw.write_rom_bytes(tab["pal_map"] + 2 * bt, struct.pack(">H", pal_group),
                         f"BodyType {bt} palette group")

    # after: the new ranges are referenced ONLY by the two table words, and
    # no code references them
    refs = codepatch.find_refs(d, dead["lo"], dead["hi"])
    code = codepatch.code_refs(refs)
    want = {bt_tab + 4 * bt, tab["pal_ptrs"] + 4 * pal_group}
    got = {r["at"] for r in refs}
    if code or got != want:
        at = lambda r: f"{r['at']:#x}"
        raise Refusal(f"after the patch the dead-function range is "
                      f"referenced by " + ", ".join(at(r) for r in refs)
                      + f" + code " + ", ".join(at(c) for c in code)
                      + f", expected exactly the table words "
                      + ", ".join(f"{w:#x}" for w in sorted(want)))

    # isolation: every other BodyType's effective selection is identical
    after = _selections(d, tab)
    changed = [i for i in range(len(before)) if before[i] != after[i]]
    if changed != [bt]:
        raise Refusal(f"the patch changed BodyTypes {changed}, expected only "
                      f"{bt}")
    if after[bt][0] != before[bt][0]:
        raise Refusal(f"BodyType {bt}'s build group (model map value) changed "
                      f"- it must stay {before[bt][0]}")

    rep.update({"model_list": m_list, "model_list_ram": m_ram,
                "pal_list": p_list, "pal_list_ram": p_ram,
                "fids": fids, "model_ftids": model_fid,
                "pal_ftids": [pal_fid[i] for i in range(20)],
                "src": conv["src"], "sources": {i: conv["models"][i][1]
                                                for i in range(20)},
                "selection_changed": changed,
                "bt_entry": (old_entry, m_ram),
                "attire": zero_attire(dstw, record, bt)})
    return rep
