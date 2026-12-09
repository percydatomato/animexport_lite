"""Locate the file table + first-file offset in a ROM by evidence, not
hard-coded offsets. Required for WWF No Mercy Plus V3, whose code moved
(see PLUSV3_LOG.md: stock offsets must be re-found via pattern search).

Methods (fastest first):
 1. Code-pattern search: the SetupFiletable routine loads the table
    location with `lui $rT,hi / addiu $rT,$rT,lo` and the first-file
    address with `lui $rF,hi / addiu $rF,$rF,lo` (docs/filetable.txt,
    No Mercy section). Scan for those MIPS instruction pairs.
 2. Structural scan: the table is a long run of big-endian u32 entries
    whose locations (entry & ~1) increase monotonically, entry 1 at 0.

The first-file offset F is chosen among code-derived candidates by
validating that every LZSS-flagged entry's ROM byte at F+location is
0x00 (the Asmik compression indicator) -- wrong candidates fail fast.
"""

import struct

_LUI = 0x0F    # 001111: top 6 bits of 0x3C...... (lui)
_ADDIU = 0x09  # 001001: top 6 bits of 0x24...... (addiu)

# 18r2: the 64 MB expansion's file area starts here (see writer.
# HIGH_AREA_START). A forward jump past the old 0x800000 table cap is only
# trusted when it lands EXACTLY here - our expanded No Mercy's gap-filler
# -> first-high-file hop - so a normal 64 MB ROM (starrcade) keeps stopping
# at its real table end as before.
HIGH_AREA_START = 0x2000000



def _u32(data, off):
    return data[off] << 24 | data[off + 1] << 16 | data[off + 2] << 8 | data[off + 3]


def _scan_lui_addiu_pairs(data: bytes, lo: int, hi: int):
    """Yield (offset, value) for `lui rt,hi16 ; ... ; addiu rt,rt,lo16`
    where the addiu follows the lui within 16 instructions."""
    for off in range(lo, hi - 8, 4):
        w0 = _u32(data, off)
        if (w0 >> 26) != _LUI:
            continue
        reg0 = (w0 >> 16) & 0x1F
        for d in range(4, 65, 4):
            if off + d + 4 > hi:
                break
            w1 = _u32(data, off + d)
            if (w1 >> 26) != _ADDIU:
                continue
            rs = (w1 >> 21) & 0x1F
            r1 = (w1 >> 16) & 0x1F
            if rs == reg0 and r1 == reg0:
                lo = w1 & 0xFFFF
                if lo >= 0x8000:
                    lo -= 0x10000  # addiu immediate is sign-extended
                yield off, ((w0 & 0xFFFF) << 16) + lo
                break


def _table_head_ok(data: bytes, table_off: int) -> bool:
    """Cheap check: entry 1 at loc 0, next 8 entries increasing sanely."""
    if (struct.unpack_from(">I", data, table_off)[0] & 0xFFFFFFFE) != 0:
        return False
    prev = 0
    for i in range(1, 9):
        loc = struct.unpack_from(">I", data, table_off + i * 4)[0] & 0xFFFFFFFE
        if loc <= prev or loc - prev > 0x800000:
            return False
        prev = loc
    return True


def _validate_table(data: bytes, table_off: int, first_file: int,
                    min_entries: int = 500, tolerant: bool = False) -> int:
    """Return entry count if a valid file table sits at table_off with
    files based at first_file, else 0.
    18r2 (64 MB): the old 0x800000 forward-jump cap is kept EXCEPT for the
    one jump that lands exactly at HIGH_AREA_START - the gap-filler ->
    first-high-file hop of an expanded No Mercy. Files may also live ABOVE
    the table (the high area), so the overlap test only rejects a file
    whose loc falls INSIDE the table's own footprint."""
    prev = 0
    n = 0
    off = table_off
    limit = min(len(data) - 4, table_off + 0x200000)
    dips = 0
    while off < limit:
        raw = struct.unpack_from(">I", data, off)[0]
        loc = raw & 0xFFFFFFFE
        if n > 0:
            delta = loc - prev
            if delta < 0:
                # allow one non-monotonic dip (No Mercy 0x4C03 quirk)
                if abs(delta) > 0x10000 or n < min_entries or dips:
                    break
                dips += 1
            elif delta > 0x800000 and first_file + loc != HIGH_AREA_START:
                # forward jump past the old cap. The only legitimate one is
                # the 18r2 gap-filler -> first-high-file hop, which lands
                # EXACTLY at HIGH_AREA_START; inside the high area the later
                # deltas are file-sized. Anything else (a normal 64 MB ROM's
                # run of unrelated data past its table end, e.g. starrcade
                # 0x1F3xxxx / abs 0x2400xxx) is not our expansion -> stop.
                break
        if first_file + loc > len(data):
            break    # a file must live inside the ROM (caps 0xFF padding)
        if table_off >= first_file and table_off < first_file + loc \
                < table_off + (n + 1) * 4:
            break    # the file would overlap the table itself
        # when the table was relocated BELOW first_file (Plus V3 gap), the
        # files all live above it and cannot overlap it: no bound needed
        prev = loc
        n += 1
        off += 4
    if n < min_entries:
        return 0
    # LZSS indicator check on sampled encoded entries. The tolerant mode
    # accepts 3/4 agreement: Plus V3 / Backlash re-encode some files with
    # a different codec whose payloads do not start with the 0x00 Asmik
    # indicator (V3: 639 files, Backlash: 1754, in contiguous ID ranges).
    # A wrong first_file makes essentially every sampled byte random, so
    # 3/4 still rejects false candidates - but only as a fallback, since
    # zero-filled padding in big hack ROMs can fool the tolerant check.
    good = tested = 0
    step = max(1, n // 40)
    for i in range(0, n, step):
        raw = struct.unpack_from(">I", data, table_off + i * 4)[0]
        if raw & 1:
            tested += 1
            pos = first_file + (raw & 0xFFFFFFFE)
            if pos < len(data) and data[pos] == 0x00:
                good += 1
    if tested and good == tested:
        return n
    if tolerant and tested and good * 4 >= tested * 3:
        return n
    return 0


def first_file_from_sentinel(data: bytes, table_off: int,
                             min_entries: int = 500):
    """The last table entry's location is the end of the last file, which
    sits right before the table: first_file = table - (last entry & ~1).
    Walk the monotonic run (same single-dip tolerance as _validate_table)
    to find the table's end. Used when the code gives the table but not
    the first-file address (Backlash computes it at runtime this way)."""
    prev, off, last, dips = 0, table_off, None, 0
    n = 0
    while off + 4 <= len(data):
        raw = struct.unpack_from(">I", data, off)[0]
        loc = raw & 0xFFFFFFFE
        if n:
            delta = loc - prev
            if delta < 0 or delta > 0x800000:
                if abs(delta) > 0x10000 or n < min_entries or dips:
                    break
                dips += 1
        prev = loc
        last = loc
        n += 1
        off += 4
    if n < min_entries or last is None:
        return None
    return table_off - last


def validate_locations(rom, table_off: int, first_file: int) -> int:
    """Entry count if a valid file table sits at these offsets, else 0."""
    if table_off + 36 > len(rom.data):
        return 0
    if not _table_head_ok(rom.data, table_off):
        return 0
    return _validate_table(rom.data, table_off, first_file)


def find_filetable(rom, code_lo: int = 0x1000, code_hi: int = None):
    """Return (table_offset, first_file, entry_count). Raises if not found."""
    data = rom.data
    if code_hi is None:
        code_hi = min(len(data), 0x200000)

    cands = {v for _, v in _scan_lui_addiu_pairs(data, code_lo, code_hi)
             if 0x1000 < v < len(data)}
    f_cands = sorted((c for c in cands if c < len(data)), reverse=True)
    t_cands = sorted((c for c in cands if c > 0x10000))

    def f_for(t):
        """first-file candidates for table t: the code-derived ones, plus
        the end-sentinel derivation (Backlash: code loads the table but
        computes first_file as table - last entry at runtime)."""
        extra = first_file_from_sentinel(data, t)
        if extra is not None and 0 < extra < t:
            return f_cands + [extra]
        return f_cands

    def attempt(tolerant):
        # 1) code-derived table candidates; for each, pick the first-file
        # candidate that maximizes the validated entry count
        best = None
        for t in t_cands:
            if not _table_head_ok(data, t):
                continue
            for f in f_for(t):
                if not 0 < f < len(data):
                    continue
                n = _validate_table(data, t, f, tolerant=tolerant)
                if n and (best is None or n > best[2]):
                    best = (t, f, n)
        if best:
            return best
        # 2) structural scan anchored on entry-1 (u32 0x00000000/0x00000001)
        for anchor in (b"\x00\x00\x00\x00", b"\x00\x00\x00\x01"):
            pos = data.find(anchor, 0x10000)
            while pos != -1:
                if pos % 4 == 0 and _table_head_ok(data, pos):
                    for f in f_for(pos):
                        if not 0 < f < len(data):
                            continue
                        n = _validate_table(data, pos, f, tolerant=tolerant)
                        if n and (best is None or n > best[2]):
                            best = (pos, f, n)
                pos = data.find(anchor, pos + 4)
        return best

    best = attempt(False)
    if best is None:
        best = attempt(True)
    if best:
        return best
    raise LookupError("file table not found by pattern/structural search")
