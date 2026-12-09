"""16a: hair renders (read-only).

python tools/h16_render.py            -> all 16a renders into roms/out/diag

- Revenge Sting heads (Head model+texture, + face paint): white/red/surfer
- v31 c1..c4: head pair + hair-style overlay + fringe + painted body tiles
- candidate hair styles on Sting's head (front/side/back)
"""
import struct
import sys

sys.path.insert(0, r"D:\WWF no mercy\AkiWrestlerPort")
from PIL import Image, ImageDraw
from akiport.project import Project
from akiport import bodies, bodygroup, bodytex, heads, render3d
from akiport.model import Model
from akiport.textures import parse_ci4, parse_ci8, color5551

V31 = r"D:\WWF no mercy\roms\out\NM_rev_sting_v31.z64"
REV = r"D:\WWF no mercy\roms\WCW-nWo Revenge (USA).z64"
DIAG = r"D:\WWF no mercy\roms\out\diag"


class Mirrored:
    def __init__(self, m):
        self.m = m

    @property
    def positions(self):
        return [(-x, y, z) for x, y, z in self.m.positions]

    @property
    def faces(self):
        return [(a, c, b) for a, b, c in self.m.faces]

    def uv_texels(self, w, h):
        return self.m.uv_texels(w, h)


def pal16(p, fid):
    return [color5551(w) for w in bodytex.pal_words(p, fid, 16)]


def pal256(p, fid):
    return [color5551(w) for w in bodytex.pal_words(p, fid, 256)]


def ci4_tile(p, fid, pal):
    """(w, h, [(r,g,b,a)...]) indexed texture with a 16-colour palette."""
    w, h, px, _ = parse_ci4(p.read_file(fid))
    return w, h, [pal[k] for k in px]


def ci8_tile(p, pal_fid):
    w, h, px, _ = parse_ci8(p.read_file(pal_fid + 1))
    pal = pal256(p, pal_fid)
    return w, h, [pal[k] for k in px]


def ci8_tile_at(p, pal_fid, tex_fid):
    w, h, px, _ = parse_ci8(p.read_file(tex_fid))
    pal = pal256(p, pal_fid)
    return w, h, [pal[k] for k in px]


def over(base, top):
    """composite top over base (top alpha>=128 wins)."""
    return [t if t[3] >= 128 else b for b, t in zip(base, top)]


def views3(parts, scale=5):
    """front + side + back (x-mirror) strip."""
    ims = []
    for v in ("front", "side", "front"):
        pl = [(Mirrored(m), t, w, h) for m, t, w, h in parts] \
            if v == "back" or (v == "front" and ims and len(ims) == 2) \
            else parts
        im, _ = render3d.render_parts(pl, "front" if v == "back" else v,
                                      scale=scale)
        ims.append(im)
    lab = ("front", "side", "back")
    W = sum(i.width for i in ims) + 16
    H = max(i.height for i in ims) + 14
    out = Image.new("RGBA", (W, H), (40, 40, 60, 255))
    dr = ImageDraw.Draw(out)
    x = 0
    for nm, i in zip(lab, ims):
        out.paste(i, (x, 12), i)
        dr.text((x + 2, 2), nm, fill=(255, 255, 0))
        x += i.width + 8
    return out


# ---------- Revenge Sting ----------

def rev_heads():
    p = Project(REV)
    # Sting head set 0 pos 0: variant blocks = the three paints.
    # each block: three consecutive FTIDs per part: pal, model, tex.
    paints = {"white": 0x62, "red": 0x6B, "surfer": 0x74}
    for name, lo in paints.items():
        lo += 0xA00
        parts = []
        for tag, base in (("head", lo), ("face", lo + 6)):
            typ = [p.ftdb[b].file_type for b in (base, base + 1, base + 2)]
            assert typ[1] == "AkiModel", (tag, typ)
            if typ[0] == "Ci4Palette":
                w, h, tile = ci4_tile(p, base + 2, pal16(p, base))
            else:
                assert typ == ["Ci8Palette", "AkiModel", "Ci8Texture"], typ
                w, h, tile = ci8_tile_at(p, base, base + 2)
            parts.append((Model(p.read_file(base + 1), base + 1), tile, w, h))
        out = views3(parts)
        fn = rf"{DIAG}\16a_rev_hair_{name}.png"
        out.convert("RGB").save(fn)
        print("saved", fn)
        # head only (hair texture alone, no face paint)
        if p.ftdb[lo].file_type == "Ci4Palette":
            w, h, tile = ci4_tile(p, lo + 2, pal16(p, lo))
        else:
            w, h, tile = ci8_tile_at(p, lo, lo + 2)
        fn2 = rf"{DIAG}\16a_rev_hair_{name}_headonly.png"
        views3([(Model(p.read_file(lo + 1), lo + 1), tile, w, h)]) \
            .convert("RGB").save(fn2)
        print("saved", fn2)


# ---------- v31 head + body ----------

def head_tables(p):
    return heads.find(p)


def style_struct(p, hair):
    ptab = p.rule_tables["hair_struct"][0]
    ptr = struct.unpack_from(">I", p.rom.data, ptab + hair * 4)[0]
    off = (ptr & 0x0FFFFFFF) + 0xC00
    return struct.unpack_from(">6H", p.rom.data, off)


def hair_pal(p, colour):
    fid = struct.unpack_from(">H", p.rom.data, 0x49D2C + colour * 2)[0]
    return pal16(p, fid), fid


def face_pair(p, fn):
    fp = p.rule_tables["face"][0]
    pal = struct.unpack_from(">H", p.rom.data, fp + fn * 2)[0]
    return pal, pal + 1


def head_parts(p, ht, rec_bytes, hair=None, colour=None, front=None):
    """(parts, info): head model (skin + hair overlay + fringe) + face model.
    hair/colour/front default to the record's own bytes."""
    shape = rec_bytes[28]
    hair = rec_bytes[30] if hair is None else hair
    colour = rec_bytes[31] if colour is None else colour
    front = rec_bytes[32] if front is None else front
    e = ht.entry(shape, hair)
    if not e:
        raise SystemExit(f"no head pair for shape {shape} hair {hair}")
    _po, head_m, face_m = e
    slots = style_struct(p, hair)
    hp, hpal_fid = hair_pal(p, colour)
    # skin head texture, then the style Head overlay (same 32x64 UV space)
    sw, sh, stile = ci8_tile(p, ht.skin["male"][0])
    info = [f"head {head_m:04X} face {face_m:04X}",
            f"style {hair} struct={[f'{x:04X}' for x in slots]}"]
    if slots[0]:
        hw, hh, ht_tile = ci4_tile(p, slots[0], hp)
        if (hw, hh) == (sw, sh):
            stile = over(stile, ht_tile)
            info.append(f"hairHead {slots[0]:04X} pal {hpal_fid:04X}")
    parts = [(Model(p.read_file(head_m), head_m), stile, sw, sh)]
    fpal, ftex = face_pair(p, rec_bytes[29])
    fwp, fhp, ftile = ci8_tile(p, fpal)
    # fringe: drawn when the style's slot 4 is 0 (gate) and FrontHair set
    # (0 = "None", draws nothing); the game composites it onto the FACE
    # texture, not the head tile, so it is overlaid on ftile with a size
    # check against the face tile (fwp, fhp), not the head tile.
    if not slots[4] and front:
        ff = struct.unpack_from(">H", p.rom.data, 0x49CAC + front * 2)[0]
        fw, fh, ft_t = ci4_tile(p, ff, hp)
        if (fw, fh) == (fwp, fhp):
            ftile = over(ftile, ft_t)
            info.append(f"fringe {ff:04X}")
    parts.append((Model(p.read_file(face_m), face_m), ftile, fwp, fhp))
    info.append(f"face {rec_bytes[29]} pal {fpal:04X} tex {ftex:04X}")
    return parts, info


def body_parts(p, rec):
    d = p.rom.data
    tab = bodygroup.locate(d)
    ram2rom = bodies.ram_to_rom
    cf = p.costume_file()
    r = cf[rec * 38:rec * 38 + 38]
    bt = r[0]
    mg = bodygroup._u16s(d, tab["model_map"], tab["map_len"])[bt]
    pg = bodygroup._u16s(d, tab["pal_map"], tab["map_len"])[bt]
    mod_tab = ram2rom(bodygroup._u32s(d, tab["model_ptrs"],
                                      tab["model_n"] + 1)[mg])
    pal_tab = ram2rom(bodygroup._u32s(d, tab["pal_ptrs"],
                                      tab["pal_n"] + 1)[pg])
    models = bodygroup._u16s(d, mod_tab, 20)
    pals = bodygroup._u16s(d, pal_tab, 20)
    return models, pals, r


class ZNudge:
    """Same model shifted +z (closer to the front-view camera) so a hair
    overlay pass wins the z-buffer; UV wrapping uses the hair tile size."""

    def __init__(self, m, dz):
        self.m = m
        self.dz = dz

    @property
    def positions(self):
        return [(x, y, z + self.dz) for x, y, z in self.m.positions]

    @property
    def faces(self):
        return self.m.faces

    def uv_texels(self, w, h):
        return self.m.uv_texels(w, h)


def full_parts(p, ht, rec):
    """body (painted tiles) + head pair + hair Chest/UpperBack overlays."""
    models, pals, r = body_parts(p, rec)
    slots = style_struct(p, r[30])
    hp, _ = hair_pal(p, r[31])
    parts = []
    for i, mf in enumerate(models):
        if not mf or not pals[i]:
            continue
        w, h, tile = ci8_tile(p, pals[i])
        hs = slots[1] if i == 4 else slots[2] if i == 5 else 0
        if hs:
            hw, hh, htile = ci4_tile(p, hs, hp)
            if (hw, hh) == (w, h):
                tile = over(tile, htile)
        parts.append((Model(p.read_file(mf), mf), tile, w, h))
        hs = slots[1] if i == 4 else slots[2] if i == 5 else 0
        if hs:
            hw, hh, htile = ci4_tile(p, hs, hp)
            if (hw, hh) != (w, h):
                # same part drawn again with the hair tile (own wrapping),
                # nudged toward the camera so it draws over the body tile
                parts.append((ZNudge(Model(p.read_file(mf), mf), 0.5),
                              htile, hw, hh))
    hparts, info = head_parts(p, ht, r)
    return parts + hparts, info, models, pals


def main():
    rev_heads()
    p = Project(V31)
    ht = head_tables(p)
    cf = p.costume_file()
    for rec in (164, 165, 166, 167):
        r = cf[rec * 38:rec * 38 + 38]
        parts, info, models, pals = full_parts(p, ht, rec)
        print(f"rec {rec}: " + "; ".join(info))
        views3(parts, scale=4).convert("RGB").save(
            rf"{DIAG}\16a_v31_hair_c{rec}.png")
        print(f"saved 16a_v31_hair_c{rec}.png")
        # chest/upper-back tiles alone (hair baked in the painted tile?)
        for part, nm in ((4, "chestF"), (5, "backB")):
            pf = pals[part]
            if not pf:
                continue
            w, h, px, _ = parse_ci8(p.read_file(pf + 1))
            print(f"  rec {rec} part {part} {nm} tile {w}x{h} pal {pf:04X}")

    # candidates: long dark (9 Long1-Kane?, 10 Long3-Kane, 12 Long2-Jericho)
    # short blond (19 Cleancut-Rock, 3 Short2, 4 Short3-Vince)
    cands = {164: [9, 10, 12], 165: [9, 10, 12], 166: [19, 3, 4],
             167: [9, 10, 12]}
    for rec, hs in cands.items():
        r = cf[rec * 38:rec * 38 + 38]
        for hair in hs:
            colour = 1 if rec == 166 else 5      # blond vs black
            parts, info = head_parts(p, ht, r, hair=hair, colour=colour,
                                     front=0)
            views3(parts, scale=5).convert("RGB").save(
                rf"{DIAG}\16a_cand_c{rec}_h{hair}.png")
            print(f"saved 16a_cand_c{rec}_h{hair}.png :: " + "; ".join(info))


if __name__ == "__main__":
    main()
