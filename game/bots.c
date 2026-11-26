/* Computer players. They run inside the simulation, so linked machines agree. */
#include "game.h"

static const uint8_t react_ticks[4] = { BOT_REACT_0, BOT_REACT_1, BOT_REACT_2, BOT_REACT_3 };
static const uint8_t aim_error[4] = { BOT_AIM_0, BOT_AIM_1, BOT_AIM_2, BOT_AIM_3 };

static inline fx nav_height_distance(fx delta)
{
    fx magnitude = delta < 0 ? -delta : delta;

    return magnitude - (magnitude >> 5);
}

#ifdef HALO_IMPORT
static int bot_weapon_rank(int id)
{
    switch (id) {
    case HALO_W_ROCKET_LAUNCHER: return 9;
    case HALO_W_FUEL_ROD:        return 8;
    case HALO_W_SHOTGUN:         return 8;
    case HALO_W_SNIPER_RIFLE:    return 7;
    case HALO_W_NEEDLER:         return 7;
    case HALO_W_PLASMA_RIFLE:    return 6;
    case HALO_W_FLAMETHROWER:    return 6;
    case HALO_W_ASSAULT_RIFLE:   return 4;
    case HALO_W_PISTOL:          return 4;
    case HALO_W_PLASMA_PISTOL:   return 3;
    default:                     return 0;
    }
}

static int bot_has_ammo(const actor *a, unsigned slot)
{
    int id = a->weapon[slot];

    return id >= 0 && (a->clip[slot] >= (id == HALO_W_FUEL_ROD ? 1 : halo_weapon_rules[id].cost) ||
                      a->reserve[slot]);
}

static void bot_fire(const actor *a, actor_cmd *cmd, int id, fx distance)
{
    unsigned slot = a->slot;
    const halo_weapon_rule *rule = &halo_weapon_rules[id];
    int automatic = id == HALO_W_PISTOL ? game.setup.sidearm_auto : rule->automatic;

    if (a->clip[slot] < rule->cost && a->reserve[slot]) {
        if (!a->reload) cmd->buttons |= CMD_RELOAD_WEAPON;
    } else if (id == HALO_W_PLASMA_PISTOL) {
        /* Overcharge to strip shields while the target is still in view. */
        if (game.actors[a->target].shield > 0 && distance > 3 * FX_ONE && a->clip[slot] >= 50) {
            if (a->charge < HALO_PP_CHARGE) cmd->buttons |= CMD_FIRE;
        } else if (!(a->last_buttons & CMD_FIRE)) cmd->buttons |= CMD_FIRE;
    } else if (automatic || !(a->last_buttons & CMD_FIRE)) {
        cmd->buttons |= CMD_FIRE;
    }
}
#endif

static int nearest_linear(fx x, fx y, fx z)
{
    uint32_t i, n = arena.head->nav;
    int best = 0;
    fx best_d = 0x7FFFFFFF;

    for (i = 0; i < n; i++) {
        const nav_point *p = &arena.nav[i];
        fx dx = p->x - x, dz = p->z - z;
        fx ax = dx < 0 ? -dx : dx;
        fx az = dz < 0 ? -dz : dz;
        fx hi = ax > az ? ax : az;
        fx lo = ax > az ? az : ax;
        fx d = hi - (hi >> 5) + (lo >> 1) - (lo >> 4) +
               2 * nav_height_distance(p->y - y);

        if (d < best_d) {
            best_d = d;
            best = (int)i;
        }
    }
    return best;
}

#ifdef HALO_IMPORT
typedef struct {
    const uint16_t *order;
    const nav_point *points;
    nav_point query;
    fx best_distance;
    unsigned best;
} nav_search;

static void nav_consider(nav_search *s, unsigned id, const nav_point *p)
{
    fx dx = p->x - s->query.x, dz = p->z - s->query.z;
    fx ax = dx < 0 ? -dx : dx, az = dz < 0 ? -dz : dz;
    fx hi = ax > az ? ax : az, lo = ax > az ? az : ax;
    fx d = hi - (hi >> 5) + (lo >> 1) - (lo >> 4) + 2 * nav_height_distance(p->y - s->query.y);

    if (d < s->best_distance || (d == s->best_distance && id < s->best)) {
        s->best_distance = d;
        s->best = id;
    }
}

static void nav_visit(nav_search *s, unsigned lo, unsigned hi)
{
    while (hi - lo > 8) {
        unsigned mid = (lo + hi) >> 1;
        unsigned code = s->order[mid], axis = code >> 14, id = code & 0x3fff;
        const nav_point *p = &s->points[id];
        fx delta, lower;

        nav_consider(s, id, p);
        if (axis == 0) delta = p->x - s->query.x;
        else if (axis == 1) delta = p->y - s->query.y;
        else delta = p->z - s->query.z;
        if (delta >= 0) {
            nav_visit(s, lo, mid);
            lo = mid + 1;
        } else {
            nav_visit(s, mid + 1, hi);
            hi = mid;
            delta = -delta;
        }
        /* The other half lies beyond the split plane. A tie can still
         * select a smaller original nav ID, so prune only strictly farther. */
        lower = delta - (delta >> 5);
        if (axis == 1) lower += lower;
        if (lower > s->best_distance) return;
    }
    for (; lo < hi; ++lo) {
        unsigned id = s->order[lo];
        nav_consider(s, id, &s->points[id]);
    }
}

static int nearest_node(fx x, fx y, fx z)
{
    const unsigned limit = 0x10000000u;
    unsigned n = arena.head->nav;
    nav_search search;

    /* Older packs have no order table. Out-of-range inputs use the original
     * scan, including its V810 signed wraparound and tie behavior. */
    if ((unsigned)x + limit > 2 * limit || (unsigned)y + limit > 2 * limit ||
        (unsigned)z + limit > 2 * limit || !n || n >= 16384 ||
        arena.head->off_hops - arena.head->off_nav != ((n * 14u + 7u) & ~3u) ||
        *(const uint32_t *)(arena.nav + n) != 0x3149444eu)
        return nearest_linear(x, y, z);
    search.order = (const uint16_t *)((const uint32_t *)(arena.nav + n) + 1);
    search.points = arena.nav;
    search.query.x = x;
    search.query.y = y;
    search.query.z = z;
    search.best = 0;
    search.best_distance = INT32_MAX;
    nav_visit(&search, 0, n);
    return (int)search.best;
}
#else
#define nearest_node nearest_linear
#endif

#ifdef HALO_IMPORT
#define NAV_RAY_LIMIT 8
#define NAV_RECOVERING (-2)

static int visible_node(fx x, fx y, fx z, int objective)
{
    const uint16_t *offsets = (const uint16_t *)arena.hops;
    const fx eye[3] = {x, y + EYE_STAND / 2, z};
    fx height = (objective ? 4 : 2) * FX_ONE;
    fx limit = objective ? 24 * FX_ONE : INT32_MAX;
    fx distances[NAV_RAY_LIMIT];
    uint16_t candidates[NAV_RAY_LIMIT];
    unsigned i, count = 0;

    /* ROM order is independent of distance. Sort the closest candidates before
     * tracing so a blocked approach cannot start a map-wide BSP ray walk. */
    for (i = 0; i < arena.head->nav; ++i) {
        const nav_point *p = &arena.nav[i];
        fx dy = nav_height_distance(p->y - y);
        fx d;
        unsigned at;

        if (dy > height || (objective && offsets[i] == offsets[i + 1])) continue;
        d = fx_dist2d(p->x - x, p->z - z) + 2 * dy;
        if (d >= limit) continue;
        if (count < NAV_RAY_LIMIT) ++count;
        for (at = count - 1; at > 0 && distances[at - 1] > d; --at) {
            distances[at] = distances[at - 1];
            candidates[at] = candidates[at - 1];
        }
        distances[at] = d;
        candidates[at] = (uint16_t)i;
        if (count == NAV_RAY_LIMIT) limit = distances[count - 1];
    }
    for (i = 0; i < count; ++i) {
        const nav_point *p = &arena.nav[candidates[i]];
        const fx point[3] = {p->x, p->y + EYE_STAND / 2, p->z};
        fx hit;

        if (!world_ray(objective ? point : eye, objective ? eye : point, &hit))
            return candidates[i];
    }
    return -1;
}

static int reachable_node(const actor *a)
{
    return visible_node(a->x, a->y, a->z, 0);
}

static int objective_node(const fx goal[3])
{
    int node = visible_node(goal[0], goal[1], goal[2], 1);

    return node >= 0 ? node : nearest_node(goal[0], goal[1], goal[2]);
}

static void race_escape(actor *a, actor_cmd *cmd)
{
    unsigned step = a->stuck - 3;

    if (step >= 12) {
        a->stuck = 0;
        a->last_x = a->x;
        a->last_z = a->z;
        return;
    }
    ++a->stuck;
    cmd->forward = -1;
    cmd->strafe = a->strafe_dir ? 1 : -1;
}

static void flag_goal(const actor *a, fx goal[3])
{
    const beacon *own = &game.beacons[a->team];
    const beacon *other = &game.beacons[a->team ^ 1];
    const beacon *target = other;

    if (a->carrying >= 0) {
        goal[0] = own->home_x;
        goal[1] = own->home_y;
        goal[2] = own->home_z;
        return;
    }
    if (other->carrier >= 0 || (own->idle &&
        fx_dist2d(a->x - own->x, a->z - own->z) < (12 << 16))) target = own;
    goal[0] = target->x;
    goal[1] = target->y;
    goal[2] = target->z;
}

static void objective_goal(const actor *a, fx goal[3])
{
    if (game.setup.rule == RULE_RACE) {
        const nav_point *target = race_target((int)(a - game.actors));

        goal[0] = target ? target->x : a->x;
        goal[1] = target ? target->y : a->y;
        goal[2] = target ? target->z : a->z;
    } else if (game.setup.rule == RULE_ODDBALL) {
        const beacon *ball = &game.beacons[CARRY_ODDBALL];
        const beacon *base = &game.beacons[a->team];

        goal[0] = a->carrying == CARRY_ODDBALL ? base->home_x : ball->x;
        goal[1] = a->carrying == CARRY_ODDBALL ? base->home_y : ball->y;
        goal[2] = a->carrying == CARRY_ODDBALL ? base->home_z : ball->z;
    } else {
        flag_goal(a, goal);
    }
}
#endif

/* Where to head when nobody is in sight. */
static void pick_goal(int index, actor *a)
{
    fx gx, gy, gz;
    uint32_t r = game_rand();

    if (game.setup.rule == RULE_ZONE && arena.head->zones) {
        const zone_point *z = &arena.zones[game.zone_index];

        gx = z->x; gy = z->y; gz = z->z;
    } else if ((game.setup.rule == RULE_BEACON && arena.head->beacons >= 2)
#ifdef HALO_IMPORT
               || game.setup.rule == RULE_ODDBALL || game.setup.rule == RULE_RACE
#endif
              ) {
#ifdef HALO_IMPORT
        fx goal[3];
        objective_goal(a, goal);
        a->nav_goal = (int16_t)objective_node(goal);
        return;
#else
        const beacon *f = a->carrying >= 0 ? &game.beacons[a->team] : &game.beacons[a->team ^ 1];

        gx = f->x; gy = f->y; gz = f->z;
#endif
    }
#ifdef HALO_IMPORT
    else if (game.pickup_count && (r & 1) &&
             bot_weapon_rank(a->weapon[0]) <= 4 && bot_weapon_rank(a->weapon[1]) <= 4) {
        const pickup *best_p = 0;
        fx best_d = 36 * FX_ONE;
        unsigned i;

        for (i = 0; i < game.pickup_count; ++i) {
            const pickup *p = &game.pickups[i];
            fx d;

            if (!p->active || p->kind >= WEAPON_COUNT || !p->clip) continue;
            if (bot_weapon_rank(p->kind) < 6) continue;
            if (p->kind == a->weapon[0] || p->kind == a->weapon[1]) continue;
            d = fx_dist3d(p->x - a->x, p->y - a->y, p->z - a->z);
            if (d < best_d) {
                best_d = d;
                best_p = p;
            }
        }
        if (best_p) {
            gx = best_p->x; gy = best_p->y; gz = best_p->z;
        } else {
            const actor *nearest = 0;
            fx best = 0x7FFFFFFF;

            for (i = 0; i < MAX_ACTORS; ++i) {
                const actor *o = &game.actors[i];
                fx d = fx_dist3d(o->x - a->x, o->y - a->y, o->z - a->z);

                if (o->alive && !game_allies(o, a) && d < best) {
                    nearest = o;
                    best = d;
                }
            }
            if (!nearest) return;
            gx = nearest->x; gy = nearest->y; gz = nearest->z;
        }
    } else if ((r & 3) != 0) {
        const actor *nearest = 0;
        fx best = 0x7FFFFFFF;
        unsigned i;

        for (i = 0; i < MAX_ACTORS; ++i) {
            const actor *o = &game.actors[i];
            fx d = fx_dist3d(o->x - a->x, o->y - a->y, o->z - a->z);

            if (o->alive && !game_allies(o, a) && d < best) {
                nearest = o;
                best = d;
            }
        }
        if (!nearest) return;
        gx = nearest->x; gy = nearest->y; gz = nearest->z;
    }
#endif
    else if (game.pickup_count) {
        const pickup *p = &game.pickups[(r >> 4) % game.pickup_count];

        gx = p->x; gy = p->y; gz = p->z;
    } else {
        const actor *o = &game.actors[(index + 1 + ((r >> 8) & 1)) & (MAX_ACTORS - 1)];

        gx = o->x; gy = o->y; gz = o->z;
    }
    a->nav_goal = (int16_t)nearest_node(gx, gy, gz);
}

static void face(actor *a, int32_t yaw, int32_t limit)
{
    int32_t want = yaw << 4;
    int32_t delta = ((want - a->yaw16 + 8192) & 16383) - 8192;

    if (delta > limit) delta = limit;
    if (delta < -limit) delta = -limit;
    a->yaw16 += delta;
}

static void find_target(int index, actor *a)
{
    fx eye[3], to[3];
    fx best_d = BOT_SIGHT;
    int best = -1, i;
    int32_t t;

    eye[0] = a->x;
    eye[1] = a->y + EYE_STAND;
    eye[2] = a->z;
    for (i = 0; i < MAX_ACTORS; i++) {
        const actor *o = &game.actors[i];
        fx d;

        if (i == index || !o->alive || game_allies(o, a)) {
            continue;
        }
        d = fx_dist2d(o->x - a->x, o->z - a->z);
#ifdef HALO_IMPORT
        if (d > HALO_CAMO_BOT_RANGE && o->vehicle < 0 && o->carrying < 0 &&
            halo_camo_visibility(o) < 128) continue;
        if (d < BOT_SIGHT && o->carrying == CARRY_ODDBALL) d -= 12 * FX_ONE;
#endif
        if (d >= best_d) {
            continue;
        }
        to[0] = o->x;
        to[1] = o->y + 58982;   /* same chest point as the weapon hit test */
        to[2] = o->z;
        if (!world_ray(eye, to, &t)) {
            best_d = d;
            best = i;
        }
    }
    if (best != a->target) {
        a->react = react_ticks[game.setup.difficulty];
    }
    a->target = (int8_t)best;
    a->los = best >= 0;
}

#ifdef HALO_IMPORT
static int approach_hill(actor *a, const zone_point *hill, actor_cmd *cmd, int keep_aim)
{
    fx dx = hill->x - a->x, dz = hill->z - a->z;
    const fx from[3] = {a->x, a->y + FX_ONE / 2, a->z};
    const fx to[3] = {hill->x, hill->y + FX_ONE / 2, hill->z};
    int32_t hit, bearing;

    if (fx_dist2d(dx, dz) >= 12 * FX_ONE || world_ray(from, to, &hit)) return 0;
    bearing = fx_atan2(dx, dz);
    if (keep_aim) {
        static const int8_t forward[8] = {1, 1, 0, -1, -1, -1, 0, 1};
        static const int8_t strafe[8] = {0, 1, 1, 1, 0, -1, -1, -1};
        unsigned direction = ((bearing - (a->yaw16 >> 4) + 64) & 1023) >> 7;

        cmd->forward = forward[direction];
        cmd->strafe = strafe[direction];
    } else {
        face(a, bearing, 16 * 40);
        cmd->forward = 1;
    }
    return 1;
}

/* Store the first hop as an ordinal into the source node's adjacency list.
 * Every visited node inherits this ordinal, so each mark fits in one byte. */
static unsigned halo_nav_shift(unsigned count)
{
    return count > (1u << HALO_NAV_STANDARD_SHIFT) ? HALO_NAV_WIDE_SHIFT : HALO_NAV_STANDARD_SHIFT;
}

static int halo_next_hop(actor *a, unsigned count)
{
    static uint16_t queue[HALO_MAX_NAV];
    static uint8_t first_hop[HALO_MAX_NAV];
    unsigned head = 0, tail = 0, i;
    unsigned from = (unsigned)a->nav_at, to = (unsigned)a->nav_goal;
    unsigned index_mask = (1u << halo_nav_shift(count)) - 1;
    const uint16_t *offsets = (const uint16_t *)arena.hops;
    const uint16_t *edges = offsets + count + 1;

    if (a->nav_at == a->nav_from && a->nav_goal == a->nav_to) {
        return a->nav_next == UINT16_MAX ? -1 : a->nav_next;
    }
    a->nav_from = a->nav_at;
    a->nav_to = a->nav_goal;
    a->nav_next = -1;
    if (from >= count || to >= count || count > HALO_MAX_NAV) {
        return -1;
    }
    if (from == to) {
        a->nav_next = (uint16_t)from;
        return (int)from;
    }

    for (i = 0; i < count; ++i) first_hop[i] = UINT8_MAX;
    first_hop[from] = 0;
    queue[tail++] = (uint16_t)from;
    while (head < tail && first_hop[to] == UINT8_MAX) {
        unsigned node = queue[head++];
        for (i = offsets[node]; i < offsets[node + 1]; ++i) {
            unsigned edge = edges[i];
            unsigned next = edge & index_mask;
            if (first_hop[next] == UINT8_MAX && (node != from || next + 1 != a->think)) {
                first_hop[next] = node == from ? (uint8_t)(i - offsets[from]) : first_hop[node];
                queue[tail++] = (uint16_t)next;
            }
        }
    }
    if (first_hop[to] != UINT8_MAX) a->nav_next = edges[offsets[from] + first_hop[to]];
    return a->nav_next == UINT16_MAX ? -1 : a->nav_next;
}

static int move_toward_limit(actor *a, const nav_point *p, actor_cmd *cmd, int angle)
{
    int32_t bearing = fx_atan2(p->x - a->x, p->z - a->z);
    int32_t turn;

    face(a, bearing, 16 * 28);
    turn = ((bearing - (a->yaw16 >> 4) + 512) & 1023) - 512;
    cmd->forward = turn >= -angle && turn <= angle;
    a->pitch16 = 0;
    return cmd->forward;
}

static int move_toward(actor *a, const nav_point *p, actor_cmd *cmd)
{
    return move_toward_limit(a, p, cmd, 64);
}

/* Eye LOS can clear a rock that blocks the standing collision cylinder.
 * Probe only once after a loss of progress, then let the graph turn around it. */
static int race_walk_blocked(actor *a, const fx goal[3])
{
    int angle = fx_atan2(goal[0] - a->x, goal[2] - a->z);
    fx nx = a->x + vbe_sin_q16(angle) / 2;
    fx nz = a->z + vbe_sin_q16(angle + 256) / 2;

    return world_blocked(nx, a->y, nz, ACTOR_RADIUS, ACTOR_HEIGHT);
}

static void bot_try_weapon(const actor *a, actor_cmd *cmd)
{
    unsigned slot = a->slot;
    int cur = a->weapon[slot];
    int cur_rank = bot_has_ammo(a, slot) ? bot_weapon_rank(cur) : 0;
    int has_secondary = a->weapon[slot ^ 1] >= 0;

    if (game.setup.rule == RULE_RACE || a->carrying >= 0 || a->ladder ||
        a->cool || a->reload || a->swap)
        return;
    for (unsigned i = 0; i < game.pickup_count; ++i) {
        const pickup *p = &game.pickups[i];
        int weapon = p->kind;
        int rank = bot_weapon_rank(weapon);
        fx dx = p->x - a->x, dy = p->y - a->y, dz = p->z - a->z;

        if (!p->active || weapon >= WEAPON_COUNT || !p->clip ||
            weapon == cur || weapon == a->weapon[slot ^ 1]) continue;
        if (dx < -2 * FX_ONE || dx > 2 * FX_ONE || dz < -2 * FX_ONE || dz > 2 * FX_ONE ||
            dy < -2 * FX_ONE || dy > 2 * FX_ONE) continue;
        if (has_secondary && rank <= cur_rank) continue;
        if (fx_dist3d(dx, dy, dz) >= 3 * FX_ONE / 2) continue;
        cmd->buttons |= CMD_RELOAD;
        return;
    }
}

static const ladder_point *find_ladder_edge(const actor *a, unsigned destination)
{
    unsigned i;

    if (!arena.ladders) return 0;
    for (i = 0; i < arena.head->ladders; ++i) {
        const ladder_point *l = &arena.ladders[i];

        if (l->nav_from == a->nav_at && l->nav_to == destination) return l;
    }
    return 0;
}

static void race_drive(actor *a, const nav_point *goal, actor_cmd *cmd)
{
    const vehicle *v = &game.vehicles[a->vehicle];
    const fx from[3] = {v->x, v->y + FX_ONE, v->z};
    const fx to[3] = {goal->x, goal->y + FX_ONE, goal->z};
    fx distance = fx_dist3d(v->x - goal->x, v->y - goal->y, v->z - goal->z), hit;
    const nav_point *waypoint = goal;
    int32_t bearing, turn;

    if (a->stuck >= 3 || (distance < 8 * FX_ONE && nav_height_distance(v->y - goal->y) > 3 * FX_ONE)) {
        a->stuck = 0;
        a->nav_at = a->nav_goal = -1;
        a->think = UINT16_MAX;
        cmd->buttons = CMD_RELOAD;
        return;
    }
    if (distance > 30 * FX_ONE || world_ray(from, to, &hit)) {
        uint32_t count = arena.head->nav;
        int hop;

        if (a->nav_at == -1 || (game.tick & 15u) == (unsigned)(a - game.actors)) {
            int node = reachable_node(a);

            a->nav_at = node >= 0 ? (int16_t)node : NAV_RECOVERING;
        }
        if (a->nav_goal < 0 || a->nav_goal == a->nav_at) {
            const fx position[3] = {goal->x, goal->y, goal->z};

            a->nav_goal = (int16_t)objective_node(position);
        }
        hop = halo_next_hop(a, count);
        if (hop >= 0 && (unsigned)hop < count) waypoint = &arena.nav[hop];
    }
    bearing = fx_atan2(waypoint->x - v->x, waypoint->z - v->z);
    turn = ((bearing - (v->yaw16 >> 4) + 512) & 1023) - 512;
    distance = fx_dist2d(waypoint->x - v->x, waypoint->z - v->z);

    cmd->forward = (turn > -128 && turn < 128) || distance > 10 * FX_ONE ? 1 : -1;
    cmd->strafe = turn > 8 ? 1 : turn < -8 ? -1 : 0;
    if ((game.tick & 15u) == (unsigned)(a - game.actors)) {
        if (fx_dist2d(v->x - a->last_x, v->z - a->last_z) < FX_ONE / 2) ++a->stuck;
        else a->stuck = 0;
        a->last_x = v->x;
        a->last_z = v->z;
    }
}

static int race_try_warthog(actor *a, actor_cmd *cmd)
{
    unsigned i;
    fx best = 8 * FX_ONE;
    nav_point goal;
    const fx from[3] = {a->x, a->y + EYE_STAND / 2, a->z};

    if (a->think == UINT16_MAX || a->stuck || a->ladder) return 0;
    for (i = 0; i < game.vehicle_count; ++i) {
        const vehicle *v = &game.vehicles[i];
        fx d = fx_dist3d(v->x - a->x, v->y - a->y, v->z - a->z);
        const fx to[3] = {v->x, v->y + EYE_STAND / 2, v->z};
        fx hit;

        if (d < best && v->alive && v->kind == HALO_V_WARTHOG && v->seat[SEAT_DRIVER] == NO_ACTOR &&
            !world_ray(from, to, &hit)) {
            goal = (nav_point){v->x, v->y, v->z};
            best = d;
        }
    }
    if (best == 8 * FX_ONE) return 0;
    if (best < 5 * FX_ONE / 2) {
        a->nav_at = a->nav_goal = -1;
        cmd->buttons = CMD_RELOAD;
    }
    else move_toward(a, &goal, cmd);
    return 1;
}
#endif

void bot_think(int index, actor_cmd *cmd)
{
    actor *a = &game.actors[index];
    uint32_t n = arena.head->nav;
#ifdef HALO_IMPORT
    const zone_point *hill = game.setup.rule == RULE_ZONE && arena.head->zones ?
        &arena.zones[game.zone_index] : 0;
    int on_hill = hill && world_in_hill(hill, a);
    int capture_route = game.setup.rule == RULE_BEACON;
    int precise_route = game.setup.rule == RULE_RACE || capture_route;
    int escape_route = precise_route || game.setup.rule == RULE_ODDBALL;
#endif

    cmd->forward = cmd->strafe = cmd->turn = cmd->look = 0;
    cmd->buttons = 0;
    if (a->vehicle >= 0) {
#ifdef HALO_IMPORT
        if (game.setup.rule == RULE_RACE && a->seat == SEAT_DRIVER) {
            const nav_point *p = race_target(index);

            if (p) race_drive(a, p, cmd);
            return;
        }
#endif
        cmd->buttons = CMD_RELOAD;   /* bots don't drive yet: step straight out */
        return;
    }
    if (((game.tick + (uint32_t)index) & 3) == 0
#ifdef HALO_IMPORT
        && game.setup.rule != RULE_RACE
#endif
       ) {
        find_target(index, a);
    }
    if (a->react) {
        a->react--;
    }
    if (a->target >= 0 && !game.actors[a->target].alive) {
        a->target = -1;
        a->los = 0;
    }
#ifdef HALO_IMPORT
    if (a->ladder) {
        const ladder_point *l = &arena.ladders[a->ladder - 1];

        /* Normal progress is vertical. A ledge can trap the actor in the
         * lift volume, so drop off and temporarily avoid that graph edge. */
        if ((game.tick & 15) == (unsigned)index) {
            if (nav_height_distance(a->y - a->last_x) < FX_ONE / 3 &&
                fx_dist2d(a->x - l->landing.x, a->z - l->landing.z) >= FX_ONE / 2) {
                if (++a->stuck >= 3) {
                    a->nav_at = l->nav_from;
                    a->think = l->nav_to + 1;
                    a->nav_from = -1;
                    a->stuck = 0;
                    cmd->buttons = CMD_JUMP;
                    cmd->forward = -1;
                    a->last_x = a->x;
                    a->last_z = a->z;
                    return;
                }
            } else a->stuck = 0;
            a->last_x = a->y;
        }
        move_toward(a, &l->landing, cmd);
        if (a->y >= l->top) {
            a->nav_at = l->nav_to;
            a->think = 0;
        }
        return;
    }
    if (escape_route && a->stuck >= 3) {
        race_escape(a, cmd);
        return;
    }
    bot_try_weapon(a, cmd);
#endif
    if (a->target >= 0
#ifdef HALO_IMPORT
        && a->carrying < 0 && game.setup.rule != RULE_RACE
#endif
       ) {
        const actor *o = &game.actors[a->target];
        int err = aim_error[game.setup.difficulty];
#ifdef HALO_IMPORT
        static const uint8_t halo_aim_error[4] = { 44, 28, 14, 6 };
        unsigned slot = a->slot;
        int id = a->weapon[slot];

        if (!bot_has_ammo(a, slot) && bot_has_ammo(a, slot ^ 1)) {
            if (!(cmd->buttons & CMD_RELOAD)) cmd->buttons = CMD_SWAP;
            return;
        }
        if (!a->cool && !a->reload && !a->swap && !a->melee &&
            !(cmd->buttons & CMD_RELOAD) && bot_has_ammo(a, slot ^ 1)) {
            int alt = a->weapon[slot ^ 1];
            fx d2 = fx_dist2d(o->x - a->x, o->z - a->z);
            int cur_r = bot_weapon_rank(id);
            int alt_r = bot_weapon_rank(alt);
            int alt_close_ok = (alt != HALO_W_ROCKET_LAUNCHER && alt != HALO_W_FUEL_ROD) || d2 > 5 * FX_ONE;
            int alt_far_ok = (alt != HALO_W_SHOTGUN && alt != HALO_W_FLAMETHROWER) || d2 < 12 * FX_ONE;

            if ((alt_r > cur_r && alt_close_ok && alt_far_ok) ||
                (id == HALO_W_PISTOL && alt == HALO_W_ASSAULT_RIFLE &&
                 ((d2 < 14 * FX_ONE && (index & 1)) || d2 < 8 * FX_ONE))) {
                cmd->buttons = CMD_SWAP;
                return;
            }
        }
        err = halo_aim_error[game.setup.difficulty & 3u];
#endif
        int32_t jitter = (int32_t)(game_rand() % (uint32_t)(err * 2 + 1)) - err;
        fx dx = o->x - a->x, dz = o->z - a->z;
        fx dist = fx_dist2d(dx, dz);
        int32_t bearing = fx_atan2(dx, dz);
        int32_t yaw = bearing + jitter;
        int32_t rise = fx_atan2((o->y + 58982) - (a->y + EYE_STAND), dist);
        const weapon_def *w = &weapons[a->weapon[a->slot] < 0 ? 0 : a->weapon[a->slot]];

        if (rise >= 512) {
            rise -= 1024;
        }
        face(a, yaw, 16 * 40);
#ifdef HALO_IMPORT
        {
            int32_t pjit = (int32_t)(game_rand() % (uint32_t)(err + 1)) - (err >> 1);
            int32_t p = rise + pjit;
            if (p > PITCH_LIMIT) p = PITCH_LIMIT;
            if (p < -PITCH_LIMIT) p = -PITCH_LIMIT;
            a->pitch16 = p << 4;
        }
#else
        a->pitch16 = rise << 4;
#endif
        if ((game.tick & 15) == 0) {
            a->strafe_dir = (uint8_t)(game_rand() & 1);
        }
        cmd->strafe = a->strafe_dir ? 1 : -1;
#ifdef HALO_IMPORT
        /* Close enough for the weapon's spread, using its maximum range only as a cap. */
        fx effective_range = w->range;
        if (w->spread) {
            fx accurate_range = 120 * FX_ONE / (w->spread + err + 1);
            if (accurate_range < effective_range) effective_range = accurate_range;
        }
        cmd->forward = dist > effective_range ? 1 : (dist < 4 * FX_ONE && w->splash ? -1 : 0);
        if (dist > effective_range * 2) cmd->strafe = 0;
        if (o->vehicle >= 0) {
            fx veh_keep = vehicles[game.vehicles[o->vehicle].kind].radius + 5 * FX_ONE;
            if (dist < veh_keep) cmd->forward = -1;
        } else if (game.setup.rule == RULE_SLAYER && !w->splash && dist < 2 * FX_ONE && dist > MELEE_REACH &&
            nav_height_distance(o->y - a->y) < FX_ONE) {
            cmd->forward = 1;
            cmd->strafe = 0;
        }
#else
        cmd->forward = dist > w->range / 2 ? 1 : (dist < (5 << 16) ? -1 : 0);
#endif
#ifdef HALO_IMPORT
        if (on_hill) cmd->strafe = cmd->forward = 0;
        else if (hill) approach_hill(a, hill, cmd, 1);
        if (game.setup.difficulty >= 1 && a->on_ground && !on_hill && dist > 2 * FX_ONE && dist < 18 * FX_ONE &&
            (game_rand() % 96u) == 0) {
            cmd->buttons |= CMD_JUMP;
        }
#endif
        if (!a->react) {
#ifdef HALO_IMPORT
            int32_t off = ((bearing - (a->yaw16 >> 4) + 512) & 1023) - 512;
            int los_clear = 0;

            if (dist <= w->range || (dist < 14 * FX_ONE && dist > 6 * FX_ONE)) {
                if (!a->cool || ((game.tick + (unsigned)index) & 1u) == 0u) {
                    const fx eye[3] = { a->x, a->y + EYE_STAND, a->z };
                    const fx chest[3] = { o->x, o->y + 58982, o->z };
                    int32_t hit;

                    los_clear = !world_ray(eye, chest, &hit);
                    if (!los_clear) {
                        a->target = -1;
                        a->los = 0;
                    }
                } else {
                    los_clear = a->los != 0;
                }
            }
            if (o->vehicle < 0 && dist < MELEE_REACH && off > -64 && off < 64 && !a->melee &&
                nav_height_distance(o->y - a->y) < FX_ONE && !(a->last_buttons & CMD_MELEE)) {
                cmd->buttons |= CMD_MELEE;
            } else if (id >= 0 && !a->reload && !a->clip[slot] && a->reserve[slot]) {
                /* An empty launcher can reload while its target is inside
                 * the unsafe splash distance. Only firing needs the guard. */
                cmd->buttons |= CMD_RELOAD_WEAPON;
            } else if (los_clear && id >= 0 && bot_has_ammo(a, slot) && !a->spawn_guard &&
                dist <= w->range && off >= -err && off <= err &&
                (!w->splash || dist > w->splash)) bot_fire(a, cmd, id, dist);
            if (los_clear && !a->cool && !a->melee && !a->throw_ticks &&
                a->grenades[a->gren_type] && dist < 14 * FX_ONE && dist > 6 * FX_ONE &&
                off >= -err && off <= err && (game_rand() & 127) == 0) {
                cmd->buttons |= CMD_GRENADE;
            }
#else
            if (a->clip[a->slot] == 0 && a->reserve[a->slot] > 0) {
                cmd->buttons |= CMD_RELOAD;
            } else {
                /* Pulsed, so semi-automatic weapons fire too. */
                if (game.tick & 1) {
                    cmd->buttons |= CMD_FIRE;
                }
            }
            if (a->grenades[0] && dist < (14 << 16) && dist > (6 << 16) &&
                (game_rand() & 127) == 0) {
                cmd->buttons |= CMD_GRENADE;
            }
            if (dist < (3 << 15)) {
                cmd->buttons |= CMD_MELEE;
            }
#endif
        }
        return;
    }
#ifdef HALO_IMPORT
    if (a->carrying == CARRY_ODDBALL && a->target >= 0 && !a->melee) {
        const actor *o = &game.actors[a->target];

        if (fx_dist3d(o->x - a->x, o->y - a->y, o->z - a->z) < MELEE_REACH) {
            face(a, fx_atan2(o->x - a->x, o->z - a->z), 16 * 40);
            a->pitch16 = 0;
            cmd->buttons = CMD_MELEE;
            return;
        }
    }
    if (on_hill) return;
    if (hill && approach_hill(a, hill, cmd, 0)) return;
#endif
    /* Nobody in sight: travel the navigation graph. */
    if (n == 0) {
        return;
    }
#ifdef HALO_IMPORT
    if (game.setup.rule == RULE_RACE && game.vehicle_count && race_try_warthog(a, cmd)) return;
    if (game.setup.rule == RULE_BEACON || game.setup.rule == RULE_ODDBALL || game.setup.rule == RULE_RACE) {
        fx goal[3], eye[3] = {a->x, a->y + FX_ONE, a->z};
        fx t, distance;
        objective_goal(a, goal);
        distance = fx_dist3d(a->x - goal[0], a->y - goal[1], a->z - goal[2]);
        if (game.setup.rule == RULE_ODDBALL && distance < 3 * FX_ONE) {
            const beacon *ball = &game.beacons[CARRY_ODDBALL];

            if (a->carrying == CARRY_ODDBALL ||
                (ball->carrier >= 0 && game.actors[ball->carrier].team == a->team)) return;
        }
        if (distance < (game.setup.rule == RULE_RACE ? 18 : 8) * FX_ONE &&
            (game.setup.rule != RULE_RACE || goal[1] - a->y < FX_ONE) &&
            (game.setup.rule != RULE_ODDBALL || nav_height_distance(goal[1] - a->y) < FX_ONE / 2)) {
            goal[1] += FX_ONE;
            if (!world_ray(eye, goal, &t)) {
                if (game.setup.rule == RULE_RACE && game.setup.race_type == RACE_RALLY &&
                    (game.tick & 15u) == (unsigned)index) {
                    fx moved = fx_dist2d(a->x - a->last_x, a->z - a->last_z);

                    a->last_x = a->x;
                    a->last_z = a->z;
                    if (moved < FX_ONE / 2 && a->on_ground && race_walk_blocked(a, goal)) {
                        a->nav_at = -1;
                        a->nav_from = -1;
                        a->stuck = 3;
                        a->strafe_dir ^= 1;
                        race_escape(a, cmd);
                        return;
                    }
                }
                /* A direct approach may leave the cached route before pickup. */
                if (game.setup.rule == RULE_ODDBALL || capture_route) {
                    a->nav_at = a->nav_goal = a->nav_from = -1;
                }
                face(a, fx_atan2(goal[0] - a->x, goal[2] - a->z), 16 * 40);
                cmd->forward = 1;
                a->pitch16 = 0;
                return;
            }
        }
        if ((game.tick & 15u) == (unsigned)index && (game.setup.rule != RULE_RACE || a->nav_goal < 0))
            pick_goal(index, a);
    }
    if (a->nav_at < 0 ||
        fx_dist3d(a->x - arena.nav[a->nav_at].x, a->y - arena.nav[a->nav_at].y,
                  a->z - arena.nav[a->nav_at].z) > 16 * FX_ONE) {
        int node = -1;

        if (a->nav_at != NAV_RECOVERING || ((game.tick + (uint32_t)index) & 7u) == 0)
            node = reachable_node(a);
        if (node < 0) {
            /* Walk away from the occluding wall before another re-anchor.
             * All peers choose the same sweep from the fixed simulation tick. */
            unsigned phase = (game.tick + 11u * (unsigned)index) / 24u;
            int bearing = (phase & 3u) * 256;
            int turn;

            a->nav_at = NAV_RECOVERING;
            a->nav_from = -1;
            face(a, bearing, 16 * 28);
            turn = ((bearing - (a->yaw16 >> 4) + 512) & 1023) - 512;
            cmd->forward = turn >= -64 && turn <= 64;
            if (cmd->forward && a->on_ground && ((game.tick + (unsigned)index) & 15u) == 0)
                cmd->buttons |= CMD_JUMP;
            a->pitch16 = 0;
            return;
        }

        a->nav_at = (int16_t)node;
        if (a->think != UINT16_MAX) a->think = 0;
        a->stuck = 0;
        a->nav_from = -1;
    }
#else
    if (a->nav_at < 0 || (game.tick & 7) == (uint32_t)(index & 7)) {
        a->nav_at = (int16_t)nearest_node(a->x, a->y, a->z);
    }
#endif
    if (a->nav_goal < 0 || a->nav_goal == a->nav_at) {
        pick_goal(index, a);
    }
    {
#ifdef HALO_IMPORT
        unsigned shift = halo_nav_shift(n);
        unsigned index_mask = (1u << shift) - 1;
        int hop = halo_next_hop(a, n);
#else
        int hop = arena.hops[(uint32_t)a->nav_at * n + (uint32_t)a->nav_goal];
        if (hop == 255) hop = -1;
#endif
        const nav_point *p;

        if (hop < 0) {
#ifdef HALO_IMPORT
            if (game.setup.rule == RULE_RACE && a->nav_goal >= 0 && a->nav_goal != a->nav_at) {
                /* A disconnected checkpoint node may still be reachable
                 * from another component after a portal or directed drop. */
                a->nav_goal = (int16_t)(game_rand() % n);
                return;
            }
            if (a->think && a->think != UINT16_MAX && (game.tick & 15u) == (unsigned)index) {
                a->think = 0;
                a->nav_from = -1;
            }
#endif
            a->nav_goal = -1;
            return;
        }
#ifdef HALO_IMPORT
        fx takeoff = 0;
        unsigned kind = (unsigned)hop >> shift;

        if (kind == (UINT16_MAX >> shift)) {
            const ladder_point *l = find_ladder_edge(a, (unsigned)hop & index_mask);

            if (!l) {
                a->nav_goal = -1;
                return;
            }
            p = &l->entry;
        } else if (kind) {
            p = &arena.teleporters[kind - 1].from;
        } else {
            fx arrive = precise_route ? FX_ONE * 3 / 5 : FX_ONE * 3 / 2;
            fx height = precise_route ? FX_ONE / 2 : FX_ONE;

            p = &arena.nav[hop];
            takeoff = world_nav_jump((unsigned)a->nav_at, (unsigned)hop);
            if (hop != a->nav_at && fx_dist2d(a->x - p->x, a->z - p->z) < arrive &&
                nav_height_distance(a->y - p->y) < height) {
                a->nav_at = (int16_t)hop;
                if (a->think != UINT16_MAX) a->think = 0;
                a->stuck = 0;
                return;
            }
        }
        int close_turn = capture_route && a->on_ground &&
                         fx_dist2d(p->x - a->x, p->z - a->z) < 3 * FX_ONE;
        move_toward_limit(a, p, cmd, close_turn ? 16 : 64);
        if (takeoff && cmd->forward && a->on_ground &&
            fx_dist2d(a->x - p->x, a->z - p->z) <= takeoff)
            cmd->buttons |= CMD_JUMP;
        if (cmd->forward && (game.tick & 15) == (uint32_t)(index & 15)) {
            if (fx_dist2d(a->x - a->last_x, a->z - a->last_z) < FX_ONE / 2) {
                cmd->buttons |= CMD_JUMP;
                if (++a->stuck >= 3) {
                    a->think = (uint16_t)(((unsigned)hop & index_mask) + 1);
                    a->nav_from = -1;
                    if (escape_route) {
                        if (game.setup.rule == RULE_ODDBALL) a->nav_at = -1;
                        a->strafe_dir ^= 1;
                        cmd->buttons &= ~CMD_JUMP;
                        race_escape(a, cmd);
                    } else {
                        a->stuck = 0;
                        move_toward(a, &arena.nav[a->nav_at], cmd);
                    }
                }
            } else {
                a->stuck = 0;
            }
            a->last_x = a->x;
            a->last_z = a->z;
        }
#else
        p = &arena.nav[hop];
        face(a, fx_atan2(p->x - a->x, p->z - a->z), 16 * 28);
        cmd->forward = 1;
        a->pitch16 = 0;
#endif
    }
#ifndef HALO_IMPORT
    if ((game.tick & 15) == (uint32_t)(index & 15)) {
        if (fx_dist2d(a->x - a->last_x, a->z - a->last_z) < (1 << 15)) {
            a->stuck++;
            cmd->buttons |= CMD_JUMP;
            if (a->stuck > 2) {
                a->nav_goal = -1;
                a->stuck = 0;
            }
        } else {
            a->stuck = 0;
        }
        a->last_x = a->x;
        a->last_z = a->z;
    }
#endif
}
