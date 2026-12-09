"""The game's own Edit-Mode attire menu lists (files 0x4A56-0x4A67).

These are the lists the SmackDown Mall / Edit-Mode menus show, so they are
the authority for what an appearance-record byte MEANS - the texture-file
comments in the file table can disagree with them.

Format (VPW Studio MenuItems_Costume.cs; verified byte-exact here: every
list 0x4A56-0x4A67 parses with end-of-data exactly at the file end and the
group item counts summing to the header total, on the stock ROM and on
NM_rev_sting_v14):

    u8  groups
    u8  total items
    per group:
        cstring group name            (group headers are Shift-JIS in the
                                       Japanese lists; ascii in NM)
        u8 items, u8 male-selectable, u8 female-selectable
        per item:
            u8 value                  <- the appearance-record byte
            cstring name              <- the name the menu shows
            u8 selectable             0 unknown / 1 male / 2 female / 3 any
            u8 extra                  (per-item set id; the lists use
                                       0x11-0x1E for upper body, 0 for
                                       wrist bands and gloves)

byte == value is confirmed by the stock roster (record 84 GODFATHER has
UpperAttire 12 and the upper-body list's value 12 is named 'Godfather';
record 12 KANE: Gloves 5 -> 'Kane', Wristband 5 -> 'Kane', UpperAttire
60/61 -> 'Kane Top'; record 112 EDGE: RingAttire 42 -> 'Edge', UpperAttire
27 -> 'Edge', EntranceAttire 23 -> 'Edge'; record 4 STEVE AUSTIN:
EntranceAttire 11 -> 'Austin') and by the 15m play-test (RingAttire 34 ->
'Eddie 2', 42 -> 'Edge', Wristband 4 -> 'Taped').

Known quirk: the 15m play-test saw the Upper Body menu name 'Rock Jersey 1'
for UpperAttire 5, where this list says value 5 = 'Rock' and value 41 =
'Rock Jersey 1'. Every other byte/name pair checked (roster + play-test)
matches value == byte, so the list is used as-is and the pair is flagged.

Entrance-attire DEFINITION table (the walkout costume parts, 15o/15p):
ROM 0x5049C (located by entrance_definition_table): 32 big-endian u32 RAM
pointers, entry 0 NULL, ram_to_rom(p) = (p & 0x0FFFFFFF) + 0xC00; the 31
definitions are 0x24 bytes = 18 big-endian u16 slots. The 15o text called
this "6 part pairs"; that model was wrong - the definitions are 18 u16
part slots plus an id, not pairs. Verified part-slot meanings (Project64
bridge, zeroing one slot at a time in entrance value 29 'Trenchcoat',
definition @0x503B8):

    u16 slots 4,5   (27EF/27F5): the coat's chest/shoulders - zeroing them
                    removes the chest/shoulders, the head overlay stays;
    u16 slots 14,15 (27EB/27ED): the head overlay - zeroing them removes
                    the head wrap AND sunglasses, nothing else;
    byte 0x23     (u16 slot 17 low byte, 0x45): NOT a part FTID - an id
                    into a separate "extra parts" table read by the code
                    at RAM 0x8001858C (ROM 0x1918C): class byte table
                    0x80049804[id], slot-code list 0x80049598[class],
                    model lists 0x8004955C[class], count 0x8004958C[class],
                    palette list 0x800496E4[id]. Id 0x45 = the coat tails
                    (palettes 2803/2805, textures 2804/2806).

All other slot meanings (0-3, 6-13, the slot-17 high byte) are UNVERIFIED.
"""

# category -> (menu-list FTID, appearance-record field the byte lives in)
LISTS = {
    "bodytypes":   (0x4A56, "BodyType"),
    "elbow":       (0x4A57, "LeftElbowPad"),
    "entrance":    (0x4A58, "EntranceAttire"),
    "faces":       (0x4A59, "FaceNumber"),
    "boots":       (0x4A5A, "Boots"),
    "facialhair":  (0x4A5B, "FacialHair"),
    "gloves":      (0x4A5C, "Gloves"),
    "hair":        (0x4A5D, "HairType"),
    "fronthair":   (0x4A5E, "FrontHair"),
    "hats":        (0x4A5F, "HatsCaps"),
    "headshape":   (0x4A60, "HeadShape"),
    "knee":        (0x4A61, "LeftKneePad"),
    "masks":       (0x4A62, "MasksEtc"),
    "ring":        (0x4A63, "RingAttire"),
    "tattoo":      (0x4A64, "Tattoo"),
    "upper":       (0x4A65, "UpperAttire"),
    "wrist":       (0x4A66, "Wristband"),
    "weapons":     (0x4A67, "EntranceWeapon"),
}

SELECTABLE = {0: "unknown", 1: "male", 2: "female", 3: "any"}


def category(name):
    """Resolve a user-supplied category name (ring, ring-attire,
    RingAttire, ...) to its canonical key, or None."""
    k = name.strip().lower().replace("-", "").replace("_", "")
    for key, (_fid, field) in LISTS.items():
        if k == key or k == field.lower():
            return key
    return None


def decode(data):
    """MenuItems_Costume bytes -> list of (group, n, male, female, items)
    where items is [(value, name, selectable, extra)]. Raises ValueError if
    the data does not parse exactly."""
    def dec(b):
        try:
            return b.decode("cp932")
        except UnicodeDecodeError:
            return b.decode("latin1")

    if len(data) < 2:
        raise ValueError("menu list too short")
    ngroups, total = data[0], data[1]
    i, groups = 2, []
    for _ in range(ngroups):
        j = data.find(b"\x00", i)
        if j < 0:
            raise ValueError("group name unterminated")
        gname, i = dec(data[i:j]), j + 1
        if i + 3 > len(data):
            raise ValueError("group counts missing")
        n, male, female = data[i], data[i + 1], data[i + 2]
        i += 3
        items = []
        for _k in range(n):
            if i >= len(data):
                raise ValueError("item list runs past the end")
            value = data[i]
            i += 1
            j = data.find(b"\x00", i)
            if j < 0:
                raise ValueError("item name unterminated")
            name, i = dec(data[i:j]), j + 1
            if i + 2 > len(data):
                raise ValueError("item tail missing")
            items.append((value, name, data[i], data[i + 1]))
            i += 2
        groups.append((gname, n, male, female, items))
    if i != len(data):
        raise ValueError(f"parse ends at {i}, file is {len(data)}")
    if sum(len(g[4]) for g in groups) != total:
        raise ValueError("item counts do not sum to the header total")
    return groups


def encode(groups):
    """MenuItems_Costume encoder, inverse of decode (byte-exact on every
    list decode() has accepted: recomplayout proved the round-trip on
    0x4A56, t18b5_facelist.py on 0x4A59)."""
    out = bytearray([len(groups), sum(len(g[4]) for g in groups)])
    for gname, _n, male, female, items in groups:
        out += gname.encode("cp932") + b"\x00"
        out.append(len(items))
        out.append(male)
        out.append(female)
        for value, name, sel, extra in items:
            out.append(value)
            out += name.encode("cp932") + b"\x00"
            out.append(sel)
            out.append(extra)
    return bytes(out)


def items(p, cat):
    """Flat item list of a category: [(value, name, group, selectable,
    extra)]."""
    fid = LISTS[category(cat)][0]
    out = []
    for gname, _n, _m, _f, its in decode(p.read_file(fid)):
        for value, name, sel, extra in its:
            out.append((value, name, gname, sel, extra))
    return out


def name_of(p, cat, value):
    """Menu name the game shows for this record byte (None if the value is
    not in the list)."""
    for value_, name, *_ in items(p, cat):
        if value_ == value:
            return name
    return None


def wearer_index(p, cat):
    """{value: [(costume record, wrestler index, wrestler name)]} for the
    ROM's stock wrestlers - who wears each item."""
    field = LISTS[cat][1]
    from .wrestlers import NM_COSTUME_FIELDS
    off = NM_COSTUME_FIELDS.index(field)
    cf = p.costume_file()
    seen = {}
    for w in p.wrestlers:
        rec = getattr(w, "appearance", None)
        if rec is None or rec * 38 + off >= len(cf):
            continue
        seen.setdefault(cf[rec * 38 + off], []).append((rec, w.index,
                                                        w.name or "?"))
    return seen


def report(p, cat, value=None, name_like=None, max_wearers=10):
    """Printable lines for one category (the attire-items command)."""
    field = LISTS[cat][1]
    fid = LISTS[cat][0]
    subs = [s.lower() for s in (name_like or [])]
    wear = wearer_index(p, cat)
    out = [f"== {cat} ({field} byte {_byte_index(field)}, "
           f"menu list 0x{fid:04X}) =="]
    for val, name, gname, sel, extra in items(p, cat):
        if value is not None and val != value:
            continue
        if subs and not any(s in name.lower() for s in subs):
            continue
        ws = wear.get(val, [])
        who = ", ".join(f"rec{r} {n}" for r, _i, n in ws[:max_wearers])
        if len(ws) > max_wearers:
            who += f" (+{len(ws) - max_wearers} more)"
        out.append(f"  {val:3d} ({val:02X}) {name:<18s} group {gname:<12s} "
                   f"sel={SELECTABLE.get(sel, sel)} n={len(ws):3d} {who}")
    return out


def _byte_index(field):
    from .wrestlers import NM_COSTUME_FIELDS
    return NM_COSTUME_FIELDS.index(field)


# ---------------------------------------------------------------------------
# entrance-attire definitions (the module holding the 15o entrance code;
# the entrance-part CLI drives these). See the entrance-definition layout
# in the module docstring above: 18 u16 slots, texture = palette FTID - 1,
# byte 0x23 is an id into a separate extra-parts table, not a part FTID.
# Verified: slots 4,5 = chest/shoulders and slots 14,15 = head overlay of
# value 29 'Trenchcoat' (bridge); the other slot meanings are unverified.

ENTRANCE_DEF_COUNT = 32
ENTRANCE_DEF_SIZE = 0x24
ENTRANCE_DEF_SLOTS = 18
ENTRANCE_EXTRA_ID = 0x23


def ram_to_rom(p):
    return (p & 0x0FFFFFFF) + 0xC00


def entrance_definition_table(data, lo=0x40000, hi=0x60000):
    """Locate the entrance-attire definition table: 32 u32 RAM pointers,
    entry 0 NULL, the other 31 definitions at a constant 0x24 stride
    (verified: ROM 0x5049C on the stock Rev1 ROM). None if not found."""
    for a in range(lo, hi, 4):
        if int.from_bytes(data[a:a + 4], "big") != 0:
            continue
        tgt, ok = None, True
        for i in range(1, ENTRANCE_DEF_COUNT):
            r = ram_to_rom(int.from_bytes(data[a + i * 4:a + i * 4 + 4],
                                          "big"))
            if not (lo <= r < hi):
                ok = False
                break
            if tgt is not None and r - tgt != ENTRANCE_DEF_SIZE:
                ok = False
                break
            tgt = r
        if ok:
            return a
    return None


def entrance_def_addresses(data, tab):
    """{value: ROM address of the definition} (entry 0 NULL is skipped)."""
    return {w: ram_to_rom(int.from_bytes(data[tab + w * 4:tab + w * 4 + 4],
                                         "big"))
            for w in range(1, ENTRANCE_DEF_COUNT)}


def entrance_slots(data, r0):
    """The 18 big-endian u16 slots of the definition at r0."""
    return [int.from_bytes(data[r0 + j * 2:r0 + j * 2 + 2], "big")
            for j in range(ENTRANCE_DEF_SLOTS)]


def entrance_extra_id(data, r0):
    """Definition byte 0x23: the id into the extra-parts table (the low
    byte of u16 slot 17). Not a part FTID - never clear it."""
    return data[r0 + ENTRANCE_EXTRA_ID]


def parse_entrance_slots(text):
    """'4,5' -> [4, 5] (u16 slot indices 0..17 of the definition)."""
    out = []
    for tok in str(text).split(","):
        tok = tok.strip()
        if not tok:
            continue
        try:
            out.append(int(tok, 0))
        except ValueError:
            raise ValueError(f"not a slot index: {tok!r}")
    return out


def refuse_entrance_slots(slots):
    """Slot indices that cannot be cleared: 16/17 are the extra-parts id,
    anything else is out of range."""
    bad = [s for s in slots if s in (16, 17)]
    if bad:
        return (bad, "slots 16/17 are not part slots: byte 0x23 (the low "
                     "byte of u16 slot 17) is an id into a separate "
                     "extra-parts table (id 0x45 in value 29 = the coat "
                     "tails), not an FTID - refusing to clear it")
    bad = [s for s in slots if not 0 <= s < ENTRANCE_DEF_SLOTS]
    if bad:
        return (bad, f"slot indices must be 0-{ENTRANCE_DEF_SLOTS - 1}")
    return ([], None)


def entrance_users(data, defs, ftids):
    """{other entrance value: sorted FTIDs it also uses} - the sharing
    scan (a shared part must stop a clear: it would change that costume
    too)."""
    want = {x for x in ftids if x}
    out = {}
    for w, r in defs.items():
        used = set(entrance_slots(data, r)) - {0}
        hit = sorted(used & want)
        if hit:
            out[w] = hit
    return out

