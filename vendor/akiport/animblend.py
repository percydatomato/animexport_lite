"""Frame-level animation blending and holding (Phase 14e).

Frame layout (krayzie2k99's 'Animation Breakdown' sheet, read-only; the
field offsets are the ones already used by akiport/endpose.py): 0x62-byte
frames, 26 fields. Rotation fields are 4-byte words: two flag bits
(bit 30 = the word carries no translation) and three 10-bit world-space
angles; the six 3-byte '...Move' fields carry bone translations as
SIGN-MAGNITUDE bytes (bit 7 = sign, bits 0-6 = magnitude, so 0x81 = -1
and 0x80 = 0; F2 - two's complement was wrong: a blend 0x0B -> 0x81
passed through -127 and threw the attacker off-screen). The 4-byte
'OverallMove' at 0x04 is the packed root word (see animroot), not a
3-byte move field.

blend() appends K frames that interpolate from the source's last frame
toward a target pose (a pin cover's first frame), taking the shortest
path around each 10-bit angle (wrap at 1024) and interpolating the
translations linearly. hold() repeats the last frame. Both update the
header's duration word: u16 #1 = 2*(frames-1) + flag bit 0.

The idea of transition frames between a move and its follow-up is
krayzie2k99's 'Transition' sheet (no files copied).
"""
from .endpose import FIELDS, FRAME

WRAP = 1024


def nframes(data):
    return (len(data) - 4) // FRAME


def _split(data):
    return data[:4], [data[4 + i * FRAME:4 + (i + 1) * FRAME]
                      for i in range(nframes(data))], \
        data[4 + nframes(data) * FRAME:]


def smag(b):
    """Sign-magnitude byte -> value (0x81 = -1, 0x80 = 0)."""
    return -(b & 0x7F) if b >= 0x80 else b


def smag_enc(v):
    """Value -> sign-magnitude byte (clamped to +/-127)."""
    v = max(-127, min(127, v))
    return (0x80 | -v) if v < 0 else v


def decode_frame(f):
    """[(kind, flags-or-bytes, angles-or-pad, raw)] per field. kind is
    "rot" (19 bone words), "root" (the 0x04 root word: flags + three
    10-bit bias-512 position axes, see animroot) or "move" (the six
    3-byte sign-magnitude bone translations)."""
    out = []
    for off, size, _w, name in FIELDS:
        raw = f[off:off + size]
        if name.endswith("Move") and size == 3:
            out.append(("move", [smag(b) for b in raw[:3]], raw[3:], raw))
        elif name == "OverallMove":
            w = int.from_bytes(raw, "big")
            out.append(("root", (w >> 30) & 3,
                        [(w >> 20) & 0x3FF, (w >> 10) & 0x3FF, w & 0x3FF],
                        raw))
        else:
            w = int.from_bytes(raw, "big")
            out.append(("rot", (w >> 30) & 3,
                        [(w >> 20) & 0x3FF, (w >> 10) & 0x3FF, w & 0x3FF],
                        raw))
    return out


def encode_frame(fields):
    out = bytearray(FRAME)
    for (off, size, _w, _n), (kind, a, b, raw) in zip(FIELDS, fields):
        if kind == "move":
            # native data writes zero as 0x00 or 0x80 (both decode to 0);
            # keep the original byte when it still decodes to the value so
            # round-trips stay byte-exact
            vals = bytes(r if smag(r) == v else smag_enc(v)
                         for r, v in zip(raw, a)) + b
        else:  # "rot" and "root" share the flag+3x10-bit packing
            vals = ((((a & 3) << 30) | (b[0] << 20) | (b[1] << 10)
                     | b[2]) & 0xFFFFFFFF).to_bytes(4, "big")
        out[off:off + size] = vals[:size]
    return bytes(out)


def _short(a, b):
    """Shortest signed path from angle a to angle b (wrap at 1024)."""
    d = (b - a) % WRAP
    return d - WRAP if d > WRAP // 2 else d


def lerp_frame(a, b, t):
    """Interpolate field list a toward b at t (0..1). Field kinds line up
    because both frames use the same FIELDS order."""
    out = []
    for (_kind, af, apad, araw), (_k, bf, bpad, _braw) in zip(a, b):
        if _kind == "move":
            out.append(("move",
                        [max(-127, min(127, round(x + t * (y - x))))
                         for x, y in zip(af, bf)],
                        apad, araw))
        else:  # "rot" and "root": interpolate the 10-bit fields (the
               # root's are bias-512 positions; the short-wrap rule is
               # the same and correct for small position deltas)
            out.append((_kind, af,
                        [(x + round(t * _short(x, y))) % WRAP
                         for x, y in zip(apad, bpad)], araw))
    return out


def set_header(data, nfr):
    head = bytearray(data[:4])
    w1 = int.from_bytes(bytes(head[2:4]), "big")
    head[2:4] = ((2 * (nfr - 1) + (w1 & 1)) & 0xFFFF).to_bytes(2, "big")
    return bytes(head)


def blend(src, tgt, k=6):
    """src frames + k transition frames reaching toward tgt's first frame
    (the target frame itself is NOT appended: the target animation plays
    next)."""
    if k <= 0:
        return src
    head, fr, tail = _split(src)
    _h2, fr2, _t2 = _split(tgt)
    if not fr or not fr2:
        return src
    a, b = decode_frame(fr[-1]), decode_frame(fr2[0])
    for i in range(1, k + 1):
        fr.append(encode_frame(lerp_frame(a, b, i / (k + 1))))
    return set_header(src, len(fr)) + b"".join(fr) + tail


def hold(src, n):
    """Append n copies of the last frame (longer selling)."""
    if n <= 0:
        return src
    head, fr, tail = _split(src)
    if not fr:
        return src
    fr += fr[-1:] * n
    return set_header(src, len(fr)) + b"".join(fr) + tail


def round_trip(data):
    """True if decode+encode reproduces every frame exactly."""
    _h, fr, _t = _split(data)
    return all(encode_frame(decode_frame(f)) == f for f in fr)
