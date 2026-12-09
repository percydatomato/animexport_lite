"""Animation root position (Phase 14l).

A frame is 98 bytes: 19 bone words, the ROOT word at offset 4, and 6 x
3-byte bone-relative translations (X, Y, Z signed bytes). The root word
is packed exactly like a bone rotation word - two flag bits, then three
10-bit signed values (bias 512) - which is why reading it as three
signed bytes (the old animblend/animcont reading) wrapped: a real
position such as 0x87c14013 decodes to flags 2, x -388, y -432,
z -493, not -128, -63, 64.

Validated on the 5,660 native NM animations: of 146,859 frame-to-frame
transitions only 0.12% move more than 200 units in any axis (those are
throws and segment resets), and a native pin move's slam ends at exactly
the position its cover starts at (NM Jack Hammer: slam P1 last frame
87c14013 == cover P1 first frame 87c14013).

ENGINE RULE (anim2, decode fn 0x80013600 -> 0x80013794 path in ram_1v1,
proven on the live capture + paused records): the engine reads this 4-byte
block as THREE SIGN-MAGNITUDE fields, NOT bias-512:
    x = +/- (bits 0-9,  magnitude, sign bit 10)   -> |x| <= 1023
    y = +/- (bits 11-20, magnitude, sign bit 21)  -> |y| <= 1023
    z = +/- (bits 22-30, magnitude, sign bit 31)  -> |z| <= 511
(x, y, z) = ABSOLUTE pelvis position in record space (half world units),
stored verbatim to global scratch 0x80069F10 (swc1 @0x8001383c); the 6 Move
blocks are added to that scratch after scaling by const double @0x80055C00
= 0.5. It is NOT a per-frame delta and is never rotated by the facing: it
offsets the DRAWN body (all joints move together), never the entity
position at player+0xFC (see tools/s_anim2_root.py: walk runs move with
d_root = 0, grapple runs keep the anchor while the root moves).
Root edits MUST repack through set_root_engine() - rebuilding the word with
the bias-512 view corrupts the engine fields (this is what threw the DVD
attacker in NM_dvd_e1: y decoded as -619..+609 from a legal ramp).
The bias view below is kept for the shipped ROM diffs it produced, but
new writes must use set_root_engine().

Worked examples (bias-512 convention, so each 10-bit field reads
signed as value - 512):
  0x37B1 (NM Jack Hammer P1) last frame root bytes 87 c1 40 13:
      w = 0x87C14013, flags = w >> 30 = 2,
      x = ((w >> 20) & 0x3FF) - 512 = 0x07C - 512 = 124 - 512 = -388,
      y = ((w >> 10) & 0x3FF) - 512 = 0x110 - 512 = 272 - 512 = -432,
      z = (w & 0x3FF) - 512 = 0x013 - 512 = 19 - 512 = -493.
  0x1548 (Revenge Jackhammer P1) last frame 93 81 48 13 -> x = -200,
  y = -430, z = -493: 188 units off NM's own slam end (-388) - that is
  the slide seen in the emulator. The old 3-signed-byte reading of the
  same bytes gave -128, -63, 64: wrapped, and only part of the position.
"""
from .animblend import FRAME, nframes

ROOT_OFF = 4
MOVE_FIELDS = ((12, "LowerAb"), (19, "UpperBody"), (38, "LeftLeg"),
               (61, "LeftArm"), (72, "RightLeg"), (95, "RightArm"))


def frames(payload):
    """The frame slices of an animation payload."""
    n = nframes(payload)
    return [payload[4 + i * FRAME:4 + (i + 1) * FRAME] for i in range(n)]


def _s10(v):
    return v - 512


def root(frame):
    """(flags, x, y, z) of one frame's root word."""
    w = int.from_bytes(frame[ROOT_OFF:ROOT_OFF + 4], "big")
    return ((w >> 30) & 3, _s10((w >> 20) & 0x3FF), _s10((w >> 10) & 0x3FF),
            _s10(w & 0x3FF))


def set_root(frame, flags, x, y, z):
    """Rebuild the root word, keeping the 10-bit packing."""
    def pack(v):
        return (v + 512) & 0x3FF
    w = ((flags & 3) << 30) | (pack(x) << 20) | (pack(y) << 10) | pack(z)
    return frame[:ROOT_OFF] + w.to_bytes(4, "big") + frame[ROOT_OFF + 4:]


def _sm(v, sb):
    return -(v & (sb - 1)) if v & sb else v & (sb - 1)


def _pk(v, sb):
    m = abs(int(v)) & (sb - 1)
    return m | (sb if v < 0 else 0)


def root_engine(frame):
    """Engine decode of the root word: (x, y, z) absolute record-space
    pelvis position (half world units), sign-magnitude fields."""
    w = int.from_bytes(frame[ROOT_OFF:ROOT_OFF + 4], "big")
    return (_sm(w & 0x7FF, 0x400), _sm((w >> 11) & 0x7FF, 0x400),
            _sm(w >> 22, 0x200))


def set_root_engine(frame, x, y, z):
    """Write the root word the way the engine reads it (round-trips with
    root_engine; never corrupts fields the way a bias-view rewrite does)."""
    w = (_pk(x, 0x400) | (_pk(y, 0x400) << 11) | (_pk(z, 0x200) << 22))
    return frame[:ROOT_OFF] + w.to_bytes(4, "big") + frame[ROOT_OFF + 4:]


def moves(frame):
    """{bone: (dx, dy, dz)} - the 6 relative translations, sign-magnitude
    bytes (0x81 = -1, 0x80 = 0; F2)."""
    def s8(b):
        return -(b & 0x7F) if b >= 0x80 else b
    return {nm: tuple(s8(v) for v in frame[off:off + 3])
            for off, nm in MOVE_FIELDS}


def zero_frames(payload):
    """Indices of frames that are entirely zero - a written animation must
    never END on one (the engine holds it and the pose collapses)."""
    return [i for i, f in enumerate(frames(payload)) if not any(f)]


def positions(payload):
    """The root position of every frame."""
    return [root(f) for f in frames(payload)]


def end_position(payload):
    p = positions(payload)
    return p[-1] if p else None


def start_position(payload):
    p = positions(payload)
    return p[0] if p else None


def drift(a, b):
    """Component-wise difference between two decoded roots."""
    return tuple(y - x for x, y in zip(a, b))
