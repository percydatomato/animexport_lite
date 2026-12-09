"""N64 ROM loading and AKI game detection.

Detection uses the cart handle at 0x3C (game code minus leading 'N' + version
byte) and the internal name. AKI games store the internal name unusually
early (0x20), overlapping the checksum fields, so CRC/checksum detection is
not reliable for them; the handle+name pair is.
"""

import os
import struct

# cart handle (4 bytes @0x3C) -> (base game, region/version tag)
_HANDLES = {
    b"WNE": ("WorldTour", "NTSC-U"),
    b"WNJ": ("WorldTour", "NTSC-J"),
    b"WNP": ("WorldTour", "PAL"),
    b"VPJ": ("VPW64", "NTSC-J"),
    b"W2E": ("Revenge", "NTSC-U"),
    b"W2J": ("Revenge", "NTSC-J"),
    b"W2P": ("Revenge", "PAL"),
    b"WXE": ("WM2K", "NTSC-U"),
    b"WXJ": ("WM2K", "NTSC-J"),
    b"WXP": ("WM2K", "PAL"),
    b"A2E": ("VPW2", "NTSC-U"),
    b"A2J": ("VPW2", "NTSC-J"),
    b"W4E": ("NoMercy", "NTSC-U"),
    b"W4J": ("NoMercy", "NTSC-J"),
    b"W4P": ("NoMercy", "PAL"),
    b"EDE": ("NoMercyPlusV3", "hack"),  # Plus V3 hack handle ("EDEP")
}

EARLY_GAMES = {"WorldTour", "VPW64", "Revenge"}
LATER_GAMES = {"WM2K", "VPW2", "NoMercy", "NoMercyPlusV3"}

# stock ROM sizes (bytes); anything else = expanded/hacked cart
STOCK_SIZES = {
    "WorldTour": 1 << 20, "VPW64": 1 << 21, "Revenge": 1 << 24,
    "WM2K": 1 << 25, "VPW2": 1 << 25, "NoMercy": 1 << 25,
}


class RomError(Exception):
    pass


class N64Rom:
    def __init__(self, path: str, mmap_min: int = 8 << 20):
        self.path = path
        self.size = os.path.getsize(path)
        self._f = open(path, "rb")
        self.data = self._f.read()  # 64MB max; simple. mmap later if needed.
        self.header = self.data[:0x40]
        self.checksum = struct.unpack_from(">II", self.data, 0x10)
        self.handle = self.data[0x3C:0x40]
        # AKI games: internal name spans 0x20..0x3B (overlaps checksum fields)
        raw_name = self.data[0x20:0x3C]
        self.internal_name = raw_name.split(b"\x00")[0].decode(
            "ascii", "replace").strip()
        self.game, self.region, self.version = self._detect()

    def _detect(self):
        tag = self.handle[:3]
        ver = self.handle[3] if len(self.handle) == 4 else 0
        if tag not in _HANDLES:
            raise RomError(f"unknown cart handle {self.handle!r} in {self.path}")
        game, region = _HANDLES[tag]
        if game == "NoMercy" and b"Plus" in self.data[0x20:0x40]:
            game = "NoMercyPlusV3"
        self.is_hack = (game != "NoMercyPlusV3" and
                        self.size != STOCK_SIZES.get(game, self.size))
        return game, region, ver

    def read(self, offset: int, size: int) -> bytes:
        if offset < 0 or offset + size > len(self.data):
            raise RomError(f"read {size} bytes at {offset:#x} out of bounds")
        return self.data[offset:offset + size]

    def close(self):
        self._f.close()

    def __repr__(self):
        return (f"<N64Rom {os.path.basename(self.path)} game={self.game} "
                f"region={self.region} ver={self.version} "
                f"name={self.internal_name!r} size={self.size:#x}>")
