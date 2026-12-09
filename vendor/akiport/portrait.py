"""Portrait encode/replace (Phase 10 fallback).

Stock No Mercy portraits are 'TEX' AkiTextures: 16-byte header
(magic, u16 w, u16 h, u8 fmt, u8 color-width, u16 ncol, 4 pad),
then ncol * cw big-endian RGBA5551 palette words, then CI4-packed
(fmt 4) or CI8 (fmt 8) pixels. Stock portraits are 64x64 CI4, 16
colors, 2096 bytes.

V3 re-encodes its portraits in an unknown codec (DESIGN 'V3
portrait/menu encoding'), so the portable path is: take any image,
crop/resize to the target's portrait geometry, quantize to the
stock CI depth, and write it into the wrestler's own portrait slot.
"""

import struct

from .textures import parse_aki_texture

_MAGIC = b"TEX\x00"


def tex_info(data: bytes):
    """(w, h, fmt, cw, ncol, palette_words, pixel_bytes) or None."""
    if not data or data[:4] != _MAGIC or len(data) < 16:
        return None
    w, h = struct.unpack_from(">HH", data, 4)
    fmt, cw = data[8], data[9]
    ncol = struct.unpack_from(">H", data, 0x0A)[0]
    pal = [struct.unpack_from(">H", data, 0x10 + i * 2)[0]
           for i in range(ncol)]
    return w, h, fmt, cw, ncol, pal, data[0x10 + ncol * cw:]


def build_tex(w, h, fmt, ncol, palette, pixels) -> bytes:
    out = bytearray(16)
    out[0:4] = _MAGIC
    struct.pack_into(">HH", out, 4, w, h)
    out[8], out[9] = fmt, 2
    struct.pack_into(">H", out, 0x0A, ncol)
    for c in palette:
        out += struct.pack(">H", c)
    out += pixels
    return bytes(out)


def _cover_crop(img, w, h):
    from PIL import Image
    sw, sh = img.size
    scale = max(w / sw, h / sh)
    nw, nh = max(w, round(sw * scale)), max(h, round(sh * scale))
    img = img.resize((nw, nh), Image.LANCZOS)
    x, y = (nw - w) // 2, (nh - h) // 2
    return img.crop((x, y, x + w, y + h))


def image_to_tex(path, ref_tex: bytes, palette_mode: str = "adaptive"):
    """Encode an image file as a TEX with the reference's geometry,
    colour depth and palette layout. palette_mode: 'adaptive' builds
    a palette from the image; 'ref' reuses the reference palette."""
    from PIL import Image
    info = tex_info(ref_tex)
    if not info:
        raise ValueError("reference portrait is not a TEX file")
    w, h, fmt, cw, ncol, ref_pal, _ = tex_info(ref_tex)
    img = Image.open(path)
    img = img.convert("RGBA")
    img = _cover_crop(img, w, h)
    rgb = img.convert("RGB")
    bits = 8 if fmt == 8 else 4
    if palette_mode == "ref":
        palette = list(ref_pal)
        lut = {}
        px = bytearray()
        for r, g, b in rgb.getdata():
            key = (r, g, b)
            idx = lut.get(key)
            if idx is None:
                best, bi = 1 << 30, 0
                for i, c in enumerate(palette):
                    cr = ((c >> 11) & 0x1F) * 255 // 31
                    cg = ((c >> 6) & 0x1F) * 255 // 31
                    cb = ((c >> 1) & 0x1F) * 255 // 31
                    d = (r - cr) ** 2 + (g - cg) ** 2 + (b - cb) ** 2
                    if d < best:
                        best, bi = d, i
                lut[key] = bi
                idx = bi
            px.append(idx)
    else:
        q = rgb.quantize(colors=min(256, ncol), method=2)
        pal_rgb = q.getpalette()[:ncol * 3]
        while len(pal_rgb) < ncol * 3:
            pal_rgb += [0, 0, 0]
        palette = []
        for i in range(ncol):
            r, g, b = pal_rgb[i * 3:i * 3 + 3]
            c = ((r // 8) << 11) | ((g // 8) << 6) | ((b // 8) << 1) | 1
            palette.append(c)
        px = bytearray(q.getdata())
    if fmt == 8:
        pixels = bytes(px[:w * h])
    else:
        out = bytearray()
        for i in range(0, w * h, 2):
            out.append((px[i] << 4) | (px[i + 1] & 0x0F))
        pixels = bytes(out)
    return build_tex(w, h, fmt, ncol, palette, pixels)


def find_ref_tex(proj, base, vals):
    """A stock-TEX portrait to copy geometry/depth from: the slot's
    own content if it is TEX, else any TEX portrait, else a synthetic
    64x64 CI4 reference."""
    for v in list(vals) + list(range(0, 101)):
        fid = base + v
        if fid >= proj.filetable.count:
            continue
        d = proj.read_file(fid)
        if tex_info(d):
            return d
    return build_tex(64, 64, 4, 16, [0] * 16, bytes(2048))


def render_tex(data: bytes):
    r = parse_aki_texture(data)
    return r[0] if r else None
