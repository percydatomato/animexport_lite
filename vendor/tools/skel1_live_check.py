"""skel1 goal A: check the live part-matrix captures against the ROM rows.

GROUND TRUTH MODEL (proved 2026-11-29 on dvd_stock_sat_e_take2, rot err 0.00
on motion samples): each part's node holds the forced gSPForceMatrix of that
part's mesh, in N64 fixed Mtx stored TRANSPOSED (column-vector op
M = P.V.W, translation in column 3): memory M = op^T = W^T . V^T . P^T
(P.V = projection x camera; P's diagonal f, f*3/4, 1 = the observed column
scales 3.39/2.54/1.01, f = cot(fovy/2)). W is the TREE product bone . root
(skel.c: node+0x5C = bone x parent world), so for parts k and 1:

    rel_k = M_k . inv(M_1) = (bone_1^-1 . bone_k)^T   (GENERAL 4x4 inverse!)

camera, projection and the wrestler root cancel EXACTLY (rotation AND
translation) - rel is expressed in bone 1's (pelvis) space; bone_k =
skelgeom.bone_frames(...)['world'][k]. Even game ticks draw exact key f;
odd ticks blend key f -> f+1 by share (alpha fitted from ALPHAS). Per sample
we report the matched stored frame + per part residual position (u) and
rotation (deg) error = the twist/IK signal.

usage: python tools/skel1_live_check.py [--rom R] [--cap C] [--pair AID BID]
                        [--lo N --hi N] [--out J]
defaults: stock Rev1 ROM + dvd_stock_sat_e_take2.jsonl + pair 0x34C1/0x34C2.
"""
import argparse
import json
import os
import struct
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                ".."))
import numpy as np  # noqa: E402
from akiport import animfk, skelgeom  # noqa: E402
from akiport.project import Project  # noqa: E402
from akiport.animroot import frames as anim_frames  # noqa: E402

NODE = 0xB8
ALPHAS = (0.0, 0.25, 0.5, 0.75)
MATCH_SCORE = 0.35               # max 3x3 element err: rows explain the draw
BONES = list(range(1, 20))       # part k (1..19) is bone k; part 0 = root


def mtx(b):
    hi = struct.unpack_from(">16h", b, 0)
    lo = struct.unpack_from(">16H", b, 32)
    v = [h + l / 65536.0 for h, l in zip(hi, lo)]
    return np.array([[v[4 * i + j] for j in range(4)] for i in range(4)])


def row_to_frames(t, ang, root, moves):
    deg = [[a * animfk.DEG for a in tri] for tri in ang]
    places = [None] * 19
    for b in range(19):
        if t["parent"][b] == 0:
            mv = moves.get(b)
            places[b] = ([root[k] + mv[k] / 2.0 for k in range(3)] if mv
                         else [float(root[0]), float(root[1]), float(root[2])])
    return deg, places


def expected_rels(t, rows):
    """-> (labels, relR[C,19,3,3], relT[C,19,3]) for all (frame, alpha)
    candidates incl. blends f->f+1 (blend_keys: angle-space, shortest wrap)."""
    dec = [row_to_frames(t, *animfk.decode_frame(r)) for r in rows]
    labels, rR, rT = [], [], []

    def add(f, al, ang, pl):
        E = skelgeom.bone_frames(t, ang, pl)
        e1i = np.linalg.inv(np.array(E[1]["world"]))
        rel = [np.array(E[k]["world"]) @ e1i for k in BONES]
        labels.append((f, al))
        rR.append(np.stack([r[:3, :3].T for r in rel]))
        rT.append(np.stack([r[3, :3] for r in rel]))

    for f, (ang, pl) in enumerate(dec):
        add(f, 0.0, ang, pl)
        if f + 1 < len(dec):
            a2, p2 = dec[f + 1]
            for al in ALPHAS[1:]:
                ba = [[a1[k] + al * (((a2[b][k] - a1[k] + 180.0) % 360.0)
                                     - 180.0) for k in range(3)]
                      for b, a1 in enumerate(ang)]
                bp = [[p1[k] + al * (p2[b][k] - p1[k]) for k in range(3)]
                      if p1 else None for b, p1 in enumerate(pl)]
                add(f, al, ba, bp)
    return labels, np.stack(rR), np.stack(rT)


def sample_rels(blob):
    """-> relR (4,19,3,3), relT (4,19,3), ok (4,19 bool: captured rel is an
    actual rotation; dead/stale parts (e.g. Saturn's neck actor 4) are False).
    """
    mats = {}
    for k in BONES:
        nd = blob[k * NODE:(k + 1) * NODE]
        mats[k] = (mtx(nd[0x38:]), mtx(nd[0x78:]))
    outR, outT = [], []
    for p in (0, 1):
        try:
            inv1 = np.linalg.inv(mats[1][p])
        except np.linalg.LinAlgError:
            inv1 = None
        for q in (0, 1):
            if inv1 is None:
                RR = np.full((19, 3, 3), 1e6)
                TT = np.full((19, 3), 1e6)
            else:
                rel = [mats[k][q] @ inv1 for k in BONES]
                RR = np.stack([r[:3, :3].T for r in rel])
                TT = np.stack([r[3, :3] for r in rel])
            outR.append(RR)
            outT.append(TT)
    R = np.stack(outR)
    col = np.sqrt((R * R).sum(axis=2))          # (4,19,3) column norms
    ok = np.abs(col - 1.0).max(axis=2) < 0.25
    return R, np.stack(outT), ok


def rot_deg(A, B):
    """geodesic deg between rotations (A,B: (19,3,3))."""
    R = np.einsum("kij,klj->kil", A, B)
    tr = np.trace(R, axis1=-2, axis2=-1)
    return np.degrees(np.arccos(np.clip((tr - 1.0) / 2.0, -1.0, 1.0)))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--rom", default="/srv/wwf/roms/"
                                     "WWF No Mercy (USA) (Rev 1).z64")
    ap.add_argument("--cap", default="/srv/wwf/pj64bridge/captures/"
                                     "dvd_stock_sat_e_take2.jsonl")
    ap.add_argument("--pair", default="0x34C1,0x34C2")
    ap.add_argument("--lo", type=int, default=0)
    ap.add_argument("--hi", type=int, default=100000)
    ap.add_argument("--out", default="")
    a = ap.parse_args()
    raw = open(a.rom, "rb").read()
    t = skelgeom.load(raw)
    proj = Project(a.rom)
    exp = []
    for ft in [int(x, 16) for x in a.pair.split(",")]:
        exp.append(expected_rels(t, anim_frames(proj.read_file(ft))))

    lines = open(a.cap).read().splitlines()
    res = {"rom": a.rom, "cap": a.cap, "pair": a.pair, "slots": {}}
    for si in (0, 1):
        labels, ER, ET = exp[si]
        rows = []
        for idx, ln in enumerate(lines[1:]):
            if not (a.lo <= idx <= a.hi):
                continue
            r = json.loads(ln)
            blob = bytes.fromhex(r["slot%d" % si])
            CR, CT, OK = sample_rels(blob)
            err = np.abs(CR[:, None] - ER[None, :]).max(axis=(3, 4))
            err = np.where(OK[:, None, :], err, -np.inf)
            mx = err.max(axis=2)                      # (4, C) per parity
            par, ci = np.unravel_index(int(np.argmin(mx)), mx.shape)
            ci = int(ci)
            sc = float(mx[par, ci])
            pos = np.abs(CT[par] - ET[ci]).max(axis=1)
            rd = rot_deg(CR[par], ER[ci])
            rows.append({"idx": idx, "frame": r["frame"], "f": labels[ci][0],
                         "alpha": labels[ci][1], "score": round(sc, 4),
                         "pos": [round(float(v), 2) if o else None
                                 for v, o in zip(pos, OK[par])],
                         "rot": [round(float(v), 1) if o else None
                                 for v, o in zip(rd, OK[par])]})
        good = [q for q in rows if q["score"] < MATCH_SCORE]
        print("== slot %d: %d samples, %d matched (3x3 err < %.2f)" %
              (si, len(rows), len(good), MATCH_SCORE))
        if good:
            print("   frames:", " ".join(str(q["f"]) for q in good))
            print("   alphas:", " ".join(str(q["alpha"]) for q in good))

            def summ(key, fn):
                out = []
                for k in range(19):
                    vs = [q[key][k] for q in good if q[key][k] is not None]
                    out.append(round(float(fn(vs)), 1) if vs else None)
                return out
            print("   pos med:", summ("pos", np.median))
            print("   pos max:", summ("pos", max))
            print("   rot med:", summ("rot", np.median))
            print("   rot max:", summ("rot", max))
        res["slots"][str(si)] = rows
    if a.out:
        with open(a.out, "w") as fh:
            json.dump(res, fh)
        print("wrote", a.out)


if __name__ == "__main__":
    main()
