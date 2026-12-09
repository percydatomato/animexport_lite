"""FileTableDB metadata: per-file type names, comments, image hints.

Format (ported from VPW Studio ProgStructures/FileTableDB.cs):
  {FileID:4hex}={FileTypes enum name};{comment}[|w:..,h:..,p:HHHH,mh:..,mv:..]
'#' comments. Metadata only -- never locations. MIT (VPW Studio); the
shipped copies in data/ are VPW Studio FileTableDB files, unmodified.
"""

import os
from dataclasses import dataclass, field

_DATA = os.path.join(os.path.dirname(__file__), "data")

FTDB_FILES = {
    "NoMercy": "ftdb_no_mercy.txt",
    "NoMercyPlusV3": "ftdb_no_mercy.txt",  # same game; V3 extras unknown
    "Revenge": "ftdb_revenge.txt",
    "WM2K": "ftdb_wm2k.txt",
    "VPW2": "ftdb_vpw2.txt",
    "VPW64": "ftdb_vpw64.txt",
    "WorldTour": "ftdb_worldtour.txt",
}

TEXTURE_TYPES = {
    "AkiTexture", "Ci4Texture", "Ci8Texture", "I4Texture", "DoubleTex",
    "RawCi4TexPal", "RawCi8Texture", "OneBppTexture", "Ci4Background",
}
PALETTE_TYPES = {"Ci4Palette", "Ci8Palette"}


@dataclass
class FtdbEntry:
    file_id: int
    file_type: str = "Binary"
    comment: str = ""
    image_width: int = None
    image_height: int = None
    palette_file_id: int = None
    mirror_h: bool = False
    mirror_v: bool = False


def load(game: str):
    """Return {file_id: FtdbEntry} for a base game key."""
    name = FTDB_FILES.get(game)
    out = {}
    if not name:
        return out
    path = os.path.join(_DATA, name)
    with open(path, "r", encoding="utf-8", errors="replace") as f:
        for line in f:
            line = line.strip()
            if not line or line[0] == "#":
                continue
            try:
                ident, rest = line.split("=", 1)
                fid = int(ident, 16)
            except ValueError:
                continue
            parts = rest.split(";", 1)
            ftype = parts[0]
            comment = ""
            extra = ""
            if len(parts) > 1:
                if "|" in parts[1]:
                    comment, extra = parts[1].split("|", 1)
                else:
                    comment = parts[1]
            e = FtdbEntry(fid, ftype, comment)
            for tok in extra.split(","):
                if not tok or ":" not in tok:
                    continue
                k, v = tok.split(":", 1)
                try:
                    if k == "w":
                        e.image_width = int(v)
                    elif k == "h":
                        e.image_height = int(v)
                    elif k == "p":
                        e.palette_file_id = int(v, 16)
                    elif k == "mh":
                        e.mirror_h = v.lower() == "true"
                    elif k == "mv":
                        e.mirror_v = v.lower() == "true"
                except ValueError:
                    pass
            out[fid] = e
    return out
