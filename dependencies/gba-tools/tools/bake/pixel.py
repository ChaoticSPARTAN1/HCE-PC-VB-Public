"""Downsampling, edge treatment and palette quantisation for baked sprites.

All output pixels are either fully transparent or fully opaque (the art
contract forbids partial alpha). Quantisation is a weighted median cut over the
opaque pixels of one or more images so a set (idle+fire, a whole sheet) shares
one palette. Reserved colours (team keys) pass through untouched.
"""
import math

from PIL import Image

TEAM_KEYS = {1: (255, 0, 255), 2: (192, 0, 192), 3: (128, 0, 128)}


def downsample(frame, factor, threshold=0.5, edge_darken=0.0, outline=None, key_threshold=0.0):
    """Box-filter a raster Frame by an integer factor into an RGBA image.

    Colour is coverage-weighted so edges keep the object's colour. Pixels with
    coverage >= threshold become opaque. edge_darken (0..1) darkens opaque
    pixels that border transparency; outline=(r,g,b) adds a 1px outline instead.
    Returns (image, key_map) where key_map lists the dominant team-key id per pixel.
    """
    W, H = frame.w, frame.h
    w, h = W // factor, H // factor
    out = Image.new('RGBA', (w, h), (0, 0, 0, 0))
    px = out.load()
    keys = [0] * (w * h)
    R, G, B, A, K = frame.r, frame.g, frame.b, frame.a, frame.key
    n2 = factor * factor
    for y in range(h):
        for x in range(w):
            sr = sg = sb = sa = 0.0
            kc = {}
            for yy in range(y * factor, y * factor + factor):
                base = yy * W + x * factor
                for i in range(base, base + factor):
                    a = A[i]
                    if a > 0:
                        sr += R[i] * a; sg += G[i] * a; sb += B[i] * a; sa += a
                        k = K[i]
                        if k:
                            kc[k] = kc.get(k, 0) + 1
            cov = sa / n2
            if cov >= threshold and sa > 0:
                r = min(255, max(0, int(round(sr / sa))))
                g = min(255, max(0, int(round(sg / sa))))
                b = min(255, max(0, int(round(sb / sa))))
                px[x, y] = (r, g, b, 255)
                if kc and sum(kc.values()) >= sa * key_threshold:
                    keys[y * w + x] = max(kc, key=kc.get)
    if edge_darken > 0 or outline:
        out = treat_edges(out, edge_darken, outline)
    return out, keys


def outer_transparency(image):
    """Set of transparent pixels connected to the image border (not interior holes)."""
    w, h = image.size
    src = image.load()
    seen = set()
    stack = [(x, y) for x in range(w) for y in (0, h - 1) if src[x, y][3] == 0]
    stack += [(x, y) for y in range(h) for x in (0, w - 1) if src[x, y][3] == 0]
    while stack:
        x, y = stack.pop()
        if (x, y) in seen:
            continue
        seen.add((x, y))
        for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
            xx, yy = x + dx, y + dy
            if 0 <= xx < w and 0 <= yy < h and (xx, yy) not in seen and src[xx, yy][3] == 0:
                stack.append((xx, yy))
    return seen


def treat_edges(image, edge_darken=0.0, outline=None, outer_only=True):
    """Edge darkening / outline on the OUTER silhouette only by default: interior alpha
    holes (iron-sight cut-outs, gaps between fingers) are left untouched."""
    w, h = image.size
    src = image.load()
    res = image.copy()
    dst = res.load()
    outer = outer_transparency(image) if outer_only else None

    def is_open(xx, yy):
        if not (0 <= xx < w and 0 <= yy < h):
            return True
        if src[xx, yy][3]:
            return False
        return outer is None or (xx, yy) in outer
    for y in range(h):
        for x in range(w):
            p = src[x, y]
            if p[3] == 0:
                if outline and (outer is None or (x, y) in outer):
                    for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                        xx, yy = x + dx, y + dy
                        if 0 <= xx < w and 0 <= yy < h and src[xx, yy][3]:
                            dst[x, y] = tuple(outline) + (255,)
                            break
                continue
            if edge_darken > 0:
                border = False
                for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                    if is_open(x + dx, y + dy):
                        border = True
                        break
                if border:
                    f = 1.0 - edge_darken
                    dst[x, y] = (int(p[0] * f), int(p[1] * f), int(p[2] * f), 255)
    return res


def band_map(frame, factor, image):
    """Dominant meter band (1..4) per output pixel of a downsampled image, 0 elsewhere."""
    W = frame.w
    w, h = image.size
    px = image.load()
    out = [0] * (w * h)
    Mb, A = frame.m, frame.a
    for y in range(h):
        for x in range(w):
            if px[x, y][3] == 0:
                continue
            counts = {}
            for yy in range(y * factor, y * factor + factor):
                base = yy * W + x * factor
                for i in range(base, base + factor):
                    b = Mb[i]
                    if b and A[i] > 0:
                        counts[b] = counts.get(b, 0) + 1
            if counts and sum(counts.values()) * 2 >= factor * factor:
                out[y * w + x] = max(counts, key=counts.get)
    return out


def band_image(bands, size):
    """RGBA image: red = band id (1..4), alpha 255 on meter pixels, transparent elsewhere."""
    im = Image.new('RGBA', size, (0, 0, 0, 0))
    px = im.load()
    w, h = size
    for i, b in enumerate(bands):
        if b:
            px[i % w, i // w] = (b, 0, 0, 255)
    return im


# ---------------------------------------------------------------- palettes
def _median_cut(colours, count):
    """colours: {rgb: weight}. Returns a list of representative rgb tuples (<= count)."""
    items = list(colours.items())
    if len(items) <= count:
        return [c for c, _ in items]
    boxes = [items]
    while len(boxes) < count:
        # split the box with the largest weighted spread
        best = None
        best_score = -1
        for bi, box in enumerate(boxes):
            if len(box) < 2:
                continue
            spread = 0
            for ch in range(3):
                vals = [c[ch] for c, _ in box]
                spread = max(spread, max(vals) - min(vals))
            score = spread * math.sqrt(sum(wt for _, wt in box))
            if score > best_score:
                best_score = score
                best = bi
        if best is None:
            break
        box = boxes.pop(best)
        ch = max(range(3), key=lambda k: max(c[k] for c, _ in box) - min(c[k] for c, _ in box))
        box.sort(key=lambda it: it[0][ch])
        total = sum(wt for _, wt in box)
        acc = 0
        cut = 1
        for i, (_, wt) in enumerate(box):
            acc += wt
            if acc >= total / 2:
                cut = max(1, min(len(box) - 1, i + 1))
                break
        boxes.append(box[:cut])
        boxes.append(box[cut:])
    pal = []
    for box in boxes:
        tw = sum(wt for _, wt in box)
        pal.append(tuple(int(round(sum(c[k] * wt for c, wt in box) / tw)) for k in range(3)))
    return pal


def _refine(colours, pal, rounds=4):
    """A few k-means rounds on the weighted colour set."""
    for _ in range(rounds):
        sums = [[0.0, 0.0, 0.0, 0.0] for _ in pal]
        for c, wt in colours.items():
            i = nearest(pal, c)
            s = sums[i]
            s[0] += c[0] * wt; s[1] += c[1] * wt; s[2] += c[2] * wt; s[3] += wt
        new = []
        for p, s in zip(pal, sums):
            if s[3] > 0:
                new.append((int(round(s[0] / s[3])), int(round(s[1] / s[3])), int(round(s[2] / s[3]))))
            else:
                new.append(p)
        pal = new
    return pal


def nearest(pal, c):
    best = 0
    bd = 1e18
    r, g, b = c
    for i, p in enumerate(pal):
        dr = p[0] - r; dg = p[1] - g; db = p[2] - b
        d = dr * dr * 3 + dg * dg * 4 + db * db * 2
        if d < bd:
            bd = d
            best = i
    return best


def build_palette(images, count, reserved=(), key_maps=None, weight_boost=None):
    """Shared palette (<= count colours incl. reserved) from the opaque pixels of images."""
    colours = {}
    for idx, im in enumerate(images):
        keys = key_maps[idx] if key_maps else None
        w, h = im.size
        data = im.getdata()
        for i, p in enumerate(data):
            if p[3] == 0:
                continue
            if keys and keys[i]:
                continue
            c = (p[0], p[1], p[2])
            colours[c] = colours.get(c, 0) + 1
    if weight_boost:
        for c in list(colours):
            colours[c] *= weight_boost(c)
    reserved = [tuple(r) for r in reserved]
    free = count - len(reserved)
    if free <= 0:
        return reserved
    pal = _median_cut(colours, free)
    pal = _refine(colours, pal)
    # dedupe
    seen = set(reserved)
    out = list(reserved)
    for p in pal:
        if p not in seen:
            seen.add(p)
            out.append(p)
    return out


def apply_palette(image, pal, key_map=None):
    """Snap every opaque pixel to the palette (team-key pixels become their exact key colour)."""
    w, h = image.size
    out = Image.new('RGBA', (w, h), (0, 0, 0, 0))
    src = image.load()
    dst = out.load()
    cache = {}
    # Reserved armor colors are identifiers, not available weapon/visor colors.
    # An explicit mask must preserve exactly its source coverage after reduction.
    plain_pal = [c for c in pal if c not in TEAM_KEYS.values()] if key_map is not None else pal
    for y in range(h):
        for x in range(w):
            p = src[x, y]
            if p[3] == 0:
                continue
            if key_map and key_map[y * w + x]:
                dst[x, y] = TEAM_KEYS[key_map[y * w + x]] + (255,)
                continue
            c = (p[0], p[1], p[2])
            q = cache.get(c)
            if q is None:
                if not plain_pal:raise ValueError('A masked sprite has no non-armor palette colors')
                q = plain_pal[nearest(plain_pal, c)]
                cache[c] = q
            dst[x, y] = q + (255,)
    return out


def saturation_weight(c, boost=4.0):
    """Weight boost for saturated/bright colours so small emissive details (coils,
    fuel cells, crystals) keep a palette entry against large neutral areas."""
    mx, mn = max(c), min(c)
    sat = (mx - mn) / (mx or 1)
    return 1.0 + boost * sat * sat * (mx / 255.0)


def quantise(images, count, reserved=(), key_maps=None, boost=4.0):
    pal = build_palette(images, count, reserved, key_maps,
                        weight_boost=(lambda c: saturation_weight(c, boost)) if boost else None)
    return [apply_palette(im, pal, key_maps[i] if key_maps else None) for i, im in enumerate(images)], pal


def opaque_colours(image):
    return {p[:3] for p in image.getdata() if p[3] == 255}


def box_resize(image, size):
    """Box-filter resize of an RGBA image keeping coverage-weighted colour, then binarise alpha."""
    im = image.convert('RGBA')
    w, h = size
    # premultiply, resize with BOX, un-premultiply
    r, g, b, a = im.split()
    pm = Image.merge('RGBA', (Image.eval(r, lambda v: v), g, b, a))
    px = pm.load()
    for y in range(im.height):
        for x in range(im.width):
            p = px[x, y]
            al = p[3] / 255.0
            px[x, y] = (int(p[0] * al), int(p[1] * al), int(p[2] * al), p[3])
    small = pm.resize(size, Image.Resampling.BOX)
    out = Image.new('RGBA', size, (0, 0, 0, 0))
    sp = small.load()
    op = out.load()
    for y in range(h):
        for x in range(w):
            p = sp[x, y]
            if p[3] >= 128:
                al = p[3] / 255.0
                op[x, y] = (min(255, int(p[0] / al)), min(255, int(p[1] / al)), min(255, int(p[2] / al)), 255)
    return out


def grade(image, gamma=1.0, gain=1.0, lift=0, saturation=1.0):
    """Simple colour grade on opaque pixels (gamma, gain, lift, saturation)."""
    out = image.copy()
    px = out.load()
    w, h = out.size
    inv = 1.0 / gamma
    for y in range(h):
        for x in range(w):
            p = px[x, y]
            if p[3] == 0:
                continue
            r, g, b = (min(255.0, max(0.0, (((c / 255.0) ** inv) * gain * 255.0 + lift))) for c in p[:3])
            if saturation != 1.0:
                l = 0.3 * r + 0.59 * g + 0.11 * b
                r = l + (r - l) * saturation
                g = l + (g - l) * saturation
                b = l + (b - l) * saturation
            px[x, y] = (int(min(255, max(0, r))), int(min(255, max(0, g))), int(min(255, max(0, b))), 255)
    return out


def save(image, path):
    path.parent.mkdir(parents=True, exist_ok=True)
    image.save(path, optimize=True)
