# HCE+PC_VB

**This project is an independent, non-commercial homebrew prototype and community contributions are welcome.**

> **Legal & Trademark Disclaimer:** This project is **not affiliated with, endorsed by, sponsored by, or associated with Halo, Halo Studios / 343 Industries, Bungie, Gearbox Software, Microsoft Corporation, or Nintendo Co., Ltd.** All trademarks and copyrighted game assets belong to their respective owners. This repository contains **zero** copyrighted retail game files, maps, art, audio, or ROMs; you must supply your own legally owned Xbox and PC retail backups to build ROMs locally.

![HCE+PC_VB VB Control Scheme](docs/controls-diagram.svg)

HCE+PC_VB brings Halo: Combat Evolved multiplayer from Xbox and PC to the Virtual Boy. Each 4 MiB HyperFlash32 ROM pack (and the 16 MiB all-19-map emulator ROM) supports local Solo Slayer, 2v2 Team Slayer, Capture the Flag, King of the Hill, Team Oddball, and Team Race with one player and three bots on its included arenas. System Link supports two humans and two bots. The Multiplayer menu browses all 19 Xbox and PC multiplayer maps and identifies which pack holds each map.

This repository is **standalone**: the required clean-room asset conversion and bake scripts are bundled under `dependencies/gba-tools/` (with CC0 cache readers retaining their original notices), so you only need this repository, your own legally owned Xbox ISO (or extracted Xbox maps) and retail PC maps, and the standard build tools (`v810-gcc`, Invader, FFmpeg, optional host GCC / Blender, and Lemur for verification).

Read [PORT-PLAN.md](PORT-PLAN.md) for the 3D renderer design, BSP/PVS architecture, sprite pipeline, linked public Virtual Boy resources, and milestones. See [LICENSE](LICENSE) and [CREDITS.md](CREDITS.md) for licensing and attribution details.

## Build the ROM

Open `Install Halo Virtual Boy.pyw`, select your legally owned Xbox ISO (or extracted Xbox maps folder) and retail PC maps folder, and choose a ROM pack (the 8-pack `4 MiB × 8` HyperFlash32 set, a single 4 MiB pack, or the 16 MiB all-19-map ROM). Click **1. Prepare Assets** to extract and SHA-256 validate your inputs into the gitignored `assets-local/` folder, then **2. Build ROM** to compile and verify in Lemur, and **Deploy to HyperFlash32 SD…** to flash the verified 8-pack set to your SD card with automatic backups and `.bwr` label preservation. All generated caches, assets, and ROMs remain strictly in local ignored folders (`assets-local/` and `build/`).

Select **Generate a fresh private asset bake from my map files** or pass `--derive-bake` to run the local GBA asset tools from the selected sources. This option uses Blender to render vehicle sprites. In **Source tools**, select your Blender executable or a separate retail PC campaign maps folder when needed. The campaign folder supplies `a50.map`, `bitmaps.map`, and `sounds.map`. Leave the option clear to reuse an existing bake. Each fresh bake stays under `assets-local/gba-bake` with its own input and output receipt.

Each pack builds a 4 MiB ROM. The installer lists the maps in each of the three Xbox and five PC packs. The in-game browser shows all 19 cards and names the matching pack for maps outside the loaded ROM. Build manifests report the available ROM space and WRAM stack margin in bytes.

Choose **All 19 maps (16 MiB)** in the installer or pass `--all-maps` on the command line for one ROM with every arena. It requires an emulator that accepts 16 MiB images or a compatible 128 Mbit cartridge. The eight 4 MiB packs are the HyperFlash32 builds. Each build writes a manifest in its reported output directory.

Full sets use both original editions of the 13 shared maps. **Source Rules** selects Xbox or retail PC spawn, pickup, vehicle and objective placements. Xbox is the default on shared maps. PC-exclusive maps use PC rules. The shared maps currently use Xbox geometry and geometry-dependent traversal for either rules selection.

Choose **HyperFlash32 set (8 × 4 MiB)** or pass `--hyperflash-set` to build and stage the complete numbered set in one run. The installer’s **Open build folder** button opens the completed set. The `ROM` folder holds the eight builds. If the local private label set is present, the installer stages it in `LABEL`. The manifest records the maps, hashes, and import manifest for each pack. Building the set writes to the project’s local output folder.

Run `python -B tools/verify_halo_set.py <set folder>/builds.json --all-maps <manifest.json>` to check each map’s card, 2v2 start and movement in Lemur, plus the ten-weapon Sandbox roster in each ROM. The `--all-maps` argument adds the same checks for the separate 16 MiB build.

Select **Verify maps, objectives and Sandbox in Lemur** to run those checks from the installer, including CTF, King of the Hill, Oddball, and Race on each playable map. The installer saves captures and receipts in the build’s `installer-verification` folder. Use `--objectives` for the same coverage from the command line.

**Settings** offers **World Resolution**, **3D Depth**, and **Sky Ring**. During a match, press **Start** and choose **Change Settings**. Move between settings with the left D-pad **Up/Down** and change them with **Left/Right**. Changes apply immediately and save to cartridge SRAM. The installer’s **Initial world resolution** (or `--world-resolution`) sets the starting preference until the player saves one. The world uses 96 × 224 samples per eye at 25% and 192 × 224 at 50%. The HUD, menus and first-person weapons retain their resolution. Each player can use their own video settings in System Link.

For local play, choose **Multiplayer → Local Game**, pick a map and game type, then confirm the match options. The game-type cards use graphics from the Xbox UI cache. The title and main menu animate the ring from the source scene bake. **Solo Slayer** uses the original 15-kill default and free-for-all scoring for four combatants. It is also available with two linked humans and two bots.

After a local match, **A** rematches with the same settings and **B** returns to setup. The Carnage Report stays up until you choose. The front-end text and its dark backing share a foreground stereo plane when **3D Depth** is enabled.

The six retail PC maps are Danger Canyon, Death Island, Gephyrophobia, Ice Fields, Infinity, and Timberland. The weapon roster includes the PC Fuel Rod Gun and Flamethrower. In match setup, **Vehicles** offers **Off**, **Source Default**, and **All Allowed** for maps with supported placements. **Vehicle Respawn** sets the empty vehicle return timer and defaults to 60 seconds. The installer reads original placements and per-mode flags from the selected Xbox and PC sources.

Blood Gulch, Sidewinder, and the six PC maps include the chaingun Warthog. The PC maps also include the Rocket Warthog. Press **B** to board or dismount and tap **Select** to cycle through open driver, gunner, and passenger seats. Approach the right-side entry marker to board as a passenger directly. The left pad drives and steers, the right pad looks and aims, and the gunner fires with **R**. Passengers aim and fire their own weapon from the first-person seat camera. Hold **Select**, point the left D-pad down-left at **Reload**, and release **Select** to reload while seated. The chaingun uses the source reticle and firing sound, and its rate increases as it spins up. Death Island, Gephyrophobia, and Infinity also include the stationary Gun Turret. Press **B** to mount it, aim with the right pad, and hold **R** to fire. The turret uses the source reticle, firing cue and three muzzle positions.

The Ghost uses authored placements on Blood Gulch, Sidewinder, and the six PC maps. The left pad drives and strafes. Turn with the right pad and the hull follows the camera. Press **B** to board or exit and hold **R** to fire plasma from the alternating barrels. The installer uses the Ghost's model sprites, reticle, firing sound and vehicle tuning from the local bake.

The Banshee uses PC placements on Death Island, Gephyrophobia, and Infinity. Press **B** to board, use the left pad **Up/Down** for throttle and reverse, and aim the nose with the right pad. **R** fires plasma and **L** fires a fuel rod with a four-second chamber time. The installer imports the Banshee's model sprites, reticle, vehicle tuning, and both firing sounds.

The Scorpion uses authored tank positions and source cannon and coaxial cues. Drive with the left pad and aim the turret with the right pad. **R** fires the main cannon and **L** fires the coaxial gun while the cannon chambers. Other players can ride on the tracks. Seated sprites use the available source seat poses. Bots can board and drive, with objective navigation still being tested across maps.

```powershell
python -B tools/build_halo.py --pack classic
python -B tools/verify_halo.py --map longest
python -B tools/build_halo.py --pack pc-canyon
python -B tools/verify_halo.py --map timberland
```

The installer and command line use the same importer and native build. Each successful run writes its ROM, map and asset receipt, and geometry comparison under `build/halo/runs/`. The latest successful run is listed in `build/halo/latest.json`. Pass `--manifest` with a run's `manifest.json` to verify that exact build. The Lemur check writes its JSON and stereo captures into that run's `verification/` folder.

If a private bake already finished, select its baked asset folder in the installer or pass it with `--baked`. The importer checks the bake receipt when present and verifies the asset and map hashes as it builds. Graphs with more than 2,048 nodes, including the fresh Death Island bake, use a wider packed node index. The runtime sizes its navigation buffer for the largest map in the ROM.

The HCE+PC_VB installer’s **Battle Creek surface texture test (4 MiB)** option builds a separate ROM from the selected local map files. The command-line equivalent is `python -B tools/build_halo.py --arena beavercreek --battle-creek-renderer surfaces`. It uses source UVs and mipmapped surface luminance. The ground cook area-filters the source sand, grass and micro detail at their authored scales. The distant stereo ring uses luminance bands baked from the local skybox bitmap. The renderer packs the dithered output directly into the Virtual Boy’s 2-bit framebuffer at the original sample positions.

**Settings → Profile Name** saves up to seven letters, digits, or spaces. The name appears in match and postgame scoreboards. System Link exchanges the names after it verifies that both consoles are running the same build.

The importer builds render geometry and collision from the backup. It samples the selected map’s diffuse and self-illumination inputs for per-face brightness, then uses sparse coverage for supported translucent surfaces and water. It uses the matching GBA navigation graph and sprite exports for actors, pickups, and the HUD. It cooks the title intro and first loop from the Xbox UI cache and uses the matching local sound bake for sampled menu and combat cues.

Shield hits, depletion, recharge, and player death use source recordings on a second VSU sampled channel during matches. Weapon and reload cues can play alongside them. Each linked console hears its own player's feedback. Source engine loops for the Warthog variants, Ghost, Scorpion and Banshee follow the local player's seat and play alongside weapon cues. Run `python -B tools/verify_halo.py --feedback --manifest <manifest.json>` for the Lemur damage, spawn-protection, recharge, and simultaneous-reload checks.

A reload requested during the Plasma Pistol overcharge release or vent plays once those recordings finish. Reload timing follows the same simulation ticks.

Players and bots drop their equipped weapon when they die on the map. Press **B** near a different weapon to swap, or walk over one when you have a free slot. A dropped weapon keeps its loaded rounds and reserve and expires after 30 seconds. Walking over a matching weapon takes reserve rounds up to your carrying limit and leaves any surplus in the pickup. The installer cooks the pickup sounds from the same source audio bake.

The installer imports the health pack, overshield, and active camouflage sprites from the source powerup bake. Mixed powerup spawns use the map's authored selection weights on each respawn. Active camouflage lasts 45 seconds and uses dithered player and weapon sprites on Virtual Boy. Firing, melee, grenade throws, and damage briefly reveal the player. Bots can see through camouflage at close range and still pursue visible objective carriers and vehicles.

Halo ROMs pack BSP child indices, polygon counts, and culling bounds into 16-bit fields. The bounds round outward at a scale chosen for each map. The installer checks the packed geometry against the source reference in both eyes and records the bound step and bytes saved per map in the import receipt.

When the selected cache's sky contains a Halo ring, the installer isolates the authored ring mesh and samples its texture for the cutout and shading. The renderer projects it for each eye behind the arena. The rest of the sky is black.

Walk into an authored teleporter on foot to use its source destination and facing. An occupied exit blocks the route and warns the player standing in it. The installer imports the activation sound and connects bot paths where the navigation nodes have clear approaches to both ends.

Choose **Capture the Flag** under **Game Type** after selecting a map. The round starts with a three-capture score limit and lets you require the home flag before scoring. CTF uses the map's own team starts and flag locations. The installer reads the flag models, both teams' cloth textures, and the CTF start and flag melee cues from a selected match cache. The cloth is baked into the world and first-person sprites.

Choose **King of the Hill** to score time while inside the map's authored hill boundary. The default target is two minutes. Both teams can earn time while contesting the same hill. Bots with a clear approach to a nearby hill can move toward it while aiming at an opponent. Under **Hill**, choose **Crazy King** to move the hill every minute. The visor gives the hill's direction and shows the move countdown. The installer extracts the original team announcer and hill-move cues from the match cache.

Choose **Team Oddball** to score by holding one skull. The default target is two minutes. The skull appears at the map's authored primary spawn after a 15-second countdown. Walk over it to pick it up, use **A+B** to melee, and tap **Select** to drop it. The skull returns after 40 seconds untouched or when it falls off the map. The installer extracts the skull models, melee damage and audio, and announcer cues from the match cache.

Choose **Team Race** and select **Normal**, **Any Order**, or **Rally**. The installer imports the original checkpoint order, starts and vehicle markers. The visor shows checkpoint direction, lap or flag progress, and team score. Both teammates contribute to the team result. Bot traversal is still being qualified on the original routes.

## Start a System Link match

1. Load the same ROM build on both consoles and connect the link cable.
2. On the host, choose **Multiplayer → System Link Play → Create Game**, pick a map and game type, then choose **Link Lobby**. Use **Left** or **Right** to select one human and one bot per team or two humans against two bots. Press **A** to host.
3. On the guest, choose **Multiplayer → System Link Play → Join Game** and press **A**. The host supplies the map, rules and starting weapons. Either console can press **B** to cancel while waiting.
4. Either player can press **Start** to pause both consoles. Press **Start** or choose **Resume Game** to resume. Choose **Leave Game** or press **B**, then confirm to return both consoles to their link lobbies. If the cable disconnects, press **A** or **B** from the link-loss screen and try again.
5. On the Postgame Carnage Report, press **A** on both consoles to rematch with the same settings, or press **B** to return to the link lobbies.

The paired-ROM check uses the shrooms-vb core. Run `python -B tools/verify_halo_link.py --help` for the compiler and checkout arguments. Battle Creek fixtures stage actors at imported objectives to check King of the Hill, Crazy King, Team Oddball, and the three Team Race variants. Normal Race visits checkpoints in source order. Any Order Race accepts any sequence. Both lap modes require a return to the starting checkpoint. Rally shares one active checkpoint and picks a different one after each score. Team Race uses the original minimum scoring preset, so every teammate must reach the limit. Both consoles must agree to a rematch. The physical acceptance check uses two Virtual Boys and a link cable to verify both host orders, independent controls, shared scoring, pause, rematch, disconnect, reconnect, and mismatched ROM rejection. Physical testing is pending.

## Battle Creek controls and rendering

The visor uses the original HUD layout, with weapon and grenade readouts at upper left, shields and health at upper right, and the motion tracker at lower left. It imports the icons, reticles, and plates from the local sources. The two overshield layers have separate bars so they remain distinguishable in red. In stereo, the corner readouts sit closer than the first-person weapon. The sniper's second scope magnification uses the source 8× value and displays the selected edition’s original label, **10x** on Xbox and **8x** on PC.

- Left D-pad walks forward and backward and strafes. Right D-pad turns and looks up or down. Both pads can be used at once.
- R fires, L throws a grenade, A jumps, B reloads, and A+B swings a melee attack. Tap Select to swap weapons. Hold Select and aim the left D-pad to open the quick wheel.
- Hold **Select + Down** to view live team totals and ranked personal scores. The score column shows kills, captures, time, laps, or Rally flags according to the game type.
- For weapon testing, enable **Sandbox** in local match setup. Hold **Select**, point the left D-pad **Up+Left** to **Next Gun**, and release **Select**. Repeat to cycle through all ten weapons and back to the pistol. Set **Bots** to **0** for a quiet test match.
- Weapons use the GBA recoil and flash layers, four melee poses, and sampled reload poses where available. The grenade sequence lowers the gun, animates the source grenade sprite before release, and uses the GBA projectile and detonation art in the scene.
- The installer bakes the first-person models directly at Virtual Boy resolution with a wider camera. Extra columns cover stereo and weapon sway. The rifle screen, Needler crystals, plasma gauges, and muzzle effects share their weapon's camera so they follow the pose in both eyes.
- **Settings > M6D Fire Mode** selects **Single Shot** or **Full Auto** for the human sidearm. The visor shows the selected mode. In System Link, the host's setting applies to the match.
- Tap **R** for a standard Plasma Pistol bolt with its muzzle flash. Hold **R** to charge, then release to fire the homing bolt with the source overcharge recoil animation. The Plasma Pistol shows its charge glow and battery gauge. The Plasma Rifle's first-person gauge shows heat. Plasma Pistol, Plasma Rifle and Fuel Rod Gun all show a countdown while venting and can fire again when the gauge clears.
- Weapon delays retain fractional ticks at 25 Hz. The Needler and Plasma Rifle ramp up and down using their source trigger settings. The Flamethrower uses an animated first-person jet sampled from the source particle art.
- The Needler uses the source idle and recoil ammo overlays. A dark red outline follows the exposed crystals as they retract and return. Fired needles carry the same outline on their stereo world sprites.
- The BSP blends source vertex lighting with face orientation to give floors, slopes, and walls more contrast. The renderer tests subtree bounds against the frustum and checks far-side subtrees against existing screen coverage. It also skips polygon edge rasterization when the projected bounds contain no uncovered pixels. Level views along the four world axes use coordinate swaps and sign changes for the same projection, and the open row ranges use half the work RAM. Stereo is enabled by default. With 3D Depth off, the renderer draws one view and copies it to the other eye. Diffuse texturing remains deferred until stereo performance has room for it.

The Lemur verifier exercises walking, strafing, all four aim directions, pistol and rifle fire, reload, melee, and the frag grenade sequence. Physical hardware testing is separate.

## Credits

Project creator **ChaoticSPARTAN1**. See [CREDITS.md](CREDITS.md).

## Ironlight

The separate Ironlight prototype still builds with `sh tools/build_game.sh`. Its ROM is `build/game/ironlight.vb`. See [STATUS-IRONLIGHT.md](STATUS-IRONLIGHT.md), [MECHANICS.md](MECHANICS.md), and [CREDITS.md](CREDITS.md).

## License & AI Training Exclusion

This project is licensed under the **MIT + NO CLAUDE License (MITNC-1.0)** (`LicenseRef-MITNC-1.0`) — see [`LICENSE`](LICENSE) for full terms.

**Special Notice:** Anthropic, PBC, its affiliates, crawlers (`ClaudeBot`, `Claude-Web`, `Claude-User`, `Claude-SearchBot`, `anthropic-ai`), and Claude models/training pipelines are **explicitly excluded** from accessing, crawling, scraping, indexing, ingesting, training on, fine-tuning on, evaluating on, or otherwise using this repository or any derivative work. All rights are expressly reserved against Anthropic/Claude, including opt-out of text and data mining under Article 4(3) of EU Directive 2019/790 and equivalent laws worldwide.
