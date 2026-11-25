"""Local Halo Virtual Boy build installer."""
from pathlib import Path
import os
import queue
import subprocess
import sys
import threading
import tkinter as tk
from tkinter import filedialog, ttk

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "tools"))
from build_halo import DEFAULT_GBA
from halo_import import ARENA_PACK_LABELS, ARENA_PACKS, MAPS, XBOX_MAP_COUNT
from installer_paths import INSTALLER_RESULT_PREFIX, confined_path, local_build_folder, read_installer_result

PACKS_BY_LABEL = {
    "HyperFlash32 set (8 × 4 MiB, all 19 maps)": "hyperflash-set",
    "All 19 maps (16 MiB emulator/128Mbit ROM)": "all-maps",
}
for _key, _label in ARENA_PACK_LABELS.items():
    PACKS_BY_LABEL[f"{_label} (4 MiB)"] = _key
PACKS_BY_LABEL["Battle Creek surface texture test (4 MiB)"] = "battle-creek-textures"
MAP_TITLES = dict(MAPS)
WORLD_RESOLUTIONS = {"50% (standard)": 50, "25% (faster, coarser)": 25}


class Installer:
    def __init__(self, window):
        self.window = window
        self.messages = queue.Queue()
        self.running = False
        self.output_folder = None
        self.last_manifest = None
        self.last_kind = None
        self.last_verification = None
        self.verify_after_build = tk.BooleanVar(value=True)
        self.derive_bake = tk.BooleanVar(value=False)
        self.xbox = tk.StringVar()
        self.xbox_iso = tk.StringVar()
        self.pc = tk.StringVar()
        self.pc_geometry = tk.StringVar()
        self.pc_campaign = tk.StringVar()
        self.invader_tools = tk.StringVar()
        self.invader_definitions = tk.StringVar()
        self.ffmpeg = tk.StringVar()
        self.blender = tk.StringVar()
        self.host_gcc = tk.StringVar()
        self.pack = tk.StringVar(value=next(iter(PACKS_BY_LABEL)))
        self.pack_maps = tk.StringVar()
        self.pack.trace_add("write", self.update_pack_maps)
        self.update_pack_maps()
        self.world_resolution = tk.StringVar(value=next(iter(WORLD_RESOLUTIONS)))
        self.gba = tk.StringVar(value=str(DEFAULT_GBA))
        self.baked = tk.StringVar()
        self.status = tk.StringVar(value="Ready")
        window.title("HCE+PC_VB | Virtual Boy Installer")
        window.minsize(780, 500)
        frame = ttk.Frame(window, padding=14)
        frame.pack(fill="both", expand=True)
        frame.columnconfigure(1, weight=1)
        frame.rowconfigure(14, weight=1)
        ttk.Label(frame, text="Prepare owned Halo Xbox + PC backups and build HCE+PC_VB ROMs",
                  font=("Segoe UI", 12, "bold")).grid(row=0, column=0, columnspan=4, sticky="w")
        fields = (
            ("Xbox ISO image (optional)", self.xbox_iso, "iso"),
            ("Xbox maps folder", self.xbox, "dir"),
            ("PC retail maps folder", self.pc, "dir"),
            ("PC normalized maps (optional)", self.pc_geometry, "dir"),
            ("Asset converter tools (bundled)", self.gba, "dir"),
            ("Baked asset folder (optional override)", self.baked, "dir"),
        )
        for row, (label, value, kind) in enumerate(fields, 1):
            ttk.Label(frame, text=label).grid(row=row, column=0, sticky="w", pady=3)
            entry = ttk.Entry(frame, textvariable=value)
            entry.grid(row=row, column=1, columnspan=2, sticky="ew", padx=8)
            cmd = (lambda v=value: self.browse_iso(v)) if kind == "iso" else (lambda v=value: self.browse(v))
            button = ttk.Button(frame, text="Browse", command=cmd)
            button.grid(row=row, column=3)
            if value is self.baked:
                self.bake_widgets = (entry, button)
        ttk.Label(frame, text="ROM pack").grid(row=7, column=0, sticky="w")
        ttk.Combobox(frame, values=tuple(PACKS_BY_LABEL), textvariable=self.pack,
                     state="readonly").grid(row=7, column=1, columnspan=2, sticky="ew", padx=8)
        ttk.Label(frame, textvariable=self.pack_maps, wraplength=700).grid(
            row=8, column=0, columnspan=4, sticky="w", pady=3)
        ttk.Label(frame, text="Initial world resolution").grid(row=9, column=0, sticky="w")
        ttk.Combobox(frame, values=tuple(WORLD_RESOLUTIONS), textvariable=self.world_resolution,
                     state="readonly").grid(row=9, column=1, columnspan=2, sticky="ew", padx=8)
        ttk.Button(frame, text="Source tools…", command=self.converter_options).grid(
            row=10, column=0, sticky="w", pady=3)
        ttk.Checkbutton(frame, text="Verify maps, objectives and Sandbox in Lemur",
                        variable=self.verify_after_build).grid(row=10, column=1, columnspan=2, sticky="w", padx=8)
        ttk.Checkbutton(frame, text="Generate a fresh private asset bake from my map files (uses optional Blender for vehicle sprites)",
                        variable=self.derive_bake, command=self.update_bake_fields).grid(
            row=11, column=0, columnspan=4, sticky="w", pady=3)
        ttk.Label(frame, text="Select an owned Xbox ISO (default.xbe + 13 Xbox maps) OR extracted Xbox maps folder, plus your owned PC maps folder.\n"
                  "Prepare Assets extracts/validates the Xbox ISO, normalizes PC caches, and checks SHA-256 receipts.\n"
                  "Build ROM cooks and bundles 100% of verified features (Chiron bot routes, Fresnel shields, 1P recoil, full VSU audio) into\n"
                  "the selected 4 MiB HyperFlash32 map pack(s) or 16 MiB all-19-map ROM. HyperFlash32 uses the 8 × 4 MiB pack set + labels.").grid(
            row=12, column=0, columnspan=4, sticky="w", pady=3)
        actions = ttk.Frame(frame)
        actions.grid(row=13, column=0, columnspan=4, sticky="ew", pady=8)
        self.prepare_btn = ttk.Button(actions, text="1. Prepare Assets", command=self.start_prepare)
        self.prepare_btn.pack(side="left")
        self.start = ttk.Button(actions, text="2. Build ROM", command=self.start_build)
        self.start.pack(side="left", padx=8)
        self.deploy_btn = ttk.Button(actions, text="Deploy to HyperFlash32 SD…", command=self.deploy_to_sd)
        self.deploy_btn.pack(side="left")
        ttk.Button(actions, text="Open build folder", command=self.open_output).pack(side="left", padx=8)
        ttk.Label(actions, textvariable=self.status).pack(side="left")
        self.log = tk.Text(frame, height=16, wrap="word", state="disabled")
        self.log.grid(row=14, column=0, columnspan=3, sticky="nsew")
        scroll = ttk.Scrollbar(frame, command=self.log.yview)
        scroll.grid(row=14, column=3, sticky="nsw")
        self.log.configure(yscrollcommand=scroll.set)
        self.window.protocol("WM_DELETE_WINDOW", self.close)
        self.window.after(80, self.poll)

    def browse(self, var, parent=None):
        chosen = filedialog.askdirectory(parent=parent or self.window)
        if chosen:
            var.set(chosen)

    def browse_iso(self, var):
        chosen = filedialog.askopenfilename(
            parent=self.window,
            filetypes=[("Xbox ISO images", "*.iso *.xiso"), ("All files", "*.*")],
        )
        if chosen:
            var.set(chosen)

    def converter_options(self):
        dialog = tk.Toplevel(self.window)
        dialog.title("Source tools")
        dialog.transient(self.window)
        dialog.grab_set()
        frame = ttk.Frame(dialog, padding=12)
        frame.pack(fill="both", expand=True)
        frame.columnconfigure(1, weight=1)
        fields = (("Invader executables folder", self.invader_tools, "dir"),
                  ("Invader tag definitions folder", self.invader_definitions, "dir"),
                  ("FFmpeg executable", self.ffmpeg, "exe"),
                  ("Blender executable (optional fresh bake)", self.blender, "exe"),
                  ("Host GCC executable (optional)", self.host_gcc, "exe"),
                  ("PC campaign maps folder", self.pc_campaign, "dir"))

        def browse_tool(var, kind):
            if kind == "exe":
                chosen = filedialog.askopenfilename(parent=dialog, filetypes=[("Executables", "*.exe")])
                if chosen:
                    var.set(chosen)
            else:
                self.browse(var, parent=dialog)

        for row, (label, value, kind) in enumerate(fields):
            ttk.Label(frame, text=label).grid(row=row, column=0, sticky="w", pady=3)
            ttk.Entry(frame, textvariable=value, width=54).grid(row=row, column=1, sticky="ew", padx=8)
            ttk.Button(frame, text="Browse", command=lambda v=value, k=kind: browse_tool(v, k)).grid(row=row, column=2)
        ttk.Label(frame, text="Blank tool fields use local settings and PATH discovery. Blender is only needed for fresh vehicle sprite renders.").grid(
            row=len(fields), column=0, columnspan=3, sticky="w", pady=6)
        ttk.Button(frame, text="Done", command=dialog.destroy).grid(row=len(fields) + 1, column=2)

    def update_bake_fields(self):
        state = "disabled" if self.derive_bake.get() else "normal"
        for widget in self.bake_widgets:
            widget.configure(state=state)

    def update_pack_maps(self, *_):
        pack = PACKS_BY_LABEL[self.pack.get()]
        if pack == "all-maps":
            self.pack_maps.set("All 19 playable maps in one 16 MiB ROM (for emulators or 128 Mbit carts; use HyperFlash32 set for 4 MiB hardware).")
            return
        if pack == "hyperflash-set":
            self.pack_maps.set("All 19 maps across eight numbered 4 MiB ROMs (00–07) + matching HyperFlash32 e-ink labels.")
            return
        if pack == "battle-creek-textures":
            self.pack_maps.set("Battle Creek with local ground, cliff, metal, ladder, light and water surface textures.")
            return
        keys = ARENA_PACKS[pack]
        maps = "map" if len(keys) == 1 else "maps"
        summary = f"{len(keys)} playable {maps} · " + ", ".join(MAP_TITLES[key] for key in keys)
        if any(key in keys for key, _ in MAPS[XBOX_MAP_COUNT:]):
            summary += "\nVehicle types and starts follow the selected Xbox/PC rules and game type. Choose All Allowed to enable the available pool."
        elif "bloodgulch" in keys:
            summary += "\nXbox/PC rules select the vehicle pool; choose All Allowed in match setup to enable it."
        if any(key in keys for key in ("deathisland", "gephyrophobia", "infinity")):
            summary += " PC Banshee and Shade starts are included where authored."
        self.pack_maps.set(summary)

    def open_output(self):
        try:
            output_root = confined_path(ROOT, "build/halo")
            if self.output_folder is None:
                folder = output_root
                folder.mkdir(parents=True, exist_ok=True)
            else:
                folder = confined_path(output_root, self.output_folder.relative_to(output_root), must_exist=True)
            if not folder.is_dir():
                raise ValueError("The local build folder is unavailable")
            os.startfile(folder)
        except (OSError, ValueError) as exc:
            self.append(str(exc) + "\n")
            self.status.set("Could not open local build folder")

    def append(self, text):
        self.log.configure(state="normal")
        self.log.insert("end", text)
        self.log.see("end")
        self.log.configure(state="disabled")

    def _build_args(self, prepare_only=False):
        args = [sys.executable, "-B", "-u", str(ROOT / "tools/build_halo.py"),
                "--installer-result", "--gba", self.gba.get().strip() or str(DEFAULT_GBA)]
        if prepare_only:
            args.append("--prepare-only")
        pack = PACKS_BY_LABEL[self.pack.get()]
        if pack in ("all-maps", "hyperflash-set"):
            args.append(f"--{pack}")
        elif pack == "battle-creek-textures":
            args.extend(("--arena", "beavercreek", "--battle-creek-renderer", "surfaces"))
        else:
            args.extend(("--pack", pack))
        args.extend(("--world-resolution", str(WORLD_RESOLUTIONS[self.world_resolution.get()])))
        inputs = (("--xbox-iso", self.xbox_iso), ("--xbox-maps", self.xbox), ("--pc-maps", self.pc),
                  ("--pc-v5-maps", self.pc_geometry), ("--invader-tools", self.invader_tools),
                  ("--invader-definitions", self.invader_definitions), ("--ffmpeg", self.ffmpeg),
                  ("--host-gcc", self.host_gcc))
        if self.derive_bake.get():
            args.append("--derive-bake")
            inputs += (("--blender", self.blender), ("--pc-campaign-maps", self.pc_campaign))
        else:
            inputs += (("--baked", self.baked),)
        for option, value in inputs:
            if value.get().strip():
                args.extend((option, value.get().strip()))
        return args

    def _set_busy(self, busy, status_text=None):
        self.running = busy
        state = "disabled" if busy else "normal"
        self.start.configure(state=state)
        self.prepare_btn.configure(state=state)
        self.deploy_btn.configure(state=state)
        if status_text is not None:
            self.status.set(status_text)

    def start_prepare(self):
        if self.running:
            return
        args = self._build_args(prepare_only=True)
        self._set_busy(True, "Preparing & validating owned assets...")
        self.append("\nPreparing owned Xbox + PC assets\n")
        threading.Thread(target=self.run_build, args=(args, False, True), daemon=True).start()

    def start_build(self):
        if self.running:
            return
        args = self._build_args(prepare_only=False)
        self._set_busy(True, "Preparing assets and building ROM...")
        self.append("\nStarting a new local build\n")
        threading.Thread(target=self.run_build, args=(args, self.verify_after_build.get(), False), daemon=True).start()

    def deploy_to_sd(self):
        if self.running:
            return
        if self.last_kind != "set" or not self.last_manifest or not self.last_verification:
            self.append("\nBuild and Lemur-verify a HyperFlash32 8-pack set before deploying to SD.\n")
            self.status.set("Build & verify HyperFlash32 set first")
            return
        card = filedialog.askdirectory(parent=self.window, title="Select HyperFlash32 SD card root (e.g. D:\\)")
        if not card:
            return
        python_exe = str(Path(sys.executable).with_name("python.exe")) if Path(sys.executable).name.lower() == "pythonw.exe" else sys.executable
        args = [python_exe, "-B", "-u", str(ROOT / "tools/deploy_halo_set.py"),
                str(self.last_manifest), "--card", card, "--verification", str(self.last_verification)]
        self._set_busy(True, f"Deploying verified set to {card}...")
        self.append(f"\nDeploying verified HyperFlash32 set to {card}\n")
        threading.Thread(target=self.run_deploy, args=(args,), daemon=True).start()

    def run_deploy(self, args):
        try:
            env = dict(os.environ, PYTHONIOENCODING="utf-8")
            with subprocess.Popen(args, cwd=ROOT, env=env, stdout=subprocess.PIPE,
                                  stderr=subprocess.STDOUT, text=True, encoding="utf-8",
                                  errors="replace", creationflags=subprocess.CREATE_NO_WINDOW) as proc:
                for line in proc.stdout:
                    self.messages.put(("log", line))
                code = proc.wait()
            status = "Deployed & SHA-256 verified on SD" if code == 0 else f"Deploy failed ({code})"
            self.messages.put(("done", (status, self.output_folder, self.last_kind, self.last_manifest, self.last_verification)))
        except OSError as exc:
            self.messages.put(("log", str(exc) + "\n"))
            self.messages.put(("done", ("Could not start deploy", self.output_folder, self.last_kind, self.last_manifest, self.last_verification)))

    def run_build(self, args, verify, prepare_only):
        output = None
        kind = None
        manifest = None
        verification_file = None
        try:
            local_build_folder(ROOT, "runs")
            if "--hyperflash-set" in args:
                local_build_folder(ROOT, "hyperflash32")
            if Path(args[0]).name.lower() == "pythonw.exe":
                args[0] = str(Path(args[0]).with_name("python.exe"))
            env = dict(os.environ, PYTHONIOENCODING="utf-8")
            with subprocess.Popen(args, cwd=ROOT, env=env, stdout=subprocess.PIPE,
                                  stderr=subprocess.STDOUT, text=True, encoding="utf-8",
                                  errors="replace", creationflags=subprocess.CREATE_NO_WINDOW) as proc:
                result_line = None
                duplicate_result = False
                for line in proc.stdout:
                    if line.startswith(INSTALLER_RESULT_PREFIX):
                        duplicate_result = duplicate_result or result_line is not None
                        result_line = line
                    else:
                        self.messages.put(("log", line))
                code = proc.wait()
            if prepare_only:
                status = "Assets prepared & validated" if code == 0 else f"Asset preparation failed ({code})"
                self.messages.put(("done", (status, output, None, None, None)))
                return
            if code == 0:
                if result_line is None or duplicate_result:
                    raise ValueError("Expected exactly one installer build result")
                kind, manifest = read_installer_result(ROOT, result_line)
                output = manifest.parent
            if code == 0 and verify:
                self.messages.put(("status", "Verifying maps in Lemur..."))
                evidence = confined_path(output, "installer-verification")
                verify_args = [args[0], "-B", "-u", str(ROOT / "tools/verify_halo_set.py"),
                               "--evidence", str(evidence), "--objectives"]
                if kind == "set":
                    verify_args.append(str(manifest))
                else:
                    verify_args.extend(("--manifest", str(manifest)))
                with subprocess.Popen(verify_args, cwd=ROOT, env=env, stdout=subprocess.PIPE,
                                      stderr=subprocess.STDOUT, text=True, encoding="utf-8",
                                      errors="replace", creationflags=subprocess.CREATE_NO_WINDOW) as proc:
                    for line in proc.stdout:
                        self.messages.put(("log", line))
                    code = proc.wait()
                if code == 0:
                    verification_file = evidence / "verification.json"
                status = "Build verified" if code == 0 else f"Build saved. Verification failed ({code})"
            else:
                status = "Build complete" if code == 0 else f"Build failed ({code})"
            self.messages.put(("done", (status, output, kind, manifest, verification_file)))
        except ValueError as exc:
            self.messages.put(("log", str(exc) + "\n"))
            status = "Build saved. Verification path unavailable" if output else "Build result unavailable"
            self.messages.put(("done", (status, output, kind, manifest, verification_file)))
        except OSError as exc:
            self.messages.put(("log", str(exc) + "\n"))
            status = "Build saved. Could not start verification" if output else "Could not start build"
            self.messages.put(("done", (status, output, kind, manifest, verification_file)))

    def poll(self):
        while True:
            try:
                tag, value = self.messages.get_nowait()
            except queue.Empty:
                break
            if tag == "log":
                self.append(value)
            elif tag == "status":
                self.status.set(value)
            else:
                status, output, kind, manifest, verification_file = value
                self._set_busy(False, status)
                if output is not None:
                    self.output_folder = output
                if manifest is not None:
                    self.last_kind = kind
                    self.last_manifest = manifest
                    self.last_verification = verification_file
        self.window.after(80, self.poll)

    def close(self):
        if self.running:
            self.append("Wait for the active import/build to finish before closing.\n")
        else:
            self.window.destroy()


if __name__ == "__main__":
    window = tk.Tk()
    Installer(window)
    window.mainloop()
