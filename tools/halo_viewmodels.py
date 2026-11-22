"""Reproject the owned first-person models into the Virtual Boy viewport."""
import json
import math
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
                    offsets=vm.VIEW_OFFSET, reload_sources=reload_sources,
                    throw_sources=throw_sources, throw_body=throw_body,
                    plasma_pistol_effects=plasma_release, flamethrower_effect=flame)
    finally:
        vm.SCREEN, vm.SS, vm.FOV_V, vm.VIEW_OFFSET = settings
        common.OUT, sources.cache_path = old_out, old_lookup
        common._CACHES.clear()
        common._CACHES.update(old_caches)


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
