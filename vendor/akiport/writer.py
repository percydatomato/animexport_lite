"""ROM writer: replace file-table entries + raw records, two modes.

recomp-safe (default): no code bytes change. File table stays at its
offset with the same entry count; FirstFile and the sentinel entry stay
fixed (their immediates are baked into the PC-recomp's compiled code).
A replaced file is written in place when it fits; if bigger, it may be
relocated to verified-free ROM space ONLY IF the preceding file is raw
(the game derives an LZSS file's compressed size from the NEXT entry --
see DESIGN.md 2a; a raw file's size comes from the caller, so its
extent gap is harmless).

emulator: VPW Studio BuildRom model -- splice, shift later entries,
rewrite the table at old_offset+delta, patch the lui/addiu immediates
(SetupFiletable location + sound pointers). Output will NOT run under
the PC recomp (compiled code keeps the old immediates).
"""

import os
import re
import struct

from . import crc, lzss
from .project import Project
from .wrestlers import (NM_COSTUME_FIELDS, AkiText, FTID_NM, table_get,
                        find_item_tables, edit_akitext)
from .portrait import tex_info


def _tdbg(msg):
    """AKIPORT_TABLE_DEBUG=1 prints the file-table placement decision: where
    the trailing padding run starts and how big it is, the size the table
    needs, which home was picked, and what happened to the previous build's
    table copy. 15n found the move-back-home bug (a table that returns to a
    LOWER home left its previous copy as 0x00 in the padding, which the
    roms/out audit reports) only by reading these decisions out."""
    if os.environ.get("AKIPORT_TABLE_DEBUG"):
        print("  [table] " + msg)

# %SETUPFT_FTLOCATION / %SOUND* patch sites (LocationFiles), per game key
CODE_PATCH_SITES = {
    # offsets are IMMEDIATE halfword offsets (lui imm, addiu/ori imm)
    ("NoMercy", "NTSC-U", 1): {"ftloc": (0x46DE, 0x46E2),
                               "size_pairs": [(0x46B6, 0x46BA), (0x46EA, 0x46FA),
                                              (0x46FE, 0x4706)],
                               "sltiu": [0x479A, 0x47DA, 0x5CC8A],
                               "slti": [0x8B2E2],
                               "sound": [0x402A, 0x4036, 0x4066, 0x406E,
                                         0x409A, 0x40A2, 0x40CE, 0x40D6,
                                         0x4102, 0x410A, 0x417A, 0x41DE,
                                         0x4212]},
    ("NoMercy", "NTSC-U", 0): {"ftloc": (0x46DE, 0x46E2),
                               "size_pairs": [(0x46B6, 0x46BA), (0x46EA, 0x46FA),
                                              (0x46FE, 0x4706)],
                               "sltiu": [0x479A, 0x47DA, 0x5CC8A],
                               "slti": [0x8B2E2],
                               "sound": [0x402A, 0x4036, 0x4066, 0x406E,
                                         0x409A, 0x40A2, 0x40CE, 0x40D6,
                                         0x4102, 0x410A, 0x417A, 0x41DE,
                                         0x4212]},
    ("NoMercyPlusV3", "hack", 80): {"ftloc": (0x46DE, 0x46E2),
                                    "size_pairs": [(0x46B6, 0x46BA),
                                                   (0x46EA, 0x46FA),
                                                   (0x46FE, 0x4706)],
                                    "sltiu": [0x479A, 0x47DA, 0x5CD2A],
                                    "slti": [0x8B352]},
}

# 18b3 task 1: named full-word code patches, applied by `code-patch`.
# skin-tone = func_80018A3C (appearance build, reads the CAW/record def,
# RAM image at ROM 0x196B0/0x19740): `lbu $v0,0x11($sp)` (def byte 1 =
# SkinColor) `sb $v0,0x255` `sltiu $v0,$v0,8` `beql` `sb $zero,0x255` -
# tones 8-15 were zeroed to 0 (17b3d live proof: sub 8 loads in RAM but
# the tone reads 0). Widening the bound to 0x10 lets 8-15 through; the
# consumers (func_80016464 sub = tone*0x20 copy, func_80019C54/80018A3C
# tone->texture-variant +1/+2/+3) hold no further bound - 6/7 with
# variant 3 are live-proven (v43/v44). The second identical clamp 12
# bytes up (0x256) guards def byte 0x13 (RightElbowPad) and stays.
#
# 18b3 (2): the clamp is necessary but NOT sufficient - the costume record
# bit-stream (packer func_8001A9A0 / unpacker func_8001AC44, the only
# pack/unpack pair; record = 23 LSB-first bit-packed bytes, 12 per wrestler)
# stores SkinColor as a 3-bit field, so tone 8 arrives as 0 before 8A3C
# ever runs. Widen SkinColor struct+0x1 to 4 bits in BOTH directions and
# pay for it from GlovesColor struct+0x1f (5->4 bits; stock max glove
# colour 0 everywhere - CAW-created wrestlers lose glove colours 16-31).
# Net stream size unchanged (184 bits). Sites verified against the stock
# words of all three ROMs (v0 == PlusV3 code layout; field tables zipped
# from disasm match func_8001AC44's C for all 38 fields on each ROM).
CODE_PATCHES = {
    ("NoMercy", "NTSC-U", 1):
        {"skin-tone": [(0x196B8, 0x2C420008, 0x2C420010),
                       (0x1B5EC, 0x24060003, 0x24060004),
                       (0x1B70C, 0x24060005, 0x24060004),
                       (0x1B878, 0x24050003, 0x24050004),
                       (0x1B998, 0x24050005, 0x24050004)]},
    ("NoMercy", "NTSC-U", 0):
        {"skin-tone": [(0x19748, 0x2C420008, 0x2C420010),
                       (0x1B67C, 0x24060003, 0x24060004),
                       (0x1B79C, 0x24060005, 0x24060004),
                       (0x1B908, 0x24050003, 0x24050004),
                       (0x1BA28, 0x24050005, 0x24050004)]},
    ("NoMercyPlusV3", "hack", 80):
        {"skin-tone": [(0x19748, 0x2C420008, 0x2C420010),
                       (0x1B67C, 0x24060003, 0x24060004),
                       (0x1B79C, 0x24060005, 0x24060004),
                       (0x1B908, 0x24050003, 0x24050004),
                       (0x1BA28, 0x24050005, 0x24050004)]},
}


class Change:
    def __init__(self, what, **kw):
        self.what = what
        self.__dict__.update(kw)

    def __repr__(self):
        return f"<{self.what} {self.__dict__}>"


class RomWriter:
    # Stock file-table location and entry count, per ROM identity
    # (game, region, version, first_file). Verified against the stock ROMs
    # by tests/test_growth_limit. Growth may only consume the STOCK table's
    # own footprint: everything above the old table end is non-file data
    # that code reads at fixed ROM addresses, and shifting it black-screens
    # the ROM (NM_rev_goldberg_v8, Phase 14h).
    STOCK_TABLE = {
        # (table offset, entry count[, tail entries past the end sentinel]).
        # The scan stops at the end sentinel, so No Mercy's 3 non-monotonic
        # tail entries (the 0x4C03-style dip) are missed in the stock ROM and
        # in a chained build alike: the tail count is recorded per game.
        ("NoMercy", "NTSC-U", 0, 0x1BD1B0): (0x16C3238, 19462, 3),
        ("NoMercy", "NTSC-U", 1, 0x1BD150): (0x16C31D8, 19462, 3),
        ("NoMercyPlusV3", "hack", 80, 0x5CD1B0): (0x2BBAF32, 30722),
        ("NoMercyPlusV3", "hack", 80, 0x25C220): (0x32C05C0, 40956),
        ("Revenge", "NTSC-U", 0, 0xDAC50): (0xCE2752, 7658),
    }

    # 18r2: the 64 MB expansion's high append area. Files appended there
    # live from 0x2000000 up; the gap between the OLD area end and this
    # address is covered by a FILLER entry (the old end sentinel keeps its
    # loc, bit0=0, so the boot delta of the last old file never changes).
    HIGH_AREA_START = 0x2000000

    def __init__(self, rom_path: str, mode: str = "recomp-safe"):
        self.mode = mode
        self.append_area = None  # None/"low" = old area, "high" = past 32 MB
        self.proj = Project(rom_path)
        self.rom = self.proj.rom
        self.ft = self.proj.filetable
        self.data = bytearray(self.rom.data)
        self.entries = [e.raw for e in self.ft.entries]   # working copy
        self.changes = []
        self.splices = []  # (rom_offset, length, newbytes) for emulator mode
        self.deferred = []  # (ftid, offset_in_file, bytes) applied at
        # finish() AFTER splices, so file relocations can't clobber them
        key = (self.rom.game, self.rom.region, self.rom.version,
               self.ft.first_file)
        self.stock = self.STOCK_TABLE.get(key)
        if self.stock:
            # the scan stops at the end sentinel, so the table's tail entries
            # (No Mercy's 3 non-monotonic ones) are missing. A stock ROM tops
            # up to the stock count; a chained build that appended files has a
            # scan above the stock count and gets the game's tail count added.
            if self.ft.count < self.stock[1]:
                extra = self.stock[1] - self.ft.count
            elif len(self.stock) > 2 and self.ft.count > self.stock[1]:
                extra = self.stock[2]
            else:
                extra = 0
            if extra:
                from .filetable import FileTableEntry
                base = self.ft.table_offset + self.ft.count * 4
                for i in range(extra):
                    self.ft.entries.append(FileTableEntry(
                        len(self.ft.entries) + 1,
                        int.from_bytes(self.data[base + i * 4:
                                                 base + i * 4 + 4], "big")))
                self.entries = [e.raw for e in self.ft.entries]

    # ---------- growth limits (Phase 14h) ----------
    def file_area_end(self) -> int:
        """End of the file data area in the current buffer. The end
        sentinel entry carries the largest loc: in a stock ROM that is the
        stock table start, after a build it is the grown data end.
        18b2: once the HIGH area (18r2) is in use this is the high top -
        splice growth (finish) must use file_area_end_low() instead."""
        return self.ft.first_file + max(r & 0xFFFFFFFE for r in self.entries)

    def file_area_end_low(self) -> int:
        """End of the LOW file data (below HIGH_AREA_START): the highest
        entry loc that is not a high-area file. With no high files this
        equals file_area_end(); with high files it is the old end-sentinel
        loc (the gap filler) - the low shift window of finish()'s splice
        path must never span the 0xFF pad into the high area, and the
        high entries must never get the splice's loc += delta (their
        bytes at >= 0x2000000 never move)."""
        ff = self.ft.first_file
        return ff + max(r & 0xFFFFFFFE for r in self.entries
                        if ff + (r & 0xFFFFFFFE) < self.HIGH_AREA_START)

    def growth_limit(self) -> int:
        """Highest ROM offset file data may occupy. Unknown families may
        not grow at all (the safe STOP)."""
        if not self.stock:
            return self.file_area_end()
        return self.stock[0] + self.stock[1] * 4

    def high_area_in_use(self) -> bool:
        """True for a 18r2 No Mercy 64 MB ROM: expanded, table below
        0x2000000 and files at/above it. Plus V3 (65 MB, table and files
        natively above 0x2000000) is NOT this - its table may move."""
        return (len(self.data) > self.HIGH_AREA_START
                and self.ft.table_offset < self.HIGH_AREA_START
                and any(self.ft.first_file + (r & 0xFFFFFFFE)
                        >= self.HIGH_AREA_START for r in self.entries))

    def high_growth_limit(self) -> int:
        """Highest ROM offset the HIGH append area (18r2) may occupy: the
        ROM end, minus the file table footprint if the table itself sits
        past 32 MB (it does not in No Mercy: the live table is at
        0x1FA6B10, below the 0x2000000 high start, so the high area runs
        to len(self.data))."""
        t = self.ft.table_offset
        if t >= self.HIGH_AREA_START:
            return t
        return len(self.data)

    # ---------- room by compression (Phase 14h) ----------
    def compress_file(self, fid: int):
        """Re-store an UNcompressed file as optimal LZSS inside its own
        extent and set the entry's flag. Only safe for types the game
        already loads LZSS-flagged elsewhere (checked by the caller).
        Returns the bytes freed, 0 when refused."""
        if fid < 1 or fid > len(self.entries) or self._enc(fid):
            return 0
        loc = self._loc(fid)
        nxt = min((self._loc(j) for j in range(1, len(self.entries) + 1)
                   if self._loc(j) > loc), default=self.ft.table_offset
                  - self.ft.first_file)
        start = self.ft.first_file + loc
        plain = bytes(self.data[start:start + (nxt - loc)])
        payload = lzss.encode(plain, optimal=True)
        if len(payload) % 2:
            payload += b"\x00"
        if lzss.decode(payload) != plain or len(payload) >= nxt - loc:
            return 0
        self.data[start:start + len(payload)] = payload
        self.data[start + len(payload):start + (nxt - loc)] = \
            b"\x00" * (nxt - loc - len(payload))
        self.entries[fid - 1] |= 1
        self.changes.append(Change("compressed", fid=fid, old=nxt - loc,
                                   new=len(payload), at=hex(start)))
        return nxt - loc - len(payload)

    def compact(self):
        """Close the gaps the compressions left: move every file down to
        the first free offset and lower the end sentinel. Data only - the
        file entries are the only thing that names a file address (the
        sound/code immediates that do are checked by the caller). Returns
        the bytes of file area gained."""
        ff = self.ft.first_file
        order = sorted(set(r & 0xFFFFFFFE for r in self.entries))
        if len(order) < 2:
            return 0
        before = ff + order[-1]
        flag_of = {}
        for r in self.entries:
            flag_of.setdefault(r & 0xFFFFFFFE, r & 1)
        new_of, dst = {}, order[0]
        for i, loc in enumerate(order[:-1]):
            ln = order[i + 1] - loc
            if flag_of.get(loc):
                L = lzss.stream_len(bytes(self.data[ff + loc:ff + order[i + 1]]))
                if L > 0:
                    ln = L + (L & 1)      # locs must stay even: bit 0 is the flag
            new_of[loc] = dst
            dst += ln
        for i, loc in enumerate(order[:-1]):
            n = new_of[loc]
            if n == loc:
                continue
            ln = order[i + 1] - loc
            if flag_of.get(loc):
                L = lzss.stream_len(bytes(self.data[ff + loc:ff + order[i + 1]]))
                if L > 0:
                    ln = L + (L & 1)
            self.data[ff + n:ff + n + ln] = self.data[ff + loc:ff + loc + ln]
            self.data[ff + loc:ff + loc + ln] = b"\x00" * ln
        for i, r in enumerate(self.entries):
            loc = r & 0xFFFFFFFE
            if loc in new_of:
                self.entries[i] = new_of[loc] | (r & 1)
        sent = max(range(len(self.entries)),
                   key=lambda i: self.entries[i] & 0xFFFFFFFE)
        self.entries[sent] = dst | (self.entries[sent] & 1)
        self.changes.append(Change("compacted", gained=before - (ff + dst),
                                   area_end=hex(ff + dst)))
        return before - (ff + dst)

    # ---------- low-level ----------
    def _loc(self, fid):
        return self.entries[fid - 1] & 0xFFFFFFFE

    def _enc(self, fid):
        return bool(self.entries[fid - 1] & 1)

    def extent(self, fid):
        if fid == self.ft.count and fid >= len(self.entries):
            # the true last file (old table views): its data ends at the
            # table. A high-area append keeps self.ft stale, so a new fid
            # can equal the old count while a NEXT entry exists - then the
            # diff rule below is the right one (18b5-jer: last high file
            # read back 0 bytes).
            return self.ft.table_offset - self.ft.first_file - self._loc(fid)
        return abs(self._loc(fid + 1) - self._loc(fid))

    def _high_state(self):
        """18r2: (high_top, filler_lo) when the high area is in use, else
        (None, None). high_top = absolute offset one past the last high
        file; filler_lo = absolute start of the gap filler (the loc of the
        highest LOW entry, an uncompressed ex-end-sentinel spanning the
        0xFF pad up to 0x2000000). Free-space / padding scans must treat
        [filler_lo, high_top) as used: the filler's 0xFF bytes look like
        free table padding and the high files must never be reused."""
        hi = self.HIGH_AREA_START
        ff = self.ft.first_file
        top = lo = None
        for r in self.entries:
            loc = r & 0xFFFFFFFE
            if loc + ff >= hi:
                top = max(top or hi, loc + ff)
            else:
                lo = max(lo or ff, loc + ff)
        if top is None:
            return None, None
        return top, lo

    def _free_space(self, need: int):
        """Verified-zero region beyond the table, avoiding sound anchors."""
        sites = CODE_PATCH_SITES.get((self.rom.game, self.rom.region,
                                      self.rom.version))
        anchors = sorted(sites["sound"]) if sites else []
        table_end = self.ft.table_offset + self.ft.count * 4
        reserved = []
        for i, a in enumerate(anchors):
            end = anchors[i + 1] if i + 1 < len(anchors) else a + 0x100000
            reserved.append((a, end))
        top, flo = self._high_state()
        if top is not None:      # gap filler + high files are off-limits
            reserved.append((flo, top))
        run_start = max(table_end, self.ft.first_file)
        pos = run_start
        limit = len(self.data)
        while pos < limit:
            end = self.data.find(b"\x00" * 64, pos)
            if end == -1:
                break
            # extend run of zeros (allow sparse nonzeros up to 64 apart)
            run_end = end
            gap = 0
            i = end
            while i < limit and gap < 64:
                if self.data[i] == 0:
                    gap = 0
                    run_end = i
                else:
                    gap += 1
                i += 1
            run_end += 1
            if run_end - end >= need and all(
                    not (a <= x < e) for a, e in reserved for x in (end, run_end - 1)) \
                    and all(not (end < a < run_end) for a, e in reserved):
                return end
            pos = end + 4
        return None

    # ---------- public: replace one file ----------
    def replace_file(self, fid: int, plain: bytes, keep_flag: bool = True):
        old_extent = self.extent(fid)
        was_enc = self._enc(fid)
        do_enc = was_enc if keep_flag else (len(plain) > old_extent)
        payload = lzss.encode(plain) if do_enc else plain
        if len(payload) % 2:
            payload += b"\x00"
        start = self.ft.first_file + self._loc(fid)
        if len(payload) <= old_extent:
            pass
        elif do_enc and self.mode == "recomp-safe":
            alt = lzss.encode(plain, optimal=True)  # DP parse fallback
            alt = alt + b"\x00" if len(alt) % 2 else alt
            if len(alt) <= old_extent:
                payload = alt
        if len(payload) <= old_extent:
            self.data[start:start + len(payload)] = payload
            self.data[start + len(payload):start + old_extent] = \
                b"\x00" * (old_extent - len(payload))
            self.changes.append(Change("in-place", fid=fid, old=old_extent,
                                       new=len(payload), at=hex(start)))
            return True
        if self.mode == "recomp-safe":
            # Size model (see DESIGN 2a): an LZSS file's DMA length =
            # next entry's loc - this one; a raw file's length comes from
            # the caller. Relocating X inflates X-1's length if X-1 is
            # LZSS (huge DMA) and breaks X's own length if X is LZSS.
            # => growth via relocation only when X AND X-1 are raw.
            if not was_enc and (fid == 1 or not self._enc(fid - 1)):
                where = self._free_space(len(payload))
                if where is None:
                    self.changes.append(Change("did-not-fit", fid=fid,
                                               old=old_extent,
                                               new=len(payload),
                                               why="no free space"))
                    return False
                self._relocate(fid, where, payload, was_enc)
                return True
            self.changes.append(Change("did-not-fit", fid=fid,
                                       old=old_extent, new=len(payload),
                                       why="LZSS file grew beyond its extent "
                                           "(recomp-safe limit: use emulator "
                                           "mode or a smaller payload)"))
            return False
        # emulator mode: record splice (applied in order at finish())
        self.splices.append((start, old_extent, payload))
        self.changes.append(Change("splice", fid=fid, old=old_extent,
                                   new=len(payload), at=hex(start)))
        return True

    def _relocate(self, fid, where, payload, was_enc):
        start = self.ft.first_file + self._loc(fid)
        old_extent = self.extent(fid)
        newloc = (where - self.ft.first_file) | (1 if was_enc else 0)
        self.entries[fid - 1] = newloc
        self.data[where:where + len(payload)] = payload
        self.data[start:start + old_extent] = b"\x00" * old_extent
        self.changes.append(Change("relocated", fid=fid, old=old_extent,
                                   new=len(payload), to=hex(where)))

    # ---------- public: raw record writes (defs / appearance) ----------
    def write_payload(self, fid: int, payload: bytes, encoded: bool):
        """Write an ALREADY-STORED payload (compressed or not) into fid's
        slot and set the entry's LZSS flag to match, i.e. keep the source's
        compression state instead of re-encoding."""
        if len(payload) % 2:
            payload += b"\x00"
        old_extent = self.extent(fid)
        start = self.ft.first_file + self._loc(fid)
        flag = 1 if encoded else 0
        if len(payload) <= old_extent:
            self.data[start:start + len(payload)] = payload
            self.data[start + len(payload):start + old_extent] = \
                b"\x00" * (old_extent - len(payload))
            self.entries[fid - 1] = (self.entries[fid - 1] & 0xFFFFFFFE) | flag
            self.changes.append(Change("payload", fid=fid, old=old_extent,
                                       new=len(payload), at=hex(start),
                                       encoded=encoded))
            return True
        if self.mode == "emulator":
            self.splices.append((start, old_extent, payload))
            self.entries[fid - 1] = (self.entries[fid - 1] & 0xFFFFFFFE) | flag
            self.changes.append(Change("payload-splice", fid=fid,
                                       old=old_extent, new=len(payload),
                                       at=hex(start), encoded=encoded))
            return True
        self.changes.append(Change("did-not-fit", fid=fid, old=old_extent,
                                   new=len(payload),
                                   why="payload exceeds extent "
                                       "(recomp-safe: use emulator mode)"))
        return False

    def write_rom_bytes(self, offset: int, blob: bytes, tag="record"):
        self.data[offset:offset + len(blob)] = blob
        self.changes.append(Change(tag, at=hex(offset), size=len(blob)))

    def read_file(self, fid: int) -> bytes:
        raw = bytes(self.data[self.ft.first_file + self._loc(fid):
                              self.ft.first_file + self._loc(fid)
                              + self.extent(fid)])
        return lzss.decode(raw) if self._enc(fid) else raw

    def current_plain(self, fid: int) -> bytes:
        """The plain bytes NOW stored for fid - including a pending
        emulator-mode splice, which read_file() would miss. A second edit
        of the same table file (15g: the chain re-writes 0x1EF/0x1F0/0x1F1
        and the [Move Names] entry after the first stage wrote them) must
        build on this, not on the ROM's original."""
        start = self.ft.first_file + self._loc(fid)
        for s, _old, pay in reversed(self.splices):
            if s == start:
                return lzss.decode(bytes(pay)) if self._enc(fid) else bytes(pay)
        return self.read_file(fid)

    # ---------- append new files (emulator mode) ----------
    def append_files(self, blobs, area=None):
        """blobs: [(plain_bytes, want_lzss)]. Places new files after the
        last file, moves the table past them, inserts entries before the
        end sentinel, patches size/location/max-ID immediates.
        Returns the new FTIDs. Emulator mode only (the PC recomp's
        precompiled code would not see patched immediates).
        area="high" (18r2, or the writer's append_area attribute): place
        the files in the >32 MB expansion instead (see _append_files_high).
        """
        if self.mode != "emulator":
            raise RuntimeError("append_files requires emulator mode")
        if (area or self.append_area) == "high":
            return self._append_files_high(blobs)
        top, _flo = self._high_state()
        if top is not None:
            raise RuntimeError(
                "the high append area is in use (files at/above "
                f"{self.HIGH_AREA_START:#x}): append there with --area high "
                "(the low area end and the growth limit no longer describe "
                "the file area)")
        sites = CODE_PATCH_SITES.get((self.rom.game, self.rom.region,
                                      self.rom.version))
        if not sites:
            raise RuntimeError("no patch sites for this ROM")
        sent = max(range(len(self.entries)),
                   key=lambda i: self.entries[i] & 0xFFFFFFFE)
        if sent is None:
            raise RuntimeError("end sentinel not found")
        old_table, old_size = self.ft.table_offset, len(self.entries) * 4
        made = []
        for plain, want_enc in blobs:
            payload = lzss.encode(plain) if want_enc else plain
            if len(payload) % 2:
                payload += b"\x00"
            made.append((payload, want_enc))
        pos = self.file_area_end()
        if pos + sum(len(p) for p, _ in made) > self.growth_limit():
            raise RuntimeError(
                f"needs {pos + sum(len(p) for p, _ in made) - self.growth_limit()} "
                f"bytes more: appending {len(made)} files would pass the old "
                f"file table at {self.growth_limit():#x}")
        new_e = []
        for payload, want_enc in made:
            self.data[pos:pos + len(payload)] = payload
            new_e.append((pos - self.ft.first_file) | (1 if want_enc else 0))
            pos += len(payload)
        new_table_files_end = pos
        tail = self.entries[sent:]
        tail[0] = (pos - self.ft.first_file) | (tail[0] & 1)
        self.entries = self.entries[:sent] + new_e + tail
        for o in range(pos, self.growth_limit()):
            self.data[o] = 0  # old table bytes -> free file area
        new_table = self._find_table_home(len(self.entries) * 4)
        self._write_table_at(new_table)
        self._restore_old_table(old_table, old_size, new_table)
        n = len(blobs)
        self._patch_limit_immediates(sites, sent, n, new_table)
        self.new_table = new_table
        self.changes.append(Change("append", count=n,
                                   new_ftids=[sent + 1 + i for i in range(n)],
                                   table=hex(new_table)))
        return [sent + 1 + i for i in range(n)]

    def _patch_limit_immediates(self, sites, sent, n, new_table=None):
        """Boot loader limits after n entries were inserted before the end
        sentinel (func_80003AB0 SetupFiletable, ROM 0x46B0): the two buffer
        alloc + DMA size immediates become the new table byte size
        ((sent+1+n)*4: table-copy buffer and DMA; that minus 4: the boot
        size-table buffer - one u32 per fid, allocated at runtime by
        func_800007D4, so each appended fid adds exactly 4 bytes and
        always fits), the loop bound (sltiu at sltiu[0]) becomes the new
        real-file count sent+n, the GetFileRangeAt fid guards become
        sent+1+n, the ovl_b func_80110820 fid guard (slti at slti[],
        18b2: NM 0x8B2E0, PlusV3 0x8B350 - stock 0x4C03/0x7801 refused
        every fid above it, so high-area fids returned 0 there) gets the
        same sent+1+n limit as the 0x5CC8A guard, and the ftloc pair
        follows the table if new_table is given."""
        nbytes = (sent + 1 + n) * 4
        for hi_off, lo_off in sites["size_pairs"]:
            self._patch_imm_pair(hi_off, lo_off, nbytes)
        hi3, lo3 = sites["size_pairs"][2]
        self._patch_imm_pair(hi3, lo3, nbytes - 4)
        for k, imm in enumerate(sites["sltiu"]):  # imm = immediate halfword
            word = int.from_bytes(self.data[imm - 2:imm + 2], "big")
            newid = (sent + n) if k == 0 else (sent + 1 + n)
            self.data[imm - 2:imm + 2] = (
                (word & 0xFFFF0000) | newid).to_bytes(4, "big")
        for imm in sites.get("slti", []):
            word = int.from_bytes(self.data[imm - 2:imm + 2], "big")
            self.data[imm - 2:imm + 2] = (
                (word & 0xFFFF0000) | (sent + 1 + n)).to_bytes(4, "big")
        if new_table is not None:
            ft_hi, ft_lo = sites["ftloc"]
            self._patch_imm_pair(ft_hi, ft_lo, new_table, signed_lo=True)

    # ---------- append to the HIGH area (Phase 18r2, 64 MB expansion) ----------
    def _append_files_high(self, blobs):
        """18r2: append files at/above HIGH_AREA_START in an expand64'd
        ROM, with NO file moves. The first high append inserts the gap
        FILLER once: the end-sentinel entry keeps the old area-end loc
        and gets bit0=0 (uncompressed), so its boot delta spans the 0xFF
        pad up to the first high file (exactly HIGH_AREA_START - old area
        end) and the chain victim 18r1 warned about never exists: the
        last old file's delta is unchanged because the filler carries the
        very loc the old sentinel had. New files are LZSS entries from
        0x2000000 up; a NEW end sentinel (loc = high top) closes the
        chain; the 3 dead tail entries stay after it (never scanned).
        The table is NOT relocated: it grows IN PLACE at its current home
        (0x1FA6B10 in No Mercy - below the high area), so the ftloc pair,
        the whole low code/data area and the CRC input above the table
        stay untouched. The loader immediates grow by the number of
        inserted entries exactly as in the low path (boot size table:
        one u32 per fid - see _patch_limit_immediates)."""
        if self.mode != "emulator":
            raise RuntimeError("append_files requires emulator mode")
        sites = CODE_PATCH_SITES.get((self.rom.game, self.rom.region,
                                      self.rom.version))
        if not sites:
            raise RuntimeError("no patch sites for this ROM")
        hi = self.HIGH_AREA_START
        if len(self.data) <= hi:
            raise RuntimeError(
                f"ROM is {len(self.data):#x} bytes: run expand64 first")
        ff = self.ft.first_file
        sent = max(range(len(self.entries)),
                   key=lambda i: self.entries[i] & 0xFFFFFFFE)
        first_high = (self.entries[sent] & 0xFFFFFFFE) + ff < hi
        top, _flo = self._high_state()
        if first_high and self.file_area_end() > hi:
            raise RuntimeError(
                f"file data already reaches {self.file_area_end():#x} - "
                f"the high area start {hi:#x} is inside it")
        old_count = len(self.entries)
        made = []
        for plain, want_enc in blobs:
            payload = lzss.encode(plain) if want_enc else plain
            if len(payload) % 2:
                payload += b"\x00"
            made.append((payload, want_enc))
        pos = hi if first_high else top
        new_e = []
        if first_high:
            # the end sentinel BECOMES the gap filler: its loc (old area
            # end) is kept, bit0 is cleared -> uncompressed, spans the pad
            new_e.append(self.entries[sent] & 0xFFFFFFFE)
        for payload, want_enc in made:
            if pos + len(payload) > self.high_growth_limit():
                raise RuntimeError(
                    f"high area full: {pos + len(payload):#x} exceeds "
                    f"{self.high_growth_limit():#x}")
            self.data[pos:pos + len(payload)] = payload
            new_e.append((pos - ff) | (1 if want_enc else 0))
            pos += len(payload)
        tail = self.entries[sent:]
        tail[0] = (pos - ff) | (tail[0] & 1)   # new end sentinel: high top
        self.entries = self.entries[:sent] + new_e + tail
        n = len(new_e)                 # entries inserted before the sentinel
        tab_lo, tab_hi = self.ft.table_offset, self.ft.table_offset + len(self.entries) * 4
        if tab_hi > hi and tab_lo < pos:
            raise RuntimeError("the file table would overlap the high area")
        self._extend_table_inplace(old_count, len(self.entries))
        self._write_table_at(self.ft.table_offset)
        self._patch_limit_immediates(sites, sent, n)
        self.new_table = self.ft.table_offset
        base = sent + 1 + (1 if first_high else 0)   # filler takes one fid
        self.changes.append(Change("append-high", count=len(made),
                                   filler=first_high,
                                   new_ftids=[base + i for i in range(len(made))],
                                   filler_fid=hex(sent + 1) if first_high else None,
                                   area_top=hex(pos),
                                   table=hex(self.ft.table_offset)))
        return [base + i for i in range(len(made))]

    def _extend_table_inplace(self, old_count, new_count):
        """Keep the table at its current home and let it grow into the
        0x00/0xFF padding right after it (18r2 high appends). The new tail
        window must be padding and must not be a code-materialised
        address (same lui+addiu test as _find_table_home)."""
        t = self.ft.table_offset
        a, b = t + old_count * 4, t + new_count * 4
        if b > len(self.data):
            raise RuntimeError(f"table tail {b:#x} past the ROM end")
        if any(x not in (0x00, 0xFF) for x in self.data[a:b]):
            raise RuntimeError(
                f"table cannot grow in place: bytes {a:#x}..{b:#x} are not "
                "0x00/0xFF padding")
        from .v3locate import _scan_lui_addiu_pairs
        sites = CODE_PATCH_SITES.get((self.rom.game, self.rom.region,
                                      self.rom.version))
        ft = sites["ftloc"] if sites else None
        hits = sorted(o for o, v in
                      _scan_lui_addiu_pairs(self.data, 0x1000,
                                            self.ft.first_file)
                      if a <= v < b
                      and not (ft and ft[0] - 4 <= o <= ft[1] + 4))
        if hits:
            raise RuntimeError("table tail referenced by code pointer at "
                               + ", ".join(hex(h) for h in hits[:6]))
        return t

    def _patch_imm_pair(self, hi_off, lo_off, newval, signed_lo=False):
        hi = int.from_bytes(self.data[hi_off:hi_off + 2], "big")
        lo = int.from_bytes(self.data[lo_off:lo_off + 2], "big")
        cur = (hi << 16) + (lo if not signed_lo and lo < 0x8000 else
                            (lo - 0x10000 if lo >= 0x8000 else lo))
        delta = newval - cur
        nh = ((cur + 0x8000 + delta) >> 16) & 0xFFFF
        nl = (cur + delta - (nh << 16)) & 0xFFFF
        self.data[hi_off:hi_off + 2] = nh.to_bytes(2, "big")
        self.data[lo_off:lo_off + 2] = nl.to_bytes(2, "big")

    # ---------- finish ----------
    def _find_table_home(self, need):
        """Trailing 0x00/0xFF padding, 16-aligned, unreferenced by any
        code/data pointer. Returns the ROM offset for the relocated
        file table. When a ROM has no trailing padding (Plus V3), fall
        back to the unused gap between the end of code/data and
        first_file - see _gap_table_home."""
        d = self.data
        if self.high_area_in_use():
            # 18b2: in a 64 MB ROM with files in the high area the
            # "trailing padding" scan runs from the ROM END and lands the
            # table inside the high file area (killing every later high
            # append) - the table stays at its current home instead.
            _tdbg(f"high area in use: table home stays "
                  f"{self.ft.table_offset:07X} (no padding move)")
            return self.ft.table_offset
        i = len(d) - 1
        while i >= 0 and d[i] in (0x00, 0xFF):
            i -= 1
        start = (i + 1 + 0xF) & ~0xF
        _tdbg(f"trailing padding scan: last used byte {i:07X} ({d[i]:02X}), "
              f"run {i + 1:07X}-{len(d):07X} = {len(d) - i - 1} B, need "
              f"{need} B; current table {self.ft.table_offset:07X}")
        if len(d) - start < need:
            _tdbg(f"  padding run too small -> gap home between code and "
                  f"first_file")
            return self._gap_table_home(need)
        # Same materialization test as _gap_table_home: only lui+addiu
        # pairs are addresses code can use. The old plain-word scan is
        # not a valid test - the float constant pool at 0xBE0-0xBF0 has
        # IEEE-754 doubles whose halves collide with ROM offsets (the low
        # word of the double 0x40020010_80040020 ~= 2.001 reads as the
        # "pointer" 0x01ff0800 at 0xBEC). v34b's table is large enough
        # that the padding range now overlaps that constant.
        from .v3locate import _scan_lui_addiu_pairs
        sites = CODE_PATCH_SITES.get((self.rom.game, self.rom.region,
                                      self.rom.version))
        ft = sites["ftloc"] if sites else None
        hits = sorted(o for o, v in
                      _scan_lui_addiu_pairs(d, 0x1000, self.ft.first_file)
                      if start <= v < start + need
                      # the ftloc lui/addiu pair IS the file-table
                      # reference: _patch_imm_pair relocates it, so it
                      # must not veto the new home (chained builds point
                      # it at the previous padding home, inside this
                      # window by design)
                      and not (ft and ft[0] - 4 <= o <= ft[1] + 4))
        if hits:
            raise RuntimeError("padding referenced by code pointer at "
                               + ", ".join(hex(h) for h in hits[:6]))
        _tdbg(f"  picked padding home {start:07X} "
              f"(gap above it {len(d) - start - need} B)")
        return start

    # Plus V3's EP/code blob: never a table home, and the gap must stay
    # clear of it (verified in DESIGN.md / the 13a recomp tests).
    V3_EP_BLOCK = (0x1BD1C0, 0x1BD1C0 + 0x9F020)
    GAP_MARGIN = 0x1000      # keep this much clear below first_file

    def _gap_table_home(self, need):
        """Place the table in a proven-unused 0x00/0xFF run between the end
        of the code/data region and first_file (Plus V3 has no trailing
        padding). Requirements, all checked:
          * the run lies in (EP block end, first_file - GAP_MARGIN)
          * the chosen window is entirely 0x00/0xFF
          * no code materialises an address inside it: a `lui rt,hi` +
            `addiu/ori rt,rt,lo` pair (the only way this codebase forms a
            ROM-offset DMA address - cf. the ftloc pair) must not land in
            the window. Plain 32-bit BE words are NOT used as a test: in
            Plus V3 they are VI/graphics register values (0x400200,
            0x3FF800, ...) that coincidentally fall in the gap's range.
        The 0x1000 margin is required: the 13a recomp test crashed with the
        table at 0x5AF1D0, too close to first_file 0x5CD1B0."""
        d = self.data
        ep_lo, ep_hi = self.V3_EP_BLOCK
        stop = self.ft.first_file - self.GAP_MARGIN
        if stop <= ep_hi:
            raise RuntimeError("no gap between the EP block and first_file")
        clipped = []
        for m in re.finditer(("[\x00\xff]{%d,}" % need).encode(), bytes(d)):
            a, b = max(m.start(), ep_hi), min(m.end(), stop)
            if b - a >= need:
                clipped.append((a, b))
        if not clipped:
            raise RuntimeError(f"no free run of {need:#x} in the gap "
                               f"{ep_hi:#x}..{stop:#x}")
        # genuine code-materialised addresses in the code/data region
        from akiport.v3locate import _scan_lui_addiu_pairs
        made = sorted({v for _, v in
                       _scan_lui_addiu_pairs(d, 0x1000, self.ft.first_file)
                       if 0 < v < self.ft.first_file})
        for a, b in sorted(clipped, key=lambda r: r[1] - r[0], reverse=True):
            cand = (a + 0xF) & ~0xF
            for v in made:
                if v < cand:
                    continue
                if v >= cand + need:
                    break           # [cand, cand+need) is clear
                cand = (v + 1 + 0xF) & ~0xF
            if cand + need <= b:
                return cand
        raise RuntimeError("every gap run is referenced by code")

    def _padding_home(self, need):
        """A 0x00/0xFF padding run that does not overlap the files or the old
        table, 16-aligned, and placed so that no 32-bit BE pointer below
        first_file points into the [home, home+need) window. Plus V3 has no
        trailing padding (only 0x1D bytes): its free space is the 3.6 MB gap
        between the EP blob and file 1, whose first ~0x30000 bytes ARE
        referenced by tables at rom 0x445B0 etc., so the window has to be
        chosen inside the run, not at its start."""
        d = self.data
        lo = self.ft.first_file
        hi = self.ft.table_offset + self.ft.count * 4
        runs = [(m.start(), m.end()) for m in
                re.finditer(("[\x00\xff]{%d,}" % need).encode(), bytes(d))
                if not (m.end() > lo and m.start() < hi)]
        top, flo = self._high_state()
        if top is not None:
            # 18r2: clip the padding runs at the gap filler and the high
            # files - the 0xFF pad they live in must not be table home.
            clipped = []
            for a, b in runs:
                if b <= flo or a >= top:
                    clipped.append((a, b))
                else:
                    if a < flo:
                        clipped.append((a, flo))
                    if b > top:
                        clipped.append((top, b))
            runs = clipped
        ptrs = [int.from_bytes(d[o:o + 4], "big")
                for o in range(0, self.ft.first_file - 3, 4)]
        for a, b in sorted(runs, key=lambda r: r[1] - r[0], reverse=True):
            refs = sorted(w for w in ptrs if a <= w < b and (w & 0xF) == 0)
            cand = (a + 0xF) & ~0xF
            for w in refs:
                if w < cand:
                    continue
                if w >= cand + need:
                    break           # [cand, cand+need) is clear
                cand = (w + 1 + 0xF) & ~0xF
            if cand + need <= b:
                return cand
        raise RuntimeError("no unreferenced padding for file table")

    def code_patch(self, name: str) -> list:
        """18b3: apply a named full-word patch from CODE_PATCHES (verified
        against the stock word; refuses unknown names/words and a
        double-apply). A patch is a list of (rom_off, stock_word, new_word)
        sites; all sites are verified before any is written (atomic).
        Returns the site list."""
        sites = CODE_PATCHES.get((self.rom.game, self.rom.region,
                                  self.rom.version))
        if not sites or name not in sites:
            raise RuntimeError(f"code-patch: {name!r} not defined for "
                               f"{self.rom.game}/{self.rom.version}")
        offs = sites[name]
        if isinstance(offs, tuple):
            offs = [offs]
        for off, stock, new in offs:
            cur = int.from_bytes(self.data[off:off + 4], "big")
            if cur == new:
                raise RuntimeError(f"code-patch {name}: already applied at "
                                   f"{off:#x}")
            if cur != stock:
                raise RuntimeError(f"code-patch {name}: word at {off:#x} is "
                                   f"{cur:#010x}, not the stock {stock:#010x}")
        for off, stock, new in offs:
            self.data[off:off + 4] = new.to_bytes(4, "big")
            self.changes.append(Change("code-patch", name=name, off=hex(off),
                                       old=hex(stock), new=hex(new)))
        return offs

    def relocate_file_table(self, new_off=None, blank_old=False):
        """Move the file table (entries copied verbatim) into free padding
        and repoint the code's location immediates (the ftloc lui/addiu
        halves). Data-only: nothing else in the ROM changes, and the old
        table bytes are left in place. Emulator mode only.

        17b `--blank-old`: also restore the padding bytes the moved table's
        copy is left in (_restore_old_table's rule), so a later append's
        trailing-padding scan sees the old window as free space."""
        if self.mode != "emulator":
            raise RuntimeError("relocate_file_table requires emulator mode")
        sites = CODE_PATCH_SITES.get((self.rom.game, self.rom.region,
                                      self.rom.version))
        if not sites:
            raise RuntimeError("no patch sites for this ROM")
        tsize = self.ft.count * 4
        home = self.ft.table_offset if new_off is None else new_off
        if home != self.ft.table_offset and (
                home < 0 or home + tsize > len(self.data)):
            raise RuntimeError("table home out of range")
        if new_off is None:
            home = self._padding_home(tsize)
        if home == self.ft.table_offset:
            raise RuntimeError("table already there")
        old_table, old_size = self.ft.table_offset, tsize
        self._write_table_at(home)
        self._patch_imm_pair(*sites["ftloc"], home, signed_lo=True)
        if blank_old:
            self._restore_old_table(old_table, old_size, home)
        self.new_table = home
        self.changes.append(Change("table-moved", old=hex(self.ft.table_offset),
                                   new=hex(home), size=tsize))
        return home

    def _write_table_at(self, new_table):
        for i, raw in enumerate(self.entries):
            o = new_table + i * 4
            self.data[o:o + 4] = raw.to_bytes(4, "big")
    def _fix_addr_pair(self, off: int, length: int, delta: int):
        h1 = int.from_bytes(self.data[off:off + 2], "big")
        h2 = int.from_bytes(self.data[off + length:off + length + 2], "big")
        val = (h1 << 16) + (h2 if h2 < 0x8000 else h2 - 0x10000)
        val += delta
        h1n = ((val + 0x8000) >> 16) & 0xFFFF
        h2n = (val - (h1n << 16)) & 0xFFFF
        self.data[off:off + 2] = h1n.to_bytes(2, "big")
        self.data[off + length:off + length + 2] = h2n.to_bytes(2, "big")

    def _check_growth_invariant(self, new_table):
        """Phase 14h: everything above the OLD file-table end must stay
        byte-identical to the input, except the file table itself (its new
        home, and a stale copy left there by an earlier build). Yields the
        ROM ranges that must be identical."""
        limit = self.growth_limit()
        tsize = len(self.entries) * 4
        skip = [(new_table, new_table + tsize)]
        if self.stock and self.ft.table_offset != self.stock[0]:
            skip.append((self.ft.table_offset, self.ft.table_offset + tsize))
        skip.sort()
        pos = limit
        for a, b in skip:
            if a > pos:
                yield pos, a
            pos = max(pos, b)
        if pos < len(self.data):
            yield pos, len(self.data)

    def _assert_growth_invariant(self, new_table):
        orig = self.rom.data
        for a, b in self._check_growth_invariant(new_table):
            if self.data[a:b] != orig[a:b]:
                j = next(k for k in range(b - a)
                         if self.data[a + k] != orig[a + k])
                raise RuntimeError(
                    f"growth invariant broken at {a + j:#x}: non-file data "
                    f"above the old file table ({self.growth_limit():#x}) "
                    f"changed - the ROM would black-screen")

    def _restore_old_table(self, old_table, old_size, new_table):
        """15n: once the table is written somewhere else, the copy the INPUT
        ROM left in the trailing padding is dead -- restore the padding bytes
        it sat in, so the build still matches the stock game byte for byte
        above the old table end (the Phase 14h growth invariant, which the
        out-audit checks for every build in roms/out).

        15l added this for the append path, where the table moves UP again
        past the previous copy. The splice path only zeroed the stale copy,
        which is wrong when the table moves BACK down to a lower home: with
        no files appended this phase (15n's face writes), the home returned
        to the stock padding start and the previous build's copy sat there as
        0x00 where the stock ROM has 0xFF. One rule for both paths."""
        if new_table == old_table:
            _tdbg(f"table stayed at {old_table:07X}: nothing to restore")
            return
        if old_table <= self.growth_limit():
            _tdbg(f"old copy {old_table:07X} is inside the file area (below "
                  f"the old table end {self.growth_limit():07X}): it becomes "
                  f"free file space, not padding")
            return
        end = min(old_table + old_size, len(self.data))
        # the INPUT's byte after the old copy: self.data[end] can already be
        # the new table itself when the new home sits right after the old one
        # (15u: 0x1FB9C70 -> 0x1FCCDD0), which would restore 00, not the FF
        # padding the stock game has there.
        pad = self.rom.data[end] if end < len(self.data) else 0xFF
        _tdbg(f"table moved {old_table:07X} -> {new_table:07X}: restoring the "
              f"dead copy {old_table:07X}-{end:07X} ({end - old_table} B) to "
              f"the padding byte {pad:02X}")
        if pad not in (0x00, 0xFF):
            _tdbg("  padding byte is not 00/FF - left as is")
            return
        # 17b: when the new home sits BELOW the old table and the two
        # footprints overlap (a table that grew less than the home moved
        # down: 0x1FB9E60 -> 0x1FA6B10 with 19706 entries), the old window
        # covers the TAIL of the new table the caller just wrote. Never
        # blank bytes that belong to the new copy.
        new_end = new_table + len(self.entries) * 4
        parts = []
        if new_table <= old_table and new_end >= end:
            _tdbg("  old window fully covered by the new table: nothing to "
                  "restore")
            return
        if old_table < new_end < end:
            parts.append((new_end, end))
        elif old_table < new_table < end:
            parts.append((old_table, new_table))
            if new_end < end:
                parts.append((new_end, end))
        else:
            parts.append((old_table, end))
        for a, b in parts:
            self.data[a:b] = bytes([pad]) * (b - a)

    def finish(self, out_path: str):
        if self.mode == "emulator" and self.splices:
            old_table, old_size = self.ft.table_offset, len(self.entries) * 4
            limit = self.growth_limit()
            end = self.file_area_end_low()   # 18b2: never the high top
            # 18b5 r9: splices of HIGH-area files (body tiles written by
            # --area high steps) grow the HIGH block: shift high data up
            # and shift high entries only; the old code spliced them
            # against the LOW end and corrupted every following entry.
            hi_sp = [s for s in self.splices
                     if s[0] >= self.HIGH_AREA_START]
            lo_total = sum(len(p) - o for s, o, p in self.splices
                           if s < self.HIGH_AREA_START)
            hi_total = sum(len(p) - o for s, o, p in hi_sp)
            total = lo_total + hi_total
            if end + lo_total > limit:
                raise RuntimeError(
                    f"needs {end + lo_total - limit} bytes more: file data "
                    f"would end {end + lo_total:#x}, the old file table ends "
                    f"{limit:#x} - free space first (compress files) or "
                    f"write fewer/shorter files")
            if hi_sp:
                htop = self._high_state()[0]
                if htop is None or htop + hi_total > self.high_growth_limit():
                    raise RuntimeError(
                        "high-area splice does not fit before the high "
                        "growth limit")
            if self.stock and self.ft.table_offset != self.stock[0]:
                o = self.ft.table_offset      # stale table copy in padding
                _tdbg(f"splices grow the file area by {total} B; clearing the "
                      f"input's table copy at {o:07X} ({len(self.entries)} "
                      f"entries) so the padding scan sees it as free")
                self.data[o:o + len(self.entries) * 4] = b"\x00" * (
                    len(self.entries) * 4)
            high_end = self._high_state()[0] or self.HIGH_AREA_START
            for start, oldlen, payload in sorted(self.splices, reverse=True):
                delta = len(payload) - oldlen
                start_rel = start - self.ft.first_file
                cap = self.HIGH_AREA_START - self.ft.first_file
                if start >= self.HIGH_AREA_START:
                    moved = bytes(self.data[start + oldlen:high_end])
                    self.data[start + oldlen + delta:high_end + delta] = moved
                    self.data[start:start + len(payload)] = payload
                    for e in range(len(self.entries)):
                        if (self.entries[e] & 0xFFFFFFFE) >= start_rel + oldlen\
                                and (self.entries[e] & 0xFFFFFFFE) >= cap:
                            self.entries[e] += delta
                    high_end += delta
                    continue
                moved = bytes(self.data[start + oldlen:end])
                self.data[start + oldlen + delta:end + delta] = moved
                self.data[start:start + len(payload)] = payload
                for e in range(len(self.entries)):
                    if ((self.entries[e] & 0xFFFFFFFE) >= start_rel + oldlen
                            and (self.entries[e] & 0xFFFFFFFE) < cap):
                        self.entries[e] += delta
                end += delta
            self.splices = []      # a second finish() must not re-apply them
            for o in range(end, limit):
                self.data[o] = 0  # old table bytes -> free file area
            _tdbg(f"file area ends {end:07X} after the shift, old table end "
                  f"{limit:07X}, entries {len(self.entries)}")
            if self.high_area_in_use():
                # 18b2: a 64 MB ROM with the high area in use keeps its
                # table at the current home (the 18r2 design: the table
                # grows IN PLACE at 0x1FA6B10, below the high start). A
                # trailing-padding scan would land the table INSIDE the
                # high file area and kill every later high append. The
                # splice path never adds entries, so the table still
                # fits its footprint; ftloc stays untouched.
                for i, raw in enumerate(self.entries):
                    o = self.ft.table_offset + i * 4
                    self.data[o:o + 4] = raw.to_bytes(4, "big")
                self.new_table = self.ft.table_offset
            else:
                new_table = self._find_table_home(len(self.entries) * 4)
                self._write_table_at(new_table)
                self._restore_old_table(old_table, old_size, new_table)
                sites = CODE_PATCH_SITES.get((self.rom.game, self.rom.region,
                                              self.rom.version))
                if sites:
                    # signed_lo: the code forms the address with lui +
                    # addiu, whose immediate is sign-extended (0x25C200 ->
                    # lo 0xC200 is negative); cf. relocate_file_table
                    self._patch_imm_pair(*sites["ftloc"], new_table,
                                         signed_lo=True)
                self.changes.append(Change("table-moved",
                                           old=hex(self.ft.table_offset),
                                           new=hex(new_table), delta=total))
                self._assert_growth_invariant(new_table)
        else:
            if not getattr(self, "new_table", None):
                for i, raw in enumerate(self.entries):
                    o = self.ft.table_offset + i * 4
                    self.data[o:o + 4] = raw.to_bytes(4, "big")
        for ftid, off_in_file, blob in self.deferred:
            base = self.ft.first_file + (self._loc(ftid) & 0xFFFFFFFE)
            self.data[base + off_in_file:base + off_in_file + len(blob)] = blob
            self.changes.append(Change("deferred", fid=ftid,
                                       at=hex(base + off_in_file),
                                       size=len(blob)))
        c1, c2 = crc.fix_checksums(self.data)
        self.changes.append(Change("checksums", c1=hex(c1), c2=hex(c2)))
        with open(out_path, "wb") as f:
            f.write(self.data)
        return out_path


# ---------------- wrestler copy with shared-file guard ----------------

CHAIN_KEYS = ("face_texture", "face_palette", "front_hair_texture",
              "facial_hair_texture", "facial_hair_palette",
              "face_accessory_texture", "face_accessory_palette")

# NoMercy appearance-record byte offsets
NM_APPEAR_OFF = {"FaceNumber": 29, "FrontHair": 32, "FacialHair": 33,
                 "MasksEtc": 34}

# every appearance byte by name (order = NM_COSTUME_FIELDS)
NM_APPEAR_IDX = {f: i for i, f in enumerate(NM_COSTUME_FIELDS)}


def apply_look(dstw, widx, donor_idx, skin_mode, face_number=None, rep=None,
               clear_fields=(), all_costumes=False):
    """Give wrestler `widx` the appearance record of `donor_idx` (same ROM,
    so the values need no remapping), except:
      FaceNumber  - the imported face wins (face_number is the index the
                    import wrote: the same one in ramp mode, a free one
                    when the 14q path had to redirect)
      Portrait    - always stays the target's
      SkinColor   - skin_mode: 'keep' | 'auto' (donor's value when a donor
                    was given) | an explicit int
    all_costumes (Phase 14r): every field this import SETS or CLEARS lands
    on all 4 records of the wrestler's select group, not just costume 1 -
    otherwise costumes 2-4 keep the host's hair and outfit (Goldberg's
    records 9-11 wore Undertaker's long hair and attire). Portrait is never
    propagated. Returns (new_record, changed_fields) and writes file 1."""
    rep = rep if rep is not None else []
    app = getattr(dstw, "_costume_now", None) or dstw.proj.costume_file()
    dw = dstw.proj.wrestlers[widx]
    dd = dstw.proj.wrestlers[donor_idx] if donor_idx is not None else None
    cur = app[dw.appearance * 38:(dw.appearance + 1) * 38]
    src = (app[dd.appearance * 38:(dd.appearance + 1) * 38] if dd
           else bytes(38))
    out = bytearray(cur)
    keep = {NM_APPEAR_IDX["FaceNumber"], NM_APPEAR_IDX["Portrait"],
            NM_APPEAR_IDX["SkinColor"]}
    touched = set()
    for i in range(38):
        if dd and i not in keep:
            out[i] = src[i]
            touched.add(i)
    fn = NM_APPEAR_IDX["FaceNumber"]
    if face_number is not None:
        touched.add(fn)
    out[fn] = face_number if face_number is not None else cur[fn]
    sk = NM_APPEAR_IDX["SkinColor"]
    if isinstance(skin_mode, int):
        out[sk] = skin_mode & 0xFF
        touched.add(sk)
    elif skin_mode == "auto" and donor_idx is not None:
        out[sk] = src[sk]          # else 'keep': leave the target's value
        touched.add(sk)
    for nmv in clear_fields:
        i = NM_APPEAR_IDX[nmv]
        out[i] = 0
        touched.add(i)
    changed = [(NM_COSTUME_FIELDS[i], cur[i], out[i])
               for i in range(38) if cur[i] != out[i]]
    newapp = bytearray(_swap_record(app, dw.appearance, bytes(out)))
    extra = 0
    if all_costumes:
        grp = sorted({dw.index - dw.index % 4 + k for k in range(4)})
        port = NM_APPEAR_IDX["Portrait"]
        for idx in grp:
            if idx >= len(dstw.proj.wrestlers) or idx == widx:
                continue
            w = dstw.proj.wrestlers[idx]
            base = w.appearance * 38
            rec = bytearray(newapp[base:base + 38])
            for i in sorted(touched):
                if i == port:
                    continue
                if rec[i] != out[i]:
                    changed.append((NM_COSTUME_FIELDS[i], rec[i], out[i]))
                    extra += 1
                rec[i] = out[i]
            newapp[base:base + 38] = rec
    ok = dstw.replace_file(1, bytes(newapp))
    dstw._costume_now = bytes(newapp)
    rep.append(f"  appearance #{dw.appearance} "
               + (f"<- donor #{donor_idx} (record {dd.appearance}) " if dd
                  else "(skin only) ")
               + (f"on all 4 costumes ({extra} more fields) "
                  if all_costumes else "")
               + f"{'ok' if ok else 'DID NOT FIT'}")
    for nm_f, a, b in changed:
        rep.append(f"      {nm_f:20s} {a:3d} -> {b:3d}")
    return bytes(out), changed


def set_appearance_fields(dstw, widx, values, rep=None):
    """Phase 14q: set appearance-record fields on EVERY record of the
    wrestler's select group (the 4 palette variants), writing the costume
    file once. `values` maps NM_APPEAR_IDX names to byte values. Reads the
    writer's CURRENT file 1 (dstw._costume_now) so an earlier apply_look in
    the same run is not reverted."""
    rep = rep if rep is not None else []
    app = getattr(dstw, "_costume_now", None) or dstw.proj.costume_file()
    dw = dstw.proj.wrestlers[widx]
    group = sorted({dw.index - dw.index % 4 + k for k in range(4)})
    out = bytearray(app)
    changed = []
    for idx in group:
        if idx >= len(dstw.proj.wrestlers):
            continue
        w = dstw.proj.wrestlers[idx]
        base = w.appearance * 38
        rec = bytearray(out[base:base + 38])
        for name, val in values.items():
            i = NM_APPEAR_IDX[name]
            if rec[i] != (val & 0xFF):
                changed.append((idx, w.appearance, name, rec[i], val & 0xFF))
            rec[i] = val & 0xFF
        out[base:base + 38] = rec
    ok = dstw.replace_file(1, bytes(out))
    dstw._costume_now = bytes(out)
    for idx, ap, name, a, b in changed:
        rep.append(f"      rec{idx:3d} appear#{ap:3d} {name:12s} "
                   f"{a:3d} -> {b:3d}")
    rep.append(f"  appearance fields on records {group}: "
               f"{'ok' if ok else 'DID NOT FIT'}")
    return changed, ok


def build_ref_map(proj):
    """FTID -> set of wrestler-record indices referencing it (all slots
    and costumes in the target ROM)."""
    refs = {}
    for w in proj.wrestlers:
        ids = set()
        for attr in ("moveset", "params"):
            v = getattr(w, attr, None)
            if v:
                ids.add(v)
        ch = proj.chain(w)
        for k in CHAIN_KEYS:
            v = ch.get(k)
            if isinstance(v, int):
                ids.add(v)
        for x in ids:
            refs.setdefault(x, set()).add(w.index)
    return refs


def _code_referenced(dstw, fid, limit=None):
    """True if the 16-bit BE FTID appears anywhere in the code/data
    region (before FirstFile): tables/immediates reference it directly,
    so it is NOT a free slot."""
    pat = fid.to_bytes(2, "big")
    end = limit or dstw.ft.first_file
    pos = 0
    while True:
        i = dstw.data.find(pat, pos, end)
        if i == -1:
            return False
        if i % 2 == 0:
            return True
        pos = i + 1


# MIPS opcodes whose 16-bit immediate can carry an FTID
_IMM_OPS = (0x08, 0x09, 0x0A, 0x0B, 0x0C, 0x0D, 0x0E, 0x0F, 0x20, 0x21,
            0x22, 0x23, 0x24, 0x25, 0x26, 0x27, 0x28, 0x29, 0x2A, 0x2B,
            0x2C, 0x2D, 0x2E, 0x2F)


def rule_table_offsets(proj):
    """Halfword offsets that are appearance rule-table entries (6a/6b).
    A reference sitting on one IS the lookup table itself, not a code
    reference; the file's real users are the records whose index maps
    to that entry (build_ref_map via the table-aware chain)."""
    cache = getattr(proj, "_rule_offs_cache", None)
    if cache is not None:
        return cache
    tt = getattr(proj, "rule_tables", None)
    offs = set()
    if tt:
        for name, (off, cnt, kind) in tt.items():
            step = 8 if kind in ("u16s8", "u32") else 2
            for n in range(cnt):
                offs.add(off + n * step)
    proj._rule_offs_cache = offs
    return offs


def code_refs(proj, fid):
    """Genuine code/data references to FTID `fid` in the code/data
    region: (offset, kind) with kind 'insn' (lui/addiu/ori... immediate)
    or 'table' (data word, not part of a base+index enumeration run).
    Enumeration runs (arithmetic +-2 neighbours, stride 1/2) and the
    appearance rule tables themselves are ignored."""
    data = proj.rom.data
    end = proj.filetable.first_file
    roffs = rule_table_offsets(proj)
    pat = fid.to_bytes(2, "big")
    out, pos = [], 0
    while True:
        i = data.find(pat, pos, end)
        if i == -1:
            break
        pos = i + 1
        if i + 2 > end:
            continue
        if i in roffs:
            continue  # appearance rule-table entry (6b)
        v = fid
        a, b = i - 2, i + 2
        if (a >= 0 and b + 2 <= end and
                int.from_bytes(data[a:a + 2], "big") == v - 1 and
                int.from_bytes(data[b:b + 2], "big") == v + 1):
            continue  # stride-1 enumeration run
        if (a >= 0 and b + 2 <= end and
                int.from_bytes(data[a:a + 2], "big") == v - 2 and
                int.from_bytes(data[b:b + 2], "big") == v + 2):
            continue  # stride-2 enumeration run (face/hair pairs)
        w = i if i % 4 == 0 else i - 2
        word = int.from_bytes(data[w:w + 4], "big")
        if (word >> 26) in _IMM_OPS and (w + 4 <= end):
            out.append((w, "insn"))
        else:
            out.append((i, "table"))
    return out


TATTOO_BASE = 0x2B15  # Tattoo index k -> 4 files (DESIGN 6a, medium conf)


def owned_files(proj, rec_index):
    """All FTIDs reachable from one wrestler's select group (4 records).
    Returns {fid: (class, users)} class OWNED/SHARED/CODE."""
    group = {rec_index - rec_index % 4 + k for k in range(4)}
    refs = build_ref_map(proj)
    fids = {}

    def add(fid, what):
        if fid and fid <= proj.filetable.count:
            fids.setdefault(fid, set()).add(what)

    for w in proj.wrestlers:
        if w.index not in group:
            continue
        add(w.moveset, "moveset")
        add(w.params, "params")
        ch = proj.chain(w)
        for k in CHAIN_KEYS:
            if isinstance(ch.get(k), int):
                add(ch[k], k)
        rec = proj.costume_file()[w.appearance * 38:(w.appearance + 1) * 38]
        tattoo = rec[14]  # Tattoo field
        if tattoo:
            for j in range(4):
                add(TATTOO_BASE + 4 * tattoo + j, f"tattoo[{tattoo}]")
    out = {}
    for fid, whats in fids.items():
        users = refs.get(fid, set())
        cr = code_refs(proj, fid)
        if cr:
            cls = "CODE"
        elif users - group:
            cls = "SHARED"
        else:
            cls = "OWNED"
        out[fid] = (cls, whats, users, cr)
    return out


def print_owned(proj, rec_index):
    lines = [f"{'FTID':>6} {'class':7} {'what':36} users(code)"]
    for fid, (cls, whats, users, cr) in sorted(
            owned_files(proj, rec_index).items()):
        u = ",".join(str(x) for x in sorted(users))
        if len(users) > 6:
            u = ",".join(str(x) for x in sorted(users)[:6]) + \
                f",..({len(users)})"
        c = ",".join(f"{o:05X}:{k}" for o, k in cr[:4])
        lines.append(f"{fid:06X} {cls:7} {','.join(sorted(whats))[:36]:36} "
                     f"[{u}]{' ' + c if c else ''}")
    return lines


def _free_fid(dstw, refs, need, lo=0x1F0, hi=None):
    """Free FTID in the moveset/params block with room for `need`
    compressed bytes AND no code/data references."""
    hi = hi or min(dstw.ft.count, 0x4C02)
    for fid in range(lo, hi + 1):
        if fid in refs:
            continue
        if _code_referenced(dstw, fid):
            continue
        if dstw.extent(fid) >= need and dstw._loc(fid) != (
                dstw.ft.table_offset - dstw.ft.first_file):
            return fid
    return None


def _pair_shape_ok(dstw, key, cand, cand2):
    """Redirect target must be a real texture/palette pair (by file
    shape), not just unreferenced space."""
    def shape(fid, want_tex):
        if fid is None or fid > dstw.ft.count:
            return False
        d = dstw.ft.read(fid)
        return (len(d) == 2056 and d[:2] == b"\x1f\x3f") if want_tex \
            else len(d) in (32, 512, 1024, 2048)
    if key == "face_texture":
        return shape(cand, True) and shape(cand2, False)
    if key == "front_hair_texture":
        return shape(cand, True)
    return True


def put_file(dstw, src, refs, di, key, sfid, dfid, rep,
             appear_field=None, base=None, pair_off=None, redirects=None,
             sfid2=None, dfid2=None, data=None, data2=None):
    """Write one source file into the target's slot for it, honouring the
    shared-file guard: an OWNED slot is overwritten in place; a SHARED slot
    is redirected to a free index of the appearance-indexed run (face/hair,
    via appear_field/base/pair_off) or to a free FTID (moves/params).
    Used by copy_wrestler and by the Revenge face import.
    sfid2/dfid2 name an explicit companion file (a cross-game face palette,
    whose FTID does not follow the target's tex-1 rule).
    data/data2 override the payload that gets written (Phase 14f: the
    quantized face and its 12-entry palette)."""
    dt_d = (dstw.proj.locations.wrestler_defs or
            dstw.proj.wrestler_info.get("wrestler_defs"))
    redirects = redirects if redirects is not None else {}
    if not sfid or not dfid:
        return
    data = src.read_file(sfid) if data is None else data
    # compressed payload size is what must fit an extent
    enc = dstw._enc(dfid) if dfid <= dstw.ft.count else True
    comp = lzss.encode(data)
    comp = comp + b"\x00" if len(comp) % 2 else comp
    comp_o = lzss.encode(data, optimal=True)
    comp_o = comp_o + b"\x00" if len(comp_o) % 2 else comp_o
    need = min(len(comp), len(comp_o)) if enc else len(data)
    users = refs.get(dfid, set()) - {di}
    if dfid2:
        users |= refs.get(dfid2, set()) - {di}
    if not users:
        ok = dstw.replace_file(dfid, data)
        if dfid2:
            ok &= dstw.replace_file(dfid2, src.read_file(sfid2)
                                    if data2 is None else data2)
        rep.append(f"  {key:24s} {sfid:04X} -> {dfid:04X} "
                   f"{'ok' if ok else 'DID NOT FIT'}"
                   + (f" + palette {sfid2:04X} -> {dfid2:04X}" if dfid2 else ""))
        if ok:
            return
        if appear_field is None:
            return
        rep.append(f"  {key:24s} own slot too small; looking for a free "
                   f"index in the run")
    if appear_field is not None:
        # appearance-indexed run: pick a free index k
        step = 2 if pair_off else 1
        second = sfid2 if sfid2 is not None else (sfid + pair_off if pair_off
                                                  else None)
        if data2 is None:
            data2 = src.read_file(second) if second is not None else None
        if data2 is not None:
            c2 = lzss.encode(data2)
            c2 = c2 + b"\x00" if len(c2) % 2 else c2
            c2o = lzss.encode(data2, optimal=True)
            c2o = c2o + b"\x00" if len(c2o) % 2 else c2o
            need2 = min(len(c2), len(c2o)) if enc else len(data2)
        else:
            need2 = 0
        for k in range(0, 200):
            cand = base + step * k
            cand2 = cand + pair_off if pair_off else None
            if cand in refs or (cand2 in refs if cand2 else False):
                continue
            if not _pair_shape_ok(dstw, key, cand, cand2):
                continue
            # runs (face/hair) bleed into code-referenced skin/body
            # vocabulary: a candidate must have NO genuine code/data refs
            # (same test replace_wrestler's owned() uses: enumeration runs
            # and the appearance rule tables do not count)
            if code_refs(dstw.proj, cand) or (
                    cand2 and code_refs(dstw.proj, cand2)):
                continue
            if (dstw.extent(cand) >= need and
                    (not cand2 or dstw.extent(cand2) >= need2)):
                redirects[appear_field] = k
                refs.setdefault(cand, set()).add(di)
                if cand2:
                    refs.setdefault(cand2, set()).add(di)
                ok = dstw.replace_file(cand, data)
                if cand2 and data2 is not None:
                    ok &= dstw.replace_file(cand2, data2)
                rep.append(f"  {key:24s} {sfid:04X} -> {cand:04X} "
                           f"REDIRECTED ({'was shared by ' + str(len(users)) + ' recs' if users else 'own slot too small'}"
                           f"); byte {appear_field}={k} "
                           f"{'ok' if ok else 'DID NOT FIT'}")
                return
        rep.append(f"  {key:24s} {dfid:04X} SHARED, NOT WRITTEN "
                   f"(used by {len(users)} other records; no free index)")
        return
    fid = _free_fid(dstw, refs, need)
    if fid:
        refs.setdefault(fid, set()).add(di)
        ok = dstw.replace_file(fid, data)
        off = 0x0A if key == "moveset_file" else 0x0C
        dstw.data[dt_d + di * 20 + off:
                  dt_d + di * 20 + off + 2] = fid.to_bytes(2, "big")
        rep.append(f"  {key:24s} {sfid:04X} -> {fid:04X} REDIRECTED "
                   f"(was shared by {len(users)} recs) "
                   f"{'ok' if ok else 'DID NOT FIT'}")
    else:
        rep.append(f"  {key:24s} {dfid:04X} SHARED, NOT WRITTEN "
                   f"(used by {len(users)} other records; no free FTID)")


def alloc_face_slot(dstw, refs, di, base, need_tex, need_pal, taken=(),
                    pair_off=-1):
    """A free appearance-indexed face pair for an extra head (15c): FaceNumber
    k lives at base+2k (texture) and base+2k+pair_off (palette) - the same run
    put_file redirects into, with the same shape / code-reference / extent
    tests. Marks the pair used by record `di` and returns
    (k, texture FTID, palette FTID), or (None, None, None) if there is none."""
    for k in range(0, 200):
        if k in taken:
            continue
        cand = base + 2 * k
        cand2 = cand + pair_off
        if cand in refs or cand2 in refs:
            continue
        if not _pair_shape_ok(dstw, "face_texture", cand, cand2):
            continue
        if code_refs(dstw.proj, cand) or code_refs(dstw.proj, cand2):
            continue
        if dstw.extent(cand) >= need_tex and dstw.extent(cand2) >= need_pal:
            refs.setdefault(cand, set()).add(di)
            refs.setdefault(cand2, set()).add(di)
            return k, cand, cand2
    return None, None, None


def write_names(dstw, name_edits, truncate_names, rep):
    """name_edits: [(AkiText entry index, new string, label)] into file 2.
    Preferred path: edit ONLY those entries (edit_akitext) so the new
    strings get full length while every other string keeps its exact bytes
    and position; falls back to in-place truncation when the edited archive
    does not fit (recomp-safe)."""
    names = bytearray(dstw.proj.read_file(FTID_NM["default_names"]))
    edits = {idx: new for idx, new, label in name_edits if new}
    edited = edit_akitext(bytes(names), edits)
    if not truncate_names and dstw.replace_file(FTID_NM["default_names"],
                                                edited):
        rep.append("  names file 2  edited in place ("
                   + ", ".join(f"{lab}='{s}'" for _, s, lab in name_edits
                               if s)
                   + f"; {len(edited)} B)")
        return True
    ptrs = sorted({int.from_bytes(names[i * 2:i * 2 + 2], "big")
                   for i in range((int.from_bytes(names[0:2], "big")) // 2)
                   if int.from_bytes(names[i * 2:i * 2 + 2], "big")})
    for str_idx, new, label in name_edits:
        if not new:
            continue
        ptr = struct.unpack_from(">H", names, str_idx * 2)[0]
        if ptr == 0:
            rep.append(f"  name[{label}]  no target entry -- skipped")
            continue
        nxt = next((p for p in ptrs if p > ptr), len(names))
        room = nxt - ptr - 1  # keep the terminating NUL inside room
        enc = new.encode("shift_jis", "replace")
        trunc = ""
        if len(enc) > room:
            enc = enc[:room]
            trunc = " (truncated)"
        names[ptr:ptr + len(enc) + 1] = enc + b"\x00"
        rep.append(f"  name[{label}]  '{new}' written{trunc}")
    ok = dstw.replace_file(FTID_NM["default_names"], bytes(names))
    rep.append(f"  names file 2  in-place {'ok' if ok else 'DID NOT FIT'}")
    return ok


def copy_wrestler(dstw, src, si, di, pieces=None):
    """Copy src wrestler si into dst record di (dstw's ROM).
    pieces: subset of {fields, moves, params, face, hair, appearance};
    None = all. Returns report lines. Same-ROM -> pointer mode."""
    all_p = pieces is None
    P = pieces or {"fields", "moves", "params", "face", "hair", "appearance"}
    rep = []
    sw, dw = src.wrestlers[si], dstw.proj.wrestlers[di]
    same = (os.path.abspath(src.rom.path) == os.path.abspath(dstw.rom.path))
    dt_d = (dstw.proj.locations.wrestler_defs or
            dstw.proj.wrestler_info.get("wrestler_defs"))
    if same:
        dt_s = (src.locations.wrestler_defs or
                src.wrestler_info.get("wrestler_defs"))
        blob = bytearray(src.rom.read(dt_s + si * 20, 20))
        blob[0:2] = dw.id4.to_bytes(2, "big")   # keep target identity
        blob[2:4] = dw.id2.to_bytes(2, "big")
        blob[16:18] = dw.profile.to_bytes(2, "big")  # keep target name
        dstw.write_rom_bytes(dt_d + di * 20, bytes(blob), tag="def-pointer")
        rep.append(f"pointer mode (same ROM): record {di} now references "
                   f"source FTIDs moves={sw.moveset:04X} params={sw.params:04X} "
                   f"appear={sw.appearance}; no file changes")
        return rep

    refs = build_ref_map(dstw.proj)
    sch, dch = src.chain(sw), dstw.proj.chain(dw)
    src_appear = src.costume_file()[sw.appearance * 38:(sw.appearance + 1) * 38]
    redirects = {}          # appearance byte name -> new index k

    def shared(fid):
        users = refs.get(fid, set()) - {di}
        return users

    def put(key, sfid, dfid, appear_field=None, base=None, pair_off=None):
        put_file(dstw, src, refs, di, key, sfid, dfid, rep,
                 appear_field=appear_field, base=base, pair_off=pair_off,
                 redirects=redirects)

    def _ms_size(p):
        fids = [getattr(w, "moveset", 0) for w in p.wrestlers[:40]]
        ds = [len(p.read_file(f)) for f in fids if f and f <= p.filetable.count]
        return max(set(ds), key=ds.count) if ds else 0
    if "params" in P and not same:
        rep.append("  params_file              NOT PORTABLE cross-game: "
                   "params bind to the moveset/grapple style of their own "
                   "ROM (emulator-confirmed) -- skipped")
        P = P - {"params"}
    if "moves" in P and _ms_size(src) != _ms_size(dstw.proj):
        rep.append(f"  moveset_file             NOT PORTABLE: src moveset "
                   f"{_ms_size(src)}B vs dst {_ms_size(dstw.proj)}B "
                   f"(different format) -- skipped")
        P = P - {"moves"}

    if "moves" in P:
        put("moveset_file", sch.get("moveset_file"), dch.get("moveset_file"))
    if "params" in P:
        put("params_file", sch.get("params_file"), dch.get("params_file"))
    if "face" in P:
        put("face_texture", sch.get("face_texture"), dch.get("face_texture"),
            "FaceNumber", 0x1D73, pair_off=-1)
    if "hair" in P:
        put("front_hair_texture", sch.get("front_hair_texture"),
            dch.get("front_hair_texture"), "FrontHair", 0x1F09)
        put("facial_hair_texture", sch.get("facial_hair_texture"),
            dch.get("facial_hair_texture"), "FacialHair", 0x1F6F, pair_off=+1)
        put("face_accessory_palette", sch.get("face_accessory_palette"),
            dch.get("face_accessory_palette"), "MasksEtc", 0x264F, pair_off=+1)

    # appearance record: full source record when 'appearance' is a piece;
    # otherwise only redirect index bytes into the existing dst record.
    if "appearance" in P or redirects:
        cross = not same
        if "appearance" in P and not cross:
            final_rec = bytearray(src_appear)
        elif "appearance" in P and cross:
            # item indices (BodyType/HeadShape/HairType/attire items) are
            # per-game vocabularies: keep the TARGET's values; copy only
            # color/skin indices (shared palette vocabulary).
            final_rec = bytearray(dstw.proj.costume_file()[
                dw.appearance * 38:(dw.appearance + 1) * 38])
            kept = []
            for i, fld in enumerate(NM_COSTUME_FIELDS):
                if fld == "SkinColor" or fld.endswith("Color") or \
                        fld.endswith("Color1") or fld.endswith("Color2"):
                    final_rec[i] = src_appear[i]
                elif final_rec[i] != src_appear[i]:
                    kept.append(fld)
            rep.append(f"  appearance: kept target item indices "
                       f"({len(kept)} fields: {', '.join(kept[:8])}"
                       f"{'...' if len(kept) > 8 else ''}); colors copied")
        else:
            final_rec = bytearray(dstw.proj.costume_file()[
                dw.appearance * 38:(dw.appearance + 1) * 38])
        for fld, k in redirects.items():
            final_rec[NM_APPEAR_OFF[fld]] = k
        ok = dstw.replace_file(1, _swap_record(
            dstw.proj.costume_file(), dw.appearance, bytes(final_rec)))
        rep.append(f"  appearance record #{dw.appearance} "
                   f"{'ok' if ok else 'DID NOT FIT'}"
                   + (f" (redirected bytes: {redirects})" if redirects else ""))
    if "fields" in P:
        dt_s = (src.locations.wrestler_defs or
                src.wrestler_info["wrestler_defs"])
        dstw.write_rom_bytes(dt_d + di * 20 + 4,
                             bytes(src.rom.read(dt_s + si * 20 + 4, 6)),
                             tag="def-fields")
        rep.append("  def fields (theme/video/height/weight) copied")
    return rep


def _swap_record(costume_file, idx, rec38):
    content = bytearray(costume_file)
    content[idx * 38:(idx + 1) * 38] = rec38
    return bytes(content)


# ---------------- Phase 5: whole-wrestler replace ----------------

def _render_tex(proj, fid, pal_fid=None):
    """Decode a texture (with its palette) to an RGBA image."""
    from . import textures
    try:
        d = proj.read_file(fid)
    except Exception:
        return None
    pal = []
    bpp = 8
    if pal_fid:
        try:
            pd = proj.read_file(pal_fid)
        except Exception:
            pd = b""
        bpp = 4 if len(pd) <= 64 else 8
        pal = textures.palette_from_raw(pd, bpp)
    try:
        w, h = d[0] + 1, d[1] + 1
        if len(d) >= 8 + w * h:
            w, h, px, _ = textures.parse_ci8(d)
            bpp = 8
        else:
            w, h, px, _ = textures.parse_ci4(d)
            bpp = 4
        if not pal:
            pal = textures.palette_from_raw(d[:2 * (1 << bpp)], bpp)
        return textures.render_indexed(w, h, px, pal)
    except Exception:
        return None


def _img_dist(a, b):
    if a is None or b is None or a.size != b.size:
        return None
    pa, pb = a.load(), b.load()
    w, h = a.size
    s = 0
    for y in range(h):
        for x in range(w):
            ca, cb = pa[x, y], pb[x, y]
            s += abs(ca[0] - cb[0]) + abs(ca[1] - cb[1]) + abs(ca[2] - cb[2])
    return s / (w * h)


def _closest_index(src_proj, sfid, sfid2, dst_proj, base, step, hi,
                   pal_off=None, owned_ok=None, base_fn=None):
    """Closest existing target-game texture (optionally + paired palette)
    to the source image(s). Returns (index, distance). With owned_ok,
    indices whose texture the target group owns are preferred (exact
    write possible); fall back to any index if none match. base_fn(k)
    overrides base+step*k (table-driven vocabularies)."""
    sim = _render_tex(src_proj, sfid, sfid2)
    sraw = src_proj.read_file(sfid)

    def scan(prefer_owned):
        best, bestd = None, None
        for k in range(0, hi + 1):
            t = base_fn(k) if base_fn else base + step * k
            if prefer_owned and not owned_ok(t):
                continue
            t2 = t + pal_off if pal_off else None
            m = (_render_tex(dst_proj, t, t2) if pal_off
                 else _render_tex(dst_proj, t))
            d = _img_dist(sim, m) if sim is not None and m is not None else None
            if d is None:
                try:
                    r2 = dst_proj.read_file(t)
                except Exception:
                    continue
                if len(r2) != len(sraw):
                    continue
                d = sum(abs(a - b) for a, b in zip(sraw, r2)) / len(sraw)
            if bestd is None or d < bestd:
                best, bestd = k, d
        return best, bestd

    if owned_ok:
        best, bestd = scan(True)
        if best is not None:
            return best, bestd
    return scan(False)


def set_portrait(dstw, widx, tex_bytes):
    """Write a portrait for the wrestler group of record widx: the
    group's own slot if no other record uses it, else a free index
    (records repointed), else report."""
    proj = dstw.proj
    base = proj.portrait_base()
    if not base:
        return ["  portrait: portrait base not located in this ROM"]
    if tex_info(tex_bytes) is None:
        return ["  portrait: data is not a stock TEX texture"]
    group = {widx - widx % 4 + k for k in range(4)}
    app = proj.costume_file()
    recs = [w for w in proj.wrestlers if w.index in group]
    vals = {app[w.appearance * 38 + 37] for w in recs}
    other = {app[w.appearance * 38 + 37] for w in proj.wrestlers
             if w.index not in group}
    if vals and not (vals & other):
        tgt = sorted(vals)
        ok = all(dstw.replace_file(base + v, tex_bytes) for v in tgt)
        return [f"  portrait: wrote the wrestler's own slot(s) {tgt} "
                f"(FTID {', '.join(f'{base + v:04X}' for v in tgt)})"
                f" {'ok' if ok else 'DID NOT FIT'}"]
    used = {app[w.appearance * 38 + 37] for w in proj.wrestlers}
    free = next((f for f in range(256)
                 if f not in used and base + f < proj.filetable.count),
                None)
    if free is None:
        return ["  portrait: slots are used by others and no free index"]
    if not dstw.replace_file(base + free, tex_bytes):
        return [f"  portrait: free index {free} file did not fit"]
    dacc = bytearray(app)
    for w in recs:
        dacc[w.appearance * 38 + 37] = free
    dstw.replace_file(1, bytes(dacc))
    return [f"  portrait: own slots used by others; used free index "
            f"{free} (FTID {base + free:04X}), repointed 4 records"]


def replace_wrestler(dstw, src, si, di, use_lookalike=False,
                     truncate_names=False):
    """Whole-wrestler replace: src group -> dst group (4 costumes each,
    src costume k -> dst costume k, last repeated). OWNED files are
    overwritten in place; SHARED/CODE pieces are approximated by the
    closest existing target file (record index repointed)."""
    rep = []
    sg, dg = si - si % 4, di - di % 4
    group = {dg + k for k in range(4)}
    refs = build_ref_map(dstw.proj)
    dt_d = (dstw.proj.locations.wrestler_defs or
            dstw.proj.wrestler_info.get("wrestler_defs"))
    dt_s = (src.locations.wrestler_defs or
            src.wrestler_info.get("wrestler_defs"))
    B = FTID_NM

    def owned(fid):
        if not fid or fid > dstw.proj.filetable.count:
            return False
        if code_refs(dstw.proj, fid):
            return False
        return refs.get(fid, set()) <= group

    # vocabulary bounds from the target's own records
    dapp = dstw.proj.costume_file()
    mx = {"FaceNumber": 0, "FrontHair": 0, "FacialHair": 0, "MasksEtc": 0}
    used_idx = {f: set() for f in NM_APPEAR_OFF}
    for i in range(0, len(dapp) - 38, 38):
        for fld, off in NM_APPEAR_OFF.items():
            mx[fld] = max(mx[fld], dapp[i + off])
            used_idx[fld].add(dapp[i + off])

    # 6b: the game's own index->FTID tables
    from .wrestlers import table_get
    tables = dstw.proj.rule_tables
    tdata = dstw.proj.rom.data
    mx_fid = dstw.proj.filetable.count
    RULE = {"FaceNumber": "face", "FrontHair": "front_hair",
            "FacialHair": "facial_hair", "MasksEtc": "mask"}

    def entry_base(fld, n):
        v = (table_get(tables, tdata, RULE[fld], n, mx_fid)
             if tables else None)
        if v is None:
            v = {"FaceNumber": B["face_palette"] + 2 * n,
                 "FrontHair": B["front_hair_texture"] + n,
                 "FacialHair": B["facial_hair_texture"] + 2 * n,
                 "MasksEtc": B["face_accessory_texture"] + 2 * n}[fld]
        return v

    def free_index(fld):
        cnt = tables[RULE[fld]][1] if tables else mx[fld] + 1
        for n in range(cnt):
            if n in used_idx[fld]:
                continue
            v = entry_base(fld, n)
            fids = [v] if fld == "FrontHair" else [v, v + 1]
            if any(f > mx_fid or f in refs or code_refs(dstw.proj, f)
                   for f in fids):
                continue
            return n
        return None

    # 7.0: costumes sharing the same source files share ONE free index
    shared_idx = {}

    def _ms_size(p):
        fids = [getattr(w, "moveset", 0) for w in p.wrestlers[:40]]
        ds = [len(p.read_file(f)) for f in fids if f and f <= p.filetable.count]
        return max(set(ds), key=ds.count) if ds else 0

    portable = _ms_size(src) == _ms_size(dstw.proj)
    if not portable:
        rep.append(f"  moveset+params  NOT PORTABLE: src moveset {_ms_size(src)}B"
                   f" vs dst {_ms_size(dstw.proj)}B -- skipped")

    sapp = src.costume_file()
    dacc = bytearray(dapp)            # accumulate all 4 appearance edits
    names = bytearray(dstw.proj.read_file(B["default_names"]))
    name_edits = []

    # 7e: ground truth is OPT-IN (--use_target_lookalike); default OFF.
    gt = None
    if use_lookalike:
        s_txt = AkiText(src.read_file(B["default_names"]))
        d_txt = AkiText(dstw.proj.read_file(B["default_names"]))
        s_long = s_txt.get(src.wrestlers[sg].profile)
        s_short = s_txt.get(src.wrestlers[sg].profile + 1)
        if s_long:
            for w in dstw.proj.wrestlers:
                if (d_txt.get(w.profile) or "") == s_long and \
                        (d_txt.get(w.profile + 1) or "") == (s_short
                                                             or s_long):
                    gt = w.index - w.index % 4
                    break
        if gt is not None:
            rep.append(f"  ground truth: target ROM has '{s_long}' at group "
                       f"{gt // 4}; using its stock appearance bytes")

    for k in range(4):
        s_i, d_i = sg + min(k, 3), dg + k
        sw, dw = src.wrestlers[s_i], dstw.proj.wrestlers[d_i]
        sch, dch = src.chain(sw), dstw.proj.chain(dw)
        srec = bytearray(sapp[sw.appearance * 38:(sw.appearance + 1) * 38])
        drec = bytearray(dapp[dw.appearance * 38:(dw.appearance + 1) * 38])
        rep.append(f" -- costume {k}: src rec{s_i} -> dst rec{d_i}")

        # def fields (keep identity/name indices/appearance pointer)
        dstw.write_rom_bytes(dt_d + d_i * 20 + 4,
                             bytes(src.rom.read(dt_s + s_i * 20 + 4, 6)),
                             tag="def-fields")

        if gt is not None:
            gw = dstw.proj.wrestlers[gt + k]
            g_rec = dapp[gw.appearance * 38:(gw.appearance + 1) * 38]
            drec = bytearray(g_rec)
            dacc[dw.appearance * 38:(dw.appearance + 1) * 38] = drec
            rep.append(f"  appearance    stock ground truth (face {g_rec[29]},"
                       f" hair {g_rec[30]}, fringe {g_rec[32]}, body "
                       f"{g_rec[0]}, head {g_rec[28]}, portrait {g_rec[37]})")
            continue

        # face pair (6b): exclusive index -> exact in place (pal too);
        # else free index -> exact there; else closest approximation
        n_d = drec[NM_APPEAR_OFF["FaceNumber"]]
        pal_d, tex_d = entry_base("FaceNumber", n_d), None
        tex_d = pal_d + 1
        if owned(pal_d) and owned(tex_d):
            okp = dstw.replace_file(pal_d, src.read_file(sch["face_palette"]))
            okt = dstw.replace_file(tex_d, src.read_file(sch["face_texture"]))
            rep.append(f"  face          exact in place (index {n_d}) "
                       f"pal {pal_d:04X} tex {tex_d:04X} "
                       f"{'ok' if okp and okt else 'DID NOT FIT'}")
        else:
            n_f = shared_idx.get(("face", sch["face_palette"]))
            if n_f is not None:
                drec[NM_APPEAR_OFF["FaceNumber"]] = n_f
                rep.append(f"  face          shared index {n_f} "
                           f"(same files as earlier costume)")
            else:
                n_f = free_index("FaceNumber")
                if n_f is not None:
                    pal_f = entry_base("FaceNumber", n_f)
                    okp = dstw.replace_file(pal_f,
                                            src.read_file(sch["face_palette"]))
                    okt = dstw.replace_file(pal_f + 1,
                                           src.read_file(sch["face_texture"]))
                    drec[NM_APPEAR_OFF["FaceNumber"]] = n_f
                    used_idx["FaceNumber"].add(n_f)
                    shared_idx[("face", sch["face_palette"])] = n_f
                    rep.append(f"  face          exact via free index {n_f} "
                               f"pal {pal_f:04X} tex {pal_f + 1:04X} "
                               f"{'ok' if okp and okt else 'DID NOT FIT'}")
                else:
                    kbest, dist = _closest_index(src, sch["face_texture"],
                                                 sch["face_palette"],
                                                 dstw.proj, B["face_texture"],
                                                 2, mx["FaceNumber"],
                                                 pal_off=-1, owned_ok=owned)
                    tf = (B["face_texture"] + 2 * kbest
                          if kbest is not None else None)
                    if tf is None:
                        rep.append("  face  no comparable target file "
                                   "-- index kept")
                    elif owned(tf):
                        ok = dstw.replace_file(
                            tf, src.read_file(sch["face_texture"]))
                        rep.append(f"  face  approximated with index {kbest} "
                                   f"(tex written {tf:04X}, "
                                   f"{'ok' if ok else 'DID NOT FIT'})")
                    else:
                        rep.append(f"  face  approximated with index {kbest} "
                                   f"(dist {dist:.0f})")
                    if kbest is not None:
                        drec[NM_APPEAR_OFF["FaceNumber"]] = kbest

        # front hair (6b): exclusive -> exact in place; else free index;
        # else closest. 7b: skip entirely if the source hair style has
        # no fringe part.
        n_d = drec[NM_APPEAR_OFF["FrontHair"]]
        f_d = entry_base("FrontHair", n_d)
        s_hair = srec[30]
        # 7f: the game's fringe gate (NM 0x1B57C) reads the style's
        # 12-byte struct slot 4 (built-in Face mesh FTID) via the
        # pointer table: fringe texture is used only when slot 4 == 0.
        fringe_less = False
        sst = (src.rule_tables or {}).get("hair_struct")
        if sst and s_hair < sst[1]:
            sptr = struct.unpack_from(">I", src.rom.data,
                                      sst[0] + s_hair * 4)[0]
            if 0x80000000 <= sptr < 0x81000000:
                fringe_less = struct.unpack_from(
                    ">H", src.rom.data,
                    (sptr & 0x0FFFFFFF) + 0xC00 + 8)[0] != 0
        if fringe_less:
            rep.append(f"  front_hair    skipped: hair style {s_hair} has "
                       "no fringe part")
        elif owned(f_d):
            ok = dstw.replace_file(f_d, src.read_file(sch["front_hair_texture"]))
            rep.append(f"  front_hair    exact in place (index {n_d}) "
                       f"{f_d:04X} {'ok' if ok else 'DID NOT FIT'}")
        else:
            n_f = shared_idx.get(("front", sch["front_hair_texture"]))
            if n_f is not None:
                drec[NM_APPEAR_OFF["FrontHair"]] = n_f
                rep.append(f"  front_hair    shared index {n_f} "
                           f"(same files as earlier costume)")
            else:
                n_f = free_index("FrontHair")
                if n_f is not None:
                    f_f = entry_base("FrontHair", n_f)
                    ok = dstw.replace_file(
                        f_f, src.read_file(sch["front_hair_texture"]))
                    drec[NM_APPEAR_OFF["FrontHair"]] = n_f
                    used_idx["FrontHair"].add(n_f)
                    shared_idx[("front", sch["front_hair_texture"])] = n_f
                    rep.append(f"  front_hair    exact via free index {n_f} "
                               f"-> {f_f:04X} {'ok' if ok else 'DID NOT FIT'}")
                else:
                    k2, dist = _closest_index(
                        src, sch["front_hair_texture"], None, dstw.proj,
                        B["front_hair_texture"], 1, mx["FrontHair"],
                        owned_ok=owned)
                    if k2 is None:
                        rep.append("  front_hair    no comparable target "
                                   "file -- index kept")
                    else:
                        drec[NM_APPEAR_OFF["FrontHair"]] = k2
                        t2 = B["front_hair_texture"] + k2
                        if owned(t2):
                            ok = dstw.replace_file(
                                t2, src.read_file(sch["front_hair_texture"]))
                            rep.append(f"  front_hair    approximated with "
                                       f"index {k2} (tex written {t2:04X}, "
                                       f"{'ok' if ok else 'DID NOT FIT'})")
                        else:
                            rep.append(f"  front_hair    approximated with "
                                       f"index {k2} (dist {dist:.0f})")

        # 7b/7c: BodyType + HeadShape: same value space in NM and V3
        # (stock NM uses values up to 21; V3's Chyna = stock NM's
        # Chyna = BodyType 13, HeadShape 7). Copy verbatim as a pair.
        drec[0] = srec[0]
        drec[28] = srec[28]
        rep.append(f"  body/head     exact (BodyType {srec[0]}, HeadShape "
                   f"{srec[28]} copied verbatim; same vocabulary in both)")
        drec[2] = srec[2]                      # RingAttire (7b verified)
        drec[5] = srec[5]                      # UpperAttire (7b verified)

        def rd2(p, f):
            try:
                return p.read_file(f)
            except Exception:
                return None

        # 8b: content-check every copied item field. If the field's
        # FTID table is located in both ROMs: tables must be
        # byte-identical and the selected file byte-identical. Values
        # beyond the target's used range are flagged; fields whose
        # table is not located are reported as unverified.
        it_s = find_item_tables(src)
        it_d = find_item_tables(dstw.proj)
        used_d = {off: {dapp[i + off] for i in range(0, len(dapp) - 37, 38)}
                  for off in (11, 12, 15, 17, 19, 21, 23, 25)}
        verified, flagged, unverified = [], [], []
        for off in (11, 12, 15, 17, 19, 21, 23, 25):
            drec[off] = srec[off]
            v = srec[off]
            if v == 0:
                verified.append(f"b{off}=0(none)")
                continue
            mxv = max(used_d[off], default=0)
            if v > mxv:
                flagged.append(f"b{off}={v}>target-max-used {mxv}")
                continue
            ts, td = it_s.get(off), it_d.get(off)
            if ts and td and ts[1] == td[1] and len(ts[1]) > v and \
                    rd2(src, ts[1][v]) == rd2(dstw.proj, td[1][v]):
                verified.append(f"b{off}={v}")
            elif ts and td:
                flagged.append(f"b{off}={v} table/file differs")
            else:
                unverified.append(f"b{off}={v}")
        rep.append("  items         verified: " + (", ".join(verified) or "none"))
        if flagged:
            rep.append("  items         FLAGGED: " + ", ".join(flagged))
        if unverified:
            rep.append("  items         unverified (table not located): "
                       + ", ".join(unverified))

        # 8b: portrait: value v -> texture FTID = base + v (arithmetic;
        # base anchored on the '[Character Portrait] No Data' entry,
        # name-verified). Map by content; else write the source
        # portrait into the replaced wrestler's own portrait slot
        # (used only by his records); else keep target.
        pb_s, pb_d = src.portrait_base(), dstw.proj.portrait_base()
        pv, own = srec[37], drec[37]
        if pb_s and pb_d:
            sfid = pb_s + pv
            sbytes = rd2(src, sfid)
            mxp = max((dapp[i + 37] for i in range(0, len(dapp) - 37, 38)),
                      default=0)
            if sbytes is not None and rd2(dstw.proj, pb_d + pv) == sbytes:
                drec[37] = pv
                rep.append(f"  portrait      exact (value {pv}, FTID "
                           f"{pb_d + pv:04X} identical)")
            elif pv <= mxp and (rd2(dstw.proj, pb_d + pv)
                                or b"")[:4] == b"TEX\x00":
                drec[37] = pv
                rep.append(f"  portrait      value {pv} kept: target has "
                           f"its own TEX portrait at FTID {pb_d + pv:04X} "
                           "(source file differs: V3 re-encodes portraits)")
                dstw.portrait_diag = getattr(dstw, "portrait_diag",
                                             []) + [(sfid, pb_d + pv)]
            else:
                hit = next((t for t in range(256)
                            if rd2(dstw.proj, pb_d + t) == sbytes), None)
                if hit is not None:
                    drec[37] = hit
                    rep.append(f"  portrait      MAPPED {pv} -> {hit} "
                               f"(identical file at FTID {pb_d + hit:04X})")
                else:
                    used_other = any(
                        dapp[w.appearance * 38 + 37] == own
                        for w in dstw.proj.wrestlers
                        if w.index not in group)
                    portable = (sbytes is not None
                                and sbytes[:4] == b"TEX\x00")
                    if not used_other and portable and \
                            dstw.replace_file(pb_d + own, sbytes):
                        drec[37] = own
                        rep.append(f"  portrait      COPIED into owned "
                                   f"slot {own} (FTID {pb_d + own:04X})")
                        dstw.portrait_diag = getattr(dstw, "portrait_diag",
                                                     []) + [(sfid,
                                                             pb_d + own)]
                    else:
                        rep.append(f"  portrait      kept target {own}: "
                                   f"source portrait (FTID {sfid:04X}) "
                                   + ("not in portable TEX format"
                                      if sbytes is not None and not portable
                                      else "not found, slot not owned"))
                        dstw.portrait_diag = getattr(dstw, "portrait_diag",
                                                     []) + [(sfid,
                                                             pb_d + own)]
        else:
            drec[37] = pv
            rep.append("  portrait      copied verbatim (base not "
                       "located - no portrait DB)")

        # 7f: hair style = 12-byte struct (6 u16 slots: Head, Chest,
        # UpperBack, 0, Face, 0) reached via the per-style pointer
        # table (the old "96-entry style table" is this pool misread
        # with stride 4).  Map to a target style whose slot files are
        # all byte-identical; else repurpose a free target style (write
        # the 12-byte struct in place, FTIDs translated); else keep.
        st_tbl = (dstw.proj.rule_tables or {}).get("hair_struct")
        src_st = (src.rule_tables or {}).get("hair_struct")
        if st_tbl and src_st:
            def style_slots(p, idx, st):
                if idx >= st[1]:
                    return None
                ptr = struct.unpack_from(">I", p.rom.data,
                                         st[0] + idx * 4)[0]
                rom = (ptr & 0x0FFFFFFF) + 0xC00
                return [struct.unpack_from(">H", p.rom.data, rom + 2 * i)[0]
                        for i in range(6)]
            sp = style_slots(src, s_hair, src_st)

            def rd2(p, f):
                try:
                    return p.read_file(f)
                except Exception:
                    return None
            match = None
            if sp:
                for t in range(st_tbl[1]):
                    dp = style_slots(dstw.proj, t, st_tbl)
                    if dp is None or len(dp) != len(sp):
                        continue
                    if all((a == 0) == (b == 0) and
                           (a == 0 or rd2(src, a) == rd2(dstw.proj, b))
                           for a, b in zip(sp, dp)):
                        match = t
                        break
            if match is not None:
                drec[30] = match
                how = "exact" if match == s_hair else "MAPPED"
                rep.append(f"  hair_style    {how} {s_hair} -> {match} "
                           f"(identical struct: "
                           f"{','.join(f'{x:04X}' for x in sp)})")
            else:
                used_hair = {dapp[i + 30]
                             for i in range(0, len(dapp) - 37, 38)}
                free_f = None
                for f in range(min(32, st_tbl[1])):
                    if f not in used_hair:
                        free_f = f
                        break
                if free_f is not None and sp:
                    sbytes = bytearray(struct.pack(">6H", *sp))
                    translatable = True
                    for i in range(6):
                        f_ = sp[i]
                        if not (0x1F0 <= f_ <= src.filetable.count):
                            continue
                        if rd2(src, f_) == rd2(dstw.proj, f_):
                            continue  # identical file already in target
                        if dstw.mode != "emulator":
                            translatable = False
                            break
                        nid = dstw.append_files([(src.read_file(f_), True)])[0]
                        struct.pack_into(">H", sbytes, 2 * i, nid)
                    if translatable:
                        dptr = struct.unpack_from(
                            ">I", dstw.proj.rom.data, st_tbl[0] + free_f * 4)[0]
                        drom = (dptr & 0x0FFFFFFF) + 0xC00
                        dstw.write_rom_bytes(drom, bytes(sbytes),
                                             tag="hair-struct")
                        used_hair.add(free_f)
                        drec[30] = free_f
                        rep.append(
                            f"  hair_style    COPIED into repurposed free "
                            f"style {free_f} (struct@{drom:06X}: "
                            f"{','.join(f'{x:04X}' for x in struct.unpack('>6H', bytes(sbytes)))})")
                    else:
                        rep.append(f"  hair_style    kept target "
                                   f"{drec[30]}: pieces not translatable "
                                   "in recomp-safe mode")
                else:
                    rep.append(f"  hair_style    kept target {drec[30]}: no "
                               f"identical style, no free style")
        # facial hair pair
        ft, fp = dch["facial_hair_texture"], dch["facial_hair_palette"]
        if owned(ft) and owned(fp):
            ok = (dstw.replace_file(ft, src.read_file(sch["facial_hair_texture"]))
                  & dstw.replace_file(fp, src.read_file(sch["facial_hair_palette"])))
            rep.append(f"  facial_hair   exact -> {ft:04X}/{fp:04X} "
                       f"{'ok' if ok else 'DID NOT FIT'}")
        else:
            def ok_fhr(t):
                return owned(t) and owned(t + 1)
            k3, dist = _closest_index(src, sch["facial_hair_texture"],
                                      sch["facial_hair_palette"], dstw.proj,
                                      B["facial_hair_texture"], 2,
                                      mx["FacialHair"], pal_off=+1,
                                      owned_ok=ok_fhr,
                                      base_fn=lambda k: entry_base(
                                          "FacialHair", k))
            if k3 is None:
                rep.append("  facial_hair   no comparable target file "
                           "-- index kept")
            else:
                drec[NM_APPEAR_OFF["FacialHair"]] = k3
                t3 = entry_base("FacialHair", k3)
                if owned(t3) and owned(t3 + 1):
                    ok = (dstw.replace_file(t3, src.read_file(sch["facial_hair_texture"]))
                          & dstw.replace_file(t3 + 1, src.read_file(sch["facial_hair_palette"])))
                    rep.append(f"  facial_hair   exact -> {t3:04X}/{t3+1:04X} "
                               f"(index {k3}) {'ok' if ok else 'DID NOT FIT'}")
                else:
                    rep.append(f"  facial_hair   approximated with index {k3} "
                               f"(dist {dist:.0f})")

        # mask / face accessory pair
        if srec[NM_APPEAR_OFF["MasksEtc"]] == 0:
            drec[NM_APPEAR_OFF["MasksEtc"]] = 0
        else:
            def ok_mk(t):
                return owned(t) and owned(t - 1)
            k4, dist = _closest_index(src, sch["face_accessory_texture"],
                                      sch["face_accessory_palette"],
                                      dstw.proj,
                                      B["face_accessory_texture"] + 1,
                                      2, mx["MasksEtc"], pal_off=-1,
                                      owned_ok=ok_mk,
                                      base_fn=lambda k: entry_base(
                                          "MasksEtc", k) + 1)
            if k4 is None:
                rep.append("  mask/accessory no comparable target file "
                           "-- index kept")
            else:
                drec[NM_APPEAR_OFF["MasksEtc"]] = k4
                t4 = entry_base("MasksEtc", k4) + 1
                if owned(t4) and owned(t4 - 1):
                    ok = (dstw.replace_file(t4, src.read_file(sch["face_accessory_texture"]))
                          & dstw.replace_file(t4 - 1, src.read_file(sch["face_accessory_palette"])))
                    rep.append(f"  mask/accessory exact -> {t4-1:04X}/{t4:04X} "
                               f"(index {k4}) {'ok' if ok else 'DID NOT FIT'}")
                else:
                    rep.append(f"  mask/accessory approximated with index {k4} "
                               f"(dist {dist:.0f})")

        # tattoo
        if srec[14]:
            tfs = [TATTOO_BASE + 4 * drec[14] + j for j in range(4)]
            if all(owned(f) for f in tfs):
                ok = all(dstw.replace_file(f, src.read_file(
                    TATTOO_BASE + 4 * srec[14] + j)) for j, f in enumerate(tfs))
                drec[14] = srec[14]
                rep.append(f"  tattoo        exact -> {TATTOO_BASE + 4 * srec[14]:04X} "
                           f"{'ok' if ok else 'DID NOT FIT'}")
            else:
                drec[14] = 0
                rep.append("  tattoo        no owned tattoo slots -- removed")

        # moveset / params (same-format games only; def-record-stored
        # data, overwritten in place at the target's own FTIDs)
        if portable:
            ok = dstw.replace_file(dw.moveset, src.read_file(sw.moveset))
            rep.append(f"  moveset       {'exact' if ok else 'DID NOT FIT'} "
                       f"-> {dw.moveset:04X}")
            ok = dstw.replace_file(dw.params, src.read_file(sw.params))
            rep.append(f"  params        {'exact' if ok else 'DID NOT FIT'} "
                       f"-> {dw.params:04X}")

        # appearance record: colors from source, item indices kept,
        # index bytes as decided above
        for i, fld in enumerate(NM_COSTUME_FIELDS):
            if (fld.endswith("Color") or fld.endswith("Color1")
                    or fld.endswith("Color2") or fld == "SkinColor"):
                drec[i] = srec[i]
        idx_flds = set(NM_APPEAR_OFF) | {"Tattoo"}
        kept = [fld for i, fld in enumerate(NM_COSTUME_FIELDS)
                if fld not in idx_flds and not fld.endswith("Color")
                and fld != "SkinColor" and drec[i] != srec[i]]
        dacc[dw.appearance * 38:(dw.appearance + 1) * 38] = drec
        rep.append(f"  appearance #{dw.appearance} queued"
                   f" (kept item indices: {', '.join(kept[:6])}"
                   f"{'...' if len(kept) > 6 else ''})")

    # names: write source name into the target's name entries (file 2);
    # long name = AkiText[profile], short = AkiText[profile + 1]
    st = AkiText(src.read_file(B["default_names"]))
    for pi, label in ((0, "long"), (1, "short")):
        s_prof = src.wrestlers[sg].profile
        d_prof = dstw.proj.wrestlers[dg].profile
        name_edits.append((d_prof + pi, st.get(s_prof + pi), label))

    ok = dstw.replace_file(1, bytes(dacc))
    rep.append(f"  appearance file 1 (4 records) {'ok' if ok else 'DID NOT FIT'}")

    # 8b/10b: names: edit ONLY the two entries in the AkiText archive
    # (file 2) so the new strings get full length; every other string
    # keeps its exact bytes and position. Recomp-safe falls back to
    # in-place truncation if the edited archive does not fit.
    write_names(dstw, name_edits, truncate_names, rep)
    return rep


def _write_name(dstw, ftid, str_idx, new):
    """Overwrite one AkiText string in place (deferred to finish(), so
    earlier splices can't clobber it); never longer than the old string
    (no neighbour may move)."""
    base = dstw.ft.first_file + (dstw._loc(ftid) & 0xFFFFFFFE)
    d = dstw.data[base:base + dstw.extent(ftid)]
    ptr = int.from_bytes(d[str_idx * 2:str_idx * 2 + 2], "big")
    if ptr == 0:
        return "no target entry -- skipped"
    end = d.find(b"\x00", ptr)
    old_len = end - ptr
    enc = new.encode("shift_jis", "replace")
    if len(enc) > old_len:
        enc = enc[:old_len]
        trunc = " (truncated)"
    else:
        trunc = ""
    dstw.deferred.append((ftid, ptr, enc + b"\x00" * (old_len - len(enc))))
    return f"'{new}' written{trunc}"
