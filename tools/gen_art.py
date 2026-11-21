#!/usr/bin/env python3
"""Draw all of Ironlight's art from original box models and write build/gen/art.c.

Nothing here reads an image: every sprite is rendered from the models below, so
the characters, vehicles, weapons and font are this game's own designs.
"""
import math
import os

import numpy as np

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
OUT = os.path.join(ROOT, "build", "gen")

# A box: centre x, y, z, half-size x, y, z, tone 1..3. y is up, +z faces forward.


def trooper(pose):
    """Squat engineer: wide body, tall crest, one round lamp eye, heavy boots."""
    swing = {0: 0.0, 1: 0.32, 2: -0.32, 3: 0.0, 4: 0.0}[pose]
    arm = 0.34 if pose == 3 else 0.12
    return [
        (-0.2, 0.2, swing, 0.14, 0.2, 0.2, 1),            # boots and legs
        (0.2, 0.2, -swing, 0.14, 0.2, 0.2, 1),
        (-0.2, 0.55, swing * 0.5, 0.11, 0.2, 0.12, 2),
        (0.2, 0.55, -swing * 0.5, 0.11, 0.2, 0.12, 2),
        (0, 0.95, 0, 0.36, 0.3, 0.24, 2),                 # barrel body
        (0, 0.95, -0.3, 0.26, 0.26, 0.1, 1),              # tool pack
        (0, 1.02, 0.25, 0.2, 0.12, 0.03, 3),              # chest plate
        (-0.45, 1.0, arm, 0.09, 0.24, 0.1, 2),            # arms
        (0.45, 1.0, arm, 0.09, 0.24, 0.1, 2),
        (0, 1.4, 0, 0.2, 0.16, 0.2, 2),                   # head
        (0, 1.42, 0.2, 0.08, 0.08, 0.03, 3),              # the lamp eye
        (0, 1.66, -0.04, 0.04, 0.12, 0.2, 3),             # crest
        (0.32, 1.02, 0.42, 0.05, 0.05, 0.26, 3),          # carried tool-gun
    ]


FALLEN = [
    (0, 0.16, 0, 0.5, 0.15, 0.3, 2),
    (0.7, 0.14, 0, 0.2, 0.13, 0.2, 2),
    (-0.7, 0.12, 0.1, 0.25, 0.1, 0.12, 1),
    (0.05, 0.28, 0, 0.2, 0.04, 0.16, 3),
]

VEHICLES = [
    # Rover: open buggy with a roll hoop and a rear gun.
    [(0, 0.55, 0, 0.75, 0.22, 1.4, 2), (0, 0.8, 0.9, 0.7, 0.12, 0.45, 3),
     (-0.85, 0.32, 0.9, 0.16, 0.32, 0.32, 1), (0.85, 0.32, 0.9, 0.16, 0.32, 0.32, 1),
     (-0.85, 0.32, -0.9, 0.16, 0.32, 0.32, 1), (0.85, 0.32, -0.9, 0.16, 0.32, 0.32, 1),
     (0, 1.2, -0.1, 0.72, 0.06, 0.06, 3), (0, 1.25, -0.8, 0.08, 0.32, 0.08, 3)],
    # Skimmer: a low wedge on a single ground-effect skirt.
    [(0, 0.5, 0.2, 0.42, 0.14, 1.0, 2), (0, 0.72, -0.2, 0.26, 0.14, 0.42, 3),
     (0, 0.28, 0, 0.6, 0.07, 0.9, 1), (0.5, 0.5, -0.7, 0.14, 0.09, 0.3, 3),
     (-0.5, 0.5, -0.7, 0.14, 0.09, 0.3, 3)],
    # Crawler: squared-off tracked hull with a slab turret.
    [(0, 0.55, 0, 1.15, 0.32, 1.7, 2), (-1.25, 0.38, 0, 0.26, 0.38, 1.8, 1),
     (1.25, 0.38, 0, 0.26, 0.38, 1.8, 1), (0, 1.12, -0.1, 0.72, 0.26, 0.82, 3),
     (0, 1.18, 1.25, 0.1, 0.1, 0.72, 3)],
    # Kite: a flat delta with two upright fins.
    [(0, 0.8, 0.3, 0.3, 0.17, 1.1, 2), (0, 0.72, -0.35, 1.5, 0.06, 0.55, 3),
     (-1.15, 1.0, -0.6, 0.05, 0.3, 0.3, 2), (1.15, 1.0, -0.6, 0.05, 0.3, 0.3, 2),
     (0, 1.02, 0.5, 0.17, 0.1, 0.32, 3)],
    # Sentry: a gun on a four-legged base.
    [(0, 0.2, 0, 0.72, 0.1, 0.72, 1), (0, 0.65, 0, 0.14, 0.45, 0.14, 2),
     (0, 1.2, 0.2, 0.26, 0.2, 0.46, 3), (0, 1.22, 0.92, 0.05, 0.05, 0.42, 3),
     (0.34, 1.22, 0.2, 0.08, 0.18, 0.2, 2), (-0.34, 1.22, 0.2, 0.08, 0.18, 0.2, 2)],
]


def gun_model(index):
    """Ten first-person weapons, built so each has its own silhouette."""
    # (x, y, z, hx, hy, hz, tone); +z points into the screen, the grip is near.
    grip = (0, -0.3, -0.6, 0.09, 0.2, 0.1, 1)
    guns = [
        [(0, 0, 0, 0.1, 0.11, 0.55, 2), (0, 0.12, 0.05, 0.07, 0.03, 0.45, 3), grip],
        [(0, 0, 0.1, 0.11, 0.13, 0.85, 2), (0, 0.15, 0, 0.05, 0.03, 0.55, 3),
         (0, -0.27, 0.15, 0.08, 0.17, 0.16, 1), grip],
        [(0, 0, 0.25, 0.08, 0.09, 1.25, 2), (0, 0.2, 0.05, 0.09, 0.09, 0.42, 3),
         (0, -0.1, -0.35, 0.09, 0.09, 0.4, 1), grip],
        [(0.09, 0, 0.2, 0.07, 0.08, 0.9, 2), (-0.09, 0, 0.2, 0.07, 0.08, 0.9, 2),
         (0, -0.15, 0.05, 0.13, 0.07, 0.42, 3), grip],
        [(0, 0.05, 0.2, 0.23, 0.23, 1.15, 2), (0, 0.32, 0.1, 0.05, 0.06, 0.32, 3),
         (0, 0.05, 1.3, 0.28, 0.28, 0.1, 3), grip],
        [(0, 0.05, 0.1, 0.27, 0.27, 0.42, 2), (0, 0.05, 0.75, 0.13, 0.13, 0.45, 3),
         (0, 0.05, 1.15, 0.2, 0.2, 0.06, 1), grip],
        [(0, 0, 0.1, 0.11, 0.11, 0.8, 2), (0, 0.15, 0.1, 0.03, 0.05, 0.8, 3),
         (0, -0.15, 0.1, 0.03, 0.05, 0.8, 3), (0, 0, 0.95, 0.07, 0.07, 0.15, 3), grip],
        [(0, 0, 0.15, 0.1, 0.1, 0.8, 2), (0, -0.25, 0.05, 0.2, 0.15, 0.32, 3),
         (0, 0, 1.0, 0.16, 0.16, 0.08, 1), grip],
        [(-0.1, 0, 0.3, 0.04, 0.09, 1.3, 3), (0.1, 0, 0.3, 0.04, 0.09, 1.3, 3),
         (0, 0, -0.1, 0.14, 0.12, 0.42, 2), grip],
        [(-0.12, 0.09, 0.15, 0.1, 0.1, 0.75, 2), (0.12, 0.09, 0.15, 0.1, 0.1, 0.75, 2),
         (-0.12, -0.12, 0.15, 0.1, 0.1, 0.75, 2), (0.12, -0.12, 0.15, 0.1, 0.1, 0.75, 2),
         (0, 0, -0.5, 0.16, 0.16, 0.2, 3), grip],
    ]
    return guns[index]


def render(boxes, yaw, width, height, world_w, world_h, pitch=0.0, ground=True):
    """Orthographic render with a z-buffer. Returns pixels 0 (clear) to 3."""
    image = np.zeros((height, width), dtype=np.uint8)
    depth = np.full((height, width), -1e9)
    cy, sy = math.cos(yaw), math.sin(yaw)
    cp, sp = math.cos(pitch), math.sin(pitch)
    light = (0.35, 0.8, 0.5)
    for (bx, by, bz, hx, hy, hz, tone) in boxes:
        faces = []
        for axis, sign in ((0, 1), (0, -1), (1, 1), (1, -1), (2, 1), (2, -1)):
            n = [0, 0, 0]
            n[axis] = sign
            faces.append((axis, sign, n))
        for axis, sign, n in faces:
            lit = n[0] * light[0] + n[1] * light[1] + n[2] * light[2]
            shade = max(1, min(3, tone + (1 if lit > 0.4 else -1 if lit < -0.2 else 0)))
            u_axis, v_axis = [a for a in range(3) if a != axis]
            size = (hx, hy, hz)
            steps_u = max(2, int(size[u_axis] * 2 * width / world_w * 2.2))
            steps_v = max(2, int(size[v_axis] * 2 * height / world_h * 2.2))
            for iu in range(steps_u + 1):
                for iv in range(steps_v + 1):
                    p = [bx, by, bz]
                    p[axis] += sign * size[axis]
                    p[u_axis] += (iu / steps_u * 2 - 1) * size[u_axis]
                    p[v_axis] += (iv / steps_v * 2 - 1) * size[v_axis]
                    x = p[0] * cy + p[2] * sy
                    z = -p[0] * sy + p[2] * cy
                    y = p[1] * cp - z * sp
                    z = p[1] * sp + z * cp
                    px = int((x / world_w + 0.5) * width)
                    py = int((1 - y / world_h) * height)
                    if 0 <= px < width and 0 <= py < height and z > depth[py, px]:
                        depth[py, px] = z
                        image[py, px] = shade
    return image


def sprite_c(name, image):
    """Column runs: top row, length, pixels; a zero length ends each column."""
    h, w = image.shape
    offsets, data = [], []
    for x in range(w):
        offsets.append(len(data))
        y = 0
        while y < h:
            if image[y, x] == 0:
                y += 1
                continue
            start = y
            while y < h and image[y, x]:
                y += 1
            data += [start, y - start] + [int(v) for v in image[start:y, x]]
        data += [0, 0]
    text = "static const uint16_t %s_c[%d] = {%s};\n" % (name, w, ",".join(map(str, offsets)))
    text += "static const uint8_t %s_d[%d] = {%s};\n" % (name, len(data), ",".join(map(str, data)))
    return text, "{ %d, %d, %s_c, %s_d }" % (w, h, name, name)


def icon(kind):
    """Pickups: weapons as small bars with a marker; supplies as simple shapes."""
    if kind < 10:
        return [(0, 0.3, 0, 0.5, 0.1, 0.12, 2), (-0.2, 0.15, 0, 0.08, 0.12, 0.1, 1),
                (0.1 + kind * 0.03, 0.45, 0, 0.06 + kind * 0.02, 0.05, 0.08, 3)]
    if kind == 10:
        return [(0, 0.25, 0, 0.2, 0.2, 0.2, 3), (0, 0.5, 0, 0.06, 0.06, 0.06, 2)]
    if kind == 11:
        return [(0, 0.12, 0, 0.34, 0.08, 0.34, 2), (0, 0.24, 0, 0.1, 0.05, 0.1, 3)]
    if kind == 12:
        return [(0, 0.3, 0, 0.32, 0.1, 0.1, 3), (0, 0.3, 0, 0.1, 0.32, 0.1, 3)]
    return [(0, 0.3, 0, 0.3, 0.3, 0.3, 3), (0, 0.3, 0, 0.14, 0.14, 0.34, 1)]


def effect_images():
    """Spark, explosion, projectile and beacon pole, drawn directly."""
    yy, xx = np.mgrid[0:16, 0:16]
    r = np.hypot(xx - 7.5, yy - 7.5)
    spark = np.where((np.abs(xx - 7.5) < 1.2) | (np.abs(yy - 7.5) < 1.2), 3, 0) * (r < 7)
    spark = spark.astype(np.uint8)
    yy, xx = np.mgrid[0:32, 0:32]
    r = np.hypot(xx - 15.5, yy - 15.5) + 2.2 * np.sin(np.arctan2(yy - 15.5, xx - 15.5) * 7)
    boom = np.where(r < 7, 3, np.where(r < 11, 2, np.where(r < 15, 1, 0))).astype(np.uint8)
    yy, xx = np.mgrid[0:8, 0:8]
    orb = np.where(np.hypot(xx - 3.5, yy - 3.5) < 3.6, 3, 0).astype(np.uint8)
    pole = np.zeros((48, 12), dtype=np.uint8)
    pole[:, 5:7] = 2
    pole[2:14, 1:11] = 3
    pole[6:10, 3:9] = 1
    return [spark, boom, orb, pole]


FONT = {
    " ": "00000", "!": "005f00", "-": "0808080808", "/": "6010080403", ".": "0060600000",
    "%": "2313086462",
    ",": "0080600000", ":": "0036360000", ">": "4122140800", "'": "0003000000",
    "0": "3e5149453e", "1": "00427f4000", "2": "4261514946", "3": "2141454b31",
    "4": "1814127f10", "5": "2745454539", "6": "3c4a494930", "7": "0171090503",
    "8": "3649494936", "9": "064949291e",
    "A": "7e1111117e", "B": "7f49494936", "C": "3e41414122", "D": "7f4141221c",
    "E": "7f49494941", "F": "7f09090901", "G": "3e4149497a", "H": "7f0808087f",
    "I": "00417f4100", "J": "2040413f01", "K": "7f08142241", "L": "7f40404040",
    "M": "7f020c027f", "N": "7f0408107f", "O": "3e4141413e", "P": "7f09090906",
    "Q": "3e4151215e", "R": "7f09192946", "S": "4649494931", "T": "01017f0101",
    "U": "3f4040403f", "V": "1f2040201f", "W": "3f4038403f", "X": "6314081463",
    "Y": "0708700807", "Z": "6151494543",
}


def font_c():
    out = []
    for code in range(32, 96):
        text = FONT.get(chr(code), "0000000000").ljust(10, "0")[:10]
        out += [int(text[i:i + 2], 16) for i in range(0, 10, 2)]
    return "const uint8_t art_font[%d] = {%s};\n" % (len(out), ",".join(map(str, out)))


def gun_words(image, x0, y0, compact=False):
    """Pack occupied words and their positions in each weapon column."""
    h, w = image.shape
    out = [0]
    columns = 0
    for x in range(w):
        words = {}
        for y in range(h):
            row = y + y0
            if image[y, x] and 0 <= row < 224:
                word = row >> 4
                shift = (row & 15) * 2
                value, mask = words.get(word, (0, 0))
                words[word] = (value | (int(image[y, x]) << shift), mask | (3 << shift))
        if words:
            columns += 1
            if compact:
                occupied = sum(1 << word for word in words)
                out.append((x + x0) | (occupied << 16))
                out.extend(words[word][0] for word in sorted(words))
            else:
                out.append((x + x0) | (len(words) << 16))
                for word in sorted(words):
                    out += [word, words[word][0], words[word][1]]
    out[0] = columns
    return out


def gun_image(index, frame):
    """A three-quarter view from behind the right shoulder."""
    model = [(x, y + 0.62, z, hx, hy, hz, t) for (x, y, z, hx, hy, hz, t) in gun_model(index)]
    image = render(model, math.radians(-24), 150, 110, 1.9, 1.4, pitch=math.radians(14))
    if frame == 1:
        yy, xx = np.mgrid[0:110, 0:150]
        flash = np.hypot(xx - 112, (yy - 28) * 1.3)
        image = np.where((flash < 11) & (image == 0), 3, image).astype(np.uint8)
    return image


def main():
    os.makedirs(OUT, exist_ok=True)
    parts = ['/* Generated by tools/gen_art.py. All art is drawn from original models. */\n',
             '#include "game.h"\n\n', font_c()]
    table = []
    for pose in range(5):
        for view in range(5):
            yaw = math.radians(view * 45)
            model = FALLEN if pose == 4 else trooper(pose)
            size = (48, 16) if pose == 4 else (32, 48)
            world = (2.0, 0.75) if pose == 4 else (1.5, 2.1)
            image = render(model, yaw, size[0], size[1], world[0], world[1])
            text, entry = sprite_c("tr%d" % (pose * 5 + view), image)
            parts.append(text)
            table.append(entry)
    parts.append("const vbe_sprite art_trooper[25] = {%s};\n" % ",".join(table))

    table = []
    for kind, model in enumerate(VEHICLES):
        for view in range(5):
            image = render(model, math.radians(view * 45), 64, 48, 5.0, 3.0)
            text, entry = sprite_c("ve%d" % (kind * 5 + view), image)
            parts.append(text)
            table.append(entry)
    parts.append("const vbe_sprite art_vehicles[25] = {%s};\n" % ",".join(table))

    table = []
    for kind in range(14):
        image = render(icon(kind), math.radians(35), 24, 16, 1.3, 0.85)
        text, entry = sprite_c("it%d" % kind, image)
        parts.append(text)
        table.append(entry)
    parts.append("const vbe_sprite art_items[14] = {%s};\n" % ",".join(table))

    table = []
    for i, image in enumerate(effect_images()):
        text, entry = sprite_c("fx%d" % i, image)
        parts.append(text)
        table.append(entry)
    parts.append("const vbe_sprite art_effects[4] = {%s};\n" % ",".join(table))

    names = []
    for weapon in range(10):
        for frame in range(3):
            x0, y0 = 210, 116 + (50 if frame == 2 else -5 if frame == 1 else 0)
            words = gun_words(gun_image(weapon, frame), x0, y0)
            name = "gun%d" % (weapon * 3 + frame)
            parts.append("static const uint32_t %s[%d] = {%s};\n" % (
                name, len(words), ",".join("0x%x" % w for w in words)))
            names.append(name)
    parts.append("const uint32_t *const art_guns[30] = {%s};\n" % ",".join(names))
    with open(os.path.join(OUT, "art.c"), "w") as f:
        f.write("".join(parts))
    print("art written")


if __name__ == "__main__":
    main()
