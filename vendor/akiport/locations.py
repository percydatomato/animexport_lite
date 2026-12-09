"""Per-game/region ROM locations, ported from VPW Studio's LocationFiles
(*.txt). Values are ROM offsets. $FILETABLE size is in bytes (size/4 =
entry count). Plus V3 has NO known offsets -- it is located by code-pattern
search (see v3locate.py), per PLUSV3_LOG.md."""

from dataclasses import dataclass


@dataclass(frozen=True)
class Locations:
    filetable: int          # ROM offset of the file table
    filetable_size: int     # bytes
    first_file: int         # ROM offset file ID 1 lives at (entry loc 0)
    wrestler_defs: int = None       # $WRESTLERDEFS (raw ROM table)
    default_costume_defs: int = None
    default_costume_ptrs: int = None
    head_defs_ptr: int = None       # Revenge HeadDefs (MaskDef ptr table)
    costume_defs_ptr: int = None    # Revenge CostumeDefs ptr table
    # file-table IDs of special files (FTID: entries)
    ft_default_costume: int = None  # WrestlerDefaultCostumeData


# key: (game, region, version)  version = cart handle byte @0x3F
LOCATIONS = {
    ("WorldTour", "NTSC-U", 0): Locations(0x7C1A78, 21996, 0x39490,
                                         wrestler_defs=0x37BF8),
    ("WorldTour", "NTSC-U", 1): Locations(0x7C1C70, 21996, 0x39500,
                                         wrestler_defs=0x37C68),
    ("VPW64", "NTSC-J", 0): Locations(0xC7B578, 37432, 0x4AD00,
                                      wrestler_defs=0x49438,
                                      default_costume_ptrs=0x3F8B0),
    ("Revenge", "NTSC-U", 0): Locations(0xCE2752, 30632, 0xDAC50,
                                        wrestler_defs=0x3ADEC,
                                        default_costume_defs=0x36D04,
                                        default_costume_ptrs=0x371A8,
                                        head_defs_ptr=0x33744,
                                        costume_defs_ptr=0x36AA4),
    ("Revenge", "PAL", 0): Locations(0xCDFCE2, 30632, 0xD81E0,
                                     wrestler_defs=0x3823C,
                                     default_costume_defs=0x34454,
                                     default_costume_ptrs=0x348F8,
                                     head_defs_ptr=0x30E94,
                                     costume_defs_ptr=0x341F4),
    ("WM2K", "NTSC-U", 0): Locations(0x11778BE, 41248, 0x144AA0,
                                     wrestler_defs=0x41DB0),
    ("VPW2", "NTSC-J", 0): Locations(0x1310F40, 52364, 0x152DF0,
                                     wrestler_defs=0x3FBE4,
                                     ft_default_costume=0x006B),
    ("NoMercy", "NTSC-U", 0): Locations(0x16C3238, 77848, 0x1BD1B0,
                                        wrestler_defs=0x46658,
                                        ft_default_costume=0x0001),
    ("NoMercy", "NTSC-U", 1): Locations(0x16C31D8, 77848, 0x1BD150,
                                        wrestler_defs=0x465B8,
                                        ft_default_costume=0x0001),
    ("NoMercy", "PAL", 0): Locations(0x16C32A8, 77848, 0x1BD220,
                                     wrestler_defs=0x46658,
                                     ft_default_costume=0x0001),
    ("NoMercy", "PAL", 1): Locations(0x16C3148, 77848, 0x1BD0C0,
                                     wrestler_defs=0x464B8,
                                     ft_default_costume=0x0001),
}


def get_locations(rom) -> Locations:
    key = (rom.game, rom.region, rom.version)
    if key in LOCATIONS:
        return LOCATIONS[key]
    raise KeyError(f"no known locations for {key}")
