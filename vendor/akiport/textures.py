"""AKI/N64 texture decoding -> PIL images.

Ported from VPW Studio (AkiTexture.cs, Ci4Texture.cs, Ci8Texture.cs,
N64Colors.cs), MIT licensed.

Formats:
  TEX ("AKI wrapper"): magic 'TEX\\0', BE u16 w@4 h@6, fmt byte@8 (4=CI4,
    8=CI8), color-width byte@9, BE u16 palette count@0x0A, palette u16s
    from 0x10 (RGBA 5551), then CI4/CI8 pixels.
  CI4/CI8 (headered): byte w-1, byte h-1, BE u16 numPalEntries, mirror
    flags, bit lengths, then pixels; palette in a separate file
    (CI4 palette = 16 x u16, CI8 palette = 256 x u16).
"""

from PIL import Image

_MAGIC = b"TEX\x00"


def color5551(v: int):
    a = 255 if (v & 1) else 0
    r = ((v >> 11) & 0x1F) * 0xFF // 0x1F
    g = ((v >> 6) & 0x1F) * 0xFF // 0x1F
    b = ((v >> 1) & 0x1F) * 0xFF // 0x1F
    return (r, g, b, a)


def _render(width, height, pixels, palette):
    """pixels: one palette index per pixel (bytearray len w*h)."""
    img = Image.new("RGBA", (width, height))
    lut = [color5551(c) for c in palette]
    img.putdata([lut[p] for p in pixels])
    return img


def parse_aki_texture(data: bytes):
    """Returns (PIL image, info dict) for a 'TEX' file, or None."""
    if data[:4] != _MAGIC:
        return None
    w = int.from_bytes(data[4:6], "big")
    h = int.from_bytes(data[6:8], "big")
    fmt = data[8]
    cw = data[9]
    ncol = int.from_bytes(data[0x0A:0x0C], "big")
    pal = [int.from_bytes(data[0x10 + i * 2:0x12 + i * 2], "big")
           for i in range(ncol)]
    off = 0x10 + ncol * cw
    if fmt == 0x08:
        px = data[off:off + w * h]
    elif fmt == 0x04:
        raw = data[off:off + (w * h) // 2]
        px = bytearray()
        for b in raw:
            px.append(b >> 4)
            px.append(b & 0x0F)
    else:
        return None
    info = {"kind": "TEX", "width": w, "height": h, "fmt": fmt,
            "palette_colors": ncol}
    return _render(w, h, px, pal), info


def parse_ci4(data: bytes):
    """Headered CI4 texture (no palette inside)."""
    w = data[0] + 1
    h = data[1] + 1
    npe = int.from_bytes(data[2:4], "big")
    off = 8
    raw = data[off:off + (w * h) // 2]
    px = bytearray()
    for b in raw:
        px.append(b >> 4)
        px.append(b & 0x0F)
    return w, h, px, {"kind": "CI4", "num_pal_entries": npe}


def parse_ci8(data: bytes):
    """Headered CI8 texture (no palette inside)."""
    w = data[0] + 1
    h = data[1] + 1
    npe = int.from_bytes(data[2:4], "big")
    px = data[8:8 + w * h]
    return w, h, px, {"kind": "CI8", "num_pal_entries": npe}


def render_indexed(w, h, px, palette_words):
    return _render(w, h, px, palette_words)


def palette_from_raw(data: bytes, bpp: int):
    """Raw CI4 (32B) / CI8 (512B) palette file -> list of u16."""
    n = 16 if bpp == 4 else 256
    return [int.from_bytes(data[i * 2:i * 2 + 2], "big") for i in range(n)]
