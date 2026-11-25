#!/usr/bin/env python3
"""One-off edits: scope zoom in the renderer, and small corrections to game code."""
import os

root = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")


def edit(rel, pairs):
    path = os.path.join(root, *rel.split("/"))
    s = open(path).read()
    for old, new in pairs:
        assert old in s, old[:60]
        s = s.replace(old, new)
    open(path, "w").write(s)


edit("engine/src/vbe.c", [
    ("""static fx       cam_x, cam_y, cam_z;
""", """static fx       cam_x, cam_y, cam_z;
static int32_t  zoom_shift;      /* scope: view x and y scaled by 1 << this */
"""),
    ("""        e->x = FX_MUL(dx, right_v[0]) + FX_MUL(dy, right_v[1]) + FX_MUL(dz, right_v[2]);
        e->y = FX_MUL(dx, up_v[0]) + FX_MUL(dy, up_v[1]) + FX_MUL(dz, up_v[2]);
""", """        e->x = (FX_MUL(dx, right_v[0]) + FX_MUL(dy, right_v[1]) + FX_MUL(dz, right_v[2])) << zoom_shift;
        e->y = (FX_MUL(dx, up_v[0]) + FX_MUL(dy, up_v[1]) + FX_MUL(dz, up_v[2])) << zoom_shift;
"""),
    ("""        fx vx = FX_MUL(dx, right_v[0]) + FX_MUL(dy, right_v[1]) + FX_MUL(dz, right_v[2]) + eye_dx;
        fx vy = FX_MUL(dx, up_v[0]) + FX_MUL(dy, up_v[1]) + FX_MUL(dz, up_v[2]);
        fx vz = FX_MUL(dx, fwd_v[0]) + FX_MUL(dy, fwd_v[1]) + FX_MUL(dz, fwd_v[2]);
        int32_t rf, sx, sy;
""", """        fx vx = ((FX_MUL(dx, right_v[0]) + FX_MUL(dy, right_v[1]) + FX_MUL(dz, right_v[2])) << zoom_shift) + eye_dx;
        fx vy = (FX_MUL(dx, up_v[0]) + FX_MUL(dy, up_v[1]) + FX_MUL(dz, up_v[2])) << zoom_shift;
        fx vz = FX_MUL(dx, fwd_v[0]) + FX_MUL(dy, fwd_v[1]) + FX_MUL(dz, fwd_v[2]);
        int32_t rf, sx, sy;
"""),
    ("""    fx vx = FX_MUL(dx, right_v[0]) + FX_MUL(dy, right_v[1]) + FX_MUL(dz, right_v[2]) + eye_dx;
    fx vy = FX_MUL(dx, up_v[0]) + FX_MUL(dy, up_v[1]) + FX_MUL(dz, up_v[2]);
    fx vz = FX_MUL(dx, fwd_v[0]) + FX_MUL(dy, fwd_v[1]) + FX_MUL(dz, fwd_v[2]);
    int32_t rf, sx, base, wpx, hpx, c0, c1, c, ustep, vstep, u;
""", """    fx vx = ((FX_MUL(dx, right_v[0]) + FX_MUL(dy, right_v[1]) + FX_MUL(dz, right_v[2])) << zoom_shift) + eye_dx;
    fx vy = (FX_MUL(dx, up_v[0]) + FX_MUL(dy, up_v[1]) + FX_MUL(dz, up_v[2])) << zoom_shift;
    fx vz = FX_MUL(dx, fwd_v[0]) + FX_MUL(dy, fwd_v[1]) + FX_MUL(dz, fwd_v[2]);
    int32_t rf, sx, base, wpx, hpx, c0, c1, c, ustep, vstep, u;
"""),
    ("""    wpx = MUL_HI(b->width, rf) >> 4;
    hpx = MUL_HI(b->height, rf) >> 4;
""", """    wpx = MUL_HI(b->width << zoom_shift, rf) >> 4;
    hpx = MUL_HI(b->height << zoom_shift, rf) >> 4;
"""),
    ("""    for (i = 0; i < 4; i++) {
        const fx *side = i < 2 ? right_v : up_v;
        fx sign = (i & 1) ? 1 : -1;
        set_plane(i + 1, fwd_v[0] + sign * side[0], fwd_v[1] + sign * side[1],
                  fwd_v[2] + sign * side[2]);
    }
""", """    for (i = 0; i < 4; i++) {
        const fx *side = i < 2 ? right_v : up_v;
        fx sign = (i & 1) ? 1 : -1;
        /* |x| << zoom <= z, so a scope narrows the planes to match. */
        set_plane(i + 1, fwd_v[0] + ((sign * side[0]) << zoom_shift),
                  fwd_v[1] + ((sign * side[1]) << zoom_shift),
                  fwd_v[2] + ((sign * side[2]) << zoom_shift));
    }
"""),
    ("""    cam_x = camera->x;
""", """    zoom_shift = camera->zoom_shift;
    cam_x = camera->x;
"""),
    ("""    render_eye(left, camera->eye_half);
    render_eye(right, -camera->eye_half);
""", """    render_eye(left, camera->eye_half << zoom_shift);
    render_eye(right, -(camera->eye_half << zoom_shift));
"""),
    ("""    eye_x = cam_x - FX_MUL(dx, right_v[0]);
    eye_y = cam_y - FX_MUL(dx, right_v[1]);
    eye_z = cam_z - FX_MUL(dx, right_v[2]);
""", """    eye_x = cam_x - FX_MUL(dx >> zoom_shift, right_v[0]);
    eye_y = cam_y - FX_MUL(dx >> zoom_shift, right_v[1]);
    eye_z = cam_z - FX_MUL(dx >> zoom_shift, right_v[2]);
"""),
])

edit("engine/include/vbe.h", [
    ("""    fx      eye_half;   /* half the interocular distance */
""", """    fx      eye_half;   /* half the interocular distance */
    int32_t zoom_shift; /* 0 normal, 1 for 2x, 2 for 4x */
"""),
])

edit("engine/host/host_main.c", [])

edit("game/sim.c", [
    ("""#include "game.h"

#define ZONE_RADIUS""", """#include <string.h>

#include "game.h"

#define ZONE_RADIUS"""),
    ("""        sim_damage(i, attacker, damage - (int)((int64_t)0 + (damage * (d >> 8)) / (radius >> 8)), 100);
""", """        sim_damage(i, attacker, damage - damage * (d >> 8) / (radius >> 8), 100);
"""),
    ("""        vy = a->y + (9 << 12) * 16 / 16 - from[1];
""", """        vy = a->y + 58982 - from[1];   /* chest height */
"""),
    ("GRENADE_SPEED_T, FRAG_DAMAGE", "GRENADE_SPEED, FRAG_DAMAGE"),
    ("GRENADE_SPEED_T, MINE_DAMAGE", "GRENADE_SPEED, MINE_DAMAGE"),
    ("""void sim_hitscan(int shooter""", """void sim_hitscan(int shooter"""),
])

edit("game/game.h", [
    ("""    uint8_t humans, team_of[MAX_ACTORS];
""", """    uint8_t humans, team_of[MAX_ACTORS];
    uint8_t aim_assist, sidearm_auto;
"""),
    ("""extern const uint8_t   *const art_guns[];/* [weapon * 3 + frame] */
""", """extern const uint32_t  *const art_guns[];/* [weapon * 3 + frame] */
"""),
    ("""void     sim_effect(fx x, fx y, fx z, int kind);
""", """void     sim_effect(fx x, fx y, fx z, int kind);
void     sim_hitscan(int shooter, const fx from[3], const fx aim[3], const weapon_def *w,
                     int attacker);
void     sim_launch(int owner, int kind, const fx from[3], const fx dir[3], fx speed, int damage,
                    fx splash, int life);
"""),
])

edit("game/vehicle.c", [
    ("""void sim_hitscan(int shooter, const fx from[3], const fx aim[3], const weapon_def *w, int attacker);
void sim_launch(int owner, int kind, const fx from[3], const fx dir[3], fx speed, int damage,
                fx splash, int life);

""", ""),
])

edit("tools/gen_mechanics.py", [
    ("""("SIDEARM",  0,  22, 100, 0.28, 12,  48, 1.4, 0.7, 1,  0, 0.0, 60, 2),""",
     """("SIDEARM",  0,  22, 100, 0.28, 12,  48, 1.4, 0.7, 1,  0, 0.0, 60, 2),"""),
    ("""("LONGSHOT", 0,  85, 120, 0.72,  5,  20, 2.4, 0.0, 1,  0, 0.0, 90, 5),""",
     """("LONGSHOT", 0,  85, 120, 0.72,  5,  20, 2.4, 0.0, 1,  0, 0.0, 90, 4),"""),
    ("""("RAILPIN",  5, 125,  90, 1.40,  4,  12, 2.8, 0.0, 1,  0, 0.0, 90, 3),""",
     """("RAILPIN",  5, 125,  90, 1.40,  4,  12, 2.8, 0.0, 1,  0, 0.0, 90, 2),"""),
])
print("patched")
