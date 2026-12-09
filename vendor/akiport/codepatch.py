"""Code-patch primitives (Phase 15q): find what references a RAM range, and
rewrite a lui/load pair to a new RAM address.

Verified by the reviewer (whole-ROM static scan + a live Project64 bridge) on
`roms/out/NM_rev_sting_v16b.z64` (md5 3553fc0925bb9b3042b21c6c7f0da028):

* the main code/data segment is ROM 0x1000-0x57000, loaded to RAM
  0x80000400: RAM = ROM - 0xC00 + 0x80000000 (same mapping as
  `bodies.ram_to_rom`). Code references can only come from this segment;
  data references (u32 pointer words) are scanned over the whole ROM.
* the No Mercy body block (Phase 15k) is packed end to end: there is no free
  space inside it, so a 12th model group / 20th palette group needs the
  pointer tables moved somewhere else.
* FREE SPACE = dead code: the function at ROM 0xDAEC-0xDE2F (836 B, RAM
  0x8000CEEC) starts `addiu sp,sp,-0x88` and ends `jr ra` / `addiu sp,sp,0x88`
  at 0xDE28; the next function starts at 0xDE30. Nothing in the whole ROM
  references it - no jal/j target, no u32 pointer word, no lui/addiu pair -
  and a bridge EXEC hook on 0x8000CEEC never fired across boot, Smackdown
  Mall, Create-A-Wrestler, an exhibition match with entrances and a 4-man
  Royal Rumble (a control hook on 0x80018A3C fired 111 times in the same
  session, proving the hook itself worked).
* each body pointer table has exactly ONE code reference in the whole ROM:

      model pointer table  RAM 0x80048A78 (ROM 0x49678, 11 u32)
          0x19854 lui  $a2,0x8005
          0x19858 addu $a2,$a2,$v1        (v1 = BodyType->group map entry)
          0x1985C lw   $a2,-0x7588($a2)
      palette pointer table RAM 0x80048AD4 (ROM 0x496D4, 19 u32)
          0x19864 lui  $a3,0x8005
          0x19868 addu $a3,$a3,$v0        (v0 = BodyType->palette group entry)
          0x1986C lw   $a3,-0x752c($a3)

  The two u16 maps (model map ROM 0x49648, palette map ROM 0x496A4, 24
  entries each, indexed by BodyType) do NOT move, so the other reads of the
  model map (0x157D8 / 0x157FC) and the palette map (0x1984C) stay valid.
"""

import struct

RAM_BASE = 0x80000000
CODE_LO, CODE_HI = 0x1000, 0x57000      # the loaded code segment, ROM offsets
DEAD_LO, DEAD_HI = 0xDAEC, 0xDE30       # the dead function, ROM (HI excl.)
DEAD_RAM = 0x8000CEEC                   # its RAM address
MODEL_SITE = 0x19854                    # ROM offset of the model-site lui
PAL_SITE = 0x19864                      # ROM offset of the palette-site lui

LUI, JAL, ADDIU = 0x0F, 0x02, 0x09
LSU = {0x20: "lb", 0x24: "lbu", 0x21: "lh", 0x25: "lhu", 0x23: "lw",
       0x28: "sb", 0x29: "sh", 0x2B: "sw"}
LOADS = {0x20, 0x24, 0x21, 0x25, 0x23}
INDEX_ADD = {0x20: "add", 0x21: "addu", 0x23: "subu", 0x24: "and",
             0x25: "or", 0x26: "xor"}
JR_RA_NOP = (0x03E00008, 0x00000000)    # "jr ra / nop"

FOLLOW = 40                             # instructions to follow a lui result


def rom_to_ram(off):
    return RAM_BASE + 0x400 + (off - 0x1000)


def ram_to_rom(ptr):
    return (ptr & 0x0FFFFFFF) + 0xC00


def hi_lo(addr):
    """(lui immediate, signed load offset) with the MIPS sign carry: an
    offset whose bit 15 is set is negative, so the upper half gains 1.

    hi_lo(0x80048A78) = (0x8005, -0x7588)  (0x80050000 - 0x7588)
    hi_lo(0x8000CEF8) = (0x8001, -0x3108)  (0x80010000 - 0x3108)
    hi_lo(0x8004D254) = (0x8005, -0x2DAC)  (0xD254 has bit 15 set: negative)
    hi_lo(0x80041F00) = (0x8004,  0x1F00)  (a positive halfword)
    """
    lo = addr & 0xFFFF
    if lo & 0x8000:
        lo -= 0x10000
        hi = (addr >> 16) + 1
    else:
        hi = addr >> 16
    return hi & 0xFFFF, lo


def _word(d, off):
    return struct.unpack_from(">I", d, off)[0]


def site_words(d, lui_off, mem_off):
    """The current (lui word, load word) of a lui/add/load site."""
    return _word(d, lui_off), _word(d, mem_off)


def site_addr(d, lui_off, mem_off):
    """The RAM address a lui/add/load site currently reads."""
    w, x = site_words(d, lui_off, mem_off)
    imm = x & 0xFFFF
    return ((w & 0xFFFF) << 16 | 0) + (imm - 0x10000 if imm & 0x8000 else imm)


def find_refs(d, lo, hi, code_lo=CODE_LO, code_hi=CODE_HI):
    """Everything in the ROM that can reference RAM range [lo, hi).

    * lui/load-store pairs: for every lui in the loaded code segment, follow
      its result register forward up to FOLLOW instructions and stop when the
      register is redefined (an `add reg,reg,index` that keeps it as the base
      continues the walk). Each load/store using it as its base gives the
      effective address lui_base + signed offset.
    * jal targets in the code segment.
    * big-endian u32 pointer words in the loaded code/data segment whose value
      is in the range (the data area's RAM-pointer tables). The scan is
      limited to that segment on purpose: a RAM pointer the game can
      dereference must itself live in loaded RAM, and a matching word in file
      data is a coincidence (on v16b, ROM 0x96AD54 in high-entropy compressed
      data reads 0x8000CFE1, inside the dead function).

    A reference whose own offset is inside the scanned range is ignored: the
    dead function jumps to another address inside itself (`jal` at 0xDC90
    targets 0x8000D10C = ROM 0xDD0C, both inside 0xDAEC-0xDE2F); that is
    internal control flow, not an entry into it.

    Returns a list of {"at": rom_off, "kind": ..., "addr": ram} sorted by
    offset; "lui" is the offset of the lui that produced the base.
    """
    out = []
    for off in range(code_lo & ~3, min(code_hi, len(d) - 4), 4):
        w = _word(d, off)
        op = w >> 26
        if op == JAL:
            t = RAM_BASE + ((w & 0x03FFFFFF) << 2)
            if lo <= t < hi:
                out.append({"at": off, "kind": "jal", "addr": t})
            continue
        if op != LUI or (w >> 21) & 31:
            continue
        reg = (w >> 16) & 31
        base = (w & 0xFFFF) << 16
        for j in range(off + 4, min(off + 4 * (FOLLOW + 1), code_hi), 4):
            x = _word(d, j)
            op = x >> 26
            rs, rt = (x >> 21) & 31, (x >> 16) & 31
            imm = x & 0xFFFF
            s = imm - 0x10000 if imm & 0x8000 else imm
            if op in LSU and rs == reg:
                a = (base + s) & 0xFFFFFFFF
                if lo <= a < hi:
                    out.append({"at": j, "lui": off,
                                "kind": "lui+" + LSU[op], "addr": a})
                if op in LOADS and rt == reg:
                    break               # the register is reloaded: stop
                continue
            if op == ADDIU and rt == reg and rs == reg:
                a = (base + s) & 0xFFFFFFFF
                if lo <= a < hi:
                    out.append({"at": j, "lui": off, "kind": "lui+addiu",
                                "addr": a})
                break                   # the register now holds the address
            if op == LUI and rt == reg:
                break
            if op == 0:
                if ((x >> 11) & 31) == reg:
                    if (x & 63) in INDEX_ADD and (rs == reg or rt == reg):
                        continue        # base + index: still the same base
                    break               # redefined from something else
                continue
            if rt == reg:
                break                   # redefined by another I-type op
    # u32 pointer words, loaded segment only
    seg_lo, seg_hi = code_lo & ~3, min(code_hi, len(d) - 4)
    top_lo, top_hi = lo >> 16, (hi - 1) >> 16
    if top_lo == top_hi:
        pat = struct.pack(">H", top_lo)
        pos = seg_lo
        while True:
            i = d.find(pat, pos, seg_hi)
            if i < 0:
                break
            pos = i + 1
            if i & 3:
                continue
            v = _word(d, i)
            if lo <= v < hi:
                out.append({"at": i, "kind": "ptr", "addr": v})
    else:
        for i in range(seg_lo, seg_hi, 4):
            v = _word(d, i)
            if lo <= v < hi:
                out.append({"at": i, "kind": "ptr", "addr": v})
    # a hit from inside the range is that region's own control flow, not a
    # reference into it
    r_lo, r_hi = ram_to_rom(lo), ram_to_rom(hi)
    out = [r for r in out if not r_lo <= r["at"] < r_hi]
    out.sort(key=lambda r: r["at"])
    return out


def code_refs(refs):
    """The subset of find_refs() results that are code (not pointer words)."""
    return [r for r in refs if r["kind"] != "ptr"]


def regs_read(w):
    """The GPRs one MIPS word READS (a conservative approximation).

    R-type arithmetic/logical/compare reads rs and rt; the pure shifts
    (sll/srl/sra) read only rt; jr/jalr read rs. Loads read the base rs,
    stores read rs and rt, branches read rs and rt, lui/J/jal read no GPR.
    Anything not recognised is treated as reading rs and rt, so the scan can
    only report MORE reads, never fewer.
    """
    op, rs, rt = w >> 26, (w >> 21) & 31, (w >> 16) & 31
    if op == 0:
        f = w & 63
        if f in (0x00, 0x02, 0x03):        # sll / srl / sra: rt only
            return {rt}
        if f in (0x08, 0x09):              # jr / jalr: rs only
            return {rs}
        if f in (0x0C, 0x0D):             # syscall / brk: no GPR operands
            return set()
        return {rs, rt}
    if op in (0x02, 0x03):                 # j / jal
        return set()
    if op == 0x0F:                         # lui: writes rt
        return set()
    if op in (0x20, 0x21, 0x22, 0x23, 0x24, 0x25):    # loads: base only
        return {rs}
    if op in (0x28, 0x29, 0x2B):           # stores
        return {rs, rt}
    return {rs, rt}                        # addi/andi/branches/...


def reg_reads(d, lo, hi, reg):
    """[(rom_off, word)] for every word-aligned instruction in [lo, hi]
    (inclusive) that reads GPR `reg`. Used to prove a register is dead after
    its last use: 15r re-points a load site, so the index register must not
    be read again before it is redefined."""
    return [(off, _word(d, off)) for off in range(lo, hi + 1, 4)
            if reg in regs_read(_word(d, off))]


def patch_lui_lo(d, lui_off, mem_off, addr):
    """Rewrite a `lui r,hi / add r,r,index / load r,lo(r)` site so that it
    reads `addr`; return what changed.

    Refuses (ValueError) unless the three words are exactly that shape: the
    lui at lui_off (opcode lui, rs = 0), an add of the lui result to an index
    register at lui_off + 4, and a load/store at mem_off whose BASE register is
    that same register. Nothing else in the site is touched, so the index
    register (the map entry) keeps working.
    """
    w = _word(d, lui_off)
    if w >> 26 != LUI or (w >> 21) & 31:
        raise ValueError(f"{lui_off:#x}: not a lui (word {w:08X})")
    reg = (w >> 16) & 31
    if mem_off != lui_off + 8:
        raise ValueError(f"{mem_off:#x}: the load must sit at the lui + 8 "
                         f"(lui / add / load pattern)")
    a = _word(d, lui_off + 4)
    if (a >> 26) or (a & 63) not in INDEX_ADD or ((a >> 11) & 31) != reg \
            or ((a >> 21) & 31) != reg:
        raise ValueError(f"{lui_off + 4:#x}: expected add "
                         f"r{reg},r{reg},index (word {a:08X})")
    x = _word(d, mem_off)
    op = x >> 26
    if op not in LSU:
        raise ValueError(f"{mem_off:#x}: expected a load/store opcode, "
                         f"got {op:02X} (word {x:08X})")
    if (x >> 21) & 31 != reg:
        raise ValueError(f"{mem_off:#x}: base register is "
                         f"${(x >> 21) & 31}, not the lui result r{reg}")
    old_addr = site_addr(d, lui_off, mem_off)
    hi, lo = hi_lo(addr)
    rt = (x >> 16) & 31          # keep the load's destination register (the
                                 # 15q/15r sites load INTO the base register,
                                 # the map sites at 0x15804/0x19850 do not)
    new_w = (LUI << 26) | reg << 16 | hi
    new_x = (op << 26) | reg << 21 | rt << 16 | (lo & 0xFFFF)
    struct.pack_into(">I", d, lui_off, new_w)
    struct.pack_into(">I", d, mem_off, new_x)
    if site_addr(d, lui_off, mem_off) != addr:
        raise ValueError(f"{mem_off:#x}: patched site decodes to "
                         f"{site_addr(d, lui_off, mem_off):#010x}, "
                         f"not {addr:#010x}")
    return {"lui_off": lui_off, "mem_off": mem_off, "lui": (w, new_w),
            "load": (x, new_x), "old_addr": old_addr, "addr": addr}


def write_guard(d, off):
    """"jr ra / nop" at off: a stray call into the dead function the free
    space came from returns instead of running table bytes as code."""
    if off & 3:
        raise ValueError(f"{off:#x}: the guard must be word aligned")
    old = _word(d, off)
    struct.pack_into(">II", d, off, *JR_RA_NOP)
    return {"at": off, "old": old, "new": JR_RA_NOP}
