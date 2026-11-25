"""Build local Virtual Boy content from owned map caches and GBA bakes."""
from collections import Counter, defaultdict
from itertools import chain
import hashlib
import heapq
import json
import math
import random
import os
import re
import shutil
from pathlib import Path
import struct
import subprocess
import sys
import wave

import numpy as np
from PIL import Image, ImageFilter

import bspc
import halo_materials
from halo_pc_scenario import retail_scenario
import halo_ring
import halo_viewmodels
from halo_vehicle_source import mounted_cameras, vehicle_contact_damage
from gen_art import font_c, gun_words, sprite_c

ROOT = Path(__file__).resolve().parents[1]
# IDs match the existing simulation's weapon roles.
WEAPONS = (
    ("pistol", "PISTOL"), ("assault_rifle", "ASSAULT RIFLE"),
    ("sniper_rifle", "SNIPER RIFLE"), ("shotgun", "SHOTGUN"),
    ("rocket_launcher", "ROCKET LAUNCHER"), ("fuel_rod", "FUEL ROD"),
    ("plasma_rifle", "PLASMA RIFLE"), ("flamethrower", "FLAMETHROWER"),
    ("plasma_pistol", "PLASMA PISTOL"), ("needler", "NEEDLER"),
)
# Xbox menu order, followed by the PC expansion order.
MAPS = (
    ("beavercreek", "Battle Creek"), ("sidewinder", "Sidewinder"),
    ("damnation", "Damnation"), ("ratrace", "Rat Race"), ("prisoner", "Prisoner"),
    ("hangemhigh", "Hang 'Em High"), ("chillout", "Chill Out"),
    ("carousel", "Derelict"), ("boardingaction", "Boarding Action"),
    ("bloodgulch", "Blood Gulch"), ("wizard", "Wizard"),
    ("putput", "Chiron TL-34"), ("longest", "Longest"),
    ("icefields", "Ice Fields"), ("deathisland", "Death Island"),
    ("dangercanyon", "Danger Canyon"), ("infinity", "Infinity"),
    ("timberland", "Timberland"), ("gephyrophobia", "Gephyrophobia"),
)
XBOX_MAP_COUNT = 13
ARENA_PACKS = {
    "classic": ("beavercreek", "longest", "wizard", "chillout", "carousel",
                "ratrace", "hangemhigh", "prisoner", "putput"),
    "xbox-outdoor": ("bloodgulch", "sidewinder"),
    "xbox-large": ("damnation", "boardingaction"),
    "pc-canyon": ("dangercanyon", "timberland"),
    "pc-ice-fields": ("icefields",),
    "pc-gephyrophobia": ("gephyrophobia",),
    "pc-death-island": ("deathisland",),
    "pc-infinity": ("infinity",),
}
ARENA_PACK_LABELS = {
    "classic": "Xbox Classic",
    "xbox-outdoor": "Xbox Outdoor",
    "xbox-large": "Xbox Large",
    "pc-canyon": "PC Canyon",
    "pc-ice-fields": "PC Ice Fields",
    "pc-gephyrophobia": "PC Gephyrophobia",
    "pc-death-island": "PC Death Island",
    "pc-infinity": "PC Infinity",
}
HALO_NAV_SHIFT = 11
HALO_NAV_WIDE_SHIFT = 12
MAX_HALO_NAV = 1 << HALO_NAV_WIDE_SHIFT
HALO_NAV_WIDE_MASK = MAX_HALO_NAV - 1
HALO_NAV_LADDER = 31
MAX_HALO_PICKUPS = 160
MAX_HALO_RENDER_NODES = 32768
MAX_HALO_COLLISION_DEPTH = 96
HALO_EYE_HALF_M = 0.050
MAX_HALO_VEHICLES = 48
SCALE = 3.048  # cache world unit documented by the extractor


def sha(path):
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def fx(number):
    return round(number * 65536)


def point(values, scale=SCALE):
    x, y, z = values[:3]
    return (x * scale, z * scale, -y * scale)


def nav_search_order(nav):
    """Median-split search rows reference original points and leave their IDs intact."""
    points = list(struct.iter_unpack("<3i", nav))
    count = len(points)
    # The native fast path uses this bound for both inputs to its distance.
    if not 1 < count < 16384 or any(abs(v) > 0x10000000 for p in points for v in p):
        return b""
    order = list(range(count))

    def partition(lo, hi):
        if hi - lo <= 8:
            return
        ids = order[lo:hi]
        widths = [(max(points[i][dim] for i in ids) - min(points[i][dim] for i in ids))
                  * (2 if dim == 1 else 1) for dim in range(3)]
        axis = max(range(3), key=widths.__getitem__)
        ids.sort(key=lambda i: (points[i][axis], i))
        order[lo:hi] = ids
        mid = (lo + hi) // 2
        order[mid] |= axis << 14
        partition(lo, mid)
        partition(mid + 1, hi)

    partition(0, count)
    return b"NDI1" + struct.pack("<%dH" % count, *order)


def pack_collision(nodes, planes):
    """Preserve exact planes and collapse open leaf IDs the game never reads."""
    if not 0 < len(nodes) <= 0xFFFE or not 0 < len(planes) <= 0x10000:
        raise ValueError("Collision BSP exceeds compact index limits")

    def child(index):
        if index < 0:
            return 0xFFFF if index == -1 else 0xFFFE
        if index >= len(nodes):
            raise ValueError("Collision BSP has an invalid child")
        return index

    packed = bytearray(struct.pack("<II", 0x80000000 | len(nodes), len(planes)))
    for plane, back, front in nodes:
        if not 0 <= plane < len(planes):
            raise ValueError("Collision BSP has an invalid plane index")
        packed.extend(struct.pack("<3H", plane, child(back), child(front)))
    packed.extend(bytes(-len(packed) % 4))
    packed.extend(b"".join(struct.pack("<4i", *plane) for plane in planes))
    return bytes(packed)


# ScenarioStructureBSPCollisionMaterial indices use the source MaterialType enum.
# Material families share a VB plate only where their source responses share it.
IMPACT_MATERIALS = {
    0: (1, "dirt"), 1: (2, "sand"), 2: (3, "stone"),
    5: (4, "metal"), 6: (4, "metal"), 7: (4, "metal"),
    28: (5, "water"), 29: (6, "leaves"),
}


def impact_materials(collision):
    """Export material families only when the BSP plane identifies one exactly."""
    materials = collision["materials"]
    planes = [set() for _ in collision["planes"]]
    source_counts = Counter()
    source_surfaces = []
    for plane, _, flags, _, material in collision["surfaces"]:
        # The current solid ray has no open-to-open/two-sided crossings.
        if flags & 1:
            continue
        index = plane & 0x7FFFFFFF
        source = materials[material]["material_type"] if material >= 0 else -1
        kind, name = IMPACT_MATERIALS.get(source, (0, "unrepresented"))
        planes[index].add(kind)
        source_counts[name] += 1
        source_surfaces.append((index, kind, name))
    packed = bytearray((len(planes) + 1) // 2)
    for index, kinds in enumerate(planes):
        if len(kinds) == 1:
            packed[index // 2] |= next(iter(kinds)) << (4 * (index & 1))
    counts = Counter(name for index, kind, name in source_surfaces if kind and len(planes[index]) == 1)
    return bytes(packed), dict(source="BSP collision surface material type",
                               classified_surfaces=dict(sorted(counts.items())),
                               source_solid_surfaces=dict(sorted(source_counts.items())),
                               mixed_planes=sum(len(kinds) > 1 for kinds in planes),
                               bytes=len(packed))


def hill_data(flags):
    groups = {}
    for row in flags:
        if row["type"] != 8:
            continue
        x, y, z = map(fx, point(row["position"]))
        groups.setdefault(row["usage_id"], {}).setdefault((x, z), y)

    hills, vertices, receipt = [], [], []
    for index, positions in sorted(groups.items()):
        outline = [(x, positions[x, z], z) for x, z in halo_ring.hull(sorted(positions))]
        if len(outline) < 3:
            continue
        xs, ys, zs = zip(*outline)
        bottom = min(ys) - fx(.1 * SCALE)
        top = max(ys) + fx(.8 * SCALE)
        center = (round(sum(xs) / len(xs)), (min(ys) + max(ys)) // 2, round(sum(zs) / len(zs)))
        hills.append(struct.pack("<5iHH", *center, bottom, top, len(vertices), len(outline)))
        vertices.extend(outline)
        receipt.append(dict(id=index, vertices=len(outline), source_markers=len(positions)))
    if not receipt or receipt[0]["id"] != 0 or len(receipt) > 64:
        raise ValueError("Expected a primary hill and at most 64 valid hill regions")
    packed = b"".join(hills) + b"".join(struct.pack("<3i", *p) for p in vertices)
    return packed, receipt


def convert_mesh(path, materials=None, counts=None, surface_textures=None):
    data = path.read_bytes()
    magic, nv, nt, nm = struct.unpack_from("<8sIII", data)
    if magic != b"HCEMESH1" or len(data) != 20 + nv * 52 + nt * 16:
        raise ValueError("Invalid map mesh")
    vertices = list(struct.iter_unpack("<13f", data[20:20 + nv * 52]))
    positions = [point(v) for v in vertices]
    faces = []
    if materials is not None and len(materials) != nm:
        raise ValueError("Map mesh and material tables disagree")
    for a, b, c, material in struct.iter_unpack("<4I", data[20 + nv * 52:]):
        if max(a, b, c) >= nv or material >= nm:
            raise ValueError("Map mesh has invalid indices")
        pts = [positions[i] for i in (a, b, c)]
        normal = bspc.face_normal(pts)
        if normal is None:
            raise ValueError("Degenerate source face requires review")
        mean = point(tuple(sum(vertices[i][j] for i in (a, b, c)) for j in (3, 4, 5)), 1)
        if bspc.dot(normal, mean) < 0:
            pts.reverse()
            normal = tuple(-v for v in normal)
            winding_reversed = True
        else:
            winding_reversed = False
        # Preserve authored lighting differences across the ground and walls
        # without adding a texture pass or changing source geometry.
        light = sum(bspc.dot(vertices[i][10:13], (0.2126, 0.7152, 0.0722))
                    for i in (a, b, c)) / 3
        light = min(1.0, max(0.0, light))
        normal_shade = bspc.shade_for(normal) - 1
        shade = 1 + round(normal_shade * 0.4 + light * 3)
        if materials is not None:
            definition = materials[material]
            uvs = [vertices[i][6:8] for i in (a, b, c)]
            shade = halo_materials.shade(definition, uvs, light, shade)
            if shade is None:
                counts["discarded_unlit"] += 1
                continue
            counts[definition["mode"]] += 1
            style = definition["style"]
            if surface_textures:
                style = surface_textures.style(pts, uvs[::-1] if winding_reversed else uvs, material, style)
            faces.append((pts, shade, material, style))
        else:
            faces.append((pts, shade, material))
    return faces


def join_coplanar(faces):
    """Join convex neighbors on the same source material and shade."""
    edges = defaultdict(list)
    for i, (vertices, *_) in enumerate(faces):
        for k, a in enumerate(vertices):
            b, c = vertices[(k + 1) % 3], vertices[(k + 2) % 3]
            edges[(a, b)].append((i, c))
    joined, consumed = [], set()
    for i, (vertices, shade, material, *style) in enumerate(faces):
        if i in consumed:
            continue
        normal = bspc.face_normal(vertices)
        for k, a in enumerate(vertices):
            b, c = vertices[(k + 1) % 3], vertices[(k + 2) % 3]
            candidates = edges.get((b, a), ())
            if len(candidates) != 1:
                continue
            j, d = candidates[0]
            if j <= i or j in consumed or faces[j][1:] != faces[i][1:]:
                continue
            if abs(bspc.dot(normal, bspc.sub(d, a))) > 0.00005:
                continue
            boundary = [a, d, b, c]
            sides = [bspc.sub(boundary[(k + 1) % 4], boundary[k]) for k in range(4)]
            if any(bspc.dot(bspc.cross(sides[k], sides[(k + 1) % 4]), normal) <= 0
                   for k in range(4)):
                continue
            joined.append((boundary, shade, *style))
            consumed.add(j)
            break
        else:
            joined.append((vertices, shade, *style))
    return joined


def teleport_data(flags):
    exits = {}
    for row in flags:
        if row["type"] == 7:
            exits.setdefault(row["usage_id"], row)
    links = []
    for row in flags:
        if row["type"] != 6:
            continue
        target = exits.get(row["usage_id"])
        if target is None:
            raise ValueError("Teleporter entrance has no destination")
        delta = round((target["facing"] - row["facing"]) * 1024 / math.tau) & 1023
        links.append((tuple(map(fx, point(row["position"]))), tuple(map(fx, point(target["position"]))), delta))
    if len(links) >= HALO_NAV_LADDER:
        raise ValueError("Too many teleporters for the navigation encoding")
    return links


def objective_navigation(positions, edges, flags, nodes, planes, jump_edges):
    """Connect scenario markers via standable source BSP samples."""
    marks = {}
    for row in flags:
        if row["type"] in (0, 3) or (row["type"] == 2 and row["usage_id"] == 0):
            marks[tuple(map(fx, point(row["position"])))] = row["type"]
    if not marks:
        return []

    step, rise, body_radius, body_height = fx(.5), fx(.35), fx(.35), fx(1.8)
    plane_offset = fx(.015625)
    grid_radius = 56
    sample_layers = tuple(map(fx, (4.5, 3, 1.5, .4, 0, -1.5, -3, -4.5)))

    def solid(x, y, z):
        child = 0
        while child >= 0:
            plane, back, front = nodes[child]
            nx, ny, nz, d = planes[plane]
            distance = ((nx * x) >> 16) + ((ny * y) >> 16) + ((nz * z) >> 16) - d
            child = front if distance >= 0 else back
        return child == -1

    def stand(p):
        x, y, z = p
        for px, pz in ((x, z), (x + body_radius, z), (x - body_radius, z),
                       (x, z + body_radius), (x, z - body_radius)):
            if any(solid(px, y + dy, pz) for dy in (fx(.45), fx(1.0), body_height)):
                return False
        return True

    def floor(x, y, z):
        def trace(child, top, bottom):
            while child >= 0:
                plane, back, front = nodes[child]
                nx, ny, nz, d = planes[plane]
                xz = ((nx * x) >> 16) + ((nz * z) >> 16) - d
                a = xz + ((ny * top) >> 16)
                b = xz + ((ny * bottom) >> 16)
                if (a >= 0) == (b >= 0):
                    child = front if a >= 0 else back
                    continue
                middle = top + (bottom - top) * a // (a - b)
                first, second = (front, back) if a >= 0 else (back, front)
                hit = trace(first, top, middle)
                if hit is not None:
                    return hit
                child, top = second, middle
            return top if child == -1 else None

        if solid(x, y, z):
            return None
        hit = trace(0, y, y - 3 * step)
        return None if hit is None else hit + plane_offset

    def walk(a, b, drop=rise):
        delta = tuple(y - x for x, y in zip(a, b, strict=True))
        count = max(1, math.ceil(math.hypot(delta[0], delta[2]) / step))
        last = a[1]
        for i in range(1, count + 1):
            x, _, z = tuple(p + d * i // count for p, d in zip(a, delta, strict=True))
            y = floor(x, last + rise, z)
            if y is None and drop > rise:
                y = floor(x, last - fx(1.0), z)
                if y is None:
                    y = floor(x, last - fx(2.5), z)
            if y is None or not last - drop <= y <= last + rise or not stand((x, y, z)):
                return False
            last = y
        return abs(last - b[1]) <= rise

    def clear_walk(a, b):
        dx, _, dz = (n - m for m, n in zip(a, b, strict=True))
        count = max(1, math.ceil(math.hypot(dx, dz) / fx(.125)))
        last = a[1]
        for i in range(1, count + 1):
            x, z = a[0] + dx * i // count, a[2] + dz * i // count
            y = floor(x, last + rise, z)
            if y is None or abs(y - last) > rise:
                return False
            if not stand((x, last, z)) or not stand((x, y, z)):
                return False
            last = y
        return abs(last - b[1]) <= rise

    def walk_route(target, nearby, layers=sample_layers, dense=False):
        # Search around the marker. Adjacent samples must have a walkable
        # height change and both endpoints must fit the VB standing body.
        x0, y, z0 = target
        valid = clear_walk if dense else walk
        sample_cache = {(0, 0): [target]}
        goal_grid = defaultdict(list)
        for _, i, p in nearby:
            gx, gz = round((p[0] - x0) / step), round((p[2] - z0) / step)
            for dx, dz in ((0, 0), (1, 0), (-1, 0), (0, 1), (0, -1)):
                goal_grid[gx + dx, gz + dz].append((i, p))

        def samples(gx, gz):
            key = (gx, gz)
            if key not in sample_cache:
                x, z = x0 + gx * step, z0 + gz * step
                samples = []
                for depth in layers:
                    hit = floor(x, y + depth, z)
                    if hit is not None and all(abs(hit - p[1]) > rise for p in samples) and stand((x, hit, z)):
                        samples.append((x, hit, z))
                sample_cache[key] = samples
            return sample_cache[key]

        start = (0, 0, target[1])
        previous, cost = {start: None}, {start: 0}
        queue = [(0, start)]
        while queue and len(cost) < 8000:
            distance, node = heapq.heappop(queue)
            if distance != cost[node]:
                continue
            gx, gz, gy = node
            here = (x0 + gx * step, gy, z0 + gz * step)
            goal = next((i for i, p in goal_grid[gx, gz] if abs(p[1] - gy) <= rise
                         and valid(here, p) and valid(p, here)), None)
            if goal is not None:
                route = []
                while node is not None:
                    a, b, h = node
                    route.append((x0 + a * step, h, z0 + b * step))
                    node = previous[node]
                # Keep turns and every short verified straight span.
                compact = [route[0]]
                j = 0
                while j + 1 < len(route):
                    k = min(j + (8 if dense else 6), len(route) - 1)
                    while k > j + 1 and not (valid(route[j], route[k]) and valid(route[k], route[j])):
                        k -= 1
                    compact.append(route[k])
                    j = k
                return goal, compact, True
            for dx, dz in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                a, b = gx + dx, gz + dz
                if max(abs(a), abs(b)) > grid_radius:
                    continue
                for _, h, _ in samples(a, b):
                    if abs(h - gy) > rise:
                        continue
                    if dense:
                        there = (x0 + a * step, h, z0 + b * step)
                        if not valid(here, there) or not valid(there, here):
                            continue
                    child = (a, b, h)
                    new_distance = distance + step + abs(h - gy)
                    if new_distance < cost.get(child, 1 << 31):
                        cost[child], previous[child] = new_distance, node
                        heapq.heappush(queue, (new_distance, child))

    result = []
    original_count = len(positions)
    for mark, kind in marks.items():
        x0, y0, z0 = mark
        y = floor(x0, y0 + rise, z0)
        if y is None or not stand((x0, y, z0)):
            continue
        target = (x0, y, z0)
        if kind == 3 and any(edges[i] and math.dist(p, target) < fx(.5)
                             for i, p in enumerate(positions[:original_count])):
            continue

        close_nodes = [(math.dist(p, target), i, p) for i, p in enumerate(positions[:original_count])
                       if edges[i] and abs(p[1] - y) < fx(7) and math.hypot(p[0] - x0, p[2] - z0) < fx(27)]
        nearby = sorted(close_nodes)
        path = None
        for distance, i, p in nearby[:8]:
            if distance <= fx(6) and walk(target, p) and walk(p, target):
                path = (i, [target], True)
                break
        if path is None:
            path = walk_route(target, nearby)
        if path is None:
            for distance, i, p in nearby[:12]:
                if distance <= fx(7) and p[1] > y and walk(p, target, fx(6)):
                    path = (i, [target], False)
                    break
        if path is not None:
            source, route, bidirectional = path
            if len(positions) + len(route) > MAX_HALO_NAV:
                break
            root_anchor = source
            for pos in route:
                finish = len(positions)
                positions.append(pos)
                edges[source].append(finish)
                edges.append([source] if bidirectional else [])
                source = finish
            if kind != 3 and bidirectional:
                # Give flag carriers access to every nearby source-clear exit.
                for distance, i, p in nearby[:24]:
                    if i != root_anchor and distance <= fx(12) and walk(target, p) and walk(p, target):
                        edges[source].append(i)
                        edges[i].append(source)
            result.append(dict(marker=mark, type=kind, nodes=len(route), target=source,
                               bidirectional=bidirectional))
    # A platform may have an outgoing drop but no authored graph link
    # back up the ramp. Only extend a flag pair that is disconnected in
    # one direction. Retain the flag node and its existing clear exits.
    flag_routes = [row for row in result if row["type"] == 0]

    def reachable(start):
        seen, queue = {start}, [start]
        while queue:
            for edge in edges[queue.pop()]:
                node = edge & HALO_NAV_WIDE_MASK
                if node not in seen:
                    seen.add(node)
                    queue.append(node)
        return seen

    for row in flag_routes:
        finish = row["target"]
        target = positions[finish]
        missing = set()
        for opponent in flag_routes:
            start = opponent["target"]
            other_component = reachable(start)
            if finish not in other_component:
                missing.update(other_component)
        if not missing:
            continue
        nearby = sorted((math.dist(p, target), i, p) for i, p in enumerate(positions[:original_count])
                        if i in missing and abs(p[1] - target[1]) < fx(7)
                        and math.hypot(p[0] - target[0], p[2] - target[2]) < fx(27))
        if not nearby:
            continue
        path = walk_route(target, nearby, (*sample_layers, fx(-6)))
        if path is None:
            continue
        start, route, _ = path
        if len(positions) + len(route) - 1 > MAX_HALO_NAV:
            continue
        for p in route[:-1]:
            middle = len(positions)
            positions.append(p)
            edges[start].append(middle)
            edges.append([start])
            start = middle
        edges[start].append(finish)
        edges[finish].append(start)
        row["return_ramp_nodes"] = len(route) - 1
    # A coarse walk edge can span a wall or the wrong level of a base.
    # Replace it only when it is the sole apparent connection to a flag
    # and a denser collision search finds a standable route to that base.
    if len(flag_routes) == 2:
        for flag, opponent in (flag_routes, flag_routes[::-1]):
            flag_node, opponent_node = flag["target"], opponent["target"]
            center = positions[flag_node]
            if flag_node not in reachable(opponent_node):
                continue
            close = {i for i, p in enumerate(positions[:original_count])
                     if abs(p[1] - center[1]) < fx(4)
                     and math.hypot(p[0] - center[0], p[2] - center[2]) < fx(24)}
            suspect = [(i, j) for i in sorted(close) for j in edges[i]
                       if j in close and (i, j) not in jump_edges
                       and abs(positions[i][1] - positions[j][1]) >= fx(.25)
                       and not clear_walk(positions[i], positions[j])]
            if not suspect:
                continue
            old_edges = {i: edges[i].copy() for i, _ in suspect}
            for i, j in suspect:
                edges[i].remove(j)
            exterior = reachable(opponent_node)
            path = None
            if flag_node not in exterior:
                nearby = sorted((math.dist(p, center), i, p) for i, p in enumerate(positions[:original_count])
                                if i in exterior and i in close)
                anchors = (i for i in reachable(flag_node) if i in close and i not in exterior)
                anchor = min(anchors, key=lambda i: (math.dist(center, positions[i]), i), default=None)
                if anchor is not None and nearby:
                    path = walk_route(positions[anchor], nearby, dense=True)
            if path is None or len(positions) + len(path[1]) - 1 > MAX_HALO_NAV:
                for i, row in old_edges.items():
                    edges[i] = row
                continue
            source, route, _ = path
            for p in route[:-1]:
                middle = len(positions)
                positions.append(p)
                edges[source].append(middle)
                edges.append([source])
                source = middle
            edges[source].append(anchor)
            edges[anchor].append(source)
            flag["verified_base_ramp_nodes"] = len(route) - 1
            flag["replaced_base_edges"] = suspect
    return result


def ladder_blocks_ascent(nodes, planes, centre, entry, nx, nz, half_width, top):
    """Prove a collision barrier too thick for a single ladder movement tick."""
    from gen_mechanics import MOVEMENT, TICK_HZ

    motion = {key: fx(value) for _, key, value, _ in MOVEMENT}
    radius = motion["ACTOR_RADIUS"]
    feet, head = motion["STEP_HEIGHT"], motion["ACTOR_HEIGHT"]
    grab = radius + 49938
    half_span = half_width + 9988
    max_rise = 399507 // TICK_HZ
    normal_length_sq = nx * nx + nz * nz
    if not normal_length_sq:
        return None

    def solid_box(x_lo, x_hi, y_lo, y_hi, z_lo, z_hi):
        pending = [0]
        while pending:
            node = pending.pop()
            if node < 0:
                if node != -1:
                    return False
                continue
            plane, back, front = nodes[node]
            px, py, pz, distance = planes[plane]
            low = (px * (x_lo if px >= 0 else x_hi)) >> 16
            high = (px * (x_hi if px >= 0 else x_lo)) >> 16
            low += (py * (y_lo if py >= 0 else y_hi)) >> 16
            high += (py * (y_hi if py >= 0 else y_lo)) >> 16
            low += (pz * (z_lo if pz >= 0 else z_hi)) >> 16
            high += (pz * (z_hi if pz >= 0 else z_lo)) >> 16
            if low < distance:
                pending.append(back)
            if high >= distance:
                pending.append(front)
        return True

    offsets = ((0, 0), (radius, 0), (-radius, 0), (0, radius), (0, -radius))
    body_levels = tuple(range(feet, head, fx(.25))) + (head,)

    def blocks(y, o0, o1, s0, s1, depth):
        # Invert ladder_contains even when the cooked normal is quantized.
        # The expanded input bounds cover rounding in both fixed-point dots.
        corners = [(centre[0] + ((out * nx - side * nz) << 16) // normal_length_sq,
                    centre[2] + ((out * nz + side * nx) << 16) // normal_length_sq)
                   for out in (o0,o1) for side in (s0,s1)]
        x_lo, x_hi = min(p[0] for p in corners), max(p[0] for p in corners) + 1
        z_lo, z_hi = min(p[1] for p in corners), max(p[1] for p in corners) + 1
        for dx, dz in offsets:
            for height in body_levels:
                if solid_box(x_lo + dx, x_hi + dx, y + height,
                             y + height + max_rise, z_lo + dz, z_hi + dz):
                    return True
        if not depth:
            return False
        if o1 - o0 > s1 - s0:
            mid = (o0 + o1) // 2
            return blocks(y, o0, mid, s0, s1, depth - 1) and blocks(y, mid, o1, s0, s1, depth - 1)
        mid = (s0 + s1) // 2
        return blocks(y, o0, o1, s0, mid, depth - 1) and blocks(y, o0, o1, mid, s1, depth - 1)

    for y in range(entry[1] + fx(1.5), top - max_rise, fx(.125)):
        if blocks(y, -8, grab + 8, -half_span - 8, half_span + 8, 7):
            return y, y + max_rise
    return None


def navigation(path, source_spawns, flags, teleporters, collision, gba_project, key, pc_flags=()):
    """Bind the GBA traversal cook to the selected map before adapting its graph."""
    text = path.read_text(encoding="ascii")
    def array(name):
        match = re.search(r"\b" + name + r"\[\d+\]\s*=\s*\{([^}]+)\}", text)
        if not match:
            raise ValueError(f"Missing navigation source array: {name}")
        return [int(x) for x in match[1].split(",") if x.strip()]

    stats = read_json(path.with_name("world_stats.json"))
    map_offset = stats.get("map_offset") or (0, 0, 0)
    ox, oy, oz = (round(value * 256) for value in map_offset)
    source_values = array("world_spawns")
    actual = [(source_values[i] + ox, source_values[i+2] + oy, source_values[i+3] & 65535)
              for i in range(0, len(source_values), 4)]
    expected = [(round(row["position"][0]*256), round(row["position"][1]*256),
                 round((math.pi/2-row["facing"])*65536/math.tau) & 65535)
                for row in source_spawns]
    if actual != expected:
        raise ValueError("GBA navigation build does not match source spawn positions and headings")

    traversal_dir = gba_project / "build/gen/maps" / key
    collision_path = traversal_dir / "src/collision/tables.json"
    traversal_path = traversal_dir / "traversal_cache.json"
    gba_collision = read_json(collision_path)
    for field in ("nodes", "leaves", "references", "nodes2d", "surfaces", "edges"):
        if gba_collision[field] != collision[field]:
            raise ValueError(f"{key}: GBA {field} differ from the selected collision BSP")
    for source, cooked in zip(collision["vertices"], gba_collision["vertices"], strict=True):
        if cooked[3] != source[3] or any(abs(c + delta - s) > 0.00001
                                         for c, delta, s in zip(cooked[:3], map_offset, source[:3])):
            raise ValueError(f"{key}: GBA collision vertices differ from the selected BSP")

    base = [array(name) for name in ("nav_nodes", "nav_start", "nav_list", "world_pickups", "world_spawns")]
    signature = hashlib.sha1()
    for data in (collision_path.read_bytes(), json.dumps(flags).encode(), json.dumps(base).encode(),
                 (gba_project / "tools/cook_traversal.py").read_bytes()):
        signature.update(data)
    if stats.get("collision_vertices_out_of_range"):
        signature.update((gba_project / "tools/collision_geometry.py").read_bytes())
    cache = read_json(traversal_path)
    if signature.hexdigest() != cache["key"]:
        raise ValueError(f"{key}: rebuild the GBA traversal bake for the selected map and retry")
    traversal = cache["result"]

    def position(x, y, z):
        return tuple(fx(v * SCALE / 256) for v in (x + ox, y + oz, -z - oy))

    def metres(value):
        return fx(value * SCALE / 256)

    values, offsets, edges, kinds = (traversal[k] for k in ("nodes", "start", "list", "kinds"))
    nodes = list(zip(values[::3], values[1::3], values[2::3], strict=True))
    count = len(nodes)
    if (not 0 < count <= MAX_HALO_NAV or len(offsets) != count + 1 or offsets[0] != 0
            or offsets[-1] != len(edges) or len(edges) != len(kinds) or offsets != sorted(offsets)
            or any(not 0 <= edge < count for edge in edges)):
        raise ValueError(f"{key}: invalid GBA traversal graph")
    positions = [position(*p) for p in nodes]
    report = traversal["report"]
    portal_edges = defaultdict(list)
    for i, (row, portal) in enumerate(zip(report["teleporters"], teleporters, strict=True), 1):
        entrance = position(*(round(v * 256) for v in row["entrance"]))
        destination = position(*(round(v * 256) for v in row["exit"]))
        if max(math.dist(entrance, portal[0]), math.dist(destination, portal[1])) > fx(.04):
            raise ValueError(f"{key}: traversal teleporter does not match the selected flag pair")
        portal_edges[row["a"], row["b"]].append(i)

    ladder_rows = [row for row in report["ladders"] if not row.get("skipped")]
    values = traversal["ladders"]
    ladders = bytearray()
    ladder_edges = set()
    blocked_ladder_edges = {}
    planes = [tuple(fx(v) for v in (*point(p, 1), p[3] * SCALE)) for p in collision["planes"]]
    if len(ladder_rows) > 255:
        raise ValueError(f"{key}: too many ladders for actor traversal state")
    records = (values[i:i + 12] for i in range(0, len(values), 12))
    for row, data in zip(ladder_rows, records, strict=True):
        cx, cz, nx, nz, width, bottom, top, lx, ly, lz, _, _ = data
        if not 0 <= row["a"] < count or not 0 <= row["b"] < count or width <= 0 or top <= bottom:
            raise ValueError(f"{key}: invalid ladder geometry")
        centre = position(cx, bottom, cz)
        entry = position(*(round(v * 256) for v in row["bottom"]))
        landing = position(lx, ly, lz)
        pair = (row["a"], row["b"])
        nx, nz, half_width, top = nx * 4, -nz * 4, metres(width), position(cx, top, cz)[1]
        ladders.extend(struct.pack("<13iHH", *entry, *landing, *centre, nx, nz, half_width, top, *pair))
        ladder_edges.add(pair)
        barrier = ladder_blocks_ascent(collision["nodes"], planes, centre, entry, nx, nz, half_width, top)
        if barrier is not None:
            blocked_ladder_edges[pair] = [height / 65536 for height in barrier]

    rows = [[] for _ in positions]
    jump_edges = {}
    retained_ladder_edges = 0
    for start in range(count):
        for i in range(offsets[start], offsets[start + 1]):
            finish, kind = edges[i], kinds[i]
            if kind in (0, 255):
                rows[start].append(finish)
            elif kind == 1:
                rows[start].append(finish | (portal_edges[start, finish].pop(0) << HALO_NAV_WIDE_SHIFT))
            elif kind == 2:
                if (start, finish) not in ladder_edges:
                    raise ValueError(f"{key}: traversal ladder edge has no ladder")
                if (start, finish) not in blocked_ladder_edges:
                    rows[start].append(finish | (HALO_NAV_LADDER << HALO_NAV_WIDE_SHIFT))
                    retained_ladder_edges += 1
            elif 3 <= kind < 255:
                rows[start].append(finish)
                jump_edges[start, finish] = max(1, kind - 3)
    objective_paths = objective_navigation(positions, rows, chain(flags, pc_flags), collision["nodes"],
                                           planes, jump_edges)
    shift = HALO_NAV_WIDE_SHIFT if len(positions) > 1 << HALO_NAV_SHIFT else HALO_NAV_SHIFT
    index_mask = (1 << shift) - 1
    ladder_kind = 0xFFFF >> shift
    if len(teleporters) >= ladder_kind:
        raise ValueError(f"{key}: too many teleporters for a {shift}-bit navigation index")
    rom_offsets, rom_edges = [0], []
    for row in rows:
        if len(row) > 255:
            raise ValueError(f"{key}: navigation node exceeds the packed bot search scratch width")
        for edge in row:
            node, kind = edge & HALO_NAV_WIDE_MASK, edge >> HALO_NAV_WIDE_SHIFT
            if kind == HALO_NAV_LADDER:
                kind = ladder_kind
            if (node >= len(positions) or node > index_mask or
                    (kind == ladder_kind and node == index_mask) or
                    (kind != ladder_kind and kind > len(teleporters))):
                raise ValueError(f"{key}: invalid runtime navigation edge")
            rom_edges.append(node | (kind << shift))
        rom_offsets.append(len(rom_edges))
    if len(rom_edges) > 65535:
        raise ValueError("Navigation edges exceed the 16-bit offset limit")
    if any(portal_edges.values()):
        raise ValueError(f"{key}: traversal graph omits a source teleporter")
    nav = b"".join(struct.pack("<3i", *pos) for pos in positions)
    graph = struct.pack(f"<{len(rom_offsets) + len(rom_edges)}H", *rom_offsets, *rom_edges)
    jumps = b"".join(struct.pack("<HHI", start, finish, fx(distance * SCALE / 16))
                     for (start, finish), distance in sorted(jump_edges.items()))
    return nav, graph, bytes(ladders), jumps, dict(nodes=len(positions), index_bits=shift,
                                                  edges=len(rom_edges), max_degree=max(map(len, rows)),
                                                  ladders=len(ladder_rows),
                                                  ladder_edges=retained_ladder_edges,
                                                  blocked_ladder_routes=[dict(start=a, end=b, barrier_m=span)
                                                                         for (a, b), span in blocked_ladder_edges.items()],
                                                  portal_edges=len(teleporters),
                                                  directed_drop_edges=kinds.count(255), jump_edges=len(jump_edges),
                                                  race_routes=[row for row in objective_paths if row["type"] == 3],
                                                  other_objective_routes=[row for row in objective_paths if row["type"] != 3],
                                                  sha256=sha(traversal_path))


def qualify_geometry(candidates, fallback, output, *, surface_textures=False):
    """Select the smallest BSP that agrees with the unsplit reference."""
    from halo_nav_bridge import find_host_gcc

    compiler = find_host_gcc()
    if not compiler:
        raise FileNotFoundError("Host GCC is required for geometry validation (set HCE_VB_HOST_GCC or add gcc to PATH)")
    env = os.environ.copy()
    env["PATH"] = str(Path(compiler).parent) + os.pathsep + env["PATH"]
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    exe = output / "geometry-host.exe"
    subprocess.run([compiler, "-std=c99", "-O2", "-DVBE_COMPACT_NODES", "-DVBE_PACKED_BOUNDS",
                    *(["-DVBE_SURFACE_STYLES"] if surface_textures else []),
                    f"-DVBE_MAX_NODES={MAX_HALO_RENDER_NODES}",
                    "-Iengine/include", "-Iengine/src", "engine/src/vbe.c",
                    "engine/host/host_main.c", "-o", str(exe)], cwd=ROOT, env=env, check=True)
    checks = {}
    preferred = sorted(candidates, key=lambda x: (x[1][1], x[0].stat().st_size))
    for row in chain(preferred, fallback):
        path, counts, _, label, _ = row
        if counts[3] > MAX_HALO_RENDER_NODES:
            checks[label] = {"passed": False, "reason": "node budget"}
            continue
        if counts[1] > 0xFFFF:
            checks[label] = {"passed": False, "reason": "compact polygon index budget"}
            continue
        packed = path.with_name(path.stem + "-compact.bsp")
        packed.write_bytes(bspc.compact_nodes(path.read_bytes(), packed_bounds=True))
        frames = output / f"geometry-{label}"
        frames.mkdir(exist_ok=True)
        cameras = output / "battle-creek-cameras.txt"
        with (frames / "stats.jsonl").open("w", encoding="utf-8") as stats:
            subprocess.run([str(exe), str(packed), str(cameras), str(frames)], cwd=ROOT,
                           env=env, stdout=stats, check=True, timeout=30)
        comparison = subprocess.run(
            [sys.executable, "-B", str(ROOT/"tools/ref_compare.py"),
             str(output/"battle-creek-reference.obj"), str(cameras), str(frames)],
            cwd=ROOT, env=env, capture_output=True, text=True, timeout=30)
        (frames / "comparison.log").write_text(comparison.stdout + comparison.stderr, encoding="utf-8")
        match = re.search(r"worst mismatch ([0-9.]+)%, images over ([0-9.]+)%: (\d+) of (\d+)",
                          comparison.stdout)
        if not match:
            raise ValueError(f"No geometry comparison result for {label}")
        worst, limit, failures, images = match.groups()
        passed = comparison.returncode == 0 and int(failures) == 0 and int(images) == 24
        checks[label] = dict(passed=passed, worst_mismatch_percent=float(worst),
                             limit_percent=float(limit), failures=int(failures), images=int(images))
        print(f"Geometry {label}: {worst}% worst mismatch, {failures}/{images} above {limit}%", flush=True)
        if passed:
            return (packed, *row[1:]), checks
    raise ValueError(f"No BSP passed the stereo geometry check in {output.name}")


def vehicle_placements(instances, *, xbox=False):
    vehicle_kinds = {r"vehicles\rwarthog\rwarthog": 0,
                     r"vehicles\c gun turret\c gun turret_mp": 1,
                     r"vehicles\warthog\warthog": 2,
                     r"vehicles\warthog\mp_warthog": 2,
                     r"vehicles\ghost\ghost_mp": 3,
                     r"vehicles\banshee\banshee_mp": 4,
                     r"vehicles\scorpion\scorpion_mp": 5}
    packed, placed = [], Counter()
    for row in instances:
        kind = vehicle_kinds.get(row["tag"])
        if kind is None or row["not_placed"] & 1:
            continue
        flags = row["multiplayer_spawn_flags"]
        allowed = (flags >> 8) & 15
        default = flags & 15
        if xbox and not flags:
            allowed = default = 15  # Xbox scenarios predate PC's per-placement mode bits.
        if not (allowed | default):
            continue
        yaw = round((row["rotation"][0] + math.pi / 2) * 1024 / math.tau) & 1023
        team = row["multiplayer_team"] if row["multiplayer_team"] in (0, 1) else 3
        packed.append(struct.pack("<3iHBB", *(fx(x) for x in point(row["position"])),
                                  yaw, (allowed << 4) | kind, (default << 4) | team))
        placed[kind] += 1
    if len(packed) > MAX_HALO_VEHICLES:
        raise ValueError("Too many vehicle placements for the current runtime")
    return packed, placed


def supports_mode(row, mode):
    return mode in row["types"] or 12 in row["types"] or (
        mode in (2, 3, 4, 5) and 13 in row["types"]) or (
        mode in (2, 3, 4) and 14 in row["types"])

def spawn_placements(source_spawns):
    slayer_spawns = [row for row in source_spawns if supports_mode(row, 2)]
    spawn_teams = [sum(row["team"] == team for row in slayer_spawns) for team in (0, 1)]
    team_specific = min(spawn_teams) >= 2
    spawns, cameras = [], []
    ctf_teams = [0, 0]
    king_starts = oddball_starts = race_starts = 0
    for row in source_spawns:
        modes = int(supports_mode(row, 2))
        if supports_mode(row, 4):
            modes |= 8
            king_starts += 1
        if supports_mode(row, 3):
            modes |= 16
            oddball_starts += 1
        if supports_mode(row, 5):
            modes |= 32
            race_starts += 1
        if row["team"] in (0, 1) and supports_mode(row, 1):
            modes |= 2 << row["team"]
            ctf_teams[row["team"]] += 1
        if not modes:
            continue
        xyz = point(row["position"])
        yaw = round((row["facing"] + math.pi / 2) * 1024 / math.tau) & 1023
        if modes & 1 and len(cameras) < 12:
            cameras.append(f"{xyz[0]:.8f} {xyz[1]+1.62:.8f} {xyz[2]:.8f} {yaw} 0 {HALO_EYE_HALF_M:.4f}")
        team = row["team"] if team_specific and row["team"] in (0, 1) else 255
        spawns.append(struct.pack("<3iHBB", *(fx(x) for x in xyz), yaw, team, modes))
    if not slayer_spawns or min(ctf_teams) < 2 or not king_starts or not oddball_starts or not race_starts:
        raise ValueError("Missing required multiplayer starts")
    return spawns, cameras, dict(
        spawns=len(slayer_spawns), spawn_mode="team" if team_specific else "shared",
        ctf=ctf_teams, king=king_starts, oddball=oddball_starts, race=race_starts)


def objective_placements(netgame):
    hills, hill_receipt = hill_data(netgame)
    ball = next((row for row in netgame if row["type"] == 2 and row["usage_id"] == 0), None)
    if ball is None:
        raise ValueError("Missing the primary Oddball spawn")
    flag_rows = sorted((row for row in netgame if row["type"] == 0),
                       key=lambda row: row["usage_id"])
    if [row["usage_id"] for row in flag_rows] != [0, 1]:
        raise ValueError("Expected one source CTF flag per team")
    flags = b"".join(struct.pack("<3iI", *(fx(x) for x in point(row["position"])), row["usage_id"])
                     for row in flag_rows)
    race_flags = sorted((row for row in netgame if row["type"] == 3), key=lambda row: row["usage_id"])
    race_ids = [row["usage_id"] for row in race_flags]
    if len(race_ids) < 2 or len(race_ids) != len(set(race_ids)) or any(not 0 <= i < 32 for i in race_ids):
        raise ValueError("Invalid source Race checkpoint IDs")
    race_checkpoints = b"".join(struct.pack("<3i", *(fx(x) for x in point(row["position"])))
                                for row in race_flags)
    race_vehicle_flags = [row for row in netgame if row["type"] == 4]
    if len(race_vehicle_flags) > 32:
        raise ValueError("Too many Race vehicle markers")
    race_vehicle_points = b"".join(struct.pack("<3iHBB", *(fx(x) for x in point(row["position"])),
        round((row["facing"] + math.pi / 2) * 1024 / math.tau) & 1023, 0, 255) for row in race_vehicle_flags)
    ball_position = struct.pack("<3i", *(fx(x) for x in point(ball["position"])))
    return (flags, hills, ball_position, race_checkpoints, race_vehicle_points), dict(
        flags=flag_rows, hills=hill_receipt, ball=ball, race_ids=race_ids,
        race_vehicle_count=len(race_vehicle_flags))


def item_placements(equipment, collections):
    aliases = {name.replace("_", " "): i for i, (name, _) in enumerate(WEAPONS)}
    aliases.update({"plasma cannon": 5, "plasma_cannon": 5, "mp_needler": 9,
                    "flame thrower": 7, "frag grenade": 10, "plasma grenade": 11,
                    "health pack": 12, "over shield": 13, "active camouflage": 14})
    items, skipped = [], []
    powerup_kinds = ("active camouflage", "over shield", "health pack")
    mixed_powerups = []
    for row in equipment:
        modes = ((int(supports_mode(row, 5)) << 27) | (int(row["slayer"]) << 29) | (int(supports_mode(row, 1)) << 30) |
                 (int(supports_mode(row, 4)) << 31) | (int(supports_mode(row, 3)) << 28))
        if not modes:
            continue
        names = [item["item"].rsplit(chr(92), 1)[-1] for item in row["items"]]
        if len(names) == 1 and names[0] in aliases:
            kind = aliases[names[0]]
        elif len(names) > 1 and all(name in powerup_kinds for name in names):
            weights = Counter()
            for name, item in zip(names, row["items"], strict=True):
                weight = item["weight"]
                if not math.isfinite(weight) or weight < 0:
                    raise ValueError("Invalid source powerup weight")
                weights[name] += weight
            camo, shield, health = (weights[name] for name in powerup_kinds)
            total = camo + shield + health
            if total <= 0:
                raise ValueError("Source powerup collection has no positive weight")
            limits = round(65536 * camo / total), round(65536 * (camo + shield) / total)
            kind = 128 + collections.setdefault(limits, len(collections))
            if kind > 255:
                raise ValueError("Too many distinct powerup collections")
            mixed_powerups.append(dict(position=row["position"], weights=dict(weights)))
        else:
            skipped.append(names)
            continue
        items.append(struct.pack("<3iI", *(fx(x) for x in point(row["position"])),
                                 kind | (row["respawn_seconds"] << 8) | modes))
    if len(items) > MAX_HALO_PICKUPS:
        raise ValueError("Too many pickups for the current runtime")
    return items, skipped, mixed_powerups


def pc_scenario_overlay(source, nodes, planes, collections):
    pc_spawns, pc_flags, pc_items, pc_vehicles, source_info = source
    spawns, _, spawn_info = spawn_placements(pc_spawns)
    items, skipped, mixed = item_placements(pc_items, collections)
    if skipped:
        raise ValueError(f"Unsupported retail PC equipment placements: {skipped}")
    vehicles, placed = vehicle_placements(pc_vehicles)
    objectives, objective_info = objective_placements(pc_flags)
    flags, hills, ball, race_checkpoints, race_vehicles = objectives
    placement_groups = (
        ("player start", 1.62, pc_spawns), ("pickup", .4, pc_items), ("vehicle", .5, pc_vehicles),
        ("objective", .5, (row for row in pc_flags if row["type"] in (0, 2, 3, 4))),
    )
    for kind, height, placements in placement_groups:
        for row in placements:
            x, y, z = map(fx, point(row["position"]))
            y += fx(height)
            node = 0
            while node >= 0:
                plane, back, front = nodes[node]
                nx, ny, nz, distance = planes[plane]
                projection = ((nx * x) >> 16) + ((ny * y) >> 16) + ((nz * z) >> 16)
                node = front if projection >= distance else back
            if node == -1:
                raise ValueError(f"A retail PC {kind} is inside the shared Xbox collision geometry")

    sections = (b"".join(spawns), b"".join(items), b"".join(vehicles), flags, hills,
                ball, race_checkpoints, race_vehicles)
    counts = (len(spawns), len(items), len(vehicles), len(objective_info["flags"]),
              len(objective_info["hills"]), len(objective_info["race_ids"]), objective_info["race_vehicle_count"])
    header = struct.Struct("<15I")
    offsets = [header.size]
    for section in sections[:-1]:
        offsets.append(offsets[-1] + len(section))
    payload = header.pack(*counts, *offsets) + b"".join(sections)
    return payload, dict(**source_info, bytes=len(payload), sha256=hashlib.sha256(payload).hexdigest(),
                         spawns=len(spawns), slayer_spawns=spawn_info["spawns"], pickups=len(items),
                         vehicles=dict(sorted(placed.items())), vehicle_mode_flags="allowed and default",
                         objectives=objective_info,
                         mixed_powerups=mixed, geometry="Shared Xbox BSP, ladders and teleport routes")


def compile_map(extracted, output, gba_world, gba_project, key, collections, *, xbox=False, pc_source=None,
                map_cache=None, packed_collision=False, wall_textures=False, surface_textures=False):
    title = dict(MAPS)[key]
    material_rows = read_json(extracted / "materials.json")["materials"]
    materials = halo_materials.read(map_cache, material_rows) if map_cache is not None else None
    material_counts = Counter()
    surface_bake = None
    if surface_textures:
        from halo_surface_textures import SurfaceTextures

        halo_materials.read_detail(map_cache, materials)
        surface_bake = SurfaceTextures(materials)
    source = convert_mesh(extracted / "render_mesh.bin", materials, material_counts, surface_bake)
    faces = [(vertices, shade, *style) for vertices, shade, _, *style in source]
    merged = join_coplanar(source)
    candidates = []

    def compile_candidate(label, mesh, weight, *, vertical_threshold=0):
        candidate = output / f"battle-creek-{label}.bsp"
        counts = bspc.compile_faces(mesh, candidate, weight=weight, vertical_threshold=vertical_threshold)
        entry = (candidate, counts, weight, label, len(mesh))
        candidates.append(entry)
        return entry

    for label, mesh, weight in (("baseline", faces, 6), ("weighted", faces, 24),
                                ("merged", merged, 24), ("merged-heavy", merged, 96)):
        compile_candidate(label, mesh, weight)
    if len(merged) >= 512 and not (wall_textures or surface_textures):
        # Outdoor and large arenas benefit from axial vertical partitions.
        # The same unsplit-source stereo check qualifies every candidate.
        compile_candidate("merged-spatial", merged, 24, vertical_threshold=64)
        compile_candidate("merged-spatial-32", merged, 24, vertical_threshold=32)

    def fallback():
        yield compile_candidate("merged-balanced", merged, 12)
    with (output / "battle-creek-reference.obj").open("w", encoding="ascii") as f:
        f.write("# Source triangles in target metres, before BSP optimization\n")
        for i, (vertices, shade, *style) in enumerate(faces):
            name = f"vbe_shade_{shade}"
            if style and style[0] & 3:
                name += f"_style_{style[0] & 3}"
            f.write(f"usemtl {name}\n")
            for vertex in vertices:
                f.write("v %.12g %.12g %.12g\n" % vertex)
            f.write("f %d %d %d\n" % (3*i+1, 3*i+2, 3*i+3))
    col = read_json(extracted / "collision.json")
    nodes, planes = col["nodes"], col["planes"]
    def depth(index, active):
        if index < 0:
            if index != -1 and not 0 <= index + (1 << 31) < len(col["leaves"]):
                raise ValueError("Invalid collision leaf")
            return 0
        if index in active or index >= len(nodes) or len(active) >= MAX_HALO_COLLISION_DEPTH:
            raise ValueError("Invalid or too deep collision BSP")
        plane, back, front = nodes[index]
        if not 0 <= plane < len(planes):
            raise ValueError("Invalid collision plane")
        return 1 + max(depth(back, active | {index}), depth(front, active | {index}))
    max_depth = depth(0, set())
    collision_planes = [tuple(fx(v) for v in (*point(p, 1), p[3] * SCALE)) for p in planes]
    if packed_collision:
        collision = pack_collision(nodes, collision_planes)
    else:
        collision = (struct.pack("<II", len(nodes), len(planes))
                     + b"".join(struct.pack("<iii", *n) for n in nodes)
                     + b"".join(struct.pack("<4i", *p) for p in collision_planes))
    impact_lookup, impact_receipt = impact_materials(col)
    source_spawns = read_json(extracted / "spawns.json")

    spawns, cameras, spawn_info = spawn_placements(source_spawns)
    (output / "battle-creek-cameras.txt").write_text("\n".join(cameras) + "\n", encoding="ascii")
    netgame = read_json(extracted / "netgame.json")["flags"]
    teleporters = teleport_data(netgame)
    objectives, objective_info = objective_placements(netgame)
    flags, hills, ball, race_checkpoints, race_vehicle_points = objectives
    (best, counts, weight, label, input_faces), geometry_checks = qualify_geometry(
        candidates, fallback(), output, surface_textures=surface_textures)
    bsp = best.read_bytes()
    texture_receipt = {}
    if surface_bake:
        texture_receipt["surface_textures"] = surface_bake.write(output / "halo_surface_textures.h")
    if wall_textures:
        import halo_wall_textures

        bsp, receipt = halo_wall_textures.bake(extracted / "render_mesh.bin", bsp, materials,
                                               output / "halo_wall_textures.h", point)
        texture_receipt["wall_textures"] = receipt
    items, skipped, mixed_powerups = item_placements(read_json(extracted / "items.json")["equipment"], collections)
    nav, hops, ladders, jumps, traversal = navigation(gba_world, source_spawns, netgame, teleporters, col,
                                                       gba_project, key, pc_source[1] if pc_source else ())
    vehicles = read_json(extracted / "objects.json")["vehicles"]["instances"]
    vehicle_tags = Counter(row["tag"] for row in vehicles)
    vehicle_rows, placed = vehicle_placements(vehicles, xbox=xbox)
    pc_rules, pc_rules_info = pc_scenario_overlay(pc_source, nodes, collision_planes, collections) if pc_source else (b"", None)
    sections = [bsp, collision + impact_lookup, bytes(4), nav + nav_search_order(nav), hops, b"".join(spawns), b"".join(items),
                b"".join(vehicle_rows), flags, hills,
                b"".join(struct.pack("<6iHH", *entrance, *destination, yaw, 0)
                         for entrance, destination, yaw in teleporters),
                ball, ladders,
                race_checkpoints, race_vehicle_points, pc_rules, jumps]
    sizes = [len(bsp), 0, 1, 1, traversal["nodes"], len(spawns), len(items), len(vehicle_rows),
             len(objective_info["flags"]), len(objective_info["hills"])]
    header_format = "<I24s33I"
    header_size = struct.calcsize(header_format)
    offsets, body = [], bytearray()
    for section in sections:
        offsets.append(header_size + len(body))
        body.extend(section)
        body.extend(bytes(-len(body) % 4))
    header = struct.pack(header_format, 0x414E5249, title.upper().encode("ascii"), *sizes, *offsets[:10],
                         len(teleporters), offsets[10], offsets[11], traversal["ladders"], offsets[12],
                         len(objective_info["race_ids"]), offsets[13], objective_info["race_vehicle_count"], offsets[14],
                         int(not xbox), offsets[15] if pc_rules else 0,
                         traversal["jump_edges"], offsets[16])
    material_receipt = halo_materials.report(material_rows, materials, material_counts) if materials is not None else None
    return header + body, dict(source_triangles=sum(row["triangles"] for row in material_rows),
                render_polygons=counts[1], render_nodes=counts[3],
                render_bytes=len(bsp), bsp_version=3, bsp_bytes_saved=counts[3] * 20 - 4,
                bsp_bound_step_m=2 ** (struct.unpack_from("<I", bsp, 28)[0] - 16),
                split_weight=weight, geometry_variant=label,
                lighting="Source vertex lighting, diffuse and self-illumination sampled per face",
                materials=material_receipt, eye_half_m=HALO_EYE_HALF_M,
                render_input_faces=input_faces, coplanar_pairs=len(faces)-len(merged),
                split_candidates={key: n[1] for _, n, _, key, _ in candidates}, geometry_checks=geometry_checks,
                collision_nodes=len(nodes), collision_depth=max_depth, collision_bytes=len(collision),
                collision_impact_materials=impact_receipt,
                collision_node_stride=6 if packed_collision else 12,
                collision_bytes_saved=8 + len(nodes) * 12 + len(planes) * 16 - len(collision),
                spawns=spawn_info["spawns"], spawn_mode=spawn_info["spawn_mode"],
                ctf=dict(team_spawns=spawn_info["ctf"], flags=objective_info["flags"]),
                king=dict(spawns=spawn_info["king"], hills=objective_info["hills"]),
                oddball=dict(spawns=spawn_info["oddball"], ball=objective_info["ball"]),
                race=dict(spawns=spawn_info["race"], checkpoint_ids=objective_info["race_ids"],
                          vehicle_markers=objective_info["race_vehicle_count"]),
                teleporters=dict(routes=len(teleporters), bot_edges=traversal["portal_edges"]),
                navigation_nodes=traversal["nodes"], traversal=traversal,
                pickups=len(items), unsupported_pickups=skipped,
                mixed_powerups=mixed_powerups, pc_rules=pc_rules_info,
                source_vehicle_placements=dict(sorted(vehicle_tags.items())),
                rocket_warthog_placements=placed[0], gun_turret_placements=placed[1],
                warthog_placements=placed[2], ghost_placements=placed[3], banshee_placements=placed[4],
                scorpion_placements=placed[5], **texture_receipt)


def shade_image(image, mid=86, bright=163):
    rgba = np.asarray(image.convert("RGBA"), dtype=np.uint16)
    lum = (rgba[:, :, 0] * 54 + rgba[:, :, 1] * 183 + rgba[:, :, 2] * 19) >> 8
    return np.where(rgba[:, :, 3] >= 128, 1 + (lum >= mid) + (lum >= bright), 0).astype(np.uint8)


def viewmodel_pixels(image):
    if image.size != halo_viewmodels.SCREEN:
        raise ValueError(f"Invalid Virtual Boy viewmodel canvas: {image.size}")
    return shade_image(image)


def dark_outline(pixels, silhouette):
    mask = np.pad(silhouette, 1)
    edge = mask[:-2, 1:-1] | mask[2:, 1:-1] | mask[1:-1, :-2] | mask[1:-1, 2:]
    return np.where(edge & (pixels == 0), np.uint8(1), pixels)


def flag_with_cloth(pole, bitmap, size, shift=0):
    # The model contains the pole. The original game attaches a separate cloth to it.
    _, top, _, bottom = pole.getbbox()
    cloth_top = top + max(1, (bottom - top) // 16)
    left, _, right, _ = pole.crop((0, cloth_top, pole.width, cloth_top + 1)).getbbox()
    attach = (left + right) // 2 + shift
    image = Image.new("RGBA", pole.size)
    image.alpha_composite(bitmap.resize(size, Image.Resampling.LANCZOS),
                          (attach - size[0] + 1, cloth_top))
    image.alpha_composite(pole, (shift, 0))
    return image


ACTOR_ROWS = (("idle", 2), ("walk", 8), ("fire", 4), ("melee", 4),
              ("reload", 4), ("air", 2), ("crouch", 2))
ACTOR_LEG_ROW = 30
ACTOR_LEG_PHASES = 4
ACTOR_MOVE_DIRECTIONS = ("front", "right", "back", "left")
ACTOR_SPLIT_ROWS = (("idle", 2), ("fire", 4), ("reload", 4))
SEATED_ROWS = (("HOG_DRIVER", "W-driver"), ("HOG_GUNNER", "W-gunner"),
               ("HOG_RIFLE", "W-passenger rifle"), ("HOG_PISTOL", "W-passenger pistol"),
               ("HOG_MISSILE", "W-passenger missile"), ("GHOST_DRIVER", "G-driver"),
               ("TURRET_GUNNER", "GT-gunner"), ("SCORPION_RIFLE", "scorpionLF"))


def seated_art(baked, used, parts):
    path = baked / "sprites/soldier_seated.png"
    meta = path.with_suffix(".json")
    used.update((path, meta))
    info = read_json(meta)
    width, height = info["cell"]
    rows = info["rows"]
    if (width, height) != (96, 96) or len(rows) != len(SEATED_ROWS):
        raise ValueError(f"Unexpected source cell layout: {path.name}")
    definitions, entries, lifts = [], [], []
    with Image.open(path) as sheet:
        if sheet.size != (width * 8, height * len(rows)):
            raise ValueError(f"Unexpected source sheet dimensions: {path.name}")
        for index, ((key, label), row) in enumerate(zip(SEATED_ROWS, rows, strict=True)):
            if row["row"] != index or row["seat"] != label or not 0 <= row["lift"] <= 1:
                raise ValueError(f"Unexpected source seat pose: {row}")
            definitions.append(f"#define HALO_SEATED_{key} {index}")
            lifts.append(fx(row["lift"] * SCALE))
            y = index * height
            for facing in range(8):
                x = facing * width
                cell = sheet.crop((x, y, x + width, y + height))
                pixels = shade_image(cell.resize((48, 48), Image.Resampling.NEAREST))
                if not pixels.any():
                    raise ValueError(f"Empty source seat pose: {label}, facing {facing}")
                code, entry = sprite_c(f"seated_{index}_{facing}", pixels)
                parts.append(code)
                entries.append(entry)
    definitions.extend(("extern const vbe_sprite halo_seated_riders[];",
                        "extern const int32_t halo_seated_lifts[];"))
    parts.append("const vbe_sprite halo_seated_riders[] = {\n" + ",\n".join(entries) + "};\n")
    parts.append("const int32_t halo_seated_lifts[] = {" + ",".join(map(str, lifts)) + "};\n")
    return definitions, dict(sheet=path.name, cell=[48, 48], facings=8, rows=rows, source=info["source"])


def actor_weapon_actions(cache, driver, stem, weapon_class, seat="stand"):
    """Resolve a weapon's actual unit graph slots, including source aliases."""
    graph = driver.graph
    gf = cache.fields("ModelAnimations")
    sf = cache.fields("ModelAnimationsAnimationGraphUnitSeat")
    wf = cache.fields("ModelAnimationsAnimationGraphWeapon")
    tf = cache.fields("ModelAnimationsAnimationGraphWeaponType")
    source = cache.tag("weap", "weapons\\" + stem + "\\" + stem)
    label = cache.string(source.address + cache.fields("Weapon")["label"])
    animations = cache.block(graph.address + gf["animations"], "ModelAnimationsAnimation", 512)
    for unit in cache.block(graph.address + gf["units"], "ModelAnimationsAnimationGraphUnitSeat", 64):
        if cache.string(unit + sf["label"]) != seat:
            continue
        for weapon in cache.block(unit + sf["weapons"], "ModelAnimationsAnimationGraphWeapon", 64):
            if cache.string(weapon + wf["name"]) != weapon_class:
                continue
            for kind in cache.block(weapon + wf["weapon types"], "ModelAnimationsAnimationGraphWeaponType", 64):
                if cache.string(kind + tf["label"]) != label:
                    continue
                slots = cache.block(kind + tf["animations"], "ModelAnimationsAnimationWeaponTypeAnimation", 10)
                actions = {}
                for state, slot in (("reload", 0), ("chamber", 2), ("fire", 4), ("melee", 8)):
                    if slot >= len(slots):
                        continue
                    index, = cache.value(slots[slot], "ModelAnimationsAnimationWeaponTypeAnimation", "animation", "<h")
                    if index >= len(animations):
                        raise ValueError(f"Source graph action index out of bounds: {stem}, {state}, {index}")
                    if index >= 0:
                        actions[state] = dict(clip=cache.string(animations[index]), graph_slot=slot,
                                              graph_index=index, weapon_label=label)
                if seat != "stand":
                    idle = cache.block(weapon + wf["animations"], "ModelAnimationsWeaponAnimation", 64)
                    if idle:
                        index, = cache.value(idle[0], "ModelAnimationsWeaponAnimation", "animation", "<h")
                        if 0 <= index < len(animations):
                            actions["idle"] = dict(clip=cache.string(animations[index]), graph_slot=0,
                                                   graph_index=index, weapon_label=label)
                return actions
    raise ValueError(f"Source unit graph has no {seat} assignment for {stem} ({label})")


class ActorColumns:
    """One dictionary of packed billboard columns shared by related poses."""

    def __init__(self, name):
        self.name = name
        self.data = bytearray()
        self.offsets = {}
        self.indices = []
        self.strips = {}

    @property
    def size(self):
        return len(self.data) + 2 * len(self.indices)

    def add(self, pixels):
        height, width = pixels.shape
        columns = np.flatnonzero(np.any(pixels, axis=0))
        first, last = int(columns[0]), int(columns[-1]) + 1
        indices = []
        for column in pixels[:, first:last].T:
            packed = bytearray()
            spans = np.flatnonzero(np.diff(np.r_[False, column != 0, False])).reshape(-1, 2)
            for start, end in spans:
                packed.extend((start, end - start))
                shades = column[start:end].tolist()
                for i in range(0, len(shades), 4):
                    packed.append(sum(v << (2 * j) for j, v in enumerate(shades[i:i + 4])))
            key = bytes(packed) + b"\0\0"
            if key not in self.offsets:
                offset = self.data.find(key)
                if offset < 0:
                    offset = len(self.data)
                    self.data.extend(key)
                self.offsets[key] = offset
            indices.append(self.offsets[key])
        strip = tuple(indices)
        if strip not in self.strips:
            self.strips[strip] = len(self.indices)
            self.indices.extend(strip)
        base = self.strips[strip]
        return (f"{{{width},{height},{self.name}_columns+{base},{self.name}_runs,"
                f"1,{first},{last - first}}}")

    def emit(self, parts):
        if len(self.data) > 65536:
            raise ValueError(f"{self.name} columns exceed the 16-bit offset limit")
        parts.append(f"static const uint8_t {self.name}_runs[] = "
                     f"{{{','.join(map(str, self.data))}}};\n")
        parts.append(f"static const uint16_t {self.name}_columns[] = "
                     f"{{{','.join(map(str, self.indices))}}};\n")
        return self.size


def rider_source_art(xbox_cache, pc_cache, baked, parts):
    """Generate visible Warthog and Scorpion passenger weapons from seat graphs."""
    import bake_soldier_weapons as source
    import pixel
    import player_body
    import soldier

    body = player_body.Body(xbox_cache)
    drivers = {name: soldier.Driver(cache) for name, cache in (("xbox", xbox_cache), ("pc", pc_cache))}
    entries, heights, receipt = [], [], {}
    columns = ActorColumns("passenger")

    def idle_pose(driver, action):
        cache = driver.cache
        name = action["clip"]
        at = cache.block(driver.graph.address + cache.fields("ModelAnimations")["animations"],
                         "ModelAnimationsAnimation", 512)[action["graph_index"]]
        kind = "ModelAnimationsAnimation"
        frames, = cache.value(at, kind, "frame size", "<H")
        if frames != 0:
            return driver.pose(name, 0, ground=False)
        # The PC's one-frame passenger clips have no animated channels.
        # Their frame-data reference is null, but the fixed channels are authored.
        fields = ("type", "frame count", "frame size", "node count", "flags")
        info = {key: cache.value(at, kind, key, "<H")[0] for key in fields}
        if info["type"] != 0 or info["flags"] & 1 or info["frame count"] != 1:
            raise ValueError(f"Unexpected static passenger animation: {name}")
        for key in ("node rotation flag data", "node transform flag data", "node scale flag data"):
            info[key] = cache.value(at, kind, key, "<2I")
        size, _, _, pointer, _ = cache.value(at, kind, "default data", "<5I")
        clip = source.halo.Clip(name, info, cache.read(pointer, size), b"")
        driver._clips[name] = clip
        return driver.pose(name, 0, ground=False)

    for seat in ("W-passenger", "scorpionLF"):
        receipts = {}
        for weapon, _ in WEAPONS:
            stem = "plasma_cannon" if weapon == "fuel_rod" else weapon.replace("_", " ")
            driver = drivers["pc" if weapon in ("fuel_rod", "flamethrower") else "xbox"]
            cache = driver.cache
            attachment = read_json(baked / "sprites" / f"soldier_{weapon}.json")["attachment"]
            weapon_class = attachment["weapon_class"]
            if weapon == "needler" and seat == "W-passenger":
                weapon_class = "pistol"  # This seat's graph binds ne only under its pistol class.
            actions = actor_weapon_actions(cache, driver, stem, weapon_class, seat)
            idle = actions["idle"]["clip"]
            held, _ = source.weapon_parts(cache, stem)
            pose = idle_pose(driver, actions["idle"])
            hand = body.hand_matrix(pose)
            passenger = body.posed(pose) + [soldier.transform_part4(part, hand) for part in held]
            lift = -min(v[2] for part in passenger for v in part["vertices"])
            if not 0 <= lift <= 1:
                raise ValueError(f"Invalid source passenger anchor for {seat} {stem}: {lift}")
            placed = [soldier.transform_part4(part, soldier.translate4((0, 0, lift))) for part in passenger]
            cells, keys = zip(*(source.render_cell(placed, facing, "seated", stem=stem) for facing in range(8)))
            palette = pixel.build_palette(cells, 48, source.KEYS, keys)
            row = len(heights)
            heights.append(fx(lift * SCALE))
            for facing, (cell, key) in enumerate(zip(cells, keys, strict=True)):
                cell = pixel.apply_palette(cell, palette, key).resize((48, 48), Image.Resampling.NEAREST)
                pixels = shade_image(cell)
                if not pixels.any():
                    raise ValueError(f"Empty source passenger cell: {seat} {stem} {facing}")
                entries.append(columns.add(pixels))
            receipts[weapon] = dict(row=row, idle=actions["idle"], authored_actions=actions,
                                    held_weapon=cache.tag("mode", "weapons\\" + stem + "\\" + stem).name,
                                    weapon_class=weapon_class, lift=lift, cache=cache.name)
        receipt[seat] = receipts
    receipt["column_bytes"] = columns.emit(parts)
    parts.append("const vbe_sprite halo_passenger_sprites[] = {"
                 + ",".join(entries) + "};\n")
    parts.append("const int32_t halo_passenger_lifts[] = {" + ",".join(map(str, heights)) + "};\n")
    return ("#define HALO_PASSENGER_MODELS 1", "extern const vbe_sprite halo_passenger_sprites[];",
            "extern const int32_t halo_passenger_lifts[];"), receipt


def render_actor_cell(source, parts, facing, state, marker, flash, cache, aim, stem, layers=None):
    if not layers:
        return source.render_cell(parts, facing, state, marker, flash, cache, aim=aim, stem=stem)
    key = "vb third-person needler"
    source.muzzle.MUZZLE[key] = dict(layers=layers)
    try:
        return source.render_cell(parts, facing, state, marker, True, cache, aim=aim, stem=key)
    finally:
        del source.muzzle.MUZZLE[key]


def actor_source_rows(xbox_cache, pc_cache, baked):
    """Fill actions the original GBA cook's hardcoded clip list missed."""
    import bake_soldier_weapons as source
    import pixel
    import player_body
    import soldier

    body = player_body.Body(xbox_cache)
    drivers = {name: soldier.Driver(cache) for name, cache in (("xbox", xbox_cache), ("pc", pc_cache))}
    source_rows = {}
    for weapon, _ in WEAPONS:
        stem = "plasma_cannon" if weapon == "fuel_rod" else weapon.replace("_", " ")
        driver = drivers["pc" if weapon in ("fuel_rod", "flamethrower") else "xbox"]
        cache = driver.cache
        metadata = read_json(baked / "sprites" / f"soldier_{weapon}.json")
        weapon_class = metadata["attachment"]["weapon_class"]
        actions = actor_weapon_actions(cache, driver, stem, weapon_class)
        rows = {row["state"]: row for row in metadata["rows"]}
        regenerated = {}
        missing = [(state, action) for state, action in actions.items()
                   if state not in rows or rows[state]["clip"] != action["clip"]]
        if weapon == "needler":
            # The standing rifle graph has no dedicated Needler fire clip.
            # Its firing effect still contains separate world muzzle particles.
            tag = cache.tag("weap", r"weapons\needler\needler")
            trigger, = cache.block(tag.address + cache.fields("Weapon")["triggers"], "WeaponTrigger", 8)
            effect = halo_viewmodels.trigger_effect(cache, trigger)
            layers = halo_viewmodels.muzzle_layers(cache, effect, False, ("flash c generic", "flash h shield impact"))
            if not layers:
                raise ValueError("The Needler's third-person firing effect has no flash particles")
            missing = [(state, action) for state, action in missing if state != "fire"]
            fire = dict(actions.get("fire", {"clip": rows["idle"]["clip"]}),
                        muzzle_effect=effect.name, muzzle_layers=layers)
            missing.append(("fire", fire))
        if missing:
            held, trigger = source.weapon_parts(cache, stem)
            aim = source.weapon_parts.aim
        for state, action in missing:
            name = action["clip"]
            try:
                clip = driver.clip(name)
            except ValueError:
                clip = driver.replacement(name)
            base = rows["idle"]["clip"]
            count = rows[state]["count"] if state in rows else 4
            samples = [round(i * (clip.count - 1) / (count - 1)) for i in range(count)]
            cells, keys = [], []
            for frame in samples:
                if isinstance(clip, source.halo.Overlay):
                    pose = driver.pose_replaced(base, 0, name, frame, ground=False)
                else:
                    pose = driver.pose(name, frame, ground=False)
                pose = body.grounded(pose)
                hand = body.hand_matrix(pose)
                parts = body.posed(pose) + [soldier.transform_part4(part, hand) for part in held]
                marker = source.halo.transform_point(hand, trigger) if trigger and state == "fire" else None
                facing_aim = source.halo.transform_vector(hand, aim) if state == "fire" else None
                flash = source.MUZZLE_FLASH.get(stem) if state == "fire" else None
                for facing in range(8):
                    cell, key = render_actor_cell(source, parts, facing, state, marker, flash, cache,
                                                  facing_aim, stem, action.get("muzzle_layers"))
                    cells.append(cell)
                    keys.append(key)
            palette = pixel.build_palette(cells, 48, source.KEYS, keys)
            result = [pixel.apply_palette(cell, palette, key) for cell, key in zip(cells, keys, strict=True)]
            regenerated[state] = (dict(**action, frames=samples, duration=clip.count,
                                       model=body.model.name, graph=driver.graph.name, cache=cache.name), result)
        source_rows[weapon] = (actions, regenerated)
    return source_rows


def actor_locomotion_art(xbox_cache, pc_cache, weapon_rows, upper_cells, parts):
    """Cook the source directional cycles and keep weapon art above each splice."""
    import bake_soldier_weapons as source
    import pixel
    import player_body
    import soldier

    body = player_body.Body(xbox_cache)
    drivers = [soldier.Driver(cache) for cache in (xbox_cache, pc_cache)]
    styles, entries, upper_indices, motion = [], [], [], {}
    columns = ActorColumns("actor_legs")
    protected = ActorColumns("actor_legs_upper")
    protected_entries = []
    for weapon, _ in WEAPONS:
        driver = drivers[weapon in ("fuel_rod", "flamethrower")]
        rows = weapon_rows[weapon]
        move_prefix = rows["walk"]["clip"].rsplit(" ", 1)[0]
        if move_prefix not in motion:
            bytes_before = columns.size
            cells, keys, sequences = [], [], []
            for direction in ACTOR_MOVE_DIRECTIONS:
                name = f"{move_prefix} move-{direction}"
                duration = driver.clip(name).count
                samples = [phase * duration // ACTOR_LEG_PHASES for phase in range(ACTOR_LEG_PHASES)]
                sequences.append(dict(direction=direction, clip=name, duration=duration, frames=samples))
                for frame in samples:
                    posed = body.posed(body.grounded(driver.pose(name, frame, ground=False)))
                    for facing in range(8):
                        cell, key = source.render_cell(posed, facing, "walk", stem=weapon)
                        cells.append(cell)
                        keys.append(key)
            palette = pixel.build_palette(cells, 48, source.KEYS, keys)
            style = []
            for cell, key in zip(cells, keys, strict=True):
                cell = pixel.apply_palette(cell, palette, key).resize((48, 48), Image.Resampling.NEAREST)
                pixels = shade_image(cell)
                pixels[:ACTOR_LEG_ROW] = 0
                if not pixels.any():
                    raise ValueError(f"Empty source locomotion legs: {move_prefix}")
                style.append(columns.add(pixels))
            motion[move_prefix] = dict(
                style=len(motion), model=body.model.name, graph=driver.graph.name, cache=driver.cache.name,
                sequences=sequences, column_bytes=columns.size - bytes_before)
            entries.extend(style)
        styles.append(motion[move_prefix]["style"])

        stem = "plasma_cannon" if weapon == "fuel_rod" else weapon.replace("_", " ")
        held, trigger = source.weapon_parts(driver.cache, stem)
        aim = source.weapon_parts.aim
        indices = []
        for state, count in ACTOR_SPLIT_ROWS:
            info = rows[state]
            clip_name = info["clip"] or rows["idle"]["clip"]
            try:
                clip = driver.clip(clip_name)
            except ValueError:
                clip = driver.replacement(clip_name)
            if len(info["frames"]) != count:
                raise ValueError(f"Unexpected {weapon} {state} splice frame count")
            for sample, frame in enumerate(info["frames"]):
                if isinstance(clip, source.halo.Overlay):
                    posed = driver.pose_replaced(rows["idle"]["clip"], 0, clip_name, frame, ground=False)
                else:
                    posed = driver.pose(clip_name, frame, ground=False)
                hand = body.hand_matrix(body.grounded(posed))
                held_parts = [soldier.transform_part4(part, hand) for part in held]
                marker = source.halo.transform_point(hand, trigger) if trigger and state == "fire" else None
                facing_aim = source.halo.transform_vector(hand, aim) if state == "fire" else None
                flash = source.MUZZLE_FLASH.get(stem) if state == "fire" else None
                frame_indices = []
                for facing in range(8):
                    cell, _ = render_actor_cell(source, held_parts, facing, state, marker, flash, driver.cache,
                                                facing_aim, stem, info.get("muzzle_layers"))
                    alpha = np.asarray(cell.resize((48, 48), Image.Resampling.NEAREST).getchannel("A"))
                    keep = alpha[ACTOR_LEG_ROW:] >= 128
                    original = upper_cells[weapon, state, sample, facing]
                    foreground = np.where(keep, original[ACTOR_LEG_ROW:], 0)
                    index = 0
                    if foreground.any():
                        # Retain the authored weapon and flash pixel by pixel so a
                        # down-pitched weapon cannot hide an entire moving leg.
                        upper = original.copy()
                        upper[ACTOR_LEG_ROW:] = foreground
                        protected_entries.append(protected.add(upper))
                        index = len(protected_entries)
                    frame_indices.append(index)
                indices.append(frame_indices)
        upper_indices.append(indices)

    offset, definitions = 0, []
    for state, count in ACTOR_SPLIT_ROWS:
        definitions.append(f"#define HALO_ACTOR_SPLIT_{state.upper()} {offset}")
        offset += count
    columns.emit(parts)
    parts.append("const vbe_sprite halo_actor_leg_sprites[] = {\n" + ",\n".join(entries) + "};\n")
    protected_bytes = protected.emit(parts)
    parts.append("const vbe_sprite halo_actor_leg_uppers[] = {\n" + ",\n".join(protected_entries) + "};\n")
    parts.append("const uint8_t halo_actor_leg_styles[WEAPON_COUNT] = {"
                 + ",".join(map(str, styles)) + "};\n")
    durations = (",".join(str(row["duration"]) for row in style["sequences"]) for style in motion.values())
    parts.append(f"const uint8_t halo_actor_leg_source_frames[{len(motion)}][4] = {{"
                 + ",".join("{" + row + "}" for row in durations) + "};\n")
    parts.append(f"const uint16_t halo_actor_leg_upper_index[WEAPON_COUNT][{offset}][8] = {{"
                 + ",".join("{" + ",".join("{" + ",".join(map(str, row)) + "}" for row in weapon) + "}"
                            for weapon in upper_indices) + "};\n")
    definitions.extend((f"#define HALO_ACTOR_LEG_ROW {ACTOR_LEG_ROW}",
                        f"#define HALO_ACTOR_LEG_PHASES {ACTOR_LEG_PHASES}",
                        "extern const vbe_sprite halo_actor_leg_sprites[];",
                        "extern const vbe_sprite halo_actor_leg_uppers[];",
                        "extern const uint8_t halo_actor_leg_styles[WEAPON_COUNT];",
                        f"extern const uint8_t halo_actor_leg_source_frames[{len(motion)}][4];",
                        f"extern const uint16_t halo_actor_leg_upper_index[WEAPON_COUNT][{offset}][8];"))
    return definitions, dict(split_row=ACTOR_LEG_ROW, styles=motion, protected_cells=len(protected_entries),
                             protected_column_bytes=protected_bytes)


def actor_art(baked, output, used, parts, xbox_cache, pc_cache):
    """Keep a fixed source anchor and share packed columns within each pose class."""
    entries = []
    receipt = {}
    upper_cells = {}
    timing = []
    pools = {}
    side = 48
    source_rows = actor_source_rows(xbox_cache, pc_cache, baked)
    for weapon, _ in WEAPONS:
        path = baked / "sprites" / f"soldier_{weapon}.png"
        meta = path.with_suffix(".json")
        used.update((path, meta))
        info = read_json(meta)
        width, height = info["cell"]
        if info["facings"] != 8 or (width, height) != (96, 96):
            raise ValueError(f"Unexpected source cell layout: {path.name}")
        rows = {row["state"]: row for row in info["rows"]}
        selected = ACTOR_ROWS + (("dead", 6),) if weapon == "pistol" else ACTOR_ROWS
        pose_class = rows["walk"]["clip"].rsplit(" ", 1)[0]
        if pose_class not in pools:
            pools[pose_class] = ActorColumns(f"actor_{weapon}")
        columns = pools[pose_class]
        bytes_before = columns.size
        frames = {}
        actions, regenerated = source_rows[weapon]
        with Image.open(path) as sheet:
            for state, count in selected:
                row = rows[state]
                if row["count"] != count:
                    raise ValueError(f"{path.name}: {state} has {row['count']} frames, expected {count}")
                replacement = regenerated.get(state)
                frames[state] = replacement[0] if replacement else {
                    "clip": row["clip"], "frames": row["frames"], "duration": row["duration"],
                    **actions.get(state, {}),
                }
                for frame in range(count):
                    for facing in range(8):
                        if replacement:
                            cell = replacement[1][frame * 8 + facing]
                        else:
                            x, y = facing * width, (row["first"] + frame) * height
                            cell = sheet.crop((x, y, x + width, y + height))
                        shades = shade_image(cell.resize((side, side), Image.Resampling.NEAREST))
                        if not shades.any():
                            raise ValueError(f"Empty {weapon} {state} frame {frame} facing {facing}")
                        entries.append(columns.add(shades))
                        if state in ("idle", "fire", "reload"):
                            upper_cells[weapon, state, frame, facing] = shades
        receipt[weapon] = dict(sheet=path.name, cell=[side, side], facings=8, rows=frames,
                               source_graph_actions=actions, regenerated=list(regenerated),
                               column_pool=columns.name, column_bytes=columns.size - bytes_before)
        timing.append(tuple(frames[state]["duration"] for state in ("idle", "walk", "crouch", "dead")
                            if state in frames))
    for pool in pools.values():
        pool.emit(parts)
    pose_count = 0
    definitions = []
    for state, count in ACTOR_ROWS:
        definitions.append(f"#define HALO_ACTOR_{state.upper()} {pose_count}")
        pose_count += count
    chamber_meta, chamber_cells = source_rows["shotgun"][1]["chamber"]
    chamber_entries = []
    chamber_columns = ActorColumns("trooper_chamber")
    for index, cell in enumerate(chamber_cells):
        pixels = shade_image(cell.resize((side, side), Image.Resampling.NEAREST))
        if not pixels.any():
            raise ValueError(f"Empty shotgun chamber cell: {index}")
        chamber_entries.append(chamber_columns.add(pixels))
    chamber_meta["column_bytes"] = chamber_columns.emit(parts)
    parts.append("const vbe_sprite halo_trooper_chamber[] = {"
                 + ",".join(chamber_entries) + "};\n")
    receipt["shotgun"]["rows"]["chamber"] = chamber_meta
    definitions.extend((f"#define HALO_ACTOR_CHAMBER_POSES {len(chamber_cells) // 8}",
                        f"#define HALO_ACTOR_CHAMBER_SOURCE_FRAMES {chamber_meta['duration']}",
                        "extern const vbe_sprite halo_trooper_chamber[];"))
    definitions.extend((f"#define HALO_ACTOR_POSES {pose_count}",
                        "#define HALO_ACTOR_FACINGS 8", "#define HALO_ACTOR_DEATH_POSES 6"))
    definitions.append(f"#define HALO_ACTOR_DEATH_SOURCE_FRAMES {timing[0][3]}")
    definitions.append("extern const uint8_t halo_actor_source_frames[WEAPON_COUNT][3];")
    parts.append("const uint8_t halo_actor_source_frames[WEAPON_COUNT][3] = {" +
                 ",".join("{" + ",".join(map(str, row[:3])) + "}" for row in timing) + "};\n")
    locomotion_definitions, receipt["locomotion"] = actor_locomotion_art(
        xbox_cache, pc_cache, {weapon: receipt[weapon]["rows"] for weapon, _ in WEAPONS}, upper_cells, parts)
    definitions.extend(locomotion_definitions)
    seated_definitions, receipt["seated"] = seated_art(baked, used, parts)
    definitions.extend(seated_definitions)
    passenger_definitions, receipt["passengers"] = rider_source_art(xbox_cache, pc_cache, baked, parts)
    definitions.extend(passenger_definitions)
    (output / "halo_actor_art.h").write_text("\n".join(definitions) + "\n", encoding="ascii")
    # The pistol sheet also contains the shared unarmed death animation.
    death_start = pose_count * 8
    death = entries[death_start:death_start + 48]
    del entries[death_start:death_start + 48]
    parts.append("const vbe_sprite art_trooper[] = {\n" + ",\n".join(entries) + "};\n")
    parts.append("const vbe_sprite art_trooper_death[] = {\n" + ",\n".join(death) + "};\n")
    return receipt


def rifle_display(folder, used, emit_gun, parts):
    metadata = folder / "assault_rifle_screen.json"
    info = read_json(metadata)
    used.add(metadata)
    if tuple(info["screen"]) != halo_viewmodels.SCREEN or info["arrow_frames"] != 8:
        raise ValueError("Unexpected assault rifle display dimensions")

    def cells(key, pos, count):
        path = folder / info[f"{key}_file"]
        used.add(path)
        width, height = info["digit_cell" if key == "digits" else "arrow_cell"]
        with Image.open(path) as strip:
            if strip.size != (count * width, height) or [pos["w"], pos["h"]] != [width, height]:
                raise ValueError(f"Unexpected assault rifle strip layout: {path.name}")
            for i in range(count):
                image = Image.new("RGBA", tuple(info["screen"]))
                glyph = strip.crop((i * width, 0, (i + 1) * width, height)).convert("RGBA")
                image.paste(glyph, (pos["x"], pos["y"]))
                yield viewmodel_pixels(image)

    def emit_strip(name, key, pos, count):
        names = []
        for i, glyph in enumerate(cells(key, pos, count)):
            frame = f"{name}_{i}"
            emit_gun(frame, gun_words(glyph, 0, 0, compact=True))
            names.append(frame)
        return "{" + ",".join(names) + "}"

    digits, arrows = [], []
    for name in ("idle", "fire"):
        pose = info["frames"][name]
        placements = {digit["role"]: digit["draw"] for digit in pose["digits"]}
        digit_strips = [emit_strip(f"ar_{name}_{role}", "digits", placements[role], 10)
                        for role in ("tens", "ones")]
        digits.append("{" + ",".join(digit_strips) + "}")
        arrows.append(emit_strip(f"ar_{name}_arrow", "arrow", pose["compass"]["draw"], 8))
    parts.append("const uint32_t *const halo_ar_digits[2][2][10] = {" + ",".join(digits) + "};\n")
    parts.append("const uint32_t *const halo_ar_arrows[2][8] = {" + ",".join(arrows) + "};\n")
    return info["frames"]


def needler_lz(data):
    """Encode literal runs or backward copies in a 512-byte window."""
    packed, literals = bytearray(), bytearray()

    def flush():
        if literals:
            packed.append(len(literals) - 1)
            packed.extend(literals)
            literals.clear()

    pos = 0
    while pos < len(data):
        best, distance = 2, 0
        limit = min(66, len(data) - pos)
        if limit >= 3:
            start = max(0, pos - 512)
            prefix = data[pos:pos + 3]
            match = data.rfind(prefix, start, pos + 2)
            while match >= 0:
                length = 3
                while length < limit and data[pos + length] == data[match + length]:
                    length += 1
                if length > best:
                    best, distance = length, pos - match - 1
                if length == limit:
                    break
                match = data.rfind(prefix, start, match + 2)
        if best >= 3:
            flush()
            packed.extend((128 | ((distance >> 8) << 6) | (best - 3), distance & 255))
            pos += best
        else:
            literals.append(data[pos])
            pos += 1
            if len(literals) == 128:
                flush()
    flush()
    return packed


def needler_display(folder, output, used, parts, emit_gun):
    meta = folder / "needler_ammo.json"
    flash = folder / "needler_flash.png"
    used.update((meta, flash))
    info = read_json(meta)
    if info["magazine"] != 20 or info["frames"] != 21:
        raise ValueError("Unexpected Needler ammo overlay dimensions")

    def image(path):
        used.add(path)
        with Image.open(path) as source:
            return viewmodel_pixels(source)

    emit_gun("needler_flash", gun_words(image(flash), 0, 0, compact=True))
    parts.extend(('#include "halo_needler.h"\n', 'const uint32_t *const halo_needler_flash = needler_flash;\n'))
    entries, bases, packed_bytes = [], [], []
    max_words = 0
    for name in ("needler_idle", "needler_recoil"):
        stem = "needler" if name == "needler_idle" else "needler_fire"
        frames = np.stack([image(folder / f"{stem}_{i}.png") for i in range(info["frames"])])
        empty = frames[0] == 0
        for frame in frames[1:]:
            # Use the empty magazine as the weapon-body silhouette. As a
            # crystal retracts, its outline retracts with that ammo pose.
            frame[:] = dark_outline(frame, (frame != 0) & empty)
        variable = np.any(frames != frames[0], axis=0)
        emit_gun(name, gun_words(np.where(variable, 0, frames[0]), 0, 0, compact=True))
        bases.append(name)
        y, x = np.where(variable)
        left, right = int(x.min()), int(x.max()) + 1
        top, bottom = int(y.min()) // 16, int(y.max()) // 16 + 1
        width, rows = right - left, bottom - top
        crops = np.where(variable, frames, 0)[:, top * 16:bottom * 16, left:right]
        columns = crops.transpose(0, 2, 1).reshape(len(frames), width, rows, 16)
        words = np.sum(columns.astype(np.uint32) << np.arange(0, 32, 2, dtype=np.uint32),
                       axis=3, dtype=np.uint32).astype("<u4", copy=False)
        pixels = np.ascontiguousarray(words).view(np.uint8).reshape(len(frames), -1)
        patches = pixels.copy()
        patches[1:] ^= pixels[:-1]
        stream = bytearray()
        for patch in patches:
            position = 0
            for offset in np.flatnonzero(patch):
                skip = int(offset) - position
                stream.extend([254] * (skip // 254))
                stream.extend((skip % 254, patch[offset]))
                position = int(offset) + 1
            stream.append(255)
        compressed = needler_lz(bytes(stream))
        packed_bytes.append(len(compressed))
        parts.append(f"static const uint8_t {name}_patch[] = {{{','.join(map(str, compressed))}}};\n")
        entries.append(f"{{{name}_patch,{left},{width},{top},{rows}}}")
        max_words = max(max_words, width * rows)
    parts.append("const halo_needler_pose halo_needler_poses[] = {" + ",".join(entries) + "};\n")
    (output / "halo_needler.h").write_text(
        f"#define HALO_NEEDLER_ROUNDS {info['magazine']}\n#define HALO_NEEDLER_WORDS {max_words}\n"
        "typedef struct { const uint8_t *patch; uint16_t x, width; uint8_t row, rows; } halo_needler_pose;\n"
        "extern const halo_needler_pose halo_needler_poses[2];\n"
        "extern const uint32_t *const halo_needler_flash;\n", encoding="ascii")
    return bases, dict(graph=info["graph"], frames=info["frames"], magazine=info["magazine"],
                       patch_bytes=packed_bytes, scratch_words=max_words)


def source_combat_effects(cache, add_fx, parts):
    from bake_vehicle_fx import particles, resolved_frames

    def plate(image, tint, side):
        rgba = np.asarray(image.convert("RGBA"), dtype=np.float32)
        rgb = rgba[:, :, :3] * np.asarray(tint)
        light = rgb.max(axis=2) * rgba[:, :, 3] / 255
        rgb = (rgb * rgba[:, :, 3:] / 255).clip(0, 255).astype(np.uint8)
        native = Image.fromarray(np.dstack((rgb, np.where(light >= 18, 255, 0).astype(np.uint8))))
        return native.resize((side, side), Image.Resampling.BOX)

    def flash(key, effect, particle, count, side, ticks, size):
        source = next(row for row in particles(cache, effect)
                      if row["particle"].endswith(particle) and row["create"] != 2)
        frames = resolved_frames(cache, source)
        images = [plate(frames[i * len(frames) // count], source["tint"][1:], side)
                  for i in range(count)]
        add_fx(key, images, ticks, size)
        return dict(effect=effect, particle=source["particle"], bitmap=source["bitmap"], frames=count)

    cannon = flash("tank_cannon_flash", r"vehicles\scorpion\scorpion cannon fire", "cannon flash med", 2, 32, 2, 16)
    coax = flash("tank_coax_flash", r"vehicles\scorpion\secondary fire bullet", "flash h ar center", 1, 16, 2, 2)
    effect = r"vehicles\scorpion\shell explosion"
    system = cache.tag("pctl", effect)
    types = cache.block(system.address + cache.fields("ParticleSystem")["particle types"], "ParticleSystemType", 16)
    states = cache.block(types[0] + cache.fields("ParticleSystemType")["particle states"],
                         "ParticleSystemTypeParticleState", 16)
    images, blast = [], []
    for state in states[:2]:
        bitmaps = cache.dependency(state + cache.fields("ParticleSystemTypeParticleState")["bitmaps"], "bitm")
        seq, = cache.value(state, "ParticleSystemTypeParticleState", "sequence index", "<h")
        rgba = cache.value(state, "ParticleSystemTypeParticleState", "color 1", "<4f")
        end = cache.value(state, "ParticleSystemTypeParticleState", "color 2", "<4f")
        frames = [frame for frame, _ in cache.sprites(bitmaps, seq)]
        for index in range(3):
            tint = [(a * (2 - index) + b * index) / 2 for a, b in zip(rgba[1:], end[1:], strict=True)]
            images.append(plate(frames[index * (len(frames) - 1) // 2], tint, 32))
        blast.append(dict(state=cache.string(state), bitmap=bitmaps.name, sequence=seq))
    add_fx("tank_shell_blast", images, 3, 24)

    trace_entries, traces = [], []
    for name in ("tank shell", "bullet"):
        projectile = cache.tag("proj", "vehicles\\scorpion\\" + name)
        attachments = cache.block(projectile.address + cache.fields("Object")["attachments"], "ObjectAttachment", 16)
        tail = next(dep for at in attachments if (dep := cache.dependency(at + cache.fields("ObjectAttachment")["type"]))
                    and dep.group_name == "cont")
        fields = cache.fields("Contrail")
        texture = cache.dependency(tail.address + fields["bitmap"], "bitm")
        states = cache.block(tail.address + fields["point states"], "ContrailPointState", 16)
        tint = cache.value(states[0], "ContrailPointState", "color lower bound", "<4f")[1:]
        trace = plate(cache.image(texture, 0, target=32), tint, 16)
        code, entry = sprite_c(f"scorpion_trace_{len(traces)}", shade_image(trace))
        parts.append(code)
        trace_entries.append(entry)
        traces.append(dict(projectile=projectile.name, contrail=tail.name, bitmap=texture.name))
    parts.append("const vbe_sprite halo_tank_projectiles[2] = {" + ",".join(trace_entries) + "};\n")
    stick = flash("plasma_grenade_stick", r"weapons\plasma grenade\effects\detonation start",
                  "flash h shield impact", 2, 24, 2, 6)
    needle = flash("needle_pop", r"weapons\needler\effects\needle detonate", "flash h pistol detonate",
                   2, 16, 2, 3)
    supercombine = flash("needle_supercombine", r"weapons\needler\effects\explosion", "plasma electric bolts",
                         1, 32, 7, 10)
    return dict(scorpion=dict(cannon=cannon, coax=coax, blast=dict(effect=effect, states=blast), traces=traces),
                plasma_grenade_stick=stick, needler_detonation=needle, needler_supercombine=supercombine)


def source_impact_effects(cache, add_fx, parts, next_index):
    """Bake one bounded particle card per verified projectile/material response."""
    from bake_vehicle_fx import particle_tint, particles, resolved_frames

    projectile_paths = (
        r"weapons\pistol\bullet", r"weapons\assault rifle\bullet",
        r"weapons\sniper rifle\sniper bullet", r"weapons\shotgun\pellet",
        r"vehicles\warthog\bullet", r"vehicles\scorpion\bullet",
        r"weapons\plasma rifle\bolt", r"weapons\plasma pistol\bolt",
        r"vehicles\ghost\ghost bolt", r"weapons\needler\needle",
    )
    dirt, sand = "dirt animated dust", "sand impact burst"
    stone, metal = "gravel small", "sparks trail"
    water, leaves = "water ripple", "grass impact"
    ballistic = (dirt, sand, stone, metal, water, leaves)
    plasma = (dirt, sand, stone, "sparks energy trail", water, leaves)
    specs = ((dirt, dirt, stone, metal, water, leaves), *([ballistic] * 5),
             *([plasma] * 3),
             ("needler spike debris", "smoke impact", "smoke impact", "smoke impact", water, leaves))
    pf = cache.fields("Projectile")
    rf = cache.fields("ProjectileMaterialResponse")
    sources, table, shared, source_particles = {}, [], {}, {}
    sprite_keys = {}
    material_rows = (0, 1, 2, 7, 28, 29)
    for path, selections in zip(projectile_paths, specs, strict=True):
        projectile = cache.tag("proj", path)
        responses = cache.block(projectile.address + pf["projectile material response"],
                                "ProjectileMaterialResponse", 40)
        row, receipt = [255], {}
        for material, selected in zip(material_rows, selections, strict=True):
            effect = cache.dependency(responses[material] + rf["default effect"], "effe")
            if effect.name not in source_particles:
                source_particles[effect.name] = particles(cache, effect.name)
            source = next(p for p in source_particles[effect.name]
                          if p["particle"].endswith("\\" + selected) and p["create"] != 2)
            identity = (source["bitmap"], source["sequence"], tuple(source["tint"]),
                        tuple(source["tint_high"]), tuple(source["radius"]), source["blend"])
            if identity not in shared:
                originals = resolved_frames(cache, source)
                images = []
                for index in range(4):
                    phase = index / 3
                    original = originals[round(phase * (len(originals) - 1))].convert("RGBA")
                    raw = np.asarray(original, dtype=np.float32)
                    tint = particle_tint(source, phase)
                    rgb = raw[:, :, :3] * np.asarray(tint[1:])
                    alpha = raw[:, :, 3] * tint[0]
                    if source["blend"] == 3:
                        rgb *= alpha[:, :, None] / 255
                        alpha = np.clip(rgb.max(axis=2) * 8, 0, 255)
                    else:
                        alpha = np.clip(alpha * 2, 0, 255)
                    pixels = np.dstack((np.clip(rgb, 0, 255), alpha)).astype(np.uint8)
                    image = Image.fromarray(pixels).resize((20, 20), Image.Resampling.BOX)
                    images.append(image)
                while images and not np.any(shade_image(images[-1])):
                    images.pop()
                if not images:
                    raise ValueError(f"Source impact plate vanished: {effect.name}, {selected}")
                size = min(12, max(2, round(sum(source["radius"]) * SCALE * 4)))
                pixels = (size, *(shade_image(image).tobytes() for image in images))
                if pixels not in sprite_keys:
                    index = next_index + len(sprite_keys)
                    add_fx(f"source_material_{index}", images, 2, size)
                    sprite_keys[pixels] = index
                shared[identity] = sprite_keys[pixels]
            index = shared[identity]
            row.append(index)
            receipt[IMPACT_MATERIALS[material][1]] = dict(
                response=effect.name, particle=source["particle"], bitmap=source["bitmap"],
                sequence=source["sequence"], fx=index)
        table.append("{" + ",".join(map(str, row)) + "}")
        sources[path] = receipt
    if next_index + len(sprite_keys) > 255:
        raise ValueError("Source impact effects exceed the simulation's sprite index range")
    parts.append("const uint8_t halo_material_effects[HALO_IMPACT_TYPES][HALO_MAT_COUNT] = {"
                 + ",".join(table) + "};\n")
    return sources


def water_contact_particles(cache):
    from bake_vehicle_fx import particles, resolved_frames

    contact = source_charged_wall_audio(cache)
    water = next(row for row in contact["materials"] if row["material"] == "water")
    binding, = water["responses"]
    effect = cache.tag("effe", binding["effect"])
    event, = cache.block(effect.address + cache.fields("Effect")["events"], "EffectEvent", 32)
    kind = "EffectEvent"
    if any(cache.value(event, kind, "duration bounds", "<2f") +
           cache.value(event, kind, "delay bounds", "<2f") +
           cache.value(event, kind, "skip fraction", "<f")):
        raise ValueError(f"Charged water particle timing changed in {cache.name}")
    markers = cache.block(effect.address + cache.fields("Effect")["locations"], "EffectLocation", 32)
    emitters = cache.block(event + cache.fields(kind)["particles"], "EffectParticle", 128)
    layers = []
    for emitter, source in zip(emitters, particles(cache, effect.name), strict=True):
        marker = cache.value(emitter, "EffectParticle", "location", "<h")[0]
        environment = cache.value(emitter, "EffectParticle", "create in", "<H")[0]
        spread = cache.value(emitter, "EffectParticle", "distribution radius", "<2f")
        cone = cache.value(emitter, "EffectParticle", "velocity cone angle", "<f")[0]
        if cache.string(markers[marker]) != "gravity" or environment not in (0, 2):
            raise ValueError(f"Unsupported charged water emitter in {cache.name}")
        frame, = resolved_frames(cache, source)
        plate = frame.convert("RGBA")
        source.update(marker="gravity", environment=environment, distribution_radius=spread,
                      velocity_cone=cone, rgba_sha256=hashlib.sha256(plate.tobytes()).hexdigest())
        layers.append((source, plate))
    return binding, layers


def source_charged_water_fx(xbox, pc):
    """Flatten the source water emitters into one deterministic 2-bit effect board."""
    from bake_vehicle_fx import particle_tint
    from gen_mechanics import TICK_HZ

    binding, layers = water_contact_particles(xbox)
    pc_binding, pc_layers = water_contact_particles(pc)
    signature = lambda source: {key: val for key, val in source.items() if key != "point_physics"}
    if binding != pc_binding or [signature(s) for s, _ in layers] != [signature(s) for s, _ in pc_layers]:
        raise ValueError("Xbox and PC charged water particle sources disagree")

    rng = random.Random(0)
    particles, counts = [], []
    for source, image in layers:
        count = rng.randint(*source["count"])
        counts.append(count)
        physics = source["point_physics"]
        medium = "water" if source["environment"] == 2 else "air"
        # Original point physics uses zero wind here for the offline projection.
        mass = physics["mass scale"] + {"air": .0011, "water": 1.0}[medium] * 118613.34
        acceleration = 0.0035651792 * 30**2 * physics[medium + " gravity scale"]
        for _ in range(count):
            radius = rng.uniform(*source["radius"])
            lifespan = rng.uniform(*source["lifespan"])
            tint = particle_tint(source, rng.random())
            speed = rng.uniform(*source["velocity"])
            bearing = rng.random() * math.tau
            angle = rng.random() * source["velocity_cone"]
            forward = -1 if source["direction"][0] > 0 else 1
            vx = speed * math.sin(angle) * math.cos(bearing)
            vy = forward * speed * math.cos(angle)
            vz = speed * math.sin(angle) * math.sin(bearing)
            distance = rng.uniform(*source["distribution_radius"])
            height = rng.uniform(-1, 1)
            bearing = rng.random() * math.tau
            spread = distance * math.sqrt(1 - height**2)
            start = (spread * math.cos(bearing), distance * height, spread * math.sin(bearing))
            drag = physics[medium + " friction"] / (mass * radius)
            plate = image
            if source["emitter_flags"] & 2:
                plate = plate.rotate(rng.random() * 360, resample=Image.Resampling.BICUBIC)
            particles.append((source, plate, lifespan, radius, tint, start, (vx, vy, vz), drag,
                              acceleration))

    side = 24
    ticks = max(1, round(TICK_HZ * .16))
    frames, extent = [], 0.0
    for tick in range(0, math.ceil(max(p[2] for p in particles) * TICK_HZ), ticks):
        age = tick / TICK_HZ
        active = []
        for source, plate, life, radius, tint, start, velocity, drag, accel in particles:
            if age >= life:
                continue
            distance = -math.expm1(-drag * age) / drag
            x, y, z = [a + speed * distance for a, speed in zip(start, velocity, strict=True)]
            y += accel * (age - distance) / drag
            a, b = source["radius_animation"]
            width = 2 * radius * (a + (b - a) * age / life)
            height = width * plate.height / plate.width
            fade_in = min(1, age / source["fade_in"]) if source["fade_in"] else 1
            fade_out = min(1, (life - age) / source["fade_out"]) if source["fade_out"] else 1
            alpha = tint[0] * fade_in * fade_out
            extent = max(extent, abs(x) + width / 2, abs(y) + height / 2)
            active.append((z, x, y, width, height, plate, source["blend"], alpha, tint[1:]))
        frames.append(active)

    images = []
    scale = side / (2 * extent)
    for active in frames:
        rgb = np.zeros((side, side, 3), dtype=np.float32)
        for _, x, y, w, h, plate, blend, alpha, tint in sorted(active, key=lambda row: -row[0]):
            width, height = max(1, round(w * scale)), max(1, round(h * scale))
            layer = Image.new("RGBA", (side, side))
            layer.paste(plate.resize((width, height), Image.Resampling.BOX),
                        (round(side / 2 + x * scale - width / 2),
                         round(side / 2 - y * scale - height / 2)))
            rgba = np.asarray(layer, dtype=np.float32)
            coverage = rgba[:, :, 3:] * (alpha / 255)
            light = rgba[:, :, :3] * tint * coverage
            rgb = rgb + light if blend == 3 else rgb * (1 - coverage) + light
        coverage = np.where(rgb.max(axis=2) >= 18, 255, 0)
        images.append(Image.fromarray(np.dstack((rgb.clip(0, 255), coverage)).astype(np.uint8)))
    while images and not np.any(shade_image(images[-1])):
        images.pop()
    if not images:
        raise ValueError("Source charged water splash vanished at native resolution")
    size = min(24, round(2 * extent * SCALE * 4))
    receipt = dict(response=binding, caches=[xbox.name, pc.name], particles=[s for s, _ in layers],
                   sampled_particle_counts=counts, sample_seed=0, frames=len(images), frame_ticks=ticks,
                   width_metres=size / 4, unscaled_width_metres=2 * extent * SCALE,
                   representation="one screen-aligned board, zero wind, fixed air/water drag, "
                                  "water material as emitter gate, capped to a six-metre footprint",
                   packed_frame_sha256=[hashlib.sha256(shade_image(im).tobytes()).hexdigest()
                                        for im in images])
    return ("charged_water_impact", images, ticks, size), receipt


def effect_sprite_row(parts, key, images, frame_ticks, size_quarters):
    cells = []
    for index, image in enumerate(images):
        code, entry = sprite_c(f"{key}_{index}", shade_image(image))
        parts.append(code)
        cells.append(entry)
    parts.append(f"static const vbe_sprite {key}[] = {{{','.join(cells)}}};\n")
    return f"{{{key},{len(cells)},{frame_ticks},{size_quarters}}}"


def art(baked, viewmodels, output, used, gun_used, source_cache, framing, collections, tank_cache,
        xbox_actor_cache, pc_actor_cache):
    parts = ['#include "game.h"\n', font_c()]
    gun_names = []
    frames = {}
    packed_names = {}
    shared_columns = []
    column_offsets = {}
    pixel_words = []
    pixel_indices = {}
    raw_gun_words = 0
    gun_refs = 0
    folder = viewmodels / "weapons"
    melee_meta = folder / "melee.json"
    gun_used.add(melee_meta)
    melee = read_json(melee_meta)["weapons"]

    def emit_gun(name, packed):
        nonlocal raw_gun_words, gun_refs
        raw_gun_words += len(packed)
        references = [packed[0]]
        offset = 1
        while offset < len(packed):
            head = packed[offset]
            occupied = head >> 16
            next_column = offset + 1 + occupied.bit_count()
            column = (occupied, *packed[offset + 1:next_column])
            if column not in column_offsets:
                column_offsets[column] = len(shared_columns)
                shared_columns.append(occupied)
                for word in column[1:]:
                    index = pixel_indices.get(word)
                    if index is None:
                        index = pixel_indices[word] = len(pixel_words)
                        if index >= 65536:
                            raise ValueError("Too many distinct first-person framebuffer words")
                        pixel_words.append(word)
                    shared_columns.append(index)
            x = head & 0xFFFF
            references.append(x | (column_offsets[column] << 9))
            offset = next_column
        parts.append(f"static const uint32_t {name}[] = {{{','.join(map(str, references))}}};\n")
        gun_refs += len(references)

    from bake_pickups import load_world, render_cell

    flag = render_cell(load_world(source_cache, r"weapons\flag\flag"), (0, 1, 0.08),
                       cell=(32, 48), fill=0.96)
    flag_fp = render_cell(load_world(source_cache, r"weapons\flag\fp\fp"), (1, -1, 0.18),
                          cell=(112, 120), fill=0.98)
    flag_bitmaps = (r"weapons\flag\bitmaps\flag_red", r"weapons\flag\bitmaps\flags_blue")
    flag_entries = []
    flag_cloth = {}
    for team, path in enumerate(flag_bitmaps):
        bitmap = source_cache.image(source_cache.tag("bitm", path), 0)
        flag_cloth[path] = hashlib.sha256(bitmap.tobytes()).hexdigest()
        world = flag_with_cloth(flag, bitmap, (22, 11), shift=7)
        code, entry = sprite_c(f"flag_world_{team}", shade_image(world))
        parts.append(code)
        flag_entries.append(entry)
        carried = flag_with_cloth(flag_fp, bitmap, (52, 26))
        emit_gun(f"flag_carried_{team}", gun_words(shade_image(carried), 245, 104, compact=True))
    parts.append("const vbe_sprite halo_flag_sprites[] = {" + ",".join(flag_entries) + "};\n")
    parts.append("const uint32_t *const halo_carried_flags[] = {flag_carried_0,flag_carried_1};\n")
    skull = render_cell(load_world(source_cache, r"weapons\ball\ball"), (1, 1, .15),
                        cell=(32, 32), fill=.94)
    code, entry = sprite_c("ball_world", shade_image(skull, mid=64, bright=142))
    parts.extend((code, f"const vbe_sprite halo_ball_sprite = {entry};\n"))
    skull_fp = load_world(source_cache, r"weapons\ball\fp\fp")
    poses = []
    for i, (roll, x, y) in enumerate(((0, 254, 131), (-.23, 229, 111), (.23, 181, 102), (.11, 226, 123))):
        pose = render_cell(skull_fp, (1, -1, .18), cell=(110, 91), fill=.94, roll=roll)
        name = f"ball_carried_{i}"
        emit_gun(name, gun_words(shade_image(pose), x, y, compact=True))
        poses.append(name)
    parts.append("const uint32_t *const halo_carried_ball[] = {" + ",".join(poses) + "};\n")
    damage = source_cache.tag("jpt!", r"weapons\ball\melee")
    value, = source_cache.value(damage.address, "DamageEffect", "damage lower bound", "<f")
    parts.append(f"const int halo_ball_melee_damage = {round(value)};\n")

    def pack_gun(name, path, flash=None):
        key = path, flash
        if key in packed_names:
            return packed_names[key]
        gun_used.add(path)
        with Image.open(path) as source:
            image = source.convert("RGBA")
        if flash:
            gun_used.add(flash)
            with Image.open(flash) as source:
                image = Image.alpha_composite(source.convert("RGBA"), image)
        emit_gun(name, gun_words(viewmodel_pixels(image), 0, 0, compact=True))
        packed_names[key] = name
        return name

    parts.append(f"const fx halo_eye_half = {fx(HALO_EYE_HALF_M)};\n")
    needler_bases, needler_ammo = needler_display(folder, output, gun_used, parts, emit_gun)
    for i, (weapon, _) in enumerate(WEAPONS):
        idle = folder / f"{weapon}.png"
        fire = folder / f"{weapon}_fire.png"
        flash = folder / f"{weapon}_flash.png"
        flash = flash if flash.is_file() else None
        reload_poses = [folder / f"{weapon}_reload_{j}.png" if weapon in framing["reload_sources"] else idle
                        for j in range(4)]
        melees = [folder / name for name in melee[weapon]["files"]]
        if len(melees) != 4:
            raise ValueError(f"Expected four source melee poses for {weapon}")
        selected = [(idle, None), (fire, flash), (fire, None)]
        selected += [(path, None) for path in melees + reload_poses]
        frames[weapon] = dict(idle=idle.name, fire=fire.name, flash=flash.name if flash else None,
                              melee=[path.name for path in melees],
                              reload=[path.name for path in reload_poses])
        for frame, (path, layer) in enumerate(selected):
            if weapon == "needler" and frame < 3:
                gun_names.append(needler_bases[int(frame != 0)])
            else:
                gun_names.append(pack_gun(f"gun_{i}_{frame}", path, layer))
    frames["needler"]["ammo_overlay"] = needler_ammo
    parts.append("const uint32_t *const art_guns[] = {" + ",".join(gun_names) + "};\n")

    # Owned 3D Morton-unswizzled plasma shield noise (64-byte static LUT for 1P/3P Fresnel shield static).
    # Always decode from xbox_actor_cache (beavercreek.map) so all 5 PC packs share identical noise.
    shield_noise_tag = xbox_actor_cache.tag("bitm", r"characters\elite\bitmaps\plasma shield noise")
    bd_rows = xbox_actor_cache.block(shield_noise_tag.address + xbox_actor_cache.fields("Bitmap")["bitmap data"], "BitmapData", 48)
    if not bd_rows:
        raise ValueError("Plasma shield noise bitmap has no image descriptors")
    bd_raw = xbox_actor_cache.read(bd_rows[0], 48)
    sig, nw, nh, nd, nkind, nfmt, nflags, _, _, _, npoff, nsize = struct.unpack_from("<4sHHHHHHhhHxxII", bd_raw)
    if sig != b"mtib" or (nw, nh, nd) != (32, 32, 32) or nkind != 1 or nfmt != 3:
        raise ValueError("Unexpected Xbox plasma shield noise 3D bitmap layout")
    mip0_bytes = nw * nh * nd * 2
    if nsize < mip0_bytes or npoff + mip0_bytes > len(xbox_actor_cache.map.data):
        raise ValueError("Xbox plasma shield noise payload is truncated")
    noise_src = xbox_actor_cache.map.data[npoff:npoff + mip0_bytes]
    swizzled = bool(nflags & 8)

    def _morton3(mx, my, mz):
        mv = 0
        for bit in range(5):
            mv |= ((mx >> bit) & 1) << (3 * bit)
            mv |= ((my >> bit) & 1) << (3 * bit + 1)
            mv |= ((mz >> bit) & 1) << (3 * bit + 2)
        return mv

    slice0 = np.zeros((nh, nw), dtype=np.float32)
    for my in range(nh):
        for mx in range(nw):
            midx = _morton3(mx, my, 0) if swizzled else (my * nw + mx)
            slice0[my, mx] = noise_src[midx * 2]
    # Downsample 32x32 slice0 to 8x8 via 4x4 box average and quantize to 0..3.
    noise_arr = slice0.reshape(8, 4, 8, 4).mean(axis=(1, 3))
    n_lo, n_hi = float(noise_arr.min()), float(noise_arr.max())
    if n_hi > n_lo:
        noise_q = np.clip(np.round((noise_arr - n_lo) * 3.0 / (n_hi - n_lo)), 0, 3).astype(np.uint8).ravel()
    else:
        noise_q = np.full(64, 2, dtype=np.uint8)
    parts.append("const uint8_t halo_shield_noise[64] = {" + ",".join(str(int(v)) for v in noise_q) + "};\n")

    # Owned 1P arm-only Fresnel shield masks (2x2 pixel cells, strictly zero weapon pixels).
    arm_mask_rows = []
    for i, (weapon, _) in enumerate(WEAPONS):
        pose_ptrs = []
        for pose_idx, suffix in enumerate(("_arm_mask.png", "_fire_arm_mask.png")):
            mpath = folder / f"{weapon}{suffix}"
            if not mpath.is_file():
                pose_ptrs.append("0")
                continue
            gun_used.add(mpath)
            with Image.open(mpath) as m_img:
                m_arr = np.asarray(m_img.convert("L"), dtype=np.uint8)
            h_px, w_px = m_arr.shape
            bw, bh = w_px // 2, h_px // 2
            # Strict zero-weapon-pixel invariant: require all 4 pixels in each 2x2 block to be arm pixels.
            blocks = (m_arr[:bh * 2:2, :bw * 2:2] >= 128) & (m_arr[:bh * 2:2, 1:bw * 2:2] >= 128) & \
                     (m_arr[1:bh * 2:2, :bw * 2:2] >= 128) & (m_arr[1:bh * 2:2, 1:bw * 2:2] >= 128)
            ys, xs = np.nonzero(blocks)
            if not xs.size:
                pose_ptrs.append("0")
                continue
            bx0, bx1 = int(xs.min()), int(xs.max()) + 1
            by0, by1 = int(ys.min()), int(ys.max()) + 1
            cw, ch = bx1 - bx0, by1 - by0
            sub = blocks[by0:by1, bx0:bx1].ravel()
            nbytes = (sub.size + 7) // 8
            packed_bits = bytearray(nbytes)
            for idx_bit in np.flatnonzero(sub):
                packed_bits[int(idx_bit) >> 3] |= 1 << (int(idx_bit) & 7)
            bname = f"fp_arm_bits_{i}_{pose_idx}"
            mname = f"fp_arm_mask_{i}_{pose_idx}"
            parts.append(f"static const uint8_t {bname}[] = {{{','.join(map(str, packed_bits))}}};\n")
            parts.append(f"static const halo_arm_mask {mname} = {{{bx0 * 2},{by0 * 2},{cw},{ch},{bname}}};\n")
            pose_ptrs.append(f"&{mname}")
        arm_mask_rows.append("{" + ",".join(pose_ptrs) + "}")
    parts.append("const halo_arm_mask *const halo_fp_arm_masks[WEAPON_COUNT][2] = {" + ",".join(arm_mask_rows) + "};\n")
    throw_names = []
    for weapon, _ in WEAPONS:
        meta = framing["throw_sources"][weapon]
        for i in range(len(meta["frames"])):
            path = folder / f"{weapon}_throw_{i}.png"
            throw_names.append(pack_gun(f"throw_{weapon}_{i}", path))
        frames[weapon]["throw"] = meta
    parts.append("const uint32_t *const halo_throw_poses[] = {" + ",".join(throw_names) + "};\n")
    throw_body = framing["throw_body"]
    throw_path = viewmodels / throw_body["sheet"]
    gun_used.add(throw_path)
    throw_body_entries = []
    with Image.open(throw_path) as sheet:
        for row in range(len(throw_body["frames"])):
            for facing in range(8):
                x, y = facing * 96, row * 96
                cell = sheet.crop((x, y, x + 96, y + 96))
                pixels = shade_image(cell.resize((48, 48), Image.Resampling.NEAREST))
                code, entry = sprite_c(f"trooper_throw_{row}_{facing}", pixels)
                parts.append(code)
                throw_body_entries.append(entry)
    parts.append("const vbe_sprite halo_trooper_throw[] = {" + ",".join(throw_body_entries) + "};\n")
    charge_pose = folder / "plasma_pistol_charge.png"
    charge_glow = folder / "plasma_pistol_charge_glow.png"
    pose = pack_gun("pp_charge_pose", charge_pose)
    glow = pack_gun("pp_charge_glow", charge_pose, charge_glow)
    parts.append(f"const uint32_t *const halo_pp_charge_poses[2] = {{{pose},{glow}}};\n")
    frames["plasma_pistol"]["charge"] = [charge_pose.name, charge_glow.name]
    release_paths = [folder / f"plasma_pistol_release_{i}.png" for i in range(4)]
    release_poses = [pack_gun(f"pp_release_{i}", path) for i, path in enumerate(release_paths)]
    parts.append("const uint32_t *const halo_pp_release_poses[4] = {" + ",".join(release_poses) + "};\n")
    frames["plasma_pistol"]["release"] = [path.name for path in release_paths]
    frames["plasma_pistol"]["release_projectile"] = framing["plasma_pistol_effects"]["release_projectile"]
    flame_paths = [folder / f"flamethrower_muzzle_{i}.png" for i in range(4)]
    flame_poses = [pack_gun(f"flame_muzzle_{i}", path) for i, path in enumerate(flame_paths)]
    parts.append("const uint32_t *const halo_flame_muzzle[4] = {" + ",".join(flame_poses) + "};\n")
    frames["flamethrower"]["muzzle"] = [path.name for path in flame_paths]

    meters = []
    for key in ("plasma_pistol", "plasma_pistol_fire", "plasma_pistol_charge",
                "plasma_rifle", "plasma_rifle_fire", *(path.stem for path in release_paths)):
        path = folder / f"{key}_meter.png"
        gun_used.add(path)
        with Image.open(path) as source:
            if source.size != halo_viewmodels.SCREEN:
                raise ValueError(f"Invalid Virtual Boy meter canvas: {path.name}")
            mask = np.array(source.convert("RGBA"))
        bands = np.where(mask[:, :, 3] >= 128, mask[:, :, 0], 0)
        variants = []
        for level in range(5):
            name = f"{key}_gauge_{level}"
            pixels = np.where(bands == 0, 0, np.where(bands <= level, 3, 1)).astype(np.uint8)
            emit_gun(name, gun_words(pixels, 0, 0, compact=True))
            variants.append(name)
        meters.append("{" + ",".join(variants) + "}")
    parts.append("const uint32_t *const halo_energy_gauges[9][5] = {" + ",".join(meters) + "};\n")
    for key in ("plasma_pistol", "plasma_rifle"):
        path = folder / f"{key}_meter.json"
        gun_used.add(path)
        frames[key]["meter"] = read_json(path)

    actor_frames = actor_art(baked, output, used, parts, xbox_actor_cache, pc_actor_cache)
    actor_frames["throw"] = throw_body

    # Pickup cells use their authored order as recorded in the GBA metadata.
    path = baked / "sprites/pickups.png"
    meta = path.with_suffix(".json")
    used.update((path, meta))
    info = read_json(meta)
    cellw, cellh = info["cell"]
    entries = []
    with Image.open(path) as sheet:
        cols = sheet.width // cellw
        by_name = {entry["model"].rsplit(chr(92), 1)[-1].replace(" ", "_"): entry["cell"]
                   for entry in info["items"]}
        by_name["fuel_rod"] = by_name["plasma_cannon"]
        for i, name in enumerate([w[0] for w in WEAPONS] + ["frag_grenade", "plasma_grenade"]):
            if name not in by_name:
                entries.append("{0,0,0,0}")
                continue
            x, y = by_name[name] % cols * cellw, by_name[name] // cols * cellh
            image = sheet.crop((x, y, x+cellw, y+cellh))
            c, entry = sprite_c(f"item_{i}", shade_image(image))
            parts.append(c)
            entries.append(entry)
    # The source bake orders the 16px powerup cells as health, overshield, camo, ammo.
    powerups = baked / "sprites/powerups.png"
    used.add(powerups)
    with Image.open(powerups) as sheet:
        if sheet.size != (64, 16):
            raise ValueError("Unexpected source powerup sheet dimensions")
        for i in range(3):
            image = sheet.crop((i * 16, 0, (i + 1) * 16, 16))
            c, entry = sprite_c(f"powerup_{i}", shade_image(image))
            parts.append(c)
            entries.append(entry)
    parts.append("const vbe_sprite art_items[] = {" + ",".join(entries) + "};\n")
    limits = ", ".join(f"{{{camo}, {shield}}}" for camo, shield in collections)
    parts.append("const uint32_t halo_powerup_collections[][2] = {" + (limits or "{0, 0}") + "};\n")
    def gun_bytes():
        return 2 * len(shared_columns) + 4 * (len(pixel_words) + gun_refs)

    gun_packing = dict(bytes=gun_bytes(), previous_bytes=4 * raw_gun_words,
                       unique_columns=len(column_offsets), framing=framing)
    ar_screen = rifle_display(folder, gun_used, emit_gun, parts)
    parts.append("const uint16_t halo_gun_columns[] = {" + ",".join(map(str, shared_columns)) + "};\n")
    parts.append("const uint32_t halo_gun_pixel_words[] = {" + ",".join(map(str, pixel_words)) + "};\n")
    gun_packing["ar_screen_bytes"] = gun_bytes() - gun_packing["bytes"]
    gun_packing["column_bytes"] = 2 * len(shared_columns)
    gun_packing["pixel_word_count"] = len(pixel_words)
    frames["assault_rifle"]["screen"] = ar_screen
    path = baked / "sprites/impacts.png"
    meta = path.with_suffix(".json")
    used.update((path, meta))
    info = read_json(meta)
    impact_path, impact_info = path, info
    effects_path = baked / "sprites/effects2.png"
    effects_meta = effects_path.with_suffix(".json")
    streak_path = baked / "sprites/streaks.png"
    streak_meta = streak_path.with_suffix(".json")
    used.update((effects_path, effects_meta, streak_path, streak_meta))
    effect_info = read_json(effects_meta)
    effect_cells = {row["name"]: row for row in effect_info["cells"]}
    streak_info = read_json(streak_meta)
    smoke_path = baked / "sprites/effects.png"
    used.add(smoke_path)
    fx_rows = []

    def add_fx(key, images, frame_ticks, size_quarters):
        fx_rows.append(effect_sprite_row(parts, key, images, frame_ticks, size_quarters))

    with Image.open(impact_path) as impacts:
        for key, count, ticks, size in (("bullet_sparks", 4, 1, 2), ("frag_explosion", 6, 3, 8),
                                        ("plasma_grenade_det", 6, 3, 8), ("rocket_explosion", 8, 2, 10)):
            images = []
            for index in range(count):
                cell = impact_info["cells"][f"{key}_{index}"]
                x, y = cell["x"], cell["y"]
                images.append(impacts.crop((x, y, x + cell["w"], y + cell["h"])))
            add_fx(key, images, ticks, size)
            if key == "bullet_sparks":
                fx_rows.append("{0}")
    entries = []
    with Image.open(effects_path) as effects, Image.open(streak_path) as streaks:
        side = effect_info["cell"]
        fuel_frames = []
        for index in range(4):
            cell = effect_cells[f"fuelrod_expl_{index}"]
            x, y = cell["col"] * side, cell["row"] * side
            fuel_frames.append(effects.crop((x, y, x + side, y + side)))
        add_fx("fuelrod_explosion", fuel_frames, 3, 8)
        for key in ("ar_tracer", "pistol_tracer", "sniper_trail"):
            if key == "pistol_tracer":
                fx_rows.append("{0}")  # The source pistol has no contrail.
                continue
            w, h = streak_info["cell"]
            x = streak_info["streaks"][key]["col"] * w
            add_fx(key, [streaks.crop((x, 0, x + w, h))], 2, 3)
        for i, key in enumerate(("rocket", "fuelrod_proj_0", "needle", "plasma_rifle_bolt",
                                  "pp_bolt_0", "overcharge_0", "flame_0")):
            if key in effect_cells:
                cell = effect_cells[key]
                w = h = effect_info["cell"]
                x, y = cell["col"] * w, cell["row"] * h
                image = effects.crop((x, y, x + w, y + h))
            else:
                w, h = streak_info["cell"]
                x = streak_info["streaks"][key]["col"] * w
                image = streaks.crop((x, 0, x + w, h))
            pixels = shade_image(image)
            if key == "needle":
                pixels = dark_outline(pixels, pixels != 0)
            c, entry = sprite_c(f"projectile_{i}", pixels)
            parts.append(c)
            entries.append(entry)
    with Image.open(smoke_path) as smoke:
        add_fx("rocket_smoke", [smoke.crop((x, 32, x + 16, 48)) for x in (96, 112)], 3, 3)
    source_fx = []
    source_effects = source_combat_effects(tank_cache, lambda *row: source_fx.append(row), parts)
    for row in source_fx[:3]:
        add_fx(*row)
    with Image.open(impact_path) as impacts:
        for key, size in (("plasma_splash", 3), ("pp_impact", 3), ("overcharge_impact", 8),
                          ("bullet_dust", 2)):
            images = []
            for name in impact_info["sequences"][key]:
                cell = impact_info["cells"][name]
                x, y, w, h = (cell[field] for field in ("x", "y", "w", "h"))
                images.append(impacts.crop((x, y, x + w, y + h)))
            add_fx(key, images, 2, size)
    with Image.open(effects_path) as effects:
        size = effect_info["cell"]
        images = []
        for index in range(2):
            cell = effect_cells[f"pellet_impact_{index}"]
            x, y = cell["col"] * size, cell["row"] * size
            images.append(effects.crop((x, y, x + size, y + size)))
        add_fx("pellet_impact", images, 2, 2)
    for row in source_fx[3:]:
        add_fx(*row)
    # Indices 21, 22, 23: owned shield spark, tiny crisp unshielded blood spray, and explosive scorch mark.
    # Always decode from xbox_actor_cache (beavercreek.map) so all Xbox + PC packs share identical FX.
    spark_tag = xbox_actor_cache.tag("bitm", r"effects\particles\energy\bitmaps\shield jackal spark")
    spark_im = xbox_actor_cache.image(spark_tag, 0).convert("RGBA").resize((16, 16), Image.Resampling.BILINEAR)
    add_fx("shield_spark", [spark_im, spark_im.transpose(Image.Transpose.FLIP_LEFT_RIGHT)], 2, 2)

    blood_tag = xbox_actor_cache.tag("bitm", r"effects\particles\solid\bitmaps\blood h impact")
    blood_rgba = np.asarray(xbox_actor_cache.image(blood_tag, 0).convert("RGBA").resize((8, 8), Image.Resampling.BILINEAR), dtype=np.uint8).copy()
    # Raise alpha cutoff (>= 96) so droplets stay crisp (never fuzzy blobs) and clamped to 2-5 px on screen.
    blood_rgba[blood_rgba[..., 3] < 96, 3] = 0
    if not np.any(blood_rgba[..., 3] >= 96):
        blood_rgba = np.asarray(xbox_actor_cache.image(blood_tag, 0).convert("RGBA").resize((8, 8), Image.Resampling.BILINEAR), dtype=np.uint8)
    add_fx("blood_spray", [Image.fromarray(blood_rgba)], 4, 1)

    scorch_tag = xbox_actor_cache.tag("bitm", r"effects\decals\bullet holes\bitmaps\plasma burn large")
    scorch_raw = np.asarray(xbox_actor_cache.image(scorch_tag, 0).convert("RGBA"), dtype=np.uint8)
    # Double-multiply plate: the actual burn crater has low luma (< 96) or low alpha (< 64) vs neutral background.
    scorch_luma = (0.299 * scorch_raw[..., 0] + 0.587 * scorch_raw[..., 1] + 0.114 * scorch_raw[..., 2])
    crater_mask = (scorch_luma < 96) | (scorch_raw[..., 3] < 64)
    cys, cxs = np.nonzero(crater_mask)
    if cxs.size:
        cropped = crater_mask[int(cys.min()):int(cys.max()) + 1, int(cxs.min()):int(cxs.max()) + 1]
    else:
        cropped = crater_mask
    crater_im = Image.fromarray((cropped.astype(np.uint8) * 255), mode="L").resize((16, 16), Image.Resampling.BILINEAR)
    crater_16 = np.asarray(crater_im, dtype=np.uint8) >= 96
    scorch_out = np.zeros((16, 16, 4), dtype=np.uint8)
    scorch_out[crater_16] = (96, 24, 24, 255)
    add_fx("scorch_mark", [Image.fromarray(scorch_out)], 200, 4)

    material_effects = source_impact_effects(tank_cache, add_fx, parts, len(fx_rows))
    water_fx, water_receipt = source_charged_water_fx(xbox_actor_cache, pc_actor_cache)
    water_receipt["fx"] = len(fx_rows)
    if len(fx_rows) >= 255:
        raise ValueError("Charged water effect exceeds the simulation's sprite index range")
    parts.append(f"const uint8_t halo_charged_water_fx = {len(fx_rows)};\n")
    add_fx(*water_fx)
    effects_receipt = dict(**source_effects,
                           charged_water_impact=water_receipt,
                           source_material_impacts=material_effects,
                           source_impact_sequences={key: impact_info["sources"][key] for key in (
                               "plasma_splash", "pp_impact", "overcharge_impact", "bullet_dust")},
                           projectile_plates=effect_info["sources"],
                           trace_sources=streak_info["streaks"])
    parts.append("const halo_fx_anim halo_effects[] = {" + ",".join(fx_rows) + "};\n")
    parts.append("const vbe_sprite halo_projectile_sprites[] = {" + ",".join(entries) + "};\n")
    vehicles = baked / "vehicles/sprites"
    for key, symbol in (("rwarthog", "art_vehicles"), ("warthog", "halo_warthog_sprites"),
                        ("ghost", "halo_ghost_sprites"), ("banshee", "halo_banshee_sprites")):
        meta = vehicles / f"{key}_far.json"
        sheet_path = meta.with_suffix(".png")
        used.update((meta, sheet_path))
        entries = []
        anchors = []
        with Image.open(sheet_path) as sheet:
            cells = {(row["yaw"], row["pitch"]): row for row in read_json(meta)["cells"]
                     if row["sheet"] == sheet_path.name and row["part"] == "full" and row["roll"] == 0}
            pitches = (-12, 0, 12) if key == "banshee" else (0, 12)
            for i, (pitch, yaw) in enumerate((p, a * 22.5) for p in pitches for a in range(9)):
                row = cells[yaw, pitch]
                x, y, w = (row[k] for k in ("x", "y", "w"))
                ax, ay = row["anchor"]
                if key in ("ghost", "banshee"):
                    # The hull extends below the model origin.
                    height = row["h"]
                    anchors.append(f"{{{round(w / 2 - ax)}, {round(height - ay)}}}")
                else:
                    height = round(ay)
                image = sheet.crop((x, y, x + w, y + height))
                code, entry = sprite_c(f"{key}_{i}", shade_image(image, mid=21, bright=38))
                parts.append(code)
                entries.append(entry)
        parts.append(f"const vbe_sprite {symbol}[] = {{" + ",".join(entries) + "};\n")
        if anchors:
            parts.append(f"const int8_t halo_{key}_anchors[][2] = {{" + ",".join(anchors) + "};\n")
    meta = vehicles / "turret_far.json"
    sheet_path = vehicles / "turret_far.png"
    used.update((meta, sheet_path))
    entries = []
    with Image.open(sheet_path) as sheet:
        cells = {(row["part"], row["pitch"], row["yaw"]): row for row in read_json(meta)["cells"]
                 if row["sheet"] == sheet_path.name and row["roll"] == 0}
        for part in ("hull", "turret"):
            for pitch in (-12, 0, 12):
                for i in range(9):
                    row = cells[part, pitch, i * 22.5]
                    x, y, w = (row[key] for key in ("x", "y", "w"))
                    image = sheet.crop((x, y, x + w, y + 32))
                    code, entry = sprite_c(f"gun_turret_{part}_{pitch + 12}_{i}",
                                           shade_image(image, mid=31, bright=66))
                    parts.append(code)
                    entries.append(entry)
    parts.append("const vbe_sprite halo_turret_sprites[] = {" + ",".join(entries) + "};\n")
    meta = vehicles / "scorpion_far.json"
    sheet_path = meta.with_suffix(".png")
    used.update((meta, sheet_path))
    entries, anchors = [], []
    with Image.open(sheet_path) as sheet:
        cells = {(row["part"], row["pitch"], row["yaw"]): row for row in read_json(meta)["cells"]
                 if row["sheet"] == sheet_path.name and row["roll"] == 0}
        for part, facings in (("hull", 9), ("turret", 16)):
            for pitch in (-12, 0, 12):
                for i in range(facings):
                    row = cells[part, pitch, i * 22.5]
                    x, y, w, h = (row[key] for key in ("x", "y", "w", "h"))
                    if part == "hull":
                        ax, ay = row["anchor"]
                        anchors.append(f"{{{round(w / 2 - ax)}, {round(h - ay)}}}")
                    image = sheet.crop((x, y, x + w, y + h))
                    code, entry = sprite_c(f"scorpion_{part}_{pitch + 12}_{i}", shade_image(image, mid=30, bright=61))
                    parts.append(code)
                    entries.append(entry)
    parts.append("const vbe_sprite halo_scorpion_sprites[] = {" + ",".join(entries) + "};\n")
    parts.append("const int8_t halo_scorpion_anchors[][2] = {" + ",".join(anchors) + "};\n")
    parts.append("const vbe_sprite art_effects[4] = {{0}};\n")
    marker = np.zeros((24, 7), dtype=np.uint8)
    marker[:3, 1:6] = 2
    marker[:2, 2:5] = 3
    marker[3:, 2:5] = 1
    marker[3::3, 3] = 3
    code, entry = sprite_c("hill_marker", marker)
    parts.extend((code, f"const vbe_sprite halo_hill_marker = {entry};\n"))
    (output / "art.c").write_text("".join(parts), encoding="ascii")
    return frames, actor_frames, gun_packing, flag_cloth, effects_receipt


def visor_art(baked, output, used, xbox_cache, pc_cache):
    from bake_hud import WPHI

    folder = baked / "hud"
    atlas = folder / "hud.png"
    metadata = folder / "hud.json"
    used.update((atlas, metadata, folder / "weapon_icons.json"))
    elements = read_json(metadata)["elements"]
    code = []
    hud = xbox_cache.tag("hudg", r"ui\hud\default")
    tracker_range, = xbox_cache.value(hud.address, "HUDGlobals", "motion sensor range", "<f")
    tracker_speed_squared, = xbox_cache.value(hud.address, "HUDGlobals", "motion sensor velocity sensitivity", "<f")
    tracker_scale, = xbox_cache.value(hud.address, "HUDGlobals", "motion sensor scale", "<f")
    import gen_mechanics
    code.extend((f"#define HALO_TRACKER_RANGE {round(tracker_range * SCALE * 65536)}",
                 f"#define HALO_TRACKER_SPEED_SQUARED {round(tracker_speed_squared * (SCALE * 30 / gen_mechanics.TICK_HZ) ** 2 * 2**32)}u"))
    tracker = dict(tag=hud.name, range=tracker_range, velocity_sensitivity=tracker_speed_squared, scale=tracker_scale)

    def emit(name, image, shades=None, mask=None):
        if shades is None:
            shades = shade_image(image, mid=54, bright=126)
        words = [sum(int(pixel) << (2 * row) for row, pixel in enumerate(shades[y:y+16, x]))
                 for x in range(image.width) for y in range(0, image.height, 16)]
        code.append(f"static const uint32_t {name}_pixels[] = {{"
                    + ",".join(f"0x{word:08x}u" for word in words) + "};")
        if mask is not None:
            covered = [sum(3 << (2 * row) for row, pixel in enumerate(mask[y:y+16, x]) if pixel)
                       for x in range(image.width) for y in range(0, image.height, 16)]
            code.append(f"static const uint32_t {name}_mask[] = {{"
                        + ",".join(f"0x{word:08x}u" for word in covered) + "};")
        return f"{{{image.width},{image.height},{name}_pixels,{name + '_mask' if mask is not None else '0'}}}"

    def outlined(name, image, shade, alpha=127):
        coverage = np.asarray(image.getchannel("A")) > alpha
        mask = np.asarray(image.getchannel("A").point(lambda v: 255 if v > alpha else 0).filter(
            ImageFilter.MaxFilter(3))) > 0
        return emit(name, image, np.where(coverage, shade, 0), mask)

    with Image.open(atlas) as sheet:
        def tile(name):
            cell = elements[name]
            x, y, w, h = (cell[key] for key in ("x", "y", "w", "h"))
            return sheet.crop((x, y, x + w, y + h))

        tiles = ("shield_left", "shield_full", "shield_empty", "shield_right",
                 "health_left", "health_full", "health_empty", "health_right",
                 "grenade_frag", "grenade_plasma", "motion_tracker",
                 "tracker_player", "blip_friend", "blip_enemy", "hit_marker")
        for name in tiles:
            entry = emit(name, tile(name))
            code.append(f"static const visor_sprite visor_{name} = {entry};")
        rows, reticles, scopes, labels, tuning, warnings, receipt = [], [], [], [], [], [], {}
        for key, _ in WEAPONS:
            icon = folder / f"weapon_icon_{key}.png"
            used.add(icon)
            with Image.open(icon) as image:
                rows.append(emit(f"icon_{key}", image))
            cache = pc_cache if key in ("fuel_rod", "flamethrower") else xbox_cache
            interface = cache.tag("wphi", WPHI[key])
            stem = "plasma_cannon" if key == "fuel_rod" else key.replace("_", " ")
            weapon_name = r"weapons" + "\\" + stem + "\\" + stem
            weapon = cache.tag("weap", weapon_name)
            near, = cache.value(weapon.address, "Weapon", "near reticle range", "<f")
            far, = cache.value(weapon.address, "Weapon", "far reticle range", "<f")
            intersects, = cache.value(weapon.address, "Weapon", "intersection reticle range", "<f")
            assist, = cache.value(weapon.address, "Weapon", "autoaim range", "<f")
            zoom = cache.value(weapon.address, "Weapon", "zoom magnification range", "<2f")
            visual_range = max(near, far, intersects) or assist
            tuning.append(f"{{{round(visual_range * SCALE * 65536)},{round(zoom[0])},{round(zoom[1])}}}")
            interface_fields = cache.fields("WeaponHUDInterface")
            crosshair_fields = cache.fields("WeaponHUDInterfaceCrosshair")
            aim_overlay = None
            scope_entries = []
            focus_reticle = False
            warning = None
            warning_c = "{0}"
            for crosshair in cache.block(interface.address + interface_fields["crosshairs"],
                                         "WeaponHUDInterfaceCrosshair", 64):
                kind, = cache.value(crosshair, "WeaponHUDInterfaceCrosshair", "crosshair type", "<h")
                bitmap = cache.dependency(crosshair + crosshair_fields["crosshair bitmap"])
                if bitmap and kind == 6:
                    entries = cache.block(crosshair + crosshair_fields["crosshair overlays"],
                                          "WeaponHUDInterfaceCrosshairOverlay", 64)
                    if len(entries) != 1:
                        raise ValueError(f"Unexpected source battery warning overlays for {key}")
                    overlay = entries[0]
                    mode = "WeaponHUDInterfaceCrosshairOverlay"
                    value = lambda field, fmt: cache.value(overlay, mode, field, fmt)
                    sequence, = value("sequence index", "<h")
                    flags, = value("flags", "<I")
                    flash_flags, = value("flash flags", "<H")
                    default, = value("default color", "<I")
                    flashing, = value("flashing color", "<I")
                    periods = [value(field, "<f")[0] for field in
                               ("flash period", "flash delay", "flash length")]
                    flashes, = value("number of flashes", "<h")
                    cutoff, = cache.value(interface.address, "WeaponHUDInterface", "age cutoff", "<h")
                    offset = value("anchor offset", "<2h")
                    scale = value("width scale", "<2f")
                    if flags != 1 or flash_flags or default or not 0 < cutoff <= 100 or flashes < 1:
                        raise ValueError(f"Unsupported source battery warning flags for {key}")
                    image, registration = cache.sprites(bitmap, sequence)[0]
                    image = image.resize((max(1, round(image.width * scale[0] * 384 / 640)),
                                          max(1, round(image.height * scale[1] * 224 / 480))),
                                         Image.Resampling.LANCZOS)
                    shades = [outlined(f"battery_warning_{key}_{shade}", image, shade, 55)
                              for shade in (1, 2, 3)]
                    period, delay, length = [round(seconds * 400) for seconds in periods]
                    if not period or not length or any(v < 0 or v > 65535 for v in (period, delay, length)):
                        raise ValueError(f"Invalid source battery warning timing for {key}")
                    dx, dy = round(offset[0] * 384 / 640), round(offset[1] * 224 / 480)
                    warning_c = (f"{{{dx},{dy},{period},{delay},{length},{flashes},{cutoff},"
                                 + "{" + ",".join(shades) + "}}")
                    warning = dict(state=6, state_name="flash_total_battery", bitmap=bitmap.name,
                                   sequence=sequence, flags=flags, flash_flags=flash_flags,
                                   default_color=f"{default:08x}", flashing_color=f"{flashing:08x}",
                                   source_offset=offset, vb_offset=[dx, dy], source_scale=scale,
                                   registration=registration, source_seconds=periods, flashes=flashes,
                                   remaining_battery_percent_cutoff=cutoff)
                if not bitmap or kind not in (0, 1):
                    continue
                for overlay in cache.block(crosshair + crosshair_fields["crosshair overlays"],
                                           "WeaponHUDInterfaceCrosshairOverlay", 64):
                    mode = "WeaponHUDInterfaceCrosshairOverlay"
                    seq, = cache.value(overlay, mode, "sequence index", "<h")
                    flags, = cache.value(overlay, mode, "flags", "<I")
                    if kind == 1:
                        if focus_reticle:
                            continue
                        editions = []
                        for edition, label_cache in enumerate((xbox_cache, pc_cache)):
                            label_bitm = label_cache.tag("bitm", bitmap.name)
                            sprites = []
                            for index, (image, _) in enumerate(label_cache.sprites(label_bitm, seq)[:2]):
                                image = image.resize((max(2, round(image.width * .60)),
                                                      max(2, round(image.height * .467))), Image.Resampling.LANCZOS)
                                sprites.append(outlined(f"scope_digit_{key}_{edition}_{index}", image, 3, 55))
                            if len(sprites) != 2:
                                raise ValueError(f"Missing source zoom label in {label_cache.name}: {bitmap.name}")
                            editions.append("{" + ",".join(sprites) + "}")
                        labels.append("{" + ",".join(editions) + "}")
                        focus_reticle = True
                        continue
                    if not (flags & 4) and aim_overlay is None:
                        default, = cache.value(overlay, mode, "default color", "<I")
                        target, = cache.value(overlay, mode, "flashing color", "<I")
                        aim_overlay = dict(bitmap=bitmap.name, sequence=seq, normal=f"{default:08x}", target=f"{target:08x}")
                    if key != "sniper_rifle" or not (flags & 4) or "scope_crosshairs2" not in bitmap.name:
                        continue
                    image = cache.image(bitmap, seq)
                    off_x, off_y = cache.value(overlay, mode, "anchor offset", "<2h")
                    image = image.resize((max(2, round(image.width * .60)), max(2, round(image.height * .467))),
                                         Image.Resampling.LANCZOS)
                    entry = outlined(f"scope_{seq}", image, 2, 44)
                    scope_entries.append(f"{{{round(off_x * .60) - image.width // 2},"
                                         f"{round(off_y * .467) - image.height // 2},{entry}}}")
            if aim_overlay is None:
                raise ValueError(f"No source aiming reticle for {key}")
            reticles.append("{" + ",".join(
                outlined(f"aim_{key}_{state}", tile(f"reticle_{key}{suffix}"), shade)
                for state, suffix, shade in (("idle", "", 2), ("target", "_hit", 3))) + "}")
            scopes.extend(scope_entries)
            if not focus_reticle:
                labels.append("{{{0},{0}},{{0},{0}}}")
            warnings.append(warning_c)
            receipt[key] = dict(interface=interface.name, weapon=weapon.name, low_battery_warning=warning, reticle=aim_overlay,
                                reticle_ranges=[near, far, intersects], autoaim_range=assist,
                                zoom=zoom, scope_overlays=len(scope_entries))
    code.append("static const visor_sprite visor_weapons[] = {" + ",".join(rows) + "};")
    code.append("static const visor_sprite visor_reticles[][2] = {" + ",".join(reticles) + "};")
    code.append("static const visor_scope visor_sniper_scope[] = {" + ",".join(scopes) + "};")
    code.append("static const visor_sprite visor_zoom_labels[][2][2] = {" + ",".join(labels) + "};")
    code.append("const halo_reticle_tuning halo_reticle_tunings[] = {" + ",".join(tuning) + "};")
    code.append("#define HALO_LOW_BATTERY_WARNINGS 1")
    code.append("static const struct { int16_t x,y; uint16_t period,delay,length,count,cutoff; "
                "visor_sprite shades[3]; } visor_low_battery[] = {" + ",".join(warnings) + "};")
    mounted_manifest = baked / "vehicles/hud/manifest.json"
    used.add(mounted_manifest)
    mounted = read_json(mounted_manifest)["vehicles"]
    mounted_receipt = {}
    for key in ("turret", "warthog", "ghost", "banshee", "scorpion", "rwarthog"):
        reticle = baked / f"vehicles/hud/{key}.png"
        used.add(reticle)
        with Image.open(reticle) as image:
            entry = outlined(f"aim_{key}", image, 3)
            code.append(f"static const visor_sprite visor_{key}_reticle = {entry};")
        mounted_receipt[key] = dict(mounted[key], image_sha256=sha(reticle))
    (output / "halo_visor.h").write_text("\n".join(code) + "\n", encoding="ascii")
    return dict(weapons=receipt, motion_tracker=tracker, mounted=mounted_receipt)


def pcm4(mono, input_rate, gain, minimum_peak=0, *, loop=False):
    rate = 5000
    taps = np.arange(-63, 64)
    kernel = np.sinc(4200 / input_rate * taps) * np.blackman(taps.size)
    kernel /= kernel.sum()
    filtered = (np.convolve(np.pad(mono, (63, 63), mode="wrap"), kernel, mode="valid")
                if loop else np.convolve(mono, kernel, mode="same"))
    count = int(mono.size * rate / input_rate) & ~1
    samples = np.interp(np.arange(count) * (input_rate / rate), np.arange(mono.size), filtered)
    peak = np.max(np.abs(samples), initial=0)
    if peak:
        gain = max(gain, minimum_peak / peak)
    levels = np.rint(np.clip(8 + samples * gain, 0, 15)).astype(np.uint8)
    return (levels[::2] | (levels[1::2] << 4)).tobytes()


def vehicle_engine_loops(baked, used, blob):
    """Append source-recorded primary loop phases, sharing identical Warthog audio."""
    folder = baked / "audio"
    bindings = folder / "bindings.json"
    manifest = folder / "manifest.json"
    used.update((bindings, manifest))
    vehicles = read_json(bindings)["vehicles"]
    events = read_json(manifest)["events"]
    rows, receipts, shared = [], {}, {}
    start = len(blob)
    for key in ("rwarthog", "turret", "warthog", "ghost", "banshee", "scorpion"):
        track = vehicles[key]["loops"][0]
        name = track["events"]["loop"]
        event = events[name]
        path = folder / (name + ".wav")
        if (key != "turret" and not track["scale"]["supported"]) or not event["native_loop"] or sha(path) != event["file_sha256"]:
            raise ValueError(f"Vehicle engine loop differs from its source receipt: {name}")
        used.add(path)
        effective_gain = max(track["gain"], 0.45) if key == "turret" else track["gain"]
        identity = (event["file_sha256"], effective_gain)
        if identity not in shared:
            with wave.open(str(path), "rb") as wav:
                samples = wav.getnframes()
                if (wav.getnchannels(), wav.getsampwidth(), event["loop_start_sample"],
                        event["loop_end_sample"]) != (1, 1, 0, samples):
                    raise ValueError(f"Unexpected source loop layout: {name}")
                data = np.frombuffer(wav.readframes(samples), dtype=np.uint8).astype(np.float64)
                pcm = pcm4((data - 128) / 128, wav.getframerate(), 8 * effective_gain, loop=True)
            if not pcm or 2 * len(pcm) >= (1 << 24) or all(word == 0x88 for word in pcm):
                raise ValueError(f"Invalid Virtual Boy engine loop: {name}")
            shared[identity] = (len(blob), 2 * len(pcm), hashlib.sha256(pcm).hexdigest())
            blob.extend(pcm)
        offset, count, cooked_hash = shared[identity]
        pitch = track["phase_modifiers"]["loop"]
        if key == "turret" and not track["scale"]["supported"]:
            base_p = max(128, round(256 * pitch["zero_pitch_modifier"]))
            bounds = (base_p, base_p)
        else:
            bounds = tuple(round(256 * pitch[field]) for field in ("zero_pitch_modifier", "one_pitch_modifier"))
        if not all(0 < step < count * 256 for step in bounds) or not 0 < effective_gain <= 1:
            raise ValueError(f"Invalid source engine playback parameters: {name}")
        rows.append((offset, count, *bounds))
        receipts[key] = dict(source_tag=track["tag"], source_cache=event["source_cache"],
                             source_sha256=event["source_sha256"], input_wav_sha256=event["file_sha256"],
                             pcm_sha256=cooked_hash, offset=offset, samples=count, pitch_q8=bounds,
                             authored_scale=track["scale"]["usage"], gain=effective_gain)
    return rows, dict(rate=5000, sample_bits=4, bytes=len(blob)-start, tracks=receipts)


def source_impact_audio(cache, turret_cache, tags_to_cues):
    """Resolve sound parts from the same projectile material responses used for impact art."""
    from bindings import effect_sounds

    # Rows follow HALO_IMPACT_* and the audio-only turret row. Columns follow
    # HALO_MAT_* plus the cyborg armor and energy shield material responses.
    ghost = r"vehicles\ghost\ghost bolt"
    banshee = r"vehicles\banshee\banshee bolt"
    projectiles = (
        r"weapons\pistol\bullet", r"weapons\assault rifle\bullet",
        r"weapons\sniper rifle\sniper bullet", r"weapons\shotgun\pellet",
        r"vehicles\warthog\bullet", r"vehicles\scorpion\bullet",
        r"weapons\plasma rifle\bolt", r"weapons\plasma pistol\bolt",
        ghost, r"weapons\needler\needle",
        r"vehicles\c gun turret\mp gun turret",
        banshee,
    )
    materials = ((0,), (1,), (2,), (5, 6, 7), (28,), (29,), (21,), (22,))
    table, receipts = [], {}
    for index, path in enumerate(projectiles):
        source = turret_cache if index >= len(projectiles) - 2 else cache
        projectile = source.tag("proj", path)
        fields = source.fields("Projectile")
        responses = source.block(projectile.address + fields["projectile material response"],
                                 "ProjectileMaterialResponse", 40)
        default = source.fields("ProjectileMaterialResponse")["default effect"]
        row, bindings = [], []
        for indices in materials:
            sounds, effects = set(), []
            for material in indices:
                effect = source.dependency(responses[material] + default)
                tags = tuple(sound.name for sound in effect_sounds(source, effect)) if effect else ()
                sounds.add(tags)
                effects.append(effect.name if effect else None)
            if len(sounds) != 1 or len(next(iter(sounds))) > 1:
                raise ValueError(f"Ambiguous source impact audio: {path}, materials {indices}")
            tag = next(iter(sounds))
            row.append(tags_to_cues[tag[0]] if tag else -1)
            bindings.append(dict(materials=indices, effects=effects, cue=row[-1]))
        # The packed collision data can identify a solid without classifying its material.
        receipts[path] = dict(cache=source.name, responses=bindings, unknown_material_cue=row[0])
        if path == banshee:
            if [row[0], *row] != table[projectiles.index(ghost)]:
                raise ValueError("Banshee and Ghost bolt impact audio no longer share a table row")
            receipts[path]["shares_table_row"] = ghost
        else:
            table.append([row[0], *row])
    return table, receipts


def source_charged_wall_audio(cache):
    """Read the charged trigger's effective contact parts in packed material order."""
    from bindings import effect_sounds

    weapon = cache.tag("weap", r"weapons\plasma pistol\plasma pistol")
    _, charged = cache.block(weapon.address + cache.fields("Weapon")["triggers"],
                             "WeaponTrigger", 2)
    projectile = cache.dependency(charged + cache.fields("WeaponTrigger")["projectile"], "proj")
    rows = cache.block(projectile.address + cache.fields("Projectile")["projectile material response"],
                       "ProjectileMaterialResponse", 40)
    layout = cache.fields("ProjectileMaterialResponse")
    families = {}
    for index, (family, name) in IMPACT_MATERIALS.items():
        row = rows[index]
        response, flags, skip = cache.value(row, "ProjectileMaterialResponse", "potential response", "<HHf")
        angles = cache.value(row, "ProjectileMaterialResponse", "potential between", "<2f")
        velocities = cache.value(row, "ProjectileMaterialResponse", "potential and", "<2f")
        # The original collision code takes the potential branch with these bounds.
        if not response or flags or skip or angles[1] or velocities[1]:
            raise ValueError(f"Charged contact selection changed in {cache.name}, material {index}")
        effect = cache.dependency(row + layout["potential effect"], "effe")
        sounds = [sound.name for sound in effect_sounds(cache, effect)] if effect else []
        binding = families.setdefault(family, dict(material=name, responses=[]))
        binding["responses"].append(dict(index=index, effect=effect.name if effect else None,
                                         response=response, sounds=sounds))
    return dict(projectile=projectile.name,
                materials=[families[index] for index in sorted(families)])


def audio(baked, output, used, source_cache, gba, tank_cache=None, *, spatial_caches=None, pc_maps=None):
    sys.path.insert(0, str(gba / "tools/bake/audio"))
    from bindings import effect_sounds
    import xbox_sound

    caches = {cache.name: cache for cache in (source_cache, tank_cache) if cache is not None}
    caches.update(spatial_caches or {})
    if pc_maps is not None:
        from pcmap import PCCache
        caches["pc:dangercanyon"] = PCCache("dangercanyon", folder=pc_maps)

    def named_cache(name):
        if name not in caches:
            caches[name] = xbox_sound.cache(name)
        return caches[name]

    source_cues = {
        "ctf_start": r"sound\dialog\multiplayer1\capture_the_flag",
        "flag_melee": r"sound\sfx\weapons\weapon_anims\flag_melee",
        "king_start": r"sound\dialog\multiplayer1\team_king_of_the_hill",
        "hill_move": r"sound\sfx\ui\hill_move",
        "plasma_pistol_charge_start": r"sound\sfx\weapons\plasma rifle\startcharge",
        "oddball_start": r"sound\dialog\multiplayer1\team_oddball",
        "play_ball": r"sound\dialog\multiplayer1\play_ball",
        "ball_ready": r"sound\sfx\weapons\weapon_anims\ball_ready",
        "ball_melee": r"sound\sfx\weapons\weapon_anims\ball_melee",
        "needler_pop": r"sound\sfx\weapons\needler\expl",
        "needler_supercombine": r"sound\sfx\impulse\impacts\needler_super_expl",
        "race_start": r"sound\dialog\multiplayer1\team_race",
        "race_checkpoint": r"sound\sfx\ui\countdown_timer",
        "red_team_has_the_flag": r"sound\dialog\multiplayer1\red_team_has_the_flag",
        "blue_team_has_the_flag": r"sound\dialog\multiplayer1\blue_team_has_the_flag",
        "red_team_flag_returned": r"sound\dialog\multiplayer1\red_team_flag_returned",
        "blue_team_flag_returned": r"sound\dialog\multiplayer1\blue_team_flag_returned",
        "red_team_score": r"sound\dialog\multiplayer1\red_team_score",
        "blue_team_score": r"sound\dialog\multiplayer1\blue_team_score",
        "hill_controlled": r"sound\dialog\multiplayer1\hill_controlled",
        "hill_contested": r"sound\dialog\multiplayer1\hill_contested",
        "team_slayer": r"sound\dialog\multiplayer1\team_slayer",
        "slayer": r"sound\dialog\multiplayer1\slayer",
        "game_over": r"sound\dialog\multiplayer1\game_over",
    }
    names = ["fire_pistol", "fire_assault_rifle", "reload_pistol", "menu_select", "weapon_melee_pistol",
             "menu_move", "menu_back", "menu_error"]

    def cue(name):
        if not name or not (baked / "audio" / (name + ".wav")).is_file():
            return -1
        if name not in names:
            names.append(name)
        return names.index(name)

    bindings = []
    for key, _ in WEAPONS:
        fire = {"plasma_pistol": "fire_plasma_rifle", "flamethrower": "flame_start"}.get(key, "fire_" + key)
        melee = "melee" if key == "assault_rifle" else "weapon_melee_" + key
        vent = {"plasma_pistol": "overheat_plasma_pistol", "plasma_rifle": "overheat",
                "fuel_rod": "overheat_fuel_rod"}.get(key)
        bindings.append([cue(fire), cue("reload_" + key), cue(melee), cue(vent)])
    special = ("fire_plasma_pistol_overcharge", "plasma_pistol_charge", "frag_throw",
               "plasma_stick", "explode_frag", "explode_plasma", "explode_rocket",
               "explode_fuel_rod", "empty", "vehicle_rwarthog_fire_0", "mp_teleporter_activate",
               "vehicle_turret_fire_0", "vehicle_warthog_fire_0", "shield_hit", "shield_down",
               "vehicle_ghost_fire_0", "vehicle_banshee_fire_0", "vehicle_banshee_fire_1",
               "shield_recharge", "shield_low", "pump_shotgun", "hit_flesh", "vehicle_scorpion_suspension",
               "death", "death_perm_1", "death_perm_2", "death_violent_perm_8", "death_violent_perm_6",
               "flame_start", "flame_loop", "pickup_ammo", "pickup_grenade", "pickup_health",
               "pickup_overshield", "pickup_shotgun", "pickup_fuel_rod", "pickup_weapon", "pickup_camo")
    header = []
    death_alias_map = {
        "death": "HALO_WAVE_DEATH_0",
        "death_perm_1": "HALO_WAVE_DEATH_1",
        "death_perm_2": "HALO_WAVE_DEATH_2",
        "death_violent_perm_8": "HALO_WAVE_DEATH_3",
        "death_violent_perm_6": "HALO_WAVE_DEATH_4",
    }
    for name in special:
        wave_id = cue(name)
        if wave_id < 0:
            raise FileNotFoundError(f"Missing source cue: {name}")
        header.append(f"#define HALO_WAVE_{name.upper()} {wave_id}")
        if name in death_alias_map:
            header.append(f"#define {death_alias_map[name]} {wave_id}")
    for name in source_cues:
        header.append(f"#define HALO_WAVE_{name.upper()} {len(names)}")
        names.append(name)
    tank_cues = {}
    if tank_cache is not None:
        for key, path in (("vehicle_scorpion_fire_0", r"vehicles\scorpion\scorpion cannon fire"),
                          ("vehicle_scorpion_fire_1", r"vehicles\scorpion\secondary fire bullet"),
                          ("tank_shell_impact", r"vehicles\scorpion\shell explosion")):
            sound, = effect_sounds(tank_cache, tank_cache.tag("effe", path))
            tank_cues[key] = sound.name
            header.append(f"#define HALO_WAVE_{key.upper()} {len(names)}")
            names.append(key)
    # The GBA audio bake resolves these globals multiplayer sound slots in the owned Xbox cache.
    for name in ("ann_double_kill", "ann_triple_kill", "ann_killtacular", "ann_killing_spree", "ann_running_riot"):
        wave_id = cue(name)
        if wave_id < 0:
            raise FileNotFoundError(f"Missing source cue: {name}")
        header.append(f"#define HALO_WAVE_{name.upper()} {wave_id}")
    world_wavs = ("impact_ground", "impact_metal", "impact_plasma", "impact_needle", "melee_hit", "frag_bounce")
    for name in world_wavs:
        wave_id = cue(name)
        if wave_id < 0:
            raise FileNotFoundError(f"Missing source cue: {name}")
        header.append(f"#define HALO_WAVE_{name.upper()} {wave_id}")
    impact_tags = {
        "impact_stone": r"sound\sfx\impulse\impacts\granhit",
        "impact_water": r"sound\sfx\impulse\impacts\ar_water",
        "impact_warthog_dirt": r"sound\sfx\impulse\impacts\med_dirthits",
    }
    names.extend(impact_tags)
    events_path = baked / "audio/manifest.json"
    used.add(events_path)
    events = read_json(events_path)["events"]
    impact_index = {events[name]["source_tag"]: names.index(name) for name in world_wavs[:4]}
    impact_index.update({tag: names.index(name) for name, tag in impact_tags.items()})
    impact_table, impact_receipt = source_impact_audio(named_cache("beavercreek"),
                                                        named_cache("deathisland"), impact_index)
    charged_cache_names = ("beavercreek", "deathisland")
    if pc_maps is not None:
        charged_cache_names += ("pc:dangercanyon",)
    charged = source_charged_wall_audio(named_cache(charged_cache_names[0]))
    if any(source_charged_wall_audio(named_cache(name)) != charged for name in charged_cache_names[1:]):
        raise ValueError("Xbox and PC charged bolt contact parts disagree")
    original_cue_count = len(names)
    charged_row = []
    for material in charged["materials"]:
        # One world voice carries the first authored direct sound part.
        first = {next(iter(row["sounds"]), None) for row in material["responses"]}
        if len(first) != 1:
            raise ValueError(f"Ambiguous charged impact audio: {material['material']}")
        tag, = first
        if tag is not None and tag not in impact_index:
            name = "charged_impact_" + material["material"]
            impact_tags[name] = tag
            impact_index[tag] = len(names)
            names.append(name)
        material["cue"] = impact_index[tag] if tag else -1
        charged_row.append(material["cue"])
    impact_table.append([charged_row[0], *charged_row, -1, -1])
    charged.update(caches=charged_cache_names, unknown_material_cue=charged_row[0])
    world_names = set(world_wavs) | impact_tags.keys()
    world_names.update(names[row[0]] for row in bindings if row[0] >= 0)
    world_names.update(name for name in names
                       if name.startswith("explode_") or name.startswith("vehicle_") and "_fire_" in name)
    world_names.update(("fire_plasma_pistol_overcharge", "flame_loop", "needler_pop", "needler_supercombine",
                        "plasma_stick", "tank_shell_impact", "hit_flesh", "pump_shotgun",
                        "vehicle_scorpion_suspension"))
    if len(names) > 128:
        raise ValueError("The Virtual Boy PCM completion table supports up to 128 cues")
    (output / "halo_sound_ids.h").write_text("\n".join(header) + "\n", encoding="ascii")
    rows = []
    blob = bytearray()
    seen_pcm = {}
    source_receipts = {}
    world_receipts, ranges = {}, []
    for index, name in enumerate(names):
        if index == original_cue_count:
            # Append newly bound impact recordings after the existing one-shots and loops.
            loops, engine_receipt = vehicle_engine_loops(baked, used, blob)
        if name in source_cues or name in tank_cues or name in impact_tags:
            if name in tank_cues:
                cache, path = tank_cache, tank_cues[name]
            elif name in impact_tags:
                cache, path = named_cache("beavercreek"), impact_tags[name]
            else:
                cache, path = source_cache, source_cues[name]
            tag = xbox_sound.SoundTag(cache, path)
            pcm = np.asarray(xbox_sound.fold_mono(tag.decode(0)), dtype=np.float64)
            clip = pcm4(pcm, tag.rate, 12, minimum_peak=5)
            raw_sha = hashlib.sha256(tag.raw(0)).hexdigest()
            source_receipts[name] = dict(tag=path, raw_sha256=raw_sha)
            spatial_source = dict(source_cache=cache.name, source_tag=path, source_sha256=raw_sha, permutation=0)
        else:
            path = baked / "audio" / (name + ".wav")
            used.add(path)
            with wave.open(str(path), "rb") as wav:
                if wav.getnchannels() != 1 or wav.getsampwidth() != 1:
                    raise ValueError(f"Unsupported reference WAV format: {path.name}")
                data = np.frombuffer(wav.readframes(wav.getnframes()), dtype=np.uint8).astype(np.float64)
                clip = pcm4((data - 128) / 128, wav.getframerate(), 12, minimum_peak=5)
            if name in world_names:
                event = events[name]
                if sha(path) != event["file_sha256"]:
                    raise ValueError(f"World audio WAV differs from its source receipt: {name}")
                spatial_source = {key: event[key] for key in
                                  ("source_cache", "source_tag", "source_sha256", "permutation", "file_sha256")}
        audible = np.flatnonzero(np.frombuffer(clip, dtype=np.uint8) != 0x88)
        if not audible.size:
            raise ValueError(f"Silent PCM cue: {name}")
        # Keep the full audible cue and 10 ms of silence at each end.
        clip = clip[max(0, audible[0] - 25):audible[-1] + 26]
        clip_sha = hashlib.sha256(clip).hexdigest()
        if clip_sha in seen_pcm:
            clip_offset, clip_samples = seen_pcm[clip_sha]
        else:
            clip_offset, clip_samples = len(blob), 2 * len(clip)
            seen_pcm[clip_sha] = (clip_offset, clip_samples)
            blob.extend(clip)
        rows.append((clip_offset, clip_samples))
        if name in world_names:
            authored_cache = named_cache(spatial_source["source_cache"])
            sound = authored_cache.tag("snd!", spatial_source["source_tag"])
            if "file_sha256" in spatial_source:
                samples = xbox_sound.SoundTag(authored_cache, sound.name).raw(spatial_source["permutation"])
                if hashlib.sha256(samples).hexdigest() != spatial_source["source_sha256"]:
                    raise ValueError(f"World audio source differs from its baked permutation: {name}")
            authored = authored_cache.value(sound.address, "Sound", "minimum distance", "<2f")
            # Zero fields use the GBA event mixer falloff: volume=64-dist_q8/128.
            bounds = tuple(round(distance * SCALE * 16) for distance in (authored if any(authored) else (0, 32)))
            if not 0 <= bounds[0] < bounds[1] <= 0xffff:
                raise ValueError(f"Invalid sound distance bounds for {name}: {authored}")
            ranges.append(bounds)
            world_receipts[name] = dict(**spatial_source, authored_distance=authored,
                                        distance_q4=bounds, pcm_sha256=clip_sha,
                                        offset=clip_offset, samples=clip_samples, cue=len(rows)-1)
        else:
            ranges.append((0, 0))
    if len(names) == original_cue_count:
        loops, engine_receipt = vehicle_engine_loops(baked, used, blob)
    banshee_cache = named_cache("deathisland")
    banshee_fuel = banshee_cache.tag("proj", r"vehicles\banshee\mp_banshee fuel rod")
    banshee_effect = banshee_cache.dependency(banshee_fuel.address + banshee_cache.fields("Projectile")["effect"])
    banshee_sound, = effect_sounds(banshee_cache, banshee_effect)
    shared = world_receipts["explode_fuel_rod"]
    recording = xbox_sound.SoundTag(banshee_cache, banshee_sound.name)
    bounds = banshee_cache.value(banshee_sound.address, "Sound", "minimum distance", "<2f")
    raw_sha = hashlib.sha256(recording.raw(shared["permutation"])).hexdigest()
    if raw_sha != shared["source_sha256"] or bounds != tuple(shared["authored_distance"]):
        raise ValueError("Banshee detonation no longer matches the shared native fuel rod recording")
    banshee_audio = dict(source_cache=banshee_cache.name, projectile=banshee_fuel.name, effect=banshee_effect.name,
                          source_tag=banshee_sound.name, authored_distance=bounds, source_sha256=raw_sha,
                          cue=shared["cue"], pcm_sha256=shared["pcm_sha256"])
    (output / "combat_audio.bin").write_bytes(blob)
    content = '#include <stdint.h>\nconst uint32_t halo_effect_pcm[][2] = {\n'
    content += ''.join(f"    {{{offset},{samples}}},\n" for offset, samples in rows)
    content += "};\nconst int8_t halo_weapon_waves[][4] = {\n"
    content += "".join("    {" + ",".join(map(str, row)) + "},\n" for row in bindings)
    content += "};\nconst uint16_t halo_world_ranges[][2] = {\n"
    content += "".join(f"    {{{near},{far}}},\n" for near, far in ranges)
    content += "};\nconst int8_t halo_impact_waves[][9] = {\n"
    content += "".join("    {" + ",".join(map(str, row)) + "},\n" for row in impact_table)
    content += "};\nconst uint32_t halo_engine_pcm[][4] = {\n"
    content += "".join("    {" + ",".join(map(str, row)) + "},\n" for row in loops)
    (output / "halo_waves.c").write_text(content + '};\n', encoding="ascii")
    return names, dict(rate=5000, sample_bits=4, bytes=len(blob),
                       samples={name: row[1] for name, row in zip(names, rows)},
                       match_cache_cues=source_receipts,
                       world_audio=dict(cues=world_receipts, projectile_responses=impact_receipt,
                                        charged_bolt_wall_impact=charged),
                       vehicle_engine_loops=engine_receipt,
                       banshee_detonation=banshee_audio,
                       sha256=hashlib.sha256(blob).hexdigest())


def menu_art(xbox_maps, pc_maps, gba, baked, output, used, playable_maps, pause_cache):
    # The GBA project has separate readers for the Xbox and retail PC UI caches.
    sys.path.insert(0, str(gba / "tools/bake"))
    import bake_map_cards as cards
    import bake_menu as source_menu
    from collections import Counter
    import halo
    import pc_bitmap
    import sources

    sources.XBOX_MAPS = xbox_maps
    xbox_ui = xbox_maps / "ui.map"
    inputs = {"xbox_ui": sha(xbox_ui)}
    pc_files = [pc_maps / name for name in ("ui.map", "bitmaps.map")]
    pc_present = all(path.is_file() for path in pc_files)
    if any(path.is_file() for path in pc_files) and not pc_present:
        raise ValueError("The PC maps folder must contain both ui.map and bitmaps.map")
    pc_plates = pc_bitmap.read_plates(pc_maps, cards.PC_TAG_NAME) if pc_present else None
    if pc_present:
        inputs.update(pc_ui=sha(pc_files[0]), pc_bitmaps=sha(pc_files[1]))
    else:
        print("PC UI sources missing. Six PC map cards will have names only.", flush=True)
    cache = halo.Cache("ui")
    code = ['#include "game.h"\n']
    images = {}

    def add_image(name, image):
        rgba = np.asarray(image.convert("RGB"), dtype=np.uint16)
        lum = (rgba[:, :, 0] * 54 + rgba[:, :, 1] * 183 + rgba[:, :, 2] * 19) >> 8
        # Column-major packed in the same order as the VIP framebuffer.
        pixels = (lum * 4 // 256).T.reshape(-1, 16).astype(np.uint32)
        words = np.bitwise_or.reduce(pixels << (2 * np.arange(16, dtype=np.uint32)), axis=1)
        images[name] = words.tolist()

    dark_path = baked / "menu/menu_bg.png"
    used.add(dark_path)
    with Image.open(dark_path) as image:
        menu_background = image.convert("RGBA").resize((384, 224), Image.Resampling.BILINEAR)
    add_image("menu_bg", menu_background)
    backgrounds = ["menu_bg"]
    animation = list(range(0, 16, 2))
    source_font = source_menu.SourceFont(cache)
    badge = source_font.render("GBA", scale=.5)
    for index in animation:
        path = baked / "menu" / f"main_anim_{index:02d}.png"
        used.add(path)
        with Image.open(path) as image:
            frame = image.convert("RGBA")
        title, _ = source_menu.title_wordmark(cache, frame)
        # Restore the scene behind the handheld badge added by the shared bake.
        bx, by = frame.width - badge.width - 6, frame.height - badge.height - 3
        badge_region = (bx - 3, by - 3, frame.width, frame.height)
        title.paste(frame.crop(badge_region), badge_region[:2])
        name = f"title_anim_{index:02d}"
        add_image(name, title.resize((384, 224), Image.Resampling.BILINEAR))
        backgrounds.append(name)

    def menu_bitmap(tag, index=0):
        image = cache.image(cache.tag("bitm", tag), index)
        alpha = image.getchannel("A")
        luminance = image.convert("L").point(lambda value: min(255, value * 2))
        return Image.merge("RGBA", (luminance, luminance, luminance, alpha)).crop(alpha.getbbox())

    def menu_panel(image, gain):
        alpha = image.getchannel("A")
        luminance = image.convert("L").point(lambda value: min(255, value * gain))
        panel = Image.new("L", image.size)
        panel.paste(luminance, mask=alpha)
        return panel

    main_list_tag = r"ui\shell\main_menu\main_menu_select_list"
    main_widgets = cache.tag("DeLa", main_list_tag)
    widget_fields = cache.fields("UIWidgetDefinition")
    child_fields = cache.fields("ChildWidgetReference")
    main_items = []
    for child in cache.block(main_widgets.address + widget_fields["child widgets"], "ChildWidgetReference", 32):
        item = cache.dependency(child + child_fields["widget tag"])
        if item is None or "main_menu_item" not in item.name:
            continue
        bitmap = cache.dependency(item.address + widget_fields["background bitmap"], "bitm")
        y, x = cache.value(child, "ChildWidgetReference", "vertical offset", "<2h")
        for index in range(2):
            art_name = f"main_item_{len(main_items)}_{index}"
            image = cache.image(bitmap, index).crop((0, 0, 256, 32))
            image = image.resize((154, 16), Image.Resampling.LANCZOS)
            add_image(art_name, menu_panel(image, 2))
        main_items.append(dict(tag=bitmap.name, widget=item.name, xbox_x=x, xbox_y=y,
                               x=round(x * 384 / 640), y=round(y * 224 / 480)))
    if len(main_items) != 4:
        raise ValueError(f"Expected four Xbox main menu items, got {len(main_items)}")

    pause_tags = tuple(r"ui\shell\bitmaps" + "\\" + "pausebox2_" + side
                       for side in ("left", "center", "right"))
    pause_parts = [pause_cache.image(pause_cache.tag("bitm", tag)) for tag in pause_tags]
    # The source pause widget repeats a center strip between two rounded caps.
    pause_panel = Image.new("RGBA", (248, 159))
    cap = pause_parts[0].width
    pause_panel.paste(pause_parts[0], (0, 0))
    pause_panel.paste(pause_parts[1].crop((0, 0, 4, 159)).resize((248 - 2 * cap, 159)), (cap, 0))
    pause_panel.paste(pause_parts[2], (248 - cap, 0))
    add_image("pause_panel", menu_panel(pause_panel.resize((248, 144), Image.Resampling.LANCZOS), 3))

    carnage_tag = r"ui\shell\bitmaps\postgame_carnage_report"
    carnage = cache.image(cache.tag("bitm", carnage_tag)).crop((0, 0, 640, 444))
    add_image("carnage_panel", menu_panel(carnage.resize((384, 224), Image.Resampling.LANCZOS), 3))

    credit = source_font.render("ChaoticSPARTAN1")
    credit = credit.crop(credit.getchannel("A").getbbox())
    credit.thumbnail((156, 28), Image.Resampling.LANCZOS)
    credit_plate = Image.new("RGBA", (160, 32))
    credit_plate.alpha_composite(credit, ((160 - credit.width) // 2, (32 - credit.height) // 2))
    add_image("credit_name", menu_panel(credit_plate, 1))

    keyboard = cache.tag("vcky", r"ui\english")
    keyboard_fields = cache.fields("VirtualKeyboard")
    key_rows = cache.block(keyboard.address + keyboard_fields["virtual keys"],
                           "VirtualKeyboardVirtualKey", 44)
    key_caps = {key: caps for key, _, _, caps in
                (cache.value(row, "VirtualKeyboardVirtualKey", "keyboard key", "<4h")
                 for row in key_rows)}
    keyboard_keys = bytes(key_caps[index] for index in range(36))
    if len(key_rows) != 44 or not keyboard_keys.isalnum():
        raise ValueError("Unexpected English profile keyboard character table")
    keyboard_back = cache.dependency(keyboard.address + keyboard_fields["background bitmap"], "bitm")
    plate = cache.image(keyboard_back).resize((240, 112), Image.Resampling.LANCZOS)
    add_image("keyboard_panel", menu_panel(plate, 1))

    hud = pause_cache.tag("hudg", r"ui\hud\default")
    hud_fields = pause_cache.fields("HUDGlobals")
    waypoints = pause_cache.dependency(hud.address + hud_fields["arrow bitmap"], "bitm")
    arrows = pause_cache.block(hud.address + hud_fields["waypoint arrows"], "HUDGlobalsWaypointArrow", 32)
    waypoint_types = ("target_red", "flag_red", "ball_red")
    waypoint_sequences = {}
    for index, name in enumerate(waypoint_types):
        arrow = next(row for row in arrows if pause_cache.string(row) == name)
        sequence = pause_cache.value(arrow, "HUDGlobalsWaypointArrow", "on screen sequence index", "<h")[0]
        waypoint_sequences[name] = sequence
        waypoint, _ = pause_cache.sprites(waypoints, sequence)[0]
        waypoint = waypoint.resize((16, 16), Image.Resampling.LANCZOS)
        add_image(f"waypoint_{index}", menu_panel(waypoint, 3))

    damage_tag = pause_cache.dependency(hud.address + hud_fields["hud damage indicator bitmap"], "bitm")
    damage_sequence = pause_cache.value(
        hud.address, "HUDGlobals", "hud damage sequence index", "<h")[0]
    damage, _ = pause_cache.sprites(damage_tag, damage_sequence)[0]
    damage = damage.resize((128, 16), Image.Resampling.LANCZOS)
    # The bitmap uses alpha as the original red arrow's coverage.
    alpha = damage.getchannel("A")
    damage = Image.new("RGBA", damage.size, "white")
    damage.putalpha(alpha.point(lambda value: min(255, value * 2)))
    damage_frames = (damage, damage.rotate(270, expand=True),
                     damage.rotate(180, expand=True), damage.rotate(90, expand=True))
    for index, frame in enumerate(damage_frames):
        add_image(f"damage_arrow_{index}", menu_panel(frame, 1))

    header_tags = (
        r"ui\shell\main_menu\multiplayer_type_select\header_multiplayer",
        r"ui\shell\main_menu\multiplayer_type_select\mp_map_select\header_select_map",
        r"ui\shell\main_menu\gametype_select\header_select_gametype",
        r"ui\shell\main_menu\multiplayer_type_select\connected\server_list\header_found_games",
        r"ui\shell\main_menu\settings_select\player_setup\player_profile_edit\header_edit_profile_settings",
    )
    headers = []
    for index, tag in enumerate(header_tags):
        image = menu_bitmap(tag)
        image.thumbnail((224, 28), Image.Resampling.LANCZOS)
        patch = Image.new("RGBA", (224, 32), "black")
        patch.alpha_composite(image, (0, (32 - image.height) // 2))
        name = f"menu_header_{index}"
        add_image(name, patch)
        headers.append(name)
    icons_tag = r"ui\shell\bitmaps\game_type_grafix"
    mode_icons = []
    icon_tags = dict(slayer=3, king=1, ctf=0, oddball=2, race=4)
    for name, index in icon_tags.items():
        image = menu_bitmap(icons_tag, index).resize((56, 48), Image.Resampling.LANCZOS)
        black = Image.new("RGBA", image.size, (0, 0, 0, 255))
        black.alpha_composite(image)
        art_name = f"game_type_{name}"
        add_image(art_name, black)
        mode_icons.append(art_name)
    rows, receipt = [], []
    packs = {key: pack for pack, keys in ARENA_PACKS.items() for key in keys}
    for i, (key, title) in enumerate(MAPS):
        xbox = key in cards.PLATES
        art_name = "0"
        if xbox or pc_plates is not None:
            image = None if xbox else pc_plates[cards.PC_PLATES[key]]
            card, _ = cards.bake_map_card(cache, cards.PLATES.index(key) if xbox else 0, image)
            art_name = f"map_card_{i}"
            add_image(art_name, card)
        arena = playable_maps.index(key) if key in playable_maps else -1
        pack = packs[key]
        label = ARENA_PACK_LABELS[pack].upper()
        rows.append(f'    {{"{title.upper()}", {art_name}, "PACK / {label}", {arena}, {0 if xbox else 1}}}')
        receipt.append(dict(map=key, title=title, platform="Xbox" if xbox else "PC",
                            pack=pack, preview=art_name != "0", playable=arena >= 0, arena=arena))
    # A shared dictionary keeps common framebuffer words to one byte across every plate.
    words = Counter(word for image in images.values() for word in image)
    dictionary = {word: index for index, (word, _) in enumerate(words.most_common(255))}
    code.append("const uint32_t halo_plate_words[] = {" + ",".join(map(str, dictionary)) + "};\n")
    for name, image in images.items():
        packed = bytearray()
        for word in image:
            index = dictionary.get(word, 255)
            packed.append(index)
            if index == 255:
                packed.extend(word.to_bytes(4, "little"))
        code.append(f"static const uint8_t {name}[] = {{{','.join(map(str, packed))}}};\n")
    code.append("const uint8_t *const halo_menu_backgrounds[] = {" + ",".join(backgrounds) + "};\n")
    code.append(f"const unsigned halo_menu_animation_frames = {len(animation)};\n")
    code.append("const uint8_t *const halo_menu_headers[] = {" + ",".join(headers) + "};\n")
    code.append("const uint8_t *const halo_rule_icons[] = {" + ",".join(mode_icons) + "};\n")
    code.append("const halo_main_item halo_main_items[] = {\n")
    for index, item in enumerate(main_items):
        code.append(f'    {{{item["x"]}, {item["y"]}, {{main_item_{index}_0, main_item_{index}_1}}}},\n')
    code.append("};\n")
    code.append("const uint8_t *const halo_pause_panel = pause_panel;\n")
    code.append("const uint8_t *const halo_carnage_panel = carnage_panel;\n")
    code.append("const uint8_t *const halo_credit_name = credit_name;\n")
    code.append("const uint8_t *const halo_keyboard_panel = keyboard_panel;\n")
    code.append('const char halo_keyboard_keys[] = "' + keyboard_keys.decode("ascii") + '";\n')
    code.append("const uint8_t *const halo_waypoints[] = {waypoint_0,waypoint_1,waypoint_2};\n")
    code.append("const uint8_t *const halo_damage_arrows[] = {damage_arrow_0,damage_arrow_1,damage_arrow_2,damage_arrow_3};\n")
    code.append("const halo_menu_map halo_menu_maps[] = {\n" + ",\n".join(rows) + "\n};\n")
    code.append(f"const unsigned halo_menu_map_count = {len(rows)};\n")
    (output / "halo_menu_art.c").write_text("".join(code), encoding="ascii")
    inputs["xbox_pause"] = sha(pause_cache.path)
    return dict(inputs=inputs, maps=receipt, flow_version=3, ffa_slayer=True,
                headers=list(header_tags), animation=animation,
                main_menu=dict(list_tag=main_list_tag, items=main_items),
                pause_dialog=list(pause_tags), postgame_carnage_report=carnage_tag,
                objective_waypoints=dict(tag=waypoints.name, sequences=waypoint_sequences),
                damage_indicator=dict(tag=damage_tag.name, sequence=damage_sequence),
                profile_keyboard=dict(tag=keyboard.name, background=keyboard_back.name, keys=len(key_rows)),
                game_type_icons=dict(tag=icons_tag, **icon_tags))


def menu_music(gba, output):
    """Cook the Xbox title cue for the VSU's 4-bit volume registers."""
    sys.path.insert(0, str(gba / "tools/bake/audio"))
    import xbox_sound as sound

    cache = sound.cache("ui")  # menu_art already bound the selected Xbox maps folder.
    rate = 5000
    tracks = []
    blob = bytearray()
    for name in ("in", "loops"):
        tag_name = "sound\\music\\title1\\" + name
        tag = sound.SoundTag(cache, tag_name)
        mono = np.asarray(sound.fold_mono(tag.decode(0)), dtype=np.float64)
        # Preserve the intro/loop level relationship with the same gain on both.
        clip = pcm4(mono, tag.rate, 10)
        blob.extend(clip)
        tracks.append(dict(tag=tag_name, permutation=0, samples=2 * len(clip), source_rate=tag.rate,
                           source_sha256=hashlib.sha256(tag.raw(0)).hexdigest()))
    (output / "menu_music.bin").write_bytes(blob)
    (output / "halo_music.h").write_text(
        f"#define HALO_MUSIC_LOOP {tracks[0]['samples']}u\n"
        f"#define HALO_MUSIC_END {sum(track['samples'] for track in tracks)}u\n",
        encoding="ascii")
    return dict(rate=rate, sample_bits=4, bytes=len(blob), tracks=tracks,
                sha256=hashlib.sha256(blob).hexdigest())


PORTAL_FIELD_TAG = r"scenery\teleporter_shield\teleporter"
PORTAL_FIELD_ASSETS = ("shield.json", "shield_static.png", "shield_plasma.png")


def portal_field_source(gba, baked, output, portal_cache):
    """Reuse a receipt-backed bake or derive just the source field for older caches."""
    root = baked.parent / "traversal"
    receipt_path = baked.parent.parent / "receipt.json"
    shared = {}
    if receipt_path.is_file():
        receipt = read_json(receipt_path)
        if Path(receipt.get("baked", "")).resolve() == baked.resolve():
            shared = receipt.get("shared_assets", {})
    assets = {name: shared.get("assets-local/traversal/" + name) for name in PORTAL_FIELD_ASSETS}
    if any(assets.values()):
        if any(digest is None or sha(root / name) != digest for name, digest in assets.items()):
            raise ValueError("Teleporter field mask differs from the selected GBA bake")
        return root, {}

    # The older receipt does not authenticate these files. Run the selected GBA
    # source recipe into this build's private output and bind its source hashes.
    import bake_teleporter as baker
    import sources

    recipe = Path(baker.__file__).resolve()
    if recipe != (gba / "tools/bake/bake_teleporter.py").resolve():
        raise ValueError("Teleporter field recipe did not resolve from the selected GBA checkout")
    # The shared scenery also appears in caches that omit its shader textures.
    key = "beavercreek"
    source = portal_cache.resolve()
    source_hashes = {"cache": sha(source), "recipe": sha(recipe)}
    root = output / "portal-source"
    previous_root, previous_lookup = baker.TRAV, sources.cache_path
    try:
        baker.TRAV = root
        sources.cache_path = lambda name: source if name == key else previous_lookup(name)
        if baker.main([key]) != 0:
            raise ValueError("Source teleporter field bake returned an error")
    finally:
        baker.TRAV, sources.cache_path = previous_root, previous_lookup
    if source_hashes != {"cache": sha(source), "recipe": sha(recipe)}:
        raise ValueError("Teleporter source or recipe changed during import")
    return root, dict(cache=str(source), cache_sha256=source_hashes["cache"],
                      recipe=str(recipe), recipe_sha256=source_hashes["recipe"])


def portal_fields(baked, output, playable_maps, *, gba, portal_cache):
    """Project existing source shield triangles and UV masks into angle cells."""
    offsets = [0]
    positions = []
    maps = {}
    for key in playable_maps:
        target = output if key == "beavercreek" else output / key
        scenery = read_json(target / "extracted/objects.json")["scenery"]["instances"]
        authored = [row for row in scenery if row["tag"] == PORTAL_FIELD_TAG and not row["not_placed"]]
        maps[key] = len(authored)
        for row in authored:
            x, y, z = point(row["position"])
            yaw, pitch, roll = row["rotation"]
            if abs(pitch) > 0.00001 or abs(roll) > 0.00001:
                raise ValueError(f"{key}: teleporter field requires tilted projection")
            positions.append((x, y, z, round(yaw * 512 / math.pi) & 1023))
        offsets.append(len(positions))
    if len(positions) > 65535:
        raise ValueError("Teleporter scene table exceeds index range")
    offset_text = ",".join(map(str, offsets))
    placement_header = [
        "typedef struct { fx x, y, z; uint16_t yaw; } halo_portal_field;",
        "static const uint16_t halo_portal_field_offsets[] = {" + offset_text + "};",
    ]
    header_path = output / "halo_portal_fields.h"
    if not positions:
        header_path.write_text("\n".join(placement_header + [
            "#define HALO_PORTAL_FIELD_WIDTH 0", "#define HALO_PORTAL_FIELD_HEIGHT 0",
            "static const halo_portal_field halo_portal_fields[1] = {{0}};",
            "static const vbe_sprite halo_portal_field_sprites[8][4] = {{{0}}};", "",
        ]), encoding="ascii")
        return dict(scenes=0, arenas=maps, assets={})

    root, derived = portal_field_source(gba, baked, output, portal_cache)
    source_path, static_path, plasma_path = (root / name for name in PORTAL_FIELD_ASSETS)
    inputs = (source_path, static_path, plasma_path)
    asset_hashes = {p.name: sha(p) for p in inputs}
    model = read_json(source_path)
    if model["source"]["scenery"] != PORTAL_FIELD_TAG:
        raise ValueError("Teleporter field source does not match authored scenery")

    triangles = np.asarray(model["triangles"], dtype=np.float64)
    if triangles.ndim != 3 or triangles.shape[1:] != (3, 5) or not np.isfinite(triangles).all():
        raise ValueError("Invalid source teleporter triangles")
    if triangles.size == 0:
        raise ValueError("Empty source teleporter model")
    bottom, top = triangles[:, :, 2].min(), triangles[:, :, 2].max()
    diameter = 2 * np.hypot(triangles[:, :, 0], triangles[:, :, 1]).max()
    if not 0 < top - bottom <= 3 or not 0 < diameter <= 3:
        raise ValueError("Teleporter model exceeds supported source bounds")
    with Image.open(static_path) as image:
        static = np.array(image.convert("L"), dtype=np.float64) / 255
    with Image.open(plasma_path) as image:
        plasma = np.array(image.convert("L"), dtype=np.float64) / 255
    if static.shape != (64, 64) or plasma.shape != static.shape:
        raise ValueError("Unexpected teleporter model mask dimensions")

    def sample(bitmap, u, v):
        return bitmap[(v * 64).astype(np.int32) % 64, (u * 64).astype(np.int32) % 64]

    width, height = 32, 48
    yy, xx = np.mgrid[0:height, 0:width]
    x = (xx + 0.5) * (diameter / width) - diameter / 2
    y = top - (yy + 0.5) * ((top - bottom) / height)
    order = np.array([0, 2, 1, 3])[xx[0] % 4]
    art, entries = [], []
    columns = ActorColumns("portal_field")
    periods = model["scroll_periods_s"]
    for facing in range(8):
        heading = facing * math.pi / 4
        right = np.array([math.sin(heading), -math.cos(heading)])
        for frame in range(4):
            intensity = np.zeros((height, width))
            time = 0.32 * frame
            for triangle in triangles:
                xy = np.column_stack((triangle[:, :2] @ right, triangle[:, 2]))
                a, b, c = xy
                area = (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])
                if abs(area) < 1e-8:
                    continue
                s = ((x - a[0]) * (c[1] - a[1]) - (y - a[1]) * (c[0] - a[0])) / area
                t = ((b[0] - a[0]) * (y - a[1]) - (b[1] - a[1]) * (x - a[0])) / area
                uv = triangle[0, 3:] + s[:, :, None] * (triangle[1, 3:] - triangle[0, 3:])
                uv += t[:, :, None] * (triangle[2, 3:] - triangle[0, 3:])
                u, v = uv[:, :, 0], uv[:, :, 1]
                authored_mask = sample(static, u, v)
                layers = [sample(plasma, u + time / pu, v + time / pv) for pu, pv in periods.values()]
                value = authored_mask * np.minimum(1.0, sum(layers))
                inside = (s >= 0) & (t >= 0) & (s + t <= 1)
                intensity = np.maximum(intensity, np.where(inside, value, 0.0))
            # Native shades preserve the source energy mask with transparent gaps.
            # Group adjacent rows to keep the source mask legible without
            # producing many separate open ranges in each projected column.
            bands = intensity.reshape(height // 3, 3, width).mean(axis=1)
            mask = bands > (0.15 + order * 0.12)
            entries.append(columns.add(np.repeat(mask, 3, axis=0).astype(np.uint8) * 3))
    sprite_bytes = columns.emit(art)

    header = [f"#define HALO_PORTAL_FIELD_WIDTH {fx(diameter * SCALE)}",
              f"#define HALO_PORTAL_FIELD_HEIGHT {fx((top - bottom) * SCALE)}",
              *placement_header, "static const halo_portal_field halo_portal_fields[] = {"]
    for x, y, z, yaw in positions:
        header.append(f"    {{{fx(x)},{fx(y + bottom * SCALE)},{fx(z)},{yaw}}},")
    header += ["};", *art, "static const vbe_sprite halo_portal_field_sprites[8][4] = {"]
    header.extend("    {" + ",".join(entries[i:i + 4]) + "}," for i in range(0, len(entries), 4))
    header.append("};")
    if asset_hashes != {p.name: sha(p) for p in inputs}:
        raise ValueError("Teleporter field assets changed during projection")
    header_path.write_text("\n".join(header) + "\n", encoding="ascii")
    return dict(source=model["source"], representation="eight source model views, four stippled phases",
                width_m=round(diameter * SCALE, 5), height_m=round((top - bottom) * SCALE, 5),
                packed_sprite_bytes=sprite_bytes,
                triangles=len(triangles), arenas=maps, scenes=len(positions),
                assets=asset_hashes, regenerated=derived)


def source_arena(key, cache, gba, baked, output, collections, *, xbox=False, pc_source=None,
                 map_cache=None, packed_collision=False, wall_textures=False, surface_textures=False):
    output.mkdir(parents=True, exist_ok=True)
    extracted = output / "extracted"
    before = sha(cache)
    subprocess.run([sys.executable, "-B", str(gba / "tools/extract/extract_map.py"),
                    key, "--cache", str(cache), "--out", str(extracted)],
                   cwd=ROOT, check=True)
    meta = read_json(extracted / "map.json")
    if meta["source"]["sha256"] != before or sha(cache) != before:
        raise ValueError(f"{key}: cache changed during import")
    baked_package = baked.parent / "maps" / key
    baked_source = read_json(baked_package / "map.json")["source"]["sha256"]
    matched_payloads = {}
    if baked_source != before:
        # The PC normalizer can produce different cache container bytes. The
        # GBA graph and world material ordering still require identical data.
        for name in ("render_mesh.bin", "collision.json", "materials.json", "items.json",
                     "spawns.json", "netgame.json", "objects.json"):
            digest = sha(extracted / name)
            if digest != sha(baked_package / name):
                raise ValueError(f"{key}: {name} differs from the selected GBA bake")
            matched_payloads[name] = digest
    gba_gen = baked.parent.parent / "build/gen"
    world = gba_gen / "maps" / key / "world_data.c"
    arena, geometry = compile_map(extracted, output, world, baked.parent.parent, key, collections,
                                  xbox=xbox, pc_source=pc_source, map_cache=map_cache,
                                  packed_collision=packed_collision, wall_textures=wall_textures,
                                  surface_textures=surface_textures)
    return arena, dict(map=key, title=dict(MAPS)[key], cache_sha256=before,
                       cache_build=meta["source"]["build"], geometry=geometry,
                       gba_source_cache_sha256=baked_source, gba_matching_payload_sha256=matched_payloads,
                       gba_navigation_sha256=sha(world), gba_navigation_stats_sha256=sha(world.with_name("world_stats.json")))


def generate(cache, xbox_maps, pc_maps, pc_v5_maps, gba, baked, output, playable_maps, *,
             shared_viewmodels=None, packed_collision=False, wall_textures=False, distant_ring=False,
             surface_textures=False):
    arenas, receipts = [], []
    collections = {}
    ring_entries, ring_data, shared_rings = [], bytearray(), {}
    ring_base = len(playable_maps) * 8
    sys.path.insert(0, str(gba / "tools/bake"))
    import halo
    import sources

    xbox_keys = {key for key, _ in MAPS[:XBOX_MAP_COUNT]}
    for key in playable_maps:
        source_dir = xbox_maps if key in xbox_keys else pc_v5_maps
        source = cache if key == "beavercreek" else source_dir / (key + ".map")
        target = output if key == "beavercreek" else output / key
        print(f"Importing arena {dict(MAPS)[key]}", flush=True)
        xbox = key in xbox_keys
        pc_source = retail_scenario(gba, pc_maps, key) if xbox and (pc_maps / f"{key}.map").is_file() else None
        lookup = sources.cache_path
        try:
            sources.cache_path = lambda name: source
            map_cache = halo.Cache(key)
        finally:
            sources.cache_path = lookup
        arena, receipt = source_arena(key, source, gba, baked, target, collections,
                                      xbox=xbox, pc_source=pc_source, map_cache=map_cache,
                                      packed_collision=packed_collision, wall_textures=wall_textures,
                                      surface_textures=surface_textures)
        if not arenas:
            source_cache = map_cache
        ring, info = halo_ring.bake(map_cache, target, source_textured=surface_textures)
        if distant_ring:
            distant, distant_info = halo_ring.bake(map_cache, target, edge_samples=8,
                                                   source_textured=surface_textures)
            if distant and len(distant) < len(ring):
                (output / "distant_ring.bin").write_bytes(distant)
                info["distant_lod"] = distant_info
            else:
                raise ValueError("Battle Creek distant ring must be smaller than the source ring")
        if ring and ring not in shared_rings:
            shared_rings[ring] = ring_base + len(ring_data)
            ring_data.extend(ring)
        ring_entries.extend((shared_rings.get(ring, 0), len(ring)))
        receipt["sky_ring"] = info
        arenas.append(arena)
        receipts.append(receipt)
    offset = 8 + len(arenas) * 4
    offsets = []
    for arena in arenas:
        offsets.append(offset)
        offset += len(arena)
    (output / "arenas.bin").write_bytes(
        struct.pack("<" + "I" * (2 + len(arenas)), 0x4B504E41, len(arenas), *offsets)
        + b"".join(arenas))
    (output / "rings.bin").write_bytes(struct.pack(f"<{len(ring_entries)}I", *ring_entries) + ring_data)
    print(f"Source sky rings: {sum(r['sky_ring'] is not None for r in receipts)}/{len(receipts)} arenas", flush=True)
    shared_maps = sum(key in xbox_keys for key in playable_maps)
    if shared_maps:
        pc_rules_maps = sum(r["geometry"]["pc_rules"] is not None for r in receipts)
        print(f"Retail PC rules for {pc_rules_maps}/{shared_maps} shared arenas", flush=True)
    portals = portal_fields(baked, output, playable_maps, gba=gba, portal_cache=cache)
    used, gun_used = set(), set()
    viewmodels = shared_viewmodels or output / "viewmodels"
    pc_weapon_cache = pc_v5_maps / "dangercanyon.map"
    source_hashes = {"xbox_beavercreek": sha(cache), "pc_dangercanyon": sha(pc_weapon_cache)}
    framing_file = viewmodels / "framing.json"
    if shared_viewmodels is not None and framing_file.is_file():
        framing = read_json(framing_file)
        if framing["source_cache_sha256"] != source_hashes:
            raise ValueError("First-person source caches changed during the cartridge set build")
    else:
        framing = halo_viewmodels.bake(viewmodels, baked, cache, pc_weapon_cache)
        framing["source_cache_sha256"] = source_hashes
        if shared_viewmodels is not None:
            framing_file.write_text(json.dumps(framing, indent=2) + "\n", encoding="utf-8")
    lookup = sources.cache_path
    try:
        sources.cache_path = lambda name: xbox_maps / (name + ".map")
        tank_cache = halo.Cache("bloodgulch")
    finally:
        sources.cache_path = lookup
    lookup = sources.cache_path
    try:
        sources.cache_path = lambda name: {"beavercreek": cache, "dangercanyon": pc_weapon_cache,
                                           "deathisland": pc_v5_maps / "deathisland.map"}[name]
        hud_xbox_cache = halo.Cache("beavercreek")
        hud_pc_cache = halo.Cache("dangercanyon")
        audio_pc_cache = halo.Cache("deathisland")
    finally:
        sources.cache_path = lookup
    frames, actor_frames, gun_packing, flag_cloth, effects_receipt = art(
        baked, viewmodels, output, used, gun_used, source_cache, framing, collections, tank_cache,
        hud_xbox_cache, hud_pc_cache)
    visor_receipt = visor_art(baked, output, used, hud_xbox_cache, hud_pc_cache)
    print(f"Third-person art: {len(WEAPONS)} weapon sheets, grenade throw and seated riders with eight facings", flush=True)
    used.add(baked / "weapons/tuning.json")
    used.update((baked / "sprites/flame_source.json", baked / "sprites/flame.png"))
    used.update(baked / "weapons" / name for name in ("reload.json", "reload_magazines.json"))
    used.add(baked / "vehicles/vehicles.json")
    audio_names, combat_audio = audio(baked, output, used, source_cache, gba, tank_cache, pc_maps=pc_maps,
                                     spatial_caches={c.name: c for c in (hud_xbox_cache, hud_pc_cache, audio_pc_cache)})
    lookup = sources.cache_path
    try:
        sources.cache_path = lambda name: cache
        pause_cache = halo.Cache("beavercreek")
    finally:
        sources.cache_path = lookup
    menu_receipt = menu_art(xbox_maps, pc_maps, gba, baked, output, used, playable_maps, pause_cache)
    print("Xbox menu: source item states, pause panel, Carnage Report and five game type icons", flush=True)
    music_receipt = menu_music(gba, output)
    print(f"Source audio: {len(audio_names)} effects plus the title intro and first loop", flush=True)
    previews = sum(entry["preview"] for entry in menu_receipt["maps"])
    print(f"Map browser: {previews}/{len(MAPS)} source previews; playable: "
          + ", ".join(receipt["title"] for receipt in receipts), flush=True)
    (output / "import.json").write_text(json.dumps(
        dict(**receipts[0], arenas=receipts, menu=menu_receipt, visor=visor_receipt, portal_fields=portals,
             audio_mode="VSU 4-bit PCM", audio=audio_names, combat_audio=combat_audio,
             vehicle_cameras=mounted_cameras(tank_cache, audio_pc_cache),
             vehicle_contact=vehicle_contact_damage(tank_cache, audio_pc_cache),
             menu_music=music_receipt, first_person_frames=frames,
             first_person_packing=gun_packing, third_person_frames=actor_frames,
             combat_effects=effects_receipt,
             flag_models=[r"weapons\flag\flag", r"weapons\flag\fp\fp"],
             oddball_models=[r"weapons\ball\ball", r"weapons\ball\fp\fp"],
             flag_cloth_decoded_sha256=flag_cloth,
             asset_sha256={p.relative_to(baked).as_posix(): sha(p) for p in sorted(used)},
             viewmodel_sha256={p.relative_to(viewmodels).as_posix(): sha(p) for p in sorted(gun_used)}),
        indent=2) + "\n", encoding="utf-8")
    return receipts
