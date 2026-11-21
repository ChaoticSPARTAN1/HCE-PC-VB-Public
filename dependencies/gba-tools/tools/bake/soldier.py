"""Original armoured soldier for the world sprites: a jointed rig with original
low-poly armour geometry authored per bone.

Design (deliberately not a Mjolnir/Spartan likeness): low, wide, tapered helmet
shell with a horizontal gold slit visor, dark brow ridge, chin guard, flared
neck guard and a small crest sensor; high collar; narrow segmented chest plate
over a dark segmented undersuit; angular tapered pauldrons; flat backpack with
a metal fitting; hip, thigh and shin plates; neutral grey forearm and knee
plates; heavy boots with soles. Team-colour plates carry the exact keys
#FF00FF (light) / #C000C0 (mid) / #800080 (dark).

The rig uses the bone NAMES and parenting of a standard 'bip01' biped so the
owned disc's multiplayer biped animation channels can drive it (rotations and
root translation only); every vertex here is original. Bone-local convention:
x runs along the bone toward its child, y is the bone's front, z its left.
"""
import math

import halo
from materials import solid_material

KEY_LIGHT = solid_material((255, 0, 255), spec=0.35, key=1)
KEY_MID = solid_material((192, 0, 192), spec=0.35, key=2)
KEY_DARK = solid_material((128, 0, 128), spec=0.35, key=3)
SUIT = solid_material((54, 60, 52), spec=0.14)
SUIT_DARK = solid_material((38, 42, 38), spec=0.1)
SUIT_RIB = solid_material((46, 50, 46), spec=0.12)
BOOT = solid_material((42, 42, 46), spec=0.22)
SOLE = solid_material((26, 26, 28), spec=0.1)
GLOVE = solid_material((46, 46, 50), spec=0.18)
GLOVE_PLATE = solid_material((78, 82, 88), spec=0.45)
PACK = solid_material((72, 76, 72), spec=0.2)
PACK_DARK = solid_material((56, 60, 56), spec=0.2)
METAL = solid_material((118, 122, 126), spec=0.6)
PLATE = solid_material((98, 102, 108), spec=0.5)
PLATE_EDGE = solid_material((64, 68, 74), spec=0.4)
VISOR = solid_material((228, 166, 44), spec=0.95, emissive=(0.10, 0.06, 0.0))
LAMP = solid_material((120, 200, 255), spec=0.3, emissive=(0.25, 0.4, 0.5))

H = 0.62   # standing height in world units (~1.9 m)

# bone lengths (world units) matching the owned animation rig so the hands land on the weapons
LEN = dict(pelvis=0.037, spine=0.074, spine1=0.086, neck=0.017, head=0.10, clavicle=0.03,
           upperarm=0.109, forearm=0.114, hand=0.07, thigh=0.172, calf=0.156, foot=0.068)

IDENT4 = ((1, 0, 0, 0), (0, 1, 0, 0), (0, 0, 1, 0), (0, 0, 0, 1))


# ------------------------------------------------------------ primitives
def _emit(verts, faces, material):
    out_v = []
    tris = []
    for idx, n in faces:
        base = len(out_v)
        for i in idx:
            c = verts[i]
            out_v.append((c[0], c[1], c[2], n[0], n[1], n[2], 0.0, 0.0, 0, -1, 32767))
        for k in range(1, len(idx) - 1):
            tris.append((base, base + k, base + k + 1))
    return dict(vertices=out_v, triangles=tris, material=material)


def _norm(v):
    l = math.sqrt(v[0] ** 2 + v[1] ** 2 + v[2] ** 2) or 1.0
    return (v[0] / l, v[1] / l, v[2] / l)


def _face_normal(a, b, c):
    u = (b[0] - a[0], b[1] - a[1], b[2] - a[2])
    v = (c[0] - a[0], c[1] - a[1], c[2] - a[2])
    return _norm((u[1] * v[2] - u[2] * v[1], u[2] * v[0] - u[0] * v[2], u[0] * v[1] - u[1] * v[0]))


def box(size, center, material, taper=1.0, taper_axis=0, shear=(0.0, 0.0)):
    """Box; `taper` scales the +taper_axis end's cross-section; `shear` offsets that end in the other two axes."""
    sx, sy, sz = size
    cx, cy, cz = center
    hs = [sx / 2, sy / 2, sz / 2]
    corners = []
    for i in range(8):
        s = [1 if i & 1 else -1, 1 if i & 2 else -1, 1 if i & 4 else -1]
        p = [hs[k] * s[k] for k in range(3)]
        if s[taper_axis] > 0:
            others = [k for k in range(3) if k != taper_axis]
            for j, k in enumerate(others):
                p[k] = p[k] * taper + shear[j]
        corners.append((cx + p[0], cy + p[1], cz + p[2]))
    quads = [(0, 2, 3, 1), (4, 5, 7, 6), (0, 1, 5, 4), (2, 6, 7, 3), (0, 4, 6, 2), (1, 3, 7, 5)]
    faces = []
    for q in quads:
        n = _face_normal(corners[q[0]], corners[q[1]], corners[q[2]])
        faces.append((q, n))
    return _emit(corners, faces, material)


def prism(radius, x0, x1, material, sides=8, r1=None, offset=(0.0, 0.0), caps=True, smooth=True, squash=1.0):
    """Cylinder/cone along x from x0 to x1 (radius r0 -> r1), cross-section scaled by `squash` in z."""
    r1 = radius if r1 is None else r1
    ring0 = []
    ring1 = []
    for i in range(sides):
        a = (i + 0.5) * 2 * math.pi / sides
        cy, cz = math.cos(a), math.sin(a) * squash
        ring0.append((x0, offset[0] + radius * cy, offset[1] + radius * cz))
        ring1.append((x0 + (x1 - x0), offset[0] + r1 * cy, offset[1] + r1 * cz))
    verts = []
    tris = []
    for i in range(sides):
        j = (i + 1) % sides
        quad = [ring0[i], ring0[j], ring1[j], ring1[i]]
        base = len(verts)
        for p in quad:
            if smooth:
                n = _norm((0.0, p[1] - offset[0], (p[2] - offset[1]) / (squash * squash)))
            else:
                n = _face_normal(quad[0], quad[1], quad[2])
            verts.append((p[0], p[1], p[2], n[0], n[1], n[2], 0.0, 0.0, 0, -1, 32767))
        tris.append((base, base + 1, base + 2))
        tris.append((base, base + 2, base + 3))
    if caps:
        for ring, n in ((ring0, (-1.0, 0.0, 0.0)), (ring1, (1.0, 0.0, 0.0))):
            base = len(verts)
            pts = ring if n[0] > 0 else ring[::-1]
            for p in pts:
                verts.append((p[0], p[1], p[2], n[0], n[1], n[2], 0.0, 0.0, 0, -1, 32767))
            for k in range(1, sides - 1):
                tris.append((base, base + k, base + k + 1))
    return dict(vertices=verts, triangles=tris, material=material)


def transform_part4(part, m):
    out = []
    for v in part['vertices']:
        p = halo.transform_point(m, v[:3])
        n = halo.transform_vector(m, v[3:6])
        out.append(p + n + v[6:])
    return dict(part, vertices=out)


def rot_z4(a):
    c, s = math.cos(a), math.sin(a)
    return ((c, -s, 0, 0), (s, c, 0, 0), (0, 0, 1, 0), (0, 0, 0, 1))


def translate4(t):
    return ((1, 0, 0, t[0]), (0, 1, 0, t[1]), (0, 0, 1, t[2]), (0, 0, 0, 1))


# legacy helpers kept for bake_soldier.py
def rot_z(a):
    c, s = math.cos(a), math.sin(a)
    return ((c, -s, 0), (s, c, 0), (0, 0, 1))


def transform_part(part, rot, pos):
    m = tuple(tuple(rot[i]) + (pos[i],) for i in range(3)) + ((0, 0, 0, 1),)
    return transform_part4(part, m)


# ------------------------------------------------------------ per-bone geometry
def _pelvis(side_sign=1):
    L = LEN['pelvis']
    p = []
    p.append(box((0.085, 0.105, 0.125), (0.0, 0.0, 0.0), SUIT))                       # hips
    p.append(box((0.03, 0.115, 0.135), (0.03, 0.0, 0.0), KEY_DARK, taper=0.92))        # belt band
    p.append(box((0.05, 0.03, 0.06), (-0.02, 0.055, 0.0), SUIT_DARK, taper=0.8))       # groin plate
    for s in (1, -1):
        p.append(box((0.07, 0.07, 0.03), (0.0, 0.02, 0.07 * s), KEY_MID, taper=0.75, taper_axis=0))  # hip plates
    p.append(box((0.04, 0.02, 0.08), (0.0, -0.06, 0.0), PACK_DARK))                    # rear pouch
    return p


def _spine():
    L = LEN['spine']
    p = []
    p.append(prism(0.052, 0.0, L + 0.01, SUIT, sides=10, squash=1.15))                 # abdomen
    for i in range(3):                                                                 # segmented ab plates
        p.append(box((0.016, 0.02, 0.07), (0.012 + i * 0.024, 0.055, 0.0), SUIT_RIB if i % 2 else SUIT_DARK, taper=0.9))
    return p


def _spine1():
    L = LEN['spine1']
    p = []
    p.append(box((L + 0.02, 0.12, 0.17), (L / 2 + 0.005, 0.0, 0.0), SUIT, taper=1.08))     # ribcage
    # chest plate: three stacked segments, narrow, tapered toward the collar
    p.append(box((0.045, 0.03, 0.105), (0.065, 0.068, 0.0), KEY_LIGHT, taper=0.86))
    p.append(box((0.03, 0.028, 0.095), (0.028, 0.066, 0.0), KEY_MID, taper=0.9))
    p.append(box((0.012, 0.02, 0.12), (0.045, 0.062, 0.0), PLATE_EDGE))                 # plate seam
    p.append(box((0.025, 0.02, 0.07), (0.03, 0.078, 0.0), SUIT_DARK, taper=0.8))         # sternum vent
    # high collar
    p.append(box((0.03, 0.09, 0.12), (L + 0.015, 0.0, 0.0), SUIT_DARK, taper=0.85))
    # back plate + flat pack with fitting
    p.append(box((0.08, 0.025, 0.15), (0.045, -0.065, 0.0), KEY_MID, taper=0.9))
    p.append(box((0.085, 0.045, 0.12), (0.04, -0.1, 0.0), PACK, taper=0.9))
    p.append(box((0.03, 0.02, 0.05), (0.06, -0.13, 0.0), METAL))
    p.append(box((0.045, 0.02, 0.02), (0.02, -0.13, 0.04), PACK_DARK))
    p.append(box((0.045, 0.02, 0.02), (0.02, -0.13, -0.04), PACK_DARK))
    return p


def _neck():
    return [prism(0.024, -0.005, LEN['neck'] + 0.012, SUIT_DARK, sides=8)]


def _head():
    p = []
    # helmet shell: low, wide, tapering to a flat crown
    p.append(box((0.105, 0.115, 0.125), (0.055, 0.004, 0.0), KEY_LIGHT, taper=0.72))
    p.append(box((0.03, 0.05, 0.08), (0.11, 0.0, 0.0), KEY_MID, taper=0.8))                  # crown ridge
    p.append(box((0.028, 0.02, 0.035), (0.125, 0.01, 0.0), METAL))                          # crest sensor
    p.append(box((0.035, 0.022, 0.095), (0.055, 0.06, 0.0), VISOR))                          # slit visor
    p.append(box((0.02, 0.03, 0.115), (0.082, 0.053, 0.0), KEY_DARK, taper=0.9))             # brow ridge
    p.append(box((0.03, 0.03, 0.085), (0.02, 0.055, 0.0), SUIT_DARK, taper=0.8))             # chin guard
    p.append(box((0.03, 0.035, 0.125), (0.005, -0.045, 0.0), KEY_DARK, taper=1.25, taper_axis=1))   # flared neck guard
    for s in (1, -1):
        p.append(box((0.03, 0.03, 0.012), (0.045, 0.0, 0.066 * s), METAL))                   # ear pods
    p.append(box((0.012, 0.012, 0.012), (0.09, 0.062, 0.03), LAMP))                          # helmet lamp
    return p


def _clavicle():
    return [box((LEN['clavicle'] + 0.02, 0.05, 0.05), (LEN['clavicle'] / 2, 0.0, 0.0), SUIT)]


def _upperarm():
    L = LEN['upperarm']
    p = []
    p.append(prism(0.027, 0.015, L + 0.005, SUIT, sides=8, r1=0.024))
    p.append(box((0.06, 0.08, 0.082), (0.028, 0.0, 0.0), KEY_MID, taper=0.7))        # angular pauldron
    p.append(box((0.012, 0.07, 0.07), (0.062, 0.0, 0.0), PLATE_EDGE, taper=0.85))    # pauldron rim
    p.append(prism(0.03, 0.07, 0.085, KEY_DARK, sides=8, smooth=False))             # bicep band
    return p


def _forearm():
    L = LEN['forearm']
    p = []
    p.append(prism(0.024, 0.0, L, SUIT_DARK, sides=8, r1=0.021))
    p.append(box((0.075, 0.052, 0.052), (0.058, 0.0, 0.0), PLATE, taper=0.82))       # forearm plate
    p.append(box((0.012, 0.056, 0.056), (0.022, 0.0, 0.0), PLATE_EDGE))              # plate rim
    p.append(prism(0.026, 0.095, L + 0.005, GLOVE, sides=8, smooth=False))          # cuff
    return p


def _hand():
    L = LEN['hand']
    p = []
    p.append(box((0.065, 0.028, 0.042), (0.03, 0.0, 0.0), GLOVE, taper=0.85))
    p.append(box((0.035, 0.008, 0.038), (0.02, 0.0, 0.021), GLOVE_PLATE))             # knuckle plate
    return p


def _thigh():
    L = LEN['thigh']
    p = []
    p.append(prism(0.04, 0.0, L + 0.01, SUIT, sides=9, r1=0.034, squash=1.05))
    p.append(box((0.1, 0.035, 0.08), (0.075, 0.036, 0.0), KEY_MID, taper=0.78))     # thigh plate
    p.append(box((0.012, 0.04, 0.085), (0.03, 0.035, 0.0), PLATE_EDGE))              # plate rim
    p.append(box((0.06, 0.03, 0.03), (0.09, -0.012, 0.045), PACK_DARK))              # side pouch
    p.append(prism(0.042, 0.135, 0.15, SUIT_DARK, sides=9, smooth=False))            # knee strap
    return p


def _calf():
    L = LEN['calf']
    p = []
    p.append(prism(0.034, 0.0, L, SUIT_DARK, sides=9, r1=0.028))
    p.append(box((0.045, 0.04, 0.06), (0.015, 0.03, 0.0), PLATE, taper=0.8))         # knee plate
    p.append(box((0.095, 0.03, 0.062), (0.085, 0.034, 0.0), KEY_DARK, taper=0.85))   # shin plate
    p.append(box((0.012, 0.034, 0.066), (0.045, 0.033, 0.0), PLATE_EDGE))            # shin rim
    return p


def _foot():
    p = []
    p.append(box((0.055, 0.14, 0.062), (0.035, 0.035, 0.0), BOOT, taper=0.9, taper_axis=1))     # boot
    p.append(box((0.012, 0.15, 0.066), (0.064, 0.035, 0.0), SOLE))                               # sole
    p.append(box((0.03, 0.035, 0.05), (0.025, 0.09, 0.0), PLATE_EDGE, taper=0.7, taper_axis=1))  # toe cap
    p.append(box((0.035, 0.03, 0.055), (0.02, -0.02, 0.0), SUIT_DARK))                           # ankle cuff
    return p


BONE_GEOMETRY = {
    'bip01 pelvis': _pelvis, 'bip01 spine': _spine, 'bip01 spine1': _spine1, 'bip01 neck': _neck,
    'bip01 head': _head, 'bip01 l clavicle': _clavicle, 'bip01 r clavicle': _clavicle,
    'bip01 l upperarm': _upperarm, 'bip01 r upperarm': _upperarm, 'bip01 l forearm': _forearm,
    'bip01 r forearm': _forearm, 'bip01 l hand': _hand, 'bip01 r hand': _hand,
    'bip01 l thigh': _thigh, 'bip01 r thigh': _thigh, 'bip01 l calf': _calf, 'bip01 r calf': _calf,
    'bip01 l foot': _foot, 'bip01 r foot': _foot,
}
_CACHE = {}


def bone_parts(name):
    if name not in _CACHE:
        _CACHE[name] = BONE_GEOMETRY[name]()
    return _CACHE[name]


def build_from_rig(world):
    """Parts for a posed rig: world = {bone name: 4x4 world matrix}."""
    parts = []
    for name, m in world.items():
        if name in BONE_GEOMETRY:
            for part in bone_parts(name):
                parts.append(transform_part4(part, m))
    return parts


# ------------------------------------------------------------ animation driver
class Driver:
    """Drives the rig with the owned disc's multiplayer biped animation channels."""

    def __init__(self, cache):
        self.cache = cache
        self.graph = cache.tag('antr', 'characters\\cyborg\\cyborg')
        self.nodes = cache.graph_nodes(self.graph)
        self.names = [n['name'] for n in self.nodes]
        self._clips = {}

    def clip(self, name):
        if name not in self._clips:
            self._clips[name] = self.cache.clip(self.graph, name)
        return self._clips[name]

    def has_clip(self, name):
        try:
            self.clip(name)
            return True
        except (KeyError, ValueError):
            return False

    def has_clip_any(self, name):
        """True for base, overlay or replacement clips."""
        try:
            self.replacement(name)
            return True
        except (KeyError, ValueError):
            return self.has_clip(name)

    def replacement(self, name):
        """Type-2 'replacement' animation (the biped melee clips): same per-frame record layout
        as an overlay, but the flagged node channels REPLACE the base pose's. Read locally
        (halo.Cache.clip rejects type 2) into a halo.Overlay carrier."""
        if name in self._clips:
            return self._clips[name]
        import struct
        c = self.cache
        kf = c.fields('ModelAnimationsAnimation')
        rows = [a for a in c.block(self.graph.address + c.fields('ModelAnimations')['animations'],
                                   'ModelAnimationsAnimation', 512) if c.string(a) == name]
        if len(rows) != 1:
            raise KeyError('clip %r missing or ambiguous' % name)
        a = rows[0]
        anim = {k: struct.unpack('<H', c.read(a + kf[k], 2))[0] for k in
                ('type', 'frame count', 'frame size', 'node count', 'flags')}
        if anim['flags'] & 1 or anim['type'] not in (1, 2):
            raise ValueError('clip %r is not an uncompressed overlay/replacement' % name)
        for k in ('node rotation flag data', 'node transform flag data', 'node scale flag data'):
            anim[k] = struct.unpack('<2I', c.read(a + kf[k], 8))
        size, _, _, pointer, _ = struct.unpack('<5I', c.read(a + kf['frame data'], 20))
        ov = halo.Overlay(name, anim, c.read(pointer, size))
        ov.replacement = anim['type'] == 2
        self._clips[name] = ov
        return ov

    def pose_replaced(self, base_name, base_frame, repl_name, repl_frame, tweaks=None, ground=True):
        """Base clip pose with a replacement (or overlay) clip applied on top."""
        base = self.clip(base_name)
        channels = list(base.frame(base_frame))
        ov = self.replacement(repl_name)
        rf = ov.frame(repl_frame)
        if getattr(ov, 'replacement', False):
            for node, (q, t, sc) in rf.items():
                bq, bt, bs = channels[node]
                channels[node] = (q if q is not None else bq, t if t is not None else bt, sc if sc is not None else bs)
        else:
            channels = halo.apply_overlay(channels, rf)
        return self._finish(channels, tweaks, ground)

    def pose(self, clip_name, frame, tweaks=None, ground=True):
        """World matrices per bone. tweaks: {bone: (axis, radians)} extra local rotations
        (axis in the bone's local frame) composed onto the source channel."""
        clip = self.clip(clip_name)
        channels = list(clip.frame(frame))
        return self._finish(channels, tweaks, ground)

    def _finish(self, channels, tweaks, ground):
        if tweaks:
            for bone, (axis, ang) in tweaks.items():
                i = self.names.index(bone)
                q, t, s = channels[i]
                channels[i] = (_qmul(q, _qaxis(axis, ang)), t, s)
        mats = halo.hierarchy(self.nodes, channels)
        world = dict(zip(self.names, mats))
        if ground:
            world = _ground(world)
        return world


def _qaxis(axis, ang):
    a = _norm(axis)
    s = math.sin(ang / 2)
    return (a[0] * s, a[1] * s, a[2] * s, math.cos(ang / 2))


def _qmul(a, b):
    """Quaternion product a*b (xyzw): rotate by b in a's local frame, then a."""
    ax, ay, az, aw = a
    bx, by, bz, bw = b
    return (aw * bx + ax * bw + ay * bz - az * by,
            aw * by - ax * bz + ay * bw + az * bx,
            aw * bz + ax * by - ay * bx + az * bw,
            aw * bw - ax * bx - ay * by - az * bz)


def _ground(world):
    """Drop the pose so the lowest sole sits on z = 0 (feet are 0.068 below their joint)."""
    lo = min(m[2][3] + min(0.0, m[2][0] * (LEN['foot'] + 0.01)) for n, m in world.items() if 'foot' in n)
    lo = min(lo, min(m[2][3] for m in world.values()) )
    shift = -lo
    return {n: (m[0], m[1], (m[2][0], m[2][1], m[2][2], m[2][3] + shift), m[3]) for n, m in world.items()}


# ------------------------------------------------------------ legacy API (bake_soldier.py)
_DRIVER = None


def build(pose='idle', phase=0.0):
    """Posed parts for the old 5-row sheet, driven by the source rifle-class clips."""
    global _DRIVER
    if _DRIVER is None:
        _DRIVER = Driver(halo.Cache('beavercreek'))
    d = _DRIVER
    if pose == 'walk_a':
        world = d.pose('stand rifle move-front', 0)
    elif pose == 'walk_b':
        world = d.pose('stand rifle move-front', 10)
    elif pose == 'fire':
        world = d.pose('stand rifle idle', 0, FIRE_TWEAKS['rifle'])
    elif pose == 'dead':
        world = d.pose('stand landing-dead', d.clip('stand landing-dead').count - 1)
    else:
        world = d.pose('stand rifle idle', 0)
    return build_from_rig(world)


# Fire poses for weapon classes whose source fire clips are overlays: raise the arms
# from the idle hold toward the aim line and lean the spine back a touch.
FIRE_TWEAKS = {
    'rifle': {'bip01 spine1': ((0, 0, 1), 0.12), 'bip01 r upperarm': ((0, 0, 1), -0.18),
              'bip01 l upperarm': ((0, 0, 1), -0.12), 'bip01 head': ((0, 0, 1), 0.08)},
    'pistol': {'bip01 spine1': ((0, 0, 1), 0.1), 'bip01 r upperarm': ((0, 0, 1), -0.2),
               'bip01 r forearm': ((0, 0, 1), 0.15), 'bip01 head': ((0, 0, 1), 0.06)},
    # shoulder-fired cannon: recoil rocks the torso back, the launcher stays on the shoulder
    'cannon': {'bip01 spine1': ((0, 0, 1), 0.16), 'bip01 spine': ((0, 0, 1), 0.06), 'bip01 head': ((0, 0, 1), 0.1)},
    # hip-held flamethrower: brace forward, the weapon stays low
    'flame': {'bip01 spine1': ((0, 0, 1), -0.08), 'bip01 r upperarm': ((0, 0, 1), -0.06),
              'bip01 l upperarm': ((0, 0, 1), -0.06)},
}
