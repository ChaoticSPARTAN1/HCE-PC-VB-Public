/* Arena data and everything that asks "what's solid here?". */
#include "game.h"
#include <stddef.h>

extern const uint8_t arena_pack[];
#ifdef HALO_IMPORT
extern const uint8_t halo_ring_pack[];
static vbe_level ring_level;
#ifdef HALO_DISTANT_RING
extern const uint8_t halo_distant_ring[], halo_distant_ring_end[];
static vbe_level distant_ring_level;
#endif
static arena_head pc_rules_head;
static void collision_load_impact_materials(void);

typedef struct {
    uint32_t spawns, items, vehicles, beacons, zones, race_checkpoints, race_vehicles;
    uint32_t off_spawns, off_items, off_vehicles, off_beacons, off_zones,
             off_oddball, off_race_checkpoints, off_race_vehicles;
} pc_rules_data;
#endif

#define CELL_SHIFT 19 /* 8 m cells in 16.16 */

game_state game;
arena_view arena;

int world_arena_count(void)
{
    return (int)((const uint32_t *)arena_pack)[1];
}

const char *world_arena_title(int index)
{
    const uint32_t *table = (const uint32_t *)arena_pack;

    return ((const arena_head *)(arena_pack + table[2 + index]))->title;
}

#ifdef HALO_IMPORT
static const arena_head *world_arena_head(int index)
{
    const uint32_t *table = (const uint32_t *)arena_pack;

    return (const arena_head *)(arena_pack + table[2 + index]);
}

static int has_source_rules(const arena_head *h)
{
    return h->off_bsp >= offsetof(arena_head, off_pc_rules) + sizeof(h->off_pc_rules);
}

static const pc_rules_data *world_pc_rules(const arena_head *h)
{
    return has_source_rules(h) && h->off_pc_rules ?
        (const pc_rules_data *)((const uint8_t *)h + h->off_pc_rules) : 0;
}

int world_default_source_rules(int index)
{
    const arena_head *h = world_arena_head(index);

    return has_source_rules(h) && h->source_rules == SOURCE_PC ? SOURCE_PC : SOURCE_XBOX;
}

int world_supports_pc_rules(int index)
{
    return world_default_source_rules(index) == SOURCE_PC || world_pc_rules(world_arena_head(index));
}

unsigned world_vehicle_mode(int rule)
{
    return rule == RULE_BEACON ? 0x20u : rule == RULE_ZONE ? 0x40u :
           rule == RULE_ODDBALL ? 0x80u : rule == RULE_SLAYER ? 0x10u : 0;
}

static int has_race(const arena_head *h)
{
    return h->off_bsp >= offsetof(arena_head, off_race_vehicles) + sizeof(h->off_race_vehicles) &&
        h->race_checkpoints > 1 && h->race_checkpoints <= 32;
}

int world_supports_rule(int index, int rule)
{
    const uint32_t *table = (const uint32_t *)arena_pack;
    const arena_head *h = (const arena_head *)(arena_pack + table[2 + index]);

    return rule != RULE_RACE || has_race(h);
}

int world_has_vehicle_selection(int index, int rule, int source_rules, int selection)
{
    const arena_head *h = world_arena_head(index);
    const pc_rules_data *pc = source_rules == SOURCE_PC ? world_pc_rules(h) : 0;
    const vehicle_point *p;
    unsigned i, count, mask = world_vehicle_mode(rule);

    if (selection == VEHICLES_OFF) return 0;
    if (rule == RULE_RACE) return pc ? pc->race_vehicles != 0 : has_race(h) && h->race_vehicles;
    p = pc ? (const vehicle_point *)((const uint8_t *)pc + pc->off_vehicles) :
        (const vehicle_point *)((const uint8_t *)h + h->off_vehicles);
    count = pc ? pc->vehicles : h->vehicles;
    for (i = 0; i < count; ++i) {
        unsigned flags = selection == VEHICLES_SOURCE_DEFAULT ? p[i].team : p[i].kind;

        if (flags & mask) return 1;
    }
    return 0;
}

int world_has_edition_vehicles(int index, int rule, int source_rules)
{
    return world_has_vehicle_selection(index, rule, source_rules, VEHICLES_ALL_ALLOWED);
}

int world_has_vehicles(int index, int rule)
{
    return world_has_edition_vehicles(index, rule, world_default_source_rules(index));
}

int world_in_hill(const zone_point *hill, const actor *a)
{
    const nav_point *outline = arena.hill_vertices + hill->first;
    fx center_y = a->y + ACTOR_HEIGHT / 2;
    unsigned i;

    if (center_y < hill->bottom || center_y > hill->top) return 0;
    for (i = 0; i < hill->count; ++i) {
        const nav_point *p = &outline[i];
        const nav_point *q = &outline[i + 1 == hill->count ? 0 : i + 1];
        int32_t hi1, hi2;
        uint32_t lo1 = (uint32_t)mul_parts(q->x - p->x, a->z - p->z, &hi1);
        uint32_t lo2 = (uint32_t)mul_parts(q->z - p->z, a->x - p->x, &hi2);

        if (hi1 < hi2 || (hi1 == hi2 && lo1 < lo2)) return 0;
    }
    return 1;
}

fx world_nav_jump(unsigned from, unsigned to)
{
    unsigned lo = 0, hi = arena.jumps ? arena.head->jumps : 0;

    while (lo < hi) {
        unsigned mid = lo + (hi - lo) / 2;
        const jump_edge *edge = &arena.jumps[mid];

        if (edge->from == from && edge->to == to) return edge->takeoff;
        if (edge->from < from || (edge->from == from && edge->to < to)) lo = mid + 1;
        else hi = mid;
    }
    return 0;
}

void world_set_source_rules(int index, int source_rules)
{
    const arena_head *h = world_arena_head(index);
    const pc_rules_data *pc = source_rules == SOURCE_PC ? world_pc_rules(h) : 0;
    const uint8_t *base = (const uint8_t *)h;
    fx lowest = vbe_level_floor(&arena.level);
    unsigned i;

    if (pc) {
        pc_rules_head = *h;
        pc_rules_head.spawns = pc->spawns;
        pc_rules_head.items = pc->items;
        pc_rules_head.vehicles = pc->vehicles;
        pc_rules_head.beacons = pc->beacons;
        pc_rules_head.zones = pc->zones;
        pc_rules_head.race_checkpoints = pc->race_checkpoints;
        pc_rules_head.race_vehicles = pc->race_vehicles;
        pc_rules_head.off_spawns = h->off_pc_rules + pc->off_spawns;
        pc_rules_head.off_items = h->off_pc_rules + pc->off_items;
        pc_rules_head.off_vehicles = h->off_pc_rules + pc->off_vehicles;
        pc_rules_head.off_beacons = h->off_pc_rules + pc->off_beacons;
        pc_rules_head.off_zones = h->off_pc_rules + pc->off_zones;
        pc_rules_head.off_oddball = h->off_pc_rules + pc->off_oddball;
        pc_rules_head.off_race_checkpoints = h->off_pc_rules + pc->off_race_checkpoints;
        pc_rules_head.off_race_vehicles = h->off_pc_rules + pc->off_race_vehicles;
        pc_rules_head.source_rules = SOURCE_PC;
        h = &pc_rules_head;
    }
    arena.head = h;
    arena.spawns = (const spawn_point *)(base + h->off_spawns);
    arena.items = (const item_point *)(base + h->off_items);
    arena.vehicle_points = (const vehicle_point *)(base + h->off_vehicles);
    arena.beacon_points = (const beacon_point *)(base + h->off_beacons);
    arena.zones = (const zone_point *)(base + h->off_zones);
    arena.hill_vertices = (const nav_point *)(arena.zones + h->zones);
    arena.oddball_spawn = (const nav_point *)(base + h->off_oddball);
    arena.race_checkpoints = has_race(h) ? (const nav_point *)(base + h->off_race_checkpoints) : 0;
    arena.race_vehicle_points = has_race(h) && h->race_vehicles ?
        (const vehicle_point *)(base + h->off_race_vehicles) : 0;
    for (i = 0; i < arena.head->spawns; ++i) {
        if (arena.spawns[i].y < lowest) lowest = arena.spawns[i].y;
    }
    arena.death_floor = lowest - 8 * FX_ONE;
}
#endif

int world_load(int index)
{
    const uint32_t *table = (const uint32_t *)arena_pack;
    const uint8_t *base = arena_pack + table[2 + index];
    const arena_head *h = (const arena_head *)base;
    uint32_t cells = h->grid_w * h->grid_h;

    arena.head = h;
    if (vbe_level_bind(&arena.level, base + h->off_bsp, h->bsp_size) != 0) {
        return -1;
    }
    arena.solids = (const solid *)(base + h->off_solids);
    arena.grid_index = (const uint16_t *)(base + h->off_grid);
    arena.grid_list = arena.grid_index + cells + 1;
    arena.nav = (const nav_point *)(base + h->off_nav);
    arena.hops = base + h->off_hops;
#ifndef HALO_IMPORT
    arena.spawns = (const spawn_point *)(base + h->off_spawns);
    arena.items = (const item_point *)(base + h->off_items);
    arena.vehicle_points = (const vehicle_point *)(base + h->off_vehicles);
    arena.beacon_points = (const beacon_point *)(base + h->off_beacons);
    arena.zones = (const zone_point *)(base + h->off_zones);
#else
    world_set_source_rules(index, world_default_source_rules(index));
    collision_load_impact_materials();
    arena.teleporters = (const teleporter *)(base + h->off_teleporters);
    arena.ladders = h->off_bsp >= offsetof(arena_head, off_ladders) + sizeof(h->off_ladders) ?
        (const ladder_point *)(base + h->off_ladders) : 0;
    arena.jumps = h->off_bsp >= offsetof(arena_head, off_jumps) + sizeof(h->off_jumps) ?
        (const jump_edge *)(base + h->off_jumps) : 0;
    {
        const uint32_t *ring = (const uint32_t *)halo_ring_pack + 2 * index;

        vbe_set_background(0);
#ifdef HALO_DISTANT_RING
        vbe_set_distant_background(0);
#endif
        if (ring[1]) {
            if (vbe_level_bind(&ring_level, halo_ring_pack + ring[0], ring[1]) != 0) return -1;
            vbe_set_background(&ring_level);
#ifdef HALO_DISTANT_RING
            uint32_t size = (uintptr_t)halo_distant_ring_end - (uintptr_t)halo_distant_ring;
            if (vbe_level_bind(&distant_ring_level, halo_distant_ring, size) != 0) return -1;
            vbe_set_distant_background(&distant_ring_level);
#endif
        }
    }
#endif
    return 0;
}

#ifdef HALO_IMPORT
#include "halo_collision.inc"
#else
/* Height of a solid's top surface at a point inside its footprint. */
static fx solid_top(const solid *s, fx x, fx z)
{
    fx t;

    if (s->kind == 0) {
        return s->hi[1];
    }
    if (x < s->lo[0]) x = s->lo[0];
    if (x > s->hi[0]) x = s->hi[0];
    if (z < s->lo[2]) z = s->lo[2];
    if (z > s->hi[2]) z = s->hi[2];
    if (s->kind <= 2) {
        t = (fx)(((int32_t)(x - s->lo[0]) / 16 * 4096) / ((s->hi[0] - s->lo[0]) / 256));
    } else {
        t = (fx)(((int32_t)(z - s->lo[2]) / 16 * 4096) / ((s->hi[2] - s->lo[2]) / 256));
    }
    if (s->kind == 2 || s->kind == 4) {
        t = FX_ONE - t;
    }
    return s->lo[1] + FX_MUL(s->hi[1] - s->lo[1], t);
}

/* Visits the solids in the cells a circle touches. A solid can repeat across
 * cells, which is harmless for every query here. */
#define FOR_NEARBY(x, z, radius, body)                                             \
    do {                                                                           \
        int32_t c0_ = ((x) - (radius)) >> CELL_SHIFT;                              \
        int32_t c1_ = ((x) + (radius)) >> CELL_SHIFT;                              \
        int32_t r0_ = ((z) - (radius)) >> CELL_SHIFT;                              \
        int32_t r1_ = ((z) + (radius)) >> CELL_SHIFT;                              \
        int32_t gw_ = (int32_t)arena.head->grid_w;                                 \
        int32_t gh_ = (int32_t)arena.head->grid_h;                                 \
        int32_t r_, c_;                                                            \
        if (c0_ < 0) c0_ = 0;                                                      \
        if (r0_ < 0) r0_ = 0;                                                      \
        if (c1_ >= gw_) c1_ = gw_ - 1;                                             \
        if (r1_ >= gh_) r1_ = gh_ - 1;                                             \
        for (r_ = r0_; r_ <= r1_; r_++) {                                          \
            for (c_ = c0_; c_ <= c1_; c_++) {                                      \
                uint32_t i_ = arena.grid_index[r_ * gw_ + c_];                     \
                uint32_t e_ = arena.grid_index[r_ * gw_ + c_ + 1];                 \
                for (; i_ < e_; i_++) {                                            \
                    const solid *s = &arena.solids[arena.grid_list[i_]];           \
                    body                                                           \
                }                                                                  \
            }                                                                      \
        }                                                                          \
    } while (0)

/* Highest surface at or below feet + step height. */
fx world_ground(fx x, fx z, fx feet)
{
    fx best = -(100 << 16);
    fx limit = feet + STEP_HEIGHT;

    FOR_NEARBY(x, z, 0, {
        if (x >= s->lo[0] && x <= s->hi[0] && z >= s->lo[2] && z <= s->hi[2]) {
            fx top = solid_top(s, x, z);

            if (top <= limit && top > best) {
                best = top;
            }
        }
    });
    return best;
}

int world_blocked(fx x, fx y, fx z, fx radius, fx height)
{
    fx foot = y + STEP_HEIGHT;
    fx head = y + height;

    FOR_NEARBY(x, z, radius, {
        if (x + radius > s->lo[0] && x - radius < s->hi[0] &&
            z + radius > s->lo[2] && z - radius < s->hi[2] && s->lo[1] < head &&
            solid_top(s, x, z) > foot) {
            return 1;
        }
    });
    return 0;
}

#endif

void world_move(fx *x, fx *y, fx *z, fx *vx, fx *vy, fx *vz, fx radius, fx height,
                uint8_t *on_ground)
{
    fx nx = *x + *vx;
    fx nz = *z + *vz;
    fx ny, ground;

    if (*vx != 0 && world_blocked(nx, *y, *z, radius, height)) {
        nx = *x;
        *vx = 0;
    }
    if (*vz != 0 && world_blocked(nx, *y, nz, radius, height)) {
        nz = *z;
        *vz = 0;
    }
    if (*on_ground && nx == *x && nz == *z && *vy == 0) {
        return;
    }
    *x = nx;
    *z = nz;
    ny = *y + *vy;
    ground = world_ground(nx, nz, *y);
    if (*vy <= 0 && ny <= ground) {
        ny = ground;
        *vy = 0;
        *on_ground = 1;
    } else if (*on_ground && *vy <= 0 && *y - ground <= STEP_HEIGHT) {
        ny = ground;   /* stay on ramps and steps when walking down */
        *vy = 0;
    } else {
        *on_ground = 0;
    }
    if (*vy > 0 && world_blocked(nx, ny, nz, radius, height)) {
        ny = *y;       /* head hit a ceiling */
        *vy = 0;
    }
    *y = ny;
}

#ifndef HALO_IMPORT
/* Inverse of a ray component, or 0 when it's too small to divide by safely. */
static int32_t ray_inverse(fx d)
{
    if (d > -1024 && d < 1024) {
        return 0;
    }
    return 0x40000000 / (d >> 2);
}

/* Segment against every solid. Returns 1 and the hit fraction (Q16) on a hit. */
int world_ray(const fx from[3], const fx to[3], int32_t *t16)
{
    fx d[3];
    int32_t inv[3];
    int32_t best = FX_ONE + 1;
    uint32_t i, a;

    for (a = 0; a < 3; a++) {
        d[a] = to[a] - from[a];
        inv[a] = ray_inverse(d[a]);
    }
    for (i = 0; i < arena.head->solids; i++) {
        const solid *s = &arena.solids[i];
        int32_t t0 = 0, t1 = FX_ONE;
        int miss = 0;

        for (a = 0; a < 3; a++) {
            if (inv[a] == 0) {
                if (from[a] <= s->lo[a] || from[a] >= s->hi[a]) {
                    miss = 1;
                    break;
                }
            } else {
                int32_t ta = FX_MUL(s->lo[a] - from[a], inv[a]);
                int32_t tb = FX_MUL(s->hi[a] - from[a], inv[a]);

                if (ta > tb) {
                    int32_t t = ta; ta = tb; tb = t;
                }
                if (ta > t0) t0 = ta;
                if (tb < t1) t1 = tb;
                if (t0 >= t1) {
                    miss = 1;
                    break;
                }
            }
        }
        if (miss || t0 >= best) {
            continue;
        }
        if (s->kind != 0) {
            /* A ramp fills only part of its box: check the ray against its slope. */
            fx ex = from[0] + FX_MUL(d[0], t0), ez = from[2] + FX_MUL(d[2], t0);
            fx lx = from[0] + FX_MUL(d[0], t1), lz = from[2] + FX_MUL(d[2], t1);
            fx ey = from[1] + FX_MUL(d[1], t0), ly = from[1] + FX_MUL(d[1], t1);

            if (ey > solid_top(s, ex, ez) && ly > solid_top(s, lx, lz)) {
                continue;
            }
        }
        best = t0;
    }
    if (best > FX_ONE) {
        return 0;
    }
    *t16 = best;
    return 1;
}
#endif
