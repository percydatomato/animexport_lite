"""Rig export: NM ROM + wrestler record + anims -> rig.json + textures.
Logic vendored from ~/nmrig/nmrig_export.py (vgroups/mesh/main loop),
byte-for-byte equivalent decoding, argparse removed."""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
for _p in (os.path.join(HERE, "vendor"), os.path.join(HERE, "vendor", "tools")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import numpy as np                                            # noqa: E402
from PIL import Image                                         # noqa: E402

from akiport import animfk, skelgeom                          # noqa: E402
from akiport.animroot import frames as anim_frames            # noqa: E402
from akiport.model import Model                               # noqa: E402
import h16_render as h16                                      # noqa: E402
import skel1_live_check as LC                                 # noqa: E402
import skel1_pose_render as PR                                # noqa: E402


def vgroups(m, part_id, own_bone):
    """bone id per vertex (0 = root): first nibble group -> JOINS second bone,
    second group -> JOINS first bone, rest -> own bone (skel1_pose_render)."""
    n = len(m.positions)
    g1, g2 = m.influence >> 4, m.influence & 0xF
    j = skelgeom.JOINS.get(part_id, (0, 0))
    out = [own_bone] * n
    for i in range(min(g1, n)):
        out[i] = j[1]
    for i in range(g1, min(g1 + g2, n)):
        out[i] = j[0]
    return out


def mesh(m, tile, w, h, bones, name, texdir, dz=0.0):
    tex = f"{name}.png"
    Image.frombytes("RGBA", (w, h), bytes(c for px in tile for c in px)).save(
        os.path.join(texdir, tex))
    uv = m.uv_texels(w, h)
    return dict(name=name, tex=tex, w=w, h=h,
                pos=[[float(v[0]), float(v[1]), float(v[2]) + dz] for v in m.positions],
                uv=[[c / w, 1.0 - r / h] for c, r in uv],
                faces=[list(f) for f in m.faces], bone=bones)


def frames_json(p, t, fid):
    """one anim file -> list of frames, each = 19 bone world matrices
    (nmrig_export.py main loop, same header-clip rule)."""
    raw = p.read_file(fid)
    rows = anim_frames(raw)
    dur = (raw[2] << 8) | raw[3]                     # header u16#1 = 2*(NF-1)+1
    if 0 < (dur >> 1) + 1 <= len(rows):
        rows = rows[:(dur >> 1) + 1]                 # stale rows past dur
    frames = []
    for row in rows:
        ang, root, moves = animfk.decode_frame(row)
        d2, pl = LC.row_to_frames(t, ang, root, moves)
        E = skelgeom.bone_frames(t, d2, pl)
        frames.append([np.array(E[k]["world"], float).tolist() for k in range(1, 20)])
    return frames


def export(p, rec, outdir, anims):
    """anims: [(fid, action_name)]. Writes outdir/rig.json + textures/.
    Returns rig.json dict."""
    raw = open(p.rom.path, "rb").read()
    t = skelgeom.load(raw)
    os.makedirs(os.path.join(outdir, "textures"), exist_ok=True)
    texdir = os.path.join(outdir, "textures")
    ht = h16.head_tables(p)
    models, pals, r = h16.body_parts(p, rec)
    slots = h16.style_struct(p, r[30])
    hp, _ = h16.hair_pal(p, r[31])
    meshes = []
    for i, mf in enumerate(models):
        if not mf or not pals[i] or i >= len(PR.SLOT_BONE):
            continue
        bone, part = PR.SLOT_BONE[i], PR.SLOT_PART[i]
        w, h, tile = h16.ci8_tile(p, pals[i])
        hs = slots[1] if i == 4 else slots[2] if i == 5 else 0
        extra = None
        if hs:
            hw, hh, htile = h16.ci4_tile(p, hs, hp)
            if (hw, hh) == (w, h):
                tile = h16.over(tile, htile)
            else:
                extra = (hw, hh, htile)
        m = Model(p.read_file(mf), mf)
        nm = f"{i:02d}_{skelgeom.NAMES[bone - 1]}"
        meshes.append(mesh(m, tile, w, h, vgroups(m, part, bone), nm, texdir))
        if extra:
            hw, hh, htile = extra
            meshes.append(mesh(m, htile, hw, hh, vgroups(m, part, bone),
                               nm + "_hair", texdir, dz=0.5))
    hparts, info = h16.head_parts(p, ht, r)
    for k, (m, tile, w, h) in enumerate(hparts):
        part = 5 if k == 0 else 20
        meshes.append(mesh(m, tile, w, h, vgroups(m, part, 5),
                           "head" if k == 0 else "face", texdir))
    aj = [dict(fid=hex(fid), name=n, frames=frames_json(p, t, fid))
          for fid, n in anims]
    rig = dict(rom=os.path.basename(p.rom.path), rec=rec, info=info,
               bones=skelgeom.NAMES, parent=list(t["parent"]),
               offs=[list(o) for o in t["offs"]],
               meshes=meshes, anims=aj)
    json.dump(rig, open(os.path.join(outdir, "rig.json"), "w"))
    return rig
