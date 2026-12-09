"""Cross-game MOVE ANIMATION import (Phase 13a): one strike at a time.

Verified facts this rests on (see DESIGN.md "Animations (Phase 13a)"):
  * an animation value IS a file-table ID; the first animation ID per game
    (VPW Studio DefaultGameData FirstAnimationFileID) equals the lowest
    AkiAnimation ID in that game's file DB: No Mercy 0x2DD9, VPW2 0x1A90,
    Revenge 0x0E39.
  * Toki2 = each animation file's first 4 bytes. The RAM table the starter
    kit dumps (NM v1.0 0x80324FC0, stride 4, 5761 entries for animations
    2DD9..4459) matches the Rev 1 animation headers 5761/5761, and no code
    in the ROM materialises that base -> the game copies the header from the
    animation file itself, so copying the file is enough (no ROM table).
  * Toki1 = one file per game ("Toki1 values": NM 0x02BF, VPW2 0x034B,
    Revenge 0x020F), 0x24-byte entries indexed by (animID - firstAnimID);
    the format is the same in all three games.
  * frames are 0x62 bytes in every AKI game, so (size-4) % 0x62 == 0.
"""
import struct

from akiport import endpose, endstate

FRAME = 0x62
TOKI1_ENTRY = 0x24
MOVE_TABLE_PREFIX = "[Move Names]"


def move_tables(proj):
    """[(file ID, table name)] for every [Move Names] table."""
    return [(k, (v.comment or "").strip()) for k, v in proj.ftdb.items()
            if (v.comment or "").strip().startswith(MOVE_TABLE_PREFIX)]


def parse_move_table(data):
    """[Move Names] layout (verified, see DESIGN 13b/13c): u8 entry count,
    then per entry u8 DamageInfo + 5 BE u16 (PreviewPos, MoveLink, AnimID,
    RepeatAnimID, MasterMoveID) + NUL-terminated Shift-JIS name."""
    n, pos, ents = data[0], 1, []
    while len(ents) < n and pos + 11 <= len(data):
        vals = struct.unpack_from(">5H", data, pos + 1)
        e = data.find(b"\x00", pos + 11)
        if e < 0:
            break
        ents.append((data[pos], vals,
                     data[pos + 11:e].decode("shift_jis", "replace")))
        pos = e + 1
    return ents


def anim_role(comment):
    """Role of an animation inside a move set: (player, segment) where
    player is 'P1' (attacker) / 'P2' (receiver) / '' and segment is
    '', 'Repeat', 'Release', 'Win', 'Break Up', 'Reversal N'...
    Returned as a string like 'P1', 'P2 (Repeat)', 'P1 (Break Up)'."""
    c = (comment or "").rstrip()
    seg = ""
    if c.endswith(")") and "(" in c:
        tail = c[c.rfind("("):]
        inner = tail[1:-1]
        if inner.split(" ")[0] in ("Repeat", "Release", "Win", "Break",
                                   "Reversal"):
            seg = inner
            c = c[:c.rfind("(")].rstrip()
    if c.endswith("(P1)") or c.endswith(" P1"):
        p = "P1"
    elif c.endswith("(P2)") or c.endswith(" P2"):
        p = "P2"
    else:
        p = ""
    return f"{p} ({seg})" if seg else p


def anim_label(comment):
    """Move name part of a comment: '[Front Weak Grapple A] Chest Chop (P1)'
    -> 'Chest Chop'; '[Back Weak Grapple] Sleeper Hold P1 (Break Up)'
    -> 'Sleeper Hold'."""
    c = (comment or "").strip()
    j = c.find("]")
    if c.startswith("[") and j >= 0:
        c = c[j + 1:].strip()
    role = anim_role(c)
    seg = role.split(" (")[1][:-1] if " (" in role else ""
    if seg:
        c = c[:c.rfind("(")].strip()
    for suf in ("(P1)", "(P2)", " P1", " P2"):
        if c.endswith(suf):
            c = c[:-len(suf)].strip()
            break
    return c


def move_comment_index(proj):
    """{move name: [(file ID, role, comment)]} over AkiAnimation files."""
    idx = {}
    for k, v in proj.ftdb.items():
        if v.file_type != "AkiAnimation":
            continue
        name = anim_label(v.comment)
        if name:
            idx.setdefault(name, []).append((k, anim_role(v.comment),
                                             v.comment))
    for v in idx.values():
        v.sort()
    return idx


def move_base(proj, rep):
    """Derive the move-animation block base (VPW 'FirstMoveAnimationID')
    from the [Move Names] tables themselves: the AnimID field indexes it, so
    base = (file whose comment names the move) - AnimID. Majority vote."""
    votes = {}
    idx = move_comment_index(proj)
    for fid, _name in move_tables(proj):
        for _d, vals, mname in parse_move_table(proj.read_file(fid))[:8]:
            for afid, role, _c in idx.get(mname, []):
                if role == "" or role == "P1":
                    votes[afid - vals[2]] = votes.get(afid - vals[2], 0) + 1
    if not votes:
        rep.append("  REFUSE: cannot derive the move-animation base")
        return None
    base = max(votes, key=votes.get)
    rep.append(f"  move-animation base {base:#06x} "
               f"({votes[base]} agreeing votes)")
    return base


def resolve_move_nm(proj, move, table, base, rep):
    """NM move -> its N animation files (P1, P2, and any Repeat/Release/
    Win/Break-Up segments) via its [Move Names] entry. The set is the
    contiguous run of AkiAnimation files starting at base+AnimID and
    bounded by the next entry's AnimID in the same table (verified:
    strikes 1 file, simple grapples 2, Bearhug 3, Sleeper Hold 10 =
    P1/P2 x start/Repeat/Release/Win/Break Up). Exact name match;
    otherwise list candidates and stop."""
    tabs = move_tables(proj)
    if table:
        want = table if table.startswith(MOVE_TABLE_PREFIX) else \
            MOVE_TABLE_PREFIX + " " + table
        tabs = [t for t in tabs if t[1] == want]
        if not tabs:
            rep.append(f"  REFUSE: no table '{want}'. First tables: "
                       + ", ".join(t[1][13:]
                                   for t in move_tables(proj)[:12]))
            return None
    hits = []
    for fid, tname in tabs:
        ents = parse_move_table(proj.read_file(fid))
        for i, (_d, vals, mname) in enumerate(ents):
            if mname == move:
                hits.append((fid, tname, i, vals, ents))
    if not hits:
        cand = sorted({m for fid, _t in tabs
                       for _d, _v, m in parse_move_table(proj.read_file(fid))
                       if move.lower() in m.lower()})
        rep.append(f"  REFUSE: no move '{move}' exactly. Candidates: "
                   + (", ".join(cand[:15]) or "none"))
        return None
    if len(hits) > 1:
        rep.append("  REFUSE: move in several tables: "
                   + ", ".join(f"{h[1]}[{h[2]}]" for h in hits))
        return None
    _fid, tname, i, vals, ents = hits[0]
    anim, repeat = vals[2], vals[3]
    nxt = [v[2] for j, (_d, v, _m) in enumerate(ents)
           if j != i and v[2] > anim]
    nxt += [v[3] for j, (_d, v, _m) in enumerate(ents)
            if j != i and v[3] != 0xFFFF and v[3] > anim]
    hi = min(nxt) if nxt else anim + 20
    files = []
    for f in range(base + anim, base + hi):
        m = proj.file_meta(f)
        if not m or m.file_type != "AkiAnimation" or \
                anim_label(m.comment) != move:
            break
        files.append(f)
    if not files:
        rep.append(f"  REFUSE: no AkiAnimation at {base + anim:#06x} named "
                   f"'{move}'")
        return None
    if repeat != 0xFFFF and base + repeat not in files:
        rep.append(f"  REFUSE: RepeatAnimID {base + repeat:#06x} outside the "
                   f"set {[hex(x) for x in files]}")
        return None
    rep.append(f"  {tname}[{i}] '{move}' AnimID={anim:#04x} "
               f"Repeat={repeat:#06x} -> {len(files)} files")
    for f in files:
        rep.append(f"      {f:#06x} {anim_role(proj.file_meta(f).comment) or '-':16s} "
                   f"{proj.file_meta(f).comment}")
    return files


def resolve_move_comments(proj, move, rep):
    """Revenge/VPW2 (no [Move Names] tables): the move's animations are the
    AkiAnimation files whose file DB comment names it (P1/P2/Repeat)."""
    idx = move_comment_index(proj)
    if move not in idx:
        cand = sorted(n for n in idx if move.lower() in n.lower())
        rep.append(f"  REFUSE: no move '{move}' exactly. Candidates: "
                   + (", ".join(cand[:15]) or "none"))
        return None
    for f, role, c in idx[move]:
        rep.append(f"      {f:#06x} {role or '-':6s} {c}")
    roles = [r for _f, r, _c in idx[move]]
    if "" in roles or len(set(roles)) != len(roles):
        rep.append("  REFUSE: unclear attacker/receiver roles in the group")
        return None
    return [f for f, _r, _c in idx[move]]


def resolve_move(proj, move, table, rep):
    """Resolve a move to its animation file set in any of the three games."""
    if move_tables(proj):
        base = move_base(proj, rep)
        if base is None:
            return None
        return resolve_move_nm(proj, move, table, base, rep)
    return resolve_move_comments(proj, move, rep)


def import_moves(dstw, src, src_move, dst_move, table, rep,
                 end_state=None, keep_header=False):
    """Whole-grapple import: resolve both moves, require the same number of
    animations and the same role order, then copy each file + Toki1 entry."""
    s = resolve_move(src, src_move, table, rep)
    if s is None:
        return False
    d = resolve_move(dstw.proj, dst_move, table, rep)
    if d is None:
        return False
    sr = [anim_role(src.file_meta(f).comment) for f in s]
    dr = [anim_role(dstw.proj.file_meta(f).comment) for f in d]
    if len(s) != len(d):
        rep.append(f"  REFUSE: animation count differs ({len(s)} vs {len(d)})")
        return False
    if sr != dr:
        rep.append(f"  REFUSE: roles differ {sr} vs {dr}")
        return False
    return import_anims(dstw, src, s, d, True, rep, end_state, keep_header)



def anim_base(proj):
    """First animation file ID (== VPW's FirstAnimationFileID)."""
    return min(k for k, v in proj.ftdb.items()
               if v.file_type == "AkiAnimation")


def toki1_file(proj):
    """(file ID, decoded bytes) of the game's Toki1 file, or (None, None)."""
    for k, v in proj.ftdb.items():
        if (v.comment or "").strip().lower() == "toki1 values":
            return k, proj.read_file(k)
    return None, None


def set_toki1_pairs(data, base, anim_id, pairs):
    """Rewrite the effect pairs of ONE Toki1 record in the decoded table
    `data` (bytearray, modified in place): bytes 20-35, 8 slots of
    (frame u8, value u8), written in the given order, unused slots (0, 0);
    bytes 0-19 of the record are never touched. Order-independent like
    stock NM (native records ship unsorted pairs, e.g. 0x2E4B). Refuses a
    9th pair, out-of-range bytes, frame 255 (the NEVER marker) and (0, v).
    Returns (old, new) pair lists."""
    EFFECT_BASE, EFFECTS, NEVER = 20, 8, 255
    if len(pairs) > EFFECTS:
        raise ValueError(f"max {EFFECTS} effect pairs, got {len(pairs)}")
    for f, v in pairs:
        if not (0 <= f < NEVER and 0 <= v <= 0xFF) or f == 0:
            raise ValueError(f"bad effect pair ({f}, {v:#x})")
    i = anim_id - base
    off = i * TOKI1_ENTRY + EFFECT_BASE
    if (anim_id < base or off + 2 * EFFECTS > len(data)):
        raise ValueError(f"anim {anim_id:#06x} outside the Toki1 table")
    old = [(data[off + 2 * k], data[off + 2 * k + 1])
           for k in range(EFFECTS)]
    slots = list(pairs) + [(0, 0)] * (EFFECTS - len(pairs))
    for k, (f, v) in enumerate(slots):
        data[off + 2 * k] = f
        data[off + 2 * k + 1] = v
    return old, slots


def anim_frames(proj, fid):
    """Frame count of an animation: from the raw header when stored
    uncompressed, else after decode; None if undecodable (V3 codec)."""
    raw = proj.read_file(fid, raw=True)
    if not (proj.filetable.entry(fid).raw & 1):
        return int.from_bytes(raw[2:4], "big") // 2 if len(raw) >= 4 else None
    try:
        d = proj.read_file(fid)
    except Exception:
        return None
    return (len(d) - 4) // FRAME if len(d) >= 4 else None


def diff_anims(a, b):
    """(changed, new): animation files with identical ID whose stored bytes
    differ, and animation files present in B past A's entry count.
    Rows: (fid, A's file-DB label, framesA, framesB)."""
    changed, new = [], []
    ids = sorted(k for k, v in a.ftdb.items()
                 if v.file_type == "AkiAnimation")
    common = min(a.filetable.count, b.filetable.count)
    for fid in ids:
        if fid >= common:
            continue
        pa = a.read_file(fid, raw=True)
        try:
            pb = b.read_file(fid, raw=True)
        except Exception:
            pb = None
        same_stored = pa == pb
        if not same_stored:
            # storage may differ (LZSS flag / codec): compare decoded
            # content when both sides can decode it
            try:
                same_stored = a.read_file(fid) == b.read_file(fid)
            except Exception:
                pass
        if not same_stored:
            changed.append((fid, a.ftdb[fid].comment, anim_frames(a, fid),
                            anim_frames(b, fid)))
    for fid in range(common, b.filetable.count):
        m = b.file_meta(fid)
        if not m or m.file_type != "AkiAnimation":
            continue
        try:
            pb = b.read_file(fid, raw=True)
        except Exception:
            continue
        if len(pb) >= 4 and (len(pb) - 4) % FRAME == 0 and pb:
            new.append((fid, m.comment, None, (len(pb) - 4) // FRAME))
    return changed, new


def _es_game(proj):
    """File-DB end-state game key for a project, or None."""
    return {"Revenge": "REVENGE", "WM2K": "WM2000", "VPW2": "VPW2"}.get(
        getattr(proj.rom, "game", None))


def apply_end_state(dstw, src, fid, payload, enc, end_state, keep_header,
                    rep):
    """Translate the end-state word (header u16 #0) when importing
    animations from Revenge / WM2000 / VPW2 into No Mercy. Returns
    (payload, ok)."""
    g = _es_game(src)
    if g is None or _es_game(dstw.proj) is not None:
        return payload, True                  # same family: untouched
    code = endstate.header0(payload)
    if end_state:
        key = end_state.get(fid, end_state.get(0))   # 0 = global override
        if key is not None:
            rep.append(f"  end-state {fid:#05x}: {code:04X} -> {key:04X} "
                       f"(--end-state)")
            return endstate.set_header0(payload, key), True
    if keep_header:
        rep.append(f"  end-state {fid:#05x}: {code:04X} kept (--keep-header)")
        return payload, True
    new, status = endstate.translate(g, code)
    if status in ("identity", "mapped"):
        if new != code:
            rep.append(f"  end-state {fid:#05x}: {code:04X} -> {new:04X} "
                       f"({g} table)")
            return endstate.set_header0(payload, new), True
        return payload, True
    # ambiguous / unknown: ask the pose of the animation's final frame
    ref, ff = None, None
    if not enc:                       # raw payload == decoded animation
        ref, ff = _pose_ref(dstw), endpose.final_frame(payload)
    if ref and ff:
        pcode, why, top3 = endpose.decide(ff, ref)
        cand = ", ".join(f"{c:04X}({d:.4f}x{v})" for c, d, v in top3)
        if pcode is not None:
            rep.append(f"  end-state {fid:#05x}: {code:04X} -> "
                       f"{pcode:04X} (pose: {why}; top3 {cand})")
            return endstate.set_header0(payload, pcode), True
        rep.append(f"  REFUSE: end-state {code:04X} of {fid:#05x} is "
                   f"{status} for {g}->NM and the final pose is not clearly "
                   f"one class (top3 {cand}). Pass --end-state {fid:#x}="
                   f"<hex> or --keep-header.")
    else:
        rep.append(f"  REFUSE: end-state {code:04X} of {fid:#05x} is "
                   f"{status} for {g}->NM. Pass --end-state {fid:#x}=<hex> "
                   f"or --keep-header.")
    return payload, False


_POSE_REFS = {}


def _pose_ref(dstw):
    key = id(dstw.proj)
    if key not in _POSE_REFS:
        _POSE_REFS[key] = endpose.build_reference(dstw.proj)
    return _POSE_REFS[key]


def anim_ok(proj, fid, rep):
    """Refuse unless the file DB says AkiAnimation and the frame check
    passes on the decoded bytes."""
    meta = proj.file_meta(fid)
    if not meta or meta.file_type != "AkiAnimation":
        rep.append(f"  REFUSE: source {fid:#05x} is not an AkiAnimation in "
                   f"the file DB ({meta.file_type if meta else 'no entry'})")
        return False
    d = proj.read_file(fid)
    if len(d) < 4 or (len(d) - 4) % FRAME:
        rep.append(f"  REFUSE: {fid:#05x} frame check fails "
                   f"(size {len(d)}, (size-4)%{FRAME:#x} = {(len(d)-4) % FRAME})")
        return False
    return True


def import_anims(dstw, src, src_ids, dst_ids, with_toki1, rep,
                 end_state=None, keep_header=False, blend_k=0,
                 blend_to=None, hold_frames=0, hold_which=None):
    """Copy animation file payloads verbatim (same stored compression state)
    from src into dstw's ROM; optionally the matching Toki1 entries.
    Cross-game sources (Revenge / WM2000 / VPW2) get their end-state word
    translated unless --keep-header or an explicit --end-state is given.

    Phase 14e: blend_k transition frames are appended toward blend_to[i]
    (a destination animation, e.g. the host's pin cover), and hold_frames
    extra copies of the last frame are appended to the animations named in
    hold_which (default: the P2 receivers) for longer selling."""
    from . import animblend
    if len(src_ids) != len(dst_ids) or not src_ids:
        rep.append("  REFUSE: source and target animation lists must be "
                   "equally long and non-empty")
        return False
    for s, d in zip(src_ids, dst_ids):
        if not anim_ok(src, s, rep):
            return False
        if d > dstw.proj.filetable.count:
            rep.append(f"  REFUSE: target {d:#05x} is past the target file "
                       f"table ({dstw.proj.filetable.count} entries)")
            return False
        payload = src.read_file(s, raw=True)
        enc = bool(src.filetable.entry(s).raw & 1)
        if enc:
            rep.append(f"  note: {s:#05x} is stored compressed; its "
                       "end-state header cannot be rewritten")
        else:
            payload, ok = apply_end_state(dstw, src, d, payload, enc,
                                          end_state or {}, keep_header, rep)
            if not ok:
                return False
        if blend_k and blend_to and blend_to[src_ids.index(s)] is not None:
            tgt = dstw.proj.read_file(blend_to[src_ids.index(s)], raw=True)
            before = (len(payload) - 4) // FRAME
            payload = animblend.blend(payload, tgt, blend_k)
            rep.append(f"  blend: {d:#05x} +{blend_k} transition frames "
                       f"toward {blend_to[src_ids.index(s)]:#05x} "
                       f"({before} -> {(len(payload) - 4) // FRAME} frames)")
        idx = src_ids.index(s)
        role = anim_role((src.ftdb.get(s).comment or "").strip()
                         if s in src.ftdb else "")
        last = idx == len(src_ids) - 1
        if hold_frames and (hold_which is not None and s in hold_which
                            or hold_which is None and (
                                role.startswith("P2") or (not role and last))):
            before = (len(payload) - 4) // FRAME
            payload = animblend.hold(payload, hold_frames)
            rep.append(f"  sell-hold: {d:#05x} +{hold_frames} held frames "
                       f"({before} -> {(len(payload) - 4) // FRAME} frames)")
        ok = dstw.write_payload(d, payload, enc)
        dmeta = dstw.proj.file_meta(d)
        rep.append(f"  anim {s:#05x} -> {d:#05x} "
                   f"{'ok' if ok else 'DID NOT FIT'} "
                   f"({len(payload)} B stored, "
                   f"{'LZSS' if enc else 'raw'}, "
                   f"{(len(src.read_file(s)) - 4) // FRAME} frames; "
                   f"target was {dstw.proj.filetable.entry_size(d)} B "
                   f"{'' if not dmeta else dmeta.comment[:38]})")
        if not ok:
            return False
    if with_toki1:
        sf, sdata = toki1_file(src)
        df, ddata = toki1_file(dstw.proj)
        if not sf or not df:
            rep.append("  REFUSE: Toki1 file ('Toki1 values') not found in "
                       "both ROMs")
            return False
        if len(sdata) % TOKI1_ENTRY or len(ddata) % TOKI1_ENTRY:
            rep.append(f"  REFUSE: Toki1 entry size mismatch "
                       f"(src {len(sdata)} B, dst {len(ddata)} B, neither "
                       f"divisible by {TOKI1_ENTRY:#x})")
            return False
        sb, db = anim_base(src), anim_base(dstw.proj)
        out = bytearray(ddata)
        for s, d in zip(src_ids, dst_ids):
            si, di = s - sb, d - db
            if not (0 <= si < len(sdata) // TOKI1_ENTRY):
                rep.append(f"  REFUSE: Toki1 source index {si} out of range")
                return False
            if not (0 <= di < len(out) // TOKI1_ENTRY):
                rep.append(f"  REFUSE: Toki1 target index {di} out of range "
                           f"({len(out)//TOKI1_ENTRY} entries)")
                return False
            out[di * TOKI1_ENTRY:(di + 1) * TOKI1_ENTRY] = \
                sdata[si * TOKI1_ENTRY:(si + 1) * TOKI1_ENTRY]
            rep.append(f"  Toki1 entry {si:#05x} -> {di:#05x} "
                       f"{sdata[si*TOKI1_ENTRY:si*TOKI1_ENTRY+8].hex()} -> "
                       f"{out[di*TOKI1_ENTRY:di*TOKI1_ENTRY+8].hex()}")
        ok = dstw.replace_file(df, bytes(out))
        rep.append(f"  Toki1 file {df:#05x} {'ok' if ok else 'DID NOT FIT'} "
                   f"({len(out)} B)")
        if not ok:
            return False
    return True
