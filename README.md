# HCE+PC_VB

**This is a proof-of-concept build. Community contributions are welcome.**

Installer and existing build source snapshot maintained by ChaoticSPARTAN1.

## Setup

Use Windows Python 3.14 with Tkinter. From this checkout, install the Python packages with `python -m pip install -r requirements.txt`.

The checkout contains the Virtual Boy game and engine source, importer, pack builder, verifier and the GBA conversion recipes under `dependencies/gba-tools`. The installer defaults to these bundled recipes. An existing GBA project can still be selected in the GUI.

Install these external tools separately and retain their upstream notices.

| Tool | Location or selection |
| --- | --- |
| V810 GCC 4.9.4 and binutils | Place the VUEngine Windows tool distribution at `tools-local/vuengine-tools`, with `win/gcc/bin/v810-gcc.exe`, `v810-as.exe`, `v810-objcopy.exe`, `v810-size.exe` and their distribution support files intact. The local verified tool snapshot was commit `029519b7df559c2fd62d7a146343092e049b4152`. |
| MSYS2 MinGW64 GCC | Put `gcc.exe` on PATH or install it at `C:/msys64/mingw64/bin/gcc.exe`. The host compiler supports geometry and navigation checks. |
| Invader | Select the executable folder in Source tools. It must contain extract, convert, refactor, bludgeon, edit, sound and build executables. Also select a matching source checkout's `src/tag/hek/definition` folder. Keep the checkout's `include/invader/hek/fourcc.hpp`. |
| FFmpeg | Select its executable in Source tools for PC cache normalization. |
| Blender | Select its executable for a fresh vehicle sprite bake. |
| Lemur 0.16.1 | Optional emulator verification expects `tools-local/lemur-0.16.1/lemur.exe` and the distribution's support files. |

[VUEngine tools](https://github.com/VUEngine/VUEngine-Studio-Tools) · [MSYS2](https://www.msys2.org/) · [Invader](https://github.com/SnowyMouse/invader) · [FFmpeg](https://ffmpeg.org/download.html) · [Blender](https://www.blender.org/download/) · [Lemur](https://git.virtual-boy.com/PVB/lemur/releases)

## Local inputs and output

Open `Install Halo Virtual Boy.pyw`. Select your own extracted Xbox and retail PC map folders. For fresh generation, enable the fresh private asset bake and configure the converter tools. A matching PC campaign folder supplying `a50.map`, `bitmaps.map` and `sounds.map` is also required for that path. The normalized PC folder can be left blank to convert the selected retail PC data locally. An existing matching bake and normalized caches can also be selected.

The GUI offers the eight 4 MiB HyperFlash32 packs, the separate 16 MiB all-map build, and the existing texture and navigation test configurations. Generated data and ROMs are local outputs in ignored folders. Cartridge labels require separately supplied local artwork. External programs and backup files are user-supplied inputs.

## Snapshot validation

The current functional playtest covers all 19 maps, ten handheld weapons and all six Xbox/PC multiplayer vehicle roles. It includes source-backed mounted cameras, primary/secondary vehicle weapons, Rocket Warthog chamber timing, real contact damage, directional bot animation, muzzle/impact effects, grenades, reload sounds and native multikill announcements. Runtime media are generated from the selected local sources; no sprites, map payloads, sound files or ROMs are bundled.

The shipping game/engine/importer source was frozen for 47 exact-ROM emulator checks across the eight cartridge bundles and the separate 16 MiB all-map image. Independent native checks covered all six vehicle roles, 21 weapon/reload/grenade audio conditions, HUD/stereo boundaries, source contact rules and paired emulated Link. Original source audio and generated headers were checked against the linked ROM. Physical console and cable testing remain separate.

The ordinary validated-bake build and a complete fresh private asset-generation run produced byte-identical ROMs on the first frozen source. The updated shipping CLI then rebuilt its exact tested all-map ROM from that new bake, including the indexed navigation and contact metadata. All 168 required conversion recipe/metadata files are included. Five defaults have portable local input locations; explicit installer/environment input paths retain their tested behavior.

The ROM-only navigation index preserves original navigation IDs, tie behavior and game states. It reduced the 19-map simulation test by 13.8% overall and Death Island's measured simulation by 42.7%. This does **not** establish smooth rendering: long outdoor views remain slow. Local timer recovery now preserves ordinary elapsed simulation through 2.5-second render stalls; visual animation and sound dispatch remain limited by rendering and catch-up. Emulated Link keeps its prior one-second recovery policy.

Every pack needs the selected Xbox Battle Creek and Blood Gulch sources plus normalized PC Danger Canyon and Death Island for shared weapons, cameras, contact rules and audio. Retail PC `ui.map`, `bitmaps.map`, `sounds.map` and `dangercanyon.map` are required even for a small Xbox pack. The installer now checks these dependencies before conversion. Shared teleporter art uses the complete Battle Creek donor, including in the Gephyrophobia-only pack.

The GUI accepts a typed build result confined to its local output tree. Builder and verification paths reject redirected Windows junctions and traversal. Thirteen targeted checks passed. Source packaging checks cover the actual tracked files, their hashes, common secret patterns and media signatures; selected GBA recipes and external executables must still be trusted.

Bundled CC0 cache readers retain their license and origin notice under `dependencies/gba-tools/tools/bake/cc0`. External tools retain their own upstream notices and terms. The repository contains source and conversion recipes, and requires the player's own source files. Source line endings are preserved so the source manifest and build IDs retain exact bytes.
