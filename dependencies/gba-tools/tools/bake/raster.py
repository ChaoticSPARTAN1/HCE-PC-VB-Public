"""Small pure-Python software rasterizer for baking sprites.

Perspective camera (Halo axes: x forward, y left, z up), near clipping, z-buffer,
perspective-correct UV/normal interpolation, nearest texture sampling with
wrap, per-pixel lighting from a key/fill/rim rig plus ambient, additive and
multiply blends for transparent layers. Renders into float buffers that
pixel.py box-filters down to the sprite size.
"""
import math

from materials import Texture

NEAR = 0.004


def normalize(v):
    l = math.sqrt(v[0] * v[0] + v[1] * v[1] + v[2] * v[2]) or 1.0
    return (v[0] / l, v[1] / l, v[2] / l)


def cross(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def dot(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def basis_from_angles(yaw=0.0, pitch=0.0, roll=0.0):
    """Rows (forward, left, up) for Halo-style yaw/pitch/roll in radians."""
    cy, sy, cp, sp, cr, sr = math.cos(yaw), math.sin(yaw), math.cos(pitch), math.sin(pitch), math.cos(roll), math.sin(roll)
    forward = (cy * cp, sy * cp, sp)
    left = (-sy * cr - cy * sp * sr, cy * cr - sy * sp * sr, cp * sr)
    up = cross(forward, left)
    return (forward, left, up)


def look_at(eye, target, up=(0.0, 0.0, 1.0)):
    forward = normalize((target[0] - eye[0], target[1] - eye[1], target[2] - eye[2]))
    left = normalize(cross(up, forward))
    up2 = cross(forward, left)
    return (forward, left, up2)


class Light:
    def __init__(self, direction, color, kind='diffuse'):
        self.dir = normalize(direction)   # direction TOWARD the light
        self.color = color
        self.kind = kind


class Rig:
    """Key / fill / rim / ambient. Colours are 0..1 multipliers of albedo."""

    def __init__(self, key, fill, rim, ambient, spec_power=18.0, spec=0.6, wrap=0.15):
        self.key = key
        self.fill = fill
        self.rim = rim
        self.ambient = ambient
        self.spec_power = spec_power
        self.spec = spec
        self.wrap = wrap


def default_rig(flip=False):
    """Daylight outdoors look: warm key high front-left, cool sky fill, cool rim from behind-right."""
    s = -1.0 if flip else 1.0
    return Rig(key=Light((0.55 * s, 0.6, 0.9), (1.05, 1.0, 0.92)),
               fill=Light((-0.4 * s, -0.5, 0.35), (0.34, 0.40, 0.50)),
               rim=Light((-0.6 * s, 0.3, 0.25), (0.42, 0.50, 0.62)),
               ambient=(0.23, 0.25, 0.30))


class Frame:
    def __init__(self, w, h):
        self.w, self.h = w, h
        n = w * h
        self.r = [0.0] * n
        self.g = [0.0] * n
        self.b = [0.0] * n
        self.a = [0.0] * n
        self.z = [math.inf] * n
        self.nx = [0.0] * n
        self.ny = [0.0] * n
        self.nz = [0.0] * n
        self.key = [0] * n   # team-colour key id per pixel (0 none, 1 light, 2 mid, 3 dark)
        self.e = [0.0] * n   # emission strength 0..1 (self-illumination, unlit bright decals, crystal glow)
        self.m = [0] * n     # meter fill band 1..4 (0 = not a meter texel)


class Camera:
    def __init__(self, eye, basis, fov_v, size, shift=(0.0, 0.0)):
        self.eye = eye
        self.forward, self.left, self.up = basis
        self.fov = fov_v
        self.w, self.h = size
        self.focal = self.h / (2 * math.tan(fov_v / 2))
        self.cx = self.w / 2 + shift[0]
        self.cy = self.h / 2 + shift[1]

    def to_camera(self, p):
        d = (p[0] - self.eye[0], p[1] - self.eye[1], p[2] - self.eye[2])
        return (-dot(d, self.left), -dot(d, self.up), dot(d, self.forward))

    def project(self, c):
        return (c[0] / c[2] * self.focal + self.cx, c[1] / c[2] * self.focal + self.cy)


def _clip_near(poly, near):
    out = []
    n = len(poly)
    for i in range(n):
        a = poly[i]
        b = poly[(i + 1) % n]
        ia, ib = a[2] >= near, b[2] >= near
        if ia:
            out.append(a)
        if ia != ib:
            t = (near - a[2]) / (b[2] - a[2])
            out.append(tuple(a[k] + (b[k] - a[k]) * t for k in range(len(a))))
    return out


ALBEDO_FLOOR = 26.0   # near-black texels become dark gunmetal so shading can still model them


def shade(rig, n, albedo, mat, view):
    """Per-pixel lighting. n is a unit world normal; returns rgb 0..255 floats."""
    if albedo[0] < ALBEDO_FLOOR and albedo[1] < ALBEDO_FLOOR and albedo[2] < ALBEDO_FLOOR:
        albedo = (ALBEDO_FLOOR + albedo[0] * 0.5, ALBEDO_FLOOR + albedo[1] * 0.5, ALBEDO_FLOOR + albedo[2] * 0.5)
    nk = dot(n, rig.key.dir)
    nf = dot(n, rig.fill.dir)
    nr = dot(n, rig.rim.dir)
    w = rig.wrap
    dk = max(0.0, (nk + w) / (1 + w))
    df = max(0.0, (nf + w) / (1 + w))
    facing = max(0.0, -dot(n, view))
    rimf = (1.0 - facing)
    rimf = rimf * rimf * rimf * max(0.0, nr)
    # Blinn specular from the key light
    hx, hy, hz = normalize((rig.key.dir[0] - view[0], rig.key.dir[1] - view[1], rig.key.dir[2] - view[2]))
    nh = max(0.0, n[0] * hx + n[1] * hy + n[2] * hz)
    spec = (nh ** rig.spec_power) * rig.spec * mat['spec'] * 255.0
    em = mat['emissive']
    kc, fc, rc, am = rig.key.color, rig.fill.color, rig.rim.color, rig.ambient
    out = []
    for i in range(3):
        l = am[i] + kc[i] * dk + fc[i] * df + rc[i] * rimf
        out.append(albedo[i] * l + spec * kc[i] + em[i] * 255.0)
    return out


def render(parts, camera, rig, frame=None, cull='back', lit=True, key_lookup=None, source_surface=False):
    """Rasterize parts (dicts with vertices/triangles/material) into a Frame.

    vertices: (x,y,z, nx,ny,nz, u,v, ...) in world space. Material see materials.py.
    key_lookup: optional function(material) -> int team-key id written into frame.key.
    """
    frame = frame or Frame(camera.w, camera.h)
    if source_surface:
        frame.source_surface = bytearray(frame.w * frame.h)
    W, H = frame.w, frame.h
    R, G, B, A, Z = frame.r, frame.g, frame.b, frame.a, frame.z
    NX, NY, NZ, K = frame.nx, frame.ny, frame.nz, frame.key
    E = frame.e
    M = frame.m
    view = camera.forward
    count = 0
    for part in parts:
        mat = part['material']
        tex = mat['texture']
        su, sv = mat['scale']
        ou, ov = mat['offset']
        blend = mat.get('blend')
        atest = mat.get('alpha_test', 0.0)
        two_sided = mat.get('two_sided', False) or cull is None
        tint = mat.get('tint')
        key_id = key_lookup(mat) if key_lookup else 0
        do_light = lit and mat.get('lit', True)
        cam_vertices = []
        for v in part['vertices']:
            c = camera.to_camera(v[:3])
            cam_vertices.append((c[0], c[1], c[2], v[6] * su + ou, v[7] * sv + ov, v[3], v[4], v[5]))
        for tri in part['triangles']:
            poly = [cam_vertices[i] for i in tri]
            if poly[0][2] < NEAR or poly[1][2] < NEAR or poly[2][2] < NEAR:
                poly = _clip_near(poly, NEAR)
                if len(poly) < 3:
                    continue
            pts = [camera.project(p) for p in poly]
            # winding (screen space, y down): positive area = clockwise on screen
            area = 0.0
            for i in range(len(pts)):
                x0, y0 = pts[i]
                x1, y1 = pts[(i + 1) % len(pts)]
                area += x0 * y1 - x1 * y0
            if not two_sided:
                if cull == 'back' and area <= 0:
                    continue
                if cull == 'front' and area >= 0:
                    continue
            flip = area < 0
            for i in range(1, len(poly) - 1):
                a, b, c = poly[0], poly[i], poly[i + 1]
                pa, pb, pc = pts[0], pts[i], pts[i + 1]
                if flip:
                    b, c = c, b
                    pb, pc = pc, pb
                count += _triangle(a, b, c, pa, pb, pc, W, H, R, G, B, A, Z, NX, NY, NZ, K, E, M, tex, blend, atest, tint,
                                   rig, mat, view, do_light, key_id, camera,
                                   getattr(frame, 'source_surface', None))
    return frame, count


REFLECT_GAIN = 0.8


def _reflection_view(camera, x, y):
    """Camera-to-surface direction for the actual perspective fragment."""
    if camera is None:
        raise ValueError('Perspective reflection needs its render camera')
    return normalize(tuple(camera.forward[i] +
                           camera.left[i] * (camera.cx - x - .5) / camera.focal +
                           camera.up[i] * (camera.cy - y - .5) / camera.focal
                           for i in range(3)))


def _reflection_sample(cube, incident, normal):
    projection = 2.0 * dot(incident, normal)
    return cube.sample(tuple(incident[i] - projection * normal[i] for i in range(3)))


def _triangle(a, b, c, pa, pb, pc, W, H, R, G, B, A, Z, NX, NY, NZ, K, E, M, tex, blend, atest, tint, rig, mat, view, do_light, key_id, camera=None, source_surface=None):
    ax, ay = pa; bx, by = pb; cx, cy = pc
    multi = mat.get('multi')
    reflect = mat.get('reflect')
    reflect_cube = mat.get('reflect_cube')
    perspective_reflection = mat.get('perspective_reflection', False)
    reflect_gain = mat.get('reflection_gain', REFLECT_GAIN)
    illum = mat.get('illum')
    if reflect is not None:
        perp, par, env = reflect
    # Unlit transparent overlays (chicago/generic decals such as the fuel rod gun's
    # electronics and ammo display) are co-planar with the lit body underneath:
    # bias their depth so they win the z-test, as the hardware's decal pass does.
    zbias = 0.995 if (not mat.get('lit', True) and blend is None) else 1.0
    glow_mat = bool(mat.get('glass') or mat.get('glow', False))
    meter = mat.get('meter')
    team_mask = mat.get('team_mask')
    team_channel = mat.get('team_channel', 2)
    meter_empty = mat.get('meter_empty')
    mb = mat.get('meter_bands', (64, 128, 192))
    xmin = max(0, int(math.floor(min(ax, bx, cx))))
    xmax = min(W - 1, int(math.ceil(max(ax, bx, cx))))
    ymin = max(0, int(math.floor(min(ay, by, cy))))
    ymax = min(H - 1, int(math.ceil(max(ay, by, cy))))
    if xmin > xmax or ymin > ymax:
        return 0
    den = (bx - ax) * (cy - ay) - (cx - ax) * (by - ay)
    if abs(den) < 1e-9:
        return 0
    inv_den = 1.0 / den
    # edge function coefficients: w0 for vertex a, etc.
    # w0 = ((bx - px)*(cy - py) - (cx - px)*(by - py)) / den
    iza, izb, izc = 1.0 / a[2], 1.0 / b[2], 1.0 / c[2]
    # attributes divided by z
    ua, va = a[3] * iza, a[4] * iza
    ub, vb = b[3] * izb, b[4] * izb
    uc, vc = c[3] * izc, c[4] * izc
    na = (a[5] * iza, a[6] * iza, a[7] * iza)
    nb = (b[5] * izb, b[6] * izb, b[7] * izb)
    nc = (c[5] * izc, c[6] * izc, c[7] * izc)
    tw, th, px = tex.w, tex.h, tex.px
    drawn = 0
    # incremental edge functions
    dw0dx = (by - cy) * inv_den
    dw1dx = (cy - ay) * inv_den
    for y in range(ymin, ymax + 1):
        pyc = y + 0.5
        pxc = xmin + 0.5
        w0 = ((bx - pxc) * (cy - pyc) - (cx - pxc) * (by - pyc)) * inv_den
        w1 = ((cx - pxc) * (ay - pyc) - (ax - pxc) * (cy - pyc)) * inv_den
        row = y * W
        for x in range(xmin, xmax + 1):
            w2 = 1.0 - w0 - w1
            if w0 >= -1e-6 and w1 >= -1e-6 and w2 >= -1e-6:
                iz = w0 * iza + w1 * izb + w2 * izc
                if iz > 0:
                    z = 1.0 / iz * zbias
                    idx = row + x
                    if z < Z[idx]:
                        u = (w0 * ua + w1 * ub + w2 * uc) * z
                        v = (w0 * va + w1 * vb + w2 * vc) * z
                        t = px[(int(v * th) % th) * tw + (int(u * tw) % tw)]
                        alpha = t[3] / 255.0
                        if meter is not None:
                            # meter texel: alpha is the gauge shape mask (alpha-kill below 6, as the
                            # hardware path enables alpha-kill); the colour intensity is the fill
                            # position, quantised into 4 bands by the material's thresholds.
                            if t[3] < 6:
                                w0 += dw0dx; w1 += dw1dx
                                continue
                            tv = t[0] if t[0] >= t[1] and t[0] >= t[2] else (t[1] if t[1] >= t[2] else t[2])
                            band = 1 + (tv > mb[0]) + (tv > mb[1]) + (tv > mb[2])
                            R[idx], G[idx], B[idx] = float(meter_empty[0]), float(meter_empty[1]), float(meter_empty[2])
                            A[idx] = 1.0
                            Z[idx] = z
                            M[idx] = band
                            if source_surface is not None:
                                source_surface[idx] = 0
                            E[idx] = 0.0
                            K[idx] = 0
                            drawn += 1
                            w0 += dw0dx; w1 += dw1dx
                            continue
                        if alpha > atest and alpha > 0.02:
                            nx = (w0 * na[0] + w1 * nb[0] + w2 * nc[0]) * z
                            ny = (w0 * na[1] + w1 * nb[1] + w2 * nc[1]) * z
                            nz = (w0 * na[2] + w1 * nb[2] + w2 * nc[2]) * z
                            l = math.sqrt(nx * nx + ny * ny + nz * nz) or 1.0
                            nx /= l; ny /= l; nz /= l
                            if tint:
                                albedo = (t[0] * tint[0], t[1] * tint[1], t[2] * tint[2])
                            else:
                                albedo = (t[0], t[1], t[2])
                            e = 0.0
                            if do_light:
                                r, g, bb = shade(rig, (nx, ny, nz), albedo, mat, view)
                                if glow_mat:
                                    e = 0.8
                            else:
                                em = mat['emissive']
                                r, g, bb = albedo[0] + em[0] * 255, albedo[1] + em[1] * 255, albedo[2] + em[2] * 255
                                # CE draws unlit (chicago/generic) layers full-bright; bright texels glow
                                lum = max(r, g, bb) * alpha
                                if lum > 140:
                                    e = min(1.0, (lum - 140) / 80.0)
                            if multi is not None:
                                mp = multi.px[(int(v * multi.h) % multi.h) * multi.w + (int(u * multi.w) % multi.w)]
                                if reflect is not None and mp[0]:
                                    rv = _reflection_view(camera, x, y) if perspective_reflection else view
                                    facing = abs(nx * rv[0] + ny * rv[1] + nz * rv[2])
                                    environment = _reflection_sample(reflect_cube, rv, (nx, ny, nz)) if reflect_cube is not None else env
                                    k = mp[0] / 255.0 * 255.0 * reflect_gain
                                    r += (par[0] + (perp[0] - par[0]) * facing) * environment[0] * k
                                    g += (par[1] + (perp[1] - par[1]) * facing) * environment[1] * k
                                    bb += (par[2] + (perp[2] - par[2]) * facing) * environment[2] * k
                                if illum is not None and mp[1]:
                                    # multipurpose green = self-illumination mask (Xbox and PC orders agree)
                                    k = mp[1] / 255.0 * 255.0
                                    r += illum[0] * k; g += illum[1] * k; bb += illum[2] * k
                                    e = max(e, min(1.0, mp[1] / 255.0 * max(illum)))
                            elif reflect is not None:
                                rv = _reflection_view(camera, x, y) if perspective_reflection else view
                                facing = abs(nx * rv[0] + ny * rv[1] + nz * rv[2])
                                environment = _reflection_sample(reflect_cube, rv, (nx, ny, nz)) if reflect_cube is not None else env
                                k = 255.0 * reflect_gain * 0.5
                                r += (par[0] + (perp[0] - par[0]) * facing) * environment[0] * k
                                g += (par[1] + (perp[1] - par[1]) * facing) * environment[1] * k
                                bb += (par[2] + (perp[2] - par[2]) * facing) * environment[2] * k
                            if r > 255: r = 255.0
                            if g > 255: g = 255.0
                            if bb > 255: bb = 255.0
                            if blend is None:
                                if alpha >= 0.999 or A[idx] <= 0.0:
                                    R[idx], G[idx], B[idx] = r, g, bb
                                    A[idx] = max(A[idx], alpha) if alpha < 0.999 else 1.0
                                else:
                                    R[idx] = r * alpha + R[idx] * (1 - alpha)
                                    G[idx] = g * alpha + G[idx] * (1 - alpha)
                                    B[idx] = bb * alpha + B[idx] * (1 - alpha)
                                    A[idx] = alpha + A[idx] * (1 - alpha)
                                Z[idx] = z
                                NX[idx], NY[idx], NZ[idx] = nx, ny, nz
                                kid = key_id
                                if team_mask is not None:
                                    mask = team_mask.px[(int(v * team_mask.h) % team_mask.h) * team_mask.w + (int(u * team_mask.w) % team_mask.w)][team_channel]
                                    if mask >= 128:
                                        lum = (r * 3 + g * 6 + bb) / 10
                                        kid = 1 if lum >= 210 else 2 if lum >= 125 else 3
                                K[idx] = kid
                                E[idx] = e * alpha if alpha < 0.999 else e
                                M[idx] = 0
                            elif blend in ('add', 'add_sign'):
                                R[idx] = min(255.0, R[idx] + r * alpha)
                                G[idx] = min(255.0, G[idx] + g * alpha)
                                B[idx] = min(255.0, B[idx] + bb * alpha)
                                A[idx] = max(A[idx], min(1.0, alpha * (r + g + bb) / 300.0))
                                E[idx] = max(E[idx], min(1.0, alpha * (r + g + bb) / 450.0))
                            elif blend in ('multiply', 'multiply2'):
                                k = 2.0 if blend == 'multiply2' else 1.0
                                R[idx] = min(255.0, R[idx] * r * k / 255.0)
                                G[idx] = min(255.0, G[idx] * g * k / 255.0)
                                B[idx] = min(255.0, B[idx] * bb * k / 255.0)
                            else:  # alpha blend without depth write
                                R[idx] = r * alpha + R[idx] * (1 - alpha)
                                G[idx] = g * alpha + G[idx] * (1 - alpha)
                                B[idx] = bb * alpha + B[idx] * (1 - alpha)
                                A[idx] = alpha + A[idx] * (1 - alpha)
                            if source_surface is not None:
                                source_surface[idx] = (2 if mat.get('palette_anchor_emission',False) else
                                    int(blend is None and mat.get('palette_anchor_surface', False)))
                            drawn += 1
            w0 += dw0dx
            w1 += dw1dx
    return drawn


GLOW_MIN_PEAK = 0.12


GLOW_ENABLED = False   # CE has no bloom: emissive texels are drawn full-bright, nothing is added around them


def glow(frame, radius=8, gain=1.1, spill=0.35, cell=4):
    """Soft additive halo around emissive pixels (frame.e), in place.

    DISABLED by default (GLOW_ENABLED): the game draws self-illumination and additive layers
    at their own texels only; a halo would be invented mass. Kept for explicit opt-in studies.

    Emission-weighted colour is accumulated on a coarse grid (cell px), box-blurred
    twice with the given radius (frame pixels) and added back: onto covered pixels
    fully, and as new opaque halo pixels outside the silhouette where the halo is
    strong (above the spill fraction of the peak).
    """
    if not GLOW_ENABLED:
        frame.glow_total = 0.0
        return frame
    W, H = frame.w, frame.h
    E, R, G, B, A = frame.e, frame.r, frame.g, frame.b, frame.a
    gw, gh = (W + cell - 1) // cell, (H + cell - 1) // cell
    acc = [[0.0, 0.0, 0.0, 0.0] for _ in range(gw * gh)]
    any_e = False
    for i, e in enumerate(E):
        if e > 0.05:
            any_e = True
            a = acc[((i // W) // cell) * gw + (i % W) // cell]
            a[0] += R[i] * e; a[1] += G[i] * e; a[2] += B[i] * e; a[3] += e
    if not any_e:
        return frame
    n2 = float(cell * cell)
    img = [[a[0] / n2, a[1] / n2, a[2] / n2, a[3] / n2] for a in acc]
    r = max(1, int(round(radius / cell)))

    def blur(src):
        tmp = [[0.0] * 4 for _ in range(gw * gh)]
        for y in range(gh):
            row = y * gw
            for x in range(gw):
                x0, x1 = max(0, x - r), min(gw - 1, x + r)
                t = tmp[row + x]
                for xx in range(x0, x1 + 1):
                    sv = src[row + xx]
                    t[0] += sv[0]; t[1] += sv[1]; t[2] += sv[2]; t[3] += sv[3]
                k = 1.0 / (x1 - x0 + 1)
                t[0] *= k; t[1] *= k; t[2] *= k; t[3] *= k
        out = [[0.0] * 4 for _ in range(gw * gh)]
        for x in range(gw):
            for y in range(gh):
                y0, y1 = max(0, y - r), min(gh - 1, y + r)
                o = out[y * gw + x]
                for yy in range(y0, y1 + 1):
                    sv = tmp[yy * gw + x]
                    o[0] += sv[0]; o[1] += sv[1]; o[2] += sv[2]; o[3] += sv[3]
                k = 1.0 / (y1 - y0 + 1)
                o[0] *= k; o[1] *= k; o[2] *= k; o[3] *= k
        return out

    total_e = sum(E)
    halo = blur(blur(img))
    # Normalise against the frame's peak emission, but never below GLOW_MIN_PEAK: a frame whose
    # only emitters are a few dim texels (the shotgun's blue sight dots) must not spill a dark
    # disc of 'halo' pixels around them.
    peak = max(max(h[3] for h in halo), GLOW_MIN_PEAK)
    # saturate the halo colour toward its dominant hue (a white-cored green cell glows green)
    for h in halo:
        if h[3] > 0:
            m = (h[0] + h[1] + h[2]) / 3.0
            h[0] = max(0.0, m + (h[0] - m) * 2.2); h[1] = max(0.0, m + (h[1] - m) * 2.2); h[2] = max(0.0, m + (h[2] - m) * 2.2)
    for i in range(W * H):
        h = halo[((i // W) // cell) * gw + (i % W) // cell]
        if h[3] <= 0.002:
            continue
        k = gain * h[3] / peak
        if A[i] > 0.0:
            R[i] = min(255.0, R[i] + h[0] * k * 2.5)
            G[i] = min(255.0, G[i] + h[1] * k * 2.5)
            B[i] = min(255.0, B[i] + h[2] * k * 2.5)
        elif k > spill:
            f = min(1.0, (k - spill) / (1.0 - spill) + 0.35)
            cr, cg, cb = h[0] * 2.5 * f, h[1] * 2.5 * f, h[2] * 2.5 * f
            if max(cr, cg, cb) < 60.0:
                continue   # too dim to read as glow: never paint a dark matte outside the silhouette
            R[i] = min(255.0, cr + 25 * f)
            G[i] = min(255.0, cg + 25 * f)
            B[i] = min(255.0, cb + 25 * f)
            A[i] = 1.0
    frame.glow_total = total_e
    return frame


def frame_bounds(frame, threshold=0.5):
    xs = ys = None
    x0, y0, x1, y1 = frame.w, frame.h, -1, -1
    A, W = frame.a, frame.w
    for i, a in enumerate(A):
        if a >= threshold:
            x = i % W
            y = i // W
            if x < x0: x0 = x
            if x > x1: x1 = x
            if y < y0: y0 = y
            if y > y1: y1 = y
    if x1 < 0:
        return None
    return (x0, y0, x1 + 1, y1 + 1)
