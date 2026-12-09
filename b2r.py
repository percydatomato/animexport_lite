"""blend2rom logic vendored from ~/nmrig/blend2rom.py as importable functions.
Blender deform D = C T C^-1, T = W^T (W = skelgeom bone 'world', row vectors, bind -> record),
C = S Rz(180) AX. Per bone: R = W[:3,:3]; place = W[3,:3] + off R; root = pelvis place;
Move = 2 (place - root) for the moved bones. Channel layout (word flags) from the stock template
rows; equivalent-triplet continuity pass per bone (same step cost), plus a STOCK-PIN pre-pass:
where a bone's matrix at frame f decodes exactly to the template row f's matrix, the template's
raw triplets are forced - an untouched round trip stays byte-identical."""
import numpy as np
import os
import sys

VENDOR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor")
if VENDOR not in sys.path:
    sys.path.insert(0, VENDOR)
from akiport import animfk, animpose as ap, skelgeom       # noqa: E402
from akiport.animroot import frames as AF, set_root_engine  # noqa: E402

S = 0.01
AX = np.array([[1, 0, 0, 0], [0, 0, -1, 0], [0, 1, 0, 0], [0, 0, 0, 1]], float)
RZ = np.diag([-1.0, -1.0, 1.0, 1.0])
C = np.diag([S, S, S, 1.0]) @ RZ @ AX
CI = np.linalg.inv(C)
STANCE = 0x30E7


def rom_conv(p, t, fid=STANCE):
    """(OFFS, TRANS) for this ROM: bone record offsets and the rotm-vs-world transpose
    convention, pinned on a stock stance frame (blend2rom.py lines 19-40)."""
    OFFS = [np.array([o[0], o[1], 0.0]) for o in t["offs"]]
    st = AF(p.read_file(fid))[0]
    ang, root, moves = animfk.decode_frame(st)
    deg = [[x * animfk.DEG for x in tri] for tri in ang]
    pl = [None] * 19
    for b in range(19):
        if t["parent"][b] == 0:
            mv = moves.get(b)
            pl[b] = [root[k] + mv[k] / 2.0 for k in range(3)] if mv else [float(v) for v in root]
    E = skelgeom.bone_frames(t, deg, pl)
    Rk = np.array(E[3]["world"])[:3, :3]
    M3 = np.array(animfk.rotm(ang[2]))
    TRANS = np.abs(Rk - M3.T).max() < np.abs(Rk - M3).max()
    return OFFS, TRANS


def stock_rows(raw):
    """decoded frame rows of an anim file: NF = ((u16#1) >> 1) + 1."""
    return AF(raw)[:(((raw[2] << 8) | raw[3]) >> 1) + 1]


def to_rows(frames, template, t, OFFS, TRANS):
    rows = []
    for fi, fr in enumerate(frames):
        W = []
        for k in range(19):
            Dm = np.array(fr[k]).reshape(4, 4)
            T = CI @ Dm @ C
            W.append(T.T)
        tmpl = template[min(fi, len(template) - 1)]
        refs = ap.ref_list(rows[-1]) if rows else ap.ref_list(tmpl)
        words = ap.frame_words(tmpl)
        new = []
        for k in range(19):
            R = W[k][:3, :3]
            M = R.T if TRANS else R
            new.append(ap._word(words[k], ap.encode_mat([list(map(float, r)) for r in M], refs[k])))
        row = ap.put_words(tmpl, new)
        place = [W[k][3, :3] + OFFS[k] @ W[k][:3, :3] for k in range(19)]
        r0 = place[0]
        mv = {b: tuple(2.0 * (place[b] - r0)) for b in animfk.decode_frame(tmpl)[2]}
        row = ap._set_moves(row, mv)
        row = set_root_engine(row, *[int(round(v)) for v in r0])
        rows.append(row)
    return rows


def continuity(rows, stock=None):
    """equivalent-triplet DP (blend2rom.py continuity). stock: optional template rows -
    where frame f's matrix decodes exactly to stock row f's matrix, stock's raw triplets
    are pinned for that bone (byte-exact round trip)."""
    def cands(M, ref):
        o = []
        for br in ap._branches(M) + ap._lock_branches(M, ref):
            c = tuple(int(round(ap.dec_to_raw(d))) % 1024 for d in br)
            if ap._mat_deg_err(animfk.rotm(c), M) < 0.6 and c not in o:
                o.append(c)
        return o or [tuple(ref)]
    cd = lambda a, b: abs(((a - b + 512) % 1024) - 512)  # noqa: E731
    step = lambda a, b: (int(max(cd(a[0], b[0]), cd(a[2], b[2])) > 341) * 10000 + max(cd(a[0], b[0]), cd(a[1], b[1]), cd(a[2], b[2]) * 0.6), cd(a[0], b[0]) + cd(a[1], b[1]) + cd(a[2], b[2]))  # noqa: E731
    angs = [animfk.decode_frame(r)[0] for r in rows]
    sangs = [animfk.decode_frame(r)[0] for r in stock] if stock else None
    N = len(rows)
    best = [list(a) for a in angs]
    for bi in range(19):
        Cn = [[angs[0][bi]]] + [cands(animfk.rotm(angs[f][bi]), angs[f][bi]) for f in range(1, N)]
        if sangs:
            for f in range(min(N, len(sangs))):
                if ap._mat_deg_err(animfk.rotm(sangs[f][bi]),
                                   animfk.rotm(angs[f][bi])) < 0.05:
                    Cn[f] = [tuple(sangs[f][bi])]
        cost = [[(0, 0)] * len(c) for c in Cn]
        back = [[0] * len(c) for c in Cn]
        for f in range(1, N):
            for j, c in enumerate(Cn[f]):
                m = min((max(cost[f - 1][k][0], step(Cn[f - 1][k], c)[0]), cost[f - 1][k][1] + step(Cn[f - 1][k], c)[1], k)
                        for k in range(len(Cn[f - 1])))
                cost[f][j], back[f][j] = (m[0], m[1]), m[2]
        j = min(range(len(Cn[-1])), key=lambda q: cost[-1][q])
        for f in range(N - 1, 0, -1):
            best[f][bi] = Cn[f][j]
            j = back[f][j]
    o = [rows[0]]
    for f in range(1, N):
        w = ap.frame_words(rows[f])
        o.append(ap.put_words(rows[f], [ap._word(w[i], best[f][i]) for i in range(19)]))
    return o


def pose_err(a, b):
    """max bone rotation difference (deg) and max root/move diff between two rows."""
    A, B = animfk.decode_frame(a), animfk.decode_frame(b)
    r = max(ap._mat_deg_err(animfk.rotm(x), animfk.rotm(y)) for x, y in zip(A[0], B[0]))
    pr = max(abs(u - v) for u, v in zip(A[1], B[1]))
    pm = max((abs(u - v) for k in A[2] for u, v in zip(A[2][k], B[2].get(k, A[2][k]))), default=0)
    return r, pr, pm


def bake_root(rows, delta):
    """add a whole-unit game-space translation to every row's root (Move fields unchanged -
    place and root both shift by delta). delta: (dx, dy, dz) float, applied rounded."""
    d = [int(round(v)) for v in delta]
    if not any(d):
        return rows
    out = []
    for r in rows:
        root = animfk.decode_frame(r)[1]
        out.append(set_root_engine(r, root[0] + d[0], root[1] + d[1], root[2] + d[2]))
    return out
