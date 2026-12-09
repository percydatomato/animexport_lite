"""Phase 15q/15r: move No Mercy's body pointer tables into dead code, then
give a BODY its own meshes WITHOUT a new build group.

The body block itself (Phase 15k) is packed with no free entry: the model
pointer table ends exactly where the palette map begins, so a 12th model
group cannot be appended in place. The two POINTER TABLES are therefore
relocated into the dead function the reviewer proved unreferenced (ROM
0xDAEC-0xDE2F, RAM 0x8000CEEC; facts in `akiport/codepatch.py`), and the two
code sites that read them are re-pointed with `codepatch.patch_lui_lo`. The
two u16 maps do NOT move, so every other reader of the maps (the model map is
also read at 0x157D8 / 0x157FC, the palette map at 0x1984C/0x19850) stays
valid.

WHY A NEW BUILD GROUP IS REFUSED (15r, from the v17b play-test crash): the
model map value ($s6 at 0x19730) is the BUILD GROUP, and it does not only
index the model pointer table. It also indexes per-build ATTIRE tables that
hold exactly 11 entries (groups 0-10):

    0x19A60  set table RAM 0x8004CF64 (13 sets; record byte 3 -> byte map
             0x8004CF98), entry [group] -> a1 -> fn 0x800187B0 (ROM 0x193B0),
             which skips only NULL and then does lh ($a1): a junk entry 11
             faults (set 2 = 0x12E612E7 -> v17b: AddressError reading Vaddr
             12E612E7)
    0x19AF0  set table RAM 0x8004EB60 (via byte map 0x8004EB98), [group]
    0x19B68  byte table RAM 0x8004D4DC [group]
    0x19C0C  table RAM 0x8004F824 [id] -> list [group] -> fn 0x800187B0
    and the build group also goes to game logic: 0x157E0 -> jal 0x80011528,
    and 0x15804 -> stored per player at 0x80070D0A.

So no body command may ever write a model map value >= 11
(`check_build_group`). A new BODY instead keeps a stock build group (its
model map entry stays 0-10, which also keeps the attire chain and the game
logic consistent) and gets its own meshes from a BODYTYPE-keyed model
pointer table (15r):

    0x19844 00021840 sll  v1,v0,1     (v0 was doubled at 0x19840: v1 = BT*4)
    0x19848 3C018005 lui  at,0x8005
    0x1984C 00220821 addu at,at,v0
    0x19850 84228AA4 lh   v0,-0x755C(at)   (palette map[BodyType])

which is the stock 0x19844-0x19850 sequence shifted one word with `sll
v1,s0,2` (build group*4) replaced by `sll v1,v0,1` at 0x19844; v1 is dead
after the addu at 0x19858 (the jal at 0x19874 clobbers it, and the next read
of v1 at 0x19A4C redefines it - asserted with `codepatch.reg_reads`), so the
model site 0x19854-0x1985C can index the new table by BODYTYPE.

Free-space layout (ROM offsets; RAM = ROM - 0xC00 + 0x80000000):

    0xDAEC  guard "jr ra / nop"                        8 B
    0xDAF8  model pointer table,   16 u32 slots       64 B   RAM 0x8000CEF8
    0xDB38  palette pointer table, 24 u32 slots       96 B   RAM 0x8000CF38
    0xDB98  (15q stage B) model list slot, UNUSED     44 B   RAM 0x8000CF98
    0xDBC8  (15q stage B) palette list                44 B   RAM 0x8000CFC8
    0xDBF8  (15r) BodyType-keyed model table, 24 u32  96 B   RAM 0x8000CFF8
    0xDC58  (15r) new model list (20 u16, 0x2C)       44 B   RAM 0x8000D058
    ends 0xDC84; the dead function ends 0xDE30 -> 428 B spare

The 15q model-list slot stays unused (it is what a refused 12th build group
would have used; the reviewer's v17c still carried bytes at 0xDB98-0xDBBF,
the tool's does not). Everything the tables point at (the 20-entry model /
palette FTID lists) is already in the file area and does not move; a new
group or list reuses existing files, so no file is added and the file table
is untouched.

15s: the two u16 maps and the BodyType-keyed model table GROW to 32 entries
(each copied to a new home in the dead space, all five code sites that read
them re-pointed), so BodyTypes 24-31 exist without touching the maps' stock
layout; `body-repair-shared` restores the stock CAW body data (model map
entry 18, palette groups 16/18's lists, the BT-table entry 18) that 15k/15l
overwrote, moving the painted lists to new palette groups 20/21; and the
MenuGuard refuses any command whose writes change what a BodyType the CAW
body menu (list 0x4A56) offers draws, unless the result is exactly stock.

Locating: nothing here hardcodes a table address. The two maps are read out
of the code that indexes them (`lh` immediates - the palette map's `lh` sits
at 0x1984C before the 15r rewrite and at 0x19850 after it), and each OLD
pointer table is the u32 RAM-pointer run that starts where its map ends -
which is still there after the relocation, because the relocation leaves the
old tables in place, unchanged and unreferenced. After 15s the maps are in
the dead space (the sites decode to dead-space addresses) and are 32 entries.
"""

import struct

from . import attire, codepatch

MODEL_SLOTS = 16          # room for the 11 stock groups + a 12th
PAL_SLOTS = 24            # room for the 19 stock groups + a 20th
LIST_STRIDE = 0x2C        # the stock model/palette list stride
LIST_PARTS = 20
GUARD_SIZE = 8
MAP_LEN = 24              # the stock body maps: 24 u16, indexed by BodyType
MAP_LEN_EXT = 32          # 15s: the relocated maps and BT table are 32 wide
                          # (BodyTypes 24-31 are outside the CAW body menu)
MAP_LEN_EXT2 = 64         # jer1 r3: extend64 widens the maps, the BT table
                          # and the palette pointer table to 64 entries
                          # (the menu proxy hook is widened with them)
HOOK_ROM = 0xDDB0         # 15t2: first word after the maps (the menu hook);
                          # the 64-entry maps end exactly at it

DEAD_LO, DEAD_HI = codepatch.DEAD_LO, codepatch.DEAD_HI
DEAD_RAM = codepatch.DEAD_RAM

# the dead function's own prologue / epilogue / next function, exactly as the
# reviewer measured them
DEAD_WORDS = {DEAD_LO: 0x27BDFF78,          # addiu sp,sp,-0x88
              DEAD_HI - 8: 0x03E00008,      # jr ra
              DEAD_HI - 4: 0x27BD0088,      # addiu sp,sp,0x88
              DEAD_HI: 0x27BDFFE8}          # the NEXT function: addiu -0x18

# the two code sites that read the pointer tables, exactly as recorded
MODEL_SITE_WORDS = (0x3C068005, 0x00C33021, 0x8CC68A78)   # lui/addu/lw $a2
PAL_SITE_WORDS = (0x3C078005, 0x00E23821, 0x8CE78AD4)     # lui/addu/lw $a3
# the two code sites that read the u16 maps (these immediates never change)
MODEL_MAP_SITE = (0x19728, 0x19730)   # lui $v1,0x8005 / addu / lh -0x75b8
PAL_MAP_SITE = (0x19844, 0x1984C)     # lui $at,0x8005 / addu / lh -0x755c
PAL_MAP_SITE_15R = (0x19848, 0x19850)  # after 15r the lui/lh sit one slot lower

# 15s: ALL FIVE code sites that read the two maps or the BT-keyed model
# table; body-bodytype-extend re-points every one of them (0x157E0 reads a
# map BYTE and keeps its +1 offset). kind = which new table it moves to.
EXT_SITES = ((0x157D8, 0x157E0, "model_map", 1),
             (0x157FC, 0x15804, "model_map", 0),
             (MODEL_MAP_SITE[0], MODEL_MAP_SITE[1], "model_map", 0),
             (PAL_MAP_SITE_15R[0], PAL_MAP_SITE_15R[1], "pal_map", 0),
             (codepatch.MODEL_SITE, codepatch.MODEL_SITE + 8, "bt", 0))

# the four words 0x19844-0x19850: stock (model site indexed by build group*4)
# and 15r (indexed by BodyType*4; the lh shifted down, sll v1,s0,2 -> sll
# v1,v0,1 at 0x19844 because 0x19840 already doubled v0)
PAL_MAP_WORDS_STOCK = (0x3C018005, 0x00220821, 0x84228AA4, 0x00101880)
PAL_MAP_WORDS_BTKEYED = (0x00021840, 0x3C018005, 0x00220821, 0x84228AA4)
V1 = 3                        # $v1, the model-site index register
V1_SITE = 0x19858             # addu $a2,$a2,$v1: its only read
V1_SCAN = (0x19858, 0x19874)  # to the jal at 0x19874, which clobbers v1

MAX_BUILD_GROUP = 10          # the per-build attire tables hold 11 entries

ATTIRE_TABLES = ("0x19A60 / 0x19AF0 / 0x19B68 / 0x19C0C")


class Refusal(Exception):
    """A check failed: the command writes nothing and exits 1."""


def check_build_group(value, what):
    """Every body command's guard: a model map value (the BUILD GROUP) must
    stay 0-10, because the build group also indexes the per-build attire
    tables, which hold exactly 11 entries. Raises Refusal otherwise."""
    if value > MAX_BUILD_GROUP:
        raise Refusal(
            f"{what} would be build group {value} (max {MAX_BUILD_GROUP}): "
            f"the build group also indexes the per-build attire tables "
            f"{ATTIRE_TABLES}, which hold exactly {MAX_BUILD_GROUP + 1} "
            f"entries (groups 0-{MAX_BUILD_GROUP}); entry 11 is past the "
            f"list and the game loads a junk pointer and faults (v17b: "
            f"AddressError reading Vaddr 0x12E612E7). A new body must keep a "
            f"stock build group and get its meshes from the BodyType-keyed "
            f"model table (body-mesh-table / body-mesh-set)")


def layout():
    """The free-space layout inside the dead function (ROM offsets)."""
    lay = {"guard": DEAD_LO}
    off = lay["guard"] + GUARD_SIZE
    lay["model_ptrs"] = -(-off // 8) * 8
    off = lay["model_ptrs"] + 4 * MODEL_SLOTS
    lay["pal_ptrs"] = -(-off // 8) * 8
    off = lay["pal_ptrs"] + 4 * PAL_SLOTS
    lay["model_list"] = -(-off // 8) * 8
    off = lay["model_list"] + LIST_STRIDE
    lay["pal_list"] = -(-off // 8) * 8
    off = lay["pal_list"] + LIST_STRIDE
    lay["end"] = off
    if lay["end"] > DEAD_HI:
        raise Refusal(f"the free-space layout ends {lay['end']:#x}, past the "
                      f"dead function at {DEAD_HI:#x}")
    return lay


def _u16s(d, off, n):
    return [struct.unpack_from(">H", d, off + 2 * i)[0] for i in range(n)]


def _u32s(d, off, n):
    return [struct.unpack_from(">I", d, off + 4 * i)[0] for i in range(n)]


def _site(d, pair):
    """The ROM address a lui/add/load site reads (refuses a bad shape)."""
    lui_off, mem_off = pair
    w, x = struct.unpack_from(">I", d, lui_off)[0], \
        struct.unpack_from(">I", d, mem_off)[0]
    if w >> 26 != codepatch.LUI or (x >> 26) not in codepatch.LSU:
        raise Refusal(f"code site {lui_off:#x} does not decode to a lui/load "
                      f"pair ({w:08X} / {x:08X})")
    return codepatch.ram_to_rom(codepatch.site_addr(d, lui_off, mem_off))


def _ptr_run(d, off, cap=64):
    """Length of the u32 RAM-pointer run at off."""
    n = 0
    while n < cap:
        v = struct.unpack_from(">I", d, off + 4 * n)[0]
        if v & 0xF0000000 != codepatch.RAM_BASE or \
                codepatch.ram_to_rom(v) >= len(d) - 2 * LIST_PARTS:
            break
        n += 1
    return n


def locate(d):
    """The body chain as it is NOW: both maps (from the code that indexes
    them), both OLD pointer tables (the pointer run after each map) and the
    tables the code actually reads (`tables`).

    Works on a stock-layout ROM and on a relocated one: the relocation never
    edits the old tables or the maps. After the 15r rewrite the palette
    map's `lh` sits at 0x19850 instead of 0x1984C; both are tried. After the
    15s extension the maps themselves are in the dead space, are 32 entries
    (`map_len`), and the old maps/pointer tables are unreferenced leftovers
    locate() does not report (`old_*` are None/0)."""
    pal_pair = PAL_MAP_SITE
    try:
        _site(d, pal_pair)
    except Refusal:
        pal_pair = PAL_MAP_SITE_15R
    tab = {"model_map": _site(d, MODEL_MAP_SITE),
           "pal_map": _site(d, pal_pair)}
    extended = DEAD_LO <= tab["model_map"] < DEAD_HI
    tab["map_len"] = MAP_LEN_EXT if extended else MAP_LEN
    if extended:
        lay = layout()
        tab["bt_table"] = _site(d, (codepatch.MODEL_SITE,
                                    codepatch.MODEL_SITE + 8))
        tab["model_ptrs"] = lay["model_ptrs"]
        tab["pal_ptrs"] = _site(d, (codepatch.PAL_SITE,
                                    codepatch.PAL_SITE + 8))
        if DEAD2_LO <= tab["pal_ptrs"] < DEAD2_TAIL:
            tab["map_len"] = MAP_LEN_EXT2   # r3: 64-entry tables
        tab["old_model_ptrs"] = tab["old_pal_ptrs"] = None
        tab["old_model_n"] = tab["old_pal_n"] = 0
    else:
        tab["old_model_ptrs"] = tab["model_map"] + 2 * MAP_LEN
        tab["old_pal_ptrs"] = tab["pal_map"] + 2 * MAP_LEN
        tab["old_model_n"] = _ptr_run(d, tab["old_model_ptrs"])
        tab["old_pal_n"] = _ptr_run(d, tab["old_pal_ptrs"])
        tab["model_ptrs"], tab["pal_ptrs"] = tables(d)
        try:
            bt_tab, keyed = bt_state(d)
        except Refusal:
            bt_tab, keyed = None, False
        if keyed:
            # 15r: the code's model site reads the BT-keyed table, not the
            # model pointer table; the pointer table stays where relocate
            # put it and is what the BT entries were built from
            if DEAD_LO <= bt_tab < DEAD_HI:
                lay = layout()
                tab["model_ptrs"], tab["pal_ptrs"] = (lay["model_ptrs"],
                                                      lay["pal_ptrs"])
            tab["bt_table"] = bt_tab
    tab["model_n"] = len(table_ptrs(d, tab["model_ptrs"], MODEL_SLOTS))
    tab["pal_n"] = len(table_ptrs(d, tab["pal_ptrs"], pal_cap(d, tab)))
    mv, pv = _u16s(d, tab["model_map"], tab["map_len"]), \
        _u16s(d, tab["pal_map"], tab["map_len"])
    if max(mv) >= tab["model_n"] or max(pv) >= tab["pal_n"]:
        raise Refusal(f"the body maps at {tab['model_map']:#x}/"
                      f"{tab['pal_map']:#x} select groups past the tables "
                      f"the code reads ({tab['model_n']}/{tab['pal_n']} "
                      f"entries at {tab['model_ptrs']:#x}/"
                      f"{tab['pal_ptrs']:#x})")
    return tab


def tables(d, tab=None):
    """Where the two pointer tables the CODE reads are: (model_rom,
    palette_rom). Stock layout -> the old tables; relocated -> the free
    space. (`tab` is accepted for symmetry; the answer comes from the code
    sites.)"""
    return (_site(d, (codepatch.MODEL_SITE, codepatch.MODEL_SITE + 8)),
            _site(d, (codepatch.PAL_SITE, codepatch.PAL_SITE + 8)))


def table_ptrs(d, off, cap):
    """The non-zero u32 RAM pointers of a pointer table."""
    return [v for v in _u32s(d, off, cap) if v]


def pal_cap(d, tab):
    """18b: the visible length of the palette pointer table: PAL_SLOTS, or
    more once body-palette-extend has claimed the proven-dead words after
    the relocated table (r3: up to MAP_LEN_EXT2 once body-bodytype-extend64
    has moved the table to dead function 2), never past the table capacity.
    Every consumer that walks the palette table must cap with THIS, not with
    PAL_SLOTS, or the extended groups stay invisible (revbody's paint path
    included)."""
    cap2 = MAP_LEN_EXT2 if DEAD2_LO <= tab["pal_ptrs"] < DEAD2_TAIL \
        else MAP_LEN_EXT
    return max(PAL_SLOTS, _ptr_run(d, tab["pal_ptrs"], cap2))


def group_ftids(d, table_rom, group, cap=MODEL_SLOTS, parts=LIST_PARTS):
    """The 20 u16 FTIDs of one build group of a pointer table."""
    ptrs = table_ptrs(d, table_rom, cap)
    if group >= len(ptrs):
        raise Refusal(f"group {group} is past the {len(ptrs)} entries of the "
                      f"table at {table_rom:#x}")
    return _u16s(d, codepatch.ram_to_rom(ptrs[group]), parts)


def check_dead_code(d):
    """The dead function must be exactly what the reviewer measured, and
    nothing in the ROM may reference it. Raises Refusal otherwise."""
    for off, want in DEAD_WORDS.items():
        got = struct.unpack_from(">I", d, off)[0]
        if got != want:
            raise Refusal(f"{off:#x}: expected the dead function word "
                          f"{want:08X}, found {got:08X} - the free space is "
                          f"not free (already relocated?)")
    refs = codepatch.find_refs(d, DEAD_RAM, DEAD_RAM + (DEAD_HI - DEAD_LO))
    if refs:
        raise Refusal("the dead function is referenced: "
                      + ", ".join(f"{r['kind']}@{r['at']:#x}" for r in refs))


def check_stock_sites(d, tab):
    """The two table sites must still be the reviewer's words and must point
    at the tables `locate` found. Raises Refusal otherwise."""
    for site, words, key in ((codepatch.MODEL_SITE, MODEL_SITE_WORDS,
                              "old_model_ptrs"),
                             (codepatch.PAL_SITE, PAL_SITE_WORDS,
                              "old_pal_ptrs")):
        got = tuple(_u32s(d, site, 3))
        if got != words:
            raise Refusal(f"code site {site:#x}: expected "
                          + " ".join(f"{w:08X}" for w in words)
                          + ", found " + " ".join(f"{w:08X}" for w in got)
                          + " - the body chain is not the stock one")
        ram = codepatch.rom_to_ram(tab[key])
        now = codepatch.site_addr(d, site, site + 8)
        if now != ram:
            raise Refusal(f"code site {site:#x} reads {now:#010x}, not the "
                          f"table at {ram:#010x}")


def body_type_check(proj, tab, bt):
    """(ok, why): may this BodyType be claimed for a new build group?

    Free means: no appearance record uses it, and no Create-A-Wrestler menu
    offers it (the body list is the Edit-Mode AkiText list 0x4A56)."""
    if bt >= tab["map_len"]:
        return False, (f"BodyType {bt} is past the {tab['map_len']}-entry "
                       f"body maps at {tab['model_map']:#x}")
    cf = proj.costume_file()
    users = [i for i in range(len(cf) // 38) if cf[i * 38] == bt]
    if users:
        return False, (f"BodyType {bt} is used by {len(users)} appearance "
                       f"record(s): {users[:8]}")
    offered = {v for v, *_ in attire.items(proj, "bodytypes")}
    if bt in offered:
        return False, (f"BodyType {bt} is offered by the Create-A-Wrestler "
                       f"body menu (list 0x{attire.LISTS['bodytypes'][0]:04X})")
    return True, "free"


def free_bodytypes(proj, tab):
    """Every BodyType the maps can index that no record uses and no CAW body
    menu offers."""
    offered = {v for v, *_ in attire.items(proj, "bodytypes")}
    cf = proj.costume_file()
    used = {cf[i * 38] for i in range(len(cf) // 38)}
    return [bt for bt in range(tab["map_len"])
            if bt not in used and bt not in offered]


def relocate(d, tab, guard=None):
    """Stage A: guard the dead function, copy both pointer tables into it,
    and re-point the two code sites. `d` is the ROM bytearray; it is written
    only after every check has passed. Returns the report."""
    if DEAD_LO <= tab["model_map"] < DEAD_HI:
        raise Refusal("the body maps are already extended into the dead "
                      "space: nothing to do")
    if tab["old_model_ptrs"] is None or tab["old_model_n"] >= MODEL_SLOTS:
        raise Refusal(f"the model pointer table already has "
                      f"{tab['old_model_n']} entries - nothing to gain")
    if tab["old_pal_n"] >= PAL_SLOTS:
        raise Refusal(f"the palette pointer table already has "
                      f"{tab['old_pal_n']} entries - nothing to gain")
    lay = layout()
    check_dead_code(d)
    check_stock_sites(d, tab)
    if guard is not None:
        guard.check(d, tab, {}, "body-relocate")

    old_m_ram = codepatch.rom_to_ram(tab["old_model_ptrs"])
    old_p_ram = codepatch.rom_to_ram(tab["old_pal_ptrs"])
    old_m_rng = (old_m_ram, old_m_ram + 4 * tab["old_model_n"])
    old_p_rng = (old_p_ram, old_p_ram + 4 * tab["old_pal_n"])
    m_ram = codepatch.rom_to_ram(lay["model_ptrs"])
    p_ram = codepatch.rom_to_ram(lay["pal_ptrs"])
    new_m_rng = (m_ram, m_ram + 4 * MODEL_SLOTS)
    new_p_rng = (p_ram, p_ram + 4 * PAL_SLOTS)

    # exactly one code reference each on the old ranges ...
    for rng, want_site, name in ((old_m_rng, codepatch.MODEL_SITE + 8,
                                  "model"),
                                 (old_p_rng, codepatch.PAL_SITE + 8,
                                  "palette")):
        code = codepatch.code_refs(codepatch.find_refs(d, rng[0], rng[1]))
        if len(code) != 1 or code[0]["at"] != want_site:
            raise Refusal(f"the {name} pointer table range {rng[0]:#010x} "
                          f"has {len(code)} code reference(s) "
                          + str([(c['at'], c['kind']) for c in code])
                          + f", expected exactly one at {want_site:#x}")
    # ... and none at all on the new ranges (before the patch)
    for rng, name in ((new_m_rng, "model"), (new_p_rng, "palette")):
        refs = codepatch.find_refs(d, rng[0], rng[1])
        if refs:
            raise Refusal(f"the new {name} table range {rng[0]:#010x} is "
                          f"already referenced: "
                          + ", ".join(f"{r['kind']}@{r['at']:#x}"
                                      for r in refs))

    rep = {"layout": lay,
           "model": {"old_ram": old_m_ram, "new_ram": m_ram,
                     "rom_old": tab["old_model_ptrs"],
                     "rom_new": lay["model_ptrs"],
                     "n": tab["old_model_n"], "cap": MODEL_SLOTS},
           "pal": {"old_ram": old_p_ram, "new_ram": p_ram,
                   "rom_old": tab["old_pal_ptrs"],
                   "rom_new": lay["pal_ptrs"],
                   "n": tab["old_pal_n"], "cap": PAL_SLOTS}}

    rep["guard"] = codepatch.write_guard(d, lay["guard"])
    d[lay["model_ptrs"]:lay["model_ptrs"] + 4 * MODEL_SLOTS] = b"\x00" * (
        4 * MODEL_SLOTS)
    d[lay["pal_ptrs"]:lay["pal_ptrs"] + 4 * PAL_SLOTS] = b"\x00" * (
        4 * PAL_SLOTS)
    d[lay["model_ptrs"]:lay["model_ptrs"] + 4 * tab["old_model_n"]] = \
        bytes(d[tab["old_model_ptrs"]:tab["old_model_ptrs"]
                + 4 * tab["old_model_n"]])
    d[lay["pal_ptrs"]:lay["pal_ptrs"] + 4 * tab["old_pal_n"]] = \
        bytes(d[tab["old_pal_ptrs"]:tab["old_pal_ptrs"]
                + 4 * tab["old_pal_n"]])
    rep["model"]["patch"] = codepatch.patch_lui_lo(
        d, codepatch.MODEL_SITE, codepatch.MODEL_SITE + 8, m_ram)
    rep["pal"]["patch"] = codepatch.patch_lui_lo(
        d, codepatch.PAL_SITE, codepatch.PAL_SITE + 8, p_ram)

    # after the patch: the old tables are unreferenced, the new ones exactly
    # once each
    for rng, name in ((old_m_rng, "old model"), (old_p_rng, "old palette")):
        code = codepatch.code_refs(codepatch.find_refs(d, rng[0], rng[1]))
        if code:
            raise Refusal(f"after the patch the {name} range "
                          f"{rng[0]:#010x} is still referenced by "
                          + ", ".join(f"{c['kind']}@{c['at']:#x}"
                                      for c in code))
    for rng, want, name, key in ((new_m_rng, codepatch.MODEL_SITE + 8,
                                  "new model", "model"),
                                 (new_p_rng, codepatch.PAL_SITE + 8,
                                  "new palette", "pal")):
        refs = codepatch.find_refs(d, rng[0], rng[1])
        code = codepatch.code_refs(refs)
        if len(code) != 1 or code[0]["at"] != want:
            raise Refusal(f"after the patch the {name} range "
                          f"{rng[0]:#010x} has "
                          + str([(c['at'], c['kind']) for c in code])
                          + f", expected exactly one at {want:#x}")
        rep[key]["refs"] = refs
    return rep


def check_guard_tail(d, lay):
    """The 15q guard word is in place and the dead function's tail is
    intact. Raises Refusal otherwise."""
    got = struct.unpack_from(">I", d, lay["guard"])[0]
    if got != codepatch.JR_RA_NOP[0]:
        raise Refusal(f"{lay['guard']:#x}: expected the guard word "
                      f"{codepatch.JR_RA_NOP[0]:08X}, found {got:08X}")
    for off, want in ((DEAD_HI - 8, 0x03E00008), (DEAD_HI - 4, 0x27BD0088),
                      (DEAD_HI, 0x27BDFFE8)):
        got = struct.unpack_from(">I", d, off)[0]
        if got != want:
            raise Refusal(f"{off:#x}: expected {want:08X}, found {got:08X} - "
                          f"the dead function's tail is not intact")


def check_free_tail(d, lay, spare_from=None):
    """Stage B: check_guard_tail, and the spare bytes from `spare_from`
    (default: the end of the 15q layout) to the end of the dead function are
    still unreferenced."""
    check_guard_tail(d, lay)
    start = lay["end"] if spare_from is None else spare_from
    if start > DEAD_HI:
        raise Refusal(f"the free space ends {start:#x}, past the dead "
                      f"function at {DEAD_HI:#x}")
    refs = codepatch.find_refs(d, codepatch.rom_to_ram(start),
                               DEAD_RAM + (DEAD_HI - DEAD_LO))
    if refs:
        raise Refusal("the spare free space is referenced: "
                      + ", ".join(f"{r['kind']}@{r['at']:#x}" for r in refs))


DEAD2_LO, DEAD2_TAIL = 0x35FC0, 0x3633C   # 17b: dead function 2 (revmesh)


def dead2_used_end(d, tab, bt_tab=None):
    """17b/r3: the first byte after everything dead function 2 holds: the
    ends of the tracked 0x2C lists it points at AND (on a 64-entry ROM) the
    ends of the 64-entry BT table and palette pointer table that
    body-bodytype-extend64 put there."""
    lo2, hi2 = codepatch.rom_to_ram(DEAD2_LO), codepatch.rom_to_ram(DEAD2_TAIL)
    used = DEAD2_LO + 8               # behind the 8 B guard slot
    if bt_tab is None:
        bt_tab, _ = bt_state(d)
    tracked = list(_u32s(d, tab["pal_ptrs"], pal_cap(d, tab)))
    if bt_tab is not None:
        tracked += _u32s(d, bt_tab, tab["map_len"])
    for v in tracked:
        if v and lo2 <= v < hi2:
            end = codepatch.ram_to_rom(v) + LIST_STRIDE
            if DEAD2_LO <= codepatch.ram_to_rom(v) and end > used:
                used = end
    for base, size in ((tab["bt_table"], 4 * MAP_LEN_EXT2),
                       (tab["pal_ptrs"], 4 * MAP_LEN_EXT2)):
        if base is not None and DEAD2_LO <= base < DEAD2_TAIL:
            used = max(used, base + size)
    return used


def ext64_freed_home(d, tab):
    """r3: a free 0x2C list block on a 64-entry ROM once dead function 2 is
    full: the palette pointer window the repointed table vacated in dead
    function 1 (the same scan order every time: lowest unreferenced block
    first). A block is free exactly when nothing references it; once a
    pointer table entry names a list placed in one, the block stops being
    free by the same test. Refuses unless this is a 64-entry ROM."""
    if not DEAD2_LO <= tab["pal_ptrs"] < DEAD2_TAIL:
        raise Refusal("the new list block would reach dead function 2's tail "
                      "at 0x3633C (only a 64-entry ROM has the freed "
                      "dead-function-1 window as a second pool)")
    lo, hi = layout()["pal_ptrs"], layout()["pal_ptrs"] + 4 * MAP_LEN_EXT
    home = -(-lo // 8) * 8
    while home + LIST_STRIDE <= hi:
        rng = (codepatch.rom_to_ram(home),
               codepatch.rom_to_ram(home + LIST_STRIDE))
        if not codepatch.find_refs(d, rng[0], rng[1]):
            return home
        home = -(-(home + LIST_STRIDE) // 8) * 8
    raise Refusal("no free 0x2C list block: dead function 2 is full and the "
                  "freed dead-function-1 palette window has no unreferenced "
                  "block left")


def dead2_list_home(d, tab, bt_tab, keyed):
    """17b: the next free 0x2C list block inside the SECOND dead function
    (ROM 0x35FC0, the 15u window). The 15q dead-1 list home cannot be used
    on the 15s-extended ROMs: repointed group tables live there. Refuses
    unless the function's tail (jr ra/addiu + nops) is intact, the head is
    either the untouched prologue or this helper's own guard, every list
    pointer inside the window is tracked (a palette-table or BT-table entry)
    and the new block is referenced by nothing. Proves the whole window dead
    before the first block is taken (revmesh.prove_dead2)."""
    from . import revmesh                  # lazy: revmesh imports bodygroup
    for off, want in ((0x3633C, 0x03E00008), (0x36340, 0x27BD00B8)):
        got = struct.unpack_from(">I", d, off)[0]
        if got != want:
            raise Refusal(f"{off:#x}: word {got:08X}, expected the dead "
                          f"function 2 tail {want:08X}")
    off, n = revmesh.DEAD2_TAIL_NOP
    if tuple(struct.unpack_from(">%dI" % n, d, off)) != (0,) * n:
        raise Refusal(f"{off:#x}: expected dead function 2's tail nops")
    head = struct.unpack_from(">I", d, DEAD2_LO)[0]
    untouched = head == revmesh.DEAD2_WORDS[DEAD2_LO]
    if not untouched and head != codepatch.JR_RA_NOP[0]:
        raise Refusal(f"{DEAD2_LO:#x}: word {head:08X}, neither dead "
                      f"function 2's prologue nor this command's guard")

    lo2, hi2 = codepatch.rom_to_ram(DEAD2_LO), codepatch.rom_to_ram(DEAD2_TAIL)
    tracked = list(_u32s(d, tab["pal_ptrs"], pal_cap(d, tab)))
    if keyed:
        tracked += _u32s(d, bt_tab, tab.get("map_len", MAP_LEN_EXT))
    used = DEAD2_LO + 8               # behind the 8 B guard slot
    for v in tracked:
        if v and lo2 <= v < hi2:
            end = codepatch.ram_to_rom(v) + LIST_STRIDE
            if DEAD2_LO <= codepatch.ram_to_rom(v) and end > used:
                used = end
    if DEAD2_LO <= tab["bt_table"] < DEAD2_TAIL:
        used = max(used, tab["bt_table"] + 4 * MAP_LEN_EXT2)
    if DEAD2_LO <= tab["pal_ptrs"] < DEAD2_TAIL:
        used = max(used, tab["pal_ptrs"] + 4 * MAP_LEN_EXT2)
    if used == DEAD2_LO + 8:
        if not untouched:
            raise Refusal(f"{DEAD2_LO:#x} is guarded but no tracked list "
                          "points inside dead function 2: refusing")
        revmesh.prove_dead2(d)        # first block: prove the whole window
    home = -(-used // 8) * 8
    if home + LIST_STRIDE > DEAD2_TAIL:
        # r3: on a 64-entry ROM the tables took the rest of dead function 2;
        # the freed dead-function-1 palette window is the second pool.
        home = ext64_freed_home(d, tab)
    rng = (codepatch.rom_to_ram(home),
           codepatch.rom_to_ram(home + LIST_STRIDE))
    refs = codepatch.find_refs(d, rng[0], rng[1])
    if refs:
        raise Refusal(f"the new list range {rng[0]:#010x} is already "
                      "referenced: "
                      + ", ".join(f"{r['kind']}@{r['at']:#x}" for r in refs))
    return home, untouched


def add_group(proj, d, tab, pal_from, bt, record, guard=None,
              model_group=None):
    """15q stage B (15r form): append one new skin-PALETTE group to the
    RELOCATED palette table and point a free BodyType's palette map entry at
    it. The BodyType keeps its stock MODEL map entry (a build group >= 11 is
    refused: check_build_group), so the attire chain and the game logic that
    also read the build group stay consistent. `report["record"]` is the
    (record, old, new) BodyType byte the caller must write. `d` is written
    only after every check has passed.

    17b (15s-extended, 32-entry maps): such a BodyType has no model map or
    BT-table entry to keep, so --model-group G is required and this command
    also writes model map[bt] = G (build group, max 10) and the BT-keyed
    table entry = group G's model list; the new palette list cannot use the
    15q dead-1 list home (a repointed group table occupies it) and goes
    into the proven-dead function 2 window (dead2_list_home)."""
    extended = DEAD_LO <= tab["model_map"] < DEAD_HI
    if extended and model_group is None:
        raise Refusal("the body maps are already extended to 32 entries: a "
                      "new BodyType needs --model-group G (0-10) here, or "
                      "claim an existing palette group with "
                      "body-bodytype-add instead")
    if not extended and model_group is not None:
        raise Refusal("--model-group only applies to the 32-entry "
                      "(body-bodytype-extend) maps: there the BodyType "
                      "keeps its stock model map entry")
    if extended:
        m_tab, p_tab = tab["model_ptrs"], tab["pal_ptrs"]
        lay = layout()
        check_guard_tail(d, lay)
    else:
        m_tab, p_tab = tables(d, tab)
        if not DEAD_LO <= m_tab < DEAD_HI or not DEAD_LO <= p_tab < DEAD_HI:
            raise Refusal(f"the pointer tables are at {m_tab:#x}/{p_tab:#x}, "
                          f"not in the dead code {DEAD_LO:#x}-"
                          f"{DEAD_HI:#x}: run body-relocate first")
        lay = layout()
        check_free_tail(d, lay)

    p_ptrs = table_ptrs(d, p_tab, pal_cap(d, tab))
    if pal_from >= len(p_ptrs):
        raise Refusal(f"--palette-from {pal_from}: only {len(p_ptrs)} "
                      f"palette groups exist")
    new_p = len(p_ptrs)
    if new_p >= PAL_SLOTS:
        raise Refusal(f"the relocated palette table is full ({PAL_SLOTS} "
                      f"slots)")

    ok, why = body_type_check(proj, tab, bt)
    if not ok:
        alt = free_bodytypes(proj, tab)
        raise Refusal(why + "; free BodyTypes that pass: "
                      + (str(alt) if alt else "none"))
    # the BodyType's model map entry must already be a stock build group
    old_m_map = struct.unpack_from(">H", d, tab["model_map"] + 2 * bt)[0]
    check_build_group(old_m_map, f"model map[{bt}]")
    if extended:
        check_build_group(model_group, f"--model-group {model_group}")
        if model_group >= tab["map_len"]:
            raise Refusal(f"--model-group {model_group} out of range")
        m_ptrs = table_ptrs(d, m_tab, MODEL_SLOTS)
        if model_group >= len(m_ptrs):
            raise Refusal(f"--model-group {model_group}: only "
                          f"{len(m_ptrs)} model groups exist")
        bt_tab, keyed = bt_state(d)
        if not keyed:
            raise Refusal("the model table is not BodyType-keyed: run "
                          "body-mesh-table first")
        home, guard2 = dead2_list_home(d, tab, bt_tab, keyed)
    else:
        home, guard2, bt_tab = lay["pal_list"], False, None
    used_by = [b for b in range(tab["map_len"])
               if struct.unpack_from(">H", d, tab["pal_map"] + 2 * b)[0]
               == new_p]
    if used_by:
        raise Refusal(f"the new palette group {new_p} is already selected by "
                      f"BodyType(s) {used_by}")

    cf = proj.costume_file()
    nrec = len(cf) // 38
    if not 0 <= record < nrec:
        raise Refusal(f"appearance record {record} out of range "
                      f"(0-{nrec - 1})")

    pals = _u16s(d, codepatch.ram_to_rom(p_ptrs[pal_from]), LIST_PARTS)
    old_p_map = struct.unpack_from(">H", d, tab["pal_map"] + 2 * bt)[0]

    rep = {"model_table": m_tab, "pal_table": p_tab,
           "pal_group": new_p, "pal_from": pal_from,
           "pal_list": home, "pals": pals, "bodytype": bt,
           "model_map": model_group if extended else old_m_map,
           "model_map_set": (old_m_map, model_group) if extended else None,
           "pal_map": (old_p_map, new_p),
           "record": (record, cf[record * 38], bt), "layout": lay,
           "record_off": record * 38}

    writes = {"pal_map": {bt: new_p},
              "pal_list": {new_p: (home, pals)}}
    if extended:
        writes["model_map"] = {bt: model_group}
        writes["bt_entry"] = {bt: (m_ptrs[model_group], None)}
    if guard is not None:
        guard.check(d, tab, writes, "body-group-add")
    if guard2:
        codepatch.write_guard(d, DEAD2_LO)
    d[home:home + 2 * LIST_PARTS] = struct.pack(">%dH" % LIST_PARTS, *pals)
    struct.pack_into(">I", d, p_tab + 4 * new_p,
                     codepatch.rom_to_ram(home))
    struct.pack_into(">H", d, tab["pal_map"] + 2 * bt, new_p)
    if extended:
        struct.pack_into(">H", d, tab["model_map"] + 2 * bt, model_group)
        struct.pack_into(">I", d, bt_tab + 4 * bt, m_ptrs[model_group])
    return rep


def extend_pals(proj, d, tab, pal_from, bts, model_group, stock, guard=None):
    """18b: body-palette-extend. The relocated palette table holds exactly
    PAL_SLOTS (24) pointers and ends on proven-dead function-1 words; claim
    the next len(bts) of those words as pointer slots pal_cap(), one new
    palette GROUP each (a copy of group `pal_from`'s 20 FTIDs, its list into
    the proven-dead function 2 window like every other added group), and give
    each free BodyType pal_map[bt] = the new group, model_map[bt] =
    model_group and the BT-table entry = that group's model list (17b
    add_group logic for the new slots). Refuses unless: the maps are the
    32-entry extended ones, the 24-slot table is exactly full, fewer than
    MAP_LEN_EXT slots are claimed, the claimed words still equal the STOCK
    ROM's bytes there and nothing references them, every bt is free (no
    record, no CAW menu), and no palette map entry selects a new group yet.
    `d` is written only after every check has passed."""
    if not (DEAD_LO <= tab["model_map"] < DEAD_HI
            and tab["map_len"] in (MAP_LEN_EXT, MAP_LEN_EXT2)):
        raise Refusal("body-palette-extend needs the 32- or 64-entry "
                      "extended maps (body-bodytype-extend / "
                      "body-bodytype-extend64) in the dead space")
    n = len(bts)
    cap_max = MAP_LEN_EXT2 if DEAD2_LO <= tab["pal_ptrs"] < DEAD2_TAIL \
        else MAP_LEN_EXT
    if not 1 <= n <= cap_max - pal_cap(d, tab):
        raise Refusal(f"{n} new groups: 1-{cap_max - pal_cap(d, tab)} "
                      "allowed")
    if len(set(bts)) != n:
        raise Refusal("the BodyTypes repeat")
    bt_tab, keyed = bt_state(d)
    if not keyed:
        raise Refusal("the model table is not BodyType-keyed: run "
                      "body-mesh-table first")
    lay = layout()
    check_guard_tail(d, lay)
    p_tab = tab["pal_ptrs"]
    if not (DEAD_LO <= p_tab < DEAD_HI or DEAD2_LO <= p_tab < DEAD2_TAIL):
        raise Refusal(f"the palette pointer table is at {p_tab:#x}, not in "
                      "the dead space")
    if table_ptrs(d, p_tab, PAL_SLOTS).__len__() != PAL_SLOTS:
        raise Refusal("the palette table is not full: append groups with "
                      "body-group-add instead")
    cap = pal_cap(d, tab)
    if cap >= cap_max:
        raise Refusal(f"the palette table already runs to slot "
                      f"{cap - 1}: nothing to extend")
    lo = p_tab + 4 * cap
    hi = lo + 4 * n
    if DEAD2_LO <= p_tab < DEAD2_TAIL:
        # r3: extend64's table is pre-cleared; a new slot is a zero word
        if bytes(d[lo:hi]) != b"\x00" * (4 * n):
            raise Refusal(f"{lo:#x}-{hi:#x}: the palette table slots after "
                          f"slot {cap - 1} are not free")
    elif bytes(d[lo:hi]) != bytes(stock[lo:hi]):
        raise Refusal(f"{lo:#x}-{hi:#x}: the words after the palette table "
                      "are not the stock ROM's bytes")
    rng = (codepatch.rom_to_ram(lo), codepatch.rom_to_ram(hi))
    refs = codepatch.find_refs(d, rng[0], rng[1])
    if refs:
        raise Refusal(f"the new pointer words {rng[0]:#010x} are already "
                      "referenced: "
                      + ", ".join(f"{r['kind']}@{r['at']:#x}" for r in refs))
    p_ptrs = table_ptrs(d, p_tab, PAL_SLOTS)
    if not 0 <= pal_from < len(p_ptrs):
        raise Refusal(f"--palette-from {pal_from}: only {len(p_ptrs)} "
                      "palette groups exist")
    pals = _u16s(d, codepatch.ram_to_rom(p_ptrs[pal_from]), LIST_PARTS)
    m_ptrs = table_ptrs(d, tab["model_ptrs"], MODEL_SLOTS)
    if not 0 <= model_group < len(m_ptrs):
        raise Refusal(f"--model-group {model_group}: only {len(m_ptrs)} "
                      "model groups exist")
    check_build_group(model_group, f"--model-group {model_group}")
    cf = proj.costume_file()
    rep = {"pal_table": p_tab, "pal_from": pal_from, "pals": pals,
           "model_group": model_group, "words": (lo, hi), "groups": []}
    writes = {"pal_map": {}, "pal_list": {}, "model_map": {}, "bt_entry": {}}
    for i, bt in enumerate(sorted(bts)):
        g = cap + i
        ok, why = body_type_check(proj, tab, bt)
        if not ok:
            alt = free_bodytypes(proj, tab)
            raise Refusal(why + "; free BodyTypes that pass: "
                          + (str(alt) if alt else "none"))
        used_by = [b for b in range(tab["map_len"])
                   if struct.unpack_from(">H", d,
                                         tab["pal_map"] + 2 * b)[0] == g]
        if used_by:
            raise Refusal(f"palette group {g} is already selected by "
                          f"BodyType(s) {used_by}")
        old_p = struct.unpack_from(">H", d, tab["pal_map"] + 2 * bt)[0]
        old_m = struct.unpack_from(">H", d, tab["model_map"] + 2 * bt)[0]
        writes["pal_map"][bt] = g
        writes["pal_list"][g] = (None, pals)
        writes["model_map"][bt] = model_group
        writes["bt_entry"][bt] = (m_ptrs[model_group], None)
        rep["groups"].append({"group": g, "bt": bt,
                              "pal_map_old": old_p, "pal_map_new": g,
                              "model_map_old": old_m})
    if guard is not None:
        guard.check(d, tab, writes, "body-palette-extend")
    for i, bt in enumerate(sorted(bts)):
        g = cap + i
        home, guard2 = dead2_list_home(d, tab, bt_tab, keyed)
        if guard2:
            codepatch.write_guard(d, DEAD2_LO)
        d[home:home + 2 * LIST_PARTS] = struct.pack(">%dH" % LIST_PARTS,
                                                    *pals)
        struct.pack_into(">I", d, p_tab + 4 * g, codepatch.rom_to_ram(home))
        struct.pack_into(">H", d, tab["pal_map"] + 2 * bt, g)
        struct.pack_into(">H", d, tab["model_map"] + 2 * bt, model_group)
        struct.pack_into(">I", d, bt_tab + 4 * bt, m_ptrs[model_group])
        rep["groups"][i]["pal_list"] = home
    return rep


# ---------------------------------------------------- 15r: meshes per BodyType

def bt_state(d):
    """(bt_table_rom, keyed): the model table the site 0x19854-0x1985C reads,
    and whether the code is already BodyType-keyed (15r) or still build-
    group-keyed (15q). Refuses a 0x19844-0x19850 sequence that is neither.
    The 15s extension re-points the lui at 0x19848 and the lh at 0x19850,
    so keyed is recognised by the sll/addu and the lh OPCODE, not the exact
    immediates."""
    words = tuple(_u32s(d, PAL_MAP_SITE[0], 4))
    if words == PAL_MAP_WORDS_STOCK:
        keyed = False
    elif (words[0] == PAL_MAP_WORDS_BTKEYED[0]
          and words[1] >> 26 == codepatch.LUI and not (words[1] >> 21) & 31
          and words[2] == PAL_MAP_WORDS_BTKEYED[2]
          and words[3] >> 26 == 0x21):          # lh, new immediate after 15s
        keyed = True
    else:
        raise Refusal(
            f"code site {PAL_MAP_SITE[0]:#x}-0x19850 is neither the stock "
            f"sequence " + " ".join(f"{w:08X}" for w in PAL_MAP_WORDS_STOCK)
            + " nor the 15r one "
            + " ".join(f"{w:08X}" for w in PAL_MAP_WORDS_BTKEYED)
            + ": found " + " ".join(f"{w:08X}" for w in words))
    return _site(d, (codepatch.MODEL_SITE, codepatch.MODEL_SITE + 8)), keyed


def scan_v1(d):
    """Assert $v1 (the model-site index) is dead after its use at 0x19858:
    the only read of v1 in 0x19858-0x19874 (the jal at 0x19874 clobbers it)
    must be that addu. Raises Refusal otherwise."""
    hits = codepatch.reg_reads(d, *V1_SCAN, V1)
    if hits != [(V1_SITE, 0x00C33021)]:
        raise Refusal("$v1 is not dead after the model site: reads of v1 in "
                      f"{V1_SCAN[0]:#x}-{V1_SCAN[1]:#x}: "
                      + ", ".join(f"{w:08X}@{o:#x}" for o, w in hits))
    return hits


def bt_model_table(d, tab, guard=None):
    """15r stage A: put a BodyType-keyed model POINTER table (24 u32, entry
    [bt] = the relocated model table's entry[model map[bt]], read from the
    ROM) into the free space after the 15q data, rewrite 0x19844-0x19850 so
    the index is BodyType*4, and re-point the model site at it. `d` is
    written only after every check has passed."""
    m_tab, keyed = bt_state(d)
    if keyed:
        raise Refusal("the model table is already BodyType-keyed (the 15r "
                      "words are at 0x19844): nothing to do")
    if not DEAD_LO <= m_tab < DEAD_HI:
        raise Refusal(f"the model pointer table is at {m_tab:#x}, not in the "
                      f"dead code {DEAD_LO:#x}-{DEAD_HI:#x}: run "
                      f"body-relocate first")
    lay = layout()
    check_free_tail(d, lay)
    scan_v1(d)

    m_ptrs = table_ptrs(d, m_tab, MODEL_SLOTS)
    mv = _u16s(d, tab["model_map"], MAP_LEN)
    for bt, g in enumerate(mv):
        check_build_group(g, f"model map[{bt}]")
        if g >= len(m_ptrs):
            raise Refusal(f"model map[{bt}] = {g} is past the {len(m_ptrs)} "
                          f"entries of the table at {m_tab:#x}")

    off = -(-lay["end"] // 8) * 8
    end = off + 4 * MAP_LEN
    if end > DEAD_HI:
        raise Refusal(f"the new BodyType-keyed table at {off:#x}+{4 * MAP_LEN}"
                      f" would end {end:#x}, past the dead function at "
                      f"{DEAD_HI:#x}")
    rng = (codepatch.rom_to_ram(off), codepatch.rom_to_ram(end))
    refs = codepatch.find_refs(d, rng[0], rng[1])
    if refs:
        raise Refusal(f"the new table range {rng[0]:#010x} is already "
                      f"referenced: "
                      + ", ".join(f"{r['kind']}@{r['at']:#x}" for r in refs))
    check_free_tail(d, lay, spare_from=-(-end // 8) * 8)

    entries = [m_ptrs[g] for g in mv]
    rep = {"model_table": m_tab, "bt_table": off,
           "bt_table_ram": rng[0], "entries": entries,
           "model_map": tab["model_map"], "map": mv, "layout": lay}

    if guard is not None:
        guard.check(d, tab, {"bt_entry": {i: (entries[i], None)
                                          for i in range(MAP_LEN)}},
                    "body-mesh-table")
    d[off:end] = struct.pack(">%dI" % MAP_LEN, *entries)
    for i, w in enumerate(PAL_MAP_WORDS_BTKEYED):
        struct.pack_into(">I", d, PAL_MAP_SITE[0] + 4 * i, w)
    rep["site"] = codepatch.patch_lui_lo(d, codepatch.MODEL_SITE,
                                         codepatch.MODEL_SITE + 8, rng[0])

    # after the patch: the new table is read exactly once (the site), the
    # relocated model table is unreferenced, the palette table untouched
    refs = codepatch.find_refs(d, rng[0], rng[1])
    code = codepatch.code_refs(refs)
    if len(code) != 1 or code[0]["at"] != codepatch.MODEL_SITE + 8:
        raise Refusal(f"after the patch the new table range {rng[0]:#010x} "
                      f"has " + str([(c['at'], c['kind']) for c in code])
                      + f", expected exactly one at "
                      f"{codepatch.MODEL_SITE + 8:#x}")
    old_rng = (codepatch.rom_to_ram(m_tab),
               codepatch.rom_to_ram(m_tab + 4 * MODEL_SLOTS))
    code = codepatch.code_refs(codepatch.find_refs(d, old_rng[0], old_rng[1]))
    if code:
        raise Refusal(f"after the patch the relocated model table "
                      f"{old_rng[0]:#010x} is still referenced by "
                      + ", ".join(f"{c['kind']}@{c['at']:#x}" for c in code))
    rep["refs"] = refs
    return rep


def mesh_set(d, tab, bt, from_group, parts=None, parts_from=None,
             guard=None):
    """15r stage B: give BodyType `bt` its own 20-entry MODEL list (0x2C
    stride) in the free space: a copy of build group `from_group`'s list,
    with the part slots `parts` replaced by the same slots of build group
    `parts_from`. The BT-table entry for bt points at it; the model map (the
    build group) is NOT touched. The ROM must be relocated AND BodyType-
    keyed. `d` is written only after every check has passed."""
    if not 0 <= bt < tab.get("map_len", MAP_LEN):
        raise Refusal(f"BodyType {bt} out of range "
                      f"(0-{tab.get('map_len', MAP_LEN) - 1})")
    bt_tab, keyed = bt_state(d)
    if not DEAD_LO <= bt_tab < DEAD_HI:
        raise Refusal(f"the model table is at {bt_tab:#x}, not in the dead "
                      f"code {DEAD_LO:#x}-{DEAD_HI:#x}: run body-relocate "
                      f"first")
    if not keyed:
        raise Refusal("the model table is not BodyType-keyed: run "
                      "body-mesh-table first")
    lay = layout()
    check_guard_tail(d, lay)

    m_tab = lay["model_ptrs"]
    m_ptrs = table_ptrs(d, m_tab, MODEL_SLOTS)
    check_build_group(from_group, f"--from-group {from_group}")
    if from_group >= len(m_ptrs):
        raise Refusal(f"--from-group {from_group}: only {len(m_ptrs)} model "
                      f"groups exist")
    parts = list(parts or [])
    if parts:
        if parts_from is None:
            raise Refusal("--parts needs --parts-from-group")
        check_build_group(parts_from, f"--parts-from-group {parts_from}")
        if parts_from >= len(m_ptrs):
            raise Refusal(f"--parts-from-group {parts_from}: only "
                          f"{len(m_ptrs)} model groups exist")
        for p in parts:
            if not 0 <= p < LIST_PARTS:
                raise Refusal(f"part slot {p} out of range "
                              f"(0-{LIST_PARTS - 1})")

    map_len = tab.get("map_len", MAP_LEN)
    bt_ptrs = _u32s(d, bt_tab, map_len)
    for i, v in enumerate(bt_ptrs):
        if v and v & 0xF0000000 != codepatch.RAM_BASE:
            raise Refusal(f"the BodyType-keyed table entry {i} at "
                          f"{bt_tab + 4 * i:#x} is not a RAM pointer "
                          f"({v:08X})")

    used_end = max(lay["end"], bt_tab + 4 * map_len)
    for v in bt_ptrs:
        lo = codepatch.ram_to_rom(v) if v else 0
        if DEAD_LO <= lo < DEAD_HI:      # lists already placed in the free
            used_end = max(used_end, lo + LIST_STRIDE)   # space by earlier sets
    for v in _u32s(d, lay["pal_ptrs"], PAL_SLOTS):
        lo = codepatch.ram_to_rom(v) if v else 0
        if DEAD_LO <= lo < DEAD_HI:      # palette lists moved there by 15s
            used_end = max(used_end, lo + LIST_STRIDE)
    off = -(-used_end // 8) * 8
    if off + LIST_STRIDE > DEAD_HI:
        raise Refusal(f"the new model list at {off:#x}+{LIST_STRIDE:#x} would "
                      f"leave the dead space (ends {DEAD_HI:#x})")
    rng = (codepatch.rom_to_ram(off),
           codepatch.rom_to_ram(off + LIST_STRIDE))
    refs = codepatch.find_refs(d, rng[0], rng[1])
    if refs:
        raise Refusal(f"the new list range {rng[0]:#010x} is already "
                      f"referenced: "
                      + ", ".join(f"{r['kind']}@{r['at']:#x}" for r in refs))
    check_free_tail(d, lay, spare_from=off + LIST_STRIDE)

    models = _u16s(d, codepatch.ram_to_rom(m_ptrs[from_group]), LIST_PARTS)
    donor = (_u16s(d, codepatch.ram_to_rom(m_ptrs[parts_from]), LIST_PARTS)
             if parts else None)
    swapped = [(p, models[p], donor[p]) for p in parts] if parts else []
    if parts:
        for p in parts:
            models[p] = donor[p]

    rep = {"model_table": m_tab, "bt_table": bt_tab, "list": off,
           "list_ram": rng[0], "bodytype": bt, "from_group": from_group,
           "models": models, "swapped": swapped,
           "entry": (bt_ptrs[bt], rng[0]), "layout": lay}

    if guard is not None:
        guard.check(d, tab, {"bt_entry": {bt: (rng[0], models)}},
                    "body-mesh-set")
    d[off:off + 2 * LIST_PARTS] = struct.pack(">%dH" % LIST_PARTS, *models)
    struct.pack_into(">I", d, bt_tab + 4 * bt, rng[0])
    return rep


# ------------------------------------------ 15s: 32-entry maps, menu guard

def _free_refs(d, lo, hi):
    """find_refs() minus the dead function's own internal control flow: the
    dead function jumps around inside itself (jal 0xDC90 -> 0xDD0C), which is
    not a reference from the game into the space being claimed."""
    return [r for r in codepatch.find_refs(d, lo, hi)
            if not DEAD_LO <= r["at"] < DEAD_HI]


def _free_tail_refs(d, start):
    """The 15s form of check_free_tail's scan: nothing OUTSIDE the dead
    function references the spare bytes from `start` to its end."""
    return _free_refs(d, codepatch.rom_to_ram(start),
                      DEAD_RAM + (DEAD_HI - DEAD_LO))


def _dead_list_ends(d, cap_lists=MAP_LEN):
    """The highest ROM address+stride of any model/palette list that a
    pointer table already points at inside the dead space."""
    lay = layout()
    ends = []
    for tab, cap in ((lay["model_ptrs"], MODEL_SLOTS),
                     (lay["pal_ptrs"], pal_cap(d, lay))):
        for v in _u32s(d, tab, cap):
            lo = codepatch.ram_to_rom(v) if v else 0
            if DEAD_LO <= lo < DEAD_HI:
                ends.append(lo + LIST_STRIDE)
    return ends


class MenuGuard:
    """15s S4: the guard every body command runs before it writes.

    The Create-A-Wrestler body menu (Edit-Mode list 0x4A56, the stock ROM's
    list unioned with this ROM's) offers BodyTypes 0-22. For each offered
    BodyType the guard computes what the body ACTUALLY draws in this ROM -
    (model map value, palette map value, the 20 model FTIDs and the 20
    palette FTIDs those selections resolve to, through the BodyType-keyed
    model table when the code is keyed) - and refuses a command whose
    pending writes would CHANGE that, unless the result is exactly what the
    stock ROM draws: restoring stock is always allowed (that is what
    body-repair-shared does). A command that reproduces the existing
    selection (body-relocate, body-mesh-table) passes unchanged.

    `writes` is the pending write set:
        {"model_map": {bt: value}, "pal_map": {bt: value},
         "bt_entry": {bt: (ram_ptr, ftids_or_None)},
         "model_list": {group: (rom_or_None, ftids)},
         "pal_list": {group: (rom_or_None, ftids)}}
    """

    def __init__(self, proj, stock_proj):
        self.stock = stock_proj.rom.data
        self.stock_tab = locate(self.stock)
        self.menu = sorted(
            {v for v, *_ in attire.items(proj, "bodytypes")}
            | {v for v, *_ in attire.items(stock_proj, "bodytypes")})

    def _effective(self, d, tab, bt, writes=None):
        writes = writes or {}
        mv = writes.get("model_map", {}).get(
            bt, struct.unpack_from(">H", d, tab["model_map"] + 2 * bt)[0])
        pv = writes.get("pal_map", {}).get(
            bt, struct.unpack_from(">H", d, tab["pal_map"] + 2 * bt)[0])
        try:
            bt_tab, keyed = bt_state(d)
        except Refusal:
            bt_tab, keyed = None, False
        entry = writes.get("bt_entry", {}).get(bt)
        if entry is None and keyed and bt_tab is not None \
                and bt < tab["map_len"]:
            entry = _u32s(d, bt_tab, tab["map_len"])[bt] or None
        ft = None
        if isinstance(entry, tuple):
            entry, ft = entry
        if ft is None:
            ft = writes.get("model_list", {}).get(mv, (None, None))[1]
        if ft is None:
            m_ptrs = table_ptrs(d, tab["model_ptrs"], MODEL_SLOTS)
            off = (codepatch.ram_to_rom(entry) if entry
                   else codepatch.ram_to_rom(m_ptrs[mv]))
            ft = _u16s(d, off, LIST_PARTS)
        pft = writes.get("pal_list", {}).get(pv, (None, None))[1]
        if pft is None:
            p_ptrs = table_ptrs(d, tab["pal_ptrs"], pal_cap(d, tab))
            pft = _u16s(d, codepatch.ram_to_rom(p_ptrs[pv]), LIST_PARTS)
        return (mv, pv, tuple(ft), tuple(pft))

    def check(self, d, tab, writes, what):
        """Refuse (Refusal) if `writes` changes what a menu-offered BodyType
        draws to anything other than exactly what stock draws."""
        if not writes:
            return
        for bt in self.menu:
            if bt >= tab["map_len"]:
                continue
            before = self._effective(d, tab, bt)
            after = self._effective(d, tab, bt, writes)
            if before == after:
                continue
            if after == self._effective(self.stock, self.stock_tab, bt):
                continue                    # restoring stock is always OK
            ch = []
            if before[0] != after[0]:
                ch.append(f"build group {before[0]} -> {after[0]}")
            if before[1] != after[1]:
                ch.append(f"palette group {before[1]} -> {after[1]}")
            if before[2] != after[2]:
                ch.append("its 20 model meshes change")
            if before[3] != after[3]:
                ch.append("its 20 body skin palette/texture pairs change")
            raise Refusal(
                f"{what} would change what Create-A-Wrestler BodyType {bt} "
                f"(offered by the body menu, list "
                f"0x{attire.LISTS['bodytypes'][0]:04X}) draws: "
                + ", ".join(ch)
                + "; only restoring the STOCK selection is allowed "
                "(body-repair-shared), or claim a BodyType the menu does "
                "not offer (body-bodytype-add, 24-31 after "
                "body-bodytype-extend)")

    def check_textures(self, d, bt, pal_group,
                       what="body-textures"):
        """The up-front body-textures check (before any painting): refuse a
        menu-offered --bodytype, or a --pal-group that a menu-offered
        BodyType selects as its skin palette in THIS ROM or in STOCK."""
        tab = locate(d)
        if bt in self.menu:
            raise Refusal(
                f"{what}: BodyType {bt} is offered by the Create-A-Wrestler "
                f"body menu (list "
                f"0x{attire.LISTS['bodytypes'][0]:04X}): it would repurpose "
                f"a Create-A-Wrestler body. Use a BodyType the menu does not "
                f"offer (24-31 after body-bodytype-extend, via "
                f"body-bodytype-add), or --allow-menu-bodytype for the "
                f"historical builds only")
        for src, dd, tt in (("this ROM", d, tab),
                            ("the stock ROM", self.stock, self.stock_tab)):
            for b in self.menu:
                if b < tt["map_len"] and struct.unpack_from(
                        ">H", dd, tt["pal_map"] + 2 * b)[0] == pal_group:
                    raise Refusal(
                        f"{what}: palette group {pal_group} is the body "
                        f"skin palette of Create-A-Wrestler BodyType {b} in "
                        f"{src}: painting it repaints a Create-A-Wrestler "
                        f"body. Use a palette group no menu BodyType "
                        f"selects, or --allow-menu-bodytype for the "
                        f"historical builds only")


def ext_layout(d, tab):
    """Where body-bodytype-extend puts the 32-entry maps and BT table: the
    free dead space after everything already used there. Deterministic for a
    given ROM state."""
    bt_tab, keyed = bt_state(d)
    lay = layout()
    used_end = max([lay["end"], bt_tab + 4 * MAP_LEN] + _dead_list_ends(d))
    nl = {"model_map": -(-used_end // 8) * 8}
    nl["pal_map"] = nl["model_map"] + 2 * MAP_LEN_EXT
    nl["bt"] = -(-(nl["pal_map"] + 2 * MAP_LEN_EXT) // 8) * 8
    nl["end"] = nl["bt"] + 4 * MAP_LEN_EXT
    if nl["end"] > DEAD_HI:
        raise Refusal(f"the extended 32-entry tables at {nl['model_map']:#x} "
                      f"would end {nl['end']:#x}, past the dead function at "
                      f"{DEAD_HI:#x}")
    return nl, bt_tab, keyed


def extend_maps(d, tab, guard=None):
    """15s S2: grow both u16 maps and the BodyType-keyed model table to 32
    entries as new tables in the dead space (entries 0-23 copied, 24-31
    zero), and re-point ALL FIVE code sites that read them (0x157E0 keeps
    its +1 byte offset). The old maps, the relocated pointer tables and the
    old 24-entry BT table stay in place, unreferenced. `d` is written only
    after every check has passed."""
    if DEAD_LO <= tab["model_map"] < DEAD_HI:
        raise Refusal("the body maps are already extended to 32 entries: "
                      "nothing to do")
    nl, bt_tab, keyed = ext_layout(d, tab)
    if not keyed:
        raise Refusal("the model table is not BodyType-keyed: run "
                      "body-mesh-table first")
    if not (DEAD_LO <= bt_tab < DEAD_HI and DEAD_LO <= tab["pal_ptrs"]
            < DEAD_HI):
        raise Refusal(f"the body tables are at {bt_tab:#x}/"
                      f"{tab['pal_ptrs']:#x}, not in the dead code "
                      f"{DEAD_LO:#x}-{DEAD_HI:#x}: run body-relocate first")
    lay = layout()
    check_guard_tail(d, lay)
    scan_v1(d)
    mv = _u16s(d, tab["model_map"], MAP_LEN)
    pv = _u16s(d, tab["pal_map"], MAP_LEN)
    for bt, g in enumerate(mv):
        check_build_group(g, f"model map[{bt}]")
    m_ptrs = table_ptrs(d, tab["model_ptrs"], MODEL_SLOTS)
    for g in mv:
        if g >= len(m_ptrs):
            raise Refusal(f"model map[?] = {g} is past the {len(m_ptrs)} "
                          f"model groups")

    old_m_rng = (codepatch.rom_to_ram(tab["model_map"]),
                 codepatch.rom_to_ram(tab["model_map"] + 2 * MAP_LEN))
    old_p_rng = (codepatch.rom_to_ram(tab["pal_map"]),
                 codepatch.rom_to_ram(tab["pal_map"] + 2 * MAP_LEN))
    old_bt_rng = (codepatch.rom_to_ram(bt_tab),
                  codepatch.rom_to_ram(bt_tab + 4 * MAP_LEN))
    new_m_rng = (codepatch.rom_to_ram(nl["model_map"]),
                 codepatch.rom_to_ram(nl["model_map"] + 2 * MAP_LEN_EXT))
    new_p_rng = (codepatch.rom_to_ram(nl["pal_map"]),
                 codepatch.rom_to_ram(nl["pal_map"] + 2 * MAP_LEN_EXT))
    new_bt_rng = (codepatch.rom_to_ram(nl["bt"]),
                  codepatch.rom_to_ram(nl["end"]))

    # before: the old maps/table are read by exactly the five sites, and no
    # code reads the new ranges yet
    want_old = {old_m_rng: [0x157E0, 0x15804, 0x19730],
                old_p_rng: [0x19850],
                old_bt_rng: [codepatch.MODEL_SITE + 8]}
    for rng, want in want_old.items():
        got = [r["at"] for r in codepatch.code_refs(_free_refs(d, *rng))]
        if got != want:
            raise Refusal(f"the old range {rng[0]:#010x} is read by "
                          + str([f"{g:#x}" for g in got])
                          + f", expected {want}")
    for rng, name in ((new_m_rng, "model map"), (new_p_rng, "palette map"),
                      (new_bt_rng, "BT table")):
        refs = _free_refs(d, rng[0], rng[1])
        if refs:
            raise Refusal(f"the new {name} range {rng[0]:#010x} is already "
                          f"referenced: "
                          + ", ".join(f"{r['kind']}@{r['at']:#x}"
                                      for r in refs))
    if _free_tail_refs(d, nl["end"]):
        raise Refusal("the spare free space beyond the extended tables is "
                      "referenced: "
                      + ", ".join(f"{r['kind']}@{r['at']:#x}"
                                  for r in _free_tail_refs(d, nl["end"])))
    if guard is not None:
        guard.check(d, tab, {}, "body-bodytype-extend")

    entries = [m_ptrs[g] for g in mv] + [0] * (MAP_LEN_EXT - MAP_LEN)
    rep = {"model_map": nl["model_map"], "pal_map": nl["pal_map"],
           "bt_table": nl["bt"], "end": nl["end"],
           "model_map_ram": new_m_rng[0], "pal_map_ram": new_p_rng[0],
           "bt_table_ram": new_bt_rng[0],
           "model_map_old": tab["model_map"], "pal_map_old": tab["pal_map"],
           "bt_table_old": bt_tab,
           "model_entries": mv + [0] * 8, "pal_entries": pv + [0] * 8,
           "bt_entries": entries, "sites": []}

    d[nl["model_map"]:nl["model_map"] + 2 * MAP_LEN_EXT] = b"\x00" * (
        2 * MAP_LEN_EXT)
    d[nl["pal_map"]:nl["pal_map"] + 2 * MAP_LEN_EXT] = b"\x00" * (
        2 * MAP_LEN_EXT)
    d[nl["bt"]:nl["end"]] = b"\x00" * (4 * MAP_LEN_EXT)
    struct.pack_into(">%dH" % MAP_LEN_EXT, d, nl["model_map"],
                     *(mv + [0] * 8))
    struct.pack_into(">%dH" % MAP_LEN_EXT, d, nl["pal_map"], *(pv + [0] * 8))
    struct.pack_into(">%dI" % MAP_LEN_EXT, d, nl["bt"], *entries)
    for lui_off, mem_off, key, extra in EXT_SITES:
        addr = codepatch.rom_to_ram(nl[key]) + extra
        rep["sites"].append(codepatch.patch_lui_lo(d, lui_off, mem_off,
                                                   addr))

    # after: the old ranges are unreferenced, the new ones are read by
    # exactly their sites
    want_new = {new_m_rng: [0x157E0, 0x15804, 0x19730],
                new_p_rng: [0x19850],
                new_bt_rng: [codepatch.MODEL_SITE + 8]}
    for rng, want in want_new.items():
        got = [r["at"] for r in codepatch.code_refs(_free_refs(d, *rng))]
        if got != want:
            raise Refusal(f"after the patch the new range {rng[0]:#010x} is "
                          f"read by " + str([f"{g:#x}" for g in got])
                          + f", expected {want}")
    for rng, name in ((old_m_rng, "old model map"),
                      (old_p_rng, "old palette map"),
                      (old_bt_rng, "old BT table")):
        code = codepatch.code_refs(_free_refs(d, rng[0], rng[1]))
        if code:
            raise Refusal(f"after the patch the {name} range {rng[0]:#010x} "
                          f"is still referenced by "
                          + ", ".join(f"{c['kind']}@{c['at']:#x}"
                                      for c in code))
    rep["refs"] = {name: _free_refs(d, *rng)
                   for rng, name in ((new_m_rng, "model_map"),
                                     (new_p_rng, "pal_map"),
                                     (new_bt_rng, "bt"))}
    return rep


def extend_maps64(d, tab, guard=None):
    """jer1 r3: grow both u16 maps, the BodyType-keyed model table and the
    palette pointer table from 32 to 64 entries (entries 0-31 copied,
    32-63 zero/free). The two maps widen IN PLACE inside the dead-function-1
    window they already hold: the model map keeps its base (its three code
    sites keep decoding to the same address) and the palette map takes the
    space the 32-entry BT table vacates, ending exactly at the 15t2 menu
    hook. The BT table and the 64-slot palette pointer table are new tables
    in dead function 2's spare window (revmesh.prove_dead2 + a no-reference
    scan first; that window is boot-image RAM - a pointer outside the boot
    image reads back 0, so it must never move). Sites re-pointed: 0x19850
    (palette map), 0x1985C (BT table) and 0x1986C (palette pointers); the
    three model-map sites keep their words. Nothing else in the game reads
    these tables (r3 whole-ROM lui+load scan). The menu-proxy hook is NOT
    touched here - widen it with menuproxy.proxy_widen64(). `d` is written
    only after every check has passed."""
    if DEAD2_LO <= tab["pal_ptrs"] < DEAD2_TAIL:
        raise Refusal("the body tables are already extended to 64 entries: "
                      "nothing to do")
    if not (DEAD_LO <= tab["model_map"] < DEAD_HI
            and tab["map_len"] == MAP_LEN_EXT):
        raise Refusal("the body maps are not the 32-entry extended ones: "
                      "run body-relocate, body-mesh-table and "
                      "body-bodytype-extend first (a stock 24-wide ROM is "
                      "not upgraded in one step)")
    bt_tab, keyed = bt_state(d)
    if not keyed:
        raise Refusal("the model table is not BodyType-keyed: run "
                      "body-mesh-table first")
    if not DEAD_LO <= bt_tab < DEAD_HI:
        raise Refusal(f"the BT table is at {bt_tab:#x}, not in the dead "
                      f"function {DEAD_LO:#x}-{DEAD_HI:#x}")
    lay = layout()
    check_guard_tail(d, lay)
    scan_v1(d)

    m_base = tab["model_map"]
    p_base = -(-(m_base + 2 * MAP_LEN_EXT2) // 8) * 8
    maps_end = p_base + 2 * MAP_LEN_EXT
    if maps_end > HOOK_ROM:
        raise Refusal(f"the 64-entry maps from {m_base:#x} would end "
                      f"{maps_end:#x}, past the menu hook at {HOOK_ROM:#x}")
    from . import revmesh                  # lazy: revmesh imports bodygroup
    head = struct.unpack_from(">I", d, DEAD2_LO)[0]
    if head == revmesh.DEAD2_WORDS[DEAD2_LO]:
        revmesh.prove_dead2(d)         # first claim of the window
    elif head != codepatch.JR_RA_NOP[0]:
        raise Refusal(f"{DEAD2_LO:#x}: word {head:08X}, neither dead "
                      "function 2's prologue nor its guard")

    used2 = dead2_used_end(d, tab, bt_tab)
    bt2 = -(-(used2 if used2 > DEAD2_LO + 8 else DEAD2_LO + 8) // 8) * 8
    pal2 = -(-(bt2 + 4 * MAP_LEN_EXT2) // 8) * 8
    end2 = pal2 + 4 * MAP_LEN_EXT2
    if end2 > DEAD2_TAIL:
        raise Refusal(f"the 64-entry BT table + palette table need "
                      f"{2 * 4 * MAP_LEN_EXT2} B of dead function 2: "
                      f"{used2:#x}-{DEAD2_TAIL:#x} free is not enough")

    # before: the dead-1 map window is read by exactly the five known sites,
    # and dead function 2's spare window is referenced by nothing
    rng_maps = (codepatch.rom_to_ram(m_base), codepatch.rom_to_ram(maps_end))
    want = [0x157E0, 0x15804, 0x19730, 0x19850, 0x1985C]
    got = [r["at"] for r in codepatch.code_refs(_free_refs(d, *rng_maps))]
    if got != want:
        raise Refusal(f"the map window {rng_maps[0]:#010x} is read by "
                      + str([f"{g:#x}" for g in got]) + f", expected {want}")
    rng_d2 = (codepatch.rom_to_ram(bt2), codepatch.rom_to_ram(DEAD2_TAIL))
    refs = codepatch.find_refs(d, rng_d2[0], rng_d2[1])
    if refs:
        raise Refusal(f"the dead function 2 window {rng_d2[0]:#010x} is "
                      "already referenced: "
                      + ", ".join(f"{r['kind']}@{r['at']:#x}" for r in refs))

    mv = _u16s(d, tab["model_map"], MAP_LEN_EXT)
    pv = _u16s(d, tab["pal_map"], MAP_LEN_EXT)
    btv = _u32s(d, bt_tab, MAP_LEN_EXT)
    p_ptrs = _u32s(d, tab["pal_ptrs"], pal_cap(d, tab))
    m_ptrs = table_ptrs(d, tab["model_ptrs"], MODEL_SLOTS)
    for bt, g in enumerate(mv):
        check_build_group(g, f"model map[{bt}]")
        if g >= len(m_ptrs):
            raise Refusal(f"model map[{bt}] = {g} is past the {len(m_ptrs)} "
                          "model groups")
    if guard is not None:
        guard.check(d, tab, {}, "body-bodytype-extend64")

    if head == revmesh.DEAD2_WORDS[DEAD2_LO]:
        codepatch.write_guard(d, DEAD2_LO)   # claim the window, as 17b does
    for base, vals in ((m_base, mv + [0] * (MAP_LEN_EXT2 - MAP_LEN_EXT)),
                       (p_base, pv + [0] * (MAP_LEN_EXT2 - MAP_LEN_EXT))):
        d[base:base + 2 * MAP_LEN_EXT2] = b"\x00" * (2 * MAP_LEN_EXT2)
        struct.pack_into(">%dH" % MAP_LEN_EXT2, d, base, *vals)
    d[bt2:bt2 + 4 * MAP_LEN_EXT2] = b"\x00" * (4 * MAP_LEN_EXT2)
    struct.pack_into(">%dI" % MAP_LEN_EXT2, d, bt2,
                     *(btv + [0] * (MAP_LEN_EXT2 - MAP_LEN_EXT)))
    d[pal2:pal2 + 4 * MAP_LEN_EXT2] = b"\x00" * (4 * MAP_LEN_EXT2)
    struct.pack_into(">%dI" % MAP_LEN_EXT2, d, pal2,
                     *(list(p_ptrs) + [0] * (MAP_LEN_EXT2 - len(p_ptrs))))

    sites = []
    for lui_off, mem_off, key, extra in EXT_SITES:
        if key == "model_map":
            addr = codepatch.rom_to_ram(m_base) + extra   # unchanged words
        elif key == "pal_map":
            addr = codepatch.rom_to_ram(p_base)
        else:
            addr = codepatch.rom_to_ram(bt2)
        sites.append(codepatch.patch_lui_lo(d, lui_off, mem_off, addr))
    sites.append(codepatch.patch_lui_lo(d, codepatch.PAL_SITE,
                                        codepatch.PAL_SITE + 8,
                                        codepatch.rom_to_ram(pal2)))

    # after: every table is read by exactly its own site(s)
    model_rng = (codepatch.rom_to_ram(m_base), codepatch.rom_to_ram(p_base))
    new_p_rng = (codepatch.rom_to_ram(p_base),
                 codepatch.rom_to_ram(maps_end))
    new_bt_rng = (codepatch.rom_to_ram(bt2),
                  codepatch.rom_to_ram(bt2 + 4 * MAP_LEN_EXT2))
    new_pp_rng = (codepatch.rom_to_ram(pal2), codepatch.rom_to_ram(end2))
    want_new = {model_rng: [0x157E0, 0x15804, 0x19730],
                new_p_rng: [0x19850],
                new_bt_rng: [codepatch.MODEL_SITE + 8],
                new_pp_rng: [codepatch.PAL_SITE + 8]}
    for rng, w in want_new.items():
        got = [r["at"] for r in codepatch.code_refs(_free_refs(d, *rng))]
        if got != w:
            raise Refusal(f"after the patch {rng[0]:#010x} is read by "
                          + str([f"{g:#x}" for g in got]) + f", expected {w}")
    old_pp_rng = (codepatch.rom_to_ram(tab["pal_ptrs"]),
                  codepatch.rom_to_ram(tab["pal_ptrs"] + 4 * MAP_LEN_EXT))
    code = codepatch.code_refs(_free_refs(d, *old_pp_rng))
    if code:
        raise Refusal("after the patch the old palette pointer table is "
                      "still referenced by "
                      + ", ".join(f"{c['kind']}@{c['at']:#x}" for c in code))

    return {"model_map": m_base, "pal_map": p_base, "bt_table": bt2,
            "pal_ptrs": pal2, "end": end2,
            "model_map_ram": rng_maps[0], "pal_map_ram": new_p_rng[0],
            "bt_table_ram": new_bt_rng[0], "pal_ptrs_ram": new_pp_rng[0],
            "model_map_old": tab["model_map"],
            "pal_map_old": tab["pal_map"], "bt_table_old": bt_tab,
            "pal_ptrs_old": tab["pal_ptrs"],
            "model_entries": mv + [0] * 32, "pal_entries": pv + [0] * 32,
            "bt_entries": btv + [0] * 32, "pal_ptr_entries": len(p_ptrs),
            "sites": sites}


def repair_shared(d, tab, stock, guard, what="body-repair-shared"):
    """15s S1: restore the shared CAW body data 15k/15l corrupted, using the
    STOCK ROM as the reference (nothing stock here is hard-coded):

    * every menu-offered BodyType's model map entry, palette map entry and
      BT-table entry -> the stock selection;
    * every palette-group list a menu-offered BodyType selects whose 20
      FTIDs differ from stock -> those stock bytes are restored in place,
      and the painted list that was there is MOVED to a new palette group
      (a new dead-space list + a new palette pointer table slot), in
      descending group order (so group 18's c1 list -> group 20 and group
      16's c2 list -> group 21 on v18a).

    Run on a relocated, BodyType-keyed ROM BEFORE body-bodytype-extend (it
    fixes the maps and the 15r BT table where they are). `d` is written only
    after every check has passed."""
    if DEAD_LO <= tab["model_map"] < DEAD_HI:
        raise Refusal("the body maps are already extended: run "
                      "body-repair-shared before body-bodytype-extend")
    bt_tab, keyed = bt_state(d)
    if not keyed:
        raise Refusal("the model table is not BodyType-keyed: run "
                      "body-mesh-table first")
    if not (DEAD_LO <= bt_tab < DEAD_HI and DEAD_LO <= tab["pal_ptrs"]
            < DEAD_HI):
        raise Refusal("the body tables are not in the dead code: run "
                      "body-relocate first")
    lay = layout()
    check_guard_tail(d, lay)
    st = locate(stock)

    mv = _u16s(d, tab["model_map"], MAP_LEN)
    pv = _u16s(d, tab["pal_map"], MAP_LEN)
    mv_s = _u16s(stock, st["model_map"], MAP_LEN)
    pv_s = _u16s(stock, st["pal_map"], MAP_LEN)
    m_ptrs = table_ptrs(d, tab["model_ptrs"], MODEL_SLOTS)
    p_ptrs = table_ptrs(d, tab["pal_ptrs"], pal_cap(d, tab))
    p_ptrs_s = table_ptrs(stock, st["pal_ptrs"], PAL_SLOTS)
    bt_e = _u32s(d, bt_tab, MAP_LEN)
    menu = [b for b in guard.menu if b < MAP_LEN]

    map_fix = {b: mv_s[b] for b in menu if mv[b] != mv_s[b]}
    palmap_fix = {b: pv_s[b] for b in menu if pv[b] != pv_s[b]}
    bt_fix = {b: m_ptrs[mv_s[b]] for b in menu
              if bt_e[b] != m_ptrs[mv_s[b]] or b in map_fix}
    sel = sorted({pv[b] for b in menu} | {pv_s[b] for b in menu},
                 reverse=True)
    corrupted = []
    for g in sel:
        if g >= len(p_ptrs) or g >= len(p_ptrs_s):
            continue
        cur = _u16s(d, codepatch.ram_to_rom(p_ptrs[g]), LIST_PARTS)
        stk = _u16s(stock, codepatch.ram_to_rom(p_ptrs_s[g]), LIST_PARTS)
        if cur != stk:
            corrupted.append((g, cur, stk))
    if not (map_fix or palmap_fix or bt_fix or corrupted):
        raise Refusal(f"nothing to repair: every menu BodyType's maps, BT "
                      f"table entries and palette group lists "
                      f"{sel} already equal the stock ROM")
    n_p = len(p_ptrs)
    if n_p + len(corrupted) > PAL_SLOTS:
        raise Refusal(f"the palette pointer table has only {PAL_SLOTS - n_p} "
                      f"free slots for the {len(corrupted)} painted lists")

    used_end = max([lay["end"], bt_tab + 4 * MAP_LEN] + _dead_list_ends(d))
    off = -(-used_end // 8) * 8
    lists = {}
    for k, (g, _cur, _stk) in enumerate(corrupted):
        o = off + k * LIST_STRIDE
        if o + LIST_STRIDE > DEAD_HI:
            raise Refusal(f"the moved palette list at {o:#x}+{LIST_STRIDE:#x}"
                          f" would leave the dead space (ends {DEAD_HI:#x})")
        refs = _free_refs(d, codepatch.rom_to_ram(o),
                          codepatch.rom_to_ram(o + LIST_STRIDE))
        if refs:
            raise Refusal(f"the new list range "
                          f"{codepatch.rom_to_ram(o):#010x} is already "
                          f"referenced: "
                          + ", ".join(f"{r['kind']}@{r['at']:#x}"
                                      for r in refs))
        lists[g] = o
    tail = _free_tail_refs(d, off + len(corrupted) * LIST_STRIDE)
    if tail:
        raise Refusal("the spare free space is referenced: "
                      + ", ".join(f"{r['kind']}@{r['at']:#x}" for r in tail))

    writes = {"model_map": map_fix, "pal_map": palmap_fix,
              "bt_entry": {b: (v, None) for b, v in bt_fix.items()},
              "pal_list": {g: (codepatch.ram_to_rom(p_ptrs[g]), stk)
                           for g, _c, stk in corrupted}}
    for k, (g, cur, _stk) in enumerate(corrupted):
        writes["pal_list"][n_p + k] = (lists[g], cur)
    guard.check(d, tab, writes, what)

    rep = {"model_map": {b: (mv[b], v) for b, v in map_fix.items()},
           "pal_map": {b: (pv[b], v) for b, v in palmap_fix.items()},
           "bt_table": bt_tab,
           "bt_entries": {b: (bt_e[b], v) for b, v in bt_fix.items()},
           "restored": [], "moved": [], "layout": lay}
    for k, (g, cur, stk) in enumerate(corrupted):
        new_g = n_p + k
        src = codepatch.ram_to_rom(p_ptrs[g])
        rep["moved"].append((g, new_g, cur, lists[g]))
        rep["restored"].append((g, src, cur, stk))
        d[lists[g]:lists[g] + LIST_STRIDE] = bytes(d[src:src
                                                     + LIST_STRIDE])
        struct.pack_into(">I", d, tab["pal_ptrs"] + 4 * new_g,
                         codepatch.rom_to_ram(lists[g]))
        d[src:src + LIST_STRIDE] = bytes(stock[src:src + LIST_STRIDE])
    for b, v in map_fix.items():
        struct.pack_into(">H", d, tab["model_map"] + 2 * b, v)
    for b, v in palmap_fix.items():
        struct.pack_into(">H", d, tab["pal_map"] + 2 * b, v)
    for b, v in bt_fix.items():
        struct.pack_into(">I", d, bt_tab + 4 * b, v)
    return rep


def bodytype_add(proj, d, tab, bt, model_group, pal_from, record,
                 guard=None):
    """15s S3: claim a free BodyType (past the CAW menu: body_type_check)
    on an EXTENDED ROM: its model map entry = build group `model_group`
    (0-10, the meshes come from the BT-table entry), its palette map entry =
    the existing palette group `pal_from` (which no menu BodyType may
    select), its BT-table entry = that build group's model list, and one
    appearance record's BodyType byte becomes bt. `d` is written only after
    every check has passed."""
    if not DEAD_LO <= tab["model_map"] < DEAD_HI:
        raise Refusal("the body maps are not extended to 32 entries: run "
                      "body-bodytype-extend first")
    bt_tab, keyed = bt_state(d)
    if not keyed:
        raise Refusal("the model table is not BodyType-keyed: run "
                      "body-mesh-table first")
    if not 0 <= bt < tab["map_len"]:
        raise Refusal(f"BodyType {bt} out of range "
                      f"(0-{tab['map_len'] - 1})")
    ok, why = body_type_check(proj, tab, bt)
    if not ok:
        alt = free_bodytypes(proj, tab)
        raise Refusal(why + "; free BodyTypes that pass: "
                      + (str(alt) if alt else "none"))
    check_build_group(model_group, f"--model-group {model_group}")
    m_ptrs = table_ptrs(d, tab["model_ptrs"], MODEL_SLOTS)
    if model_group >= len(m_ptrs):
        raise Refusal(f"--model-group {model_group}: only {len(m_ptrs)} "
                      f"model groups exist")
    p_ptrs = table_ptrs(d, tab["pal_ptrs"], pal_cap(d, tab))
    if pal_from >= len(p_ptrs):
        raise Refusal(f"--palette-from-group {pal_from}: only {len(p_ptrs)} "
                      f"palette groups exist")
    for b in guard.menu if guard is not None else []:
        if b < tab["map_len"] and struct.unpack_from(
                ">H", d, tab["pal_map"] + 2 * b)[0] == pal_from:
            raise Refusal(f"palette group {pal_from} is the skin palette of "
                          f"Create-A-Wrestler BodyType {b}: it must not be "
                          f"given to another BodyType")
    cf = proj.costume_file()
    nrec = len(cf) // 38
    if not 0 <= record < nrec:
        raise Refusal(f"appearance record {record} out of range "
                      f"(0-{nrec - 1})")
    old_bt = cf[record * 38]
    if old_bt == bt:
        raise Refusal(f"record {record} already has BodyType {bt}")
    old_m = struct.unpack_from(">H", d, tab["model_map"] + 2 * bt)[0]
    old_p = struct.unpack_from(">H", d, tab["pal_map"] + 2 * bt)[0]
    old_e = _u32s(d, bt_tab, tab["map_len"])[bt]

    writes = {"model_map": {bt: model_group}, "pal_map": {bt: pal_from},
              "bt_entry": {bt: (m_ptrs[model_group], None)}}
    if guard is not None:
        guard.check(d, tab, writes, "body-bodytype-add")

    rep = {"bodytype": bt,
           "model_map": (old_m, model_group), "pal_map": (old_p, pal_from),
           "entry": (old_e, m_ptrs[model_group]),
           "record": (record, old_bt, bt), "record_off": record * 38,
           "model_group": model_group, "pal_group": pal_from}
    struct.pack_into(">H", d, tab["model_map"] + 2 * bt, model_group)
    struct.pack_into(">H", d, tab["pal_map"] + 2 * bt, pal_from)
    struct.pack_into(">I", d, bt_tab + 4 * bt, m_ptrs[model_group])
    return rep
