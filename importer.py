"""Import side: an edited .blend (exported by this tool) -> rows -> NM ROM (+ optional raw
anim .bin files). Pipeline: bscripts/import_dump.py (Blender) -> b2r (vendored blend2rom
logic) -> vendored RomWriter -> movecheck. Write route: RomWriter mode "emulator": same or
shorter payload -> written IN PLACE (tail zeroed; stale rows past dur are never read - the
approved NM_sat_AA_final ends its 45-row A file with zero padding); longer -> SPLICE at
finish() (everything after shifts, entries + file table follow, CRC recomputed) - the route
the approved AA build (redo_fix.py, mode emulator) used.

Pair placement: the game places B by the move's pair transform; only bone motion is stored, so
armature OBJECT moves are not captured by the dump. If an object moved vs the metadata stamp:
pure translation -> baked into that rig's per-frame root (place and root both shift, Move
fields unchanged; proven by test_import_object_move); rotation or scale change -> refuse."""
import hashlib
import json
import os
import subprocess
import sys
import tempfile

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
VENDOR = os.path.join(HERE, "vendor")
TOOLS = os.path.join(VENDOR, "tools")
BSCRIPTS = os.path.join(HERE, "bscripts")
for _p in (VENDOR, TOOLS):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from akiport.project import Project                       # noqa: E402
from akiport.writer import RomWriter                      # noqa: E402
from akiport import anim as aanim, crc as acrc, skelgeom  # noqa: E402
from akiport import animfk as fk                          # noqa: E402
from akiport.animroot import frames as AF                 # noqa: E402

import b2r                                                # noqa: E402
from backend import blender_path                          # noqa: E402

MAX_FRAMES = 125
MATRIX_TOL = 1e-4


class Refuse(Exception):
    pass


def _blender_dump(blend, blender, log):
    if not blender:
        raise Refuse("blender not found - set the path first")
    out = tempfile.mktemp(suffix=".json")
    env = dict(os.environ)
    env["OPENBLAS_NUM_THREADS"] = "1"
    cmd = [blender, "-b", blend, "-P", os.path.join(BSCRIPTS, "import_dump.py"), "--", out]
    log(" ".join(cmd))
    r = subprocess.run(cmd, env=env, timeout=1800, stdout=subprocess.PIPE,
                       stderr=subprocess.STDOUT, text=True, errors="replace")
    for l in r.stdout.splitlines():
        if l.startswith(("DUMP ", "Error")) or l.startswith("Traceback"):
            log("  " + l)
    if r.returncode != 0 or not os.path.isfile(out):
        tail = [l for l in r.stdout.splitlines() if l.strip()][-6:]
        raise Refuse("blender dump exit %d: %s" % (r.returncode, " | ".join(tail)))
    d = json.load(open(out))
    os.remove(out)
    return d


def _fid_from_action(name):
    """'0x3E3D' / 'B_0x3E3E' -> int, else None."""
    import re
    if not name:
        return None
    m = re.search(r"0x([0-9A-Fa-f]{3,4})\b", name)
    return int(m.group(1), 16) if m else None


def resolve_roles(dump, meta=None):
    """-> list of dicts {role, rig, action, nf, fid (source id or None), hdr (bytes|None),
    toki1 (hex|None), rec}. metadata first; fallback: rig name B_* = role B, hex in the
    action name = anim id."""
    rigs = dump["rigs"]
    meta = meta if meta is not None else dump.get("meta")
    roles = []
    if meta:
        for role in ("A", "B"):
            m = meta.get("roles", {}).get(role)
            if not m:
                continue
            rig = m.get("armature")
            if rig not in rigs:
                if meta.get("mode") != "pair" and len(rigs) == 1:
                    rig = next(iter(rigs))
                else:
                    raise Refuse("metadata rig %r not in the blend" % rig)
            roles.append(dict(role=role, rig=rig, action=rigs[rig]["action"],
                              nf=rigs[rig]["nf"], fid=m.get("fid"),
                              hdr=bytes.fromhex(m["header"]) if m.get("header") else None,
                              toki1=m.get("toki1"), rec=m.get("rec"),
                              src_nf=m.get("frames"), placement=meta.get("placement"),
                              mode=meta.get("mode")))
    else:
        for rig in sorted(rigs):
            role = "B" if rig.startswith("B_") else "A"
            roles.append(dict(role=role, rig=rig, action=rigs[rig]["action"],
                              nf=rigs[rig]["nf"], fid=_fid_from_action(rigs[rig]["action"]),
                              hdr=None, toki1=None, rec=None, src_nf=None,
                              placement=None, mode=None))
    return roles


def obj_delta(cur_matrix, old_matrix):
    """(delta_game, None) for a translation-only change (game units:
    b = 0.01 * Rz180 * AX * g  =>  g = (-bx, bz, by) * 100); (None, reason) otherwise."""
    Cm = np.array(cur_matrix).reshape(4, 4)
    Om = np.array(old_matrix).reshape(4, 4)
    if np.abs(Cm[:3, :3] - Om[:3, :3]).max() > MATRIX_TOL:
        return None, "the armature object was ROTATED or SCALED (the pair transform / game facing own this)"
    d = Cm[:3, 3] - Om[:3, 3]
    if np.abs(d).max() <= MATRIX_TOL:
        return (0.0, 0.0, 0.0), None
    return (-d[0] * 100.0, d[2] * 100.0, d[1] * 100.0), None


# Toki1 record (36 B, layout = AKI Anvil aki/toki1.js): these bytes are times in HALF frames
# (0 = none, 255 = never): damage begin/end 3/4, mist 6, reversal begin 7, first vulnerable 8,
# reversal 9, breakaway 10, motion effect 11, camera effect 13, replay 15, table break 16,
# ground-hold interrupt 17, and the frame byte of the 8 (frame, value) effect pairs 20..34.
TOKI_TIME_FIELDS = [3, 4, 6, 7, 8, 9, 10, 11, 13, 15, 16, 17] + list(range(20, 36, 2))


def _warp_rec(rec, warp):
    """apply warp(half_frame) -> half_frame to every timed byte of a Toki1 record."""
    out = bytearray(rec)
    for o in TOKI_TIME_FIELDS:
        v = rec[o]
        if v in (0, 255):
            continue
        out[o] = max(1, min(254, int(round(warp(v)))))
    return bytes(out)


def _scale_pairs(rec, ratio):
    """scale every timed byte of a Toki1 record by ratio (whole move evenly faster/slower)."""
    return _warp_rec(rec, lambda v: v * ratio)


def _pelvis_heights(rows):
    return [fk.fk_positions(*fk.decode_frame(r))[0][1] for r in rows]


def _impact(h):
    """frame the defender lands: first frame after his highest point (before his lowest)
    that is within 20 % of the drop from the floor (same rule as aew2nm 6c)."""
    lo = min(range(len(h)), key=lambda i: h[i])
    hi = max(range(lo + 1), key=lambda i: h[i])
    floor = h[lo] + 0.2 * (h[hi] - h[lo])
    for i in range(hi, len(h)):
        if h[i] <= floor:
            return i
    return lo


def _impact_warp(nf_old, nf_new, io, inew):
    """piecewise-linear half-frame map: 0->0, old impact->new impact, old end->new end."""
    pts = [(0.0, 0.0), (2 * io + 1.0, 2 * inew + 1.0),
           (2 * (nf_old - 1) + 1.0, 2 * (nf_new - 1) + 1.0)]

    def warp(v):
        for (x0, y0), (x1, y1) in zip(pts, pts[1:]):
            if v <= x1 or (x1, y1) == pts[-1]:
                return y0 + (v - x0) * (y1 - y0) / ((x1 - x0) or 1.0)
        return v
    return warp


def run_import(blend, rom, out, blender=None, log=print, force=False,
               roles_wanted=None, id_over=None, hdr_over=None, toki1_mode="keep",
               bin_dir=None, movecheck=True, stock_rom=None, settings=None, impact=None):
    """full import; raises Refuse before writing on any refusal rule.
    id_over: {"A": 0x34C1, ...} target anim ids; hdr_over: {"A": int} new header word 0.
    toki1_mode: keep | scale | impact (pairs: events follow the defender's landing; a single
    falls back to scale). impact = (old_frame, new_frame) overrides the landing detection.
    Returns dict(out, md5, roles, crc_ok, movecheck)."""
    log("import " + os.path.basename(blend))
    dump = _blender_dump(blend, blender or blender_path(settings), log)
    plans = resolve_roles(dump)
    if roles_wanted:
        plans = [p for p in plans if p["role"] in roles_wanted]
    if not plans:
        raise Refuse("no rig with an action found in the blend")
    p = Project(rom)
    t = skelgeom.load(open(rom, "rb").read())
    OFFS, TRANS = b2r.rom_conv(p, t)
    log("rotm vs world R: " + ("transposed" if TRANS else "same"))
    w = RomWriter(rom, mode="emulator")
    base = aanim.anim_base(w.proj)
    tf, tdata = aanim.toki1_file(w.proj)
    toki = bytearray(tdata) if tf else None
    info = []
    payloads = {}
    impact_ctx = {}          # role -> (rec offset, source record, old rows, new rows)
    for pl in plans:
        fid = (id_over or {}).get(pl["role"], pl["fid"])
        if fid is None:
            raise Refuse("role %s: no anim id (no metadata and the action name has none) "
                         "- fill the ids in" % pl["role"])
        fid = int(fid)
        if pl["nf"] > MAX_FRAMES:
            raise Refuse("role %s: %d frames > the %d-frame animation limit"
                         % (pl["role"], pl["nf"], MAX_FRAMES))
        raw = w.read_file(fid)
        ho = (hdr_over or {}).get(pl["role"])
        if isinstance(ho, str):
            ho = bytes.fromhex(ho)
        if isinstance(ho, int):
            ho = ho.to_bytes(2, "big")
        hdr = ho or pl["hdr"] or raw[:2]
        template = b2r.stock_rows(raw)
        if not template:
            raise Refuse("target 0x%04X has no stock rows to take the channel layout from" % fid)
        rows = b2r.continuity(b2r.to_rows(dump["rigs"][pl["rig"]]["frames"], template,
                                          t, OFFS, TRANS))
        # byte-exact round trip: if every frame's pose (matrices + root + moves) decodes
        # exactly to the target's current rows, keep those rows' own encodings (the DP may
        # pick equivalent-but-different raw triplets; an untouched export must not).
        if len(rows) == len(template) and all(
                e[0] < 1e-3 and e[1] == 0 and e[2] == 0
                for e in (b2r.pose_err(a, b) for a, b in zip(rows, template))):
            rows = list(template)
        nf = len(rows)
        if nf > MAX_FRAMES:
            raise Refuse("role %s: %d rows > the %d-frame limit" % (pl["role"], nf, MAX_FRAMES))
        bake = (0.0, 0.0, 0.0)
        meta = dump.get("meta")
        mrig = (meta or {}).get("rigs", {}).get(pl["rig"])
        if mrig:
            ok, why = obj_delta(dump["rigs"][pl["rig"]]["matrix"], mrig["matrix"])
            if ok is None:
                raise Refuse("role %s: %s - move BONEs (or the pose), not the armature object"
                             % (pl["role"], why))
            if any(abs(v) > 0.29 for v in ok):
                bake = ok
                log("role %s: armature OBJECT moved (%+d,%+d,%+d game units) - baked "
                    "into the pelvis root" % (pl["role"],
                                              *[int(round(v)) for v in ok]))
                rows = b2r.bake_root(rows, ok)
        elif meta:
            log("role %s: no export-time object stamp for %s - placement not verified"
                % (pl["role"], pl["rig"]))
        else:
            log("role %s: no metadata - object placement not verified" % pl["role"])
        # duration word u16#1: keep the source's own value while the frame count is
        # unchanged (stock NM is not always 2*(NF-1)+1, e.g. 0x2DDD dur=32); on a length
        # change use 2*(NF-1)+1 (blend2rom/movecheck convention).
        src_nf2 = pl.get("src_nf") or len(template)
        dur = (2 * (nf - 1) + 1).to_bytes(2, "big") if nf != src_nf2 else raw[2:4]
        payload = bytes(hdr) + dur + b"".join(rows)
        grew = len(payload) > w.extent(fid)
        if not w.replace_file(fid, payload):
            raise Refuse("0x%04X: the new file (%d B) did not fit the ROM" % (fid, len(payload)))
        tk_note = "kept"
        if toki is not None:
            idx = fid - base
            if 0 <= idx < len(toki) // aanim.TOKI1_ENTRY:
                off = idx * aanim.TOKI1_ENTRY
                srcrec = bytes.fromhex(pl["toki1"]) if pl.get("toki1") \
                    else bytes(toki[off:off + 36])
                newrec = srcrec
                if toki1_mode == "impact":
                    # old length = the target's stock row count (same measure as the new
                    # rows; the duration word is not always 2*(NF-1)+1 in stock NM)
                    impact_ctx[pl["role"]] = (off, srcrec, list(template), rows)
                    tk_note = "retime to impact (below)"
                if toki1_mode == "scale" and pl.get("src_nf") and pl["src_nf"] != nf \
                        and pl["src_nf"] > 1:
                    ratio = (2.0 * (nf - 1) + 1) / (2.0 * (pl["src_nf"] - 1) + 1)
                    newrec = _scale_pairs(srcrec, ratio)
                    tk_note = "scaled x%.3f %s -> %s" % (ratio, srcrec[20:36].hex(),
                                                         newrec[20:36].hex())
                if newrec != bytes(toki[off:off + 36]):
                    toki[off:off + 36] = newrec
            else:
                tk_note = "REFUSED (id outside the Toki1 table)"
        else:
            tk_note = "no Toki1 file"
        payloads[fid] = payload
        info.append(dict(role=pl["role"], fid=fid, rig=pl["rig"], action=pl["action"],
                         nf=nf, hdr=bytes(hdr).hex(), toki1=tk_note,
                         baked=[int(round(v)) for v in bake], grew=grew))
        log("role %s: %s %s -> 0x%04X %d rows hdr %s (%s), toki1 %s"
            % (pl["role"], pl["rig"], pl["action"], fid, nf, bytes(hdr).hex(),
               "spliced (grew)" if grew else "in place", tk_note))
    if impact_ctx:
        _retime_to_impact(impact_ctx, toki, impact, log)
    if toki is not None and bytes(toki) != bytes(tdata):
        if not w.replace_file(tf, bytes(toki)):
            raise Refuse("the rewritten Toki1 file did not fit 0x%04X" % tf)
        log("Toki1 0x%04X rewritten" % tf)
    if os.path.exists(out) and not force:
        raise Refuse("output %s exists (pass --force / confirm to overwrite)" % out)
    w.finish(out)
    data = open(out, "rb").read()
    md5 = hashlib.md5(data).hexdigest()
    cic = acrc.detect_cic(data)
    c1, c2 = acrc.checksums(data, cic)
    ok_crc = int.from_bytes(data[0x10:0x14], "big") == c1 and \
        int.from_bytes(data[0x14:0x18], "big") == c2
    log("ROM %s md5 %s (header CRC %s)" % (out, md5, "OK" if ok_crc else "MISMATCH"))
    res = dict(out=out, md5=md5, roles=info, crc_ok=ok_crc, cic=hex(cic))
    if bin_dir:
        os.makedirs(bin_dir, exist_ok=True)
        recs = []
        names = []
        for fid in sorted(payloads):
            fn = "%04X.bin" % fid
            open(os.path.join(bin_dir, fn), "wb").write(payloads[fid])
            names.append(fn)
            idx = fid - base
            recs.append(toki[idx * 36:(idx + 1) * 36].hex() if toki is not None
                        and 0 <= idx < len(toki) // 36 else "")
        mx = os.path.join(bin_dir, "movex.json")
        mv = {}
        if os.path.isfile(mx):
            try:
                mv = json.load(open(mx)).get("moves", {})
            except Exception:
                mv = {}
        mv["import_%04X" % min(payloads)] = {"anims": names, "records": recs}
        json.dump({"moves": mv}, open(mx, "w"), indent=1)
        log("raw anim files -> %s (%s) + movex.json records" % (bin_dir, " ".join(names)))
        res["bin_dir"] = bin_dir
    if movecheck:
        res["movecheck"] = run_movecheck(out, [i["fid"] for i in info], blend,
                                         stock_rom or rom, blender, log)
    return res


def _retime_to_impact(ctx, toki, impact, log):
    """toki1 mode "impact": find where the defender (role B) lands in the target's old rows
    and in the new rows, then move every timed Toki1 byte of A and B with the map
    0->0, old landing->new landing, old end->new end. No B (a single) -> plain scale."""
    if "B" not in ctx:
        for role, (off, src, old, new) in ctx.items():
            ratio = (2.0 * (len(new) - 1) + 1) / (2.0 * (len(old) - 1) + 1)
            toki[off:off + 36] = _scale_pairs(src, ratio)
            log("role %s: no defender to find an impact in - Toki1 scaled x%.3f instead"
                % (role, ratio))
        return
    _o, _s, oldB, newB = ctx["B"]
    if impact:
        io, inew = impact
        log("impact: old frame %d, new frame %d (given)" % (io, inew))
    else:
        io, inew = _impact(_pelvis_heights(oldB)), _impact(_pelvis_heights(newB))
        log("impact (defender lands): old frame %d of %d, new frame %d of %d"
            % (io, len(oldB), inew, len(newB)))
    for role, (off, src, old, new) in sorted(ctx.items()):
        rec = _warp_rec(src, _impact_warp(len(old), len(new), io, inew))
        moved = ["byte %d %d->%d" % (o, (src[o] - 1) // 2, (rec[o] - 1) // 2)
                 for o in TOKI_TIME_FIELDS if rec[o] != src[o]]
        toki[off:off + 36] = rec
        log("role %s Toki1 retimed: %s" % (role, ", ".join(moved) or "no timed events moved"))


def analyze(blend, blender=None, settings=None, log=lambda s: None):
    """what the Import tab shows before importing: metadata or fallback roles."""
    dump = _blender_dump(blend, blender or blender_path(settings), log)
    meta = dump.get("meta")
    plans = resolve_roles(dump)
    default_rom = None
    if meta and meta.get("rom", {}).get("path"):
        import scan as scanmod
        rpath = meta["rom"]["path"]
        if os.path.isfile(rpath) and scanmod.rom_md5(rpath) == meta["rom"].get("md5"):
            default_rom = rpath
    return dict(meta=meta, plans=plans, default_rom=default_rom,
                mode=meta.get("mode") if meta else None,
                placement=meta.get("placement") if meta else None,
                rom=meta.get("rom") if meta else None)


def run_movecheck(rom, fids, blend, stock_rom, blender, log):
    """movecheck on the written ROM (vendored). -> 'PASS'/'FAIL'; logs the FAIL/WARN lines."""
    cmd = [sys.executable, os.path.join(TOOLS, "movecheck.py"), rom] + \
          ["0x%04X" % f for f in fids] + ["--stock", stock_rom]
    if blend and os.path.isfile(blend):
        cmd += ["--blend", blend]
    env = dict(os.environ)
    env["OPENBLAS_NUM_THREADS"] = "1"
    if blender:
        env["BLENDER"] = blender
    log("movecheck: " + " ".join(cmd))
    try:
        r = subprocess.run(cmd, env=env, timeout=1800, stdout=subprocess.PIPE,
                           stderr=subprocess.STDOUT, text=True, errors="replace")
    except Exception as e:
        log("movecheck could not run: %s" % e)
        return "ERROR"
    for l in r.stdout.splitlines():
        s = l.strip()
        if s.startswith(("FAIL ", "WARN ", "movecheck ")) or "FAIL," in s:
            log(l)
    return "PASS" if r.returncode == 0 else "FAIL"
