"""AKI ROM file table (the game's internal directory).

Ported from VPW Studio (DataStructures/AKI/FileTable.cs), MIT licensed.

The table is an array of big-endian u32 entries, one per file, IDs 1-based.
  entry = (location << 1) | encoded_flag  -- location is relative to the
  first file's ROM offset; bit0 set = Asmik LZSS compressed.
File size = next entry's location - this entry's location; the last file
runs to the table itself. (No Mercy entry 0x4C03 has a non-monotonic
location; VPW Studio takes abs() of the delta -- replicated here.)
"""

from . import lzss


class FileTableEntry:
    __slots__ = ("file_id", "location", "encoded", "raw")

    def __init__(self, file_id: int, raw: int):
        self.file_id = file_id
        self.raw = raw
        self.location = raw & 0xFFFFFFFE
        self.encoded = bool(raw & 1)

    @property
    def rom_offset(self) -> int:
        raise RuntimeError("use FileTable.rom_offset()")


class FileTable:
    def __init__(self, rom, table_offset: int, first_file: int):
        self.rom = rom
        self.table_offset = table_offset
        self.first_file = first_file
        n = 0
        # count entries: table runs until file data resumes / sanity ends.
        # callers pass an explicit count when known; otherwise scan.
        raws = []
        off = table_offset
        prev = -1
        while True:
            raw = int.from_bytes(rom.read(off, 4), "big")
            loc = raw & 0xFFFFFFFE
            if loc < prev - 0x10000:  # allow No Mercy 4C03-style dip
                break
            raws.append(raw)
            prev = loc
            off += 4
            if off >= rom.size - 4:
                break
        self.entries = [FileTableEntry(i + 1, r) for i, r in enumerate(raws)]

    @classmethod
    def with_count(cls, rom, table_offset: int, first_file: int, count: int):
        ft = cls.__new__(cls)
        ft.rom = rom
        ft.table_offset = table_offset
        ft.first_file = first_file
        raws = [int.from_bytes(rom.read(table_offset + i * 4, 4), "big")
                for i in range(count)]
        ft.entries = [FileTableEntry(i + 1, r) for i, r in enumerate(raws)]
        return ft

    @property
    def count(self) -> int:
        return len(self.entries)

    def entry(self, file_id: int) -> FileTableEntry:
        return self.entries[file_id - 1]

    def rom_offset(self, file_id: int) -> int:
        return self.first_file + self.entry(file_id).location

    def entry_size(self, file_id: int) -> int:
        if file_id == self.count:
            return self.table_offset - self.first_file - self.entry(file_id).location
        a = self.entry(file_id).location
        b = self.entry(file_id + 1).location
        return abs(b - a)  # VPW Studio quirk: No Mercy 0x4C03 is non-monotonic

    def read_raw(self, file_id: int) -> bytes:
        """Raw (still possibly compressed) bytes of the file."""
        return self.rom.read(self.rom_offset(file_id), self.entry_size(file_id))

    def read(self, file_id: int) -> bytes:
        """File bytes, decompressed if the entry is LZSS-flagged."""
        data = self.read_raw(file_id)
        if self.entry(file_id).encoded:
            return lzss.decode(data)
        return data
