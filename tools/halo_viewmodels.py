"""Reproject the owned first-person models into the Virtual Boy viewport."""
import hashlib
import json
import math
from pathlib import Path
from statistics import mean


OVERSCAN = 4  # two pixels of stereo disparity and up to two pixels of sway
SCREEN = (384 + 2 * OVERSCAN, 224)
FOV = 82

# Move the camera back on the large models so the receiver, crystals, and
# fuel cells are visible while the grip and arms still leave the bottom edge.
OFFSETS = {
    "rocket launcher": dict(eye=(-.145, 0, .022), shift=(-12, 20)),
    "plasma_cannon": dict(eye=(-.145, 0, .022), shift=(-12, 20)),
    "plasma rifle": dict(eye=(-.085, 0, .018), shift=(0, 13)),
    "needler": dict(eye=(-.05, 0, .018), shift=(-5, 8)),
}


def bake(output, baked, xbox_cache, pc_cache):
    import bake_melee
    import bake_viewmodels as vm
    import common
    import halo
    import pixel
    import sources

    settings = vm.SCREEN, vm.SS, vm.FOV_V, vm.VIEW_OFFSET
    old_out, old_lookup = common.OUT, sources.cache_path
    old_caches = common._CACHES.copy()
    originals = {"beavercreek": xbox_cache, "dangercanyon": pc_cache}
    common.OUT = output
    common._CACHES.clear()
    sources.cache_path = originals.__getitem__
    vm.SCREEN, vm.SS = SCREEN, 2
    vm.FOV_V = 2 * math.atan(SCREEN[1] / SCREEN[0] * math.tan(math.radians(FOV / 2)))
    vm.VIEW_OFFSET = {stem: OFFSETS.get(stem, dict(shift=(0, 8))) for _, stem in common.WEAPONS}
    try:
        for name, stem in common.WEAPONS:
            with common.Timer(f"Virtual Boy viewmodel {name}"):
                source = vm.bake_weapon(common.weapon_cache(stem), name, stem)
                fire_index = audit_peak_recoil(vm, common, halo, pixel, name, stem, source)
                source["arm_masks"] = bake_arm_masks(vm, common, halo, pixel, name, stem, fire_index)
                source["camera"].update(horizontal_fov_degrees=FOV,
                                        eye=vm.VIEW_OFFSET[stem].get("eye", (0, 0, 0)),
                                        shift=vm.VIEW_OFFSET[stem]["shift"])
                common.write_json(f"weapons/{name}_source.json", source)
        plasma_release = plasma_pistol_effects(vm, common, halo, pixel)
        flame = flamethrower_effect(baked, vm, common, pixel)
        bake_melee.main()
        reload_sources = bake_reloads(baked, vm, common, halo, pixel)
        throw_sources = bake_throws(vm, common, halo, pixel)
        throw_body = bake_throw_body(common, pixel)
        # The shared rifle display baker projects using the supplied camera
        # but reports the GBA canvas size in its metadata.
        ar_meta = output / "weapons/assault_rifle_screen.json"
        info = json.loads(ar_meta.read_text(encoding="utf-8"))
        info["screen"] = list(SCREEN)
        common.write_json("weapons/assault_rifle_screen.json", info)
        return dict(source="owned first-person models and animation graphs", canvas=SCREEN,
                    horizontal_fov_degrees=FOV, overscan_x=OVERSCAN,
                    offsets=vm.VIEW_OFFSET, arm_masks=True, reload_sources=reload_sources,
                    throw_sources=throw_sources, throw_body=throw_body,
                    plasma_pistol_effects=plasma_release, flamethrower_effect=flame)
    finally:
        vm.SCREEN, vm.SS, vm.FOV_V, vm.VIEW_OFFSET = settings
        common.OUT, sources.cache_path = old_out, old_lookup
        common._CACHES.clear()
        common._CACHES.update(old_caches)


def audit_peak_recoil(vm, common, halo, pixel, name, stem, source):
    """Verify the baked fire pose uses a real peak-recoil antr keyframe.

    If a weapon has a distinct fire animation clip in its antr graph and the
    default formula landed on a near-idle frame (e.g. fuel rod frame 1 vs peak
    frame 3), rebake the fire pose and muzzle flash at the true peak frame.
    """
    from PIL import Image
    import viewmodel_palette

    fire_clip = common.FIRE_CLIPS[stem]
    cur_index = int(source.get("fire_frame", 0))
    if fire_clip == "first-person idle":
        source["recoil_audit"] = dict(fire_clip=fire_clip, fire_frame=0,
                                      peak_frame=0, has_fire_clip=False, rebaked_peak=False)
        return 0

    cache = common.weapon_cache(stem)
    _, model, graph = common.weapon_fp(cache, stem)
    idle = cache.clip(graph, "first-person idle")
    fire = cache.clip(graph, fire_clip)
    gnodes = cache.graph_nodes(graph)
    base_pts = [halo.transform_point(m, (0.0, 0.0, 0.0)) for m in halo.hierarchy(gnodes, idle.frame(0))]
    peak_index, peak_d, cur_d = cur_index, 0.0, 0.0
    for fi in range(fire.count):
        fw = halo.hierarchy(gnodes, fire.frame(fi))
        d = sum(math.dist(halo.transform_point(m, (0.0, 0.0, 0.0)), bp) for m, bp in zip(fw, base_pts))
        if fi == cur_index:
            cur_d = d
        if d > peak_d:
            peak_d, peak_index = d, fi

    rebaked = False
    fire_index = cur_index
    overlay_weapons = {"assault_rifle", "plasma_rifle", "plasma_pistol", "needler"}
    if (name not in overlay_weapons and (cur_index == 0 or (peak_d > 0.05 and cur_d < 0.5 * peak_d))
            and peak_index != cur_index):
        vm.set_view_stem(stem)
        parts = cache.model(model.name, material_reader=vm.fp_material_reader)
        if stem == "assault rifle":
            parts = vm.ar_screen.static_parts(parts)
        spill = vm.NO_SPILL if stem == "needler" else 0.3
        cam, f_idle = vm.render_screen(vm.posed_frame(cache, model, graph, parts, idle, 0), spill)
        _, f_fire = vm.render_screen(vm.posed_frame(cache, model, graph, parts, fire, peak_index), spill)
        im_idle, k_idle = vm.downsample_keys(f_idle)
        im_fire, k_fire = vm.downsample_keys(f_fire)
        # Re-align the muzzle flash to the peak-recoil frame's primary trigger marker.
        mf = vm.marker_frame(cache, model, graph, fire, peak_index, "primary trigger")
        flash = vm.blank_layer()
        if mf:
            flash = vm.muzzle.composite(
                flash, cache, stem, mf[0], mf[1], cam, vm.SS, first_person=True,
                marker_matrix=vm.marker_matrix(cache, model, graph, fire, peak_index, "primary trigger"))
        vm.save_layer(flash, f"weapons/{name}_flash.png")
        quantised, pal = viewmodel_palette.quantise(
            [im_idle, im_fire], 15, vm.TEAM_KEYS, [k_idle, k_fire],
            source.get("source_color_anchors") or ())
        idle_rel, fire_rel = f"weapons/{name}.png", f"weapons/{name}_fire.png"
        pixel.save(quantised[0], common.out_path(idle_rel))
        pixel.save(quantised[1], common.out_path(fire_rel))
        mask_receipts = {}
        for rel, src_im, keys in ((idle_rel, im_idle, k_idle), (fire_rel, im_fire, k_fire)):
            src_alpha = src_im.convert("RGBA").tobytes()[3::4]
            source_mask = bytes(bool(k and a) for k, a in zip(keys, src_alpha))
            with Image.open(common.out_path(rel)) as saved:
                raw = saved.convert("RGBA").tobytes()
            output_mask = bytes(
                bool(raw[i + 3] and (raw[i], raw[i + 1], raw[i + 2]) in vm.TEAM_KEYS)
                for i in range(0, len(raw), 4)
            )
            if source_mask != output_mask:
                raise ValueError("First-person armor mask changed during peak recoil rebake: " + rel)
            mask_receipts[Path(rel).name] = hashlib.sha256(source_mask).hexdigest()
        fire_index = peak_index
        cur_d = peak_d
        rebaked = True
        source["fire_frame"] = fire_index
        source["palette"] = len(pal)
        source["visible_armor_pixels"] = [sum(bool(k) for k in k_idle), sum(bool(k) for k in k_fire)]
        source["source_armor_masks_sha256"].update(mask_receipts)
        source["outputs_sha256"].update({
            Path(rel).name: hashlib.sha256(common.out_path(rel).read_bytes()).hexdigest()
            for rel in (idle_rel, fire_rel)
        })

    source["recoil_audit"] = dict(
        fire_clip=fire_clip, fire_frame=fire_index, peak_frame=peak_index,
        displacement=round(cur_d, 4), peak_displacement=round(peak_d, 4),
        has_fire_clip=True, rebaked_peak=rebaked,
    )
    return fire_index


def bake_arm_masks(vm, common, halo, pixel, name, stem, fire_index):
    """Extract strict 1-bit arm-only masks (white=255 ONLY on Spartan hands/forearms,
    ZERO weapon pixels) for both idle and fire/recoil poses at SCREEN (392x224)."""
    from PIL import Image

    cache = common.weapon_cache(stem)
    _, model, graph = common.weapon_fp(cache, stem)
    parts = cache.model(model.name, material_reader=vm.fp_material_reader)
    if stem == "assault rifle":
        parts = vm.ar_screen.static_parts(parts)
    vm.set_view_stem(stem)
    idle = cache.clip(graph, "first-person idle")
    fire = cache.clip(graph, common.FIRE_CLIPS[stem])
    overlays = ()
    if stem == "needler":
        ov = cache.clip(graph, "first-person ammunition")
        overlays = [(ov, ov.count - 1)]

    w, h = SCREEN
    ss = vm.SS
    min_hand_hits = (ss * ss + 1) // 2
    counts = {}
    poses = (
        ("idle", idle, 0, f"weapons/{name}.png", f"weapons/{name}_arm_mask.png"),
        ("fire", fire, fire_index, f"weapons/{name}_fire.png", f"weapons/{name}_fire_arm_mask.png"),
    )
    for label, clip, index, pose_rel, mask_rel in poses:
        w_posed = halo.skin_parts(parts, halo.posed_matrices(cache, model, graph, clip, index, overlays=overlays))
        h_posed = vm.fp_hands.build_hands(cache, graph, clip, index, overlays=overlays)
        w_clean = [dict(p, material=dict(p["material"], key=0, team_mask=None)) for p in w_posed]
        h_clean = [dict(p, material=dict(p["material"], key=1, team_mask=None)) for p in h_posed]
        _, frame = vm.render_screen(w_clean + h_clean, spill=vm.NO_SPILL)

        with Image.open(common.out_path(pose_rel)) as saved:
            if saved.size != SCREEN:
                raise ValueError(f"Unexpected viewmodel dimensions for {pose_rel}: {saved.size}")
            saved_rgba = saved.convert("RGBA").tobytes()

        mask = bytearray(w * h)
        arm_pixels = 0
        frame_a = frame.a
        frame_k = frame.key
        fw = frame.w
        for y in range(h):
            y_base = y * w
            for x in range(w):
                pix_idx = y_base + x
                if saved_rgba[pix_idx * 4 + 3] < 128:
                    continue
                hand_hits = 0
                weapon_hits = 0
                for dy in range(ss):
                    row = (y * ss + dy) * fw + x * ss
                    for dx in range(ss):
                        si = row + dx
                        if frame_a[si] > 0.0:
                            if frame_k[si] == 1:
                                hand_hits += 1
                            else:
                                weapon_hits += 1
                # Strictly armored hands/forearms with ZERO weapon subpixels.
                if weapon_hits == 0 and hand_hits >= min_hand_hits:
                    mask[pix_idx] = 255
                    arm_pixels += 1
        out_img = Image.frombytes("L", SCREEN, bytes(mask))
        pixel.save(out_img, common.out_path(mask_rel))
        counts[f"{label}_pixels"] = arm_pixels
    return counts


def trigger_effect(cache, trigger):
    entry, = cache.block(trigger + cache.fields("WeaponTrigger")["firing effects"],
                         "WeaponTriggerFiringEffect", 16)
    return cache.dependency(entry + cache.fields("WeaponTriggerFiringEffect")["firing effect"], "effe")


def effect_particles(cache, effect):
    for event in cache.block(effect.address + cache.fields("Effect")["events"], "EffectEvent", 32):
        yield from cache.block(event + cache.fields("EffectEvent")["particles"], "EffectParticle", 128)


def muzzle_layers(cache, effect, first_person, prefixes):
    """Resolve the active source particles for this camera and firing effect."""
    layers = []
    excluded = 2 if first_person else 1
    for row in effect_particles(cache, effect):
        read = lambda field, fmt: cache.value(row, "EffectParticle", field, fmt)
        particle = cache.dependency(row + cache.fields("EffectParticle")["particle type"], "part")
        if not particle or read("create", "<H") == (excluded,) or read("count", "<2h")[1] <= 0:
            continue
        name = particle.name.rsplit("\\", 1)[-1]
        if not name.startswith(prefixes):
            continue
        first, count = cache.value(particle.address, "Particle", "first sequence index", "<2h")
        orient, = cache.value(particle.address, "Particle", "orientation", "<H")
        alpha, *rgb = read("tint lower bound", "<4f")
        layers.append(dict(part=name, seq=first + len(layers) % max(1, count),
                           orient=("screen", "parallel", "perpendicular")[orient],
                           r=mean(read("radius", "<2f")), tint=rgb, gain=alpha,
                           offset=read("relative offset", "<3f"), direction=read("relative direction vector", "<3f")))
    return layers


def plasma_pistol_effects(vm, common, halo, pixel):
    stem = "plasma pistol"
    cache = common.weapon_cache(stem)
    weapon, model, graph = common.weapon_fp(cache, stem)
    vm.set_view_stem(stem)
    triggers = cache.block(weapon.address + cache.fields("Weapon")["triggers"], "WeaponTrigger", 8)

    primary, charged = [trigger_effect(cache, trigger) for trigger in triggers]
    layers = muzzle_layers(cache, primary, True, ("flash c generic",))
    if not layers or any(effect_particles(cache, charged)):
        raise ValueError("Unexpected plasma pistol source muzzle emitters")
    # The backward side emitters project away from the barrel in the VB
    # camera. Keep the forward layers, including the central screen flash.
    omitted = [layer for layer in layers if layer["direction"][0] <= 0]
    layers = [layer for layer in layers if layer["direction"][0] > 0]
    parts = cache.model(model.name, material_reader=vm.fp_material_reader)
    muzzle = vm.muzzle
    key = "vb plasma pistol"

    def save_flash(clip, index, cam, name, emitters):
        marker = vm.marker_matrix(cache, model, graph, clip, index, "primary trigger")
        pos = halo.transform_point(marker, (0, 0, 0))
        direction = halo.transform_vector(marker, (1, 0, 0))
        muzzle.MUZZLE[key] = dict(layers=emitters)
        try:
            flash = muzzle.composite(vm.blank_layer(), cache, key, pos, direction, cam, vm.SS,
                                     marker_matrix=marker)
        finally:
            del muzzle.MUZZLE[key]
        vm.save_layer(flash, f"weapons/{name}.png")

    fire = cache.clip(graph, "first-person fire-1")
    index = max(1, fire.count // 6)
    cam, _ = vm.render_screen(vm.posed_frame(cache, model, graph, parts, fire, index))
    save_flash(fire, index, cam, "plasma_pistol_flash", layers)

    # The charged firing effect contains only audio. The charged bolt carries
    # its own effect in the world, so the fire-2 viewmodel contains the recoil.
    bolt = cache.dependency(triggers[1] + cache.fields("WeaponTrigger")["projectile"], "proj")
    attachments = cache.block(bolt.address + cache.fields("Object")["attachments"], "ObjectAttachment", 16)
    attachment_type = cache.fields("ObjectAttachment")["type"]
    spark_effect, = (tag for row in attachments if (tag := cache.dependency(row + attachment_type))
                     and tag.group_name == "effe")
    if not muzzle_layers(cache, spark_effect, True, ("plasma overcharge spark",)):
        raise ValueError("Charged plasma pistol bolt has no source sparks")
    release = cache.clip(graph, "first-person fire-2")
    samples = [round((release.count - 1) * i / 4) for i in range(4)]
    for i, sample in enumerate(samples):
        _, frame = vm.render_screen(vm.posed_frame(cache, model, graph, parts, release, sample))
        rgba, _ = vm.downsample_keys(frame)
        bands = pixel.band_map(frame, vm.SS, rgba)
        pixel.save(rgba, common.out_path(f"weapons/plasma_pistol_release_{i}.png"))
        pixel.save(pixel.band_image(bands, rgba.size), common.out_path(f"weapons/plasma_pistol_release_{i}_meter.png"))
    return dict(primary=primary.name, primary_layers=layers, release=charged.name, release_particles=0,
                omitted_side_layers=omitted, release_projectile=bolt.name,
                release_spark_effect=spark_effect.name,
                clip="first-person fire-2", source_ticks=release.count, frames=samples)


def flamethrower_effect(baked, vm, common, pixel):
    from PIL import Image

    meta = json.loads((baked / "sprites/flame_source.json").read_text(encoding="utf-8"))
    nozzle = meta["fp_nozzle"]
    cache = common.weapon_cache("flamethrower")
    _, model, graph = common.weapon_fp(cache, "flamethrower")
    clip = cache.clip(graph, nozzle["clip"])
    index = nozzle["frame"]
    vm.set_view_stem("flamethrower")
    parts = cache.model(model.name, material_reader=vm.fp_material_reader)
    cam, _ = vm.render_screen(vm.posed_frame(cache, model, graph, parts, clip, index))
    position, direction = vm.marker_frame(cache, model, graph, clip, index, nozzle["marker"])
    systems = [meta["particle_systems"][key] for key in ("fp_defoliant2", "fp_defoliant3")]
    with Image.open(baked / meta["image"]) as sheet:
        for phase in range(4):
            frame = vm.blank_layer()
            for system in systems:
                state = system["states"][1]
                speed = system["jet_constants"][0] / 30
                rate = mean(state["animation rate"])
                width = mean(state["scale"]) * meta["source_frame_size"][0] * system["scale_multiplier"]
                for age in (.26 + phase * .018, .15 + phase * .013):
                    view = cam.to_camera(tuple(pos + delta * speed * age for pos, delta in zip(position, direction)))
                    x, y = (round(coord / vm.SS) for coord in cam.project(view))
                    size = max(1, round(cam.focal * width / (vm.SS * view[2])))
                    cell = meta["cells"][f"cloud_{round(age * rate)}"]
                    sx, sy, w, h = (cell[key] for key in ("x", "y", "w", "h"))
                    puff = sheet.crop((sx, sy, sx + w, sy + h)).convert("RGBA")
                    puff = puff.resize((size, size), Image.Resampling.BILINEAR)
                    frame.alpha_composite(puff, (x - size // 2, y - size // 2))
            pixel.save(frame, common.out_path(f"weapons/flamethrower_muzzle_{phase}.png"))
    return dict(marker=nozzle["marker"], bitmap=meta["bitmap"], emitters=[s["tag"] for s in systems],
                frames=4, presentation="bounded samples of the first-person jets")


def bake_reloads(baked, vm, common, halo, pixel):
    folder = baked / "weapons"
    magazines = json.loads((folder / "reload_magazines.json").read_text(encoding="utf-8"))["weapons"]
    shotgun = json.loads((folder / "reload.json").read_text(encoding="utf-8"))["phases"]
    result = {}
    for name, stem in common.WEAPONS:
        phases = shotgun if name == "shotgun" else magazines[name].get("phases", [])
        if not phases:
            continue
        # Keep the existing GBA magazine poses. The shell-fed shotgun uses
        # the four poses of its repeating insert animation.
        phase = next(row for row in phases if row["phase"] == ("loop" if name == "shotgun" else "empty"))
        indices = phase["frames"]
        samples = [indices[(len(indices) - 1) * i // 3] for i in range(4)]
        cache = common.weapon_cache(stem)
        _, model, graph = common.weapon_fp(cache, stem)
        clip = cache.clip(graph, phase["clip"])
        if isinstance(clip, halo.Overlay) or any(not 0 <= i < clip.count for i in samples):
            raise ValueError(f"Invalid source reload samples for {name}")
        parts = cache.model(model.name, material_reader=vm.fp_material_reader)
        vm.set_view_stem(stem)
        for frame, index in enumerate(samples):
            _, image = vm.render_screen(vm.posed_frame(cache, model, graph, parts, clip, index))
            rgba, _ = vm.downsample_keys(image)
            pixel.save(rgba, common.out_path(f"weapons/{name}_reload_{frame}.png"))
        result[name] = dict(clip=phase["clip"], frames=samples)
    return result


def bake_throws(vm, common, halo, pixel):
    result = {}
    for name, stem in common.WEAPONS:
        cache = common.weapon_cache(stem)
        _, model, graph = common.weapon_fp(cache, stem)
        clip = cache.clip(graph, "first-person throw-grenade")
        parts = cache.model(model.name, material_reader=vm.fp_material_reader)
        vm.set_view_stem(stem)
        # Sample the early hand arc closely, then show the return to ready.
        samples = (3, 7, 9, 12, 20, clip.count - 3)
        for frame, index in enumerate(samples):
            _, image = vm.render_screen(vm.posed_frame(cache, model, graph, parts, clip, index))
            rgba, _ = vm.downsample_keys(image)
            pixel.save(rgba, common.out_path(f"weapons/{name}_throw_{frame}.png"))
        result[name] = dict(clip=clip.name, source_ticks=clip.count, frames=samples)
    return result


def bake_throw_body(common, pixel):
    import bake_soldier_weapons as body_art
    import player_body
    import soldier
    from PIL import Image

    cache = common.weapon_cache("pistol")
    driver = soldier.Driver(cache)
    body = player_body.Body(cache)
    clip = driver.clip("stand rifle throw-grenade")
    samples = (3, 7, 9, 12, 20, clip.count - 3)
    side = 96
    sheet = Image.new("RGBA", (8 * side, len(samples) * side))
    for row, frame in enumerate(samples):
        posed = body.posed(driver.pose(clip.name, frame, ground=False))
        for facing in range(8):
            cell, _ = body_art.render_cell(posed, facing, "throw")
            sheet.paste(cell, (facing * side, row * side))
    filename = "sprites/soldier_throw.png"
    pixel.save(sheet, common.out_path(filename))
    return dict(sheet=filename, clip=clip.name, source_ticks=clip.count, frames=samples, source=body.receipt())
