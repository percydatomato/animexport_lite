"""Project facade: load a ROM, locate everything, expose wrestlers/files.

Stock games use VPW Studio's location offsets; Plus V3 is located by
code-pattern/structural search (v3locate) with no hard-coded offsets.
"""

import os

from . import ftdb, locations, v3locate
from .filetable import FileTable
from .rom import N64Rom
from .wrestlers import (FTID_NM, find_portrait_base, find_rule_tables,
                        load_wrestlers, resolve_chain_nm)


class Project:
    def __init__(self, rom_path: str):
        self.rom = N64Rom(rom_path)
        rom = self.rom
        loc = None
        try:
            cand = locations.get_locations(rom)
            if v3locate.validate_locations(rom, cand.filetable,
                                           cand.first_file) >= 100:
                loc = cand
        except KeyError:
            pass
        if loc is None:  # hack/expanded ROM or unknown game: pattern-search
            t, f, n = v3locate.find_filetable(rom)
            loc = locations.Locations(
                filetable=t, filetable_size=n * 4, first_file=f,
                wrestler_defs=None)
            self.pattern_located = True
        else:
            self.pattern_located = False
        self.locations = loc
        self.filetable = FileTable.with_count(
            rom, self.locations.filetable, self.locations.first_file,
            self.locations.filetable_size // 4)
        self.ftdb = ftdb.load(rom.game)
        self.wrestlers, self.wrestler_info = load_wrestlers(
            rom, self.filetable, self.locations)
        self._costume_file = None
        try:
            self.rule_tables = find_rule_tables(
                rom, self.locations.first_file)
        except LookupError:
            self.rule_tables = None

    def costume_file(self):
        if self._costume_file is None:
            fid = (0x006B if self.rom.game == "VPW2"
                   else FTID_NM["default_costume_file"])
            self._costume_file = self.filetable.read(fid)
        return self._costume_file

    def chain(self, wrestler):
        g = self.rom.game
        if g in ("NoMercy", "NoMercyPlusV3", "VPW2"):
            return resolve_chain_nm(wrestler, self.costume_file(),
                                    self.filetable, self.rule_tables,
                                    self.rom.data, ftdb=self.ftdb)
        if g == "WM2K":
            from .wrestlers import resolve_chain_wm2k
            return resolve_chain_wm2k(self.rom, wrestler)
        if g == "Revenge":
            from .wrestlers import resolve_chain_revenge
            return resolve_chain_revenge(self.rom, self.locations, wrestler)
        return {}

    def file_meta(self, file_id):
        return self.ftdb.get(file_id)

    def portrait_base(self):
        if not hasattr(self, "_portrait_base"):
            self._portrait_base = find_portrait_base(self)
        return self._portrait_base

    def read_file(self, file_id, raw=False):
        return (self.filetable.read_raw(file_id) if raw
                else self.filetable.read(file_id))
