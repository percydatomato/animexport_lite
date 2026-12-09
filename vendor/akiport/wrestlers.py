"""Wrestler definition tables + the wrestler -> file chain, per game.

Layouts ported from VPW Studio Editors/*WrestlerMain*.cs and
GameSpecific/* (MIT). PointerToRom = (ptr & 0x0FFFFFFF) + 0xC00.

NoMercy: flat 20B records @ $WRESTLERDEFS; 4 consecutive records per
wrestler (costume slots); MovesetFileIndex/ParamsFileIndex are direct
file-table IDs; AppearanceIndex -> 38B record in file 0x0001;
ProfileIndex+1 -> AkiText entry in file 0x0002.
WM2K: 4-byte pointer table -> 36B records with NamePointer + 4
CostumePointers (raw ROM 36B costume records, not file-table).
Revenge: 4-byte pointer table -> 26B records; default costumes at
$DEFAULTCOSTUMEDEFS (4x4B: Head,Costume,Color1,Color2) -> MaskDef /
CostumeDef (direct FTIDs) / BodyModelDef (17 FTIDs).
"""

import struct

FTID_NM = {  # appearance -> file-ID bases (DefaultGameData.DefaultFileTableIDs)
    "costume_palette": 0x10F5,
    "face_palette": 0x1D72,
    "face_texture": 0x1D73,
    "front_hair_texture": 0x1F09,
    "facial_hair_texture": 0x1F6F,
    "face_accessory_texture": 0x264F,
    "first_animation": 0x2DD9,
    "first_move_animation": 0x3322,
    "default_costume_file": 0x0001,
    "default_names": 0x0002,
}

_MASK_CACHE = {}          # located MasksEtc pointer table, per ROM image

NM_COSTUME_FIELDS = [
    "BodyType", "SkinColor", "RingAttire", "RingAttireColor1",
    "RingAttireColor2", "UpperAttire", "UpperAttireColor1",
    "UpperAttireColor2", "EntranceAttire", "EntranceAttireColor1",
    "EntranceAttireColor2", "EntranceWeapon", "Gloves", "GlovesColor",
    "Tattoo", "Wristband", "WristbandColor", "LeftElbowPad",
    "LeftElbowPadColor", "RightElbowPad", "RightElbowPadColor",
    "LeftKneePad", "LeftKneePadColor", "RightKneePad",
    "RightKneePadColor", "Boots", "BootsColor1", "BootsColor2",
    "HeadShape", "FaceNumber", "HairType", "HairColor", "FrontHair",
    "FacialHair", "MasksEtc", "HatsCaps", "HatsCapsColor", "Portrait",
]


def pointer_to_rom(ptr: int) -> int:
    return (ptr & 0x0FFFFFFF) + 0xC00


class AkiText:
    """AkiText archive: the leading u16 is the table size AND doubles as
    entry 0's offset (it equals the string-area start). Entry i's offset
    is the u16 at i*2; strings are null-terminated Shift-JIS. Zero
    offsets are kept as empty entries so raw indices line up with the
    game's indexing."""

    def __init__(self, data: bytes):
        self.entries = []
        if len(data) < 2:
            return
        table_size = int.from_bytes(data[0:2], "big")
        n = table_size // 2
        for i in range(n):
            ptr = int.from_bytes(data[i * 2:i * 2 + 2], "big")
            if ptr == 0 or ptr >= len(data):
                self.entries.append("")
                continue
            end = data.find(b"\x00", ptr)
            if end == -1:
                end = len(data)
            self.entries.append(data[ptr:end].decode("shift_jis", "replace"))

    def get(self, idx: int) -> str:
        return self.entries[idx] if 0 <= idx < len(self.entries) else ""


def edit_akitext(data: bytes, edits: dict) -> bytes:
    """Rewrite ONLY the strings of the given entry indices {idx: str}.
    Untouched strings keep their exact bytes and positions; only the
    pointers that follow an edited string shift by its length delta.
    With no edits the result is byte-identical to the input."""
    if not edits:
        return bytes(data)
    data = bytearray(data)
    ts = int.from_bytes(data[0:2], "big")
    n = ts // 2
    by_ptr = {}
    for idx, s in edits.items():
        if not (0 <= idx < n):
            continue
        nb = s.encode("shift_jis", "replace")
        ptr = int.from_bytes(data[idx * 2:idx * 2 + 2], "big")
        by_ptr.setdefault(ptr, []).append((idx, nb))
    for ptr in sorted(by_ptr, reverse=True):
        items = by_ptr[ptr]
        if ptr == 0:                      # entry had no string at all
            for idx, nb in items:
                newoff = len(data)
                data += nb + b"\x00"
                data[idx * 2:idx * 2 + 2] = newoff.to_bytes(2, "big")
            continue
        end = data.find(b"\x00", ptr)
        if end < 0:
            end = len(data) - 1
        strs = [nb for _, nb in items]
        if all(x == strs[0] for x in strs):
            new = strs[0] + b"\x00"
            delta = len(new) - (end + 1 - ptr)
            data[ptr:end + 1] = new
        else:
            # the entries shared one string but now need different
            # ones: keep the first in place, append the rest
            new = strs[0] + b"\x00"
            delta = len(new) - (end + 1 - ptr)
            data[ptr:end + 1] = new
            for idx, nb in items[1:]:
                newoff = len(data)
                data += nb + b"\x00"
                data[idx * 2:idx * 2 + 2] = newoff.to_bytes(2, "big")
        if delta:
            for k in range(n):
                p = int.from_bytes(data[k * 2:k * 2 + 2], "big")
                if p > end:
                    data[k * 2:k * 2 + 2] = ((p + delta)
                                             & 0xFFFF).to_bytes(2, "big")
    return bytes(data)


def find_portrait_base(p):
    """Portrait byte v -> texture FTID = base + v (arithmetic, no
    table). Anchor: the '[Character Portrait] No Data' entry + 1,
    cross-checked against wrestler names (>=50% agree)."""
    ft = p.filetable
    cands = []
    for f in range(0x1F0, ft.count):
        m = p.file_meta(f)
        c = (m.comment if m else "") or ""
        if "Portrait" in c and "No Data" in c:
            cands.append(f + 1)
    if not cands:
        return None
    app = p.costume_file()
    txt = AkiText(p.read_file(FTID_NM["default_names"]))

    def score(b):
        ok = tot = 0
        seen = set()
        for w in p.wrestlers:
            if w.index in seen:
                continue
            seen.add(w.index)
            n_ = (txt.get(w.profile) or "").upper()
            if not n_:
                continue
            v = app[w.appearance * 38 + 37]
            m = p.file_meta(b + v) if b + v < ft.count else None
            c = (m.comment if m else "") or ""
            if "Portrait" in c:
                tot += 1
                if n_.split()[0][:5] in c.upper():
                    ok += 1
        return ok, tot

    for b in cands:
        ok, tot = score(b)
        if tot and ok * 2 >= tot:
            return b
    return None


def find_ftid_runs(p, minlen=10):
    """Table-like u16 FTID runs in the boot segment near the rule
    tables: >=minlen entries, mostly nonzero, mostly ascending with
    small steps (kills code-byte false positives). Cached."""
    cache = getattr(p, "_ftid_runs", None)
    if cache is not None:
        return cache
    d = p.rom.data
    offs = [v[0] for v in (p.rule_tables or {}).values()]
    if not offs:
        p._ftid_runs = []
        return []
    lo = max(0x1000, min(offs) - 0x10000)
    hi = min(len(d), max(offs) + 0x10000)
    out, start = [], None
    for i in range(lo, hi, 2):
        v = struct.unpack_from(">H", d, i)[0]
        if v == 0 or 0x1F0 <= v <= p.filetable.count:
            if start is None:
                start = i
        else:
            if start is not None and (i - start) // 2 >= minlen:
                vals = [struct.unpack_from(">H", d, start + 2 * k)[0]
                        for k in range((i - start) // 2)]
                nz = [x for x in vals if x]
                steps = [b - a for a, b in zip(nz, nz[1:]) if b > a]
                if (len(nz) >= minlen and len(nz) * 5 >= len(vals) * 4
                        and len(steps) * 5 >= len(nz) * 4
                        and max(steps, default=0) < 0x200):
                    out.append((start, vals))
            start = None
    p._ftid_runs = out
    return out


ITEM_KEYWORDS = {  # appearance byte -> DB comment category
    11: "Weapon", 12: "Glove", 15: "Wristband",
    17: "Elbow Pad", 19: "Elbow Pad", 21: "Knee Pad",
    23: "Knee Pad", 25: "Boots",
}


def find_item_tables(p):
    """Locate each item field's u16 FTID table: the run whose nonzero
    entries' DB comments best match the field's category keyword AND
    that covers every value used by that field in this ROM.
    Returns {byte_offset: (table_off, vals)}; missing = not located."""
    cache = getattr(p, "_item_tables", None)
    if cache is not None:
        return cache
    app = p.costume_file()
    used = {off: {app[i + off] for i in range(0, len(app) - 37, 38)}
            for off in ITEM_KEYWORDS}
    out = {}
    runs = find_ftid_runs(p)

    def score(vals, kw):
        nz = [v for v in vals if v]
        if not nz:
            return 0.0
        hit = sum(1 for v in nz
                  if kw in ((p.file_meta(v).comment if p.file_meta(v)
                             else "") or ""))
        return hit / len(nz)

    for off, kw in ITEM_KEYWORDS.items():
        mx = max(used[off], default=0)
        best, bsc = None, 0.0
        for roff, vals in runs:
            if len(vals) <= mx:
                continue
            sc = score(vals, kw)
            if sc > bsc:
                best, bsc = (roff, vals), sc
        if best and bsc >= 0.4:
            out[off] = (best[0], best[1])
    p._item_tables = out
    return out


class Wrestler:
    def __init__(self, index, **kw):
        self.index = index
        self.name = ""
        self.__dict__.update(kw)


def _nm_records(rom, table_off, count):
    out = []
    for i in range(count):
        r = rom.read(table_off + i * 20, 20)
        (id4, id2) = struct.unpack_from(">HH", r, 0)
        # table ends at an all-zero/invalid record; real records have a
        # zero terminator word at +18 (verified on all 293 stock records)
        if id4 == 0 or r[18:20] != b"\x00\x00":
            break
        prev_id4 = id4
        out.append(dict(
            id4=id4, id2=id2, theme=r[4], video=r[5], height=r[6],
            unknown=r[7], weight=int.from_bytes(r[8:10], "big"),
            moveset=int.from_bytes(r[10:12], "big"),
            params=int.from_bytes(r[12:14], "big"),
            appearance=int.from_bytes(r[14:16], "big"),
            profile=int.from_bytes(r[16:18], "big"),
        ))
    return out


def find_nm_wrestler_defs(rom, lo=0x1000, hi=0x200000, max_file_id=0x7802,
                          max_appearance=600):
    """Evidence scan for the NoMercy-style 20B flat table (used for
    Plus V3 where the stock offset moved)."""
    def ok(off):
        prev_id4 = 0
        for k in range(16):
            r = rom.read(off + k * 20, 20)
            id4, id2 = struct.unpack_from(">HH", r, 0)
            mv, pa, ap, pr = struct.unpack_from(">4H", r, 10)
            term = r[18:20]
            if not (1 <= id4 <= 0x0BFF and id4 >= prev_id4):
                return False
            if not (1 <= id2 <= 0x0BFF):
                return False
            if not (0x100 <= mv <= max_file_id and 0x100 <= pa <= max_file_id):
                return False
            if ap >= max_appearance or term != b"\x00\x00":
                return False
            prev_id4 = id4
        return True
    for off in range(lo, hi - 320, 4):
        if ok(off):
            return off
    raise LookupError("wrestler defs not found")


def _printable_at(rom, off, n=4):
    try:
        b = rom.read(off, n)
    except Exception:
        return False
    return all(32 <= c < 127 for c in b)


def _ptr_ok(rom, p, name_off_in_rec):
    if p == 0 or (p & 0xF0000000) not in (0x80000000, 0x00000000):
        return False
    rec = pointer_to_rom(p)
    if rec + name_off_in_rec + 4 >= rom.size:
        return False
    # name_off_in_rec holds a POINTER; dereference, then check string
    np = int.from_bytes(rom.data[rec + name_off_in_rec:
                                rec + name_off_in_rec + 4], "big")
    if np == 0 or (np & 0xF0000000) not in (0x80000000, 0x00000000):
        return False
    return _printable_at(rom, pointer_to_rom(np))


def validate_ptr_table(rom, table_off, count, name_off_in_rec):
    try:
        ptrs = struct.unpack_from(f">{count}I", rom.data, table_off)
    except Exception:
        return False
    return all(_ptr_ok(rom, p, name_off_in_rec) for p in ptrs)


def _outer_ptr_ok(rom, p):
    return (p != 0 and (p & 0xF0000000) in (0x80000000, 0x00000000)
            and pointer_to_rom(p) + 64 < rom.size)


def ptr_run(rom, table_off, name_off_in_rec, cap=400):
    """Length of the pointer run; entries whose name dereference fails
    (e.g. names moved into an Expansion Pak blob in hacks) still count
    as long as the outer pointer is plausible."""
    n = 0
    while n < cap and table_off + n * 4 + 4 <= len(rom.data):
        p = int.from_bytes(rom.data[table_off + n * 4:
                                    table_off + n * 4 + 4], "big")
        if not _outer_ptr_ok(rom, p):
            break
        n += 1
    return n


def find_ptr_table(rom, name_off_in_rec, min_count=30, lo=0x1000,
                   hi=0x200000):
    """Return (table_offset, run_length) of the longest valid pointer run."""
    best = (None, 0)
    off = lo
    while off < hi:
        n = ptr_run(rom, off, name_off_in_rec, cap=max(best[1] + 1, 400))
        if (n >= min_count and n > best[1]
                and validate_ptr_table(rom, off, 8, name_off_in_rec)):
            best = (off, n)
        off += 4
    if best[0] is None:
        raise LookupError("pointer table not found")
    return best


def _read_name(rom, off):
    try:
        raw = rom.read(off, 64).split(b"\x00")[0]
    except Exception:
        return ""
    if raw and all(32 <= b < 127 for b in raw):
        return raw.decode("ascii")
    return ""  # name lives outside ROM (e.g. EP blob in hacks)


def load_wrestlers(rom, ft, loc):
    """Return (list[Wrestler], info dict) for the ROM's game."""
    game = rom.game
    out = []
    info = {}
    if game in ("NoMercy", "NoMercyPlusV3"):
        table = loc.wrestler_defs
        if table is None:  # Plus V3: locate by scan
            table = find_nm_wrestler_defs(rom)
            info["wrestler_defs"] = table
        count = 293 if game == "NoMercy" else 400  # V3: scan forward
        recs = _nm_records(rom, table, count)
        names = AkiText(ft.read(FTID_NM["default_names"]))
        costume_file = ft.read(FTID_NM["default_costume_file"])
        for i, r in enumerate(recs):
            w = Wrestler(i, **r, slot=i % 4, group=i // 4)
            # game shows: long name at AkiText[profile], short at
            # AkiText[profile + 1] (entry 0 of the table is the size
            # field, so indices are absolute)
            w.name = names.get(r["profile"]) or names.get(r["profile"] + 1)
            w.name_short = names.get(r["profile"] + 1)
            out.append(w)
        info["costume_record_size"] = 38
        info["costume_file"] = FTID_NM["default_costume_file"]
        info["costume_records"] = len(costume_file) // 38
    elif game == "VPW2":
        recs = _nm_records(rom, loc.wrestler_defs, 130)
        names = AkiText(ft.read(0x006C))
        for i, r in enumerate(recs):
            w = Wrestler(i, **r, slot=i % 4, group=i // 4)
            w.name = names.get(r["profile"] - 1) or names.get(r["profile"])
            out.append(w)
        info["costume_record_size"] = 49
        info["costume_file"] = 0x006B
    elif game == "WM2K":
        table = loc.wrestler_defs
        if table is None or not validate_ptr_table(rom, table, 8, 0x00):
            table, count = find_ptr_table(rom, 0x00)
            info["wrestler_defs"] = table
        else:
            count = ptr_run(rom, table, 0x00)
        for i in range(count):
            ptr = int.from_bytes(rom.read(table + i * 4, 4), "big")
            off = pointer_to_rom(ptr)
            r = rom.read(off, 36)
            name_off = pointer_to_rom(int.from_bytes(r[0:4], "big"))
            w = Wrestler(i,
                         id4=int.from_bytes(r[4:6], "big"),
                         id2=int.from_bytes(r[6:8], "big"),
                         height=int.from_bytes(r[8:10], "big"),
                         weight=int.from_bytes(r[10:12], "big"),
                         moveset=int.from_bytes(r[12:14], "big"),
                         params=int.from_bytes(r[14:16], "big"),
                         theme=r[16], video=r[17])
            w.name = _read_name(rom, name_off)
            w.costume_offsets = [pointer_to_rom(int.from_bytes(r[0x14 + k * 4:0x18 + k * 4], "big")) for k in range(4)]
            out.append(w)
    elif game == "Revenge":
        table = loc.wrestler_defs
        if table is None or not validate_ptr_table(rom, table, 8, 0x08):
            table, count = find_ptr_table(rom, 0x08)
            info["wrestler_defs"] = table
        else:
            count = ptr_run(rom, table, 0x08)
        for i in range(count):
            ptr = int.from_bytes(rom.read(table + i * 4, 4), "big")
            off = pointer_to_rom(ptr)
            r = rom.read(off, 26)
            name_off = pointer_to_rom(int.from_bytes(r[8:12], "big"))
            w = Wrestler(i,
                         id4=int.from_bytes(r[0:2], "big"),
                         id2=r[2])
            w.name = _read_name(rom, name_off)
            out.append(w)
    else:
        raise NotImplementedError(f"wrestlers: {game} not implemented yet")
    return out, info


WM2K_COSTUME_FIELDS = [
    "HeadShape", "HairColor", "Unknown1", "FaceNumber", "Hair1", "Hair2",
    "FacialHair", "MasksEtc", "BodySize", "SkinColor", "RingAttire",
    "RingAttireColor1", "RingAttireColor2", "UpperAttire",
    "UpperAttireColor1", "UpperAttireColor2", "Gloves", "GlovesColor1",
    "GlovesColor2", "Tattoo", "Unknown2", "Wristband", "WristbandColor",
    "LeftElbowPad", "LeftElbowPadColor", "RightElbowPad",
    "RightElbowPadColor", "LeftKneePad", "LeftKneePadColor",
    "RightKneePad", "RightKneePadColor", "Boots", "BootsColor1",
    "BootsColor2", "EntranceAttire", "EntranceWeapon",
]

FTID_WM2K = {  # NWXE bases (DefaultGameData.DefaultFileTableIDs)
    "face_palette": 0x1112, "face_texture": 0x114F,
    "front_hair_palette": 0x1125, "front_hair_texture": 0x1182,
    "facial_hair_texture": 0x11B5,
    "face_accessory_palette": 0x112E, "face_accessory_texture": 0x11D4,
    "costume_palette": 0x0A63, "skin_palette": 0x10DE,
}

MASKDEF_FIELDS = [    "NeckModel", "HeadModel", "ExtraModel", "NeckPalette", "NeckTexture",
    "HeadPalette", "HeadTexture", "ExtraPalette", "ExtraTexture",
    "RippedMaskPalette", "RippedMaskTexture", "SkinColor",
]


def resolve_chain_wm2k(rom, w):
    rec = rom.read(w.costume_offsets[0], 36)
    b = FTID_WM2K
    ch = {
        "moveset_file": w.moveset,
        "params_file": w.params,
        # ftdb: faces 0-based run @0x114F sharing palette 0x1112;
        # front hair 0-based @0x1182 pal 0x1125; facial hair 1-based
        # @0x11B5 pal 0x112D; mask/etc 1-based @0x11D4 pal 0x112E
        "face_texture": b["face_texture"] + rec[3],
        "face_palette": 0x1112,
        "front_hair_texture": b["front_hair_texture"] + rec[4],
        "front_hair_palette": 0x1125,
        "fields": dict(zip(WM2K_COSTUME_FIELDS, rec)),
    }
    if rec[6]:
        ch["facial_hair_texture"] = b["facial_hair_texture"] + rec[6] - 1
        ch["facial_hair_palette"] = 0x112D
    if rec[7]:
        ch["face_accessory_texture"] = b["face_accessory_texture"] + rec[7] - 1
        ch["face_accessory_palette"] = 0x112E
    return ch


def resolve_chain_revenge(rom, loc, w, slot=0):
    """Early-family chain: default-costume entry -> MaskDef (direct FTIDs)."""
    def dcp_ok(t):
        if t is None:
            return False
        for i in range(8):
            p = int.from_bytes(rom.read(t + i * 4, 4), "big")
            if not _outer_ptr_ok(rom, p):
                return False
            rec = rom.read(pointer_to_rom(p), 16)
            if rec[0] >= 0x80 or rec[1] >= 0x80:  # Head / Costume indices
                return False
        return True
    dcp = loc.default_costume_ptrs
    if not dcp_ok(dcp):
        from .locations import LOCATIONS
        stock = LOCATIONS.get((rom.game, rom.region, rom.version)) \
            or LOCATIONS.get((rom.game, "NTSC-U", 0))
        if stock and dcp_ok(stock.default_costume_ptrs):
            dcp = stock.default_costume_ptrs
            hdp, cdp = stock.head_defs_ptr, stock.costume_defs_ptr
        else:
            return {}
    else:
        hdp, cdp = loc.head_defs_ptr, loc.costume_defs_ptr
        if not hdp or not cdp:
            stock = LOCATIONS.get((rom.game, "NTSC-U", 0))
            hdp, cdp = stock.head_defs_ptr, stock.costume_defs_ptr
    entry_ptr = pointer_to_rom(int.from_bytes(rom.read(dcp + w.index * 4, 4), "big"))
    head, costume, c1, c2 = rom.read(entry_ptr + slot * 4, 4)
    hptr = pointer_to_rom(int.from_bytes(rom.read(hdp + head * 4, 4), "big"))
    # HeadDefs[head] -> variant pointer list(s) -> leaf MaskDef (12 u16 FTIDs)
    for _ in range(4):
        w0 = int.from_bytes(rom.read(hptr, 4), "big")
        if (w0 & 0xF0000000) == 0x80000000 and w0 != 0:
            hptr = pointer_to_rom(w0)
        else:
            break
    mask = dict(zip(MASKDEF_FIELDS, struct.unpack_from(">12H", rom.read(hptr, 24), 0)))
    return {
        "head_model": mask["HeadModel"],
        "face_texture": mask["HeadTexture"],
        "face_palette": mask["HeadPalette"],
        "neck_texture": mask["NeckTexture"],
        "neck_palette": mask["NeckPalette"],
        "default_costume_entry": (entry_ptr, head, costume, c1, c2),
        "fields": mask,
    }


def locate_mask_table(data, ftdb, limit=0x800000):
    """Phase 14q: the MasksEtc table is a list of u32 RAM pointers 8 bytes
    apart (RAM = ROM + 0x7FFFF400) - NOT a stride-8 table of file ids,
    which is what the old rule-table read assumed and why it went wrong
    past entry 8. Locate it by evidence: a run of >= 8 such pointers whose
    structs hold file ids the file DB names '[Mask/Etc. ...]'.
    Returns (rom offset, count) or (None, 0).

    Cache key: id(data) alone is NOT safe - CPython reuses object ids after
    a bytes object is freed, and a stale entry then answers for a
    different ROM (15f: the full suite hit exactly that, a V3 chain read
    an NM-cached table and mask_fields unpacked past the buffer). The key
    also pins the image's length and head/tail bytes: a reused id whose
    content matches is the same image (two Projects on one file), so the
    cached answer is right."""
    key = (id(data), len(data), data[:16], data[-16:])
    cached = _MASK_CACHE.get(key)
    if cached is not None:
        return cached
    blob = data[:limit]
    best = (None, 0)
    i = 0
    while i + 8 <= len(blob):
        run = 0
        while i + run * 4 + 8 <= len(blob):
            a = int.from_bytes(blob[i + run * 4:i + run * 4 + 4], "big")
            b = int.from_bytes(blob[i + run * 4 + 4:i + run * 4 + 8], "big")
            if not (0x80000000 <= a < 0x81000000 and b == a + 8):
                break
            run += 1
        n = run + 1
        if run >= 7:
            good = 0
            for k in range(n):
                off = int.from_bytes(blob[i + k * 4:i + k * 4 + 4],
                                     "big") - 0x7FFFF400
                if not 0 <= off < len(blob) - 8:
                    continue
                for f in struct.unpack_from(">4H", blob, off):
                    v = ftdb.get(f) if f else None
                    if v and (v.comment or "").strip().startswith("[Mask/Etc.]"):
                        good += 1
                        break
            if good >= max(4, n // 2) and n > best[1]:
                best = (i, n)
        i += 4 if run == 0 else run * 4
    _MASK_CACHE[key] = best
    return best


def mask_fields(data, ftdb, value):
    """The 4 overlay palette file ids of MasksEtc `value` (0 = none): one
    per head position; field 1 is the FACE overlay (texture = pal + 1).
    Returns (fields, how) or (None, how)."""
    tab, n = locate_mask_table(data, ftdb)
    if tab is None:
        return None, "mask table not found"
    if not 1 <= value <= n:
        return None, f"mask table {tab:#06x} has {n} entries"
    off = int.from_bytes(data[tab + (value - 1) * 4:tab + (value - 1) * 4 + 4],
                         "big") - 0x7FFFF400
    if not 0 <= off < len(data) - 8:
        return None, f"mask table {tab:#06x}: entry {value - 1} points " \
                     f"outside the image ({off:#06x})"
    return list(struct.unpack(">4H", data[off:off + 8])), \
        f"mask table {tab:#06x} ({n} entries), entry {value - 1} at {off:#06x}"


def find_rule_tables(rom, firstfile):
    """Locate the appearance index->FTID lookup tables (Phase 6a) by
    their unique base value; counts come from the code bounds checks.
    Returns {name: (rom_offset, count, kind)} kind 'u16' or 'u32'."""
    d = rom.data[:firstfile]
    # face count: the tex load is bounds-checked at 0x7F but the pal load
    # is unbounded - V3's hack extends the table past 127. Read up to 255
    # (u8 index) and validate each entry.
    want = {"face": (0x1D72, 255, "u16"), "front_hair": (0x1F09, 64, "u16"),
            "facial_hair": (0x1F6F, 31, "u16"),
            "hair_style": (0x1EB9, 96, "u32h"),  # ftid HIGH halfword;
            # 96 entries in NM (per-style ptr table 96 ptrs at +0x260);
            # V3's hack adds styles (HairType up to 42+)
            "mask": (0x264F, 9, "u16s8")}  # [aux16, ftid16] pairs, stride 8
    out = {}
    for name, (base, cnt, kind) in want.items():
        pat = struct.pack(">H", base)
        hits = []
        pos = 0
        while True:
            i = d.find(pat, pos)
            if i == -1:
                break
            if i % 2 == 0:
                hits.append(i)
            pos = i + 1

        def score(h):
            if kind == "u32h":
                s = 0
                for k in range(cnt):
                    try:
                        v = struct.unpack_from(">H", d, h + k * 4)[0]
                    except Exception:
                        break
                    if v != 0 and not 0x1F0 <= v <= 0x4C02:
                        break
                    s += 1
                return s
            if kind == "u16s8":
                s = 0
                for k in range(cnt):
                    try:
                        v = struct.unpack_from(">H", d, h + k * 8)[0]
                    except Exception:
                        break
                    if not 0x1F0 <= v <= 0x4C02:
                        break
                    s += 1
                return s
            s = 0
            for k in range(16):
                try:
                    v = struct.unpack_from(">H", d, h + k * 2)[0]
                except Exception:
                    break
                if not 0x1F0 <= v <= 0x4C02:
                    break
                s += 1
            return s

        best = [h for h in hits if score(h) >= min(cnt, 16) * 3 // 4]
        if not best:
            raise LookupError(f"{name} table not found")
        best.sort(key=lambda h: -score(h))
        out[name] = (best[0], cnt, kind)

    # per-hair-style STRUCT pointer table: run of >=32 RAM pointers
    # after the hair-style table whose targets live between the style
    # table start and the pointer table itself (NM 0x49D8C, structs at
    # 0x49B74..; V3 0x4D370, structs at 0x4D0A8..). 48 B per struct.
    hs = out.get("hair_style")
    if hs:
        hlo = hs[0]
        for base in range(hs[0] + hs[1] * 4, hs[0] + hs[1] * 4 + 0x800, 4):
            def _tgt(k, _b=base):
                v = struct.unpack_from(">I", d, _b + 4 * k)[0]
                return v, (v & 0x0FFFFFFF) + 0xC00
            if all(0x80000000 <= v < 0x81000000 and hlo <= t < base
                   for v, t in (_tgt(k) for k in range(32))):
                n = 32
                while base + (n + 1) * 4 <= len(d):
                    v, t = _tgt(n)
                    if not (0x80000000 <= v < 0x81000000 and hlo <= t < base):
                        break
                    n += 1
                out["hair_struct"] = (base, n, "ptr")
                break
    return out


def table_get(tables, data, name, idx, max_fid=0x4C02):
    off, cnt, kind = tables[name]
    if not 0 <= idx < cnt:
        return None
    if kind == "u16":
        v = struct.unpack_from(">H", data, off + idx * 2)[0]
    elif kind == "u32h":  # ftid in high halfword, stride 4
        v = struct.unpack_from(">H", data, off + idx * 4)[0]
    elif kind == "u16s8":  # [aux16, ftid16] pairs
        v = struct.unpack_from(">H", data, off + idx * 8)[0]
    else:
        v = struct.unpack_from(">I", data, off + idx * 8)[0]
    return v if 0x1F0 <= v <= max_fid else None


def resolve_chain_nm(w, costume_file, ft=None, tables=None, data=None,
                     ftdb=None):
    """NoMercy: wrestler record -> file IDs for its appearance."""
    rec = costume_file[w.appearance * 38:(w.appearance + 1) * 38]
    fields = dict(zip(NM_COSTUME_FIELDS, rec))
    b = FTID_NM
    if tables is not None and data is not None:
        # authoritative: the game's own u16/u32 lookup tables (6a).
        # face: pal = table[n], tex = pal + 1 (code does addiu 1).
        # indices past the table fall back to the arithmetic rule.
        mx = ft.count if ft is not None else 0x4C02
        face_pal = table_get(tables, data, "face", fields["FaceNumber"], mx)
        if face_pal is None:
            face_pal = b["face_palette"] + 2 * fields["FaceNumber"]
        face_tex = face_pal + 1
        front = table_get(tables, data, "front_hair", fields["FrontHair"], mx)
        if front is None:
            front = b["front_hair_texture"] + fields["FrontHair"]
        fac_tex = table_get(tables, data, "facial_hair",
                            fields["FacialHair"], mx)
        if fac_tex is None:
            fac_tex = b["facial_hair_texture"] + 2 * fields["FacialHair"]
        fac_pal = fac_tex + 1
        msk_pal = msk_tex = 0
        msk_all, msk_how = None, ""
        if fields["MasksEtc"] and ftdb is not None:
            msk_all, msk_how = mask_fields(data, ftdb, fields["MasksEtc"])
            if msk_all is not None:
                # field 1 = the FACE overlay; 0 means this head position
                # has none (Kurt Angle's value 31 is like that)
                if msk_all[1]:
                    msk_pal = msk_all[1]
                    msk_tex = msk_pal + 1
            else:
                msk_pal = table_get(tables, data, "mask",
                                    fields["MasksEtc"], mx) or 0
                if msk_pal:
                    msk_tex = msk_pal + 1
        elif fields["MasksEtc"]:
            msk_pal = table_get(tables, data, "mask", fields["MasksEtc"], mx) or 0
            if msk_pal:
                msk_tex = msk_pal + 1
    else:
        face_tex = b["face_texture"] + 2 * fields["FaceNumber"]
        face_pal = b["face_palette"] + 2 * fields["FaceNumber"]
        front = b["front_hair_texture"] + fields["FrontHair"]
        fac_tex = b["facial_hair_texture"] + 2 * fields["FacialHair"]
        fac_pal = b["facial_hair_texture"] + 1 + 2 * fields["FacialHair"]
        msk_tex = b["face_accessory_texture"] + 1 + 2 * fields["MasksEtc"]
        msk_pal = b["face_accessory_texture"] + 2 * fields["MasksEtc"]
        # Plus V3 stores some high-index face pairs REVERSED (tex/pal
        # swapped); detect by file shape so the chain stays correct.
        if ft is not None and face_tex <= ft.count and face_pal <= ft.count:
            t, q = ft.read(face_tex), ft.read(face_pal)
            if len(t) != 2056 and len(q) == 2056 and q[:2] == b"\x1f\x3f":
                face_tex, face_pal = face_pal, face_tex
    return {
        "moveset_file": w.moveset,
        "params_file": w.params,
        "appearance_record": (b["default_costume_file"], w.appearance * 38),
        # face/facial-hair/mask entries are pal/tex PAIRS in the file table
        # (ftdb comments: 1D72 pal, 1D73 tex, 1D74 pal, 1D75 tex ...)
        "face_texture": face_tex,
        "face_palette": face_pal,
        "front_hair_texture": front,
        "facial_hair_texture": fac_tex,
        "facial_hair_palette": fac_pal,
        "face_accessory_texture": msk_tex,
        "face_accessory_palette": msk_pal,
        "mask_fields": msk_all,
        "mask_how": msk_how,
        "costume_palette_base": b["costume_palette"],
        "fields": fields,
    }
