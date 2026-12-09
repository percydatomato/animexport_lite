#!/usr/bin/env python3
"""NM animation export tool: GUI (no args) or CLI.

CLI examples:
  python animexport.py --rom "ROM.z64" --anim 0x34C1 --mode single --out D
  python animexport.py --rom "ROM.z64" --anim 0x34C1 --pair 0x34C2 --mode pair --out D
  python animexport.py --rom "ROM.z64" --list --search 0x34C1
  python animexport.py import --help     (write an edited .blend back into a ROM)
"""
import argparse
import hashlib
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)


def cmd_import(a):
    import importer
    def pid(s):
        return None if s is None else int(s, 16)
    roles = [r.strip().upper() for r in (a.roles or "A,B").split(",") if r.strip()]
    id_over, hdr_over = {}, {}
    for r in roles:
        i = pid(getattr(a, "id" + r))
        if i is not None:
            id_over[r] = i
        h = getattr(a, "header" + r)
        if h:
            hdr_over[r] = int(h, 16)
    try:
        r = importer.run_import(
            a.blend, a.rom, a.out, blender=a.blender, log=print, force=a.force,
            roles_wanted=roles, id_over=id_over or None, hdr_over=hdr_over or None,
            toki1_mode=a.toki1, bin_dir=a.bins,
            movecheck=not a.no_movecheck, stock_rom=a.stock,
            impact=tuple(int(v) for v in a.impact.split(",")) if a.impact else None)
    except importer.Refuse as e:
        print("REFUSE: %s" % e)
        return 3
    print("RESULT %s md5 %s %s" % (r["out"], r["md5"], r.get("movecheck", "")))
    return 0


def main():
    if len(sys.argv) > 1 and sys.argv[1] == "import":
        ip = argparse.ArgumentParser(prog="animexport.py import",
                                     description="import an edited .blend back into a ROM")
        ip.add_argument("--blend", required=True)
        ip.add_argument("--rom", required=True, help="target ROM (read-only)")
        ip.add_argument("--out", required=True, help="output ROM (new file)")
        ip.add_argument("--roles", default="A,B", help="A, B or A,B")
        ip.add_argument("--idA", help="target anim id for role A (0x....)")
        ip.add_argument("--idB", help="target anim id for role B (0x....)")
        ip.add_argument("--headerA", help="new header word for A (0x....)")
        ip.add_argument("--headerB", help="new header word for B (0x....)")
        ip.add_argument("--toki1", choices=["keep", "scale", "impact"], default="keep",
                        help="keep = events stay on their frames; scale = whole move evenly; "
                             "impact = events follow where the defender lands (pairs)")
        ip.add_argument("--impact", help="OLD,NEW landing frames for --toki1 impact "
                                         "(overrides the detection)")
        ip.add_argument("--bins", help="also write raw <id>.bin + movex.json here")
        ip.add_argument("--stock", help="ROM with the original move for movecheck")
        ip.add_argument("--blender", help="path to blender executable")
        ip.add_argument("--no-movecheck", action="store_true")
        ip.add_argument("--force", action="store_true", help="overwrite --out")
        ia = ip.parse_args(sys.argv[2:])
        return cmd_import(ia)
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--rom")
    ap.add_argument("--anim", action="append", default=[],
                    help="anim file id (repeatable), e.g. 0x34C1")
    ap.add_argument("--pair", help="partner anim id (mode pair)")
    ap.add_argument("--mode", choices=["single", "pair"], default="pair")
    ap.add_argument("--out", default="out")
    ap.add_argument("--recA", type=int, default=2, help="wrestler record A")
    ap.add_argument("--recB", type=int, help="wrestler record B (default = A)")
    ap.add_argument("--placement", choices=["auto", "grapple", "ground", "free"],
                    default="auto")
    ap.add_argument("--yaw", type=float, default=90)
    ap.add_argument("--tx", type=float, default=0)
    ap.add_argument("--ty", type=float, default=0)
    ap.add_argument("--dz", type=float, default=-128)
    ap.add_argument("--debug", action="store_true", help="also write _debug.blend")
    ap.add_argument("--one-blend", metavar="NAME",
                    help="all selected singles into ONE .blend named NAME")
    ap.add_argument("--list", action="store_true", help="list matching anims and exit")
    ap.add_argument("--search", default="", help="id/name filter for --list")
    ap.add_argument("--filter", choices=["all", "pair", "single"], default="all")
    ap.add_argument("--blender", help="path to blender executable")
    ap.add_argument("--nocache", action="store_true")
    a = ap.parse_args()

    if not a.rom:
        if len(sys.argv) == 1:
            import gui
            gui.main()
            return 0
        ap.error("--rom required for CLI use (or run with no args for the GUI)")

    import scan as scanmod
    if a.nocache and os.path.isdir(os.path.join(HERE, ".cache")):
        import shutil
        shutil.rmtree(os.path.join(HERE, ".cache"))
    from backend import Exporter, Runner
    e = Exporter(a.rom, blender=a.blender, log=print)
    print("ROM %s md5 %s" % (os.path.basename(a.rom), e.md5))
    fids = [int(x, 16) if isinstance(x, str) else x for x in a.anim]

    if a.list:
        q = a.search.lower().strip()
        for an in e.data["anims"]:
            hid = "%x" % an["id"]
            if a.filter == "pair" and not an["partner"]:
                continue
            if a.filter == "single" and an["partner"]:
                continue
            if q and q not in hid and q not in (an["name"] or "").lower():
                continue
            print("0x%04X fr=%-4d end=%-2d turn=%-4d %-28s %s"
                  % (an["id"], an["frames"], an["endtype"], an["turn"],
                     (an["name"] or "")[:28],
                     ("P:" + ("%04X" % an["partner"])) if an["partner"] else ""))
        return 0

    if not fids:
        ap.error("--anim required (or --list)")
    os.makedirs(a.out, exist_ok=True)
    jobs = []
    for fid in fids:
        if fid not in e.anims:
            print("ERR 0x%04X not an animation of this ROM" % fid)
            return 2
        if a.mode == "pair":
            part = int(a.pair, 16) if a.pair else fid + 1
            if part != fid + 1:
                print("ERR partner is always A+1 in NM data (got %04X)" % part)
                return 2
            jobs.append(dict(mode="pair", fid=fid, fidB=part, recA=a.recA,
                             recB=a.recB if a.recB is not None else a.recA,
                             kind=a.placement, yaw=a.yaw, tx=a.tx, ty=a.ty,
                             dz=a.dz, debug=a.debug, out=a.out))
        else:
            jobs.append(dict(mode="single", fid=fid, recA=a.recA, out=a.out,
                             debug=a.debug,
                             one_blend_of=fids if a.one_blend else None))
    if a.one_blend:
        jobs = [dict(mode="single", fid=fids[0], recA=a.recA, out=a.out,
                     debug=a.debug, one_blend_of=fids, blend=a.one_blend)]
    r = Runner(log=print, done=lambda f: print("done, %d failed" % f))
    for j in jobs:
        if j["mode"] == "pair":
            r.add(e.job_pair(j["out"], j["fid"], j["recA"], j["recB"],
                             j["kind"], j["yaw"], j["tx"], j["ty"], j["dz"],
                             j["debug"]),
                  "pair %04X/%04X" % (j["fid"], j["fidB"]))
        else:
            r.add(e.job_single(j["out"], j["fid"], j["recA"],
                               j.get("one_blend_of"), j["debug"],
                               j.get("blend")),
                  "single %04X" % j["fid"])
    r.start()
    r.th.join()
    return 0


if __name__ == "__main__":
    sys.exit(main())
