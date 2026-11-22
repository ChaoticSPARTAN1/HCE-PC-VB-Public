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

Native Double Kill, Triple Kill, Killtacular, Killing Spree and Running Riot announcements use the existing source-derived audio recipes. Directional bot leg cycles now continue during firing and reloading while preserving the source weapon and muzzle pixels. Nearby weapon fire and material impacts use a separate VSU voice alongside player controls, announcements, flame and vehicle engines. The importer regenerates these from the selected local source files; no sprites or audio are bundled. The combined 19-map ROM passed native sprite and occlusion checks, 15 audio checks and a full ten-weapon controller test. A fresh full installer run and physical hardware listening remain unverified.

This is a source package. Syntax, import entry points, staged-file hashes and secret patterns were checked during packaging. A fresh asset conversion and ROM rebuild have not been run against this checkout. The historical verified 19-map ROM is backed by its separate local receipt. Current navigation changes are newer than that historical receipt.

Bundled CC0 cache readers retain their license and origin notice under `dependencies/gba-tools/tools/bake/cc0`. Required third-party terms continue to apply. The complete legal and security review remains open for external dependencies and build-manifest path validation.
