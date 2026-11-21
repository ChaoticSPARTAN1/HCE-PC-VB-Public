"""Cook a bounded Battle Creek diffuse-texture experiment from local map data."""

import math
import struct

import numpy as np

import bspc


MATERIALS = ("metal panels generic ext", "metal flat generic")
SIZES = (8, 16, 32, 64)


def wall_charts(mesh, materials, to_world):
    data = mesh.read_bytes()
    _, count, _, _ = struct.unpack_from("<8sIII", data)
    vertices = np.frombuffer(data, dtype="<f4", count=count * 13, offset=20).reshape(-1, 13)
    points = np.asarray([to_world(vertex) for vertex in vertices])
    charts = []
    for a, b, c, material in struct.iter_unpack("<4I", data[20 + count * 52:]):
        info = materials[material]
        name = info["receipt"]["shader"].rsplit("\\", 1)[-1]
        if name not in MATERIALS or info["mode"] != "opaque" or info["diffuse"] is None:
            continue
        ids = [a, b, c]
        triangle = points[ids]
        normal = bspc.face_normal(triangle)
        if normal is None or abs(normal[1]) > 0.0002:
            continue
        nx, _, nz = normal
        horizontal = math.hypot(nx, nz)
        nx, nz = nx / horizontal, nz / horizontal
        if (nx if abs(nx) >= abs(nz) else nz) < 0:
            nx, nz = -nx, -nz
        tangent = triangle[:, 0] * nz - triangle[:, 2] * nx
        coordinates = np.column_stack((tangent, triangle[:, 1]))
        basis = (coordinates[1:] - coordinates[0]).T
        if abs(np.linalg.det(basis)) < 0.002:
            continue
        inverse = np.linalg.inv(basis)
        uv = vertices[ids, 6:8].astype(float)
        slopes = inverse.T @ (uv[1:] - uv[0])
        if (abs(slopes[1, 0]) > 0.002 or not 0.04 <= abs(slopes[1, 1]) <= 2
                or np.max(np.abs(slopes)) > 4):
            continue
        offset = uv[0] - coordinates[0] @ slopes
        # Integer UV repeats do not change the material. Canonical offsets also
        # allow neighboring source triangles to share a chart across BSP splits.
        plane = nx * triangle[0, 0] + nz * triangle[0, 2]
        descriptor = (nx, nz, plane, slopes[0, 0], offset[0] % 1,
                      slopes[0, 1], slopes[1, 1], offset[1] % 1)
        charts.append((descriptor, coordinates[0], inverse, material))
    return charts


def packed_material(texture):
    # Average the decoded 32x32 luminance into 16x16 and preserve differences
    # around each face's baked shade in the native three visible intensities.
    pixels = texture.reshape(16, 2, 16, 2).mean(axis=(1, 3))
    low, high = np.quantile(pixels, (0.08, 0.92))
    if high - low < 0.04:
        return None
    detail = np.clip((pixels - np.median(pixels)) * (1.5 / (high - low)), -1, 1)
    rows = []
    for shade in (1, 2, 3):
        indices = np.clip(np.rint(shade + detail), 1, 3).astype(int)
        for sign in (1, -1):
            for height in SIZES:
                for u in range(16):
                    for word in range(max(1, height // 16)):
                        rows.append(sum(int(indices[(sign * (word * 16 + row) * 16 // height) % 16, u])
                                        << (2 * row) for row in range(16)))
    return rows


def bake(mesh, bsp, materials, header, to_world):
    """Attach texture IDs after the normal BSP and geometry checks have passed."""
    charts = wall_charts(mesh, materials, to_world)
    if not charts:
        raise ValueError("Battle Creek has no qualifying source wall charts")
    samples, starts, inverses, source_materials = zip(*charts, strict=True)
    values = np.asarray(samples)
    starts, inverses = np.asarray(starts), np.asarray(inverses)
    normals, distances = values[:, :2], values[:, 2]
    compiled = bytearray(bsp)
    _, _, nv, npoly, ni = struct.unpack_from("<5I", bsp)
    verts = np.frombuffer(bsp, dtype="<i4", count=3 * nv, offset=32).reshape(-1, 3) / 65536
    polys = 32 + 12 * nv
    indices = np.frombuffer(bsp, dtype="<u2", count=ni, offset=polys + npoly * 8)
    material_tables, planes = {}, {}
    tagged = 0
    for i in range(npoly):
        offset = polys + 8 * i
        first, n, shade, style = struct.unpack_from("<IBBH", bsp, offset)
        if style or not 2 <= shade <= 6:
            continue
        polygon = verts[indices[first:first + n]]
        vertical = np.abs(polygon[:, (0, 2)] @ normals.T - distances).max(axis=0) < 0.001
        eligible = np.flatnonzero(vertical)
        if not eligible.size:
            continue
        points = np.vstack((polygon, (polygon + np.roll(polygon, -1, axis=0)) / 2, polygon.mean(axis=0)))
        tangents = points[:, 0, None] * values[eligible, 1] - points[:, 2, None] * values[eligible, 0]
        local = np.stack((tangents, np.broadcast_to(points[:, 1, None], tangents.shape)), axis=-1)
        weights = np.einsum("cij,pcj->pci", inverses[eligible], local - starts[eligible])
        contains = (weights >= -0.002).all(axis=-1) & (weights.sum(axis=-1) <= 1.002)
        for j in np.flatnonzero(contains[-1]):
            source = eligible[j]
            material = source_materials[source]
            descriptor = values[source]
            diff = values[eligible] - descriptor
            diff[:, (4, 7)] -= np.rint(diff[:, (4, 7)])
            same_chart = (np.abs(diff) < 0.0005).all(axis=-1)
            same_chart &= np.asarray([source_materials[k] == material for k in eligible])
            if not contains[:, same_chart].any(axis=1).all():
                continue
            name = materials[material]["receipt"]["shader"]
            if name not in material_tables:
                table = packed_material(materials[material]["diffuse"])
                material_tables[name] = (len(material_tables), table, materials[material]["receipt"])
            table_id, table, _ = material_tables[name]
            if table is None:
                continue
            key = tuple(bspc.to_fx(value) for value in descriptor) + (table_id,)
            plane_id = planes.setdefault(key, len(planes) + 1)
            if plane_id >= 1 << 14:
                raise ValueError("Battle Creek texture IDs exceed polygon field")
            struct.pack_into("<H", compiled, offset + 6, plane_id << 2)
            tagged += 1
            break
    if not tagged:
        raise ValueError("Battle Creek has no qualifying textured BSP polygons")
    # A low-contrast source bitmap may have no usable table, so reserve its
    # slot to preserve the indices of the other material.
    stride = 6 * 16 * sum(max(1, height // 16) for height in SIZES)
    with header.open("w", encoding="ascii") as f:
        f.write("/* Generated from local Battle Creek map textures. */\n")
        f.write("static const wall_chart wall_charts[] = {\n")
        for plane in planes:
            f.write("    {" + ", ".join(map(str, plane)) + "},\n")
        f.write("};\n")
        f.write(f"static const uint32_t wall_pixels[][{stride}] = {{\n")
        for _, table, _ in material_tables.values():
            f.write("    {\n")
            if table is None:
                f.write("        0,\n")
            else:
                for i in range(0, len(table), 8):
                    f.write("        " + ", ".join(f"0x{x:08x}u" for x in table[i:i + 8]) + ",\n")
            f.write("    },\n")
        f.write("};\n")
    return bytes(compiled), dict(polygons=tagged, charts=len(planes),
                                 texture_bytes=len(material_tables) * stride * 4,
                                 sources=[info for _, table, info in material_tables.values() if table is not None])
