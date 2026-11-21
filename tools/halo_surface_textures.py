"""Cook Battle Creek's source BSP UVs and four-level surface textures."""

from collections import Counter
import numpy as np
from PIL import Image

import bspc


SIZES = (32, 16, 8, 4)
TILE_BYTES = sum(size * size * 6 // 2 for size in SIZES)


def _square(image, size=64):
    if image.shape == (size, size):
        return image
    return np.asarray(Image.fromarray(image.astype(np.float32)).resize((size, size), Image.Resampling.BOX))


def _area_repeat(image, shape, scale):
    """Box-integrate a periodic source over each destination texel's UV area.

    Source texels are piecewise constant. Integrating their overlap (rather than
    taking point taps) also handles footprints spanning several whole repeats.
    Both axes start at authored UV zero; signed/fractional scales are retained.
    """
    if not np.isfinite(scale) or scale == 0:
        raise ValueError("Detail repeat must be finite and nonzero")

    def weights(length, count):
        edges = np.arange(count + 1, dtype=np.float64) * (scale * length / count)
        cycles, phase = np.divmod(edges, length)
        whole = np.floor(phase).astype(int)
        columns = np.arange(length)
        integral = (cycles[:, None] + (columns < whole[:, None])
                    + (columns == whole[:, None]) * (phase - whole)[:, None])
        return np.diff(integral, axis=0) / (scale * length / count)

    height, width = image.shape
    return weights(height, shape[0]) @ image @ weights(width, shape[1]).T


def _ground_layers(material):
    base = material.get("surface_base")
    layers = material.get("detail_layers", [])
    # read_detail supplies primary, secondary, then optional micro detail.
    # Do not guess a blend when a base alpha or one of the two inputs is absent.
    if base is None or base.shape[-1] != 4:
        return []
    if any("slot" in layer for layer in layers):
        by_slot = {layer["slot"]: layer for layer in layers}
        return [by_slot[name] for name in ("primary detail map", "secondary detail map")] if all(
            name in by_slot for name in ("primary detail map", "secondary detail map")) else []
    return layers[:2] if len(layers) >= 2 else []


def _ground_signal(material):
    base = material["surface_base"]
    signal = base[..., :3] @ (0.2126, 0.7152, 0.0722)
    layers = _ground_layers(material)
    if layers:
        primary, secondary = (_area_repeat(layer["image"], signal.shape, layer["scale"])
                              for layer in layers)
        alpha = base[..., 3]
        # White base alpha selects the authored primary sand map; black
        # selects the secondary grass map in Battle Creek.
        # Neutral detail is 0.5 (2x multiply). Retain the authored layer means:
        # subtracting them would erase real alpha-weighted regional differences.
        detail = alpha * primary + (1 - alpha) * secondary
        function = material.get("detail_function", 0)
        if function == 1:
            signal = signal * detail
        elif function == 2:
            signal = signal + detail - 0.5
        else:
            signal = signal * (2 * detail)
    micro = next((layer for layer in material.get("detail_layers", [])
                  if layer.get("slot") == "micro detail map"), None)
    if micro is not None:
        detail = _area_repeat(micro["image"], signal.shape, micro["scale"])
        function = material.get("micro_detail_function", 0)
        if function == 1:
            signal = signal * detail
        elif function == 2:
            signal = signal + detail - 0.5
        else:
            signal = signal * (2 * detail)
    # Filter at native base resolution before _tiles makes the runtime mips.
    # Base RGB/alpha are constant inside each decoded texel, so this preserves
    # their correlation with the exactly integrated detail footprint there.
    return np.clip(signal, 0, 1)


def _texture(material):
    base = material.get("surface_base")
    name = material["receipt"]["shader"]
    is_ground = name.endswith("beavercreek ground")
    if is_ground and base is not None:
        # One base-UV repeat, no runtime detail fetch or additional chart scale.
        return _tiles(_ground_signal(material), strength=0.42), 1
    diffuse = (base[..., :3] @ (0.2126, 0.7152, 0.0722)) if base is not None else material.get("diffuse")
    emission = material.get("emission")
    ripple_map = material.get("surface_ripple")
    ripple = ripple_map[..., 0] if ripple_map is not None else material.get("ripple")
    if diffuse is None and emission is None and ripple is None:
        return None
    signal = _square(diffuse) if diffuse is not None else np.zeros((64, 64))
    if ripple is not None:
        signal = signal + (_square(ripple) - ripple.mean()) * 0.22
    if emission is not None:
        scale = material.get("emission_scale", 1.0)
        taps = np.floor((np.arange(64) + 0.5) * scale).astype(int) % 64
        signal = signal + np.sqrt(_square(emission)[np.ix_(taps, taps)])
    opacity = material.get("opacity")
    if opacity is not None and material["mode"] in ("cutout", "additive", "translucent"):
        signal = signal * _square(opacity)
    is_rock = name.endswith(("beavercreek cliffs", "beavercreek boulder"))
    if is_rock and material.get("detail_layers"):
        layer = min(material["detail_layers"], key=lambda item: abs(item["scale"]))
        source = _square(layer["image"])
        # Use the broadest authored rock detail at its own UV repeat.
        # Keep the base color in the face lighting for the rock silhouette.
        return _tiles(source, strength=1.7), max(1, min(64, round(abs(layer["scale"]))))
    strength = 0.24 if is_ground else 1.35 if is_rock else 0.65 if ripple is not None else 1.9
    return _tiles(signal, strength=strength), 1


def _tiles(signal, *, strength):
    tiles = []
    # Keep the same exposure at every mip. Area filtering reduces detail as it
    # recedes, while the original half-step face lighting stays in the result.
    low, high = np.quantile(signal, (0.05, 0.95))
    gain = min(3.2, strength / max(0.16, high - low))
    middle = float(np.mean(signal))
    for size in SIZES:
        pixels = _square(signal, size)
        contrast = np.clip((pixels - middle) * gain, -0.9, 0.9)
        for shade in range(1, 7):
            # Leave one fractional step of headroom on the darkest and
            # brightest faces so their source patterns can still appear.
            light = min(11, max(3, shade * 2))
            shades = np.clip(np.rint(light + contrast * 4), 2, 12).astype(np.uint8).ravel()
            tiles.extend(int(a | (b << 4)) for a, b in shades.reshape(-1, 2))
    return bytes(tiles)


def _detail_texture(layers):
    if not layers:
        return None, 1
    # Fit source detail into a single repeat. A second layer is folded into
    # that repeat using the ratio of its authored scale to the first layer.
    scale = abs(layers[0]["scale"])
    phase = (np.arange(64) + 0.5) / 64
    signal = np.zeros((64, 64))
    for layer in layers:
        image = _square(layer["image"])
        stride = min(8, max(1, round(abs(layer["scale"]) / max(scale, 0.01))))
        indices = np.floor(phase * stride * 64).astype(int) % 64
        signal += image[np.ix_(indices, indices)] - image.mean()
    return _tiles(signal, strength=0.8), max(1, min(64, round(scale)))


class SurfaceTextures:
    def __init__(self, materials):
        self.materials = materials
        self.tiles = {}
        self.charts = {}
        self.processed = Counter()
        self.unmapped = Counter()

    def style(self, points, uvs, index, style):
        material = self.materials[index]
        name = material["receipt"]["shader"]
        if name not in self.tiles:
            terrain = name.endswith(("beavercreek ground", "beavercreek cliffs", "beavercreek boulder"))
            detail, scale = _detail_texture([] if terrain else material.get("detail_layers", []))
            baked = _texture(material)
            tile, repeat = baked if baked else (None, 1)
            self.tiles[name] = (tile, detail, scale, repeat, material["receipt"])
        texture, _, _, repeat, _ = self.tiles[name]
        if texture is None:
            self.unmapped[name] += 1
            return style

        origin, a, b = np.asarray(points)
        a, b = a - origin, b - origin
        normal = np.cross(a, b)
        normal /= np.linalg.norm(normal)
        if normal[np.argmax(np.abs(normal))] < 0:
            normal = -normal
        uv = np.asarray(uvs)
        uv = uv * repeat
        gradient = np.linalg.solve(np.stack((a, b, normal)), np.vstack((uv[1:] - uv[0], (0, 0))))
        if not np.isfinite(gradient).all() or np.max(np.abs(gradient)) >= 64:
            raise ValueError(f"Unsupported texture gradient for {name}")
        gradient = np.rint(gradient * 16384) / 16384
        center = origin + (a + b) / 3
        offset = (uv.mean(axis=0) - center @ gradient) % 1
        plane = (*normal, float(normal @ origin))
        density = float(np.max(np.linalg.norm(gradient, axis=0)))
        values = (*plane, *gradient[:, 0], *gradient[:, 1], *offset)
        key = (name, *map(bspc.to_fx, values), bspc.to_fx(density))
        chart = self.charts.setdefault(key, len(self.charts) + 1)
        if chart >= 1 << 14:
            raise ValueError("Surface texture chart count exceeds BSP style field")
        self.processed[name] += 1
        # Sparse full-height columns produce fence-like gaps on the creek.
        # The surface test uses an unbroken water layer with source ripple ink.
        return (chart << 2) | (0 if material["mode"] == "water" else style)

    def write(self, header):
        tables = {}
        source = []
        details = {}
        for name, (tile, detail, scale, repeat, receipt) in self.tiles.items():
            if tile is not None:
                tables[name] = len(tables)
                material = next(m for m in self.materials if m["receipt"] is receipt)
                source.append(dict(receipt, textured_source_faces=self.processed[name],
                                   coverage_quarters=4 if receipt["mode"] == "water" else receipt["coverage_quarters"],
                                   source_bitmaps=material.get("surface_sources", {}),
                                   uv_repeat_scale=repeat,
                                   detail_sampled=detail is not None,
                                   detail_layers=[{k: layer[k] for k in ("name", "scale", "sha256")}
                                                  for layer in material.get("detail_layers", [])]))
                if name.endswith("beavercreek ground") and material.get("surface_base") is not None:
                    base = material["surface_base"]
                    layers = _ground_layers(material)
                    baked = [(layer, weight, material.get("detail_function", 0))
                             for layer, weight in zip(layers, ("base_alpha", "1-base_alpha"))]
                    baked.extend((layer, "whole_surface", material.get("micro_detail_function", 0))
                                 for layer in material.get("detail_layers", [])
                                 if layer.get("slot") == "micro detail map")
                    source[-1]["ground_source_cook"] = dict(
                        base_size=[base.shape[1], base.shape[0]],
                        prefilter=("periodic texel-area integration at authored detail scales" if baked
                                   else "base texel-area filtering"),
                        baked_detail_layers=[dict(
                            {k: layer[k] for k in ("name", "scale", "sha256")},
                            weight=weight, detail_function=function)
                            for layer, weight, function in baked])
                if detail is not None:
                    details[name] = (len(details) + 1, detail, scale)
        if not tables or not self.charts:
            raise ValueError("Battle Creek surface textures are missing")
        with header.open("w", encoding="ascii") as stream:
            stream.write("/* Generated from local Battle Creek BSP materials. */\n"
                         "static const surface_chart surface_charts[] = {\n")
            for name, *values, density in self.charts:
                water = self.tiles[name][4]["mode"] == "water"
                detail_id, _, detail_scale = details.get(name, (0, None, 1))
                terrain = name.endswith("beavercreek ground")
                max_depth = 8 if terrain else 20
                fine = not terrain and not water
                n, plane, u, v, offsets = values[:3], values[3], values[4:7], values[7:10], values[10:12]
                vector = lambda data: "{" + ", ".join(map(str, data)) + "}"
                parts = (vector(n), str(plane), vector(u), vector(v),
                         *map(str, (*offsets, tables[name], int(water), density, detail_id, detail_scale, max_depth, int(fine))))
                stream.write("    {" + ", ".join(parts) + "},\n")
            stream.write(f"}};\nstatic const uint8_t surface_pixels[][{TILE_BYTES}] = {{\n")
            for tile in (*(self.tiles[name][0] for name in tables), *(value[1] for value in details.values())):
                assert len(tile) == TILE_BYTES
                stream.write("    {\n")
                for index in range(0, len(tile), 16):
                    stream.write("        " + ", ".join(f"0x{value:02x}" for value in tile[index:index + 16]) + ",\n")
                stream.write("    },\n")
            stream.write("};\n")
            stream.write(f"#define SURFACE_BASE_TEXTURE_COUNT {len(tables)}\n")
        return dict(charts=len(self.charts), texture_bytes=(len(tables) + len(details)) * TILE_BYTES,
                    textured_source_faces=sum(self.processed.values()),
                    untextured_by_shader=dict(self.unmapped), shaders=source)


def _self_test():
    """Synthetic-only regression checks; no map inputs or output assets."""
    grid = np.arange(35, dtype=float).reshape(5, 7) / 35
    np.testing.assert_allclose(_area_repeat(grid, grid.shape, 1), grid)
    np.testing.assert_allclose(_area_repeat(grid, grid.shape, -1), grid[::-1, ::-1])
    stripe = np.array([[0., 0., 1., 1.]])
    np.testing.assert_allclose(_area_repeat(stripe, (1, 4), 1.5), [[0, 2/3, 2/3, 0]])
    np.testing.assert_allclose(_area_repeat(stripe, (1, 4), -1.5), [[1, 1/3, 1/3, 1]])
    for invalid in (0, np.nan, np.inf):
        try:
            _area_repeat(stripe, (1, 4), invalid)
        except ValueError:
            pass
        else:
            raise AssertionError("Invalid repeat accepted")

    # Whole high-frequency checker periods must average away, not turn into
    # a lower-frequency point-sampling/moire pattern at the actual ground scales.
    checker = (np.indices((32, 32)).sum(axis=0) % 2).astype(float)
    for scale in (60, 100):
        filtered = _area_repeat(checker, (256, 256), scale)
        for size in SIZES:
            np.testing.assert_allclose(_square(filtered, size), 0.5, atol=1e-7)
        np.testing.assert_allclose(_area_repeat(np.full((7, 9), 0.3), (32, 32), scale), 0.3)

    base = np.full((8, 8, 4), 0.4)
    base[..., 0] = np.arange(64).reshape(8, 8) / 80
    base[..., 3] = np.arange(64).reshape(8, 8) / 63
    primary = np.arange(16, dtype=float).reshape(4, 4) / 16
    secondary = np.flipud(primary) ** 2
    material = dict(surface_base=base, detail_layers=[
        dict(image=primary, scale=3), dict(image=secondary, scale=5)],
        receipt=dict(shader="synthetic beavercreek ground"))
    signal = _ground_signal(material)
    # Independent exact reference: 120 cells align base pixels (8) and detail
    # texels (4*3 and 4*5). Integrate the full composite, including base alpha.
    fine_base = np.repeat(np.repeat(base, 15, axis=0), 15, axis=1)
    fine_primary = np.repeat(np.repeat(np.tile(primary, (3, 3)), 10, axis=0), 10, axis=1)
    fine_secondary = np.repeat(np.repeat(np.tile(secondary, (5, 5)), 6, axis=0), 6, axis=1)
    reference = (fine_base[..., :3] @ (0.2126, 0.7152, 0.0722)) * 2 * (
        fine_base[..., 3] * fine_primary + (1 - fine_base[..., 3]) * fine_secondary)
    reference = reference.reshape(8, 15, 8, 15).mean(axis=(1, 3))
    np.testing.assert_allclose(signal, reference, atol=1e-12)
    tile, repeat = _texture(material)
    assert repeat == 1 and tile == _tiles(signal, strength=0.42)

    # Alpha endpoints and fractional weights, without subtracting layer means.
    base[..., :3] = 0.4
    material["detail_layers"] = [dict(image=np.full((4, 4), value), scale=scale)
                                 for value, scale in ((0.75, 60), (0.25, 100))]
    np.testing.assert_allclose(_ground_signal(material), 0.2 + 0.4 * base[..., 3])
    for layer in material["detail_layers"]:
        layer["image"][:] = 0.5
    np.testing.assert_allclose(_ground_signal(material), 0.4)
    material["detail_layers"] = material["detail_layers"][:1]
    np.testing.assert_allclose(_ground_signal(material), 0.4)  # base-only fallback
    material["detail_layers"] = [dict(slot="micro detail map", image=np.full((4, 4), 0.75), scale=12)]
    np.testing.assert_allclose(_ground_signal(material), 0.6)

    # Six shade tables per mip; low nibble is the first horizontal pixel.
    assert TILE_BYTES == 4080
    packed = _tiles(np.full((256, 256), 0.4), strength=0.24)
    assert len(packed) == TILE_BYTES
    offset = 0
    for size, expected_offset in zip(SIZES, (0, 3072, 3840, 4032)):
        assert offset == expected_offset
        for light in (3, 4, 6, 8, 10, 11):
            count = size * size // 2
            assert packed[offset:offset + count] == bytes([light | (light << 4)]) * count
            offset += count
    assert offset == len(packed)
    ramp = np.tile(np.linspace(0, 1, 32), (32, 1))
    packed_ramp = _tiles(ramp, strength=0.24)
    assert packed_ramp[0] == 0x32 and packed_ramp[15] == 0x43
    nibbles = np.frombuffer(tile, dtype=np.uint8)
    assert np.all((nibbles & 15) >= 2) and np.all((nibbles & 15) <= 12)
    assert np.all((nibbles >> 4) >= 2) and np.all((nibbles >> 4) <= 12)


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--self-test", action="store_true", required=True,
                        help="check periodic filtering and native packing with synthetic arrays only")
    parser.parse_args()
    _self_test()
    print("Synthetic area-filter, alpha-blend and packing checks passed")
