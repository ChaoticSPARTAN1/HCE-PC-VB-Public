"""Traversal data per map, cooked by tools/pack_maps.py on top of a map's cook:
teleporters, ladders, jump/drop links for the nav graph, teleporter shield
glow fields, and a reachability report.

Sources (all owned data, read through the extracted package in assets-local/maps/<map>):
  - netgame flags type 6 "teleport from" / 7 "teleport to" (scenario_definitions.h
    _netgame_flag_teleporter_source/_target); entrances and exits pair by the flag's
    team index (usage id). The runtime takes the first exit in block order
    (game_engine.c game_engine_update_teleporter -> find_netgame_flag, max 1), so the
    table keeps block order.
  - collision BSP surface flag bit 2 "climbable" (collision_bsp_definitions.h): ladders.
  - scenery instances of scenery\\teleporter_shield\\teleporter: the shield field panel
    (tools/bake/bake_teleporter.py), drawn by the renderer's translucent glow pass.
Jump links come from a replica of the engine's movement (game.c move_actor) with the
CE values the runtime uses: jump 0.07 units/tick (cyborg_mp biped "jump velocity"),
gravity 0.0035651792 units/tick^2 (physics.c global_gravity), run 2.25 units/s
(globals player information "run forward").

Nothing here changes the cooked world: the extra nav nodes and edges are appended
to the cooked graph, and every table goes into build/gen/map_<map>.c.
"""
import hashlib
import json
import math
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
GEN = ROOT / 'build' / 'gen'
PACKAGES = ROOT / 'assets-local' / 'maps'
SHIELD = ROOT / 'assets-local' / 'traversal' / 'shield.json'
_SELF = Path(__file__).read_bytes()          # the cache key covers the code that ran (read once, at import)

# Engine movement (game.c; units per 30 Hz tick)
JUMP_V = 0.07                  # biped cyborg_mp "jump velocity" (per tick in the cache; bipeds.c biped_jump)
GRAVITY = 0.0035651792         # physics.c global_gravity = 9.78 / 3.048 / 30^2
RUN = 2.25 / 30                # globals player information "run forward" 2.25 units/s
RADIUS = 0.2                   # biped collision radius
HEIGHT = 0.7                   # standing collision height
CATCH = 0.25                   # game.c: a falling body lands on a floor up to 64/256 above its feet
RUNUP = 1.5                    # run-up before a jump (reaches full speed: ground accel 1/3 per tick)
MAX_DROP = 3.0                 # globals falling damage: harmful falling distance starts at 3.0 units
MAX_LINKS = 48                 # jump/drop links per map

# Edge kinds (runtime nav_kind[]): 0 walk, 1 teleport, 2 ladder, 3 + J jump (J = takeoff
# distance before the landing node, 1/16 units), 255 drop (walk off the edge).
K_WALK, K_TELE, K_LADDER, K_JUMP0, K_DROP = 0, 1, 2, 3, 255


def h2r(p, off):
    return (p[0] - off[0], p[2] - off[2], p[1] - off[1])


def q8(v):
    return int(round(v * 256))


def yaw16(facing):
    return int(round((math.pi / 2 - facing) / (2 * math.pi) * 65536)) & 0xFFFF


class World:
    def __init__(self, key, stats):
        import cook_battle_creek as cbc
        self.cbc = cbc
        cbc.SRC = GEN / 'maps' / key / 'src'
        cbc.COL_RANGE = 127.0 if stats.get('collision_vertices_out_of_range') else None
        self.tris = cbc.load_collision()
        self.grid = cbc.Grid(self.tris, 0.3)

    def floor(self, x, y, z):
        return self.cbc.floor_height(self.tris, self.grid, x, y, z)

    def wall(self, p, q):
        return self.cbc.seg_hits_wall(self.tris, self.grid, p, q)

    def walk(self, a, b):
        return self.cbc.walk_test(self.tris, self.grid, a, b)

    def headroom(self, p):
        return not self.wall((p[0], p[1] + 0.05, p[2]), (p[0], p[1] + HEIGHT, p[2]))

    def standable(self, p):
        """A body fits here: floor under the centre and around the radius at about this height."""
        for dx, dz in ((0, 0), (RADIUS * 0.7, 0), (-RADIUS * 0.7, 0), (0, RADIUS * 0.7), (0, -RADIUS * 0.7)):
            h = self.floor(p[0] + dx, p[1] + 0.2, p[2] + dz)
            if h is None or abs(h - p[1]) > 0.31:
                return False
        return self.headroom(p)

    def fly(self, t, d, vy0, max_ticks=75, speed=RUN):
        """Replica of move_actor for a body leaving t (feet) with horizontal velocity speed*d and
        vertical vy0, holding forward. Returns the landing point or None."""
        x, y, z = t
        vx, vz, vy = speed * d[0], speed * d[1], vy0
        for _ in range(max_ticks):
            vy -= GRAVITY
            nx, ny, nz = x + vx, y + vy, z + vz
            for lift in (0.3, 0.6):
                if self.wall((x, y + lift, z), (nx, ny + lift, nz)):
                    return None
            if vy > 0 and self.wall((nx, ny + 0.3, nz), (nx, ny + HEIGHT + 0.02, nz)):
                return None                     # head hits a ceiling (game.c pushes the body down; treat as failed)
            if vy <= 0:
                # game.c lands a falling body on a floor up to CATCH above its feet; the collision sphere
                # (radius 0.2) also catches a ledge just off the centre, so the rim is sampled too
                probe = max(y, ny) + CATCH
                fh = self.floor(nx, probe - 0.3, nz)      # floor_height allows up to y + STEP (0.3)
                if fh is not None and ny <= fh + 0.004 and fh <= probe:
                    return (nx, fh, nz)
                rim = None
                for ox, oz in ((0.14, 0), (-0.14, 0), (0, 0.14), (0, -0.14)):
                    fr = self.floor(nx + ox, probe - 0.3, nz + oz)
                    if fr is not None and ny <= fr + 0.004 and fr <= probe and (rim is None or fr > rim):
                        rim = fr
                if rim is not None:
                    # only the rim of the body is over a floor: the engine may catch it or slide off.
                    # Below the takeoff (a drop) count it as caught (conservative); level or above, fail.
                    return (nx, rim, nz) if rim < t[1] - 0.3 else None
            x, y, z = nx, ny, nz
            if y < t[1] - MAX_DROP - 0.5:
                return None
        return None


def graph_dist(nodes, adj, src):
    import heapq
    dist = {src: 0.0}
    pq = [(0.0, src)]
    while pq:
        d, u = heapq.heappop(pq)
        if d > dist.get(u, 1e18):
            continue
        for v, w in adj[u]:
            nd = d + w
            if nd < dist.get(v, 1e18):
                dist[v] = nd
                heapq.heappush(pq, (nd, v))
    return dist


def reach_from(adj, starts):
    seen = set(starts)
    stack = list(starts)
    while stack:
        u = stack.pop()
        for v, _ in adj[u]:
            if v not in seen:
                seen.add(v)
                stack.append(v)
    return seen


def cook(key, nav_nodes, nav_start, nav_list, spawns, pickups, stats, log=print, nav_edge=4.2):
    """nav_nodes: flat Q8 xyz; nav_start/nav_list: CSR. spawns/pickups: flat cooked words.
    Returns dict(nodes, start, list, kinds, tp, ladders, glow, report)."""
    pkg = PACKAGES / key
    off = stats.get('map_offset') or [0, 0, 0]
    flags = json.loads((pkg / 'netgame.json').read_text())['flags']
    objects = json.loads((pkg / 'objects.json').read_text())
    shield = json.loads(SHIELD.read_text()) if SHIELD.is_file() else None
    collision_src = GEN / 'maps' / key / 'src' / 'collision' / 'tables.json'
    hsrc = hashlib.sha1()
    for part in (collision_src.read_bytes(), json.dumps(flags).encode(), json.dumps([nav_nodes, nav_start, nav_list, pickups, spawns]).encode(),
                 _SELF):
        hsrc.update(part)
    if stats.get('collision_vertices_out_of_range'):
        # Source JSON is unchanged when the Q8 clipping recipe is corrected.
        # Traversal must nevertheless see the restored in-range source faces.
        hsrc.update((ROOT/'tools/collision_geometry.py').read_bytes())
    cache_key = hsrc.hexdigest()
    cache = GEN / 'maps' / key / 'traversal_cache.json'
    if cache.is_file():
        c = json.loads(cache.read_text())
        if c.get('key') == cache_key:
            return c['result']
    w = World(key, stats)

    nodes = [(nav_nodes[i * 3] / 256, nav_nodes[i * 3 + 1] / 256, nav_nodes[i * 3 + 2] / 256) for i in range(len(nav_nodes) // 3)]
    edges = [[] for _ in nodes]          # (v, kind)
    for u in range(len(nodes)):
        for k in range(nav_start[u], nav_start[u + 1]):
            edges[u].append((nav_list[k], K_WALK))
    n_base = len(nodes)

    def add_node(p, connect=True):
        """A node at p (feet), joined to the existing graph by walkable edges both ways."""
        for i, n in enumerate(nodes):
            if math.dist(n, p) < 0.3:
                return i
        nodes.append(tuple(p))
        edges.append([])
        i = len(nodes) - 1
        if connect:
            near = sorted(range(len(nodes) - 1), key=lambda j: math.dist(nodes[j], p))[:12]
            for j in near:
                q = nodes[j]
                if math.dist(q, p) > nav_edge or abs(q[1] - p[1]) > 1.5:
                    continue
                if w.walk(p, q):
                    edges[i].append((j, K_WALK))
                if w.walk(q, p):
                    edges[j].append((i, K_WALK))
        return i

    def snap(p):
        h = w.floor(p[0], p[1] + 0.3, p[2])
        return (p[0], h if h is not None else p[1], p[2])

    # ---------------------------------------------------------------- teleporters
    tp, tp_nodes = [], []
    for f in flags:
        if f['type'] not in (6, 7):
            continue
        p = h2r(f['position'], off)
        tp.append((q8(p[0]), q8(p[1]), q8(p[2]), yaw16(f['facing']), (1 if f['type'] == 6 else 2) | ((f['usage_id'] & 0xFF) << 8)))
        tp_nodes.append((f['type'], f['usage_id'], p))
    tele_links = []
    for typ, uid, p in tp_nodes:
        if typ != 6:
            continue
        exit_ = next((q for t2, u2, q in tp_nodes if t2 == 7 and u2 == uid), None)   # first in block order
        if exit_ is None:
            tele_links.append(dict(id=uid, entrance=p, exit=None, note='no exit flag with this id'))
            continue
        a, b = add_node(snap(p)), add_node(snap(exit_))
        edges[a].append((b, K_TELE))
        tele_links.append(dict(id=uid, entrance=[round(v, 2) for v in p], exit=[round(v, 2) for v in exit_], a=a, b=b))

    # ---------------------------------------------------------------- ladders
    climb = [t for t in w.tris if t['flags'] & 4]
    groups = []
    for t in climb:
        n = t['n']
        hn = math.hypot(n[0], n[2])
        if hn < 0.95:
            continue
        nn = (n[0] / hn, n[2] / hn)
        d = nn[0] * t['p'][0][0] + nn[1] * t['p'][0][2]
        lo = [min(p[k] for p in t['p']) for k in range(3)]
        hi = [max(p[k] for p in t['p']) for k in range(3)]
        for g in groups:
            if g['n'][0] * nn[0] + g['n'][1] * nn[1] > 0.98 and abs(g['d'] - d) < 0.05 and \
               all(lo[k] <= g['hi'][k] + 0.05 and hi[k] >= g['lo'][k] - 0.05 for k in range(3)):
                g['lo'] = [min(a, b) for a, b in zip(g['lo'], lo)]
                g['hi'] = [max(a, b) for a, b in zip(g['hi'], hi)]
                g['pts'] += list(t['p'])
                break
        else:
            groups.append(dict(n=nn, d=d, lo=lo, hi=hi, pts=list(t['p'])))
    ladders, ladder_rep = [], []
    for g in groups:
        nx, nz = g['n']
        tx, tz = -nz, nx
        ss = [p[0] * tx + p[2] * tz for p in g['pts']]
        s0, s1 = min(ss), max(ss)
        sm = (s0 + s1) / 2
        cx, cz = nx * g['d'] + tx * sm, nz * g['d'] + tz * sm
        y0, y1 = g['lo'][1], g['hi'][1]
        hw = (s1 - s0) / 2
        # bottom: the floor in front of the face
        bp = (cx + nx * (RADIUS + 0.3), y0 + 0.6, cz + nz * (RADIUS + 0.3))
        bh = w.floor(bp[0], bp[1], bp[2])
        bottom = (bp[0], bh, bp[2]) if bh is not None and bh > y0 - 0.6 else None
        # top landing: over the face onto its ledge, back onto a mezzanine, to either side, or any
        # other direction (a ladder through a floor hole); the floor may sit below the face's top
        # (a handrail) by up to 1 unit. Nearest spot in that order of preference.
        landing, how = None, None
        prefs = [('over', -nx, -nz), ('back', nx, nz), ('side', tx, tz), ('side', -tx, -tz)]
        prefs += [('any', math.cos(k * math.pi / 8), math.sin(k * math.pi / 8)) for k in range(16)]
        for dist in [0.15 + 0.1 * i for i in range(14)]:
            for name, dx, dz in prefs:
                base = hw if name == 'side' else 0.0
                p = (cx + dx * (base + dist + (RADIUS if name in ('back', 'side') else 0)), y1 + 0.3, cz + dz * (base + dist + (RADIUS if name in ('back', 'side') else 0)))
                h = w.floor(p[0], p[1], p[2])
                if h is not None and y1 - 1.0 <= h <= y1 + 0.35 and h > y0 + 1.0 and w.standable((p[0], h, p[2])):
                    landing, how = (p[0], h, p[2]), name
                    break
            if landing:
                break
        rep = dict(centre=[round(cx, 2), round(y0, 2), round(cz, 2)], top=round(y1, 2), width=round(2 * hw, 2),
                   normal=[round(nx, 3), round(nz, 3)], bottom=bottom and [round(v, 2) for v in bottom],
                   landing=landing and [round(v, 2) for v in landing], exit=how)
        if landing is None or bottom is None or y1 - y0 < 0.5:
            rep['skipped'] = 'no landing' if landing is None else 'no bottom floor' if bottom is None else 'too short'
            ladder_rep.append(rep)
            continue
        # exit nudge (SNES ladder_link): a further radius + 0.1 onto the floor when that spot stands too
        ex, ez = landing[0] - cx, landing[2] - cz
        el = math.hypot(ex, ez) or 1.0
        ex, ez = ex / el, ez / el
        if how == 'over':
            ex, ez = -nx, -nz
        far = (landing[0] + ex * (RADIUS + 0.1), landing[1], landing[2] + ez * (RADIUS + 0.1))
        fh = w.floor(far[0], far[1] + 0.3, far[2])
        if fh is not None and abs(fh - landing[1]) < 0.1 and w.standable((far[0], fh, far[2])):
            landing = (far[0], fh, far[2])
        top = (max(y1, landing[1]) + 0.02) if how == 'over' else landing[1] + 0.1
        ladders.append([q8(cx), q8(cz), int(round(nx * 16384)), int(round(nz * 16384)), q8(hw), q8(y0), q8(top),
                        q8(landing[0]), q8(landing[1]), q8(landing[2]), int(round(ex * 16384)), int(round(ez * 16384))])
        a, b = add_node(bottom), add_node(landing)
        edges[a].append((b, K_LADDER))
        rep.update(a=a, b=b, climb_top=round(top, 2))
        ladder_rep.append(rep)

    # ---------------------------------------------------------------- reachability, then jump / drop links
    spawn_pts = [(spawns[i] / 256, spawns[i + 1] / 256, spawns[i + 2] / 256) for i in range(0, len(spawns), 4)]
    pick_pts = [(pickups[i] / 256, pickups[i + 1] / 256, pickups[i + 2] / 256, pickups[i + 3] & 0xFF) for i in range(0, len(pickups), 4)]

    def nearest(p):          # game.c nearest_node metric: |dx| + |dz| + 3|dy|
        return min(range(len(nodes)), key=lambda i: abs(nodes[i][0] - p[0]) + abs(nodes[i][2] - p[2]) + 3 * abs(nodes[i][1] - p[1]))

    def adjacency():
        adj = [[] for _ in nodes]
        for u, es in enumerate(edges):
            for v, k in es:
                adj[u].append((v, math.dist(nodes[u], nodes[v]) if k != K_TELE else 0.5))
        return adj

    for p in pick_pts:                 # every placement gets its own node (the cook drops isolated ones)
        if math.dist(nodes[nearest(p[:3])], p[:3]) > 0.5:
            add_node(snap(p[:3]))
    starts = sorted({nearest(p) for p in spawn_pts})

    def reach_all():
        """Nodes reachable from the spawns (any of them). Reachability from every spawn was tried and left
        Damnation, Longest, Chiron and Boarding Action with near-empty sets (one-way splits), so the union stays."""
        return reach_from(adjacency(), starts)
    links = []
    dirs = [(math.cos(k * math.pi / 8), math.sin(k * math.pi / 8)) for k in range(16)]
    radii = [0.6 + 0.2 * k for k in range(16)]            # 0.6 .. 3.6 units before the target
    item_nodes = {nearest(p[:3]) for p in pick_pts}

    def runup_speed(L):
        v, s = 0.0, 0.0
        while s < L:
            v += (RUN - v) / 3                # game.c ground acceleration: a third of the gap per tick
            s += v
        return v

    def layers(x, z, lo, hi):
        out, probe = [], hi + 0.3
        while probe > lo:
            h = w.floor(x, probe, z)
            if h is None or h < lo:
                break
            out.append(h)
            probe = h - 0.31
        return out

    def link_to(tn, reach):
        """Shortest jump (else drop) from the reached graph onto node tn: (kind, takeoff, dir, landing, runup) or None.
        A landing on the node itself wins; else the landing nearest the node on its floor."""
        t = nodes[tn]
        fallback = None
        for r in radii:
            for d in dirs:
                tx, tz = t[0] - d[0] * r, t[2] - d[1] * r
                for h in layers(tx, tz, t[1] - JUMP_V * JUMP_V / (2 * GRAVITY) - 0.2, t[1] + MAX_DROP):
                    T = (tx, h, tz)
                    for kind, vy0 in ((K_JUMP0, JUMP_V), (K_DROP, 0.0)):
                        if kind == K_DROP and h < t[1] + 0.5:
                            continue
                        land = w.fly(T, d, vy0)
                        if land is None or abs(land[1] - t[1]) > 0.35 or not w.headroom(land):
                            continue
                        hd = math.hypot(land[0] - t[0], land[2] - t[2])
                        if hd > 0.45 and (hd > 2.5 or abs(land[1] - t[1]) > 0.2 or not w.walk(land, t)):
                            continue                     # lands on the target's own floor, a short walk away
                        U = (tx - d[0] * RUNUP, h, tz - d[1] * RUNUP) if kind == K_JUMP0 else T
                        if kind == K_JUMP0:
                            uh = w.floor(U[0], h + 0.3, U[2])
                            if uh is None or abs(uh - h) > 0.1 or not w.walk((U[0], uh, U[2]), T):
                                continue
                            U = (U[0], uh, U[2])
                        # the start must join the reached graph by a walk
                        near = sorted(reach, key=lambda j: math.dist(nodes[j], U))[:6]
                        if not any(math.dist(nodes[j], U) <= nav_edge and w.walk(nodes[j], U) for j in near):
                            continue
                        if hd <= 0.45:
                            return kind, T, d, land, U
                        if fallback is None or hd < fallback[0]:
                            fallback = (hd, (kind, T, d, land, U))
        return fallback[1] if fallback else None

    def walk_path(tn, reach, limit=30000):
        """Fine-grid (0.25) walk from node tn to the nearest reached node; nav nodes along it. Covers the
        narrow walkways and stairs the 2.5-unit floor sampling of the cook misses."""
        G = 0.25
        t = nodes[tn]
        rpts = [nodes[j] for j in reach]
        start = (round(t[0] / G), round(t[2] / G), t[1])
        prev = {(start[0], start[1], round(t[1] * 4)): None}
        queue = [(start[0], start[1], t[1])]
        qi = 0
        hit = None
        while qi < len(queue) and qi < limit:
            ix, iz, y = queue[qi]
            qi += 1
            p = (ix * G, y, iz * G)
            near = [j for j in reach if abs(nodes[j][0] - p[0]) < 0.6 and abs(nodes[j][2] - p[2]) < 0.6 and abs(nodes[j][1] - p[1]) < 0.4]
            if near:
                hit = ((ix, iz, round(y * 4)), near[0])
                break
            for dx, dz in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                q = ((ix + dx) * G, y, (iz + dz) * G)
                h = w.floor(q[0], y + 0.3, q[2])
                if h is None or abs(h - y) > 0.3:
                    continue
                k = (ix + dx, iz + dz, round(h * 4))
                if k in prev or w.wall((p[0], y + 0.35, p[2]), (q[0], h + 0.35, q[2])) or not w.headroom((q[0], h, q[2])):
                    continue
                prev[k] = (ix, iz, round(y * 4), y)
                queue.append((ix + dx, iz + dz, h))
        if hit is None:
            return None
        path = []
        k, jn = hit
        cur = k
        ys = {}
        # rebuild positions (y kept in the queue tuples)
        pos = {(q[0], q[1], round(q[2] * 4)): (q[0] * G, q[2], q[1] * G) for q in queue}
        while cur is not None:
            path.append(pos[cur])
            pv = prev[cur]
            cur = None if pv is None else (pv[0], pv[1], pv[2])
        path.reverse()                         # from tn to the reached node
        out = [tn]
        i = 0
        while i < len(path) - 1:
            j = len(path) - 1
            while j > i + 1 and (math.dist(path[i], path[j]) > nav_edge * 0.8 or not w.walk(path[i], path[j]) or not w.walk(path[j], path[i])):
                j -= 1
            n2 = add_node(path[j], connect=False)
            a2 = out[-1]
            if n2 != a2:
                edges[a2].append((n2, K_WALK)); edges[n2].append((a2, K_WALK))
                out.append(n2)
            i = j
        if out[-1] != jn:
            edges[out[-1]].append((jn, K_WALK)); edges[jn].append((out[-1], K_WALK))
        return out

    for rnd in range(3):
        reach = reach_all()
        todo = [n for n in sorted({nearest(p[:3]) for p in pick_pts} | set(range(n_base, len(nodes)))) if n not in reach]
        added = 0
        for tn in todo:
            if tn in reach_all():
                continue
            if walk_path(tn, reach_all()):
                added += 1
        log('%s: walk round %d: %d targets, %d joined' % (key, rnd, len(todo), added))
        if not added:
            break

    for rnd in range(4):
        reach = reach_all()
        unreached = [n for n in range(len(nodes)) if n not in reach]
        if not unreached or len(links) >= MAX_LINKS:
            break
        # items first, then traversal-feature nodes, then the nearest other nodes
        def prio(n):
            dmin = min(math.hypot(nodes[n][0] - nodes[j][0], nodes[n][2] - nodes[j][2]) for j in reach) if reach else 99
            return (0 if n in item_nodes else 1 if n >= n_base else 2, dmin)
        order = sorted(unreached, key=prio)[:40]
        added = 0
        for tn in order:
            if len(links) >= MAX_LINKS:
                break
            if tn in reach_all():
                continue
            found = link_to(tn, reach_all())
            if not found:
                continue
            kind, T, d, land, U = found
            b = tn
            if math.hypot(land[0] - nodes[tn][0], land[2] - nodes[tn][2]) > 0.45:
                b = add_node(land, connect=False)           # the landing spot, then a walk to the target
                edges[b].append((tn, K_WALK)); edges[tn].append((b, K_WALK))
            a = add_node(U)
            if kind == K_JUMP0:
                jd = math.hypot(nodes[b][0] - T[0], nodes[b][2] - T[2])
                k = min(254, K_JUMP0 + int(round(jd * 16)))
            else:
                k = K_DROP
            edges[a].append((b, k))
            added += 1
            links.append(dict(kind='jump' if kind == K_JUMP0 else 'drop', takeoff=[round(v, 2) for v in T], runup=[round(v, 2) for v in U],
                              landing=[round(v, 2) for v in land], dir=[round(d[0], 3), round(d[1], 3)], a=a, b=b, edge_kind=k))
        log('%s: traversal round %d: %d unreached nodes, %d links added (%d total)' % (key, rnd, len(unreached), added, len(links)))
        if not added:
            break

    # ---------------------------------------------------------------- multi-hop jumps (rock steps, crates)
    def chain_search(tn, reach, RR=7.0):
        t = nodes[tn]
        G = 0.25 if RR <= 7.0 else 0.35
        n = int(RR / G)
        samp = {}                              # (ix, iz, layer) -> (x, h, z)
        cols = {}
        for ix in range(-n, n + 1):
            for iz in range(-n, n + 1):
                if ix * ix + iz * iz > n * n:
                    continue
                x, z = t[0] + ix * G, t[2] + iz * G
                hs = [h for h in layers(x, z, t[1] - 7.0, t[1] + 0.6) if w.headroom((x, h, z))]
                cols[(ix, iz)] = hs
                for li, h in enumerate(hs):
                    samp[(ix, iz, li)] = (x, h, z)
        parent = {k: k for k in samp}
        def find(k):
            while parent[k] != k:
                parent[k] = parent[parent[k]]
                k = parent[k]
            return k
        for (ix, iz, li), p in samp.items():
            for jx, jz in ((ix + 1, iz), (ix, iz + 1)):
                for lj, h2 in enumerate(cols.get((jx, jz), [])):
                    if abs(h2 - p[1]) <= 0.3 and not w.wall((p[0], p[1] + 0.35, p[2]), (t[0] + jx * G, h2 + 0.35, t[2] + jz * G)):
                        parent[find((ix, iz, li))] = find((jx, jz, lj))
        def lookup(p, tol=0.31):
            ix, iz = int(round((p[0] - t[0]) / G)), int(round((p[2] - t[2]) / G))
            for li, h in enumerate(cols.get((ix, iz), [])):
                if abs(h - p[1]) <= tol:
                    return find((ix, iz, li))
            return None
        goal = lookup(t, 0.35)
        if goal is None:
            return None
        rnodes = [j for j in reach if math.hypot(nodes[j][0] - t[0], nodes[j][2] - t[2]) < RR]
        seeds = {}
        for j in rnodes:
            k = lookup(nodes[j])
            if k is not None and k not in seeds:
                seeds[k] = j
        if not seeds:
            return None
        if goal in seeds:
            return []
        # hops between patches
        hops = {}
        for (ix, iz, li), p in samp.items():
            if (ix + iz) % 2:
                continue                       # every other sample
            k1 = find((ix, iz, li))
            for d in dirs:
                q = (p[0] + d[0] * G * 1.5, p[1], p[2] + d[1] * G * 1.5)
                if lookup(q) == k1:
                    continue                   # not at the patch's border this way
                L = 0.0
                for cand in (1.5, 1.0, 0.5, 0.25):
                    u = (p[0] - d[0] * cand, p[1], p[2] - d[1] * cand)
                    if lookup(u) == k1 and w.walk(u, p):
                        L = cand
                        break
                sp = runup_speed(L)
                for vy0 in (JUMP_V, 0.0):
                    land = w.fly(p, d, vy0, speed=sp)
                    if land is None:
                        continue
                    k2 = lookup(land)
                    if k2 is None or k2 == k1:
                        continue
                    hops.setdefault(k1, []).append((k2, p, d, land, L, vy0))
                    break
        # breadth-first over patches from the seeds
        prev = {k: None for k in seeds}
        queue = list(seeds)
        while queue:
            k = queue.pop(0)
            if k == goal:
                break
            for hop in hops.get(k, []):
                if hop[0] not in prev:
                    prev[hop[0]] = (k, hop)
                    queue.append(hop[0])
        if goal not in prev:
            return None
        chain, k = [], goal
        while prev[k] is not None:
            k0, hop = prev[k]
            chain.append(hop)
            k = k0
        chain.reverse()
        return dict(seed_node=seeds[k], hops=chain)

    for rnd in range(3):
        reach = reach_all()
        todo = [n for n in sorted({nearest(p[:3]) for p in pick_pts} | set(range(n_base, len(nodes)))) if n not in reach]
        added = 0
        for tn in todo:
            if tn in reach_all():
                continue
            res = chain_search(tn, reach_all())
            if res is None:
                res = chain_search(tn, reach_all(), 12.0)
            if not res:
                continue
            prev_node = res['seed_node']
            for (k2, p, d, land, L, vy0) in res['hops']:
                u = (p[0] - d[0] * L, p[1], p[2] - d[1] * L)
                a = add_node(u)
                if not any(v == a for v, _ in edges[prev_node]) and prev_node != a:
                    edges[prev_node].append((a, K_WALK))
                b = add_node(land)
                k = min(254, K_JUMP0 + int(round(math.hypot(land[0] - p[0], land[2] - p[2]) * 16))) if vy0 > 0 else K_DROP
                edges[a].append((b, k))
                links.append(dict(kind='jump' if vy0 > 0 else 'drop', chain=True, takeoff=[round(v, 2) for v in p], runup=[round(v, 2) for v in u],
                                  run_up=L, landing=[round(v, 2) for v in land], dir=[round(d[0], 3), round(d[1], 3)], a=a, b=b, edge_kind=k))
                prev_node = b
            if prev_node != tn and not any(v == tn for v, _ in edges[prev_node]):
                edges[prev_node].append((tn, K_WALK))
            added += 1
        log('%s: chain round %d: %d targets, %d chains' % (key, rnd, len(todo), added))
        if not added:
            break

    # ---------------------------------------------------------------- escapes: every reached node must lead back
    def back_set():
        radj = [[] for _ in nodes]
        for u, es in enumerate(edges):
            for v, _ in es:
                radj[v].append((u, 0))
        return reach_from(radj, starts)

    def link_from(sn, back):
        s = nodes[sn]
        for r in [0.2 * k for k in range(1, 21)]:
            for d in dirs:
                T = (s[0] + d[0] * r, s[1], s[2] + d[1] * r)
                h = w.floor(T[0], s[1] + 0.3, T[2])
                if h is None or abs(h - s[1]) > 0.3:
                    continue
                T = (T[0], h, T[2])
                if not w.walk(s, T):
                    continue
                for kind, vy0 in ((K_DROP, 0.0), (K_JUMP0, JUMP_V)):
                    land = w.fly(T, d, vy0, speed=runup_speed(r))      # walked r units from the node
                    if land is None or not w.headroom(land):
                        continue
                    ln = nearest(land)
                    if ln not in back or math.dist(nodes[ln], land) > nav_edge or not w.walk(land, nodes[ln]):
                        continue
                    return kind, T, d, land, ln
        return None

    failed = set()
    for rnd in range(40):
        reach, back = reach_all(), back_set()
        trapped = [n for n in sorted(reach) if n not in back and n not in failed]
        if not trapped or len(links) >= MAX_LINKS + 32:
            break
        added = 0
        for sn in trapped:
            if sn in back_set():
                continue
            found = link_from(sn, back_set())
            if not found:
                failed.add(sn)
                continue
            kind, T, d, land, ln = found
            a = sn                                 # run from the node itself: the takeoff lies on the line to the landing
            b = add_node(land)
            if kind == K_JUMP0:
                k = min(254, K_JUMP0 + int(round(math.hypot(land[0] - T[0], land[2] - T[2]) * 16)))
            else:
                k = K_DROP
            edges[a].append((b, k))
            added += 1
            links.append(dict(kind='drop' if kind == K_DROP else 'jump', escape=True, takeoff=[round(v, 2) for v in T], runup=[round(v, 2) for v in nodes[sn]],
                              landing=[round(v, 2) for v in land], dir=[round(d[0], 3), round(d[1], 3)], a=a, b=b, edge_kind=k))
            break                                  # recompute the sets after each escape
        log('%s: escape round %d: %d trapped nodes, %d links added' % (key, rnd, len(trapped), added))
        if not added:
            break
    back = back_set()

    # ---------------------------------------------------------------- report
    adj = adjacency()
    reach = reach_all()
    import heapq
    prev = {}
    dist = {s: 0.0 for s in starts}
    pq = [(0.0, s) for s in starts]
    while pq:
        d0, u = heapq.heappop(pq)
        if d0 > dist.get(u, 1e18):
            continue
        for v, k in edges[u]:
            nd = d0 + (math.dist(nodes[u], nodes[v]) if k != K_TELE else 0.5)
            if nd < dist.get(v, 1e18):
                dist[v] = nd
                prev[v] = (u, k)
                heapq.heappush(pq, (nd, v))

    def via(n):
        ks = []
        while n in prev:
            u, k = prev[n]
            ks.append('teleport' if k == K_TELE else 'ladder' if k == K_LADDER else 'jump' if K_JUMP0 <= k < K_DROP else 'drop' if k == K_DROP else 'walk')
            n = u
        return sorted(set(ks) - {'walk'})

    import cook_art
    kinds = cook_art.PICKUP_KINDS
    items = []
    floor_ref = sorted(p[1] for p in spawn_pts)[len(spawn_pts) // 2] if spawn_pts else 0
    for i, p in enumerate(pick_pts):
        n = nearest(p[:3])
        ok = n in reach
        r = dict(index=i, kind=kinds[p[3]] if p[3] < len(kinds) else p[3], pos=[round(v, 2) for v in p[:3]], node=n,
                 node_dist=round(math.dist(nodes[n], p[:3]), 2), reachable=ok, via=via(n) if ok else None,
                 elevated=p[1] > floor_ref + 1.0)
        if not ok:
            r['reason'] = 'no walk/jump/drop/ladder/teleport route from a spawn to its nav node in the cooked graph'
        items.append(r)
    feats = []
    for tl in tele_links:
        if tl.get('a') is None:
            feats.append(dict(feature='teleporter %d' % tl['id'], reachable=False, reason=tl['note']))
            continue
        feats.append(dict(feature='teleporter %d entrance' % tl['id'], node=tl['a'], reachable=tl['a'] in reach, via=via(tl['a']) if tl['a'] in reach else None))
        feats.append(dict(feature='teleporter %d exit' % tl['id'], node=tl['b'], reachable=tl['b'] in reach, via=via(tl['b']) if tl['b'] in reach else None))
    for j, lr in enumerate(ladder_rep):
        if lr.get('skipped') and any(not o.get('skipped') and abs(o['centre'][0] - lr['centre'][0]) < 0.3 and abs(o['centre'][2] - lr['centre'][2]) < 0.3
                                     and o['normal'][0] * lr['normal'][0] + o['normal'][1] * lr['normal'][1] < -0.9 for o in ladder_rep):
            lr['skipped'] = 'back face of a linked ladder'
            continue
        if lr.get('skipped'):
            feats.append(dict(feature='ladder %d' % j, reachable=False, reason='not linked: ' + lr['skipped']))
            continue
        feats.append(dict(feature='ladder %d bottom' % j, node=lr['a'], reachable=lr['a'] in reach))
        feats.append(dict(feature='ladder %d top' % j, node=lr['b'], reachable=lr['b'] in reach))
    for j, lk in enumerate(links):
        feats.append(dict(feature='%s link %d landing' % (lk['kind'], j), node=lk['b'], reachable=lk['b'] in reach, returns=lk['b'] in back))
    trapped = sorted(n for n in reach if n not in back)

    # ---------------------------------------------------------------- glow fields (teleporter shields)
    glow = []
    if shield:
        import importlib
        sys.path.insert(0, str(ROOT / 'tools' / 'bake'))
        raster = importlib.import_module('raster')
        for inst in objects['scenery']['instances']:
            if 'teleporter_shield' not in inst['tag'] or inst.get('not_placed'):
                continue
            fwd, left, up = raster.basis_from_angles(*inst['rotation'])
            pos = inst['position']
            for tri in shield['triangles']:
                row = []
                for v in tri:
                    wpt = [pos[k] + v[0] * fwd[k] + v[1] * left[k] + v[2] * up[k] for k in range(3)]
                    e = h2r(wpt, off)
                    row += [q8(e[0]), q8(e[1]), q8(e[2])]
                for v in tri:
                    row += [int(round(v[3] * 1024)), int(round(v[4] * 1024))]
                glow.append(row)

        # BSP faces with the same shader (Blood Gulch and the other maps whose shield is level geometry;
        # the world bake drops them as a flat glow, materials.json no_draw)
        sys.path.insert(0, str(ROOT / 'tools' / 'extract'))
        import extract_map
        mats = json.loads((pkg / 'materials.json').read_text())['materials']
        shield_mats = {m['index'] for m in mats if (m.get('shader') or '').endswith('teleporter_shield')}
        if shield_mats:
            mv, mt, _ = extract_map.read_mesh(pkg / 'render_mesh.bin')
            for tri in mt:
                if tri[3] not in shield_mats:
                    continue
                row = []
                for i in tri[:3]:
                    e = h2r(mv[i][:3], off)
                    row += [q8(e[0]), q8(e[1]), q8(e[2])]
                for i in tri[:3]:
                    row += [int(round(mv[i][6] * 1024)) & 0xFFFF, int(round(mv[i][7] * 1024)) & 0xFFFF]
                glow.append([v - 65536 if v > 32767 else v for v in row])

    # ---------------------------------------------------------------- CSR out
    start, lst, kinds_out = [], [], []
    for u in range(len(nodes)):
        start.append(len(lst))
        for v, k in edges[u]:
            lst.append(v)
            kinds_out.append(k)
    start.append(len(lst))
    result = dict(nodes=[q8(c) for n in nodes for c in n], start=start, list=lst, kinds=kinds_out, tp=[v for t in tp for v in t],
                  ladders=[v for l in ladders for v in l], glow=[v for g in glow for v in g],
                  report=dict(map=key, base_nodes=n_base, nodes=len(nodes), edges=len(lst), spawn_nodes=starts,
                              teleporters=tele_links, ladders=ladder_rep, links=links, items=items, features=feats,
                              items_reachable=sum(1 for r in items if r['reachable']), items_total=len(items),
                              glow_tris=len(glow), trapped_nodes=[[round(c, 2) for c in nodes[n]] for n in trapped]))
    cache.write_text(json.dumps(dict(key=cache_key, result=result)))
    return result


if __name__ == '__main__':
    import pack_maps
    for key in sys.argv[1:]:
        c = pack_maps.read_cook(key)
        n = pack_maps.numbers
        r = cook(key, n(c, 'nav_nodes'), n(c, 'nav_start'), n(c, 'nav_list'), n(c, 'world_spawns'), n(c, 'world_pickups'), c['stats'])
        rep = r['report']
        print(json.dumps({k: rep[k] for k in ('base_nodes', 'nodes', 'edges', 'items_reachable', 'items_total', 'glow_tris')}))
        for it in rep['items']:
            if not it['reachable'] or it['via']:
                print('  item', it)
        for f in rep['features']:
            if not f['reachable']:
                print('  feature', f)
        print('  ladders', rep['ladders'])
        print('  links', len(rep['links']))
