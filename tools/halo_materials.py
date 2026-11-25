"""Reduce locally decoded Halo BSP shader inputs to Virtual Boy luminance."""
from collections import Counter
import hashlib
import math
import re

import numpy as np


LUMA = (0.2126, 0.7152, 0.0722)
_RADIOSITY_LIGHT_TOKENS = (
    "light", "conelight", "glow", "flare", "overhead",
    "bright blue", "bright yellow", "base_lights",
)
_RADIOSITY_HALO_RE = re.compile(r"(?:^|[\s_\\-])halo(?:$|[\s_\\-])")


def _is_radiosity_light(name):
    leaf = name.replace("/", "\\").rsplit("\\", 1)[-1].lower()
    return any(token in leaf for token in _RADIOSITY_LIGHT_TOKENS) or bool(_RADIOSITY_HALO_RE.search(leaf))


def _scalar(cache, tag, kind, field, fmt):
    return cache.value(tag.address, kind, field, fmt)[0]


def _dependency(cache, tag, kind, field):
    return cache.dependency(tag.address + cache.fields(kind)[field])


def _image(cache, tag, images):
    if tag is None:
        return None
    if tag.name not in images:
        image = cache.image(tag, target=32)
        images[tag.name] = (np.asarray(image, dtype=np.float32) / 255,
                            hashlib.sha256(image.tobytes()).hexdigest())
    return images[tag.name][0]


def _luma(rgb):
    return np.clip(np.asarray(rgb, dtype=np.float32) @ LUMA, 0, 1)


def _environment(cache, tag, images):
    kind = "ShaderEnvironment"
    base = _dependency(cache, tag, kind, "base map")
    illumination = _dependency(cache, tag, kind, "map")
    bump = _dependency(cache, tag, kind, "bump map")
    flags = _scalar(cache, tag, kind, "shader environment flags", "<H")
    alpha_test = bool(flags & 1)
    texels = _image(cache, base, images)
    bump_texels = _image(cache, bump, images) if alpha_test else None
    mask = _image(cache, illumination, images)
    diffuse = _luma(texels[..., :3]) if texels is not None else None
    opacity = bump_texels[..., 3] if bump_texels is not None else None
    emission = None
    scale = 1.0
    if mask is not None:
        scale = _scalar(cache, tag, kind, "map scale", "<f") or 1.0
        colors = []
        for layer in ("primary", "secondary", "plasma"):
            on = cache.value(tag.address, kind, layer + " on color", "<3f")
            off = cache.value(tag.address, kind, layer + " off color", "<3f")
            function = _scalar(cache, tag, kind, layer + " animation function", "<H")
            colors.append(on if function == 0 else off if function == 1 else
                          tuple((a + b) * 0.5 for a, b in zip(on, off, strict=True)))
        # The stock maps' environment glow maps carry three authored color masks.
        emission = _luma(mask[..., :3] @ np.asarray(colors, dtype=np.float32))
    mode = "cutout" if alpha_test else "emissive-environment" if emission is not None else "opaque"
    diffuse_gain = 1.0
    if mode == "opaque" and diffuse is not None:
        low, high = np.quantile(diffuse, (0.1, 0.9))
        # Retain visible contrast from high-variance stock materials without
        # darkening the lower-contrast terrain and environment textures.
        diffuse_gain += min(1.5, max(0.0, (high - low - 0.24) * 15))
    return dict(mode=mode, diffuse=diffuse, emission=emission, emission_scale=scale, opacity=opacity,
                base_tag=base,
                diffuse_gain=diffuse_gain, inputs=[base, illumination, bump if alpha_test else None])


def _transparent(cache, tag, images):
    kind = {
        "sotr": "ShaderTransparentGeneric",
        "schi": "ShaderTransparentChicago",
        "scex": "ShaderTransparentChicagoExtended",
    }[tag.group_name]
    blend = _scalar(cache, tag, kind, "framebuffer blend function", "<H")
    if tag.group_name == "scex":
        fields = cache.fields(kind)
        map_kind = "ShaderTransparentChicagoMap"
        maps = []
        for slot in ("maps 4 stage", "4 stage maps", "maps 2 stage", "2 stage maps"):
            if slot in fields:
                maps = cache.block(tag.address + fields[slot], map_kind, 16)
                if maps:
                    break
    else:
        map_kind = kind + "Map"
        maps = cache.block(tag.address + cache.fields(kind)["maps"], map_kind, 16)
    base = cache.dependency(maps[0] + cache.fields(map_kind)["map"]) if maps else None
    pixels = _image(cache, base, images)
    if pixels is None:
        return dict(mode="invisible-emitter", inputs=[])
    colors = cache.value(tag.address, "Shader", "tint color", "<3f")
    diffuse = _luma(pixels[..., :3] * (colors if any(colors) else (1, 1, 1)))
    if blend == 3 and (not np.any(diffuse) or _is_radiosity_light(tag.name)):
        return dict(mode="invisible-emitter", inputs=[base])
    return dict(mode="additive" if blend == 3 else "translucent", diffuse=diffuse, base_tag=base,
                opacity=pixels[..., 3], inputs=[base])


def _water(cache, tag, images):
    kind = "ShaderTransparentWater"
    base = _dependency(cache, tag, kind, "base map")
    ripples = _dependency(cache, tag, kind, "ripple maps")
    pixels = _image(cache, base, images)
    ripple_texels = _image(cache, ripples, images)
    velocity = abs(_scalar(cache, tag, kind, "ripple animation velocity", "<f"))
    tint = []
    for angle in ("perpendicular", "parallel"):
        brightness = _scalar(cache, tag, kind, "view " + angle + " brightness", "<f")
        color = cache.value(tag.address, kind, "view " + angle + " tint color", "<3f")
        tint.append(float(_luma(np.asarray(color) * brightness)))
    return dict(mode="water", water_tint=sum(tint) / 2, base_tag=base, ripple_source=ripples,
                diffuse=_luma(pixels[..., :3]) if pixels is not None else None,
                ripple=ripple_texels[..., 0] if ripple_texels is not None else None,
                opacity=pixels[..., 3] if pixels is not None else None,
                inputs=[base, ripples], ripple_velocity=velocity,
                ripple_tag=ripples.name if ripple_texels is not None else None)


def read(cache, rows):
    images, shaders = {}, {}
    for row in rows:
        group, name = row["group"], row["shader"]
        if (group, name) in shaders:
            continue
        tag = cache.tag(group, name)
        if group == "senv":
            material = _environment(cache, tag, images)
        elif group in ("sotr", "schi", "scex"):
            material = _transparent(cache, tag, images)
        elif group == "swat":
            material = _water(cache, tag, images)
        elif group == "sgla":
            kind = "ShaderTransparentGlass"
            color = cache.value(tag.address, kind, "perpendicular tint color", "<3f")
            material = dict(mode="glass", glass_tint=float(_luma(color)), inputs=[])
        else:
            raise ValueError(f"{cache.name}: unhandled BSP shader {group} {name}")
        material["style"] = coverage(material)
        material["receipt"] = dict(shader=name, group=group, mode=material["mode"],
                                   coverage_quarters=material["style"] or 4,
                                   decoded_sha256={t.name: images[t.name][1] for t in material["inputs"]
                                                   if t is not None},
                                   ripple_tag=material.get("ripple_tag"),
                                   ripple_velocity=material.get("ripple_velocity"))
        shaders[group, name] = material
    return [shaders[r["group"], r["shader"]] for r in rows]


def read_detail(cache, materials):
    """Decode base and detail inputs at higher resolution for the surface bake."""
    images, done = {}, set()
    kind = "ShaderEnvironment"
    for material in materials:
        receipt = material["receipt"]
        if receipt["shader"] in done:
            continue
        done.add(receipt["shader"])
        for source, name in ((material.get("base_tag"), "base"), (material.get("ripple_source"), "ripple")):
            if source:
                raw = cache.image(source, target=256)
                pixels = np.asarray(raw, dtype=np.float32) / 255
                material["surface_" + name] = pixels
                material.setdefault("surface_sources", {})[source.name] = {
                    "size": list(raw.size), "decoded_sha256": hashlib.sha256(raw.tobytes()).hexdigest()}
        if receipt["group"] != "senv":
            continue
        tag = cache.tag("senv", receipt["shader"])
        layers = []
        for slot in ("primary detail map", "secondary detail map", "micro detail map"):
            source = _dependency(cache, tag, kind, slot)
            if source is None:
                continue
            if source.name not in images:
                raw = cache.image(source, target=256)
                images[source.name] = (np.asarray(raw, dtype=np.float32) / 255,
                                       hashlib.sha256(raw.tobytes()).hexdigest())
            pixels, digest = images[source.name]
            scale = _scalar(cache, tag, kind, slot + " scale", "<f") or 1.0
            layers.append(dict(image=_luma(pixels[..., :3]), scale=scale, name=source.name, slot=slot,
                               sha256=digest))
        material["detail_layers"] = layers
        material["detail_function"] = _scalar(cache, tag, kind, "detail map function", "<H")
        material["micro_detail_function"] = _scalar(cache, tag, kind, "micro detail map function", "<H")


def _samples(texture, uvs, scale=1.0):
    if texture is None:
        return None
    h, w = texture.shape
    return tuple(float(texture[math.floor(v * h * scale) % h, math.floor(u * w * scale) % w])
                 for u, v in uvs)


def shade(material, uvs, lighting, baseline):
    """Map low-frequency source detail to shade without adding per-pixel UV math."""
    mode = material["mode"]
    if mode == "invisible-emitter":
        return None
    taps = (*uvs, tuple(sum(v[i] for v in uvs) / 3 for i in (0, 1)))
    diffuse = _samples(material.get("diffuse"), taps)
    emission = _samples(material.get("emission"), taps, material.get("emission_scale", 1.0))
    if mode in ("additive", "translucent"):
        opacity = _samples(material.get("opacity"), taps)
        strength = sum(diffuse) / len(diffuse)
        if mode == "translucent" and opacity is not None:
            strength = sum(d * a for d, a in zip(diffuse, opacity, strict=True)) / len(diffuse)
        return max(1, min(6, round(math.sqrt(strength) * 6)))
    if mode == "water":
        opacity = _samples(material.get("opacity"), taps)
        if opacity is not None and max(opacity) <= 0.01:
            return None
        return max(2, min(5, 2 + round(material["water_tint"] * 3)))
    if mode == "glass":
        return 2 + round(material["glass_tint"] * 2)
    correction = 0
    if diffuse is not None:
        correction = (sum(diffuse) / len(diffuse) - 0.5) * (1 + lighting) * material.get("diffuse_gain", 1)
    if emission is not None:
        correction += (sum(emission) / len(emission)) ** 0.5 * 4
    return max(1, min(6, round(baseline + correction)))


def coverage(material):
    """Use sparse columns to retain visibility of the scene behind a surface."""
    mode = material["mode"]
    if mode == "glass":
        return 1
    if mode not in ("cutout", "translucent", "additive", "water"):
        return 0
    opacity = material.get("opacity")
    if opacity is None:
        return 2
    if mode == "cutout":
        fraction = np.count_nonzero(opacity >= 0.5) / opacity.size
        return min(3, max(1, round(fraction * 4))) if fraction < 0.98 else 0
    if mode == "water":
        return 1
    fraction = float(np.mean(opacity))
    return min(3, max(1, round(fraction * 3)))


def report(rows, materials, counts):
    summary = Counter()
    sources = {}
    for row, material in zip(rows, materials, strict=True):
        mode = material["mode"]
        summary[mode] += row["triangles"]
        if mode != "opaque" or material.get("diffuse_gain", 1) > 1:
            sources[row["group"], row["shader"]] = dict(material["receipt"],
                                                       diffuse_gain=material.get("diffuse_gain", 1))
    return dict(source_triangles_by_class=dict(summary), processed_triangles=dict(counts),
                coverage="Sparse column stipple for cutout, glass, water and translucent faces",
                shaders=list(sources.values()))
