"""Cook Battle Creek for the GBA Quick Battle slice.

Reads the SNES lane's private Battle Creek intermediates read-only and writes
fixed-point tables to build/gen/world_data.c (ignored; retail-derived).
Set HCE_GBA_SNES_INTERMEDIATES to the source directory for standalone use.

Basis: x right, y up, z forward (the SNES intermediate basis). Positions are
Q8 (256 = one Halo unit), normals Q12.
"""
import json
import math
import os
import struct
import sys
from pathlib import Path

from PIL import Image

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[1]
SNES = Path(os.environ.get('HCE_GBA_SNES_INTERMEDIATES') or ROOT / 'assets-local/inputs/snes')
SRC = SNES / 'beavercreek'
PICKUPS = SNES / 'claude-features-v25' / 'pickups-v25-data' / 'data.json'
OUT = ROOT / 'build' / 'gen'
BAKED_WORLD = ROOT / 'assets-local' / 'baked' / 'world'   # composited materials + lightmap light (tools/bake)
SKY_PNG = ROOT / 'assets-local' / 'baked' / 'sky' / 'beavercreek_sky.png'   # 616x120 panorama, horizon row 80
VLIGHT = None    # per-vertex lightmap luminance in render-mesh order, when baked
# Placed scenery (trees, ferns, teleporter fields, flag bases) baked into one mesh
# with the render-mesh basis; materials continue after the 65 BSP materials.
SCENERY_MESH = BAKED_WORLD / 'scenery_mesh.bin'
SCENERY_MATS = BAKED_WORLD / 'scenery_materials.json'
SCENERY_INST = BAKED_WORLD / 'scenery_instances.json'
SCENERY_SKIP_MATS = {71}   # floor-arrow "doorblinker" decals: additive and coplanar with the floor (z-fights); left out
SCENERY_TINT = {70: (40, 240, 60)}   # additive emissive teleporter field: fullbright green dither
# Foliage LOD: an instance draws as its mesh only while its centre is nearer
# than this camera depth (units); beyond it the renderer draws a cooked
# impostor billboard instead (one per model, rendered here from the mesh).
SCENERY_NEAR = {'plant fern': 0, 'tree_leafy_sapling': 0, 'tree_leafy_medium': 0, 'tree_pine': 0}
IMP_W, IMP_H = 32, 48     # impostor cell (world palette indices, 0 = transparent)
SCENERY_TRUNKS = {65, 68}  # trunk walls also become collision

VLIGHT_OVERRIDE = None   # tools/cook_map.py: per-vertex luminance when the mesh no longer pairs with vertex_light.bin
MAX_EDGE = 8.0           # tessellate render tris above this edge length (affine warp; near tris split at runtime)
CLUSTER = 2.0            # render cluster cell size (units); small clusters make the PVS and frustum tests tighter
NAV_STEP = 2.5           # nav floor-sample spacing (units) (tools/cook_map.py: per map)
NAV_EDGE = 4.2           # longest nav edge (units)
NAV_PROBE = (12.0, -3.0) # floor probe top / bottom (units); None: the collision mesh's height range
CELL = 1.0               # collision grid cell size
WALKABLE = 0.70          # floor if normal.y >= this
STEP = 0.30              # step-up height
LIGHT_LEVELS = 16
SAT_COLOURS = 24         # palette entries reserved for saturated / emissive sprite colours
SAT_MERGE_DIST = 120     # saturated cut entries closer than this (weighted RGB distance squared) are merged
STREAK_KEYS = 10         # at most this many exact streak colours join the saturated block
STREAK_KEY_DIST = 2400   # ... when the cut has no entry this close (weighted RGB distance squared)
TEX_EWRAM_CAP = None    # most BSP textures copied to EWRAM (None = all; tools/cook_map.py sets it)
TEXTURES_ONLY = False  # refresh rendering data while retaining validated geometry/collision/PVS
WATER_COLOURS = 12       # palette entries reserved for the textured creek water (unlit, like the sky)
WATER_MIN_FRACTION = 0.1 # a water texture with fewer water-coloured texels is ignored (flat tint dither)
# Vehicle key colours (merge-build2 step 2; RESULT3 2b sizing): set per map by tools/cook_map.py as
# [(slots, [rgb texels of that vehicle group's atlases]), ...]. Each group gets its slots at the start of the
# lit texture range (shaded through the colormap like any texture colour): a median cut of the group's
# texels that the texture palette represents worst (CIELAB). Empty: no vehicle slots (as before).
VEH_KEY_GROUPS = []
VEH_KEY_DE = 12.0        # texels farther than this (CIELAB delta E) from every texture colour are the group's key texels
WATER_SOLID_LUM = 150    # water colours at least this bright (crests) draw solid; the rest cover 3 of 4 pixels


def is_water_px(r, g, b):
    """Water body / crest texel of the re-baked flow map (blue-violet); banks are sandy."""
    return b >= max(r, g) + 25


def lum(c):
    return 0.3 * c[0] + 0.59 * c[1] + 0.11 * c[2]
FLAT_MATERIALS = set()   # filled from material flags


def q8(v):
    return int(round(v * 256))


def sub(a, b): return (a[0] - b[0], a[1] - b[1], a[2] - b[2])
def cross(a, b): return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])
def dot(a, b): return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]
def length(a): return math.sqrt(dot(a, a))


def norm(a):
    l = length(a)
    return (a[0] / l, a[1] / l, a[2] / l) if l > 1e-12 else (0.0, 1.0, 0.0)


# ---------------------------------------------------------------- render mesh
def load_mesh():
    b = (SRC / 'render-mesh.bin').read_bytes()
    assert b[:8] == b'HFXMESH1'
    nv, nt, nm = struct.unpack_from('<3I', b, 8)
    o = 20
    verts = [struct.unpack_from('<11f', b, o + i * 44) for i in range(nv)]
    o += nv * 44
    tris = [struct.unpack_from('<4I', b, o + i * 16) for i in range(nt)]
    return verts, tris


def load_scenery():
    """Scenery corners (pos, uv, light), material and model name per triangle."""
    if not (SCENERY_MESH.is_file() and SCENERY_MATS.is_file()):
        return [], []
    b = SCENERY_MESH.read_bytes()
    assert b[:8] == b'HFXMESH1'
    nv, nt, nm = struct.unpack_from('<3I', b, 8)
    vs = [struct.unpack_from('<11f', b, 20 + i * 44) for i in range(nv)]
    ts = [struct.unpack_from('<4I', b, 20 + nv * 44 + i * 16) for i in range(nt)]
    mats = json.loads(SCENERY_MATS.read_text())
    mats = mats['materials'] if isinstance(mats, dict) else mats
    # Triangles are stored instance by instance (kept instances, in order).
    owner, insts = [], []
    if SCENERY_INST.is_file():
        for inst in json.loads(SCENERY_INST.read_text())['instances']:
            if inst.get('skipped') or not inst.get('triangles'):
                continue
            model = inst['tag'].replace('/', chr(92)).split(chr(92))[-1]
            hx, hy, hz = inst['position']          # Halo XYZ -> render basis (x, height, z)
            owner += [len(insts)] * inst['triangles']
            insts.append(dict(model=model, pos=(hx, hz, hy)))
    owner += [-1] * (nt - len(owner))

    def rec(i):
        v = vs[i]
        return ((v[0], v[1], v[2]), (v[6], v[7]), min(1.0, 0.3 * v[8] + 0.59 * v[9] + 0.11 * v[10]))
    out = []
    for k, (a, b2, c, m) in enumerate(ts):
        if m in SCENERY_SKIP_MATS:
            continue
        out.append((rec(a), rec(b2), rec(c), m, owner[k]))
    return out, mats, insts


def render_impostor(tris, pos, tex_of):
    """Orthographic side view of one instance (alpha-tested, vertex lit), 4x4
    supersampled into an IMP_W x IMP_H RGBA cell. Returns (image, width, height
    in units, bottom y). Width covers the instance's radius about its position."""
    import numpy as np
    px, py, pz = pos
    P = [[c[0] for c in t[:3]] for t in tris]
    rad = max(max(abs(v[0] - px), abs(v[2] - pz)) for t in P for v in t) + 0.02
    ybot = min(v[1] for t in P for v in t); ytop = max(v[1] for t in P for v in t) + 0.02
    S = 4; W, H = IMP_W * S, IMP_H * S
    col = np.zeros((H, W, 3)); zb = np.full((H, W), np.inf)
    for t in tris:
        (a, b, c, m) = t[:4]
        tex = tex_of(m)
        if tex is None:
            continue
        tw, th = tex.size; tp = tex.load()
        xs = np.array([(v[0][0] - px + rad) / (2 * rad) * W for v in (a, b, c)])
        ys = np.array([(ytop - v[0][1]) / (ytop - ybot) * H for v in (a, b, c)])
        zs = np.array([v[0][2] for v in (a, b, c)])
        x0 = max(int(xs.min()), 0); x1 = min(int(xs.max()) + 1, W - 1)
        y0 = max(int(ys.min()), 0); y1 = min(int(ys.max()) + 1, H - 1)
        d = (xs[1] - xs[0]) * (ys[2] - ys[0]) - (xs[2] - xs[0]) * (ys[1] - ys[0])
        if abs(d) < 1e-9 or x0 > x1 or y0 > y1:
            continue
        for yy in range(y0, y1 + 1):
            for xx in range(x0, x1 + 1):
                gx, gy = xx + 0.5, yy + 0.5
                w1 = ((gx - xs[0]) * (ys[2] - ys[0]) - (xs[2] - xs[0]) * (gy - ys[0])) / d
                w2 = ((xs[1] - xs[0]) * (gy - ys[0]) - (gx - xs[0]) * (ys[1] - ys[0])) / d
                w0 = 1 - w1 - w2
                if w0 < 0 or w1 < 0 or w2 < 0:
                    continue
                z = w0 * zs[0] + w1 * zs[1] + w2 * zs[2]
                if z >= zb[yy, xx]:
                    continue
                u = w0 * a[1][0] + w1 * b[1][0] + w2 * c[1][0]
                v = w0 * a[1][1] + w1 * b[1][1] + w2 * c[1][1]
                r, g, bl, al = tp[int(u * tw) % tw, int(v * th) % th]
                if al < 128:
                    continue
                li = w0 * a[2] + w1 * b[2] + w2 * c[2]
                zb[yy, xx] = z; col[yy, xx] = (r * li, g * li, bl * li)
    img = Image.new('RGBA', (IMP_W, IMP_H), (0, 0, 0, 0)); ip = img.load()
    for y in range(IMP_H):
        for x in range(IMP_W):
            blk = zb[y * S:(y + 1) * S, x * S:(x + 1) * S]
            cov = np.isfinite(blk)
            if cov.sum() >= 6:
                cc = col[y * S:(y + 1) * S, x * S:(x + 1) * S][cov].mean(0)
                ip[x, y] = (int(cc[0]), int(cc[1]), int(cc[2]), 255)
    return img, 2 * rad, ytop - ybot, ybot


def tessellate(verts, tris):
    """Split long edges so affine texture warp stays small. Returns new
    vertex records (pos, uv, light) per triangle corner."""
    out = []

    def lum(v):
        return min(1.0, 0.3 * v[8] + 0.59 * v[9] + 0.11 * v[10])

    def rec(i):
        v = verts[i]
        return ((v[0], v[1], v[2]), (v[6], v[7]), VLIGHT[i] if VLIGHT else lum(v))

    def mid(a, b):
        return (tuple((a[0][k] + b[0][k]) / 2 for k in range(3)),
                ((a[1][0] + b[1][0]) / 2, (a[1][1] + b[1][1]) / 2), (a[2] + b[2]) / 2)

    def split(t, mat, depth=0):
        a, b, c = t
        e = [math.dist(a[0], b[0]), math.dist(b[0], c[0]), math.dist(c[0], a[0])]
        m = max(e)
        if m <= MAX_EDGE or depth > 6:
            out.append((a, b, c, mat))
            return
        k = e.index(m)
        if k == 0:
            ab = mid(a, b); split((a, ab, c), mat, depth + 1); split((ab, b, c), mat, depth + 1)
        elif k == 1:
            bc = mid(b, c); split((a, b, bc), mat, depth + 1); split((a, bc, c), mat, depth + 1)
        else:
            ca = mid(c, a); split((a, b, ca), mat, depth + 1); split((ca, b, c), mat, depth + 1)

    for a, b, c, m in tris:
        split((rec(a), rec(b), rec(c)), m)
    return out


# ------------------------------------------------------------------ materials
def material_textures():
    r = json.loads((SRC / 'material-layers' / 'receipt.json').read_text())
    mats = []
    for m in r['materials']:
        p = m.get('parameters', {})
        base = p.get('base map', {}) or {}
        mats.append(dict(shader=m['shader'], base=base.get('datum'), group=m.get('group')))
    return mats


def pow2_size(w, h, budget=1024):
    """Pick power-of-two dims keeping aspect, area <= budget, each 8..64."""
    aspect = w / h
    best = None
    for ws in range(3, 7):
        for hs in range(3, 7):
            tw, th = 1 << ws, 1 << hs
            if tw * th > budget:
                continue
            err = abs(math.log((tw / th) / aspect))
            score = (round(err, 2), -tw * th)
            if best is None or score < best[0]:
                best = (score, ws, hs)
    return best[1], best[2]


# ----------------------------------------------------------------- collision
COL_RANGE = None         # tools/cook_map.py: clip collision faces to representable Q8 bounds
COL_DROPPED = 0
COL_RANGE_REPORT = {}


def load_collision():
    global COL_DROPPED, COL_RANGE_REPORT
    COL_DROPPED = 0
    COL_RANGE_REPORT = {}
    t = json.loads((SRC / 'collision' / 'tables.json').read_text())
    planes, surfaces, edges, verts = t['planes'], t['surfaces'], t['edges'], t['vertices']
    tris = []
    for si, s in enumerate(surfaces):
        plane, first, flags = s[0], s[1], s[2]
        poly = []
        e = first
        for _ in range(64):
            ed = edges[e]
            if ed[4] == si:
                poly.append(ed[0]); e = ed[2]
            else:
                poly.append(ed[1]); e = ed[3]
            if e == first:
                break
        pts = [(verts[i][0], verts[i][2], verts[i][1]) for i in poly]  # Halo XYZ -> x,y(up),z
        if len(pts) < 3:
            continue
        pi = plane & 0x7fffffff if plane >= 0 else plane & 0x7fffffff
        pn = planes[pi][:3]
        n = (pn[0], pn[2], pn[1])
        if plane < 0:
            n = (-n[0], -n[1], -n[2])
        for k in range(1, len(pts) - 1):
            a, b, c = pts[0], pts[k], pts[k + 1]
            g = cross(sub(b, a), sub(c, a))
            if length(g) < 1e-9:
                continue
            gn = norm(g)
            if dot(gn, n) < 0:  # keep winding consistent with the plane normal
                b, c = c, b
                gn = (-gn[0], -gn[1], -gn[2])
            tris.append(dict(p=(a, b, c), n=gn, flags=flags))
    if COL_RANGE is not None:
        from collision_geometry import clip_triangles
        tris, COL_RANGE_REPORT = clip_triangles(tris, COL_RANGE)
        COL_DROPPED = COL_RANGE_REPORT['wholly_outside_triangles']
    return tris


class Grid:
    def __init__(self, tris, pad):
        xs = [p[0] for t in tris for p in t['p']]
        zs = [p[2] for t in tris for p in t['p']]
        self.x0 = math.floor(min(xs)) - 1
        self.z0 = math.floor(min(zs)) - 1
        self.w = int(math.ceil((max(xs) - self.x0) / CELL)) + 2
        self.h = int(math.ceil((max(zs) - self.z0) / CELL)) + 2
        self.cells = [[] for _ in range(self.w * self.h)]
        for i, t in enumerate(tris):
            px = [p[0] for p in t['p']]; pz = [p[2] for p in t['p']]
            cx0 = int((min(px) - pad - self.x0) // CELL); cx1 = int((max(px) + pad - self.x0) // CELL)
            cz0 = int((min(pz) - pad - self.z0) // CELL); cz1 = int((max(pz) + pad - self.z0) // CELL)
            for cz in range(max(0, cz0), min(self.h, cz1 + 1)):
                for cx in range(max(0, cx0), min(self.w, cx1 + 1)):
                    self.cells[cz * self.w + cx].append(i)

    def at(self, x, z):
        cx = int((x - self.x0) // CELL); cz = int((z - self.z0) // CELL)
        if 0 <= cx < self.w and 0 <= cz < self.h:
            return self.cells[cz * self.w + cx]
        return []


def floor_height(tris, grid, x, y, z):
    """Highest walkable surface at (x,z) not above y+STEP. None if none."""
    best = None
    for i in grid.at(x, z):
        t = tris[i]
        n = t['n']
        if n[1] < WALKABLE:
            continue
        a, b, c = t['p']
        # point in triangle (xz)
        def s(p, q):
            return (q[0] - p[0]) * (z - p[2]) - (q[2] - p[2]) * (x - p[0])
        d1, d2, d3 = s(a, b), s(b, c), s(c, a)
        neg = d1 < 0 or d2 < 0 or d3 < 0
        pos = d1 > 0 or d2 > 0 or d3 > 0
        if neg and pos:
            continue
        hy = a[1] - (n[0] * (x - a[0]) + n[2] * (z - a[2])) / n[1]
        if hy <= y + STEP and (best is None or hy > best):
            best = hy
    return best


def seg_hits_wall(tris, grid, p, q):
    d = sub(q, p)
    seen = set()
    for i in grid.at(p[0], p[2]) + grid.at(q[0], q[2]):
        if i in seen:
            continue
        seen.add(i)
        t = tris[i]
        if t['n'][1] >= WALKABLE:
            continue
        a, b, c = t['p']
        e1 = sub(b, a); e2 = sub(c, a)
        h = cross(d, e2); det = dot(e1, h)
        if abs(det) < 1e-9:
            continue
        f = 1 / det; s = sub(p, a); u = f * dot(s, h)
        if u < 0 or u > 1:
            continue
        qq = cross(s, e1); v = f * dot(d, qq)
        if v < 0 or u + v > 1:
            continue
        tt = f * dot(e2, qq)
        if 0 <= tt <= 1:
            return True
    return False


def walk_test(tris, grid, a, b):
    """Can a body walk from node a to node b (positions on floor)?"""
    dist = math.dist((a[0], a[2]), (b[0], b[2]))
    steps = max(2, int(dist / 0.2))
    y = a[1]
    px, pz = a[0], a[2]
    for k in range(1, steps + 1):
        f = k / steps
        x = a[0] + (b[0] - a[0]) * f; z = a[2] + (b[2] - a[2]) * f
        h = floor_height(tris, grid, x, y, z)
        if h is None or y - h > 1.2:
            return False
        for lift in (0.35, 0.6):
            if seg_hits_wall(tris, grid, (px, y + lift, pz), (x, h + lift, z)):
                return False
        y = h; px, pz = x, z
    return abs(y - b[1]) < 0.35


# --------------------------------------------------------------------- output
class CWriter:
    def __init__(self):
        self.parts = []
        self.header = []

    RANGES = {'short': (-32768, 32767), 'unsigned short': (0, 65535), 'unsigned char': (0, 255), 'signed char': (-128, 127)}

    def array(self, ctype, name, values, per_line=16, comment=None):
        lo, hi = self.RANGES.get(ctype, (None, None))
        if lo is not None and values:
            bad = [v for v in values if not lo <= v <= hi]
            assert not bad, '%s: %d values outside %s (first %r)' % (name, len(bad), ctype, bad[0])
        if comment:
            self.parts.append('// ' + comment)
        self.parts.append('const %s %s[%d] = {' % (ctype, name, len(values)))
        for i in range(0, len(values), per_line):
            self.parts.append('  ' + ','.join(str(v) for v in values[i:i + per_line]) + ',')
        self.parts.append('};')
        self.header.append('extern const %s %s[%d];' % (ctype, name, len(values)))

    def define(self, name, value):
        self.header.append('#define %s %s' % (name, value))


def _lab(c):
    import numpy as np
    c = np.asarray(c, dtype=np.float64) / 255.0
    c = np.where(c > 0.04045, ((c + 0.055) / 1.055) ** 2.4, c / 12.92)
    M = np.array([[0.4124, 0.3576, 0.1805], [0.2126, 0.7152, 0.0722], [0.0193, 0.1192, 0.9505]])
    xyz = c @ M.T / np.array([0.95047, 1.0, 1.08883])
    f = np.where(xyz > 0.008856, np.cbrt(xyz), 7.787 * xyz + 16 / 116)
    return np.stack([116 * f[..., 1] - 16, 500 * (f[..., 0] - f[..., 1]), 200 * (f[..., 1] - f[..., 2])], -1)


def veh_key_colours(cut):
    """VEH_KEY_GROUPS -> key colours: per group (in order), the median cut (its slot count) of the group's
    texels farther than VEH_KEY_DE from the texture colours and the keys chosen so far; with fewer than
    64 such texels, the group's 64 worst. Deterministic (PIL median cut)."""
    import numpy as np
    keys = []
    for n, px in VEH_KEY_GROUPS:
        pal = _lab(np.array(cut + keys, dtype=np.float64))
        P = np.array(px, dtype=np.float64)
        L = _lab(P)
        d = np.sqrt(((L[:, None, :] - pal[None, :, :]) ** 2).sum(-1).min(1))
        order = np.argsort(-d, kind='stable')
        sel = order[:max(int((d > VEH_KEY_DE).sum()), min(64, len(order)))]
        pts = [tuple(int(v) for v in P[i]) for i in sorted(sel)]
        im = Image.new('RGB', (len(pts), 1)); im.putdata(pts)
        qp = im.quantize(colors=n, method=Image.Quantize.MEDIANCUT, dither=Image.Dither.NONE).getpalette()
        got = [tuple(qp[i * 3:i * 3 + 3]) for i in range(n)]
        keys += got
        print('vehicle keys: %d texels (%d over dE %.0f) -> %s' % (len(px), int((d > VEH_KEY_DE).sum()), VEH_KEY_DE, got))
    return keys


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    verts, tris = load_mesh()
    mats = material_textures()
    flags_info = json.loads((SRC / 'material-layers' / 'checks.json').read_text())
    additive = set(flags_info.get('additive_materials', []))
    alpha_mats = {a['index'] for a in flags_info.get('alpha_test_coverage', [])}
    baked = None
    if (BAKED_WORLD / 'materials.json').is_file():
        baked = json.loads((BAKED_WORLD / 'materials.json').read_text())['materials']
        if len(baked) != len(mats):
            print('warning: baked materials count differs; ignoring bake'); baked = None
    global VLIGHT
    vl = BAKED_WORLD / 'vertex_light.bin'
    if VLIGHT_OVERRIDE is not None and len(VLIGHT_OVERRIDE) == len(verts):
        VLIGHT = VLIGHT_OVERRIDE                 # tools/cook_map.py: light carried through clipping / simplification
    elif baked and vl.is_file() and vl.stat().st_size == 3 * len(verts):
        raw = vl.read_bytes()
        # lightmap RGB -> luminance; 1.0 = the lightmap's full white
        VLIGHT = [min(1.0, (0.3 * raw[i * 3] + 0.59 * raw[i * 3 + 1] + 0.11 * raw[i * 3 + 2]) / 255.0) for i in range(len(verts))]
    corners = [] if TEXTURES_ONLY else tessellate(verts, tris)
    scen_corners, scen_mats, scen_insts = load_scenery()
    imp_models = sorted({i['model'] for i in scen_insts if i['model'] in SCENERY_NEAR})

    # --- textures: baked composites (detail/grass blended) per material, else unique base maps
    tex_ids = {}
    tex_images = []
    mat_tex = []
    water_mats = set()
    if baked:
        additive = {b['index'] for b in baked if b.get('emissive')}
        alpha_mats = {b['index'] for b in baked if b.get('alpha_test')}
        water_mats = {b['index'] for b in baked if b.get('water')}
        for b in baked:
            f = BAKED_WORLD / b['texture']
            key = f.read_bytes() if f.is_file() else None
            if key is None or b.get('no_draw'):
                mat_tex.append(-1); continue
            if key not in tex_ids:
                im = Image.open(f).convert('RGBA')
                ws, hs = pow2_size(*im.size, budget=4096)
                im = im.resize((1 << ws, 1 << hs), Image.BOX) if im.size != (1 << ws, 1 << hs) else im
                tex_ids[key] = len(tex_images)
                tex_images.append((im, ws, hs))
            mat_tex.append(tex_ids[key])
    for i, m in enumerate(mats if not baked else []):
        if m['base'] is None or i in additive or 'water' in m['shader']:
            mat_tex.append(-1)
            continue
        if m['base'] not in tex_ids:
            src = SRC / 'material-layers' / ('%08x-0-source.png' % m['base'])
            im = Image.open(src).convert('RGBA')
            ws, hs = pow2_size(*im.size)
            small = im.resize((1 << ws, 1 << hs), Image.BOX)
            tex_ids[m['base']] = len(tex_images)
            tex_images.append((small, ws, hs))
        mat_tex.append(tex_ids[m['base']])

    # Scenery materials (ids 65+) keep their textures in ROM, pre-tiled to 64x64
    # (EWRAM has no room for 10 more 4 KB copies; only foliage and a few metal
    # panels read them). Their texture ids follow the BSP ones.
    # TEX_EWRAM_CAP (tools/cook_map.py): BSP textures past the cap stay in ROM too (EWRAM limit).
    n_tex_ewram = len(tex_images) if TEX_EWRAM_CAP is None else min(len(tex_images), TEX_EWRAM_CAP)
    scen_alpha = set()
    scen_two_sided = set()
    for sm in scen_mats:
        mid = sm['id']
        while len(mats) <= mid:
            mats.append(dict(shader=sm['shader'], base=None, group=None))
            mat_tex.append(-1)
        mats[mid] = dict(shader=sm['shader'], base=None, group=None)
        if sm.get('two_sided'):
            scen_two_sided.add(mid)
        if mid in SCENERY_TINT:
            water_mats.add(mid); additive.add(mid); mat_tex[mid] = -1
            continue
        f = BAKED_WORLD / sm['texture']
        if not f.is_file():
            mat_tex[mid] = -1
            continue
        im = Image.open(f).convert('RGBA')
        ws, hs = pow2_size(*im.size, budget=4096)
        im = im.resize((1 << ws, 1 << hs), Image.BOX) if im.size != (1 << ws, 1 << hs) else im
        if sm.get('alpha_test') and any(px[3] < 128 for px in im.getdata()):
            scen_alpha.add(mid)              # "alpha-tested" but fully opaque textures draw as plain textured
        mat_tex[mid] = len(tex_images)
        tex_images.append((im, ws, hs))
    alpha_mats = set(alpha_mats) | scen_alpha
    additive = set(additive)

    # Textured water: the re-baked flow map (blue-violet body, crests, sandy banks
    # that become holes) and its animation frames, all into a reserved block.
    water_mat, water_frames, water_rate = None, [], 6
    for i in sorted(water_mats):
        if not baked or i >= len(baked) or mat_tex[i] < 0 or not baked[i].get('water'):
            continue
        im0, ws, hs = tex_images[mat_tex[i]]
        frac = sum(1 for r, g, b, a in im0.getdata() if is_water_px(r, g, b)) / float(im0.width * im0.height)
        if frac < WATER_MIN_FRACTION:
            print('water: material %d texture has %.0f%% water texels; using the flat tint' % (i, frac * 100))
            continue
        water_mat = i
        for name in baked[i].get('frames') or []:
            f = BAKED_WORLD / name
            if f.is_file():
                fi = Image.open(f).convert('RGBA')
                if fi.size != (1 << ws, 1 << hs):
                    fi = fi.resize((1 << ws, 1 << hs), Image.BOX)
                water_frames.append(fi)
        if not water_frames:
            water_frames = [im0]
        water_rate = max(1, min(30, int(baked[i].get('frame_rate_hz', 6))))
        break

    # flat colours for textureless / additive / water materials
    flat_rgb = {}
    for i in water_mats:
        flat_rgb[i] = SCENERY_TINT[i] if i in SCENERY_TINT else tuple(baked[i].get('water_rgb', (60, 110, 150)))   # dither tint
    for i, m in enumerate(mats):
        if mat_tex[i] >= 0 or i in flat_rgb:
            continue
        s = m['shader']
        if 'water' in s:
            flat_rgb[i] = (60, 110, 150)
        elif 'blue' in s:
            flat_rgb[i] = (90, 170, 255)
        elif 'yellow' in s:
            flat_rgb[i] = (255, 220, 90)
        elif 'green' in s:
            flat_rgb[i] = (120, 255, 140)
        else:
            flat_rgb[i] = (235, 235, 220)

    # --- art sprites share the world palette
    sys.path.insert(0, str(ROOT / 'tools'))
    import cook_art
    import palette_basis
    world_sprites = palette_basis.images(cook_art)
    palette_basis_proof = palette_basis.certificate(cook_art, world_sprites)

    # --- palette: median cut over texels at several light factors
    samples = []
    for im, ws, hs in tex_images:
        for count,(r,g,b,a) in im.getcolors(65536):
            for f in (1.0, 0.72, 0.5, 0.32):
                samples.extend([(int(r * f), int(g * f), int(b * f))]*count)
    for name, im in world_sprites:
        for count,(r,g,b,a) in im.getcolors(65536):
            if a and (r, g, b) not in cook_art.TEAM_KEYS:
                for f in (1.0, 0.7, 0.45):
                    samples.extend([(int(r * f), int(g * f), int(b * f))]*count)
    for rgb in flat_rgb.values():
        samples += [rgb] * 200
    # Reserved entries: 0 transparent/black, 1..15 sky, 16..31 team ramps (4 teams
    # x 4), then any further sky colours from 32; textures and sprites start at
    # TEX0. Sky entries are unlit. Without the baked panorama, 1..15 hold the
    # old gradient and TEX0 = 32.
    sky_img, sky_basis_proof = palette_basis.sky(SKY_PNG)
    palette_basis_proof['sky'] = sky_basis_proof
    if sky_img is not None:
        if len(set(sky_img.getdata())) > 47:
            sky_img = sky_img.quantize(colors=47, method=Image.Quantize.MEDIANCUT, dither=Image.Dither.NONE).convert('RGB')
        sky_cols = sorted(set(sky_img.getdata()))
        while len(sky_cols) < 15:
            sky_cols.append(sky_cols[-1])
    else:
        sky_cols = list(cook_art.SKY_GRADIENT)
    sky_slots = list(range(1, 16)) + list(range(32, 32 + len(sky_cols) - 15))
    TEX0 = 32 + len(sky_cols) - 15
    teams = cook_art.TEAM_RAMPS
    reserved = [(0, 0, 0)] + sky_cols[:15] + [c for ramp in teams for c in ramp]
    while len(reserved) < 32:
        reserved.append((0, 0, 0))
    reserved += sky_cols[15:]
    # Emissive / saturated sprite colours (powerup glows, plasma, needles, fuel
    # rod, muzzle flashes) lose to the texture texels in the median cut and come
    # out washed out, so SAT_COLOURS entries right after the sky are cut from
    # just those pixels. They are unlit (identity colormap rows, like the sky);
    # textures and shading never map onto them, sprites can.
    sat_px = []
    for name, im in world_sprites + [('streaks', palette_basis.streak_swatches(cook_art))]:
        if name.startswith('soldier_'):
            im = im.crop((0, 10 * 96, im.width, 14 * 96))   # source firing cycle
        for r, g, b, a in im.getdata():
            if not a or (r, g, b) in cook_art.TEAM_KEYS:
                continue
            mx, mn = max(r, g, b), min(r, g, b)
            if (mx >= 150 and (mx - mn) * 100 >= 55 * mx) or mx >= 240:
                sat_px.append((r, g, b))
    sat_cols = []
    if sat_px:
        si = Image.new('RGB', (len(sat_px), 1)); si.putdata(sat_px)
        sp = si.quantize(colors=SAT_COLOURS, method=Image.Quantize.MEDIANCUT, dither=Image.Dither.NONE).getpalette()
        sat_cols = sorted(set(tuple(sp[i * 3:i * 3 + 3]) for i in range(min(SAT_COLOURS, len(sp) // 3))))
    # Streak key colours (each type's head and first tail colour) are kept
    # exact when the cut has nothing close: a needle must stay pink, a plasma
    # rifle bolt cyan (the cut alone gave lavender and green).
    def cdist(a, b):
        return 2 * (a[0] - b[0]) ** 2 + 4 * (a[1] - b[1]) ** 2 + 3 * (a[2] - b[2]) ** 2
    merged = []                                            # near-identical cut entries (several whites) waste slots
    for c in sorted(sat_cols, key=lambda c: -sum(c)):
        if all(cdist(c, k) > SAT_MERGE_DIST for k in merged):
            merged.append(c)
    sat_cols = sorted(merged)
    streak_keys = []
    for sp in palette_basis.streak_specs(cook_art).values():
        for c in (tuple(sp['head']), tuple(sp['tail'][0])):
            mx, mn = max(c), min(c)
            if not ((mx >= 150 and (mx - mn) * 100 >= 55 * mx) or mx >= 240):
                continue                                   # not a bright colour: the texture entries serve it
            if all(cdist(c, k) > STREAK_KEY_DIST for k in sat_cols + streak_keys) and len(streak_keys) < STREAK_KEYS:
                streak_keys.append(c)
    sat_cols = sat_cols + streak_keys
    import fx_palette
    mounted_profile=fx_palette.source(cook_art.BAKED)
    sat_slots = list(range(TEX0, TEX0 + len(sat_cols)))
    reserved += sat_cols
    # Water block right after it: cut from the water texels of every frame,
    # sorted dark -> bright so the crest threshold is one compare.
    water_cols = []
    if water_mat is not None:
        wpx = [(r, g, b) for im in water_frames for r, g, b, a in im.getdata() if is_water_px(r, g, b)]
        wi = Image.new('RGB', (len(wpx), 1)); wi.putdata(wpx)
        wp = wi.quantize(colors=WATER_COLOURS, method=Image.Quantize.MEDIANCUT, dither=Image.Dither.NONE).getpalette()
        water_cols = sorted(set(tuple(wp[i * 3:i * 3 + 3]) for i in range(min(WATER_COLOURS, len(wp) // 3))), key=lum)
    WAT0 = TEX0 + len(sat_cols)
    water_slots = list(range(WAT0, WAT0 + len(water_cols)))
    reserved += water_cols
    water_solid = next((WAT0 + k for k, c in enumerate(water_cols) if lum(c) >= WATER_SOLID_LUM), 256)
    TEXL = WAT0 + len(water_cols)                            # first texture-only entry
    pimg = Image.new('RGB', (len(samples), 1))
    pimg.putdata(samples)
    nkeys = sum(n for n, px in VEH_KEY_GROUPS)
    q = pimg.quantize(colors=256 - TEXL - nkeys, method=Image.Quantize.MEDIANCUT, dither=Image.Dither.NONE)
    qp = q.getpalette()[:(256 - TEXL - nkeys) * 3]
    cut = [tuple(qp[i * 3:i * 3 + 3]) for i in range(256 - TEXL - nkeys)]
    veh_keys = veh_key_colours(cut) if nkeys else []
    palette = reserved + veh_keys + cut
    veh_key_slots = list(range(TEXL, TEXL + len(veh_keys)))
    sky_set = set(sky_slots) | set(sat_slots) | set(water_slots)

    cache = {}

    def nearest(rgb, lo=None, hi=256):
        lo = TEXL if lo is None else lo
        key = (rgb, lo, hi)
        if key in cache:
            return cache[key]
        r, g, b = rgb
        best, bi = 1 << 30, lo
        for i in range(lo, hi):
            pr, pg, pb = palette[i]
            d = 2 * (pr - r) ** 2 + 4 * (pg - g) ** 2 + 3 * (pb - b) ** 2
            if d < best:
                best, bi = d, i
        cache[key] = bi
        return bi

    # colormap[level][index] doubled into a u16
    colormap = []
    for l in range(LIGHT_LEVELS):
        f = 0.12 + 0.88 * (l / (LIGHT_LEVELS - 1)) * 1.1
        row = []
        for i in range(256):
            if i == 0 or i in sky_set:   # black, sky and the saturated sprite block: unlit
                idx = i
            elif i < 32:  # team ramps: shade within the ramp
                base = 16 + ((i - 16) // 4) * 4
                shade = min(3, max(0, int((i - base) + (1.0 - min(1.0, f)) * 3)))
                idx = base + shade
            else:
                r, g, b = palette[i]
                idx = nearest((min(255, int(r * f)), min(255, int(g * f)), min(255, int(b * f))))
            row.append(idx | (idx << 8))
        colormap.append(row)

    # textures -> palette indices (index 0 = transparent for alpha-tested)
    tex_data = []
    tex_info = []
    # Opaque shaders keep detail/specular masks in base-map alpha: only
    # alpha-tested materials may turn texels transparent (otherwise they draw black).
    alpha_tex = {mat_tex[i] for i in alpha_mats if i < len(mat_tex) and mat_tex[i] >= 0}
    tex_rom = []
    water_tex = mat_tex[water_mat] if water_mat is not None else -1

    def water_idx(im):
        return [nearest((r, g, b), WAT0, TEXL) if is_water_px(r, g, b) else 0 for r, g, b, a in im.getdata()]
    for ti, (im, ws, hs) in enumerate(tex_images):
        if ti == water_tex:
            idx = water_idx(water_frames[0])
        else:
            idx = [nearest((r, g, b)) if a >= 128 or ti not in alpha_tex else 0 for r, g, b, a in im.getdata()]
        if ti >= n_tex_ewram:                 # ROM textures: tiled out to 64x64 here
            tw, th = 1 << ws, 1 << hs
            tex_rom += [idx[(y % th) * tw + (x % tw)] for y in range(64) for x in range(64)]
            continue
        off = len(tex_data)
        tex_data += idx
        tex_info += [off, ws, hs, 0]
    mat_rec = []
    for i in range(len(mats)):
        t = mat_tex[i]
        flags = 0
        if t < 0:
            flags |= 1                      # flat
            colour = nearest(flat_rgb[i])
        else:
            colour = 0
        if i in additive:
            flags |= 2                      # fullbright
        if i in alpha_mats:
            flags |= 4                      # alpha test
        if i in water_mats:
            flags |= 8                      # water: translucent dither pass, textured (water block) or the tint
            colour = nearest(flat_rgb[i])
            if i != water_mat:
                t = -1
        mat_rec += [t if t >= 0 else 255, flags, colour, 0]

    # Protect mounted source hues only after every palette-indexed world
    # material/texture is known. Source world references and exact streak keys
    # keep their existing entries; no map-specific colour table is embedded.
    world_used = set(mat_rec[2::4]) | set(tex_data) | set(tex_rom)
    for image in water_frames:
        world_used.update(water_idx(image))
    keep = set(range(len(sat_cols) - len(streak_keys), len(sat_cols)))
    keep.update(index for index, slot in enumerate(sat_slots) if slot in world_used)
    sat_cols, mounted_bindings = fx_palette.protect(sat_cols, mounted_profile, keep=keep)
    for slot, color in zip(sat_slots, sat_cols):
        palette[slot] = color
    protected_fx = fx_palette.certificate(mounted_profile, sat_slots, mounted_bindings)
    palette_basis_proof['retained_world_fx_slots'] = sorted(world_used & set(sat_slots))

    if TEXTURES_ONLY:
        from refresh_world_textures import write_refresh
        write_refresh(OUT, locals())
        return

    # --- render vertices / triangles (dedupe corners by position)
    vmap = {}
    rverts = []
    rtris = []
    # group: 0 BSP, 1 one-sided scenery, 2 two-sided scenery (no backface test,
    # no cooked plane); imp = impostor (foliage instance) index + 1, 0 = none.
    imp_list = [k for k, i in enumerate(scen_insts) if i['model'] in SCENERY_NEAR]
    imp_of = {k: n for n, k in enumerate(imp_list)}
    all_corners = [(a, b, c, m, 0, 0) for a, b, c, m in corners]
    for a, b, c, m, inst in scen_corners:
        all_corners.append((a, b, c, m, 2 if m in scen_two_sided else 1, imp_of.get(inst, -1) + 1))
    skip_mats = {b['index'] for b in baked if b.get('no_draw')} if baked else set()
    n_skipped = 0
    for a, b, c, m, group, far in all_corners:
        if group == 0 and m in skip_mats:    # glass and invisible light emitters: not drawn (they used to cook as flat colour)
            n_skipped += 1
            continue
        ids = []
        for corner in (a, b, c):
            key = tuple(q8(x) for x in corner[0])
            if key not in vmap:
                vmap[key] = len(rverts)
                rverts.append(key)
            ids.append(vmap[key])
        if len(set(ids)) < 3:
            continue
        t = mat_tex[m]
        if t >= 0:
            ws, hs = tex_images[t][1], tex_images[t][2]
            us = [corner[1][0] * (1 << ws) for corner in (a, b, c)]
            vs = [corner[1][1] * (1 << hs) for corner in (a, b, c)]
            ou = math.floor(min(us) / (1 << ws)) * (1 << ws)
            ov = math.floor(min(vs) / (1 << hs)) * (1 << hs)
            uv = []
            for u, v in zip(us, vs):
                uv += [max(-32768, min(32767, int(round((u - ou) * 16)))),
                       max(-32768, min(32767, int(round((v - ov) * 16))))]
        else:
            uv = [0] * 6
        light = (a[2] + b[2] + c[2]) / 3
        if m in additive:
            light = 1.0
        lv = max(0, min(LIGHT_LEVELS - 1, int(round(light * (LIGHT_LEVELS - 1)))))
        rtris.append((ids, m, lv, uv, group, far))

    # --- clusters: bin tris by XZ centroid
    def centroid(t):
        p = [rverts[i] for i in t[0]]
        return [sum(v[k] for v in p) / 3 / 256 for k in range(3)]
    bins = {}
    for t in rtris:
        c = centroid(t)
        key = (t[4], t[5], int(c[0] // CLUSTER), int(c[1] // (CLUSTER * 1.5)), int(c[2] // CLUSTER))
        bins.setdefault(key, []).append(t)
    ordered = []
    clusters = []
    cluster_imp = []
    for key in sorted(bins):
        group = bins[key]
        first = len(ordered)
        ordered += group
        pts = [rverts[i] for t in group for i in t[0]]
        mn = [min(p[k] for p in pts) for k in range(3)]
        mx = [max(p[k] for p in pts) for k in range(3)]
        clusters += mn + mx + [first, len(group)]
        cluster_imp.append(key[1] - 1 if key[1] else 255)
    n_planed = sum(1 for t in ordered if t[4] < 2)
    n_bsp_tris = sum(1 for t in ordered if t[4] == 0)
    tri_words = []
    for ids, m, lv, uv, _, _ in ordered:
        if not 0 <= m < 1024:raise ValueError('World material ID exceeds ten bits: '+str(m))
        tri_words += [ids[0], ids[1], ids[2], m | (lv << 10)] + uv

    # --- collision
    ctris = load_collision()
    n_trunk = 0
    for a, b, c, m, inst in scen_corners:      # tree trunks: wall triangles only
        if m not in SCENERY_TRUNKS:
            continue
        pa, pb, pc = a[0], b[0], c[0]
        g = cross(sub(pb, pa), sub(pc, pa))
        if length(g) < 1e-9:
            continue
        gn = norm(g)
        if abs(gn[1]) >= WALKABLE:
            continue
        ctris.append(dict(p=(pa, pb, pc), n=gn, flags=0)); n_trunk += 1
    grid = Grid(ctris, 0.45)
    cverts = []
    cvmap = {}
    ctri_words = []
    for t in ctris:
        ids = []
        for p in t['p']:
            key = tuple(q8(x) for x in p)
            if key not in cvmap:
                cvmap[key] = len(cverts); cverts.append(key)
            ids.append(cvmap[key])
        n = [int(round(x * 4096)) for x in t['n']]
        d = t.get('plane_d8', int(round(dot(t['n'], t['p'][0]) * 256)))  # source plane Q8
        ctri_words += ids + n + [d & 0xffff, (d >> 16) & 0xffff, t['flags'], 0]
    # Runtime cell lists: exact XZ overlap (separating axes) with a 0.3 pad
    # instead of padded bounding boxes; rays walk cells exactly and the
    # actor radius is 0.2, so slanted walls stop filling whole bbox ranges.
    def overlaps(t, cx, cz, pad=0.3):
        x0, z0 = grid.x0 + cx * CELL - pad, grid.z0 + cz * CELL - pad
        x1, z1 = x0 + CELL + 2 * pad, z0 + CELL + 2 * pad
        pts = [(p[0], p[2]) for p in t['p']]
        rect = [(x0, z0), (x1, z0), (x1, z1), (x0, z1)]
        for i in range(3):
            (ax, az), (bx, bz) = pts[i], pts[(i + 1) % 3]
            nx, nz = -(bz - az), bx - ax
            if nx * nx + nz * nz < 1e-12:
                continue
            tp = [nx * x + nz * z for x, z in pts]; rp = [nx * x + nz * z for x, z in rect]
            if max(tp) < min(rp) or max(rp) < min(tp):
                return False
        return True
    cell_start = []
    cell_list = []
    for ci, c in enumerate(grid.cells):
        cell_start.append(len(cell_list))
        cz, cx = divmod(ci, grid.w)
        cell_list += [i for i in c if overlaps(ctris[i], cx, cz)]
    cell_start.append(len(cell_list))

    # --- spawns
    spawns = json.loads((SRC / 'spawns.json').read_text())
    spawn_words = []
    for s in spawns:
        x, y, z = s['position']
        h = floor_height(ctris, grid, x, y + 0.2, z)
        y = h if h is not None else y
        yaw = int(round((math.pi / 2 - s['facing']) / (2 * math.pi) * 65536)) & 0xffff
        spawn_words += [q8(x), q8(y), q8(z), yaw]

    # --- pickups
    kinds = cook_art.PICKUP_KINDS
    pk = json.loads(PICKUPS.read_text())
    pickup_words = []
    for p in pk['placements']:
        name = p['item'].split('\\')[-1]
        name = {'mp_needler': 'needler'}.get(name, name)     # the PC maps' multiplayer needler tag
        if name not in kinds:
            continue
        x, y, z = p['x'] / 128, p['y'] / 128, p['z'] / 128     # the SNES data stores 128 per Halo unit (was / 100: 1.28x off)
        h = floor_height(ctris, grid, x, y + 0.3, z)
        y = h if h is not None else y
        pickup_words += [q8(x), q8(y), q8(z), kinds.index(name) | (min(255, p['period_ticks'] // 30) << 8)]

    # --- navigation graph: spawns + pickups + floor samples
    nodes = []
    def add_node(x, y, z):
        for n in nodes:
            if math.dist(n, (x, y, z)) < 0.9:
                return
        nodes.append((x, y, z))
    for i in range(0, len(spawn_words), 4):
        add_node(spawn_words[i] / 256, spawn_words[i + 1] / 256, spawn_words[i + 2] / 256)
    for i in range(0, len(pickup_words), 4):
        add_node(pickup_words[i] / 256, pickup_words[i + 1] / 256, pickup_words[i + 2] / 256)
    xs = [p[0] for t in ctris for p in t['p']]; zs = [p[2] for t in ctris for p in t['p']]
    ys = [p[1] for t in ctris for p in t['p']]
    probe_top, probe_bottom = NAV_PROBE if NAV_PROBE else (max(ys) + 1.0, min(ys) - 1.0)
    gx = min(xs)
    while gx < max(xs):
        gz = min(zs)
        while gz < max(zs):
            # every walkable layer at this column
            hs = set()
            # sample stacked floors by probing downward from above the map
            probe = probe_top
            last = None
            while probe > probe_bottom:
                h = floor_height(ctris, grid, gx, probe, gz)
                if h is None:
                    break
                if last is None or abs(h - last) > 0.5:
                    # headroom check
                    if not seg_hits_wall(ctris, grid, (gx, h + 0.1, gz), (gx, h + 0.7, gz)):
                        hs.add(round(h, 3))
                last = h
                probe = h - 0.8
            for h in hs:
                add_node(gx, h, gz)
            gz += NAV_STEP
        gx += NAV_STEP
    edges = [[] for _ in nodes]
    for i, a in enumerate(nodes):
        for j, b in enumerate(nodes):
            if i == j:
                continue
            d = math.dist(a, b)
            if d > NAV_EDGE or abs(a[1] - b[1]) > 1.5:
                continue
            if walk_test(ctris, grid, a, b):
                edges[i].append(j)
    # drop isolated nodes (keep indices stable by remapping)
    keep = [i for i in range(len(nodes)) if edges[i] or any(i in e for e in edges)]
    remap = {o: n for n, o in enumerate(keep)}
    nav_nodes = []
    nav_start = []
    nav_list = []
    for o in keep:
        x, y, z = nodes[o]
        nav_nodes += [q8(x), q8(y), q8(z)]
        nav_start.append(len(nav_list))
        nav_list += [remap[j] for j in edges[o] if j in remap]
    nav_start.append(len(nav_list))

    # --- write C
    w = CWriter()
    w.define('WORLD_LIGHT_LEVELS', LIGHT_LEVELS)
    w.array('unsigned short', 'world_palette', [((b >> 3) << 10) | ((g >> 3) << 5) | (r >> 3) for r, g, b in palette])
    w.array('unsigned short', 'world_colormap', [x for row in colormap for x in row])
    # Sky panorama, pre-doubled rows (idx | idx << 8) so a row copy is a plain
    # 16-bit DMA. Column 0 = yaw 0 (+z), clockwise toward +x; 616 px = 360 deg.
    if sky_img is not None:
        slot = {c: sky_slots[i] for i, c in enumerate(sky_cols)}
        sky_words = [slot[c] | (slot[c] << 8) for c in sky_img.getdata()]
        w.define('WORLD_SKY', 1)
        w.define('WORLD_SKY_W', sky_img.width)
        w.define('WORLD_SKY_H', sky_img.height)
        sky_meta = json.loads(SKY_PNG.with_suffix('.json').read_text())
        if [sky_meta['width'], sky_meta['height']] != list(sky_img.size):
            raise ValueError('Sky metadata dimensions do not match source panorama')
        w.define('WORLD_SKY_HORIZON', sky_meta['horizon_row'])
        w.array('unsigned short', 'world_sky', sky_words, 24)
    else:
        w.define('WORLD_SKY', 0)
    w.array('unsigned char', 'world_texels', tex_data, 32)
    w.define('WORLD_TEXTURES', len(tex_images))
    w.define('WORLD_TEX_EWRAM', n_tex_ewram)      # textures copied to EWRAM; the rest are ROM-resident 64x64
    w.array('unsigned char', 'world_tex_rom', tex_rom or [0] * 4096, 32)
    # Water animation frames, pre-tiled to 64x64 in ROM; the renderer points the
    # water material at frame (vblank * rate / 60) % n. One frame: UV scroll.
    if water_mat is not None:
        wfr = []
        ws, hs = tex_images[water_tex][1], tex_images[water_tex][2]
        tw, th = 1 << ws, 1 << hs
        for fi in water_frames:
            idx = water_idx(fi)
            wfr += [idx[(y % th) * tw + (x % tw)] for y in range(64) for x in range(64)]
        w.define('WORLD_WATER_FRAMES', len(water_frames))
        w.define('WORLD_WATER_MAT', water_mat)
        w.define('WORLD_WATER_RATE', water_rate)
        w.define('WORLD_WATER_SOLID', water_solid)
        if len(water_frames) > 1:
            w.array('unsigned char', 'world_water_frames', wfr, 32)
    else:
        w.define('WORLD_WATER_FRAMES', 0)
    w.array('unsigned short', 'world_tex_info', tex_info, comment='offset, wshift, hshift, pad')
    w.define('WORLD_MATERIALS', len(mats))
    w.define('WORLD_MATERIAL_BITS', 10)
    w.array('unsigned char', 'world_materials', mat_rec, comment='texture (255 flat), flags 1 flat 2 fullbright 4 alpha, flat colour, pad')
    w.define('WORLD_VERTS', len(rverts))
    w.array('short', 'world_verts', [c for v in rverts for c in v], 12)
    w.define('WORLD_TRIS', len(ordered))
    w.define('WORLD_PLANED_TRIS', n_planed)       # tris from here on are two-sided scenery (no backface test)
    w.define('WORLD_BSP_TRIS', n_bsp_tris)
    w.array('short', 'world_tris', [x if x < 32768 else x - 65536 for x in tri_words], 10, comment='a,b,c, mat|light<<10, u0,v0,u1,v1,u2,v2 (Q4 texels)')
    w.define('WORLD_CLUSTERS', len(clusters) // 8)
    w.array('short', 'world_clusters', clusters, 8, comment='min xyz, max xyz, first tri, count')
    w.array('unsigned char', 'world_cluster_imp', cluster_imp, comment='foliage impostor owning the cluster (255 none): mesh only while near')
    # Impostors: one cell per foliage model, rendered from its first instance.
    tex_rgba = {}
    for sm in scen_mats:
        t = mat_tex[sm['id']] if sm['id'] < len(mat_tex) else -1
        if t >= 0:
            tex_rgba[sm['id']] = Image.open(BAKED_WORLD / sm['texture']).convert('RGBA')
    cells, dims = [], {}
    for mi, model in enumerate(imp_models):
        k = next(n for n, i in enumerate(scen_insts) if i['model'] == model)
        tris_k = [t for t in scen_corners if t[4] == k]
        img, wu, hu, yb = render_impostor(tris_k, scen_insts[k]['pos'], tex_rgba.get)
        dims[model] = (wu, hu, yb - scen_insts[k]['pos'][1])
        cells.append(img)
        img.resize((IMP_W * 4, IMP_H * 4), Image.NEAREST).save(OUT / ('impostor_%s.png' % model.replace(' ', '_')))
    imp_sheet = []
    for y in range(IMP_H):
        for img in cells:
            px = img.load()
            for x in range(IMP_W):
                r, g, b, a = px[x, y]
                imp_sheet.append(nearest((r, g, b)) if a else 0)
    imp_words = []
    for k in imp_list:
        i = scen_insts[k]
        wu, hu, dy = dims[i['model']]
        x, y, z = i['pos']
        first_c = cluster_imp.index(imp_of[k]) if imp_of[k] in cluster_imp else 0
        imp_words += [q8(x), q8(y + dy), q8(z), q8(wu), q8(hu), imp_models.index(i['model']), SCENERY_NEAR[i['model']], first_c]
    w.define('WORLD_IMPOSTORS', len(imp_list))
    w.define('WORLD_IMP_W', IMP_W)
    w.define('WORLD_IMP_H', IMP_H)
    w.define('WORLD_IMP_SHEET_W', IMP_W * max(1, len(imp_models)))
    w.array('short', 'world_impostors', imp_words or [0] * 8, 8, comment='x, bottom y, z, width, height (Q8), cell, mesh distance (units), first cluster (PVS)')
    w.array('unsigned char', 'world_imp_sheet', imp_sheet or [0], 32)
    imp_rows = []                          # per cell and row: first and end opaque column (draw_billboard skips the rest)
    for img in cells:
        px = img.load()
        for y in range(IMP_H):
            xs = [x for x in range(IMP_W) if px[x, y][3]]
            imp_rows += [min(xs), max(xs) + 1] if xs else [0, 0]
    w.array('unsigned char', 'world_imp_rows', imp_rows or [0, 0], 32)
    w.define('COL_VERTS', len(cverts))
    w.array('short', 'col_verts', [c for v in cverts for c in v], 12)
    w.define('COL_TRIS', len(ctris))
    w.array('short', 'col_tris', [x if x < 32768 else x - 65536 for x in ctri_words], 10, comment='a,b,c, nx,ny,nz (Q12), d lo,hi (Q8), flags, pad')
    # --- cluster PVS per 1x1-unit view cell (tools/pvs_battle_creek.py)
    import pvs_battle_creek as pvs
    ytop = max(p[1] for t in ctris for p in t['p']) + 1.0

    def floors_at(x, z):
        out, y = [], ytop
        while True:
            h = floor_height(ctris, grid, x, y, z)
            if h is None:
                return out
            out.append(h); y = h - 0.6 - STEP
    gw, gh, sets = pvs.compute(rverts, ordered, clusters, floors_at, grid.x0, grid.z0,
                               grid.w * CELL, grid.h * CELL, str(OUT),
                               occluders=n_bsp_tris, two_sided_from=n_planed)
    nclus = len(clusters) // 8
    pw = (nclus + 31) // 32
    pvs_words = []
    for st in sets:
        bits = [0] * pw
        for c in (range(nclus) if st is None else st):
            bits[c >> 5] |= 1 << (c & 31)
        pvs_words += bits
    w.define('PVS_X0', q8(grid.x0))
    w.define('PVS_Z0', q8(grid.z0))
    w.define('PVS_W', gw)
    w.define('PVS_H', gh)
    w.define('PVS_WORDS', pw)
    w.array('unsigned int', 'world_pvs', pvs_words, 8, comment='cluster bitset per 1x1-unit view cell (all set = no data)')
    vis = [len(st) for st in sets if st is not None]
    print('pvs: %d cells, %d with floors, mean %.1f of %d clusters' % (len(sets), len(vis), sum(vis) / max(1, len(vis)), nclus))
    w.define('COL_GRID_X0', q8(grid.x0))
    w.define('COL_GRID_Z0', q8(grid.z0))
    w.define('COL_GRID_W', grid.w)
    w.define('COL_GRID_H', grid.h)
    w.array('unsigned int' if cell_start and max(cell_start) > 65535 else 'unsigned short', 'col_cell_start', cell_start)   # pack_maps re-emits 32-bit
    # Highest point of any tri listed in each cell: rays passing above it skip the cell.
    cell_top = []
    for ci in range(len(cell_start) - 1):
        ys = [p[1] for i in cell_list[cell_start[ci]:cell_start[ci + 1]] for p in ctris[i]['p']]
        cell_top.append(min(32767, int(math.ceil(max(ys) * 256)) + 1) if ys else -32768)
    w.array('short', 'col_cell_top', cell_top)
    w.array('unsigned short', 'col_cell_list', cell_list)
    w.define('WORLD_SPAWNS', len(spawn_words) // 4)
    w.array('short', 'world_spawns', [x if x < 32768 else x - 65536 for x in spawn_words], 8, comment='x,y,z,yaw')
    w.define('WORLD_PICKUPS', len(pickup_words) // 4)
    w.array('short', 'world_pickups', [x if x < 32768 else x - 65536 for x in pickup_words], 8, comment='x,y,z, kind | respawn seconds<<8')
    assert len(keep) < 65535, 'NAV_NODES must stay below 65535 (game.c: u16 nav_prev / bot_path with 0xFFFF = none)'
    w.define('NAV_NODES', len(keep))
    w.array('short', 'nav_nodes', nav_nodes, 12)
    w.array('unsigned short', 'nav_start', nav_start)
    w.array('unsigned short', 'nav_list', nav_list)
    (OUT / 'world_palette.json').write_text(json.dumps(palette))
    (OUT / 'texture_layout.json').write_text(json.dumps([None if t<0 else list(tex_images[t][1:]) for t in mat_tex]))
    # Which entries are unlit sky and where texture colours start (sprite cookers
    # that map into the world palette can skip the sky range).
    (OUT / 'world_palette_meta.json').write_text(json.dumps(dict(sky=sky_slots, tex0=TEX0, saturated=sat_slots, water=water_slots,
                                                               water_solid=water_solid, texl=TEXL, veh_keys=veh_key_slots,protected_fx=protected_fx,
                                                               palette_basis=palette_basis_proof)))
    (OUT / 'world_data.c').write_text('#include "world_data.h"\n' + '\n'.join(w.parts) + '\n')
    (OUT / 'world_data.h').write_text('#pragma once\n' + '\n'.join(w.header) + '\n')
    # debug preview of the palette and textures
    stats = dict(render_verts=len(rverts), render_tris=len(ordered), no_draw_tris=n_skipped, source_tris=len(tris), clusters=len(clusters) // 8,
                 textures=len(tex_images), texel_bytes=len(tex_data), col_tris=len(ctris), col_cells=grid.w * grid.h,
                 col_refs=len(cell_list), spawns=len(spawn_words) // 4, pickups=len(pickup_words) // 4,
                 nav_nodes=len(keep), nav_edges=len(nav_list),
                 scenery_tris=len(ordered) - n_bsp_tris, scenery_two_sided=len(ordered) - n_planed,
                 scenery_clusters=sum(1 for i in range(len(clusters) // 8) if clusters[i * 8 + 6] >= n_bsp_tris),
                 rom_textures=len(tex_images) - n_tex_ewram, trunk_col_tris=n_trunk,
                 impostors=len(imp_list), impostor_models=imp_models,
                 streak_key_colours=len(streak_keys), water_material=water_mat, water_frames=len(water_frames), water_colours=len(water_cols), texture_colours=256 - TEXL)
    (OUT / 'world_stats.json').write_text(json.dumps(stats, indent=2))
    print(json.dumps(stats, indent=2))


if __name__ == '__main__':
    main()
