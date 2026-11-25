"""Derive Chiron walk links against the built game's collision and movement."""

from collections import Counter
from pathlib import Path
import hashlib
import os
import shutil
import struct
import subprocess

ARENA = struct.Struct("<I24s33I")
PORTAL = struct.Struct("<6iHH")
RADIUS = 15 * 65536


def digest(blob):
    return hashlib.sha256(blob).hexdigest()


def distance_sq(left, right):
    return sum((a - b) ** 2 for a, b in zip(left, right, strict=True))


def reachable(rows, start, mask):
    seen = {start}
    pending = [start]
    while pending:
        for edge in rows[pending.pop()]:
            node = edge & mask
            if node not in seen:
                seen.add(node)
                pending.append(node)
    return seen


def candidates(points, rows, portals, shift):
    mask = (1 << shift) - 1
    approaches = {}
    arrivals = {}
    for start, row in enumerate(rows):
        for word in row:
            node, kind = word & mask, word >> shift
            if 1 <= kind <= len(portals):
                approaches.setdefault(start, []).append(kind)
                arrivals.setdefault(node, []).append(kind)

    result = []
    for i, start in enumerate(points):
        reached = reachable(rows, i, mask)
        for j, end in enumerate(points):
            if j in reached or distance_sq(start, end) > RADIUS ** 2:
                continue
            pair = (i, j)
            options = [(0, 0)]
            options.extend((0, portal) for portal in approaches.get(j, ())
                           if distance_sq(end, portals[portal - 1][:3]) < (65536 // 4) ** 2)
            options.extend((portal, 0) for portal in arrivals.get(i, ())
                           if distance_sq(start, portals[portal - 1][3:6]) < (65536 // 4) ** 2)
            result.extend((*pair, *choice) for choice in options)
    return result


def find_host_gcc():
    configured = os.environ.get("HCE_VB_HOST_GCC")
    if configured and Path(configured).is_file():
        return str(Path(configured).resolve())
    found = shutil.which("gcc")
    if found:
        return found
    for root_dir in (os.environ.get("MSYS2_ROOT"), os.environ.get("MINGW_PREFIX")):
        if not root_dir:
            continue
        for sub in ("bin/gcc.exe", "mingw64/bin/gcc.exe", "ucrt64/bin/gcc.exe"):
            cand = Path(root_dir) / sub
            if cand.is_file():
                return str(cand)
    drive = Path(os.environ.get("SystemDrive", "C:") + "/")
    for sub in ("msys64/mingw64/bin/gcc.exe", "msys64/ucrt64/bin/gcc.exe"):
        cand = drive / sub
        if cand.is_file():
            return str(cand)
    return None


def verify(root, generated, payload, probes, packed):
    cc = find_host_gcc()
    if not cc:
        raise FileNotFoundError("Host GCC is required for Chiron navigation qualification (set HCE_VB_HOST_GCC or add gcc to PATH)")
    tool = root / "tools" / "halo_nav_probe.c"
    game = root / "game"
    engine = root / "engine"
    output = generated / "chiron-nav-probe"
    output.mkdir(exist_ok=True)
    exe = output / "walk-probe.exe"
    data = output / "collision-input.bin"
    data.write_bytes(payload)
    env = dict(os.environ, PATH=str(Path(cc).parent) + os.pathsep + os.environ["PATH"])
    command = [cc, "-std=c99", "-O2", "-flto", "-DHALO_IMPORT", f"-DHALO_PACKED_COLLISION={int(packed)}",
               *(f"-I{path}" for path in (game, engine / "include", engine / "src", generated)),
               str(tool), *(str(game / name) for name in ("world.c", "fixmath.c", "vehicle.c")),
               str(engine / "src/vbe.c"), "-o", str(exe)]
    compile_result = subprocess.run(command, env=env, cwd=root, capture_output=True, text=True, timeout=90)
    if compile_result.returncode:
        raise ValueError("Failed to compile Chiron route verifier:\n" + compile_result.stderr)
    source = "".join(f"{i} {j} {arrival} {approach}\n" for i, j, arrival, approach in probes)
    run = subprocess.run([str(exe), str(data)], env=env, check=True, capture_output=True, text=True,
                         input=source, timeout=90)
    if digest(data.read_bytes()) != digest(payload):
        raise ValueError("Chiron route verification data changed")
    try:
        rows = [tuple(map(int, line.split())) for line in run.stdout.splitlines()]
    except ValueError as error:
        raise ValueError("Chiron route verifier returned a malformed result") from error
    if len(rows) != len(probes):
        raise ValueError("Chiron route verifier returned an incomplete result set")
    passes = {}
    for attempt, row in zip(probes, rows, strict=True):
        if len(row) != 5 or row[:4] != attempt or not 0 <= row[4] <= 180:
            raise ValueError("Chiron route verifier returned an unexpected result")
        if row[4]:
            passes.setdefault(row[:2], row[2:])
    return passes


def repair(root, generated, arena_index, arena_receipt):
    """Replace only the Chiron CSR section and update its import receipt."""
    arena_path = generated / "arenas.bin"
    pack = arena_path.read_bytes()
    magic, count = struct.unpack_from("<2I", pack)
    if magic != 0x4B504E41 or not 0 <= arena_index < count:
        raise ValueError("Invalid Chiron arena pack")
    entries = struct.unpack_from(f"<{count}I", pack, 8)
    start = entries[arena_index]
    end = entries[arena_index + 1] if arena_index + 1 < count else len(pack)
    arena = pack[start:end]
    magic, title, *head = ARENA.unpack_from(arena)
    if magic != 0x414E5249 or title.rstrip(b"\0") != b"CHIRON TL-34" or head[29] != 0:
        raise ValueError("Expected the canonical Chiron arena")
    n = head[4]
    shift = arena_receipt["geometry"]["traversal"]["index_bits"]
    portals = list(PORTAL.iter_unpack(arena[head[21]:head[21] + head[20] * PORTAL.size]))
    if not 0 < n < 2048 or shift != 11 or not 0 < len(portals) <= 30:
        raise ValueError("Chiron navigation index or portal count changed")
    coords_end = head[13] + n * 12
    coords = arena[head[13]:coords_end]
    ndi_tail = arena[coords_end:head[14]]
    if ndi_tail and not (ndi_tail.startswith(b"NDI1") and len(ndi_tail) == ((4 + 2 * n + 3) & ~3)):
        raise ValueError("Chiron navigation search index layout changed")
    points = list(struct.iter_unpack("<3i", coords))
    offset = struct.unpack_from(f"<{n + 1}H", arena, head[14])
    words = struct.unpack_from(f"<{offset[-1]}H", arena, head[14] + 2 * len(offset))
    size = 2 * (len(offset) + len(words))
    if len(points) != n or offset[0] or tuple(sorted(offset)) != offset or (
        (size + 3) & ~3
    ) != head[15] - head[14]:
        raise ValueError("Chiron navigation table changed")
    rows = [list(words[i:j]) for i, j in zip(offset, offset[1:])]
    if any((e & 2047) >= n or len(portals) < e >> shift < 31 or e == 65535 for e in words):
        raise ValueError("Chiron graph contains an invalid target")
    probes = candidates(points, rows, portals, shift)
    solid = arena[head[11]:head[12]]
    packed = bool(struct.unpack_from("<I", solid)[0] >> 31)
    ladders = arena[head[24]:head[24] + head[23] * 56]
    inputs = struct.pack("<5I", 0x424E5648, len(solid), n, len(portals), head[23])
    inputs += solid + coords + b"".join(PORTAL.pack(*row) for row in portals) + ladders
    added = verify(root, generated, inputs, probes, packed)
    before = Counter(len(reachable(rows, i, 2047)) for i in range(n))
    for i, j in added:
        rows[i].append(j)
    after = Counter(len(reachable(rows, i, 2047)) for i in range(n))
    offsets = [0]
    for row in rows:
        offsets.append(offsets[-1] + len(row))
    if offsets[-1] > 65535 or max(map(len, rows)) > 255:
        raise ValueError("Derived Chiron graph exceeds cartridge navigation limits")
    graph = struct.pack(f"<{len(offsets) + offsets[-1]}H", *offsets, *(e for row in rows for e in row))
    graph += bytes(-len(graph) % 4)
    delta = len(graph) - (head[15] - head[14])
    for key in (15, 16, 17, 18, 19, 21, 22, 24, 26, 28, 30, 32):
        if head[key] >= head[15] and key != 15:
            head[key] += delta
    old_spawns = head[15]
    head[15] += delta
    new_arena = ARENA.pack(magic, title, *head) + arena[ARENA.size:head[14]] + graph + arena[old_spawns:]
    adjusted = tuple(entry if i <= arena_index else entry + delta for i, entry in enumerate(entries))
    new_pack = struct.pack(f"<{count + 2}I", 0x4B504E41, count, *adjusted)
    new_pack += pack[8 + count * 4:start] + new_arena + pack[end:]
    pending = arena_path.with_suffix(".bridge")
    pending.write_bytes(new_pack)
    pending.replace(arena_path)
    traversal = arena_receipt["geometry"]["traversal"]
    traversal.update(edges=offsets[-1], max_degree=max(map(len, rows)))
    traversal["source_collision_walks"] = dict(attempts=len(probes), added=len(added), original_reach=dict(before),
        new_reach=dict(after), input_sha256=digest(inputs), graph_sha256=digest(graph),
        collision_sha256=digest(solid),
        source_cache_sha256=arena_receipt["cache_sha256"], source_traversal_sha256=traversal["sha256"],
        walks=[{"from": i, "to": j, "arrival": arrival, "approach": approach, "ticks": ticks}
               for (i, j), (arrival, approach, ticks) in added.items()])
    return traversal["source_collision_walks"]
