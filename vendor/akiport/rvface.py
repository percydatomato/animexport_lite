"""Revenge face lookup (Phase 14c).

The old lookup followed the default-costume entry's head byte into
HeadDefs[head] and took the FIRST block it found. That block is a shared
variant: head 0 (used by 72 of the 90 wrestlers) lands on FTID 0x0A6A,
which the file DB calls '[Face] Sting (white paint)'. So most Revenge
wrestlers 'had' Sting's face - that is the bug, not the pointer key
(DefaultCostumePointers is 360 B = 90 pointers = def order, per VPW's own
location table).

Real structure: HeadDefs[h] (10 entries) -> a list of 'head set'
pointers; each head-set record is 1..3 pointers to variant records, a
0 terminator, then 9 FTIDs = the wrestler's own [Head]/[Neck]/[Face]
files (each face is a triple: Ci8Palette, AkiModel, Ci8Texture, so the
palette is texture - 2). The face of a wrestler is found by evidence:
the file DB names the face files ('[Face] Goldberg'), so the head set
whose block carries a face named after the wrestler is that wrestler's.
"""


FIELDS = ("face_texture", "face_palette", "skin_color", "head_model",
          "neck_texture", "neck_palette", "head", "costume", "how")


def _cmt(proj, t):
    m = proj.ftdb.get(t)
    return (m.comment or "").strip() if m else ""


def _typ(proj, t):
    m = proj.ftdb.get(t)
    return m.file_type if m else ""


def _blocks(proj, off, seen, depth=0):
    """(own FTIDs, [variant own FTIDs]) for a head-set record."""
    if off in seen or depth > 4:
        return [], []
    seen.add(off)
    words = proj.rom.read(off, 44)
    ptrs = []
    for j in range(11):
        v = int.from_bytes(words[j * 4:j * 4 + 4], "big")
        if v and v & 0xF0000000 == 0x80000000:
            ptrs.append(v)
        else:
            break
    fts = [int.from_bytes(proj.rom.read(off + len(ptrs) * 4 + k * 2, 2),
                          "big") for k in range(9)]
    subs = []
    for v in ptrs:
        from .wrestlers import pointer_to_rom
        o = pointer_to_rom(v)
        if o == off:
            continue
        own, _s = _blocks(proj, o, seen, depth + 1)
        if own:
            subs.append(own)
    return fts, subs


def head_sets(proj):
    """All head sets: [{'head','pos','own','variants'}] (cached)."""
    cache = getattr(proj, "_rv_head_sets", None)
    if cache is not None:
        return cache
    from .wrestlers import pointer_to_rom
    rom, loc = proj.rom, proj.locations
    hdp = loc.head_defs_ptr
    starts, h = [], 0
    while h < 32:
        v = int.from_bytes(rom.read(hdp + h * 4, 4), "big")
        if not v or v & 0xF0000000 != 0x80000000:
            break
        starts.append(pointer_to_rom(v))
        h += 1
    out = []
    for i, s in enumerate(starts):
        end = starts[i + 1] if i + 1 < len(starts) else hdp
        seen = set()
        for k in range((end - s) // 4):
            off = pointer_to_rom(int.from_bytes(rom.read(s + k * 4, 4),
                                                "big"))
            own, subs = _blocks(proj, off, seen)
            if own:
                out.append({"head": i, "pos": k, "off": off, "own": own,
                            "variants": subs})
    proj._rv_head_sets = out
    return out


def _norm(s):
    import re
    return " ".join(re.sub(r"[^a-z0-9 ]", " ", (s or "").lower()).split())


def toks(s):
    return {t for t in _norm(s).split() if len(t) > 1}


def face_pieces(proj, tex):
    """(face texture, face palette) - the triple is pal, model, texture."""
    if _typ(proj, tex) != "Ci8Texture" or _typ(proj, tex - 2) != "Ci8Palette":
        return None
    return tex, tex - 2


def named_faces(proj):
    """{texture: face name} for every face file named in the file DB,
    over every block (own and variant) of every head set."""
    out = {}
    for hs in head_sets(proj):
        for block in [hs["own"]] + hs["variants"]:
            for t in block:
                c = _cmt(proj, t)
                if c.lower().startswith("[face]"):
                    name = c[6:].split("(")[0].strip()
                    if name and face_pieces(proj, t):
                        out.setdefault(t, name)
    return out


def _chain(proj, w):
    """Old default-costume chain, kept only as a checked fallback and for
    the MaskDef fields (skin colour)."""
    from .wrestlers import Wrestler, resolve_chain_revenge
    d = w if isinstance(w, dict) else {}
    shim = Wrestler(d.get("index", getattr(w, "index", 0)),
                    id4=d.get("id4", getattr(w, "id4", 0)),
                    id2=d.get("id2", getattr(w, "id2", 0)))
    try:
        return resolve_chain_revenge(proj.rom, proj.locations, shim)
    except Exception:
        return {}


def _chain_face(proj, w):
    return _chain(proj, w).get("face_texture")


def resolve_face(proj, w, rep=None):
    """Face pieces for a Revenge wrestler, by evidence.

    Returns a dict with face_texture/face_palette plus 'how' and
    'head_set', or None (with the reason in rep) when the face cannot be
    tied to this wrestler.
    """
    rep = rep if rep is not None else []
    long_ = w["long"] if isinstance(w, dict) else w.name
    short = w["short"] if isinstance(w, dict) else w.name
    wt = toks(long_) | toks(short)
    wt |= toks(getattr(w, "name", "") or (w.get("raw")
                                          if isinstance(w, dict) else ""))
    wt.discard("")
    hits = []
    for hs in head_sets(proj):
        for block, tag in [(hs["own"], "own")] + \
                          [(v, "variant") for v in hs["variants"]]:
            for t in block:
                c = _cmt(proj, t)
                if not c.lower().startswith("[face]"):
                    continue
                full = c[6:].strip()
                if not full.strip() or not (toks(full.split("(")[0]) <= wt):
                    continue
                if face_pieces(proj, t):
                    hits.append((t, full, tag))
    tex = pal = how = None
    bases = {t[1].split("(")[0].strip().lower() for t in hits}
    if len(bases) == 1:
        tex, how = hits[0][0], "file DB name"
        if len(hits) > 1:
            how += (f" ({len(hits)} paint variants, first in the head set)")
        pal = tex - 2
    elif len(hits) > 1:
        rep.append("  face: REFUSE - the name matches several wrestlers' "
                   "face files: " + ", ".join(f"{t:#06x} ({n})"
                                              for t, n, _g in hits))
        return None
    ch = _chain(proj, w)
    if tex is None:
        old = ch.get("face_texture")
        owners = [hs for hs in head_sets(proj) if old in hs["own"]]
        pc = face_pieces(proj, old) if old is not None else None
        if old and owners and pc:
            tex, pal = pc
            how = "default-costume chain (face not named in the file DB)"
        else:
            rep.append(f"  face: not copied - no file-DB face named after "
                       f"{long_!r}, and the default-costume chain gives "
                       f"{old if old is None else hex(old)}, which is a "
                       "shared variant, not a head set of its own")
            return None
    entry = next((hs for hs in head_sets(proj) if tex in hs["own"]), None)
    fields = ch.get("fields") or {}
    return {"face_texture": tex, "face_palette": pal,
            "skin_color": fields.get("SkinColor"),
            "head_model": ch.get("head_model"),
            "neck_texture": ch.get("neck_texture"),
            "neck_palette": ch.get("neck_palette"),
            "head": entry["head"] if entry else None,
            "costume": entry["pos"] if entry else None, "how": how}
