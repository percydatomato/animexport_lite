"""15l: paint one game's body textures onto another game's body meshes.

The body chains (akiport.bodies) give, for a build group, 20 No Mercy part
meshes and 20 (Ci8Palette, Ci8Texture) pairs, and for a Revenge wrestler 17
part meshes and 17 (Ci4Palette, Ci4Texture) pairs. Both games place their
part meshes in the same rest-pose body coordinates (the part boxes agree to
a few units), so a No Mercy texel can be painted from the Revenge texture
by finding the nearest point of the matching Revenge mesh and sampling the
Revenge UV there.

paint_part returns the index bytes and the palette words of a new Ci8 tile
that has the No Mercy mesh's own UV layout but the Revenge part's colours.
"""

import math

from .model import Model
from .textures import parse_ci4, parse_ci8


def pal_words(proj, fid, n):
    """A Ci4 (16) / Ci8 (256) palette file -> list of u16 RGBA5551 words."""
    data = proj.read_file(fid)
    return [int.from_bytes(data[i * 2:i * 2 + 2], "big") for i in range(n)]


def tile_indices(proj, pal_fid, tex_fid):
    """(palette words, [per-texel palette index], w, h) for a file pair."""
    from .textures import color5551  # noqa: F401  (documented use)
    e = proj.ftdb.get(tex_fid)
    if e is None or not tex_fid:
        return None
    if (e.file_type or "") == "Ci4Texture":
        pw = pal_words(proj, pal_fid, 16)
        w, h, px, _ = parse_ci4(proj.read_file(tex_fid))
    else:
        pw = pal_words(proj, pal_fid, 256)
        w, h, px, _ = parse_ci8(proj.read_file(tex_fid))
    return pw, list(px), w, h


def _tri(model, uv, face):
    """(verts, uvs, bbox) for one face, in model space."""
    pos = model.positions
    vs = [pos[i] for i in face]
    us = [uv[i] for i in face]
    lo = [min(v[k] for v in vs) for k in range(3)]
    hi = [max(v[k] for v in vs) for k in range(3)]
    return vs, us, lo, hi


def tri_sampler(model, w, h, margin=2.0):
    """Triangles of a mesh with their UVs, for nearest-surface sampling."""
    uv = model.uv_texels(w, h)
    out = []
    for f in model.faces:
        vs, us, lo, hi = _tri(model, uv, f)
        out.append((vs, us, [lo[k] - margin for k in range(3)],
                    [hi[k] + margin for k in range(3)]))
    return out


def _closest(vs, x, y, z):
    """Squared distance from (x,y,z) to triangle `vs`, with the barycentric
    weights of the closest point (clamped to the triangle)."""
    ax, ay, az = vs[0]
    bx, by, bz = vs[1]
    cx, cy, cz = vs[2]
    ab = (bx - ax, by - ay, bz - az)
    ac = (cx - ax, cy - ay, cz - az)
    ap = (x - ax, y - ay, z - az)
    d1 = ab[0] * ap[0] + ab[1] * ap[1] + ab[2] * ap[2]
    d2 = ac[0] * ap[0] + ac[1] * ap[1] + ac[2] * ap[2]
    if d1 <= 0 and d2 <= 0:
        w1, w2 = 0.0, 0.0
    else:
        bp = (x - bx, y - by, z - bz)
        d3 = ab[0] * bp[0] + ab[1] * bp[1] + ab[2] * bp[2]
        d4 = ac[0] * bp[0] + ac[1] * bp[1] + ac[2] * bp[2]
        if d3 >= 0 and d4 <= d3:
            w1, w2 = 1.0, 0.0
        else:
            cp = (x - cx, y - cy, z - cz)
            d5 = ab[0] * cp[0] + ab[1] * cp[1] + ab[2] * cp[2]
            d6 = ac[0] * cp[0] + ac[1] * cp[1] + ac[2] * cp[2]
            if d6 >= 0 and d5 <= d6:
                w1, w2 = 0.0, 1.0
            else:
                vc = d1 * d4 - d3 * d2
                vb = d5 * d2 - d1 * d6
                va = d3 * d6 - d5 * d4
                den = va + vb + vc
                if den == 0:
                    w1, w2 = 1 / 3, 1 / 3
                else:
                    w1, w2 = vb / den, vc / den
    px = ax + ab[0] * w1 + ac[0] * w2
    py = ay + ab[1] * w1 + ac[1] * w2
    pz = az + ab[2] * w1 + ac[2] * w2
    return ((px - x) ** 2 + (py - y) ** 2 + (pz - z) ** 2, w1, w2)


def sample_nearest(tris, x, y, z):
    """(u, v, squared distance) of the closest point of the mesh to
    (x,y,z), with the mesh's UV interpolated there."""
    best = None
    for vs, us, lo, hi in tris:
        if x < lo[0] or x > hi[0] or y < lo[1] or y > hi[1] \
                or z < lo[2] or z > hi[2]:
            continue
        d2, w1, w2 = _closest(vs, x, y, z)
        if best is None or d2 < best[2]:
            u = (us[0][0] * (1 - w1 - w2) + us[1][0] * w1 + us[2][0] * w2)
            v = (us[0][1] * (1 - w1 - w2) + us[1][1] * w1 + us[2][1] * w2)
            best = (u, v, d2)
    return best


# ---------------------------------------------------------------------------
# 18b4 proportional limb mapping (--prop-map, default off).
#
# Nearest-3D sampling between two differently-built bodies stretches the
# design (NM Rey is bulkier, so a slim Revenge diamond becomes 2x wide).
# For tube parts (limbs) both meshes are re-parameterised into (t, a):
# t = normalised height along the part's own long axis, a = angle around
# that axis measured from the part front (+Z outward = 0). Sampling the
# Revenge surface at the SAME (t, a) keeps every feature at its relative
# height and angular width regardless of limb girth. Torso/pelvis parts
# use (x/width, y/height) normalised per front/back half instead.
# ---------------------------------------------------------------------------

def axis_fit(positions):
    """(k, lo, hi, centre): the part's long axis (bbox) and its centre."""
    mins = [min(p[i] for p in positions) for i in range(3)]
    maxs = [max(p[i] for p in positions) for i in range(3)]
    k = max(range(3), key=lambda i: maxs[i] - mins[i])
    return (k, mins[k], maxs[k],
            [(mins[i] + maxs[i]) / 2.0 for i in range(3)])


def to_ta(p, fit):
    """(t, angle) of point p in the frame's parameter space: t 0..1 along
    the long axis, angle = atan2 around it measured from the front (+Z)."""
    k, lo, hi, c = fit
    t = (p[k] - lo) / (hi - lo) if hi > lo else 0.5
    if k == 1:
        a = math.atan2(p[0] - c[0], p[2] - c[2])
    elif k == 2:
        a = math.atan2(p[0] - c[0], p[1] - c[1])
    else:
        a = math.atan2(p[1] - c[1], p[2] - c[2])
    return t, a


def sample_ta(tris, ta_q, fit_s, x, y, z, max_d=0.55, want=None, pix=None,
              pw=0, ph=0):
    """(u, v, dta) of the surface point whose (t, angle) in frame fit_s is
    closest to ta_q (the query point's own (t, angle) in ITS frame);
    x, y, z are the query already mapped into the surface's space.
    want/pix/pw/ph: skip candidate texels whose rasterised side class
    (cell_sides of the SOURCE tile) contradicts the wanted side - a face's
    boundary texels can snap into the neighbouring opposite-side patch."""
    t0, a0 = ta_q
    best = None
    for vs, us, lo, hi in tris:
        d2, w1, w2 = _closest(vs, x, y, z)
        px = vs[0][0] + (vs[1][0] - vs[0][0]) * w1 \
            + (vs[2][0] - vs[0][0]) * w2
        py = vs[0][1] + (vs[1][1] - vs[0][1]) * w1 \
            + (vs[2][1] - vs[0][1]) * w2
        pz = vs[0][2] + (vs[1][2] - vs[0][2]) * w1 \
            + (vs[2][2] - vs[0][2]) * w2
        t1, a1 = to_ta((px, py, pz), fit_s)
        da = abs(a0 - a1)
        if da > math.pi:
            da = 2 * math.pi - da
        d = (t0 - t1) ** 2 + (da / math.pi) ** 2
        if best is not None and d >= best[2]:
            continue
        u = (us[0][0] * (1 - w1 - w2) + us[1][0] * w1 + us[2][0] * w2)
        v = (us[0][1] * (1 - w1 - w2) + us[1][1] * w1 + us[2][1] * w2)
        if want and pix is not None:
            s = pix.get(int(v) % ph * pw + int(u) % pw)
            if s is not None and s != want:
                continue
        best = (u, v, d)
    if best is not None and best[2] > max_d * max_d:
        return None
    return best


def planar_frame(positions, faces, sides, half):
    """(x0, dx, y0, dy) of the half's bbox, or None when it has no faces."""
    pts = [positions[v] for fi, f in enumerate(faces) if sides[fi] == half
           for v in f]
    if not pts:
        return None
    x0 = min(p[0] for p in pts)
    x1 = max(p[0] for p in pts)
    y0 = min(p[1] for p in pts)
    y1 = max(p[1] for p in pts)
    return (x0, x1 - x0, y0, y1 - y0)


def sample_planar(tris, uv_q, fit, x, y, z, max_d=0.12, want=None,
                  pix=None, pw=0, ph=0):
    """Nearest mesh point in normalised (x/width, y/height) of the given
    half frame; (u, v, d) or None when it falls outside the half. uv_q is
    the query's own normalised (x, y) in the matching NM half frame."""
    x0, dx, y0, dy = fit
    u0, v0 = uv_q
    if dx <= 0 or dy <= 0:
        return None
    best = None
    for vs, us, lo, hi in tris:
        d2, w1, w2 = _closest(vs, x, y, z)
        px = vs[0][0] + (vs[1][0] - vs[0][0]) * w1 \
            + (vs[2][0] - vs[0][0]) * w2
        py = vs[0][1] + (vs[1][1] - vs[0][1]) * w1 \
            + (vs[2][1] - vs[0][1]) * w2
        d = ((px - x0) / dx - u0) ** 2 + ((py - y0) / dy - v0) ** 2
        if best is not None and d >= best[2]:
            continue
        u = (us[0][0] * (1 - w1 - w2) + us[1][0] * w1 + us[2][0] * w2)
        v = (us[0][1] * (1 - w1 - w2) + us[1][1] * w1 + us[2][1] * w2)
        if want and pix is not None:
            s = pix.get(int(v) % ph * pw + int(u) % pw)
            if s is not None and s != want:
                continue
        best = (u, v, d)
    if best is not None and best[2] > max_d * max_d:
        return None
    return best


def seam_mask(model, w, h, px, words, T=55.0, T2=30.0, DRUN=60.0):
    """16c: find the source texture's own UV-seam blends and give each a
    replacement. A seam blend is a run of 1-2 similar texels whose flanking
    texels are similar to EACH OTHER (>T2) but differ from the run by >T on
    both sides, AND at least one run texel lies on a UV edge of the source
    part mesh (all triangle edges, rasterized in UV space mod w,h: the
    island-boundary blends the artists painted along the seams, e.g. the
    pale 2-row line at 077A r31/32 c46-48 that produced the c1/c2 chest
    strip). Returns {masked texel: nearest unmasked texel} (4-connected BFS
    over the wrapped texture): paint_part swaps a masked sample for its
    replacement, i.e. the line is never sampled and the surface colour from
    either side is used instead."""
    from collections import deque
    from .textures import color5551
    col = [color5551(words[i % len(words)])[:3] for i in px]

    def dist(a, b):
        return ((a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2
                + (a[2] - b[2]) ** 2) ** 0.5

    def runs(idx, n):
        """runs of 1-2 similar texels with similar flanks, as cell-id lists"""
        out, i = [], 0
        while i < n:
            j = i
            while (j + 1 < n and dist(col[idx[j]], col[idx[j + 1]]) <= DRUN
                   and j + 1 - i < 2):
                j += 1
            if i > 0 and j + 1 < n:
                l, r = col[idx[i - 1]], col[idx[j + 1]]
                if (all(dist(col[idx[k]], l) > T and dist(col[idx[k]], r) > T
                        for k in range(i, j + 1)) and dist(l, r) <= T2):
                    out.append(idx[i:j + 1])
            i = j + 1
        return out

    hit_runs = []
    for r in range(h):
        hit_runs += runs([r * w + c for c in range(w)], w)
    for c in range(w):
        hit_runs += runs([r * w + c for r in range(h)], h)
    if not hit_runs:
        return {}
    uv = model.uv_texels(w, h)
    edge = set()
    for f in model.faces:
        for a, b in ((f[0], f[1]), (f[1], f[2]), (f[2], f[0])):
            (u0, v0), (u1, v1) = uv[a], uv[b]
            steps = max(1, int(((u1 - u0) ** 2 + (v1 - v0) ** 2) ** 0.5 * 4))
            for k in range(steps + 1):
                t = k / steps
                edge.add(int(v0 + (v1 - v0) * t) % h * w
                         + int(u0 + (u1 - u0) * t) % w)
    mask = {i for run in hit_runs if any(i in edge for i in run)
            for i in run}
    if not mask:
        return {}

    # nearest unmasked texel, 4-connected BFS over the wrapped texture
    repl, q = {}, deque()
    for i in range(w * h):
        if i not in mask:
            repl.setdefault(i, i)
            q.append(i)
    while q:
        i = q.popleft()
        r, c = divmod(i, w)
        src = repl[i]
        for nr, nc in ((r - 1, c), (r + 1, c),
                       (r, (c - 1) % w), (r, (c + 1) % w)):
            if not 0 <= nr < h:
                continue
            j = nr * w + nc
            if j in mask and j not in repl:
                repl[j] = src
                q.append(j)
    return {i: repl[i] for i in mask if i in repl}


def pad_tile(out, w, h, max_rings=None):
    """15z: dilate the painted (island) colours outward into every unpainted
    texel - the texels outside the mesh's UV islands, and island texels the
    nearest-surface sample missed. The N64 filters tiles bilinearly, so an
    island edge blends with the texel just outside it: if that texel holds a
    colour from elsewhere in the tile (the old modal-colour fill), the wrong
    colour bleeds along the whole edge - the c1/c2 chest-midline line and
    armpit wedges. Multi-source BFS from every painted texel, 4-connected
    (bilinear's neighbours), ring by ring; each new texel copies its painted
    neighbour's colour, so an edge always blends with edge-matching colour.
    Iterate until filled; `max_rings` (None = no cap) stops the dilation
    early and the still-None texels then take the modal colour.
    Returns (filled_count, rings_used)."""
    from collections import deque
    q = deque(i for i, v in enumerate(out) if v is not None)
    seen = set(q)
    rings = 0
    filled = 0
    level = len(q)
    while q:
        if max_rings is not None and rings >= max_rings:
            break
        i = q.popleft()
        r, c = divmod(i, w)
        for j in ((i - w if r else -1), (i + w if r + 1 < h else -1),
                  (i - 1 if c else -1), (i + 1 if c + 1 < w else -1)):
            if j >= 0 and j not in seen:
                seen.add(j)
                out[j] = out[i]
                filled += 1
                q.append(j)
        level -= 1
        if level == 0:
            rings += 1
            level = len(q)
    return filled, rings


def majority_px(rv_px, rv_w, rv_h, u, v, offs=(-0.44, 0.0, 0.44)):
    """18b4 sharp mode: supersample the 3x3 texel neighbourhood of the
    mapped UV point and return the cell holding the MOST FREQUENT texel
    index (ties keep the centre cell). Nearest-of-9 in texture space: a
    thin 1-2 texel mark survives if any sub-sample hits it, instead of
    the single centre point flickering over/off it."""
    cells, votes = [], {}
    centre = None
    for du in offs:
        for dv in offs:
            cell = int(v + dv) % rv_h * rv_w + int(u + du) % rv_w
            if du == 0.0 and dv == 0.0:
                centre = cell
            cells.append(cell)
            votes[rv_px[cell]] = votes.get(rv_px[cell], 0) + 1
    win = max(votes.values())
    if votes[rv_px[centre]] == win:
        return centre
    return next(c for c in cells if votes[rv_px[c]] == win)


def face_sides(model):
    """18b4: per-face outward side class 'F'/'B'/'E' (normal z-sign with a
    0.15 silhouette cutoff, normals re-oriented outward from the bbox
    centre - the t1.py proven classifier)."""
    pos = model.positions
    c = [sum(p[k] for p in pos) / len(pos) for k in range(3)]
    out = []
    for a, b, d in model.faces:
        va, vb, vc = pos[a], pos[b], pos[d]
        n = [(vb[1]-va[1])*(vc[2]-va[2]) - (vb[2]-va[2])*(vc[1]-va[1]),
             (vb[2]-va[2])*(vc[0]-va[0]) - (vb[0]-va[0])*(vc[2]-va[2]),
             (vb[0]-va[0])*(vc[1]-va[1]) - (vb[1]-va[1])*(vc[0]-va[0])]
        cen = [(va[k]+vb[k]+vc[k])/3 - c[k] for k in range(3)]
        if sum(n[k]*cen[k] for k in range(3)) < 0:
            n = [-v for v in n]
        ln = (n[0]*n[0] + n[1]*n[1] + n[2]*n[2]) ** 0.5
        if ln == 0 or abs(n[2]) < 0.15 * ln:
            out.append('E')
        else:
            out.append('F' if n[2] > 0 else 'B')
    return out


def cell_sides(model, w, h):
    """18b4: per-texel dominant side class ('F', 'B' or None) by voting the
    UV-rasterized face classes (wrapping UV like texel_points does)."""
    sides = face_sides(model)
    uv = model.uv_texels(w, h)
    votes = {}
    for fi, (a, b, c) in enumerate(model.faces):
        ax, ay = uv[a]; bx, by = uv[b]; cx, cy = uv[c]
        area = (bx-ax)*(cy-ay) - (cx-ax)*(by-ay)
        if area == 0:
            continue
        cls = sides[fi]
        for row in range(int(min(ay, by, cy)), int(max(ay, by, cy)) + 1):
            for col in range(int(min(ax, bx, cx)), int(max(ax, bx, cx)) + 1):
                w1 = ((bx-col-0.5)*(cy-row-0.5) - (cx-col-0.5)*(by-row-0.5))/area
                w2 = ((cx-col-0.5)*(ay-row-0.5) - (ax-col-0.5)*(cy-row-0.5))/area
                if w1 < 0 or w2 < 0 or w1 + w2 > 1:
                    continue
                ti = int(row) % h * w + int(col) % w
                v = votes.setdefault(ti, [0, 0])
                if cls == 'F':
                    v[0] += 1
                elif cls == 'B':
                    v[1] += 1
    out = {}
    for ti, (f, b) in votes.items():
        if f and f >= b:
            out[ti] = 'F'
        elif b and b > f:
            out[ti] = 'B'
    return out


def paint_part(nm_model, nm_w, nm_h, rv_model, rv_w, rv_h, rv_px, scale,
               max_dist=6.0, pad=False, pad_rings=None, seam_repl=None,
               below=None, px_offset=0, sharp=False, side_guard=False,
               prop=None):
    """New Ci8 index grid for the No Mercy mesh, coloured from the Revenge
    texture. Returns (indices, stats): indices are the source palette index
    of the Revenge texel each No Mercy texel takes.

    With pad= (15z) the sampled colours are dilated into every unpainted
    texel (pad_tile); only texels the dilation cannot reach (beyond
    pad_rings) fall back to the modal colour. Default pad=False keeps the
    pre-15z behaviour (modal fill) for the original apply() chain.

    seam_repl (16c, from seam_mask): a sampled source texel that is a UV
    seam blend is replaced by its nearest unmasked texel before its index
    is taken.

    17b2 fixes (all default off, byte-identical to the 15z/16c/17b
    behaviour):
      below (17b2, the inner-thigh fix): {"tris", "px", "w",
      "h", "seam", "ycut"} - for No Mercy texel points below model-space
      ycut (the source part does not reach there, e.g. the NM pelvis
      halves hang lower into the inner thigh than the Revenge Pelvis
      mesh), sample THAT mesh (the mapped Revenge part) FIRST; indices
      come back at px_offset above the primary palette's length so the
      caller can carry both source palettes in one combined word list.
      px_offset: primary indices stay in place (0.. its palette length);
      the below indices share one combined word list at px_offset.

    18b4 fix flags (both default off, byte-identical without):
      sharp: majority_px 3x3 vote instead of the single nearest texel.
      side_guard: never sample an RV source triangle on the opposite side
      (front/back by outward normal) of the NM texel's own side. The NM
      boot's back texels sit INSIDE the thin Revenge boot volume, where
      3D-nearest lands on the front instep lace grid (the blue U2 bleed);
      with the guard those cells miss and the pad dilation fills them with
      the plain boot colour."""
    tris = tri_sampler(rv_model, rv_w, rv_h)
    if (side_guard or prop is not None):
        ncls = cell_sides(nm_model, nm_w, nm_h)
        rcls = face_sides(rv_model)
        tris_f = [t for t, c in zip(tris, rcls) if c != 'B']
        tris_b = [t for t, c in zip(tris, rcls) if c != 'F']
        if prop is not None:
            tris_pF = [t for t, c in zip(tris, rcls) if c == 'F']
            tris_pB = [t for t, c in zip(tris, rcls) if c == 'B']
        rvpix = cell_sides(rv_model, rv_w, rv_h) if prop is not None \
            else None
    else:
        ncls = {}
        tris_f = tris_b = tris_pF = tris_pB = tris
    out = [None] * (nm_w * nm_h)
    dist = [None] * (nm_w * nm_h)
    hit = miss = seam_swapped = below_hit = side_rejected = prop_hit = 0
    below_px = set()
    for ti, x, y, z in nm_model.texel_points(nm_w, nm_h):
        q = None
        if below is not None and y * scale < below["ycut"]:
            q = sample_nearest(below["tris"], x * scale, y * scale, z * scale)
            if q is not None and q[2] > max_dist * max_dist:
                q = None
        if q is not None:
            below_px.add(ti)
            u, v, d2 = q
            bw = below["w"]
            col = majority_px(below["px"], bw, below["h"], u, v) \
                if sharp else int(v) % below["h"] * bw + int(u) % bw
            if below["seam"] and col in below["seam"]:
                col = below["seam"][col]
            col = below["px"][col] + px_offset
            below_hit += 1
        else:
            side = ncls.get(ti) if ncls else None
            q = None
            if prop is not None and side in ('F', 'B'):
                psel = (tris_pB if side == 'B' else tris_pF)
                if prop["mode"] == "cyl":
                    ta = to_ta((x, y, z), prop["fit_q"])
                    q = sample_ta(psel, ta, prop["fit_s"],
                                  x * scale, y * scale, z * scale,
                                  max_d=prop.get("max_d", 0.55),
                                  want=side, pix=rvpix, pw=rv_w, ph=rv_h)
                else:
                    nq = prop["nq"].get(side)
                    ns = prop["ns"].get(side)
                    if nq and ns and nq[1] and nq[3]:
                        uv = ((x - nq[0]) / nq[1], (y - nq[2]) / nq[3])
                        q = sample_planar(psel, uv,
                                          (ns[0], ns[1], ns[2], ns[3]),
                                          x * scale, y * scale, z * scale,
                                          max_d=prop.get("max_d", 0.12),
                                          want=side, pix=rvpix,
                                          pw=rv_w, ph=rv_h)
                if q is not None:
                    prop_hit += 1
            if q is None:
                sel = tris_b if side == 'B' else tris_f if side == 'F' else tris
                q = sample_nearest(sel, x * scale, y * scale, z * scale)
                if q is None or q[2] > max_dist * max_dist:
                    if sel is not tris:
                        q0 = sample_nearest(tris, x * scale, y * scale,
                                            z * scale)
                        if q0 is not None and q0[2] <= max_dist * max_dist:
                            side_rejected += 1
                    miss += 1
                    continue
            u, v, d2 = q
            col = majority_px(rv_px, rv_w, rv_h, u, v) \
                if sharp else int(v) % rv_h * rv_w + int(u) % rv_w
            if seam_repl and col in seam_repl:
                col = seam_repl[col]
                seam_swapped += 1
            col = rv_px[col]
        if out[ti] is None or d2 < dist[ti]:
            out[ti] = col
            dist[ti] = d2
            hit += 1
    filled = [i for i in out if i is not None]
    base = max(set(filled), key=filled.count) if filled else 0
    if pad:
        n_pad, rings = pad_tile(out, nm_w, nm_h, max_rings=pad_rings)
    else:
        n_pad, rings = 0, 0
    for i, v in enumerate(out):
        if v is None:
            out[i] = base
    return out, {"hit": hit, "miss": miss, "base": base,
                 "pad": n_pad, "pad_rings": rings,
                 "seam_swapped": seam_swapped, "below": below_hit,
                 "below_px": below_px,
                 "side_rejected": side_rejected, "prop_hit": prop_hit}


def wrap_band(out, w, h, words, dist):
    """17b2 knee-pad fix (Upper Leg tiles): carry the colour band (the knee
    pads the Revenge texture paints) all the way around the limb. The band
    colour is the modal colour of the last three covered rows (the pad
    colour of THIS costume); a band row is one whose covered texels are at
    least 1/4 within 50.0 of it, and the band must be one run reaching the
    tile's lowest covered row, shorter than 3/5 of the covered rows. EVERY
    covered texel of a band row is repainted with that one band colour -
    texels nearest-surface sampling took from elsewhere (e.g. boot tops)
    must not break the pad: the captured pads are flat colours. Returns
    stats incl. band_color (in the caller's words list, to extend the cap
    to the matching Lower Leg tile, see cap_band). Off by default (revbody
    --fix-knee-band); without it Sting's 15z/16c/17b tiles are
    byte-identical."""
    def near(i, bc_i):
        return dist(words[out[i]], words[bc_i]) <= 50.0

    covered = [r for r in range(h)
               if any(out[r * w + c] is not None for c in range(w))]
    if not covered:
        return {"band_rows": 0, "band_cells": 0, "band_color": None}
    bot = covered[-1]
    cnt = {}
    for r in range(max(covered[0], bot - 2), bot + 1):
        for c in range(w):
            i = r * w + c
            if out[i] is not None:
                cnt[out[i]] = cnt.get(out[i], 0) + 1
    bc_i = max(cnt.items(), key=lambda kv: kv[1])[0]
    band_rows = []
    for r in range(covered[0], bot + 1):
        nc = sum(1 for c in range(w) if out[r * w + c] is not None)
        if not nc:
            continue
        nb = sum(1 for c in range(w)
                 if out[r * w + c] is not None and near(r * w + c, bc_i))
        if nb * 4 < nc:
            continue
        band_rows.append(r)
    if not band_rows or band_rows[-1] != bot or \
            len(band_rows) * 5 > len(covered) * 3:
        return {"band_rows": 0, "band_cells": 0, "band_color": None}
    run = []
    for r in reversed(band_rows):    # one run ending at the lowest row
        if r != bot - len(run):
            break
        run.append(r)
    cells = 0
    for r in run:
        for c in range(w):
            i = r * w + c
            if out[i] is not None:
                out[i] = bc_i
                cells += 1
    return {"band_rows": len(run), "band_cells": cells,
            "band_color": words[bc_i]}


def cap_band(out, w, h, words, dist, band_color):
    """17b2 knee-pad fix (Lower Leg tiles): the tile top is the back of the
    knee - nearest-surface sampling took the source texture's BOOT-TOP
    texels there, so the wrapped knee band broke black behind the knee.
    The run of rows from the tile top whose covered texels are at least
    1/4 boot-dark (max rgb < 96) and not already near the pad colour
    (band_color, a member of words) gets ALL its covered texels repainted
    with the pad colour. Refused (leaves the tile alone) when that run
    reaches the lowest covered row or continues past two rows: knee-high
    boots whose top really is the tile top stay untouched. Off by default
    (--fix-knee-band, via wrap_band's band colour)."""
    if band_color is None:
        return {"cap_rows": 0, "cap_cells": 0}
    bc_i = next(k for k, v in enumerate(words) if v == band_color)

    def darkish(r):
        nc = nb = 0
        for c in range(w):
            i = r * w + c
            if out[i] is None:
                continue
            nc += 1
            v = words[out[i]]
            if max(v) < 96.0 and dist(v, band_color) > 50.0:
                nb += 1
        return nc and nb * 4 >= nc

    covered = [r for r in range(h)
               if any(out[r * w + c] is not None for c in range(w))]
    if not covered:
        return {"cap_rows": 0, "cap_cells": 0}
    bot = covered[-1]
    run = []
    for r in covered:
        if not darkish(r):
            break
        run.append(r)
    nxt = [r for r in covered if r > run[-1]][:2] if run else []
    if not run or run[-1] >= bot or len(nxt) < 2 or any(darkish(r)
                                                        for r in nxt):
        return {"cap_rows": 0, "cap_cells": 0}
    cells = 0
    for r in run:
        for c in range(w):
            i = r * w + c
            if out[i] is not None:
                out[i] = bc_i
                cells += 1
    return {"cap_rows": len(run), "cap_cells": cells}


def overlay_mask(proj, tex_fid, w, h):
    """17b3c: the cover mask of an NM attire overlay texture (Ci4): the game
    blits every texel whose index is not in {0, 15} 1:1 row-major over the
    body tile (Short Tights over the pelvis halves, live-proven 2048/2048,
    17b3a) - those body texels are never displayed. Returns [bool] * (w*h)
    in the texture's own flat order (== the tile file's flat order for the
    64x32 pelvis tiles). Raises if the file is not a w x h Ci4."""
    from .textures import parse_ci4
    ow, oh, px, _ = parse_ci4(proj.read_file(tex_fid))
    if (ow, oh) != (w, h) or len(px) != w * h:
        raise LookupError(f"overlay {tex_fid:04X} is {ow}x{oh}, not a "
                          f"{w}x{h} mask for this tile")
    return [v not in (0, 15) for v in px]


def skin_outside(out, w, h, nm_model, mask, below, scale, px_offset,
                 max_dist=6.0, legmap=None):
    """17b3c pelvis fix: EVERY texel OUTSIDE an attire overlay mask (the
    Short Tights cover, overlay_mask) is repainted with thigh skin: the
    same below-mesh sampling as 17b2's --fix-inner-thigh (sample_nearest on
    that side's Revenge Leg, seam-masked, indices at px_offset into the
    caller's combined word list) - painted Revenge trunk remnants
    (boot-black patches, the gold/white trunks, the orange edge line) all
    go, not just the dark ones. Texels where the Leg mesh does not reach
    (max_dist, the waist end) fall back to the nearest sampled texel of the
    same tile (4-connected BFS, horizontally wrapped, like pad_tile).
    Texels INSIDE the mask are never displayed, so they all get ONE flat
    index (the modal outside colour: matches the neighbouring skin for the
    LZ coder and the tile compresses far smaller - the repaint must fit the
    existing tile block, which has ~24 B of room). Assumes every cell of
    `out` holds a combined-word-list index (paint_part pad=True filled it).
    Returns stats."""
    from collections import Counter, deque
    n = w * h
    seeds = set()
    leg_hits = 0
    outside = [i for i in range(n) if not mask[i]]
    for i in outside:
        out[i] = None                    # texel_points only visits cells
        # of the mesh UV island: clear EVERY outside texel first so the
        # pad-dilated trunk paint cannot survive unvisited cells
    for ti, x, y, z in nm_model.texel_points(w, h):
        if mask[ti]:
            continue
        if legmap is not None and y * scale < below["ycut"]:
            # 18b5 r6: below the crotch the colour is what the NM Upper Leg
            # tile shows at this 3D point (leg-frame (t, angle) -> the leg's
            # effective DC map -> its RV tile pixel): the design continues
            # across the join exactly once (the RV-mesh sampling drew a
            # second, mirrored copy of the leg pattern).
            col = legmap(x, y, z)
            if col is not None:
                out[ti] = below["px"][col] + px_offset
                seeds.add(ti)
                leg_hits += 1
                continue
        q = sample_nearest(below["tris"], x * scale, y * scale, z * scale)
        if q is not None and q[2] <= max_dist * max_dist:
            u, v, _d2 = q
            bw = below["w"]
            col = int(v) % below["h"] * bw + int(u) % bw
            if below["seam"] and col in below["seam"]:
                col = below["seam"][col]
            out[ti] = below["px"][col] + px_offset
            seeds.add(ti)
    failed = [i for i in outside if out[i] is None]
    if failed and seeds:                 # nearest sampled texel: multi-
        src = {i: i for i in seeds}      # source BFS (propagates through
        q = deque(sorted(seeds))         # any texel, records its seed)
        while q:
            i = q.popleft()
            r, c = divmod(i, w)
            for j in ((i - w if r else -1), (i + w if r + 1 < h else -1),
                      (i - 1 if c else -1), (i + 1 if c + 1 < w else -1)):
                if j >= 0 and j not in src:
                    src[j] = src[i]
                    q.append(j)
        for i in failed:
            if i in src:
                out[i] = out[src[i]]
    if any(v is None for v in out):          # a tile with no seed at all
        base = (Counter(v for v in out if v is not None).most_common(1)
                [0][0] if seeds else 0)
        for i, v in enumerate(out):
            if v is None:
                out[i] = base
    outside = [out[i] for i in range(n) if not mask[i]]
    flat = Counter(outside).most_common(1)[0][0]
    cells = 0
    for i in range(n):
        if mask[i]:
            cells += out[i] != flat
            out[i] = flat
    return {"skin_cells": len(outside), "sampled": len(seeds),
            "fallback": len(failed), "flat_cells": cells, "flat_idx": flat,
            "leg_frame": leg_hits}


def build_ci8(palette_words, indices, header):
    """A Ci8Texture file (8-byte header + one index per texel)."""
    px = bytes(indices)
    return header + px


def build_ci4(indices, width, height):
    """The 4bpp texel data of a Ci4Texture: two indices per byte, rows of
    width/2 bytes (the Ci4 file header is built by the caller)."""
    if width % 2 or len(indices) != width * height:
        raise ValueError(f"cannot pack {len(indices)} indices as "
                         f"{width}x{height} Ci4")
    px = bytearray()
    for i in range(0, len(indices), 2):
        px.append((indices[i] << 4) | indices[i + 1])
    return bytes(px)


def build_ci8_palette(words, n=256, ramp=16, blocks=8):
    """A Ci8Palette file: n big-endian RGBA5551 words.

    Stock body palettes are 8 blocks of 16 colours (entries 0-127, one per
    skin colour; 128-255 zero) and the game adds 16 x SkinColor to the
    tile's 0-15 indices. A tile of <= 16 colours is therefore written into
    EVERY block, so it draws whatever the record's SkinColor is (v13 had
    the colours in block 0 only: a non-zero SkinColor read alpha-0 entries
    and the body was invisible in game)."""
    if len(words) <= ramp:
        pad = list(words) + [words[-1] if words else 0] * (ramp - len(words))
        words = pad * blocks
    out = bytearray()
    for i in range(n):
        w = words[i] if i < len(words) else 0
        out += w.to_bytes(2, "big")
    return bytes(out)


def remap_palette(indices, src_words, max_colors=256):
    """(new indices, new palette words) - the distinct source colours used
    by the tile, in first-use order."""
    order, index_of = [], {}
    new = []
    for i in indices:
        w = src_words[i % len(src_words)]
        k = index_of.get(w)
        if k is None:
            if len(order) < max_colors:
                k = len(order)
                order.append(w)
                index_of[w] = k
            else:
                k = 0
        new.append(k)
    return new, order
