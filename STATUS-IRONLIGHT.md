# Ironlight status

Measured November 6, 2026. Every speed below comes from Lemur v0.16.1. **Nothing has run on a real Virtual Boy.**

## Why this isn't the Halo port

The request was a Halo Virtual Boy game using the Jon Space Ring pack. The pack's `aliases.json` maps every arena, weapon and vehicle to Halo: Combat Evolved (`beavercreek` to `arena_01`, `needler` to `w05`, `warthog` to `v01`), and the GBA project's notes call that content retail-derived, so it was left out. Ironlight is an original game on the same engine instead. If you'd like different scope, that's a decision for you.

## No Unreal project

The owner confirmed this: the project must not use Unreal Engine. The game is C for the Virtual Boy, and its build is `tools/build_game.sh`. Craft Anything's project record still lists Unreal Engine as the stack, so its build check reports a missing Unreal project. That failure is expected and doesn't mean the ROM failed to build.

To carry on without that check: once the current build stops, mark the build as done in Craft Anything (its `project_build_finish` action). That sets the project to Ready and keeps all the work, and a new message continues from there. To play, open `build/game/ironlight.vb` in Lemur, and rebuild any time with `sh tools/build_game.sh`.

## Build and run

```sh
sh tools/build_game.sh          # ROM: build/game/ironlight.vb, PC test build beside it
python tools/lemur_play.py      # plays the ROM through its menus and reports timing
python tools/lemur_sweep.py 12  # the same across all 19 arenas
sh tools/host_test.sh && sh tools/controls.sh
```

## Measured results

Real ROM in Lemur, walking, turning and firing with three bots active.

| Arena | FPS | Worst frame | Frames at 15 FPS or better |
| --- | --- | --- | --- |
| Foundry | 17.11 | 100 ms | 78% |
| Causeway | 20.76 | 80 ms | 99% |
| Twin Spires | 18.77 | 60 ms | 100% |
| Sump | 15.36 | 100 ms | 65% |
| Cloister | 17.19 | 80 ms | 84% |
| Gantry | 17.03 | 100 ms | 70% |
| Quarry | 19.52 | 80 ms | 98% |
| Relay Field | 17.69 | 80 ms | 74% |
| Dynamo | 18.61 | 80 ms | 78% |
| Bulkhead | 19.68 | 80 ms | 85% |
| Ziggurat | 18.69 | 80 ms | 86% |
| Spillway | 21.10 | 60 ms | 100% |
| Lattice | 19.97 | 80 ms | 90% |
| Hangar | 17.02 | 80 ms | 68% |
| Terrace | 20.18 | 60 ms | 100% |
| Crosswind | 22.18 | 60 ms | 100% |
| Bastion | 20.27 | 80 ms | 91% |
| Underpass | 20.93 | 80 ms | 98% |
| Summit | 18.05 | 80 ms | 85% |

Each run lasted 12 seconds on one scripted path, so a real match may see heavier views. The average is inside the 15-30 FPS target in every arena, but frames are uneven and slow ones do drop to 10 FPS. Frame times step in 20 ms units because flips wait for the 50 Hz display.

Renderer against the float reference, 40 images: worst mismatch 0.243% (limit 0.50%). Controls: occlusion off is byte-identical; reversed BSP order detected at 36.3%; span tracking disabled detected at 67.9%.

Self-test, PC build, 12 of 12 steps pass: move, act, hud, combat, arenas (19 of 19), lockstep, vehicle, melee, zone, beacon, wheel, weapons (10 of 10).

The arena table above predates the quick wheel change. Only Foundry was re-measured afterwards, at 17.46 FPS over 20 seconds. The renderer wasn't touched, so its reference results still apply.

## Decompile results

- `mGBA.exe` is the emulator and holds no game rules. See MECHANICS.md for the functions read.
- The GBA game's quick wheel was used: `radial_input` at 0x08019658. The decompiler and disassembler returned nothing for this Thumb code and Ghidra wouldn't start, so its constants 4 and 7 were confirmed by decoding compare instructions directly.
- The GBA game's combat and movement functions were not decompiled or used. Its source says those values come from Halo's weapon tags and biped data.
- All other numbers in MECHANICS.md remain Ironlight's own design, not recovered values.

## Feature state

| Feature | Coded | PC self-test | Lemur | Hardware |
| --- | --- | --- | --- | --- |
| Full 3D BSP stereo rendering | yes | yes | yes | no |
| 19 arenas | yes | yes | yes | no |
| Walk, look, jump, collision | yes | yes | walking and turning | no |
| 10 weapons, reloads | yes | yes | sidearm only | no |
| Melee, blocked by walls | yes | yes | no | no |
| Frag and cling mine grenades | yes | no | no | no |
| Shields, health, death, respawn | yes | yes | yes | no |
| Bots | yes | yes | yes | no |
| Team Slayer | yes | yes | yes | no |
| Hold the Zone, Beacon Run | yes | yes | no | no |
| Vehicles, driven by a person | yes | one (skimmer) | no | no |
| Quick wheel | yes | yes | no | no |
| Menus, saved settings | yes | no | menus yes, saving no | no |
| Sound and music | yes | no | runs, never heard | no |
| Linked play | yes | determinism only | no | no |

## Known gaps

- **Linked play is unproven.** Only the determinism it relies on is tested. The link port code hasn't run between two machines or two emulators, and its register use comes from memory of the hardware rather than a test.
- **Sound hasn't been listened to.** It runs without crashing, but nobody has heard it, so levels and pitches may be wrong.
- **Bots don't drive.** A bot that ends up in a vehicle steps straight out.
- **Sentries and crawlers untested.** Of the five vehicle types only the skimmer has a test.
- **The picture is flat shaded.** There are no textures, so walls rely on shade and dither.
- **The world draws 192 columns wide**, each shown twice. The HUD and weapon use the full 384.
- **Vehicle sets and respawn choices** from the original checklist aren't in the menu; vehicles are simply on or off.
- **Flashlight** toggles a flag but doesn't change the picture.
- **The column table is still flat**, and the buffer flip is only observed in Lemur. Either could misbehave on hardware.
- **Lemur doesn't appear to model fetch speed by memory location**, since moving the renderer to work RAM changed nothing. Real hardware may run slower or faster than these figures.

## Leftover files

`tools/patch_*.py` are historical one-off edit scripts that have already been applied and should not be re-run.
