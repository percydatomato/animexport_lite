"""ROM animation scan: id, frames, header end-type/turn, move name/category,
partner anim. Vendored reader code does the decoding (vendor/akiport).
Scan cached per ROM md5 in .cache/scan_<md5>.json."""
import hashlib
import json
import os
import struct
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
VENDOR = os.path.join(HERE, "vendor")
TOOLS = os.path.join(VENDOR, "tools")
for _p in (VENDOR, TOOLS):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from akiport.project import Project           # noqa: E402
from akiport import anim as aanim             # noqa: E402

FRAME = 0x62
TOKI1_ENTRY = 0x24
FIRST_ANIM = 0x2DD9
TOKI1_FID = 0x2BF


def rom_md5(path, blocks=1 << 20):
    h = hashlib.md5()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(blocks), b""):
            h.update(b)
    return h.hexdigest()


def open_rom(path):
    """-> Project for an NM ROM; raises ValueError for anything else."""
    if not os.path.isfile(path):
        raise ValueError("file not found: %s" % path)
    p = Project(path)
    if p.rom.game not in ("NoMercy", "NoMercyPlusV3"):
        raise ValueError("not a No Mercy ROM (detected: %s)" % p.rom.game)
    if p.rom.game == "NoMercyPlusV3":
        raise ValueError("not a No Mercy ROM (No Mercy Plus V3 hack not supported)")
    return p


def _header(p, fid):
    d = p.read_file(fid)
    if len(d) < 4 + FRAME or (len(d) - 4) % FRAME:
        return None
    w0, w1 = struct.unpack_from(">2H", d, 0)
    rows = (len(d) - 4) // FRAME
    frames = (w1 >> 1) + 1
    if not 0 < frames <= rows:
        frames = rows
    return w0, rows, frames


def move_index(p, base):
    """{anim_fid: dict(name, category, partner, role, repeat)} from all
    [Move Names] tables (parse_move_table = vendored akiport/anim.py).
    Priority (2026-12-09): an entry's OWN file (role A) wins over the a+1 guess
    (role B) of another entry, and real names win over placeholders like
    "(( no name OK ))" - else single-file moves (taunts) got the NEXT file's
    label: Taunt 022 is 0x423A, not 0x423B."""
    def placeholder(n):
        return (n or "").strip().startswith("((")

    ents_all = []
    for fid, tname in aanim.move_tables(p):
        cat = tname[len(aanim.MOVE_TABLE_PREFIX):].strip()
        try:
            ents = aanim.parse_move_table(p.read_file(fid))
        except Exception:
            continue
        for _d, vals, mname in ents:
            if vals[2] == 0xFFFF:
                continue
            ents_all.append((base + vals[2], base + vals[3] if vals[3] != 0xFFFF else None, mname, cat))
    out = {}
    # 1 own files with real names, 2 own files with placeholders, 3 the a+1 partner guesses
    for want_role, want_ph in (("A", False), ("A", True), ("B", False), ("B", True)):
        for a, rep, mname, cat in ents_all:
            if placeholder(mname) != want_ph:
                continue
            af = a if want_role == "A" else a + 1
            if af in out:
                continue
            out[af] = dict(name=mname, category=cat,
                           partner=(a + 1) if want_role == "A" else a,
                           role=want_role, repeat=rep)
    # a single-file move (taunt, strike): its a+1 is another entry's OWN file -> no partner
    for af, e in out.items():
        if e["role"] == "A" and out.get(af + 1, {}).get("role") == "A":
            e["partner"] = None
    for a, rep, mname, cat in ents_all:
        if rep is not None:
            out.setdefault(rep, dict(name=mname, category=cat,
                                     partner=None, role="Repeat",
                                     repeat=None))
    return out


def placement(category):
    """Pair placement type from the move category name (the data's own words)."""
    c = (category or "").lower()
    if "ground" in c:
        return "ground"
    if "grapple" in c:
        return "grapple"
    return None


def scan(p, md5=None, cache=True, log=lambda s: None):
    """-> dict(md5, rom, base, anims: [ {id, frames, rows, endtype, turn,
    name, category, partner, role, placement} ]) - only files that decode as
    animations (whole Toki1 range) are listed."""
    if md5 is None:
        md5 = rom_md5(p.rom.path)
    cdir = os.path.join(HERE, ".cache")
    cpath = os.path.join(cdir, "scan2_%s.json" % md5)   # scan2: name priority fix 2026-12-09
    if cache and os.path.isfile(cpath):
        with open(cpath) as f:
            return json.load(f)
    rep = []
    base = aanim.move_base(p, rep)
    if base is None:
        raise ValueError("cannot derive move-animation base from this ROM")
    tok = p.read_file(TOKI1_FID)
    n = len(tok) // TOKI1_ENTRY
    midx = move_index(p, base)
    log("move base %#06x, %d anim records" % (base, n))
    anims = []
    bad = 0
    for i in range(n):
        fid = FIRST_ANIM + i
        h = _header(p, fid)
        if h is None:
            bad += 1
            continue
        w0, rows, frames = h
        m = midx.get(fid)
        anims.append(dict(id=fid, frames=frames, rows=rows,
                          endtype=w0 >> 10, turn=w0 & 0x3FF,
                          name=m["name"] if m else "",
                          category=m["category"] if m else "",
                          partner=m["partner"] if m else None,
                          role=m.get("role", "") if m else "",
                          placement=placement(m["category"]) if m else None))
    res = dict(md5=md5, rom=os.path.basename(p.rom.path), base=base,
               anims=anims, skipped=bad)
    if cache:
        os.makedirs(cdir, exist_ok=True)
        with open(cpath, "w") as f:
            json.dump(res, f)
    return res


if __name__ == "__main__":
    import time
    t0 = time.time()
    pr = open_rom(sys.argv[1])
    s = scan(pr, cache="--nocache" not in sys.argv)
    print("base %#x anims %d skipped %d  %.1fs" %
          (s["base"], len(s["anims"]), s["skipped"], time.time() - t0))
    for want in (0x34C1, 0x34C2, 0x3E3D, 0x3E3E):
        a = next((x for x in s["anims"] if x["id"] == want), None)
        print(hex(want), a and (a["name"], a["partner"] and hex(a["partner"]),
                                a["placement"], a["endtype"], a["turn"]))
