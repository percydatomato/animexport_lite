#!/usr/bin/env python3
"""tkinter GUI for the NM animation exporter (one window)."""
import os
import queue
import subprocess
import sys
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import backend


class App:
    def __init__(self, root):
        self.root = root
        top = root.winfo_toplevel()
        top.title("NM animation export / import")
        self.settings = backend.load_settings()
        self.exp = None
        self.q = queue.Queue()
        self.runner = None
        self._busy = False

        g = ttk.Frame(root, padding=6)
        g.pack(fill="both", expand=True)
        g.columnconfigure(0, weight=1)
        g.rowconfigure(3, weight=1)

        # ROM row
        r = ttk.Frame(g)
        r.grid(row=0, column=0, sticky="ew")
        ttk.Label(r, text="ROM:").pack(side="left")
        self.rom_e = ttk.Entry(r, width=60)
        self.rom_e.pack(side="left", fill="x", expand=True)
        ttk.Button(r, text="Browse...", command=self.browse_rom).pack(side="left")
        self.rom_lbl = ttk.Label(r, text="no ROM", foreground="gray")
        self.rom_lbl.pack(side="left", padx=8)

        # Blender row
        b = ttk.Frame(g)
        b.grid(row=1, column=0, sticky="ew", pady=2)
        ttk.Label(b, text="Blender:").pack(side="left")
        self.bl_e = ttk.Entry(b, width=60)
        self.bl_e.insert(0, self.settings.get("blender") or
                         (backend.find_blender() or ""))
        self.bl_e.pack(side="left", fill="x", expand=True)
        ttk.Button(b, text="Browse...", command=self.browse_blender).pack(side="left")

        # list header: search + filter
        s = ttk.Frame(g)
        s.grid(row=2, column=0, sticky="ew", pady=2)
        ttk.Label(s, text="search (id/name):").pack(side="left")
        self.search_e = ttk.Entry(s, width=20)
        self.search_e.pack(side="left")
        self.search_e.bind("<Return>", lambda e: self.refresh())
        ttk.Button(s, text="Go", command=self.refresh).pack(side="left", padx=4)
        self.filter_c = ttk.Combobox(s, values=["all", "has partner (pair)",
                                                "single"], width=18, state="readonly")
        self.filter_c.set("all")
        self.filter_c.pack(side="left", padx=4)
        self.filter_c.bind("<<ComboboxSelected>>", lambda e: self.refresh())
        self.count_lbl = ttk.Label(s, text="")
        self.count_lbl.pack(side="left", padx=8)

        # treeview
        cols = ("id", "frames", "end", "turn", "name", "category", "partner")
        tw = ttk.Frame(g)
        tw.grid(row=3, column=0, sticky="nsew")
        tw.columnconfigure(0, weight=1)
        tw.rowconfigure(0, weight=1)
        self.tree = ttk.Treeview(tw, columns=cols, selectmode="extended")
        hd = {"id": ("id", 70), "frames": ("frames", 55), "end": ("end", 40),
              "turn": ("turn", 45), "name": ("name", 230),
              "category": ("category", 210), "partner": ("partner", 70)}
        self.tree.heading("#0", text="sel", anchor="w")
        self.tree.column("#0", width=36, anchor="center")
        self.tree.insert("", "end", iid="_all", text="[ ]")
        for c in cols:
            t, w = hd[c]
            self.tree.heading(c, text=t)
            self.tree.column(c, width=w, anchor="w")
        sb = ttk.Scrollbar(tw, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=sb.set)
        self.tree.pack(side="left", fill="both", expand=True)
        sb.pack(side="left", fill="y")
        self.tree.bind("<ButtonRelease-1>", self.on_click)
        self.sel = set()

        # bottom controls
        bt = ttk.LabelFrame(g, text="export", padding=4)
        bt.grid(row=4, column=0, sticky="ew", pady=4)
        row = ttk.Frame(bt)
        row.pack(fill="x")
        ttk.Label(row, text="wrestler A:").pack(side="left")
        self.recA_c = ttk.Combobox(row, width=22, state="disabled")
        self.recA_c.pack(side="left", padx=2)
        ttk.Label(row, text="B:").pack(side="left")
        self.recB_c = ttk.Combobox(row, width=22, state="disabled")
        self.recB_c.pack(side="left", padx=2)
        self.mode_c = ttk.Combobox(row, values=["Single", "Pair"], width=7,
                                   state="readonly")
        self.mode_c.set("Single")
        self.mode_c.pack(side="left", padx=6)
        self.kind_c = ttk.Combobox(row, values=["auto", "Grapple", "Ground",
                                                "Free(yaw,x,y)"], width=13,
                                   state="readonly")
        self.kind_c.set("auto")
        self.kind_c.pack(side="left", padx=2)
        for lbl, wdt, dflt in (("yaw", 5, "90"), ("x", 5, "0"), ("y", 5, "0")):
            ttk.Label(row, text=lbl + ":").pack(side="left")
            en = ttk.Entry(row, width=wdt)
            en.insert(0, dflt)
            en.pack(side="left", padx=1)
            setattr(self, "free_" + lbl, en)
        self.debug_v = tk.BooleanVar()
        ttk.Checkbutton(row, text="also _debug.blend", variable=self.debug_v) \
            .pack(side="left", padx=6)
        self.one_v = tk.BooleanVar()
        ttk.Checkbutton(row, text="all singles in ONE .blend", variable=self.one_v) \
            .pack(side="left")

        row2 = ttk.Frame(bt)
        row2.pack(fill="x", pady=2)
        ttk.Label(row2, text="output:").pack(side="left")
        self.out_e = ttk.Entry(row2, width=60)
        self.out_e.insert(0, self.settings.get("out", ""))
        self.out_e.pack(side="left", fill="x", expand=True)
        ttk.Button(row2, text="Browse...", command=self.browse_out).pack(side="left")

        row3 = ttk.Frame(bt)
        row3.pack(fill="x", pady=2)
        self.export_b = ttk.Button(row3, text="EXPORT", command=self.export)
        self.export_b.pack(side="left")
        self.cancel_b = ttk.Button(row3, text="Cancel", command=self.cancel,
                                   state="disabled")
        self.cancel_b.pack(side="left", padx=4)
        self.open_b = ttk.Button(row3, text="Open folder", command=self.open_out,
                                 state="disabled")
        self.open_b.pack(side="left", padx=4)
        self.prog = ttk.Progressbar(row3, length=200, mode="determinate")
        self.prog.pack(side="left", padx=8)

        self.log_t = tk.Text(g, height=8, width=100, state="disabled")
        self.log_t.grid(row=5, column=0, sticky="ew")

        root.after(120, self.poll)

    # ------------------------------------------------ helpers
    def log(self, s):
        self.q.put(("log", s))

    def poll(self):
        try:
            while True:
                k, v = self.q.get_nowait()
                if k == "log":
                    self.log_t.configure(state="normal")
                    self.log_t.insert("end", v + "\n")
                    self.log_t.see("end")
                    self.log_t.configure(state="disabled")
                elif k == "progress":
                    d, t = v
                    self.prog["value"] = 100.0 * d / max(t, 1)
                elif k == "done":
                    self._busy = False
                    self.export_b.configure(state="normal")
                    self.cancel_b.configure(state="disabled")
                    self.open_b.configure(state="normal")
                    self.log("done: %d error(s)" % v)
                elif k == "loaded":
                    self._loaded(v)
        except queue.Empty:
            pass
        self.root.after(120, self.poll)

    def _loaded(self, exp):
        self.exp = exp
        n = len(exp.data["anims"])
        wp = sum(1 for a in exp.data["anims"] if a["partner"])
        wn = sum(1 for a in exp.data["anims"] if a["name"])
        self.rom_lbl.configure(text="%s  md5 %s  %d anims (%d paired, %d named)"
                               % (os.path.basename(exp.rom_path), exp.md5,
                                  n, wp, wn), foreground="black")
        wres = ["%d  %s" % (i, nm) for i, nm in exp.wrestlers() if nm != "?"]
        vals = wres or ["2"]
        for c, dflt in ((self.recA_c, "2"), (self.recB_c, "2")):
            c.configure(values=vals, state="readonly")
            c.set(next((v for v in vals if v.startswith(dflt + " ")), vals[0]))
        self.refresh()

    # ------------------------------------------------ actions
    def browse_rom(self):
        f = filedialog.askopenfilename(
            title="ROM", filetypes=[("N64 ROM", "*.z64 *.n64 *.v64 *.rom"),
                                    ("all", "*.*")])
        if not f:
            return
        self.rom_e.delete(0, "end")
        self.rom_e.insert(0, f)
        self.load_rom(f)

    def load_rom(self, f):
        def work():
            try:
                exp = backend.Exporter(f, blender=self.bl_e.get() or None,
                                       log=self.log)
                self.q.put(("loaded", exp))
            except Exception as e:
                self.q.put(("log", "ROM error: %s" % e))
                self.root.after(0, lambda: messagebox.showerror(
                    "ROM", "Cannot use this ROM:\n%s" % e))
        self.log("scanning " + f + " ...")
        threading.Thread(target=work, daemon=True).start()

    def browse_blender(self):
        f = filedialog.askopenfilename(
            title="blender executable",
            filetypes=[("blender", "blender.exe blender"), ("all", "*.*")])
        if f:
            self.bl_e.delete(0, "end")
            self.bl_e.insert(0, f)
            self._save_settings()

    def browse_out(self):
        d = filedialog.askdirectory(title="output folder")
        if d:
            self.out_e.delete(0, "end")
            self.out_e.insert(0, d)
            self._save_settings()

    def _save_settings(self):
        s = backend.load_settings()
        s["blender"] = self.bl_e.get()
        s["out"] = self.out_e.get()
        backend.save_settings(s)

    def on_click(self, ev):
        iid = self.tree.identify_row(ev.y)
        if iid == "_all":
            if "_all" in self.tree.item("_all", "text"):
                self.sel.clear()
                self.tree.item("_all", text="[x]")
                for c in self.tree.get_children("")[1:]:
                    self.tree.item(c, text="[x]")
            else:
                self.sel.clear()
                self.tree.item("_all", text="[ ]")
                for c in self.tree.get_children("")[1:]:
                    self.tree.item(c, text="[ ]")
            return
        if iid and iid != "":
            if iid in self.sel:
                self.sel.discard(iid)
                self.tree.item(iid, text="[ ]")
            else:
                self.sel.add(iid)
                self.tree.item(iid, text="[x]")

    def refresh(self):
        t = self.tree
        keep = {c for c in t.get_children("")}
        for c in list(keep):
            if c != "_all":
                t.delete(c)
        self.sel.clear()
        t.item("_all", text="[ ]")
        if not self.exp:
            return
        q = self.search_e.get().lower().strip()
        f = self.filter_c.get()
        n = 0
        for a in self.exp.data["anims"]:
            hid = "%04x" % a["id"]
            if f.startswith("has") and not a["partner"]:
                continue
            if f == "single" and a["partner"]:
                continue
            if q and q not in hid and q not in (a["name"] or "").lower() \
                    and q not in (a["category"] or "").lower():
                continue
            t.insert("", "end", iid=hid, text="[ ]",
                     values=("0x" + hid.upper(), a["frames"], a["endtype"],
                             a["turn"], a["name"], a["category"],
                             ("%04X" % a["partner"]) if a["partner"] else ""))
            n += 1
        self.count_lbl.configure(text="%d shown" % n)

    def rec(self, c, dflt):
        v = c.get().split()
        return int(v[0]) if v and v[0].isdigit() else dflt

    def export(self):
        if not self.exp:
            messagebox.showwarning("ROM", "load a ROM first")
            return
        out = self.out_e.get().strip()
        if not out:
            messagebox.showwarning("output", "choose an output folder")
            return
        os.makedirs(out, exist_ok=True)
        fids = sorted(int(i, 16) for i in self.sel)
        if not fids:
            messagebox.showwarning("selection", "tick at least one animation")
            return
        mode = "pair" if self.mode_c.get() == "Pair" else "single"
        kinds = {"auto": "auto", "Grapple": "grapple", "Ground": "ground",
                 "Free(yaw,x,y)": "free"}
        kind = kinds[self.kind_c.get()]
        try:
            yaw = float(self.free_yaw.get())
            tx = float(self.free_x.get())
            ty = float(self.free_y.get())
        except ValueError:
            messagebox.showerror("free placement", "yaw/x/y must be numbers")
            return
        recA = self.rec(self.recA_c, 2)
        recB = self.rec(self.recB_c, recA)
        s = backend.load_settings()
        s["blender"] = self.bl_e.get()
        s["out"] = out
        backend.save_settings(s)
        self.exp.blender = self.bl_e.get() or backend.find_blender()
        jobs = []
        if mode == "pair":
            for f in fids:
                a = self.exp.anims.get(f) or {}
                if not a.get("partner"):
                    self.log("skip 0x%04X: no partner (single anim)" % f)
                    continue
                jobs.append(dict(mode="pair", fid=f, fidB=a["partner"],
                                 recA=recA, recB=recB, kind=kind, yaw=yaw,
                                 tx=tx, ty=ty, dz=-128,
                                 debug=self.debug_v.get(), out=out))
        else:
            if self.one_v.get() and len(fids) > 1:
                jobs.append(dict(mode="single", fid=fids[0], recA=recA,
                                 out=out, blend="NM_mixed_%d" % len(fids),
                                 debug=self.debug_v.get(), one_blend_of=fids))
            else:
                for f in fids:
                    jobs.append(dict(mode="single", fid=f, recA=recA, out=out,
                                     debug=self.debug_v.get(),
                                     one_blend_of=None))
        if not jobs:
            messagebox.showwarning("export", "nothing to export")
            return
        self._busy = True
        self.export_b.configure(state="disabled")
        self.cancel_b.configure(state="normal")
        self.prog["value"] = 0
        r = backend.Runner(log=self.log,
                           progress=lambda d, t: self.q.put(("progress", (d, t))),
                           done=lambda f: self.q.put(("done", f)))
        spec = self.exp.job_mixed(jobs) if hasattr(self.exp, "job_mixed") \
            else self._specs(jobs)
        for fn, label in spec:
            r.add(fn, label)
        self.runner = r
        r.start()

    def _specs(self, jobs):
        out = []
        for j in jobs:
            if j["mode"] == "pair":
                out.append((self.exp.job_pair(j["out"], j["fid"], j["recA"],
                                              j["recB"], j["kind"], j["yaw"],
                                              j["tx"], j["ty"], j["dz"],
                                              j["debug"]),
                            "pair 0x%04X/0x%04X" % (j["fid"], j["fidB"])))
            else:
                out.append((self.exp.job_single(j["out"], j["fid"], j["recA"],
                                                j.get("one_blend_of"),
                                                j["debug"], j.get("blend")),
                            "single 0x%04X" % j["fid"]))
        return out

    def cancel(self):
        if self.runner:
            self.runner.cancel_all()
        self.log("cancel requested")

    def open_out(self):
        out = self.out_e.get().strip()
        if out and os.path.isdir(out):
            if os.name == "nt":
                os.startfile(out)
            else:
                subprocess.Popen(["xdg-open", out])


class ImportTab(ttk.Frame):
    """Import an edited .blend back into a ROM (bones only; keep the armature objects)."""

    def __init__(self, master, settings):
        super().__init__(master, padding=6)
        self.settings = settings
        self.q = queue.Queue()
        self.info = None
        self._busy = False
        self.role_ctl = {}
        self.columnconfigure(1, weight=1)

        r0 = ttk.Frame(self)
        r0.grid(row=0, column=0, columnspan=2, sticky="ew")
        ttk.Label(r0, text="edited .blend:").pack(side="left")
        self.blend_e = ttk.Entry(r0, width=70)
        self.blend_e.pack(side="left", fill="x", expand=True)
        ttk.Button(r0, text="Browse...", command=self.browse_blend).pack(side="left")
        ttk.Button(r0, text="Analyze", command=self.analyze).pack(side="left", padx=4)

        self.info_t = tk.Text(self, height=6, width=100, state="disabled")
        self.info_t.grid(row=1, column=0, columnspan=2, sticky="ew", pady=2)

        r1 = ttk.Frame(self)
        r1.grid(row=2, column=0, columnspan=2, sticky="ew")
        ttk.Label(r1, text="target ROM:").pack(side="left")
        self.rom_e = ttk.Entry(r1, width=60)
        self.rom_e.pack(side="left", fill="x", expand=True)
        ttk.Button(r1, text="Browse...", command=self.browse_rom).pack(side="left")
        self.rom_lbl = ttk.Label(r1, text="", foreground="gray", width=40)
        self.rom_lbl.pack(side="left", padx=4)

        self.role_f = ttk.Frame(self)
        self.role_f.grid(row=3, column=0, columnspan=2, sticky="ew", pady=2)

        r2 = ttk.Frame(self)
        r2.grid(row=4, column=0, columnspan=2, sticky="ew")
        ttk.Label(r2, text="output ROM:").pack(side="left")
        self.out_e = ttk.Entry(r2, width=60)
        self.out_e.pack(side="left", fill="x", expand=True)
        ttk.Button(r2, text="Browse...", command=self.browse_out).pack(side="left")
        self.toki1_c = ttk.Combobox(r2, values=["keep Toki1", "scale Toki1 timings",
                                            "retime Toki1 to impact"],
                                    width=22, state="readonly")
        self.toki1_c.set("keep Toki1")
        self.toki1_c.pack(side="left", padx=4)
        self.bins_v = tk.BooleanVar()
        ttk.Checkbutton(r2, text="also raw .bin + movex.json", variable=self.bins_v) \
            .pack(side="left")
        self.namc_v = tk.BooleanVar()
        ttk.Checkbutton(r2, text="movecheck", variable=self.namc_v).pack(side="left", padx=4)
        self.namc_v.set(True)

        r3 = ttk.Frame(self)
        r3.grid(row=5, column=0, columnspan=2, sticky="ew", pady=3)
        self.imp_b = ttk.Button(r3, text="IMPORT", command=self.start)
        self.imp_b.pack(side="left")
        self.open_b = ttk.Button(r3, text="Open folder", command=self.open_out,
                                 state="disabled")
        self.open_b.pack(side="left", padx=4)

        self.log_t = tk.Text(self, height=12, width=100, state="disabled")
        self.log_t.grid(row=6, column=0, columnspan=2, sticky="nsew")
        self.log_t.tag_configure("bad", foreground="#b00000")
        self.grid_rowconfigure(6, weight=1)
        self.after(120, self.poll)

    def log(self, s, bad=False):
        self.q.put(("log", s, bad))

    def poll(self):
        try:
            while True:
                k = self.q.get_nowait()
                if k[0] == "log":
                    self.log_t.configure(state="normal")
                    self.log_t.insert("end", k[1] + "\n", "bad" if k[2] else ())
                    self.log_t.see("end")
                    self.log_t.configure(state="disabled")
                elif k[0] == "analyzed":
                    self._show_info(k[1])
                elif k[0] == "done":
                    self._busy = False
                    self.imp_b.configure(state="normal")
                    self.open_b.configure(state="normal")
                    if k[1]:
                        self.log("IMPORT FAILED: %s" % k[1], bad=True)
                    else:
                        self.log("import finished - live-test the ROM now.")
        except queue.Empty:
            pass
        self.after(120, self.poll)

    def browse_blend(self):
        f = filedialog.askopenfilename(title="edited .blend",
                                       filetypes=[("Blender", "*.blend"), ("all", "*.*")])
        if f:
            self.blend_e.delete(0, "end")
            self.blend_e.insert(0, f)
            self.analyze()

    def browse_rom(self):
        f = filedialog.askopenfilename(
            title="target ROM", filetypes=[("N64 ROM", "*.z64 *.n64 *.v64 *.rom"),
                                           ("all", "*.*")])
        if f:
            self.rom_e.delete(0, "end")
            self.rom_e.insert(0, f)

    def browse_out(self):
        f = filedialog.asksaveasfilename(title="output ROM", defaultextension=".z64")
        if f:
            self.out_e.delete(0, "end")
            self.out_e.insert(0, f)

    def analyze(self):
        import importer
        blend = self.blend_e.get().strip()
        if not blend or not os.path.isfile(blend):
            messagebox.showwarning("blend", "pick the edited .blend first")
            return

        def work():
            try:
                info = importer.analyze(blend, blender=backend.blender_path(self.settings),
                                        settings=self.settings, log=self.log)
                self.q.put(("analyzed", info))
            except Exception as e:
                self.q.put(("log", "analyze failed: %s" % e, True))
        self.log("analyzing " + blend)
        threading.Thread(target=work, daemon=True).start()

    def _show_info(self, info):
        self.info = info
        self.info_t.configure(state="normal")
        self.info_t.delete("1.0", "end")
        for c in self.role_f.winfo_children():
            c.destroy()
        self.role_ctl = {}
        meta = info["meta"]
        L = []
        if meta:
            L.append("metadata v%s from %s (md5 %s) mode %s placement %s"
                     % (meta.get("version"), meta["rom"]["name"],
                        meta["rom"]["md5"][:8], info["mode"],
                        (info["placement"] or {}).get("kind", "-")))
        else:
            L.append("no metadata - roles from rig names (B_* = B); fill in the anim ids")
        for pl in info["plans"]:
            row = ttk.Frame(self.role_f)
            row.pack(fill="x")
            v = tk.BooleanVar(value=True)
            ttk.Checkbutton(row, text="import role %s" % pl["role"], variable=v) \
                .pack(side="left")
            ttk.Label(row, text="action %s  frames %d"
                      % (pl["action"], pl["nf"])).pack(side="left", padx=6)
            e_id = ttk.Entry(row, width=8)
            if pl["fid"]:
                e_id.insert(0, "0x%04X" % pl["fid"])
            e_id.pack(side="left")
            e_h = ttk.Entry(row, width=8)
            if pl["hdr"]:
                e_h.insert(0, "0x" + pl["hdr"].hex())
            e_h.pack(side="left", padx=2)
            ttk.Label(row, text="header: top 6 bits end pose (1 stand, 20-47 lying), "
                                "low 10 bits turn").pack(side="left", padx=2)
            self.role_ctl[pl["role"]] = (v, e_id, e_h)
            L.append("role %s: rig %s action %s frames %d id %s header %s"
                     % (pl["role"], pl["rig"], pl["action"], pl["nf"],
                        "0x%04X" % pl["fid"] if pl["fid"] else "?",
                        "0x" + pl["hdr"].hex() if pl["hdr"] else "(keep target)"))
        self.info_t.insert("end", "\n".join(L) + "\n")
        self.info_t.configure(state="disabled")
        if info["default_rom"] and not self.rom_e.get():
            self.rom_e.insert(0, info["default_rom"])
            self.rom_lbl.configure(text="= source ROM (md5 match)", foreground="green")
        elif meta and not info["default_rom"]:
            self.rom_lbl.configure(text="source ROM not found - Browse",
                                   foreground="#b00000")
        if not self.out_e.get():
            base = os.path.basename(info["default_rom"] or "rom")
            d = os.path.dirname(info["default_rom"] or ".")
            self.out_e.insert(0, os.path.join(d, os.path.splitext(base)[0][:40] + "_imp.z64"))

    def start(self):
        import importer
        if self._busy:
            return
        if not self.info:
            messagebox.showwarning("import", "Analyze the .blend first")
            return
        rom = self.rom_e.get().strip()
        out = self.out_e.get().strip()
        if not rom or not os.path.isfile(rom):
            messagebox.showwarning("ROM", "pick the target ROM")
            return
        if not out:
            messagebox.showwarning("output", "pick the output ROM path")
            return
        if os.path.exists(out) and not messagebox.askyesno(
                "exists", "%s exists - overwrite?" % out):
            return
        roles, id_over, hdr_over = [], {}, {}
        for role, (v, e_id, e_h) in self.role_ctl.items():
            if not v.get():
                continue
            roles.append(role)
            s = e_id.get().strip()
            if s:
                try:
                    id_over[role] = int(s, 16)
                except ValueError:
                    messagebox.showerror("id", "role %s: bad anim id %r" % (role, s))
                    return
            else:
                has = any(p["fid"] for p in self.info["plans"])
                if not has:
                    messagebox.showerror("id", "role %s: no anim id (no metadata) "
                                               "- fill it in" % role)
                    return
            s = e_h.get().strip()
            if s:
                try:
                    hdr_over[role] = int(s, 16)
                except ValueError:
                    messagebox.showerror("header", "role %s: bad header %r" % (role, s))
                    return
        if not roles:
            messagebox.showwarning("import", "tick at least one role")
            return
        bins = None
        if self.bins_v.get():
            bins = filedialog.askdirectory(title="raw anim .bin output folder")
            if not bins:
                return
        blend = self.blend_e.get().strip()
        self._busy = True
        self.imp_b.configure(state="disabled")

        def work():
            try:
                r = importer.run_import(
                    blend, rom, out, blender=backend.blender_path(self.settings),
                    settings=self.settings, log=self.log, force=True, roles_wanted=roles,
                    id_over=id_over or None, hdr_over=hdr_over or None,
                    toki1_mode={"scale": "scale", "retime": "impact"}.get(
                        self.toki1_c.get().split()[0], "keep"),
                    bin_dir=bins, movecheck=self.namc_v.get())
                self.log("written ROM %s md5 %s" % (r["out"], r["md5"]))
                self.q.put(("done", None))
            except importer.Refuse as e:
                self.q.put(("log", "REFUSED: %s" % e, True))
                self.q.put(("done", str(e)))
            except Exception as e:
                self.q.put(("log", "error: %s" % e, True))
                self.q.put(("done", str(e)))
        threading.Thread(target=work, daemon=True).start()

    def open_out(self):
        out = self.out_e.get().strip()
        d = os.path.dirname(out)
        if d and os.path.isdir(d):
            if os.name == "nt":
                os.startfile(d)
            else:
                subprocess.Popen(["xdg-open", d])


def main():
    root = tk.Tk()
    nb = ttk.Notebook(root)
    nb.pack(fill="both", expand=True)
    settings = backend.load_settings()
    tab1 = ttk.Frame(nb)
    nb.add(tab1, text="Export")
    App(tab1)
    nb.add(ImportTab(nb, settings), text="Import")
    root.mainloop()


if __name__ == "__main__":
    main()
