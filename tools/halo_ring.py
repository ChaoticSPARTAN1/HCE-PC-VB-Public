"""Bake the authored sky ring into masked, flat-shaded 3D patches.

``source_textured=True`` opts into offline UV/luminance subdivision. It uses the
same alpha hull, source samples and runtime BSP format as the legacy path.
"""
import hashlib

import bspc

EDGE_SAMPLES = 16
TEXTURE_PATCH_LIMIT = 8
TEXTURE_MIN_SAMPLES = 3
TEXTURE_MIN_AREA_DIVISOR = 64
# Fit the renderer's default node capacity without requesting additional WRAM.
TEXTURE_NODE_LIMIT = 2048


def hull(points):
    def chain(ordered):
        edge = []
        for x, y in ordered:
            while len(edge) >= 2:
                (ax, ay), (bx, by) = edge[-2:]
                if (bx - ax) * (y - ay) > (by - ay) * (x - ax):
                    break
                edge.pop()
            edge.append((x, y))
        return edge[:-1]

    return chain(points) + chain(reversed(points))


def _check_texture_samples(edge_samples):
    if type(edge_samples) is not int or not 1 <= edge_samples <= EDGE_SAMPLES:
        raise ValueError(f"Source-textured ring requires integer edge_samples in 1..{EDGE_SAMPLES}")


def _source_shade(light, count):
    # Exactly the legacy alpha-weighted luminance exposure, including rounding.
    return max(1, round(light * 5 / (count * 65025)))


def _area2(poly):
    # Signed double area in the triangle's barycentric lattice, not UV space:
    # authored UVs may be mirrored, skewed, repeated or rank deficient.
    return sum(p[0] * q[1] - p[1] * q[0] for p, q in zip(poly, poly[1:] + poly[:1]))


def _split_uv(poly, axis, threshold):
    """Partition a convex (x, y, u, v) polygon with a shared UV cut edge."""
    low, high = [], []
    for p, q in zip(poly, poly[1:] + poly[:1]):
        dp, dq = p[axis] - threshold, q[axis] - threshold
        if dp <= 0:
            low.append(p)
        if dp >= 0:
            high.append(p)
        if (dp < 0 < dq) or (dq < 0 < dp):
            t = dp / (dp - dq)
            point = [a + (b - a) * t for a, b in zip(p, q)]
            point[axis] = threshold
            point = tuple(point)
            low.append(point)
            high.append(point)
    return low, high


def _band_error(count, light, bands, squares):
    shade = _source_shade(light, count)
    return squares - 2 * shade * bands + count * shade * shade


def _best_band_split(poly, samples, min_area2):
    """Greedy least-squared band error reduction; ties retain source order.

    Samples are (lattice x, lattice y, authored u, authored v, light, band).
    Candidate cuts lie strictly between adjacent distinct sample U or V values.
    Prefix sums bound the search; no texel-sized geometry or recursive resampling.
    """
    count = len(samples)
    light, bands, squares = (sum(s[k] ** power for s in samples)
                            for k, power in ((4, 1), (5, 1), (5, 2)))
    error = _band_error(count, light, bands, squares)
    best_gain, best = 0, None
    if error == 0 or count < 2 * TEXTURE_MIN_SAMPLES:
        return best_gain, best
    for axis in (2, 3):
        ordered = sorted(samples, key=lambda s: s[axis])
        left_light = left_bands = left_squares = 0
        for n, sample in enumerate(ordered[:-1], 1):
            left_light += sample[4]
            left_bands += sample[5]
            left_squares += sample[5] ** 2
            if n < TEXTURE_MIN_SAMPLES or count - n < TEXTURE_MIN_SAMPLES:
                continue
            a, b = sample[axis], ordered[n][axis]
            threshold = a + (b - a) / 2
            if not a < threshold < b:
                continue
            gain = error - (_band_error(n, left_light, left_bands, left_squares) +
                            _band_error(count - n, light - left_light, bands - left_bands,
                                        squares - left_squares))
            if gain <= best_gain:
                continue
            low, high = _split_uv(poly, axis, threshold)
            if _area2(low) < min_area2 or _area2(high) < min_area2:
                continue
            best_gain = gain
            best = ((low, ordered[:n]), (high, ordered[n:]))
    return best_gain, best


def _band_patches(outline, samples):
    """Yield <=8 convex patches whose union is the original alpha hull.

    All cuts are affine in authored UVs and therefore stay on the authored
    triangle's plane. A cut adds at most four total corners, or two equivalent
    fan triangles. Seven cuts thus add at most fourteen fan triangles per hull.
    """
    min_area2 = _area2(outline) / TEXTURE_MIN_AREA_DIVISOR
    leaves = [(outline, samples)]
    choices = [_best_band_split(outline, samples, min_area2)]
    while len(leaves) < TEXTURE_PATCH_LIMIT:
        index = max(range(len(choices)), key=lambda i: choices[i][0])
        gain, children = choices[index]
        if gain <= 0:
            break
        leaves[index:index + 1] = children
        choices[index:index + 1] = [_best_band_split(poly, taps, min_area2)
                                   for poly, taps in children]
    for poly, taps in leaves:
        yield poly, _source_shade(sum(s[4] for s in taps), len(taps))


def ring_patches(part, scale, edge_samples, *, source_textured=False):
    """Return (faces, decoded source SHA256); default output is unchanged.

    The opt-in uses at most 153 source taps and eight patches per triangle.
    It retains the legacy alpha>=48 convex hull, not the bitmap's exact mask.
    """
    if source_textured:
        _check_texture_samples(edge_samples)
    texture = part["material"]["texture"]
    raw = bytes(channel for texel in texture.px for channel in texel)
    vertices = [(x * scale, z * scale, -y * scale, u, v)
                for x, y, z, _, _, _, u, v, *_ in part["vertices"]]
    faces = []
    for ids in part["triangles"]:
        first, second, third = (vertices[i] for i in ids)
        along = [(b - a) / edge_samples for a, b in zip(first, second)]
        across = [(c - a) / edge_samples for a, c in zip(first, third)]
        covered, light, samples = [], 0, []
        for x in range(edge_samples + 1):
            for y in range(edge_samples + 1 - x):
                u = first[3] + along[3] * x + across[3] * y
                v = first[4] + along[4] * x + across[4] * y
                r, g, b, alpha = texture.sample(u, v)
                if alpha >= 48:
                    covered.append((x, y))
                    energy = ((r * 54 + g * 183 + b * 19) >> 8) * alpha
                    light += energy
                    if source_textured:
                        samples.append((x, y, u, v, energy, _source_shade(energy, 1)))
        if len(covered) < 3:
            continue
        # Keep the same cutout hull per authored triangle, even in textured mode.
        outline = hull(covered)
        xyz = [tuple(first[k] + along[k] * x + across[k] * y for k in range(3))
               for x, y in outline]
        normal = bspc.face_normal(xyz)
        if normal is None:
            continue
        reverse = bspc.dot(normal, xyz[0]) > 0
        if reverse:
            xyz.reverse()
        if source_textured:
            uv_outline = [(x, y, first[3] + along[3] * x + across[3] * y,
                           first[4] + along[4] * x + across[4] * y) for x, y in outline]
            for poly, shade in _band_patches(uv_outline, samples):
                points = [tuple(first[k] + along[k] * x + across[k] * y for k in range(3))
                          for x, y, _, _ in poly]
                # Apply the parent's orientation, never an independent child flip.
                if reverse:
                    points.reverse()
                faces.append((points, shade))
        else:
            shade = max(1, round(light * 5 / (len(covered) * 65025)))
            faces.append((xyz, shade))
    return faces, hashlib.sha256(raw).hexdigest()


def bake(cache, output, *, edge_samples=EDGE_SAMPLES, source_textured=False):
    """Bake the ring; owners may opt in with source_textured=True.

    Opt-in output has a separate filename and receipt, uses only ordinary shaded
    BSP faces, and fails closed above the default renderer's 2048-node capacity.
    No importer/runtime integration is implicit in this keyword.
    """
    from bake_sky import part_role, sky_material, sky_model_name, sky_tag

    if source_textured:
        _check_texture_samples(edge_samples)
    sky = sky_tag(cache)
    model = sky_model_name(cache, sky) if sky else None
    if not model:
        return b"", None
    parts = [p for p in cache.model(model, material_reader=sky_material) if part_role(p) == "ring"]
    if not parts:
        return b"", None
    # Retain the source angular geometry within the renderer's Q16 range.
    largest = max(abs(value) for p in parts for v in p["vertices"] for value in v[:3])
    scale = 2048 / largest
    faces, layers = [], []
    for part in parts:
        patches, digest = ring_patches(part, scale, edge_samples, source_textured=source_textured)
        faces.extend(patches)
        material = part["material"]
        layers.append(dict(region=part["region"], shader=material["name"], bitmap=material["selected_bitmap"],
                           decoded_sha256=digest))
    if not faces:
        return b"", None
    name = ("ring-source.bsp" if edge_samples == EDGE_SAMPLES else "ring-distant.bsp")
    if source_textured:
        name = name.replace(".bsp", "-textured.bsp")
    path = output / name
    _, polygons, _, nodes = bspc.compile_faces(faces, path, weight=24)
    if source_textured and nodes > TEXTURE_NODE_LIMIT:
        raise ValueError(f"Source-textured ring has {nodes} nodes; limit is {TEXTURE_NODE_LIMIT}. "
                         "Do not increase renderer WRAM to accept it.")
    packed = bspc.compact_nodes(path.read_bytes(), packed_bounds=True)
    info = dict(sky=sky.name, model=model, layers=layers, alpha_edge_samples=edge_samples,
                polygons=polygons, nodes=nodes, bytes=len(packed))
    if source_textured:
        info["source_textured"] = dict(algorithm="uv-luminance-bands-v1", alpha_threshold=48,
                                       shade_levels=[1, 2, 3, 4, 5],
                                       max_patches_per_triangle=TEXTURE_PATCH_LIMIT,
                                       min_samples_per_patch=TEXTURE_MIN_SAMPLES,
                                       min_hull_area_fraction=1 / TEXTURE_MIN_AREA_DIVISOR,
                                       max_nodes=TEXTURE_NODE_LIMIT,
                                       source_triangles=sum(len(p["triangles"]) for p in parts),
                                       input_patches=len(faces),
                                       input_fan_triangles=sum(len(xyz) - 2 for xyz, _ in faces))
    return bytes(packed), info


def _self_test():
    """Asset-free regression/compiler smoke: python tools/halo_ring.py --self-test.

    Temporary BSPs contain synthetic geometry/pixels only and are deleted.
    The legacy oracle is intentionally independent of the subdivision helpers.
    """
    import math
    from pathlib import Path
    import sys
    import tempfile
    from types import SimpleNamespace
    import unittest
    from unittest.mock import patch

    class Texture:
        def __init__(self, pixel):
            self.px = [pixel(x, y) for y in range(32) for x in range(32)]
            self.calls = 0

        def sample(self, u, v):
            self.calls += 1
            return self.px[(math.floor(v * 32) % 32) * 32 + math.floor(u * 32) % 32]

    def fixture(pixel, uvs=((0.03125, 0.03125), (0.90625, 0.03125), (0.03125, 0.90625))):
        vertices = [(*xyz, 0, 0, 1, *uv) for xyz, uv in
                    zip(((0, -64, 0), (64, -64, 0), (0, -64, 64)), uvs)]
        return dict(vertices=vertices, triangles=[(0, 1, 2)], region="synthetic",
                    material=dict(texture=Texture(pixel), name="synthetic", selected_bitmap="synthetic"))

    def legacy(part, scale, edge_samples):
        texture = part["material"]["texture"]
        raw = bytes(channel for texel in texture.px for channel in texel)
        vertices = [(x * scale, z * scale, -y * scale, u, v)
                    for x, y, z, _, _, _, u, v, *_ in part["vertices"]]
        faces = []
        for ids in part["triangles"]:
            first, second, third = (vertices[i] for i in ids)
            along = [(b - a) / edge_samples for a, b in zip(first, second)]
            across = [(c - a) / edge_samples for a, c in zip(first, third)]
            covered, light = [], 0
            for x in range(edge_samples + 1):
                for y in range(edge_samples + 1 - x):
                    u = first[3] + along[3] * x + across[3] * y
                    v = first[4] + along[4] * x + across[4] * y
                    r, g, b, alpha = texture.sample(u, v)
                    if alpha >= 48:
                        covered.append((x, y))
                        light += ((r * 54 + g * 183 + b * 19) >> 8) * alpha
            if len(covered) < 3:
                continue
            xyz = [tuple(first[k] + along[k] * x + across[k] * y for k in range(3))
                   for x, y in hull(covered)]
            normal = bspc.face_normal(xyz)
            if normal is None:
                continue
            if bspc.dot(normal, xyz[0]) > 0:
                xyz.reverse()
            shade = max(1, round(light * 5 / (len(covered) * 65025)))
            faces.append((xyz, shade))
        return faces, hashlib.sha256(raw).hexdigest()

    def inside(poly, x, y):
        # Fixtures project to XY. Exclude the cut edges when checking ownership.
        sides = [(q[0] - p[0]) * (y - p[1]) - (q[1] - p[1]) * (x - p[0])
                 for p, q in zip(poly, poly[1:] + poly[:1])]
        return min(sides) >= -1e-9 or max(sides) <= 1e-9

    class Tests(unittest.TestCase):
        def test_legacy_default_and_uniform(self):
            part = fixture(lambda x, y: (x * 8, y * 8, (x ^ y) * 8,
                                        (0, 47, 48, 128, 255)[(x + 3 * y) % 5]))
            for n in (3, 8, 16, 32):
                for scale in (0.5, 1):
                    expected = legacy(part, scale, n)
                    self.assertEqual(ring_patches(part, scale, n), expected)
                    self.assertEqual(ring_patches(part, scale, n, source_textured=False), expected)
            uniform = fixture(lambda x, y: (128, 128, 128, 255))
            self.assertEqual(ring_patches(uniform, 1, 8, source_textured=True), legacy(uniform, 1, 8))

        def test_source_bands_hull_winding_and_limits(self):
            uv_cases = [((0.03125, 0.03125), (0.90625, 0.03125), (0.03125, 0.90625)),
                        ((0.90625, 0.03125), (0.03125, 0.03125), (0.90625, 0.90625)),
                        ((-0.25, 0.125), (1.75, 0.625), (0.25, 1.875))]
            pixels = [lambda x, y: (32, 32, 32, 255) if x < 16 else (255, 255, 255, 255),
                      lambda x, y: (255, 255, 255, 255) if y < 12 else (32, 32, 32, 255),
                      lambda x, y: ((x % 8) * 32, (y % 8) * 32, 128,
                                    255 if x >= 2 and y >= 2 and x + y < 30 else 47)]
            for uvs in uv_cases:
                for pixel in pixels:
                    for n in (8, 16):
                        part = fixture(pixel, uvs)
                        for ids in ((0, 1, 2), (2, 1, 0)):
                            part["triangles"] = [ids]
                            baseline, digest = legacy(part, 1, n)
                            part["material"]["texture"].calls = 0
                            faces, actual_digest = ring_patches(part, 1, n, source_textured=True)
                            self.assertEqual(part["material"]["texture"].calls, (n + 1) * (n + 2) // 2)
                            self.assertEqual(digest, actual_digest)
                            self.assertEqual((faces, digest), ring_patches(part, 1, n, source_textured=True))
                            self.assertEqual(bool(faces), bool(baseline))
                            if not baseline:
                                continue
                            self.assertLessEqual(len(faces), TEXTURE_PATCH_LIMIT)
                            parent = baseline[0][0]
                            area2 = abs(_area2(parent))
                            self.assertAlmostEqual(sum(abs(_area2(p)) for p, _ in faces), area2, places=8)
                            self.assertLessEqual(sum(len(p) - 2 for p, _ in faces), len(parent) - 2 + 14)
                            for poly, shade in faces:
                                self.assertIn(shade, range(1, 6))
                                self.assertGreaterEqual(abs(_area2(poly)) + 1e-8, area2 / 64)
                                self.assertGreater(bspc.dot(bspc.face_normal(poly), bspc.face_normal(parent)), 0.99999)
                                for x, y, z in poly:
                                    self.assertAlmostEqual(z, 64)
                                    self.assertTrue(inside(parent, x, y))
                            # Probe union/overlap away from rational cut boundaries.
                            for x in range(0, 64, 3):
                                for y in range(0, 64, 3):
                                    point = (x + 0.1234567, y + 0.3141593)
                                    self.assertEqual(sum(inside(p, *point) for p, _ in faces),
                                                     int(inside(parent, *point)))
            # This is the reproducible defect: one old average erases a source band.
            part = fixture(pixels[0])
            old, _ = legacy(part, 1, 8)
            new, _ = ring_patches(part, 1, 8, source_textured=True)
            self.assertEqual(len(old), 1)
            self.assertGreater(len({shade for _, shade in new}), 1)

        def test_empty_degenerate_and_validation(self):
            for alpha in (0, 47, 48, 255):
                part = fixture(lambda x, y: (0, 0, 0, alpha))
                self.assertEqual(ring_patches(part, 1, 8, source_textured=True), legacy(part, 1, 8))
            part = fixture(lambda x, y: (255, 255, 255, 255), ((0, 0),) * 3)
            self.assertEqual(ring_patches(part, 1, 8, source_textured=True), legacy(part, 1, 8))
            part["vertices"][2] = part["vertices"][1]
            self.assertEqual(ring_patches(part, 1, 8, source_textured=True)[0], [])
            for n in (0, -1, 17, 1.5, True):
                with self.assertRaises(ValueError):
                    ring_patches(part, 1, n, source_textured=True)

        def test_compiler_bake_receipt_and_node_gate(self):
            part = fixture(lambda x, y: (32, 32, 32, 255) if x < 16 else (255, 255, 255, 255))
            sky = SimpleNamespace(name="synthetic-sky")
            sky_api = SimpleNamespace(part_role=lambda p: "ring", sky_material=None,
                                      sky_model_name=lambda cache, tag: "synthetic-model",
                                      sky_tag=lambda cache: sky)
            cache = SimpleNamespace(model=lambda *args, **kwargs: [part])
            with tempfile.TemporaryDirectory(prefix="halo-ring-synthetic-") as directory:
                output = Path(directory)
                with patch.dict(sys.modules, {"bake_sky": sky_api}):
                    for n in (8, 16):
                        # Byte-for-byte default BSP/packing regression vs old algorithm.
                        expected_faces, digest = legacy(part, 32, n)
                        reference = output / "reference.bsp"
                        bspc.compile_faces(expected_faces, reference, weight=24)
                        expected = bytes(bspc.compact_nodes(reference.read_bytes(), packed_bounds=True))
                        default, info = bake(cache, output, edge_samples=n)
                        self.assertEqual(default, expected)
                        self.assertEqual(info["layers"][0]["decoded_sha256"], digest)
                        self.assertEqual(set(info), {"sky", "model", "layers", "alpha_edge_samples",
                                                     "polygons", "nodes", "bytes"})
                        textured, receipt = bake(cache, output, edge_samples=n, source_textured=True)
                        self.assertEqual(textured, bake(cache, output, edge_samples=n, source_textured=True)[0])
                        self.assertEqual(receipt["layers"], info["layers"])
                        self.assertLessEqual(receipt["nodes"], TEXTURE_NODE_LIMIT)
                        self.assertEqual(receipt["bytes"], len(textured))
                        self.assertGreater(receipt["source_textured"]["input_patches"], 1)
                        name = "ring-source" if n == 16 else "ring-distant"
                        self.assertTrue((output / (name + "-textured.bsp")).is_file())
                        self.assertEqual((output / (name + ".bsp")).read_bytes(), reference.read_bytes())
                    with patch.object(bspc, "compile_faces", return_value=(0, 0, 0, TEXTURE_NODE_LIMIT + 1)):
                        with self.assertRaisesRegex(ValueError, "Do not increase renderer WRAM"):
                            bake(cache, output, edge_samples=8, source_textured=True)
                    cache.model = lambda *args, **kwargs: []
                    self.assertEqual(bake(cache, output, source_textured=True), (b"", None))
                    sky_api.sky_model_name = lambda cache, tag: None
                    self.assertEqual(bake(cache, output, source_textured=True), (b"", None))

    result = unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromTestCase(Tests))
    if not result.wasSuccessful():
        raise SystemExit(1)


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--self-test", action="store_true", help="run synthetic-only regressions and compiler smoke")
    args = parser.parse_args()
    if args.self_test:
        _self_test()
    else:
        parser.error("only --self-test is supported; use bake() for owner integration")
