"""Animation header END-STATE translation for cross-game imports
(Phase 13e).

Animation header = 4 bytes: u16 #0 end-state code, u16 #1 =
2*(frames-1) + flag bit0 (verified on 1426/1500 NM v1.0 files; the
exceptions are files whose length is not an exact 0x62 multiple).

End-state code (u16 #0): the starter kit's notes ("more tokis.txt",
"toki's, by Bardwir3 and Tokidome.txt") show a ladder in 0x100 steps
inside each 0x1000 family: 0000 standing, 0800 kneeling, 5000 lay flat
face up, 5600 face down, 6xxx hold arm, 7xxx hold back ... The low byte
carries facing/turn flags.

Derived from krayzie2k99's NM-ready collection (176 files; 105 with a ROM
we have) by diffing each .anim against its source ROM file:
  * WM2000 -> NM: IDENTITY for all 21 codes seen (same engine family).
  * VPW2   -> NM: identity, except source 0000 which the author mapped
          to 0000 (1x) or 0400 (6x) -> ambiguous, needs an explicit value.
  * REVENGE-> NM: a per-code table (mostly a +0x400 ladder shift:
          0200->0600, 0400->0800, 0600->0A00, 0700->0B00, plus family
          remaps 1C00->5000, 4400->7000, 65FF->99FF, 6C00->B800,
          27FE->5BFE ...). Three sources are ambiguous (0000, 1C00, 6C00)
          or need facing normalisation, so they are NOT auto-mapped.
Unknown/ambiguous codes: the import stops and asks for --end-state
<fileID>=<hex> unless --keep-header is given.
"""
# (source header code -> NM header code) observed in the collection,
# only where every observed file with that source code got the same value.
REVENGE_TO_NM = {
    0x0100: 0x0100,
    0x0200: 0x0600,
    0x020E: 0x0600,
    0x039C: 0x0796,
    0x03F8: 0x07F4,
    0x0400: 0x0800,
    0x0600: 0x0A00,
    0x061C: 0x0A1C,
    0x062A: 0x0A1C,
    0x0700: 0x0B00,
    0x1C2A: 0x5027,
    0x27FE: 0x5BFE,
    0x4400: 0x7000,
    0x65FF: 0x99FF,
    0x6C7A: 0xB87A,
}
# observed but inconsistent -> require an explicit value
REVENGE_AMBIGUOUS = {
    0x0000: (0x0000, 0x0400, 0x07FA),
    0x0013: (0x07FA,),
    0x1C00: (0x5000, 0x502A),
    0x6C00: (0xB800, 0xBBFF),
}
WM2000_TO_NM = {}          # identity: every observed code maps to itself
VPW2_TO_NM = {0x0800: 0x0800, 0x0DFF: 0x0DFF, 0x99FF: 0x99FF}
VPW2_AMBIGUOUS = {0x0000: (0x0000, 0x0400)}

GAMES = {"REVENGE": (REVENGE_TO_NM, REVENGE_AMBIGUOUS),
         "WM2000": (WM2000_TO_NM, {}),
         "VPW2": (VPW2_TO_NM, VPW2_AMBIGUOUS)}


def header0(payload):
    return payload[0] << 8 | payload[1]


def set_header0(payload, value):
    return bytes([value >> 8, value & 0xFF]) + payload[2:]


def translate(game, code):
    """(nm_code | None, status) with status in 'identity' | 'mapped' |
    'ambiguous' | 'unknown'. WM2000 is identity for every code."""
    if game not in GAMES:
        return None, "unknown"
    table, ambig = GAMES[game]
    if game == "WM2000":
        return code, "identity"
    if code in table:
        return table[code], ("identity" if table[code] == code
                             else "mapped")
    if code in ambig:
        return None, "ambiguous"
    return None, "unknown"
