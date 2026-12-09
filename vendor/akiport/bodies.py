"""Body build tables in both games (Phase 15k): what a wrestler's body is.

No Mercy (verified against `roms/out/NM_rev_sting_v12.z64`, code sites
0x19730 / 0x1985C / 0x1986C of the appearance-setup function at 0x1963c):

    appearance record byte 0 (BodyType)
      -> u16 map  (24 entries)          build group 0..10
      -> u32 ptr table (11 entries)     -> 20 u16 part-model FTIDs
      -> u16 map  (24 entries)          skin-palette group 0..18
      -> u32 ptr table (19 entries)     -> 20 u16 palette FTIDs
                                            (texture = palette FTID + 1)

The whole block is packed end to end with no free entry and no gap:
0x49120 model tables, 0x49304 palette tables, 0x49648 model map, 0x49678
model pointers, 0x496A4 palette map, 0x496D4 palette pointers, 0x49720 the
259 head-pair records, 0x49B2C the hair-style table.

The part order is fixed by the tables' own file-DB names:

    Pelvis R, Pelvis L, Waist F, Waist B, Chest F, Chest B,
    L LowerLeg, L UpperLeg, L Foot, L Hand, L Fingers, L LowerArm,
    L UpperArm, R LowerLeg, R UpperLeg, R Foot, R LowerArm, R Hand,
    R Fingers, R UpperArm

The neck (0x14ff) and the head/face pair are NOT in these tables: the neck
is an immediate in the code (0x1987c) and the head comes from the
HeadShape/HairType tables (akiport.heads).

The chain the DESIGN line for BodyType named (byte-map 0x4DB98 -> pointer
table 0x4DB64, 13 entries) is NOT the BodyType chain: code site 0x19A48 reads
appearance-record byte 3 to index 0x4DB98 (128 entries, values 0..12), 0x19A60
indexes 0x4DB64 with it, and the sub-record is then indexed by the BodyType
*build group* - it is the attire chain, and its sub-records hold u32 pointer
lists, not 20 model FTIDs. `find_nm()` reports it separately.

Revenge (DESIGN "Revenge" section 2, verified here):

    DefaultCostumePointers[w] + slot*4 -> (Head, Costume, Color1, Color2)
    CostumeDefs[Costume] -> record: unk u8, BodyType u8 (& 0x7F = index),
                              17 x (palette u16, texture u16)
    BodyTypeDefs[BodyType & 0x7F] -> 36 B: 17 model FTIDs + u16 terminator
    HeadDefs[Head] -> head set (12 x u32, tag 0x8003); the Neck/Head/Extra
                       models are NOT resolved - see DESIGN "Phase 15k"

Revenge part order: Pelvis, Stomach, Chest, then per side
Boot, Leg, Foot, Palm, Fingers, Forearm, UpperArm - the same 7 per side as
No Mercy, so the limbs line up 1:1; the torso is 3 parts against No Mercy's
6 (each of NM's pelvis/waist/chest is split front/back or left/right).
"""

import struct

NM_PARTS = [
    "Pelvis Right", "Pelvis Left", "Waist Front", "Waist Back",
    "Chest Front", "Chest Back",
    "L Lower Leg", "L Upper Leg", "L Foot", "L Hand", "L Fingers",
    "L Lower Arm", "L Upper Arm",
    "R Lower Leg", "R Upper Leg", "R Foot", "R Lower Arm", "R Hand",
    "R Fingers", "R Upper Arm",
]
REV_PARTS = [
    "Pelvis", "Stomach", "Chest",
    "L Boot", "L Leg", "L Foot", "L Palm", "L Fingers", "L Forearm",
    "L UpperArm",
    "R Boot", "R Leg", "R Foot", "R Palm", "R Fingers", "R Forearm",
    "R UpperArm",
]
# Revenge slot -> No Mercy slot (None = no counterpart). The limb names line
# up in the same order in both games; the Revenge torso is one mesh where No
# Mercy uses two.
REV_TO_NM = [None, None, None,
             6, 7, 8, 9, 10, 11, 12,
             13, 14, 15, 16, 17, 18, 19]
NM_TO_REV = {nm: rev for rev, nm in enumerate(REV_TO_NM) if nm is not None}
MASKDEF_PARTS = ["Neck", "Head", "Extra"]

RAM = 0x80000000


def ram_to_rom(ptr):
    return (ptr & 0x0FFFFFFF) + 0xC00


def _u16s(d, off, n):
    return [struct.unpack_from(">H", d, off + 2 * i)[0] for i in range(n)]


def _ptrs(d, off, n=64):
    out = []
    for i in range(n):
        v = struct.unpack_from(">I", d, off + 4 * i)[0]
        if not v or v & 0xF0000000 != RAM:
            break
        out.append(ram_to_rom(v))
    return out


def _comment(proj, fid):
    e = proj.ftdb.get(fid)
    return ((e.comment if e else "") or "").strip()


def _type(proj, fid):
    e = proj.ftdb.get(fid)
    return (e.file_type if e else "") or ""


def _runs(proj, d, want_type, want_prefix, size=20, lo=0x4000, hi=None):
    """Offsets where `size` consecutive u16 are files of `want_type` whose
    file-DB comment starts with `want_prefix`."""
    hi = hi or proj.filetable.first_file
    cnt = proj.filetable.count
    out, off = [], lo
    while off + 2 * size <= hi:
        vals = _u16s(d, off, size)
        if all(0x1F0 <= v <= cnt and _type(proj, v) == want_type
               and _comment(proj, v).lower().startswith(want_prefix)
               for v in vals):
            out.append(off)
            off += 2 * size
            continue
        off += 2
    return out


def _ptr_table(d, targets, lo=0x4000, hi=None):
    """The run of u32 RAM pointers whose targets are exactly `targets`."""
    hi = hi or None
    want = set(targets)
    off = lo
    best = None
    while off + 4 <= (hi or len(d)):
        got, i = [], 0
        while True:
            v = struct.unpack_from(">I", d, off + 4 * i)[0] if off + 4 * i + 4 <= len(d) else 0
            if not v or v & 0xF0000000 != RAM or ram_to_rom(v) not in want:
                break
            got.append(ram_to_rom(v))
            i += 1
        if len(got) >= 4:
            if best is None or len(got) > len(best[1]):
                best = (off, got)
            off += 4 * len(got)
            continue
        off += 4
    return best


def find_nm(proj):
    """Locate No Mercy's body tables by structure + file-DB comments.

    Returns a dict: model_map/model_ptrs/model_tables, pal_map/pal_ptrs/
    pal_tables, and the attire chain (attire_map/attire_ptrs)."""
    d = proj.rom.data
    model_tabs = _runs(proj, d, "AkiModel", "[body parts]")
    if len(model_tabs) < 4:
        raise LookupError("no [Body Parts] 20-u16 tables found")
    pt = _ptr_table(d, model_tabs)
    if not pt:
        raise LookupError("no pointer table into the [Body Parts] tables")
    ptrs_off, ptrs = pt
    pal_tabs = _runs(proj, d, "Ci8Palette", "[body/skin]")
    pt1 = _ptr_table(d, pal_tabs)
    if not pt1:
        raise LookupError("no pointer table into the [Body/Skin] tables")
    pal_off, pal_ptrs = pt1
    # A port may paint a palette group whose files are appended (they have no
    # FileTableDB entry, so the comment scan cannot see that group's table).
    # Read the WHOLE contiguous pointer run first - it ends at the first
    # value that is not a RAM pointer - because the palette map below is
    # indexed by group and its largest value is only known afterwards.
    while len(pal_ptrs) < 64:
        v = struct.unpack_from(">I", d, pal_off + 4 * len(pal_ptrs))[0]
        if v & 0xF0000000 != RAM or not 0 <= ram_to_rom(v) < len(d) - 40:
            break
        pal_ptrs.append(ram_to_rom(v))
    pn = 0
    pal_map_off = None
    while struct.unpack_from(">H", d, pal_off - 2 * (pn + 1))[0] < len(pal_ptrs):
        pn += 1
        pal_map_off = pal_off - 2 * pn
        if pn > 64:
            break
    need = max(_u16s(d, pal_map_off, pn)) + 1
    if need > len(pal_ptrs):
        raise LookupError(f"palette map at {pal_map_off:#x} selects group "
                          f"{need - 1}, past the {len(pal_ptrs)} pointers at "
                          f"{pal_off:#x}")
    # Both maps are indexed by the same appearance-record byte, so the model
    # map is the same length and ends where the model pointer table starts.
    map_off = ptrs_off - 2 * pn
    n = pn
    assert map_off + 2 * n == ptrs_off and ptrs_off + 4 * len(ptrs) == pal_map_off, (
        hex(map_off), hex(ptrs_off), hex(pal_map_off))
    mvals = _u16s(d, map_off, n)
    assert max(mvals) < len(ptrs), mvals
    # the attire chain: a 128-entry byte map indexed by appearance-record
    # byte 3 (code site 0x19A48) -> a u32 pointer table (0x19A60) whose
    # sub-records are indexed by the BodyType build group.
    attire_tabs = _runs(proj, d, "AkiModel", "[attire parts]")
    attire = None
    if attire_tabs:
        pt2 = _ptr_table(d, attire_tabs)
        if pt2:
            attire = pt2
    return {
        "model_map": map_off, "model_map_len": n,
        "model_ptrs": ptrs_off, "model_ptrs_len": len(ptrs),
        "model_tables": ptrs,
        "pal_map": pal_map_off, "pal_map_len": pn,
        "pal_ptrs": pal_off, "pal_ptrs_len": len(pal_ptrs),
        "pal_tables": pal_ptrs,
        "attire_map": attire[0] if attire else None,
        "attire_ptrs_len": len(attire[1]) if attire else 0,
    }


def nm_record_body(proj, tab, rec):
    """(build group, [20 model FTIDs], [20 palette FTIDs]) for one 38 B
    appearance record."""
    d = proj.rom.data
    bt = rec[0]
    if bt >= tab["model_map_len"]:
        return None, [], []
    g = struct.unpack_from(">H", d, tab["model_map"] + 2 * bt)[0]
    pg = struct.unpack_from(">H", d, tab["pal_map"] + 2 * bt)[0]
    if g >= tab["model_ptrs_len"]:
        return g, [], []
    models = _u16s(d, ram_to_rom(struct.unpack_from(
        ">I", d, tab["model_ptrs"] + 4 * g)[0]), 20)
    pals = (_u16s(d, ram_to_rom(struct.unpack_from(
        ">I", d, tab["pal_ptrs"] + 4 * pg)[0]), 20)
        if pg < tab["pal_ptrs_len"] else [])
    return g, models, pals


def nm_capacity(proj, tab):
    """Free BodyType values, free build groups, and the space after each
    table block, over every appearance record in the ROM."""
    d = proj.rom.data
    cf = proj.costume_file()
    n = len(cf) // 38
    bt_used, g_used, pg_used = set(), set(), set()
    for i in range(n):
        bt = cf[i * 38]
        bt_used.add(bt)
        if bt < tab["model_map_len"]:
            g = struct.unpack_from(">H", d, tab["model_map"] + 2 * bt)[0]
            pg = struct.unpack_from(">H", d, tab["pal_map"] + 2 * bt)[0]
            g_used.add(g)
            pg_used.add(pg)
    model_end = max(tab["model_tables"]) + 40
    pal_end = max(tab["pal_tables"]) + 40
    return {
        "records": n,
        "body_types_used": sorted(bt_used),
        "body_types_free": [v for v in range(tab["model_map_len"])
                            if v not in bt_used],
        "groups_used": sorted(g_used),
        "groups_free": [g for g in range(tab["model_ptrs_len"])
                        if g not in g_used],
        "pal_groups_used": sorted(pg_used),
        "pal_groups_free": [g for g in range(tab["pal_ptrs_len"])
                            if g not in pg_used],
        "model_table_stride": tab["model_tables"][1] - tab["model_tables"][0],
        "model_block_end": model_end,
        "next_data_after_models": min(t for t in tab["pal_tables"]
                                      if t >= model_end),
        "pal_block_end": pal_end,
        "next_data_after_pals": min(o for o in
                                    [tab["model_map"], tab["pal_map"]]
                                    if o >= pal_end),
        "ptrs_end_after": tab["model_ptrs"] + 4 * tab["model_ptrs_len"],
        "next_data_after_model_ptrs": tab["pal_map"],
    }


def nm_head_pairs(proj, start=0x49720, end=0x49B2C):
    """The (head model, face model) record block the HeadShape/HairType lists
    point into: (records, free slots). Every slot is a non-zero pair, so the
    block is full; `end` is the hair-style table that follows it."""
    d = proj.rom.data
    used, free = [], []
    for off in range(start, end, 4):
        h, f = struct.unpack_from(">H", d, off)[0], struct.unpack_from(
            ">H", d, off + 2)[0]
        (used if h and f else free).append(off)
    return {"start": start, "end": end, "records": len(used),
            "free": free}


def nm_hair_styles(proj, off=0x49B2C, n=32):
    """The hair-style table: u16 FTID pairs, zero entries are free slots."""
    d = proj.rom.data
    free = [off + 4 * i for i in range(n)
            if struct.unpack_from(">I", d, off + 4 * i)[0] == 0]
    return {"start": off, "entries": n, "free": len(free)}


# ---------------------------------------------------------------- Revenge

RV_BODYTYPEDEFS = 0x323F0            # DESIGN "Revenge recon": BodyTypeDefs


def rev_body_set(proj, record_index, slot=0):
    """The whole Revenge body of one record: (BodyType, def offset,
    [(part, model FTID, palette FTID, texture FTID) x 17]).

    15m: the slot bytes are looked up by the wrestler CODE (id4), not by
    flat record order, and the costume byte indexes the body class's
    CostumeDefs slice (revenge.slot_record / costume_defs_list)."""
    from . import revenge
    w = revenge.wrestlers(proj)[record_index]
    _set_off, slots = revenge.slot_record(proj, w["id4"])
    head, costume, _c1, _c2 = slots[slot]
    cls = revenge.body_class(proj, w["id4"])
    _lst, base = revenge.costume_defs_list(proj, cls)
    cidx = base + costume - 1
    d = proj.rom.data
    coff = ram_to_rom(struct.unpack_from(
        ">I", d, proj.locations.costume_defs_ptr + cidx * 4)[0])
    leaf = ram_to_rom(struct.unpack_from(">I", d, coff)[0])
    raw = proj.rom.read(leaf, 72)
    bt = raw[1] & 0x7F
    pairs = [struct.unpack_from(">HH", raw, 2 + 4 * k) for k in range(17)]
    def_off = ram_to_rom(struct.unpack_from(
        ">I", proj.rom.read(RV_BODYTYPEDEFS + bt * 4, 4), 0)[0])
    models = _u16s(d, def_off, 17)
    return (bt, raw[1] >> 7, def_off, head,
            [(REV_PARTS[i], models[i], pairs[i][0], pairs[i][1])
             for i in range(17)])


def nm_body_set(proj, tab, record_index):
    """The body No Mercy uses for one appearance record: (BodyType, model
    group, palette group, [(part, model FTID, palette FTID) x 20])."""
    cf = proj.costume_file()
    rec = cf[record_index * 38:record_index * 38 + 38]
    g, models, pals = nm_record_body(proj, tab, rec)
    return (rec[0], g, rec[28], rec[30],
            [(NM_PARTS[i], models[i], pals[i]) for i in range(20)])

def rev_costume_def(proj, costume):
    """CostumeDefs[costume] -> (record offset, unk, BodyType byte,
    17 (palette, texture) pairs)."""
    cdp = proj.locations.costume_defs_ptr
    off = ram_to_rom(struct.unpack_from(">I", proj.rom.read(cdp + costume * 4,
                                                            4), 0)[0])
    subs = _ptrs(proj.rom.data, off, 4)
    target = subs[0] if subs else off
    raw = proj.rom.read(target, 70)
    pairs = [struct.unpack_from(">HH", raw, 2 + 4 * k) for k in range(17)]
    return target, raw[0], raw[1], pairs


def rev_body_defs(proj):
    """BodyTypeDefs: the pointer table (located by evidence) and its 36 B
    records = 17 model FTIDs + u16 terminator."""
    cache = getattr(proj, "_rev_body_defs", None)
    if cache:
        return cache
    d = proj.rom.data
    cnt = proj.filetable.count
    runs = _runs(proj, d, "AkiModel", "", size=17, lo=0x4000,
                 hi=proj.filetable.first_file)
    # keep only runs that sit at the start of a 4-byte-pointer table entry's
    # target and are followed by a zero terminator
    tabs = [r for r in runs
            if struct.unpack_from(">H", d, r + 34)[0] == 0
            and all(_type(proj, v) == "AkiModel" for v in _u16s(d, r, 17))]
    pt = _ptr_table(d, tabs)
    if not pt or len(pt[1]) < 20:
        raise LookupError("Revenge BodyTypeDefs not found")
    proj._rev_body_defs = pt
    return pt


def rev_body_models(proj, body_index):
    off = ram_to_rom(struct.unpack_from(
        ">I", proj.rom.read(rev_body_defs(proj)[0] + 4 * body_index, 4),
        0)[0])
    return off, _u16s(proj.rom.data, off, 18)


# ------------------------------------------------------------- model stats

TEXTURE_TYPES = {"Ci4Texture", "Ci8Texture", "AkiTexture", "DoubleTex",
                 "RawCi4TexPal", "RawCi8Texture", "OneBppTexture"}


def model_stats(proj, fid):
    """One model file: header, counts, and how it is painted.

    'flat' = every vertex of the mesh carries the same UV (or the part has
    no texture file), so the part reads as one solid colour; 'textured' =
    the mesh samples a real tile."""
    from .model import Model
    plain = proj.read_file(fid)
    raw = proj.filetable.read_raw(fid)
    m = Model(plain, fid)
    uv = m.uv_texels(64, 64)
    spread = ({v[3] for v in m.verts}, {v[4] for v in m.verts})
    return {
        "fid": fid, "type": _type(proj, fid), "comment": _comment(proj, fid),
        "size": len(plain), "raw": len(raw), "encoded": len(raw) != len(plain),
        "scale": m.scale, "unit": m.unit, "nverts": m.nverts,
        "nfaces": m.nfaces, "texsize": m.texsize,
        "uv_u": sorted(spread[0]), "uv_v": sorted(spread[1]),
        "flat": len(spread[0]) <= 1 and len(spread[1]) <= 1,
        "box": m.box(),
    }
