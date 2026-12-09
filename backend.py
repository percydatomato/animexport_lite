"""Export backend: blender detection, settings json, single/pair jobs.
Runs Blender headless via subprocess; no GUI imports here (CLI-safe)."""
import glob
import json
import os
import shutil
import subprocess
import tempfile
import threading

HERE = os.path.dirname(os.path.abspath(__file__))
BSCRIPTS = os.path.join(HERE, "bscripts")
SETTINGS = os.path.join(HERE, "animexport_settings.json")
STANCE = 0x30E7
DEFAULT_BLENDER_WIN = "F:/SteamLibrary/steamapps/common/Blender/blender.exe"


def load_settings():
    try:
        with open(SETTINGS) as f:
            return json.load(f)
    except Exception:
        return {}


def save_settings(s):
    with open(SETTINGS, "w") as f:
        json.dump(s, f, indent=1)


def find_blender():
    """-> existing blender path or None (auto-detect, Windows+Linux)."""
    cands = []
    if os.name == "nt":
        cands.append(DEFAULT_BLENDER_WIN)
        cands += glob.glob("C:/Program Files/Blender Foundation/*/blender.exe")
        for drv in ("C:", "D:", "E:", "F:", "G:"):
            cands += glob.glob(drv + "/*/steamapps/common/Blender/blender.exe")
            cands += glob.glob(drv + "/*/*/steamapps/common/Blender/blender.exe")
        try:
            import winreg
            k = winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, ".blend")
            cls = winreg.QueryValueEx(k, "")[0]
            k2 = winreg.OpenKey(winreg.HKEY_CLASSES_ROOT,
                                str(cls) + "\\shell\\open\\command")
            cmd = winreg.QueryValueEx(k2, "")[0]
            parts = cmd.split('"')
            cands.append(parts[1] if len(parts) > 1 else cmd.strip('"'))
        except Exception:
            pass
        cands.append(shutil.which("blender") or "")
    else:
        cands.append(os.path.expanduser("~/opt/blender-5.3.0-linux-x64/blender"))
        cands.append(shutil.which("blender") or "")
    for c in cands:
        if c and os.path.isfile(c):
            return c
    return None


def blender_path(settings=None):
    s = settings if settings is not None else load_settings()
    p = s.get("blender", "")
    if p and os.path.isfile(p):
        return p
    return find_blender()


class Runner:
    """runs queued job callables sequentially in a background thread.
    callbacks: log(line), progress(done, total), done(failcount)."""

    def __init__(self, log=lambda s: None, progress=lambda d, t: None,
                 done=lambda fails: None):
        self.log, self.progress, self.done_cb = log, progress, done
        self.q = []
        self.cancel = False
        self.th = None

    def add(self, fn, label):
        self.q.append((fn, label))

    def start(self):
        self.th = threading.Thread(target=self._run, daemon=True)
        self.th.start()

    def cancel_all(self):
        self.cancel = True

    def _run(self):
        fails = 0
        total = len(self.q)
        for i, (fn, label) in enumerate(self.q):
            if self.cancel:
                break
            try:
                fn()
                self.log("ok  " + label)
            except Exception as e:
                fails += 1
                self.log("ERR " + label + ": " + str(e))
            self.progress(i + 1, total)
        self.done_cb(fails)


class Exporter:
    def __init__(self, rom_path, blender=None, settings=None, log=None):
        import scan
        self.scan = scan
        self.settings = settings if settings is not None else load_settings()
        self.rom_path = rom_path
        self.p = scan.open_rom(rom_path)
        self.md5 = scan.rom_md5(rom_path)
        self.blender = blender or blender_path(self.settings)
        self.data = scan.scan(self.p, self.md5)
        self.anims = {a["id"]: a for a in self.data["anims"]}
        self._log = log or (lambda s: None)

    def wrestlers(self):
        return [(i, w.name or "?") for i, w in enumerate(self.p.wrestlers)]

    def _blender_run(self, args, label, env_extra=None):
        if not self.blender:
            raise RuntimeError("blender not found - set the path (Browse...)")
        env = dict(os.environ)
        env["OPENBLAS_NUM_THREADS"] = "1"
        if env_extra:
            env.update({k: str(v) for k, v in env_extra.items()})
        cmd = [self.blender, "-b"] + args
        self._log(" ".join(cmd))
        r = subprocess.run(cmd, env=env, timeout=1800,
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                           text=True, errors="replace")
        for l in r.stdout.splitlines():
            if l.startswith(("action ", "saved ", "DUMP ", "CHAINCHECK FAIL")) \
                    or "Error" in l or l.startswith("Traceback"):
                self._log("  " + l)
        if r.returncode != 0:
            tail = [l for l in r.stdout.splitlines() if l.strip()][-6:]
            raise RuntimeError("%s exit %d: %s" % (label, r.returncode,
                                                   " | ".join(tail)))

    def build_blend(self, rec, anims, name, outdir):
        """rig.json + textures -> outdir/name.blend (nmrig pipeline)."""
        import rigexport
        rigexport.export(self.p, rec, outdir, anims)
        self._blender_run(["-P", os.path.join(BSCRIPTS, "nmrig_blender.py"),
                           "--", outdir, name], "build " + name)
        return os.path.join(outdir, name + ".blend")

    def apply_debugskin(self, blend, out):
        self._blender_run([blend, "-P", os.path.join(BSCRIPTS, "debugskin.py"),
                           "--", out], "debugskin")
        return out

    def pair(self, blendA, blendB, out, kind="grapple", yaw=90, tx=0,
             ty=0, dz=-128):
        s = {"grapple": "pairblend.py", "ground": "pairblend_ground.py",
             "free": "pairblend_free.py"}[kind]
        self._blender_run(
            [blendA, "-P", os.path.join(BSCRIPTS, s), "--", blendB, out],
            "pair", {"PAIR_YAW": yaw, "PAIR_TX": tx, "PAIR_TY": ty,
                     "PAIR_DZ": dz})
        return out

    def fname(self, fid, kind):
        a = self.anims.get(fid) or {}
        nm = a.get("name", "")
        safe = "".join(c for c in nm if c.isalnum() or c in " -").strip() \
            .replace(" ", "_")
        base = "NM_%04X" % fid + ("_" + safe if safe else "")
        if kind == "single":
            return base + "_single"
        part = a.get("partner")
        return base + ("_%04X" % part if part else "") + "_pair"

    def role_meta(self, fid, rec):
        """import-side metadata for one anim: id, wrestler rec, frame count, header words,
        Toki1 record (36 B hex)."""
        from akiport import anim as aanim
        raw = self.p.read_file(fid)
        if not hasattr(self, "_toki"):
            self._toki = aanim.toki1_file(self.p) + (aanim.anim_base(self.p),)
        tf, tdata, base = self._toki
        idx = fid - base
        rec36 = tdata[idx * aanim.TOKI1_ENTRY:(idx + 1) * aanim.TOKI1_ENTRY].hex() \
            if tdata is not None and 0 <= idx < len(tdata) // aanim.TOKI1_ENTRY else ""
        return dict(fid=fid, rec=rec, frames=((raw[2] << 8 | raw[3]) >> 1) + 1,
                    header=raw[:2].hex(), toki1=rec36)

    def write_meta(self, blend, roles, mode, placement=None):
        """stamp scene custom property animexport_v2 into the blend (bpy round trip)."""
        meta = dict(version=2,
                    rom=dict(name=os.path.basename(self.rom_path),
                             path=os.path.abspath(self.rom_path), md5=self.md5),
                    mode=mode, roles=roles, placement=placement)
        fd, jf = tempfile.mkstemp(suffix=".json", text=True)
        try:
            with os.fdopen(fd, "w") as f:
                json.dump(meta, f)
            self._blender_run([blend, "-P", os.path.join(BSCRIPTS, "write_meta.py"),
                               "--", jf], "meta " + os.path.basename(blend))
        finally:
            os.remove(jf)

    def job_single(self, out, fid, rec, one_blend_of=None, debug=False,
                   blend_name=None):
        def run():
            tmp = tempfile.mkdtemp(prefix="aex_", dir=out)
            try:
                if one_blend_of:
                    anims = [(f, "0x%04X" % f) for f in one_blend_of]
                    name = blend_name or "NM_mixed"
                else:
                    anims = [(fid, "0x%04X" % fid), (STANCE, "stance")]
                    name = self.fname(fid, "single")
                blend = self.build_blend(rec, anims, name, tmp)
                final = os.path.join(out, name + ".blend")
                shutil.move(blend, final)
                self.write_meta(final, {"A": self.role_meta(fid, rec)}, "single")
                self._log("  -> " + final)
                if debug:
                    self.apply_debugskin(final, os.path.join(
                        out, name + "_debug.blend"))
            finally:
                shutil.rmtree(tmp, ignore_errors=True)
        return run

    def job_pair(self, out, fidA, recA, recB, kind="auto", yaw=90, tx=0,
                 ty=0, dz=-128, debug=False):
        def run():
            k = kind
            if k == "auto":
                k = (self.anims.get(fidA) or {}).get("placement") or "grapple"
                self._log("  placement f%s -> %s" % (format(fidA, "X"), k))
            name = self.fname(fidA, "pair")
            tmp = tempfile.mkdtemp(prefix="aex_", dir=out)
            try:
                a = self.build_blend(recA, [(fidA, "0x%04X" % fidA),
                                            (STANCE, "stance")],
                                     "NM_%04X_A" % fidA, tmp)
                b = self.build_blend(recB, [(fidA + 1, "0x%04X" % (fidA + 1)),
                                            (STANCE, "stance")],
                                     "NM_%04X_B" % (fidA + 1), tmp)
                final = os.path.join(out, name + ".blend")
                self.pair(a, b, final, k, yaw, tx, ty, dz)
                self.write_meta(final, {"A": self.role_meta(fidA, recA),
                                        "B": self.role_meta(fidA + 1, recB)},
                                "pair",
                                dict(kind=k, yaw=yaw, tx=tx, ty=ty, dz=dz))
                self._log("  -> " + final)
                if debug:
                    da = self.apply_debugskin(a, os.path.join(tmp, "a_dbg.blend"))
                    db = self.apply_debugskin(b, os.path.join(tmp, "b_dbg.blend"))
                    self.pair(da, db, os.path.join(out, name + "_debug.blend"),
                              k, yaw, tx, ty, dz)
            finally:
                shutil.rmtree(tmp, ignore_errors=True)
        return run
