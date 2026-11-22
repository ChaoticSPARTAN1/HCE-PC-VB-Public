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

PACKS_BY_LABEL = {label: key for key, label in ARENA_PACK_LABELS.items()}
PACKS_BY_LABEL["All 19 maps (16 MiB)"] = "all-maps"
PACKS_BY_LABEL["HyperFlash32 set (8 × 4 MiB)"] = "hyperflash-set"
PACKS_BY_LABEL["Battle Creek surface texture test (4 MiB)"] = "battle-creek-textures"
PACKS_BY_LABEL["Chiron bot navigation test (4 MiB)"] = "chiron-navigation"
MAP_TITLES = dict(MAPS)
WORLD_RESOLUTIONS = {"50% (standard)": 50, "25% (faster, coarser)": 25}


class Installer:
    def __init__(self, window):
        self.window = window
        self.messages = queue.Queue()
        self.running = False
        self.output_folder = None
        self.verify_after_build = tk.BooleanVar(value=False)
        self.derive_bake = tk.BooleanVar(value=False)
        self.xbox = tk.StringVar()
        self.pc = tk.StringVar()
        self.pc_geometry = tk.StringVar()
        self.pc_campaign = tk.StringVar()
        self.invader_tools = tk.StringVar()
        self.invader_definitions = tk.StringVar()
        self.ffmpeg = tk.StringVar()
        self.blender = tk.StringVar()
        self.pack = tk.StringVar(value=ARENA_PACK_LABELS["classic"])
        self.pack_maps = tk.StringVar()
        self.pack.trace_add("write", self.update_pack_maps)
        self.update_pack_maps()
        self.world_resolution = tk.StringVar(value=next(iter(WORLD_RESOLUTIONS)))
        self.gba = tk.StringVar(value=str(DEFAULT_GBA))
        self.baked = tk.StringVar()
        self.status = tk.StringVar(value="Ready")
        window.title("HCE+PC_VB | Virtual Boy Installer")
        window.minsize(720, 400)
        frame = ttk.Frame(window, padding=14)
        frame.pack(fill="both", expand=True)
        frame.columnconfigure(1, weight=1)
        frame.rowconfigure(13, weight=1)
        ttk.Label(frame, text="Build HCE+PC_VB from your own game map folders",
                  font=("Segoe UI", 12, "bold")).grid(row=0, column=0, columnspan=3, sticky="w")
        fields = (
            ("Xbox maps folder", self.xbox),
            ("PC retail maps folder", self.pc),
            ("PC normalized maps (optional)", self.pc_geometry),
            ("GBA project", self.gba),
            ("GBA baked asset folder (optional override)", self.baked),
        )
        for row, (label, value) in enumerate(fields, 1):
            ttk.Label(frame, text=label).grid(row=row, column=0, sticky="w", pady=4)
            entry = ttk.Entry(frame, textvariable=value)
            entry.grid(row=row, column=1, sticky="ew", padx=8)
            button = ttk.Button(frame, text="Browse", command=lambda v=value: self.browse(v))
            button.grid(row=row, column=2)
            if value is self.baked:
                self.bake_widgets = (entry, button)
        ttk.Label(frame, text="ROM pack").grid(row=6, column=0, sticky="w")
        ttk.Combobox(frame, values=tuple(PACKS_BY_LABEL), textvariable=self.pack,
                     state="readonly").grid(row=6, column=1, sticky="ew", padx=8)
        ttk.Label(frame, textvariable=self.pack_maps, wraplength=650).grid(
            row=7, column=0, columnspan=3, sticky="w", pady=3)
        ttk.Label(frame, text="Initial world resolution").grid(row=8, column=0, sticky="w")
        ttk.Combobox(frame, values=tuple(WORLD_RESOLUTIONS), textvariable=self.world_resolution,
                     state="readonly").grid(row=8, column=1, sticky="ew", padx=8)
        ttk.Button(frame, text="Source tools…", command=self.converter_options).grid(
            row=9, column=0, sticky="w", pady=3)
        ttk.Checkbutton(frame, text="Verify maps, objectives and Sandbox in Lemur",
                        variable=self.verify_after_build).grid(row=9, column=1, sticky="w", padx=8)
        ttk.Checkbutton(frame, text="Generate a fresh private asset bake from my map files",
                        variable=self.derive_bake, command=self.update_bake_fields).grid(
            row=10, column=0, columnspan=3, sticky="w", pady=3)
        ttk.Label(frame, text="Selecting retail PC maps with no normalized folder prepares private caches using Invader and FFmpeg.\n"
                  "Fresh asset baking takes longer and uses Blender for vehicle sprites. Blank paths use local defaults.\n"
                  "Select a completed private bake to reuse it. Recognized receipt-backed bakes are verified.\n"
                  "Use a fresh bake for a fully recorded conversion; legacy bake folders have no complete receipt check.\n"
                  "Hill boundaries, Race checkpoints and vehicle starts come from the selected map files.\n"
                  "For PC vehicle variants, choose PC rules where offered, then All Allowed in match setup.\n"
                  "Source Default can have no vehicles for a game type. Saved Display settings override the initial resolution.\n"
                  "HyperFlash32 requires the 4 MiB packs; the separate 16 MiB all-map ROM is for compatible devices/emulators.\n"
                  "The set covers all 19 maps. Use the same pack and revision on both linked consoles.").grid(
            row=11, column=0, columnspan=3, sticky="w", pady=3)
        actions = ttk.Frame(frame)
        actions.grid(row=12, column=0, columnspan=3, sticky="ew", pady=8)
        self.start = ttk.Button(actions, text="Import and build ROM", command=self.start_build)
        self.start.pack(side="left")
        ttk.Button(actions, text="Open build folder", command=self.open_output).pack(side="left", padx=8)
        ttk.Label(actions, textvariable=self.status).pack(side="left")
        self.log = tk.Text(frame, height=16, wrap="word", state="disabled")
        self.log.grid(row=13, column=0, columnspan=2, sticky="nsew")
        scroll = ttk.Scrollbar(frame, command=self.log.yview)
        scroll.grid(row=13, column=2, sticky="nsw")
        self.log.configure(yscrollcommand=scroll.set)
        self.window.protocol("WM_DELETE_WINDOW", self.close)
        self.window.after(80, self.poll)

    def browse(self, var, parent=None):
        chosen = filedialog.askdirectory(parent=parent or self.window)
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
        fields = (("Invader executables folder", self.invader_tools),
                  ("Invader tag definitions folder", self.invader_definitions),
                  ("FFmpeg executable", self.ffmpeg),
                  ("Blender executable", self.blender),
                  ("PC campaign maps folder", self.pc_campaign))

        def browse_tool(var):
            if var in (self.ffmpeg, self.blender):
                chosen = filedialog.askopenfilename(parent=dialog, filetypes=[("Executables", "*.exe")])
                if chosen:
                    var.set(chosen)
            else:
                self.browse(var, parent=dialog)

        for row, (label, value) in enumerate(fields):
            ttk.Label(frame, text=label).grid(row=row, column=0, sticky="w", pady=3)
            ttk.Entry(frame, textvariable=value, width=54).grid(row=row, column=1, sticky="ew", padx=8)
            ttk.Button(frame, text="Browse", command=lambda var=value: browse_tool(var)).grid(row=row, column=2)
        ttk.Label(frame, text="Blank tool fields use local GBA settings and tool discovery.").grid(
            row=len(fields), column=0, columnspan=3, sticky="w", pady=6)
        ttk.Button(frame, text="Done", command=dialog.destroy).grid(row=len(fields)+1, column=2)

    def update_bake_fields(self):
        state = "disabled" if self.derive_bake.get() else "normal"
        for widget in self.bake_widgets:
            widget.configure(state=state)

    def update_pack_maps(self, *_):
        pack = PACKS_BY_LABEL[self.pack.get()]
        if pack == "all-maps":
            self.pack_maps.set("All 19 playable maps. Requires a 16 MiB-compatible device or emulator; use the pack set for HyperFlash32.")
            return
        if pack == "hyperflash-set":
            self.pack_maps.set("All 19 maps across eight numbered ROMs for HyperFlash32.")
            return
        if pack == "battle-creek-textures":
            self.pack_maps.set("Battle Creek with local ground, cliff, metal, ladder, light and water textures.")
            return
        if pack == "chiron-navigation":
            self.pack_maps.set("Chiron TL-34 with bot routes verified against your selected map. "
                               "Use the same test build on both linked consoles.")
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

    def start_build(self):
        if self.running:
            return
        args = [sys.executable, "-B", "-u", str(ROOT / "tools/build_halo.py"),
                "--installer-result", "--gba", self.gba.get().strip() or str(DEFAULT_GBA)]
        pack = PACKS_BY_LABEL[self.pack.get()]
        if pack in ("all-maps", "hyperflash-set"):
            args.append(f"--{pack}")
        elif pack == "battle-creek-textures":
            args.extend(("--arena", "beavercreek", "--battle-creek-renderer", "surfaces"))
        elif pack == "chiron-navigation":
            args.extend(("--arena", "putput", "--isolated", "--chiron-navigation"))
        else:
            args.extend(("--pack", pack))
        args.extend(("--world-resolution", str(WORLD_RESOLUTIONS[self.world_resolution.get()])))
        inputs = (("--xbox-maps", self.xbox), ("--pc-maps", self.pc),
                  ("--pc-v5-maps", self.pc_geometry), ("--invader-tools", self.invader_tools),
                  ("--invader-definitions", self.invader_definitions), ("--ffmpeg", self.ffmpeg))
        if self.derive_bake.get():
            args.append("--derive-bake")
            inputs += (("--blender", self.blender), ("--pc-campaign-maps", self.pc_campaign))
        else:
            inputs += (("--baked", self.baked),)
        for option, value in inputs:
            if value.get().strip():
                args.extend((option, value.get().strip()))
        self.running = True
        self.start.configure(state="disabled")
        self.status.set("Importing and building...")
        self.append("\nStarting a new local build\n")
        threading.Thread(target=self.run_build, args=(args, self.verify_after_build.get()), daemon=True).start()

    def run_build(self, args, verify):
        output = None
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
                status = "Build verified" if code == 0 else f"Build saved. Verification failed ({code})"
            else:
                status = "Build complete" if code == 0 else f"Build failed ({code})"
            self.messages.put(("done", (status, output)))
        except ValueError as exc:
            self.messages.put(("log", str(exc) + "\n"))
            status = "Build saved. Verification path unavailable" if output else "Build result unavailable"
            self.messages.put(("done", (status, output)))
        except OSError as exc:
            self.messages.put(("log", str(exc) + "\n"))
            status = "Build saved. Could not start verification" if output else "Could not start build"
            self.messages.put(("done", (status, output)))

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
                self.running = False
                self.start.configure(state="normal")
                status, output = value
                if output is not None:
                    self.output_folder = output
                self.status.set(status)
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

