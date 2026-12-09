"""Small software rasteriser for AkiModel head parts (renders, no ROM I/O).

Takes decoded parts (an akiport.model.Model plus its texture tile) and
draws them orthographically: a front view (looking down -Z) and a side
view (looking down -X). UVs are interpolated across each triangle and
sampled from the tile with the game's own wrapping, so what the emulator
shows and what this shows are the same thing.
"""

from .model import Model  # noqa: F401  (re-exported for callers)


def _wrap(v, size):
    v = v % size
    return int(v)


def render_parts(parts, view="front", scale=6, pad=2):
    """parts: [(model, tile, w, h)] with tile = [(r,g,b,a), ...] w*h long.
    Returns (PIL image, (min_x, min_y)) of the drawn area."""
    from PIL import Image
    pts2d, tris = [], []
    for model, tile, w, h in parts:
        uv = model.uv_texels(w, h)
        pos = model.positions
        for a, b, c in model.faces:
            tris.append((model, tile, w, h, a, b, c, pos, uv))
    for model, tile, w, h, a, b, c, pos, uv in tris:
        for i in (a, b, c):
            x, y, z = pos[i]
            sx, sy, d = ((x, -y, z) if view == "front" else
                         (z, -y, -x) if view == "side" else
                         (-x, -y, -z))
            pts2d.append((sx, sy, d))
    if not pts2d:
        return Image.new("RGBA", (8, 8), (0, 0, 0, 0)), (0, 0)
    lo_x = min(p[0] for p in pts2d)
    hi_x = max(p[0] for p in pts2d)
    lo_y = min(p[1] for p in pts2d)
    hi_y = max(p[1] for p in pts2d)
    W = int((hi_x - lo_x) * scale) + 2 * pad + 1
    H = int((hi_y - lo_y) * scale) + 2 * pad + 1
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    px, zbuf = img.load(), {}

    def project(x, y):
        return ((x - lo_x) * scale + pad, (hi_y - y) * scale + pad)

    idx = 0
    for model, tile, w, h, a, b, c, pos, uv in tris:
        p = []
        for i in (a, b, c):
            x, y, z = pos[i]
            sx, sy, d = ((x, -y, z) if view == "front" else
                         (z, -y, -x) if view == "side" else
                         (-x, -y, -z))
            p.append((sx, sy, d, uv[i][0], uv[i][1]))
        idx += 3
        area = ((p[1][0] - p[0][0]) * (p[2][1] - p[0][1])
                - (p[2][0] - p[0][0]) * (p[1][1] - p[0][1]))
        if area == 0:
            continue
        x0 = max(0, int((min(q[0] for q in p) - lo_x) * scale + pad))
        x1 = min(W - 1, int((max(q[0] for q in p) - lo_x) * scale + pad) + 1)
        y0 = max(0, int((hi_y - max(q[1] for q in p)) * scale + pad))
        y1 = min(H - 1, int((hi_y - min(q[1] for q in p)) * scale + pad) + 1)
        for py in range(y0, y1 + 1):
            for pxx in range(x0, x1 + 1):
                mx = (pxx - pad) / scale + lo_x
                sy = hi_y - (py - pad) / scale
                w1 = (((p[1][0] - mx) * (p[2][1] - sy)
                       - (p[2][0] - mx) * (p[1][1] - sy)) / area)
                w2 = (((p[2][0] - mx) * (p[0][1] - sy)
                       - (p[0][0] - mx) * (p[2][1] - sy)) / area)
                w3 = 1 - w1 - w2
                if w1 < 0 or w2 < 0 or w3 < 0:
                    continue
                d = w1 * p[0][2] + w2 * p[1][2] + w3 * p[2][2]
                u = w1 * p[0][3] + w2 * p[1][3] + w3 * p[2][3]
                v = w1 * p[0][4] + w2 * p[1][4] + w3 * p[2][4]
                col = tile[_wrap(v, h) * w + _wrap(u, w)]
                if col[3] < 128:
                    continue        # alpha-tested: it does not occlude
                key = py * W + pxx
                if key in zbuf and zbuf[key] >= d:
                    continue
                zbuf[key] = d
                px[pxx, py] = col[:3] + (255,)
    # the raster draws model +Y downward (row 0 = smallest model Y, the
    # feet); a vertical flip puts the head on top WITHOUT mirroring left-
    # right. A 180-degree rotation would also flip left-right (reviewer,
    # 15m: the scorpion / HOLLYWOOD came out on the wrong side).
    return img.transpose(Image.FLIP_TOP_BOTTOM), (lo_x, lo_y)


def pair(front, side, gap=8):
    """Side-by-side front + side render on black."""
    from PIL import Image
    h = max(front.height, side.height)
    out = Image.new("RGB", (front.width + side.width + gap, h), (0, 0, 0))
    for i, im in enumerate((front, side)):
        out.paste(im, (i * (front.width + gap), 0), im)
    return out
