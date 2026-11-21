#!/usr/bin/env python3
"""Author the arenas and pack them for the ROM. All layouts are original."""
import json
import os
import struct
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import bspc
from arena_lib import CELL
from arena_designs import ARENAS

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
OUT = os.path.join(ROOT, "build", "gen")


def fx(v):
    return int(round(v * 65536.0))


def align(data, n=4):
    return data + b"\0" * (-len(data) % n)


def pack_arena(arena, index):
    faces = arena.faces()
    path = os.path.join(OUT, "arena_%02d.bsp" % index)
    verts, polys, indices, nodes = bspc.compile_faces(faces, path)
    with open(path, "rb") as f:
        bsp = f.read()

    solids = b""
    for s in arena.solids:
        solids += struct.pack("<6iI", fx(s.lo[0]), fx(s.lo[1]), fx(s.lo[2]),
                              fx(s.hi[0]), fx(s.hi[1]), fx(s.hi[2]), s.kind)

    w, d = arena.size
    gw, gh = int(w / CELL) + 2, int(d / CELL) + 2
    cells = [[] for _ in range(gw * gh)]
    for i, s in enumerate(arena.solids):
        pad = 0.5
        c0 = max(0, int((s.lo[0] - pad) / CELL))
        c1 = min(gw - 1, int((s.hi[0] + pad) / CELL))
        r0 = max(0, int((s.lo[2] - pad) / CELL))
        r1 = min(gh - 1, int((s.hi[2] + pad) / CELL))
        for r in range(r0, r1 + 1):
            for c in range(c0, c1 + 1):
                cells[r * gw + c].append(i)
    offsets, flat = [], []
    for cell in cells:
        offsets.append(len(flat))
        flat.extend(cell)
    offsets.append(len(flat))
    grid = struct.pack("<%dH" % len(offsets), *offsets) + struct.pack("<%dH" % len(flat), *flat)

    nav_nodes, adj, hops = arena.build_nav()
    problems = arena.check(nav_nodes, adj)
    nav = b"".join(struct.pack("<3i", fx(n[0]), fx(n[1]), fx(n[2])) for n in nav_nodes)
    table = b"".join(bytes(row) for row in hops)

    spawns = b"".join(struct.pack("<3iHBB", fx(s[0]), fx(s[1]), fx(s[2]), int(s[3]) & 1023, s[4], 0)
                      for s in arena.spawns)
    items = b"".join(struct.pack("<3iI", fx(i[1]), fx(i[2]), fx(i[3]), i[0]) for i in arena.items)
    vehicles = b"".join(struct.pack("<3iHBB", fx(v[1]), fx(v[2]), fx(v[3]), int(v[4]) & 1023, v[0], v[5])
                        for v in arena.vehicles)
    beacons = b"".join(struct.pack("<3iI", fx(b[1]), fx(b[2]), fx(b[3]), b[0]) for b in arena.beacons)
    zones = b"".join(struct.pack("<3i", fx(z[0]), fx(z[1]), fx(z[2])) for z in arena.zones)

    sections = [bsp, solids, grid, nav, table, spawns, items, vehicles, beacons, zones]
    counts = [len(bsp), len(arena.solids), gw, gh, len(nav_nodes), len(arena.spawns),
              len(arena.items), len(arena.vehicles), len(arena.beacons), len(arena.zones)]
    header_size = 4 * (len(counts) + len(sections)) + 4 + 24
    body, offsets_out = b"", []
    for section in sections:
        section = align(section)
        offsets_out.append(header_size + len(body))
        body += section
    title = arena.title.encode()[:23].ljust(24, b"\0")
    header = struct.pack("<I", 0x414E5249) + title
    header += struct.pack("<%dI" % len(counts), *counts)
    header += struct.pack("<%dI" % len(offsets_out), *offsets_out)
    assert len(header) == header_size
    report = {"name": arena.name, "title": arena.title, "solids": len(arena.solids),
              "faces": len(faces), "polys": polys, "verts": verts, "nodes": nodes,
              "nav": len(nav_nodes), "spawns": len(arena.spawns), "items": len(arena.items),
              "vehicles": len(arena.vehicles), "bytes": len(header) + len(body),
              "problems": problems}
    return header + body, report


def main():
    os.makedirs(OUT, exist_ok=True)
    only = [int(a) for a in sys.argv[1:]]
    blobs, reports = [], []
    for i, make in enumerate(ARENAS):
        if only and i not in only:
            continue
        blob, report = pack_arena(make(), i)
        blobs.append(blob)
        reports.append(report)
        print("%2d %-14s solids %3d faces %4d polys %4d verts %4d nodes %4d nav %3d %6d bytes %s" % (
            i, report["title"], report["solids"], report["faces"], report["polys"], report["verts"],
            report["nodes"], report["nav"], report["bytes"],
            "PROBLEMS: " + "; ".join(report["problems"]) if report["problems"] else "ok"))
    table = struct.pack("<II", 0x4B504E41, len(blobs))
    at = 8 + 4 * len(blobs)
    for blob in blobs:
        table += struct.pack("<I", at)
        at += len(blob)
    with open(os.path.join(OUT, "arenas.bin"), "wb") as f:
        f.write(table + b"".join(blobs))
    with open(os.path.join(OUT, "arenas.json"), "w") as f:
        json.dump(reports, f, indent=1)
    print("pack bytes", at)
    return 1 if any(r["problems"] for r in reports) else 0


if __name__ == "__main__":
    sys.exit(main())
