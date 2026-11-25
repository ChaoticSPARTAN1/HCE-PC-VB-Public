# HCE+PC_VB Port Plan

# Goal and rendering approach

Build HCE+PC_VB with inexpensive **full 3D world geometry**, stereoscopic views, and GBA-derived first-person weapon and character sprites. **Battle Creek is the first scene and first playable map.** Build toward four combatants in 2v2 teams, including two linked human players and configurable bot teammates or opponents, then expand toward the existing Halo project scope once performance is measured.

**Proposed architecture:** fixed-point transforms, offline geometry simplification, conservative BSP/PVS/portal visibility, near-plane clipping, and a small polygon renderer with limited texturing. Full 3D must retain pitch, slopes, and overlapping geometry. A sector-only or Wolfenstein-style renderer would be a separate compromise requiring a decision. BSP reduces visibility work; it does not draw polygons.

Reuse the 32X source geometry, visibility preprocessing, and benchmark methodology where suitable. Its current status records BSP/portal rendering as pending, with BVH selection and rasterization still active. Treat any shared optimizations as hypotheses until measured on the V810.

Reuse the GBA sprite pipeline’s original model/animation inputs, alpha masks, and frame selection. Re-export for the VB brightness palette and graphics layout; use the latest accepted GBA content rather than its preserved older root bakes. Character billboards need depth-correct world occlusion and stereo placement; the weapon overlay needs a comfortable, stable depth.

**Mario 64 lead:** retain [Mochi64’s November 3 tweet](https://x.com/supermochi64/status/2117698747484565543) as inspiration. The post claims real 3D but does not identify a renderer, source repository, or exact emulator; stock-hardware performance remains unverified. A separate, older [Super Mario 32 experiment](https://www.platonicreactor.com/projects/super-mario-32/) uses an Overdrive cartridge for rendering and logic and describes prerecorded command playback in its video. Do not conflate the two projects.

# Reusable projects and resources

| Resource | Useful contribution | Limit or next check |
| --- | --- | --- |
| [DanB’s native VB Yeti3D demo](https://www.virtual-boy.com/forums/t/yeti3d-raycaster-finally-released/) | Closest full-3D lead: author confirms pitch, yaw, roll, and 3D movement; second release adds stereo. Describes V810 bitstring drawing. | Reduced detail, without textures, lighting, floors, or ceilings in the described renderer. Inspect archive contents and terms before adaptation. |
| [Yeti3D SDL source](https://github.com/klaussilveira/yeti3d-sdl) | GitHub reference for a portable software 3D engine with a history of console ports including 32X. Useful for comparison with our visibility/raster approach. | This is an SDL fork, not DanB’s VB port; its README records remaining bugs. Verify component licenses. |
| [Test Chamber](https://www.platonicreactor.com/projects/test-chamber/) | Strongest hardware-specific rendering reference: VIP draws textured floors/ceilings while CPU prepares wall lists, then copies walls. | Convex sectors constrain geometry. Use the published technique as research; no reusable engine source was established. |
| [VUEngine Core](https://github.com/VUEngine/VUEngine-Core) and [Showcase](https://github.com/VUEngine/VUEngine-Showcase) | MIT engine and learning project; stereo stages, sprites, wireframes, profiling, memory management, and audio. | “3D stages” does not establish an arbitrary textured polygon renderer. Compare its overhead with a custom renderer. Core flags libgccvb licensing separately. |
| [VUEngine Studio](https://github.com/VUEngine/VUEngine-Studio) | Development environment and asset workflow candidate. | Evaluate toolchain compatibility during bring-up before committing to it. |
| [libgccvb](https://github.com/VUEngine/libgccvb) and [barebone template](https://github.com/VUEngine/libgccvb-Barebone) | Minimal C hardware layer and starting project for a custom renderer. | Template is MIT; the library needs its own provenance/license check. |
| [Elrinth’s vbdoom](https://github.com/Elrinth/vbdoom) | First-person rendering and sprite conversion examples. | Author reports poor real-hardware speed and unfinished fixed-point work. Reference only until audited; no clear repository license identified. |
| [Lemur](https://git.virtual-boy.com/PVB/lemur/releases) and [Red Viper](https://github.com/skyfloogle/red-viper) | Desktop development and stereoscopic 3DS checks. | Test Chamber’s author recommends Lemur and reports support in Red Viper 1.3.0 onward. Emulator results do not establish stock-hardware frame rate. |

# Linked multiplayer and bots

**Required scope:** four combatant slots, two teams of two, and up to two human players connected through multiplayer link. Team setup must allow the two humans to cooperate or oppose each other, with bots filling the remaining slots.

| Team A | Team B |
| --- | --- |
| Human 1 + Human 2 | Bot 1 + Bot 2 |
| Human 1 + Bot 1 | Human 2 + Bot 2 |
| Human 1 + Bot 1 | Bot 2 + Bot 3 |

For two-human play, each linked device or emulator instance controls one human and renders that player's own stereoscopic view. Two eye images represent one player's view. Include team and slot assignment in match setup.

Link compatibility and performance remain implementation checks. Establish the supported transport, synchronization approach, and bandwidth budget early; measure the complete four-combatant match rather than a static scene or an isolated renderer.

# First prototype and decisions

1. **Bring up the target and link.** Compare a minimal C template with VUEngine; produce a native VB ROM with stereo geometry, input, and frame timing. Prove a two-instance link exchange early and establish the required hardware cable/adapter or emulator transport. Record compiler, emulator, and dependency revisions.

2. **Benchmark full 3D in Battle Creek.** Use identical Battle Creek camera paths for a Yeti-style software path and a custom BSP/portal path. Cover vertical geometry, near-plane crossings, and heavy occlusion. Measure both eyes, memory use, and worst-case frame time. Test VIP assistance only where it preserves the required geometry.

3. **Add Battle Creek presentation and gameplay.** Import source-grounded Battle Creek geometry, GBA-derived first-person weapon frames, and animated character billboards. Verify clipping, occlusion, brightness readability, stereo alignment, movement, collision, and bot navigation. Expand from the initial visual scene to a complete 2v2 match with spawning, combat, scoring, and respawning.

4. **Choose and validate the complete multiplayer path.** Measure the required team layouts with all four combatants active, including bot simulation, audio, link traffic, and each player's stereo view. Check shared match state, scoring, respawns, latency, and disconnect handling. Proposed initial goal: about 25 FPS per device for complete stereo gameplay; this is a target, not a result. Keep a 50 FPS stretch goal separate. Validate hardware link and emulator link separately before expanding content.

First decisions: stock Virtual Boy is the proposed baseline; exact desired emulator remains to be identified. Extra cartridge processing would be a separate target. Benchmark resolution, texture detail, stereo cost, and sprite workload before selecting an engine.

Status on November 4, 2026: planning and research only. Keep other Halo projects read-only. Record revision, file hashes, license/notice, and changes before copying code; keep owned-source media and generated game assets private.
