# vbe: Virtual Boy stereo BSP renderer

Content-neutral renderer for reuse across projects. It contains no game data. Levels are compiled from any OBJ mesh with convex, counter-clockwise faces.

## How it works

- **Front-to-back BSP walk with an exact per-column coverage mask.** Each pixel is written once, with no z-buffer. Coverage words map one to one onto framebuffer words, and fully covered words take a direct store.
- **Conservative occlusion culling.** BSP node boxes are tested against the still-open rows of each column.
- **Shared stereo work.** Vertices are transformed once in centre-camera space. The 1/z divide and screen y are shared by both eyes; only x differs. Convergence is left to the VIP world parallax.
- **Multiply-free clip tests.** The fixed 90 degree FOV makes the side planes |x| <= z. The vertical planes use the same test as a guard band, and the rasterizer clamps rows.
- **WRAM budget.** 38,200 bytes of static working memory out of 64KB. The level stays in ROM; a 1024-entry direct-mapped cache holds transformed vertices.

Flat shading only: seven levels, made from the four VIP shades plus dither. No textures yet.

## Testing

```bash
sh tools/host_test.sh
```

```bash
sh tools/controls.sh
```

`host_test.sh` renders 20 cameras in both eyes and compares each pixel with `tools/ref_compare.py`, a separate floating-point z-buffer render of the original unsplit mesh. `controls.sh` proves that comparison can fail. The scene comes from `tools/gen_testscene.py`, an abstract procedural fixture.

## Benchmark ROM

`build/v810/vbe-bench.vb` renders all 20 cameras, including framebuffer clear, and shows each frame. After the first pass it stores per-frame times in cartridge SRAM. Read a saved SRAM file with:

```bash
python tools/read_results.py path/to/saved.sram
```

To run it unattended in Lemur, with no input needed:

```bash
python tools/lemur_bench.py
```

This drives Lemur's GDB debug port, reads the SRAM timing record, samples the displayed framebuffers and writes `build/v810/lemur_results.json`.

## Emulator results (Lemur v0.16.1, 2026-11-06)

Both eyes plus framebuffer clear, on the 3,318-face procedural scene, 100us timer resolution.

| Measure | Result |
| --- | --- |
| Median frame | 534.0 ms (1.9 FPS) |
| Worst frame (camera 10, high wide view) | 2,674.9 ms (0.4 FPS) |
| Best frame (camera 6) | 117.5 ms (8.5 FPS) |
| V810 framebuffers vs. host frames | 60 samples, 32 distinct frames of 40, all exact, 0 unmatched |

The V810 build uses a different multiply path from the host, so the exact match checks that code. Eight of the 40 frames were not sampled.

## Host results (2026-11-05)

| Check | Result |
| --- | --- |
| Worst pixel mismatch, 40 images | 0.242% (limit 0.50%) |
| Occlusion off | Byte-identical frames |
| Control: BSP order reversed | Detected, 36.3% worst, 40 of 40 images over limit |
| Control: coverage test removed | Detected, 8.3% worst, 33 of 40 images over limit |
| Occlusion saving, summed over all cameras | 57.9% fewer polygons tested, 60.0% fewer vertex transforms |
| Vertex cache hit rate | 60.1% |
| BSP split factor | 3,318 source faces become 10,501 polygons (3.2x) |

Per stereo frame, both eyes: 1,177 polygons tested at the median and 8,473 at worst; 1,589 vertex transforms at the median and 11,952 at worst.

## Not established

- **No hardware result.** The timings below come from Lemur v0.16.1 only. Nothing has run on a real Virtual Boy.
- **Display setup is unchecked on hardware.** The ROM uses a flat column table, not a measured one.
- **Far from the 25 FPS target.** The median frame is about 13 times over the 40 ms budget. An earlier estimate that vertex transforms would take about 40% of the budget on a typical view was much too optimistic as a guide to total frame cost.
- **Split factor is unresolved.** Tuning the splitter score did not help. The next step is to keep heightfield terrain out of the plane-per-triangle path, then add PVS.
- **Scope.** PVS, portals, LOD, textures, sprites, link play and bots are not started.
