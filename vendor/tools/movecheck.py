#!/usr/bin/env python3
"""movecheck: one check for a built 2-wrestler (or 1-wrestler) move ROM - every failure found on the Attitude Adjustment.

usage: movecheck.py ROM A_FID [B_FID] [--stock STOCK_ROM] [--keep N] [--json out.json]
  --keep N   : stored frames 0..N are taken over unchanged from stock (reported, not judged)
  --stock    : ROM with the original move (default NM_sat_e) - gives the stock speed reference and frame counts
Checks (FAIL = must fix, WARN = look in Blender / live):
  speed    parent-relative rotation per stored frame per joint (anatomical parents) vs max(stock move's own max x1.3,
           55 legs / 80 others) - arms in a throw are fast; the visible snaps were feet and flips
  feet     foot rotation per stored frame <= 35 (live: feet flips of 45+ deg/frame read as leg snaps); FAIL only if
           > 44 or on 2+ consecutive pairs, else WARN (Jackhammer: single pairs of 37-40 looked fine live)
  inbetw   the game's per-field in-between (alpha .5) vs the true slerp halfway <= 15 deg (else a mid-blend spin)
  flip     raw X/Z step between stored rows <= 341 (120 deg)
  floor    lowest joint pivot not below the mat (stance ankle height - 14; a kneeling knee pivot sits ~5)
  contact  A-B closest joint-segment distance per frame (pair transform), reported (WARN < 4 u while not in a hold)
  ends     header end-pose type (top 6 bits) vs the final pose (1 standing | 20-47 lying); standing end: the last two
           stored rows (the game ends a move on NF-2) == the stance turned by the header turn (<= 3 deg); frame counts
           == stock (the move tables count them)
  twist    twist RELATIVE TO THE STANCE (D = rel_stance^T @ rel, then the swing-twist split of D about the child's
           own segment axis - twistmeasure.py; bend-independent, rest-roll cancelled, pelvis skipped) vs
           joint_limits.json, SPLIT BY ROW STATE: standing rows (torso <= 40 deg off vertical, both ankles
           < 30 u up) against rule-4 limits (thigh 15, knee 10, upper arm 25, forearm 20, wrist 20, raised only
           by what an approved build's STANDING frames need), thrown/airborne/lying rows against the raised limits
  twist-step a joint's twist changing more than its step_limit (30 deg default, joint_limits.json) between
           stored rows (one-frame hand-off)
Stock baseline (default; --no-stock-baseline = old behaviour): twist limit per joint = max(limit, the stock move's
own max twist + 5), twist-step likewise; a flip at the same stored pair + bone as the stock move, and a floor hit where
the stock move is also below the mat (and not > 5 u deeper), are WARNs - only what the edit adds FAILs.
2026-12-02 (live verdicts, verdicts.json): twist / twist-step are WARNs, not FAILs - the checker only FAILs what live
tests proved visible (speed/feet snaps, game in-between spin, flips, floor, end pose/type, and with --blend the clip
check: arm parts inside the torso/head). A pass means "no known glitch", NOT "looks right": the Blender review and the
live test decide. Authoring agents must never tune a move to this checker.
Exit 1 on any FAIL."""
import argparse, json, math, os, sys
import numpy as np
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))  # animexport vendor
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from akiport import animfk, animpose as ap, skelgeom
from akiport.animroot import frames as AF
from akiport.project import Project
import twistmeasure as twm

PAR = {0: None, 1: 0, 2: 1, 3: 2, 4: 3, 5: 6, 6: 0, 7: 5, 8: 10, 9: 8, 10: 11, 11: 2, 12: 13, 13: 0, 14: 12, 15: 18, 16: 15,
       17: 16, 18: 2}
FEET = (7, 14)
TY = np.diag([-1.0, 1.0, -1.0]); TT = np.array([-0.1, 0.0, -75.7])   # proven DVD pair transform x_A = TY x_B + TT
RULE4 = {6: 15.0, 13: 15.0, 5: 10.0, 12: 10.0, 11: 25.0, 18: 25.0, 10: 20.0, 15: 20.0, 8: 20.0, 16: 20.0}
TWSTEP = 30.0
LIMITS_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "joint_limits.json")


def twist_limits():
    """per-joint (limit_standing, limit_other, step_limit) from joint_limits.json - standing rows
    (torso <= 40 deg off vertical, both ankles < 30 u up) are judged against rule-4-derived limits,
    thrown/airborne/lying rows against the raised ones."""
    jl = json.load(open(LIMITS_PATH))["joints"]
    lim = [(None, None, None)] * 19
    for k, nmj in enumerate(skelgeom.NAMES):
        j = jl[nmj]
        lim[k] = (j["limit_standing"], j["limit_other"], j.get("step_limit", TWSTEP))
    return lim


def row_state(J):
    """"standing" = head-pelvis torso <= 40 deg off vertical AND both ankle pivots < 30 u off the floor."""
    up = J[4] - J[0]
    tilt = math.degrees(math.acos(max(-1.0, min(1.0, up[1] / max(np.linalg.norm(up), 1e-9)))))
    return "standing" if tilt < 40.0 and max(J[7][1], J[14][1]) < 30.0 else "other"


def rows_of(p, fid):
    raw = p.read_file(fid)
    return raw, AF(raw)[:((raw[2] << 8 | raw[3]) >> 1) + 1]


def ang(A, B):
    return ap._mat_deg_err(A, B)


def relmats(row):
    M = [np.array(m, float) for m in ap.decode_mats(row)]
    return [M[k] if PAR[k] is None else M[PAR[k]].T @ M[k] for k in range(19)]


def fk(t, row):
    a, root, moves = animfk.decode_frame(row)
    deg = [[x * animfk.DEG for x in tri] for tri in a]
    pl = [None] * 19
    for b in range(19):
        if t["parent"][b] == 0:
            mv = moves.get(b)
            pl[b] = [root[k] + mv[k] / 2.0 for k in range(3)] if mv else [float(v) for v in root]
    E = skelgeom.bone_frames(t, deg, pl)
    return np.array([E[k]["place"] for k in range(1, 20)], float)


def seg_dist(P, Q):
    """closest distance between two joint sets (points + segment midpoints of the anatomical chains)."""
    def pts(J):
        out = list(J)
        for k, p in PAR.items():
            if p is not None:
                out.append(0.5 * (J[k] + J[p]))
        return np.array(out)
    a, b = pts(P), pts(Q)
    return float(np.min(np.linalg.norm(a[:, None, :] - b[None, :, :], axis=2)))


def speeds(rows):
    rel = [relmats(r) for r in rows]
    return [[ang(rel[f][k], rel[f - 1][k]) for k in range(19)] for f in range(1, len(rows))]


def main():
    ap_ = argparse.ArgumentParser()
    ap_.add_argument("rom"); ap_.add_argument("afid"); ap_.add_argument("bfid", nargs="?")
    ap_.add_argument("--stock", default="/srv/wwf/roms/out/NM_sat_e.z64")
    ap_.add_argument("--keep", type=int, default=-1)
    ap_.add_argument("--json")
    ap_.add_argument("--blend", help="the move's .blend: adds the CLIP check (arm parts inside torso/head, skinned"
                     " mesh) - runs Blender + clipcheck.py")
    ap_.add_argument("--action", help="action to clip-check in --blend (default: each rig's active action)")
    ap_.add_argument("--no-stock-baseline", action="store_true",
                     help="judge twist/flip/floor without the stock move's own values (old behaviour)")
    a = ap_.parse_args()
    p, ps = Project(a.rom), Project(a.stock)
    t = skelgeom.load(open(a.rom, "rb").read())
    stance = AF(ps.read_file(0x30E7))[0]
    floor = float(np.min(fk(t, stance)[:, 1]))
    axes = twm.joint_axes(t, [np.array(m, float) for m in ap.decode_mats(stance)], fk(t, stance))
    rel0 = relmats(stance)
    tlim = twist_limits()
    fails, warns, rep = [], [], {}
    wrestlers = [("A", int(a.afid, 16))] + ([("B", int(a.bfid, 16))] if a.bfid else [])
    J = {}
    for nm, fid in wrestlers:
        raw, rows = rows_of(p, fid)
        sraw, srows = rows_of(ps, fid)
        r = rep[nm] = {"frames": len(rows), "stock_frames": len(srows), "header": raw[:2].hex()}
        if len(rows) != len(srows):
            warns.append(f"{nm}: {len(rows)} frames vs stock {len(srows)} (move tables count the stock length)")
        sp, ssp = speeds(rows), speeds(srows)
        feet_hits, inb_hits = {}, {}
        LEGS = (5, 6, 12, 13)
        lim = [max(55.0 if k in LEGS else 80.0, 1.3 * max(s[k] for s in ssp)) for k in range(19)]
        for f, s in enumerate(sp, 1):
            if f <= a.keep:
                continue
            for k in range(19):
                if s[k] > lim[k]:
                    fails.append(f"{nm} speed f{f - 1}->{f} {skelgeom.NAMES[k]} {s[k]:.0f} > {lim[k]:.0f}")
                if k in FEET and s[k] > 35:
                    feet_hits.setdefault(k, []).append((f, s[k]))
        cd = lambda x, y: abs(((x - y + 512) % 1024) - 512)
        base = not a.no_stock_baseline
        sflip = set()
        if base:
            for f in range(1, len(srows)):
                S0, S1 = animfk.decode_frame(srows[f - 1])[0], animfk.decode_frame(srows[f])[0]
                for i in range(19):
                    if max(cd(S0[i][0], S1[i][0]), cd(S0[i][2], S1[i][2])) > 341:
                        sflip.add((f, i))
        for f in range(max(1, a.keep + 1), len(rows)):
            A0, B0 = animfk.decode_frame(rows[f - 1])[0], animfk.decode_frame(rows[f])[0]
            for i in range(19):
                if max(cd(A0[i][0], B0[i][0]), cd(A0[i][2], B0[i][2])) > 341:
                    if (f, i) in sflip:
                        warns.append(f"{nm} flip f{f - 1}->{f} {skelgeom.NAMES[i]} (stock move flips here too)")
                    else:
                        fails.append(f"{nm} flip f{f - 1}->{f} {skelgeom.NAMES[i]}")
                mid = tuple(int(round(A0[i][k] + 0.5 * (((B0[i][k] - A0[i][k] + 512) % 1024) - 512))) % 1024 for k in range(3))
                e = ang(animfk.rotm(mid), ap.slerp_mats([animfk.rotm(A0[i])], [animfk.rotm(B0[i])], 0.5)[0])
                if e > 15:
                    inb_hits.setdefault(i, []).append((f, e))
        # 2026-12-02 live verdicts: a ONE-pair glitch is not visible in game (approved Jackhammer: feet 37-40 and
        # in-betweens 16-40 on single pairs); FAIL only if it lasts >= 2 consecutive pairs on the same bone, or is big
        # (feet > 44: AA redo_d leg snap 45/48 was visible; in-between > 60). Otherwise WARN.
        def _classify(hits, kind, big, unit):
            for b, hs in sorted(hits.items()):
                fs = [h[0] for h in hs]
                run = any(fs[j + 1] == fs[j] + 1 for j in range(len(fs) - 1))
                for f_, v_ in hs:
                    msg = f"{nm} {kind} f{f_ - 1}->{f_} {skelgeom.NAMES[b]} {v_:.0f}{unit}"
                    if run or v_ > big:
                        fails.append(msg + (" (2+ pairs in a row)" if run else f" (> {big})"))
                    else:
                        warns.append(msg + " (single pair - usually unnoticeable, look in Blender)")
        _classify(feet_hits, "feet", 44, " > 35")
        _classify(inb_hits, "inbetween", 60, "")
        Js = [fk(t, row) for row in rows]
        if nm == "B":
            Js = [(TY @ j.T).T + TT for j in Js]
        J[nm] = Js
        low = [float(j[:, 1].min()) for j in Js]
        r["lowest"] = [round(v, 1) for v in low]
        slow = []
        if base:
            SJs = [fk(t, row) for row in srows]
            if nm == "B":
                SJs = [(TY @ j.T).T + TT for j in SJs]
            slow = [float(j[:, 1].min()) for j in SJs]
        for f, v in enumerate(low):
            if f > a.keep and v < floor - 14:
                if f < len(slow) and slow[f] < floor - 14 and v >= slow[f] - 5:
                    warns.append(f"{nm} floor f{f} lowest joint {v:.0f}: below the mat, as the stock move ({slow[f]:.0f})")
                else:
                    fails.append(f"{nm} floor f{f} lowest joint {v:.0f}: below the mat (stance ankle {floor:.0f} - 14)")
        tws = [twm.twists_row_rel(relmats(row), rel0, axes) for row in rows]
        stw, sstep = [0.0] * 19, [0.0] * 19
        if base:
            stws = [twm.twists_row_rel(relmats(row), rel0, axes) for row in srows]
            for k in range(19):
                stw[k] = max(abs(x[k]) for x in stws)
                sstep[k] = max([abs(((stws[i][k] - stws[i - 1][k] + 180.0) % 360.0) - 180.0) for i in range(1, len(stws))] or [0.0])
            r["stock_twist_max"] = {skelgeom.NAMES[k]: round(stw[k], 1) for k in range(19)}
        stts = [row_state(j) for j in Js]
        r["twist"] = [[round(abs(x), 1) for x in t] for t in tws]
        r["twist_state"] = stts
        worst = []
        for k in range(19):
            cand = [(abs(tws[i][k]), i) for i in range(a.keep + 1, len(tws))]
            worst.append(max(cand) if cand else (0.0, -1))
        tw_hits = {}
        for f in range(a.keep + 1, len(tws)):
            for k in range(19):
                if k == 0:
                    continue
                lS, lO, slim = tlim[k]
                lim = lS if stts[f] == "standing" else lO
                if base:   # the stock move itself reaches this - only judge what the edit adds
                    lim = max(lim, stw[k] + 5.0)
                    slim = max(slim, sstep[k] + 5.0)
                v = abs(tws[f][k])
                if v > lim:
                    tw_hits.setdefault(("twist", k), []).append((f, v, lim))
                if f > a.keep + 1:
                    d = abs(((tws[f][k] - tws[f - 1][k] + 180.0) % 360.0) - 180.0)
                    if d > slim:
                        tw_hits.setdefault(("twist-step", k), []).append((f, d, slim))
        r["twist_worst"] = {skelgeom.NAMES[k]: [round(worst[k][0], 1), worst[k][1]] for k in range(19)}
        # 2026-12-02: twist is a WARN (look in Blender), not a FAIL - live verdicts showed it does not predict what
        # looks wrong in game (rigid NM parts; Claude-online YCSM wrist roll 130 looked fine). One line per joint.
        r["twist_hits"] = {}
        for (kind, k), hs in sorted(tw_hits.items(), key=lambda x: (x[0][0], x[0][1])):
            fw, vw, lw = max(hs, key=lambda x: x[1] - x[2])
            r["twist_hits"][f"{kind} {skelgeom.NAMES[k]}"] = [[f_, round(v_, 1)] for f_, v_, _ in hs]
            warns.append(f"{nm} {kind} {skelgeom.NAMES[k]}: {len(hs)} frame(s) over, worst f{fw} {vw:.0f} > {lw:.0f}"
                         " (look at it in Blender)")
        h = (raw[0] << 8) | raw[1]
        etype, turn = h >> 10, (h & 0x3FF) * 360.0 / 1024
        r["end_type"], r["turn_deg"] = etype, round(turn, 1)
        if etype == 1:
            # the game shows the stance turned by MINUS the header turn (499 of 512 stock standing ends, 2026-12-09)
            want = ap.decode_mats(ap.turn_frame(stance, -turn)) if turn else ap.decode_mats(stance)
            for f in (len(rows) - 2, len(rows) - 1):
                e = max(ang(g, w) for g, w in zip(ap.decode_mats(rows[f]), want))
                r[f"end_vs_stance_f{f}"] = round(e, 1)
                if e > 3:
                    fails.append(f"{nm} ends standing (type 1) but stored {f} is {e:.0f} deg off the stance turned {turn:.0f}"
                                 " (the game ends on NF-2 and starts the stance at facing+turn: snap + lerp)")
        elif 20 <= etype <= 47:
            if low[-1] > floor + 30:
                fails.append(f"{nm} header says lying ({etype}) but the last pose is {low[-1] - floor:.0f} u off the floor")
        else:
            warns.append(f"{nm} end type {etype}: not standing (1) or lying (20-47) - the game plays a follow-up (e.g. a get-up)")
    if "B" in J:
        d = [seg_dist(x, y) for x, y in zip(J["A"], J["B"])]
        rep["contact_min"] = [round(v, 1) for v in d]
        close = [f for f, v in enumerate(d) if f > a.keep and v < 4]
        if close:
            warns.append(f"A-B joint segments closer than 4 u at frames {close[:12]} (check overlap in Blender)")
    if a.blend:
        import subprocess, tempfile
        try:
            import clipcheck
        except Exception:
            clipcheck = None
            warns.append("clip check skipped (scipy not installed)")
        if clipcheck:
            here = os.path.dirname(os.path.abspath(__file__))
            tmp = tempfile.mktemp(suffix=".json")
            blender = os.environ.get("BLENDER", os.path.expanduser("~/opt/blender-5.3.0-linux-x64/blender"))
            subprocess.run([blender, "-b", a.blend, "-P", os.path.join(here, "clip_dump_any.py"), "--", tmp]
                           + ([a.action] if a.action else []), check=True, capture_output=True)
            hits = clipcheck.check(json.load(open(tmp)))
            os.remove(tmp)
            rep["clip"] = hits
            worst = {}
            for mesh, f, part, body, dep in hits:
                key = (part, body)
                if key not in worst or dep > worst[key][1]:
                    worst[key] = (f, dep, 0)
                worst[key] = (worst[key][0], worst[key][1], worst[key][2] + 1)
            for (part, body), (f, dep, n) in sorted(worst.items()):
                msg = f"clip {part} inside {body}: {n} frame(s), worst f{f} {dep:.3f} (blender frame; 0.01 = 1 u)"
                (fails if dep > clipcheck.FAIL_D else warns).append(msg)
    rep["fails"], rep["warns"] = fails, warns
    print(f"movecheck {os.path.basename(a.rom)}: {len(fails)} FAIL, {len(warns)} WARN")
    for nm, _ in wrestlers:
        r = rep[nm]
        print(f"  {nm}: frames {r['frames']} (stock {r['stock_frames']}), header {r['header']} = end type {r['end_type']},"
              f" turn {r['turn_deg']}")
        w = r["twist_worst"]
        for i in range(0, 19, 5):
            print("      twist worst " + "  ".join(f"{skelgeom.NAMES[k][:11]} {w[skelgeom.NAMES[k]][0]:.0f}@f{w[skelgeom.NAMES[k]][1]}"
                                                   for k in range(i, min(i + 5, 19))))
    for x in fails[:40]:
        print("  FAIL", x)
    for x in warns:
        print("  WARN", x)
    if a.json:
        rep["fails"], rep["warns"] = fails, warns
        json.dump(rep, open(a.json, "w"), indent=1)
    sys.exit(1 if fails else 0)


if __name__ == "__main__":
    main()
