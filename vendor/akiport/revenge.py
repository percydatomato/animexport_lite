"""WCW/nWo Revenge source adapter (Phase 12b: FACE + NAME imports only).

Facts verified in DESIGN.md "Revenge" (Phase 12a) and re-checked here:
  * 90 wrestler defs: 4-byte pointer table (stock NTSC-U 0x3ADEC), records
    are 26 B and individually allocated.
  * def+0x08/+0x0C/+0x10 are pointers to raw ASCII name/height/weight.
  * Name marks (verified against VPW Studio's WrestlerNames/Revenge.txt for
    77/90 records; the 13 misses are the managers, where VPW adds its own
    "[Manager] " prefix):
      long  = the string with {...} sections removed, then < > removed
              (a <...> pair is a highlight mark; its text stays in the name)
      short = the contents of every <...> and {...} group, in order
    e.g. '<Hollywood> Hogan' -> ('Hollywood Hogan', 'Hollywood'),
         '<S>cott{.}< Steiner>' -> ('Scott Steiner', 'S. Steiner'),
         'Konnan{K-Dawg}' -> ('Konnan', 'K-Dawg'), '<Sting>' -> ('Sting','Sting').
  * Face chain: DefaultCostumePointers[wrestler] -> 16 B record
    (4 costume slots x Head,Costume,Color1,Color2) -> HeadDefs[Head] ->
    variant pointer lists -> MaskDef leaf (12 u16 FTIDs). HeadTexture /
    HeadPalette are the face texture (CI8 32x64, 2056 B) and its separate
    512 B CI8 palette; SkinColor is the skin-colour index.
"""
import re

from .wrestlers import pointer_to_rom

_GROUPS = re.compile(r"<([^>]*)>|\{([^}]*)\}")

# def record layout (26 B), per the verified layout proof
DEF_ID4, DEF_ID2, DEF_NAME_PTR = 0x00, 0x02, 0x08


def split_name(raw):
    """Revenge marked name -> (long, short). See module docstring."""
    long_ = re.sub(r"\{[^}]*\}", "", raw)
    long_ = re.sub(r"<([^>]*)>", r"\1", long_).strip()
    short = "".join(a or b for a, b in _GROUPS.findall(raw)).strip()
    return long_, short


def def_table(proj):
    """(table offset, record count) for the Revenge wrestler defs."""
    rom, loc = proj.rom, proj.locations
    t = loc.wrestler_defs
    n, limit = 0, 400
    while n < limit:
        p = int.from_bytes(rom.read(t + n * 4, 4), "big")
        if not (0x80000000 <= p < 0x81000000):
            break
        r = rom.read(pointer_to_rom(p), 26)
        ptrs = [pointer_to_rom(int.from_bytes(r[DEF_NAME_PTR + k * 4:
                                              DEF_NAME_PTR + 4 + k * 4],
                                              "big")) for k in range(3)]
        if r[DEF_ID4:DEF_ID4 + 2] == b"\x00\x00" or r[24:26] != b"\x00\x00" \
                or not all(0 < q < len(rom.data) for q in ptrs):
            break
        n += 1
    return t, n


def wrestlers(proj):
    """All Revenge wrestlers: index, id4, id2, raw name, long, short,
    def/name/costume-set offsets and the 4 (Head,Costume,Color1,Color2)."""
    rom, loc = proj.rom, proj.locations
    t, n = def_table(proj)
    dcp = loc.default_costume_ptrs
    out = []
    for i in range(n):
        off = pointer_to_rom(int.from_bytes(rom.read(t + i * 4, 4), "big"))
        r = rom.read(off, 26)
        name_off = pointer_to_rom(int.from_bytes(r[DEF_NAME_PTR:DEF_NAME_PTR + 4],
                                                 "big"))
        raw = rom.read(name_off, 64).split(b"\x00")[0].decode("latin1")
        long_, short = split_name(raw)
        set_off = (pointer_to_rom(int.from_bytes(rom.read(dcp + i * 4, 4), "big"))
                   if dcp else None)
        slots = [tuple(rom.read(set_off + k * 4, 4)) for k in range(4)] \
            if set_off else []
        out.append(dict(index=i,
                        id4=int.from_bytes(r[DEF_ID4:DEF_ID4 + 2], "big"),
                        id2=r[DEF_ID2], raw=raw, long=long_, short=short,
                        def_off=off, name_off=name_off, costume_set=set_off,
                        slots=slots))
    return out


def face(proj, w, slot=0):
    """Face pieces for wrestler `w` - either the adapter dict from
    wrestlers() or a Wrestler from proj.wrestlers.

    Phase 14c: the face comes from the wrestler's own head set, resolved
    by file-DB evidence (akiport.rvface). The old path (default-costume
    head byte -> HeadDefs[head] -> first block) returned a SHARED variant
    for 72 of the 90 wrestlers - head 0 is FTID 0x0A6A, '[Face] Sting
    (white paint)' - which is why Goldberg came out with Sting's face.
    """
    from . import rvface
    from .wrestlers import Wrestler, resolve_chain_revenge
    d = w if isinstance(w, dict) else {}
    shim = Wrestler(d.get("index", getattr(w, "index", 0)),
                    id4=d.get("id4", getattr(w, "id4", 0)),
                    id2=d.get("id2", getattr(w, "id2", 0)))
    try:
        ch = resolve_chain_revenge(proj.rom, proj.locations, shim)
    except Exception:
        ch = {}
    fields = ch.get("fields") or {}
    entry = ch.get("default_costume_entry") or ()
    rep = []
    f = rvface.resolve_face(proj, w, rep)
    out = dict(face_texture=None, face_palette=None,
               skin_color=fields.get("SkinColor"),
               head_model=ch.get("head_model"),
               neck_texture=ch.get("neck_texture"),
               neck_palette=ch.get("neck_palette"),
               head=entry[1] if len(entry) > 1 else None,
               costume=entry[2] if len(entry) > 2 else None,
               how=None, reason=None)
    if f is None:
        out["reason"] = "; ".join(x.strip() for x in rep)
        return out
    out.update({k: v for k, v in f.items() if v is not None})
    return out


def find(proj, name, ws=None):
    """Wrestler whose long/short/raw name matches `name` (case-insensitive,
    marks ignored). Returns the adapter dict (from wrestlers()) or None."""
    want = name.strip().lower()
    ws = ws if ws is not None else wrestlers(proj)
    for w in ws:
        for cand in (w["long"], w["short"], w["raw"]):
            if cand.strip().lower() == want:
                return w
    for w in ws:
        for cand in (w["long"], w["short"], w["raw"]):
            if want in cand.strip().lower():
                return w
    return None


# ---------------------------------------------------------------- 15m rule
# How the game really resolves a wrestler's costumes (live PJ64 RAM capture
# + code dump, fn 0x8000BDD0 / 0x8000B630; DESIGN "Phase 15m"): a wrestler
# is addressed by its CODE id4 = group << 8 | index (index 1-BASED), and the
# slot/body-class/head tables are indexed by that code, NOT by the flat
# def-table order wrestlers() above walks. Sting (id4 0x0001) therefore
# uses the record at ROM 0x36D04, while flat entry 10 is someone else's.
# All slot bytes are 1-based (0 = none; the game subtracts 1).

REV_SLOT_LISTS = 0x37310           # u32 per group -> 16 B slot-record list
REV_BODYCLASS_LISTS = 0x32598      # u32 per group -> u16 body class/wrestler
REV_CLASS_COSTUME_LISTS = 0x36CF0  # u32 per body class -> CostumeDefs slice


def code_split(id4):
    """id4 -> (group, 1-based index)."""
    return id4 >> 8, id4 & 0xFF


def _group_list(proj, table, group):
    return pointer_to_rom(int.from_bytes(
        proj.rom.read(table + group * 4, 4), "big"))


def slot_record(proj, id4):
    """Code -> (16 B record offset, 4 x (head, costume, color1, color2))
    raw 1-based bytes."""
    group, index = code_split(id4)
    lst = _group_list(proj, REV_SLOT_LISTS, group)
    off = pointer_to_rom(int.from_bytes(
        proj.rom.read(lst + (index - 1) * 4, 4), "big"))
    d = proj.rom.data
    return off, [tuple(d[off + 4 * k:off + 4 * k + 4]) for k in range(4)]


def body_class(proj, id4):
    """Code -> body class (0..0x7F; the high u16 bits are other flags)."""
    group, index = code_split(id4)
    lst = _group_list(proj, REV_BODYCLASS_LISTS, group)
    return int.from_bytes(proj.rom.read(lst + (index - 1) * 2, 2), "big") & 0x7F


def costume_defs_list(proj, cls):
    """Body class -> (CostumeDefs-pointer list offset, index of its first
    entry in the CostumeDefs table). Class 1 starts at CostumeDefs+60."""
    off = _group_list(proj, REV_CLASS_COSTUME_LISTS, cls)
    return off, (off - proj.locations.costume_defs_ptr) // 4
