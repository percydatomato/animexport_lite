"""skel1 goal 3: render a ROM anim row (or any angles/places) as a posed
model sheet - the views_sheet decode + skelgeom.bone_frames.

Mesh rule (skel.c/lifted.cpp join_part_to_bones): part k mesh header byte 3
hi nibble = first group size, lo = second group size; vertices [0,hi) draw
with JOINS[k] SECOND bone matrix, [hi,hi+lo) with the FIRST bone matrix, the
rest with the part\'s own; a bone arg 0 = the root (identity in record
space). Bone matrix = skelgeom bone_frames world = translate(-off) . [R|place]
- meshes are bind space, so v\' = v . bone_world.

usage: python tools/skel1_pose_render.py --rom R --rec N --ftid 0x34C1
        --frames 0,10,20,30 [--views front,side] [--out out.png]
        [--check-capture live.json] [--angles npz:key]
"""
import argparse
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                ".."))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import numpy as np  # noqa: E402
from PIL import Image, ImageDraw  # noqa: E402
from akiport import animfk, heads, render3d, skelgeom  # noqa: E402
from akiport.project import Project  # noqa: E402
from akiport.animroot import frames as anim_frames  # noqa: E402
from akiport.animblend import nframes  # noqa: E402
import h16_render as h16  # noqa: E402
import skel1_live_check as LC  # noqa: E402

ROOT_M = np.eye(4)


class RModel:
    """same face/uv as a Model, transformed positions."""

    def __init__(self, m, mats):
        from akiport.model import Model
        off_own = None
        self.faces = m.faces
        P = np.array(m.positions)
        infl = m.influence
        n = len(P)
        g1, g2 = infl >> 4, infl & 0xF
        gi = np.minimum(np.arange(n), 10**9)
        grp = np.full(n, -1)           # -1 = own (caller sets part id)
        grp[:g1] = -2                  # second bone of the join
        grp[g1:g1 + g2] = -3           # first bone of the join
        self._grp = grp
        self._P = P
        self._m = m

    def uv_texels(self, w, h):
        return self._m.uv_texels(w, h)


# body-group list (akiport.bodies.NM_PARTS order) -> skeleton bone that
# draws it (Waist Back = part 22 = child of bone 1, Chest Back = part 23 =
# child of bone 2, skel.c). Slots 6..19 = bones 6..19.
SLOT_BONE = [1, 1, 2, 2, 3, 3, 6, 7, 8, 9, 10, 11, 12,
             13, 14, 15, 16, 17, 18, 19]
# the part id whose JOIN list and influence nibbles the slot uses (split
# pieces are parts 22 (Pelvis Left, child of 1), 23 (Waist Back, child of 2),
# 24 (Chest Back, child of 3, no joins in NM's list))
SLOT_PART = [1, 22, 2, 23, 3, 24, 6, 7, 8, 9, 10, 11, 12,
             13, 14, 15, 16, 17, 18, 19]


def posed_parts(models_tiles, t, ang, pl):
    """-> [(model, tile, w, h)] posed by (angles, places);
    models_tiles = h16.body_parts list, index i = part id i+1."""
    E = skelgeom.bone_frames(t, ang, pl)
    M = {k: np.array(E[k]["world"]) for k in range(1, 20)}
    out = []
    for i, (m, tile, w, h) in enumerate(models_tiles):
        if i >= len(SLOT_BONE) or m is None:
            continue
        bone = SLOT_BONE[i]
        k = SLOT_PART[i]  # joins are keyed by PART id
        own = M[bone]
        rm = RModel(m, None)
        Ph = np.c_[rm._P, np.ones(len(rm._P))]
        P = (Ph @ own)[:, :3]
        g1 = rm._grp == -2
        g2 = rm._grp == -3
        if g1.any() or g2.any():
            j = skelgeom.JOINS.get(k, (0, 0))
            for mask, jb in ((g1, j[1]), (g2, j[0])):
                if mask.any():
                    jm = M[jb] if jb else ROOT_M
                    Phm = np.c_[rm._P[mask], np.ones(int(mask.sum()))]
                    P[mask] = (Phm @ jm)[:, :3]
        class _M:
            def __init__(self, mm, Pp):
                self.faces = mm.faces
                self.positions = [tuple(v) for v in Pp]
                self._mm = mm

            def uv_texels(self, w, h):
                return self._mm.uv_texels(w, h)
        out.append((_M(m, P), tile, w, h))
    return out


def sheet(a):
    p = Project(a.rom)
    t = skelgeom.load(open(a.rom, "rb").read())
    ht = heads.find(p)
    models, pals, _r = h16.body_parts(p, a.rec)
    parts_all = []
    for mf, pal in zip(models, pals):
        if not mf or not pal:
            parts_all.append((None, None, 0, 0))
            continue
        w2, h2, tile = h16.ci8_tile(p, pal)
        from akiport.model import Model
        parts_all.append((Model(p.read_file(mf), mf), tile, w2, h2))
    rows = anim_frames(p.read_file(int(a.ftid, 0)))
    frs = [int(x) for x in a.frames.split(",")]
    cells = []
    for f in frs:
        ang, root, moves = animfk.decode_frame(rows[f])
        d2, pl = LC.row_to_frames(t, ang, root, moves)
        cells.append([render3d.render_parts(
            posed_parts(parts_all, t, d2, pl), view=v, scale=3)[0]
            for v in a.views])
    cw = max(im.width for row in cells for im in row)
    ch = max(im.height for row in cells for im in row)
    lab = 14
    img = Image.new("RGB", (cw * len(frs), (ch + lab) * len(a.views)),
                    (40, 40, 60))
    d = ImageDraw.Draw(img)
    for c, row in enumerate(cells):
        for r, im in enumerate(row):
            d.text((c * cw + 2, r * (ch + lab) + 1),
                   "f%d %s" % (frs[c], a.views[r]), fill=(255, 255, 0))
            img.paste(im, (c * cw, r * (ch + lab) + lab), im)
    ms = 1600
    fsc = ms / max(img.size)
    if fsc < 1:
        img = img.resize((round(img.width * fsc), round(img.height * fsc)),
                         Image.LANCZOS)
    img.save(a.out)
    print("saved", a.out, img.size)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--rom", default="/srv/wwf/roms/"
                                     "WWF No Mercy (USA) (Rev 1).z64")
    ap.add_argument("--rec", type=int, default=60)
    ap.add_argument("--ftid", default="0x34C1")
    ap.add_argument("--frames", default="0,8,16,24,32,40")
    ap.add_argument("--views", default="front,side")
    ap.add_argument("--out", default="/srv/wwf/roms/out/skel1/pose_render.png")
    a = ap.parse_args()
    a.views = a.views.split(",")
    sheet(a)


if __name__ == "__main__":
    main()
