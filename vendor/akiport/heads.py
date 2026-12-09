"""No Mercy head parts: HeadShape + HairType -> (head model, face model).

No Mercy assembles a head from SHARED parts. The appearance record's
HeadShape byte indexes a per-sex table of pointers; each points at a list
indexed by HairType whose entry is a pair of file ids:

    head_lists[sex][HeadShape] -> list[hair] -> (u16 head_model,
                                                 u16 face_model)

(the same chain Marty Monero documents in Anvil, aki/regions.js
headPartsOf; here it is located by evidence, not by a hard-coded offset).
The head model carries the SHARED '[Skin] Head' texture; the face model
carries the per-wrestler face texture that FaceNumber selects. Both sit on
bone 4 (head), so head + face together are what the chin box measures.

Nothing here writes: the module only reads. `pair_at` tells a caller which
ROM offset a (shape, hair) pair record lives at - so a clone can be
pointed at by patching those 4 bytes - and `users()` says which appearance
records share it.
"""

import struct

RAM = 0x80000000


def ram_to_rom(ptr):
    return (ptr & 0x0FFFFFFF) + 0xC00


class HeadTables:
    def __init__(self, data, pair_at, lists, tables, male, female, neck,
                 skin):
        self.data = data
        self.pair_at = pair_at        # rom off -> (head_model, face_model)
        self.lists = lists            # rom off -> {hair: pair_off}
        self.tables = tables          # [(start, [list starts])]
        self.male = male              # (table start, shape count)
        self.female = female
        self.neck = neck              # (model fid, texture fid) shared neck
        self.skin = skin              # {"male": (pal, tex), "female": ...}

    def list_start(self, shape, female=False):
        base = (self.female if female else self.male)[0]
        return ram_to_rom(struct.unpack_from(">I", self.data,
                                             base + shape * 4)[0])

    def shape_list(self, shape, female=False):
        return self.lists.get(self.list_start(shape, female))

    def entry(self, head_shape, hair_type, female=False):
        """(pair_off, head_model, face_model) or None."""
        lst = self.shape_list(head_shape, female)
        if not lst:
            return None
        po = lst.get(hair_type)
        if po is None:
            return None
        h, f = self.pair_at[po]
        return po, h, f

    def shapes(self, female=False):
        base, count = self.female if female else self.male
        return range(count)


def find(proj):
    """Locate the head tables of a No Mercy ROM by structure + file-DB
    comments. Returns a HeadTables."""
    rom = proj.rom.data
    models = {fid for fid, e in proj.ftdb.items()
              if e.file_type == "AkiModel"}
    faces = {fid for fid, e in proj.ftdb.items()
             if e.file_type == "AkiModel"
             and (e.comment or "").strip().lower().startswith("[face]")}

    # 1. pair records: (u16 model, u16 face model)
    pair_at = {}
    for f in faces:
        pat = struct.pack(">H", f)
        at = rom.find(pat)
        while at >= 0:
            if at % 4 == 2 and at >= 2:
                a = int.from_bytes(rom[at - 2:at], "big")
                if a in models and a != f:
                    pair_at[at - 2] = (a, f)
            at = rom.find(pat, at + 1)

    # 2. every 4-aligned RAM pointer in the ROM
    ptr_at = {}
    for i, (x,) in enumerate(struct.iter_unpack(">I",
                                                rom[:len(rom) & ~3])):
        if x & 0xF0000000 == RAM and x:
            off = ram_to_rom(x)
            if 0 <= off < len(rom):
                ptr_at[i * 4] = off

    ats = sorted(ptr_at)

    def runs(pred):
        out, i = [], 0
        while i < len(ats):
            j = i
            while (j + 1 < len(ats) and ats[j + 1] == ats[j] + 4
                   and pred(ptr_at[ats[j]]) and pred(ptr_at[ats[j + 1]])):
                j += 1
            if j > i and pred(ptr_at[ats[i]]):
                out.append((ats[i], ats[j] + 4 - ats[i]))
            i = j + 1
        return out

    # 3. hair lists: runs of RAM pointers whose targets are pair records
    lists = {}
    for start, ln in runs(lambda off: off in pair_at):
        n = ln // 4
        if n < 8:
            continue
        lst = {k: ptr_at[start + k * 4] for k in range(n)}
        if all(v in pair_at for v in lst.values()):
            lists[start] = lst

    # 4. shape tables: runs of RAM pointers whose targets are list starts
    tables = [(s, [ptr_at[s + k * 4] for k in range(ln // 4)])
              for s, ln in runs(lambda off: off in lists) if ln >= 4 * 4]

    def sex_of(start):
        """'male' / 'female' from the face-model comments of its lists."""
        seen = []
        for po in lists.get(start, {}).values():
            c = (proj.ftdb.get(pair_at[po][1]).comment or "").lower()
            seen.append("female" if "female" in c else "male")
        if not seen:
            return None
        return "female" if seen.count("female") * 2 > len(seen) else "male"

    def family(start):
        """The '[Face] Male 3 - ...' family a list belongs to."""
        import re
        for po in lists.get(start, {}).values():
            m = re.search(r"\[face\] (male|female) (\d+)",
                          (proj.ftdb.get(pair_at[po][1]).comment
                           or "").lower())
            if m:
                return m.group(1), int(m.group(2))
        return None

    male = female = None
    for start, lsts in tables:
        kinds = [sex_of(s) for s in lsts]
        if male is None and kinds and kinds[0] == "male":
            # shape i selects face family i+1; the table ends at the first
            # entry that breaks that rule. No Mercy's female table is the
            # same array shifted (Anvil: female = male + 3 entries) and
            # repeats earlier lists, so this is how the two are separated.
            n = 0
            while n < len(lsts):
                fam = family(lsts[n])
                if not fam or fam[0] != "male" or fam[1] != n + 1:
                    break
                n += 1
            if n:
                male = (start, n)
    if male is None:
        raise LookupError("no male head-shape table found")

    ht = HeadTables(rom, pair_at, lists, tables, male, None, (None, None),
                    _find_skin(proj))
    ht.neck = _find_neck(proj, sorted({ht.pair_at[po][0]
                                       for po in _male_lists(ht)}))
    return ht


def _male_lists(ht):
    """The pair-record offsets of every list the male table reaches."""
    out = []
    for shape in ht.shapes():
        for po in (ht.shape_list(shape) or {}).values():
            out.append(po)
    return out


def _find_neck(proj, heads):
    """NM has ONE neck mesh for every head (Anvil: files.neck.model). It is
    the unnamed AkiModel immediately below the run of head models."""
    if not heads:
        return (None, None)
    lo = heads[0]
    for cand in range(lo - 1, max(-1, lo - 8), -1):
        e = proj.ftdb.get(cand)
        if e and e.file_type == "AkiModel" and not (e.comment or "").strip():
            return cand, None
    return None, None


def _find_skin(proj):
    """The shared '[Skin] Head' texture/palette pairs (male, female)."""
    out = {}
    for fid, e in proj.ftdb.items():
        c = (e.comment or "").strip().lower()
        if e.file_type == "Ci8Texture" and c.startswith("[skin] head"):
            out["female" if "small ear" in c else "male"] = (fid - 1, fid)
    return out


def users(proj, tables, female=False):
    """{pair_off: [(record index, head_shape, hair_type), ...]} for every
    appearance record that resolves through this sex's shape table."""
    base, count = tables.female if female else tables.male
    cf = proj.costume_file()
    out = {}
    for w in proj.wrestlers:
        rec = cf[w.appearance * 38:w.appearance * 38 + 38]
        shape, hair = rec[28], rec[30]
        if shape >= count:
            continue
        po = tables.shape_list(shape, female)
        if not po:
            continue
        off = po.get(hair)
        if off is None:
            continue
        out.setdefault(off, []).append((w.index, shape, hair))
    return out
