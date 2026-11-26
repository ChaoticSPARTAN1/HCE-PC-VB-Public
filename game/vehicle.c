/* Vehicles: boarding, seats, driving, guns, damage and respawning. */
#include "game.h"

#define BOARD_REACH (5 << 15)   /* 2.5 m */
#define VEHICLE_H   (2 << 16)

#ifdef HALO_IMPORT
const uint16_t vehicle_respawn_seconds[VEHICLE_RESPAWN_CHOICES] = {0, 30, 60, 90, 120, 180, 300};
static fx approach(fx value, fx target, fx step);

static void vehicle_reset(vehicle *v, const vehicle_def *d)
{
    v->alive = 1;
    v->health = d->health;
    v->x = v->home_x;
    v->y = v->home_y;
    v->z = v->home_z;
    v->yaw16 = v->gun_yaw16 = v->home_yaw16;
    v->vx = v->vz = v->gun_pitch16 = v->tread_speed = v->tread_turn = 0;
    v->vy = d->top ? -1 : 0;
    v->wait = v->cool = v->fired = v->gun_spin = v->gun_phase = v->tank_fire_held = 0;
    v->recoil_ticks = 0;
}

static void vehicle_idle_return(vehicle *v, const vehicle_def *d, unsigned ticks)
{
    /* The source engine returns an empty hull 2 world units from home. */
    const fx home_radius = 399507;
    fx dx, dy, dz;

    for (int seat = 0; seat < d->seats; ++seat) {
        if (v->seat[seat] != NO_ACTOR) {
            v->wait = 0;
            return;
        }
    }
    dx = v->x - v->home_x;
    dy = v->y - v->home_y;
    dz = v->z - v->home_z;
    if (v->alive &&
        dx >= -home_radius && dx <= home_radius &&
        dy >= -home_radius && dy <= home_radius &&
        dz >= -home_radius && dz <= home_radius &&
        FX_MUL(dx, dx) + FX_MUL(dy, dy) + FX_MUL(dz, dz) <= FX_MUL(home_radius, home_radius)) {
        v->wait = 0;
    } else if (ticks && ++v->wait >= ticks) {
        vehicle_reset(v, d);
    }
}

static void vehicle_marker_facing(const vehicle *v, const int32_t marker[3], int yaw, fx at[3])
{
    fx sy = vbe_sin_q16(yaw), cy = vbe_sin_q16(yaw + 256);

    at[0] = v->x + FX_MUL(cy, marker[0]) + FX_MUL(sy, marker[2]);
    at[1] = v->y + marker[1];
    at[2] = v->z - FX_MUL(sy, marker[0]) + FX_MUL(cy, marker[2]);
}

static void vehicle_marker(const vehicle *v, const int32_t marker[3], fx at[3])
{
    vehicle_marker_facing(v, marker, v->yaw16 >> 4, at);
}

void vehicle_rider_position(const actor *a, fx at[3])
{
    const vehicle *v = &game.vehicles[a->vehicle];
    const int32_t *marker;

    if (v->kind == HALO_V_GUN_TURRET) {
        vehicle_marker_facing(v, halo_turret_gunner_seat, v->gun_yaw16 >> 4, at);
        return;
    }
    if (v->kind == HALO_V_SCORPION)
        marker = a->seat == SEAT_DRIVER ? halo_scorpion_driver : halo_scorpion_rider;
    else if (v->kind == HALO_V_GHOST) marker = halo_ghost_driver_seat;
    else if (a->seat == SEAT_GUNNER) marker = halo_hog_gunner_seat;
    else if (a->seat == SEAT_PASSENGER) marker = halo_hog_passenger_seat;
    else marker = halo_hog_driver_seat;
    vehicle_marker(v, marker, at);
}

void vehicle_tank_pivot(const vehicle *v, fx at[3])
{
    vehicle_marker(v, halo_scorpion_pivot, at);
}

static int pc_warthog(const vehicle *v)
{
    return v->kind == HALO_V_WARTHOG && game.setup.source_rules == SOURCE_PC;
}

fx vehicle_top_speed(const vehicle *v)
{
    return pc_warthog(v) ? HALO_WARTHOG_PC_TOP : vehicles[v->kind].top;
}

static void mounted_offset(const fx pivot[3], const int32_t marker[3], int yaw, int pitch, fx at[3])
{
    fx sy = vbe_sin_q16(yaw), cy = vbe_sin_q16(yaw + 256);
    fx sp = vbe_sin_q16(pitch), cp = vbe_sin_q16(pitch + 256);
    fx forward = FX_MUL(marker[2], cp) - FX_MUL(marker[1], sp);

    at[0] = pivot[0] + FX_MUL(sy, forward) + FX_MUL(cy, marker[0]);
    at[1] = pivot[1] + FX_MUL(marker[2], sp) + FX_MUL(marker[1], cp);
    at[2] = pivot[2] + FX_MUL(cy, forward) - FX_MUL(sy, marker[0]);
}

static void mounted_direction(int yaw, int pitch, fx dir[3])
{
    fx cp = vbe_sin_q16(pitch + 256);

    dir[0] = FX_MUL(vbe_sin_q16(yaw), cp);
    dir[1] = vbe_sin_q16(pitch);
    dir[2] = FX_MUL(vbe_sin_q16(yaw + 256), cp);
}

int vehicle_has_personal_weapon(const actor *a)
{
    return a->vehicle >= 0 && (a->seat == SEAT_PASSENGER ||
           (a->seat == SEAT_GUNNER && game.vehicles[a->vehicle].kind == HALO_V_SCORPION));
}

void vehicle_passenger_eye(const actor *a, fx at[3])
{
    const vehicle *v = &game.vehicles[a->vehicle];

    vehicle_marker(v, v->kind == HALO_V_SCORPION ? halo_scorpion_rider_eye : halo_hog_passenger_eye, at);
}

static void vehicle_aim_on_entry(actor *a, const vehicle *v)
{
    a->yaw16 = v->yaw16;
    a->pitch16 = 0;
    if (v->kind == HALO_V_GUN_TURRET || (v->kind == HALO_V_SCORPION && a->seat == SEAT_DRIVER)) {
        a->yaw16 = v->gun_yaw16;
        a->pitch16 = v->gun_pitch16;
    } else if (v->kind == HALO_V_SCORPION) {
        a->yaw16 = (v->yaw16 - 4096) & 16383;
    }
}
#endif

void vehicle_setup(void)
{
    uint32_t i, n = arena.head->vehicles;
#ifdef HALO_IMPORT
    const vehicle_point *points = arena.vehicle_points;
    const int race = game.setup.rule == RULE_RACE;
    uint32_t used_markers = 0;

    if (race) {
        points = arena.race_vehicle_points;
        n = points ? game.setup.humans + game.setup.bots : 0;
        if (points && n > arena.head->race_vehicles) n = arena.head->race_vehicles;
        if (n > MAX_ACTORS) n = MAX_ACTORS;
    }
#endif

    if (!game.setup.vehicles) {
        n = 0;
    }
    game.vehicle_count = 0;
    for (i = 0; i < n && game.vehicle_count < MAX_VEHICLES; i++) {
        const vehicle_point *p;
        vehicle *v;
#ifdef HALO_IMPORT
        int kind;

        if (race) {
            const actor *a = &game.actors[i];
            uint32_t marker, best = 0;
            fx best_distance = INT32_MAX;

            for (marker = 0; marker < arena.head->race_vehicles; ++marker) {
                fx dx = points[marker].x - a->x, dy = points[marker].y - a->y;
                fx dz = points[marker].z - a->z;
                fx distance = fx_dist3d(dx, dy, dz);

                if (!(used_markers & (UINT32_C(1) << marker)) && distance < best_distance) {
                    best = marker;
                    best_distance = distance;
                }
            }
            used_markers |= UINT32_C(1) << best;
            p = &points[best];
            kind = HALO_V_WARTHOG;
        } else {
            unsigned flags;

            p = &points[i];
            flags = game.setup.vehicles == VEHICLES_SOURCE_DEFAULT ? p->team : p->kind;
            if (!(flags & world_vehicle_mode(game.setup.rule))) continue;
            kind = p->kind & 0x0f;
        }
#else
        p = &arena.vehicle_points[i];
#endif
        v = &game.vehicles[game.vehicle_count++];

        v->x = v->home_x = p->x;
        v->y = v->home_y = p->y;
        v->z = v->home_z = p->z;
        v->yaw16 = v->home_yaw16 = (int32_t)p->yaw << 4;
#ifdef HALO_IMPORT
        v->kind = (uint8_t)kind;
#else
        v->kind = p->kind;
#endif
#ifdef HALO_IMPORT
        v->team = (p->team & 3) < 2 ? p->team & 3 : 255;
#else
        v->team = p->team;
#endif
        v->health = vehicles[v->kind].health;
        v->alive = 1;
        for (int seat = 0; seat < VEHICLE_SEATS; ++seat) v->seat[seat] = NO_ACTOR;
#ifdef HALO_IMPORT
        vehicle_reset(v, &vehicles[v->kind]);
#endif
    }
}

int vehicle_try_enter(int index)
{
    actor *a = &game.actors[index];
    int i, s;

#ifdef HALO_IMPORT
    int race_bot = index >= game.setup.humans && game.setup.rule == RULE_RACE;

    if ((index >= game.setup.humans && !race_bot) || a->carrying >= 0) return 0;
#endif
    for (i = 0; i < game.vehicle_count; i++) {
        vehicle *v = &game.vehicles[i];
        const vehicle_def *d = &vehicles[v->kind];

        if (!v->alive) continue;
        fx center = fx_dist3d(v->x - a->x, v->y - a->y, v->z - a->z);
        int first = 0;
#ifdef HALO_IMPORT
        if (race_bot && (v->kind != HALO_V_WARTHOG || v->seat[SEAT_DRIVER] != NO_ACTOR)) continue;
        if (v->kind == HALO_V_SCORPION) {
            const int driver_present = v->seat[SEAT_DRIVER] != NO_ACTOR;
            fx entry[3];

            first = driver_present ? SEAT_GUNNER : SEAT_DRIVER;
            vehicle_marker(v, driver_present ? halo_scorpion_rider_entry : halo_scorpion_entry, entry);
            if (fx_dist3d(entry[0] - a->x, entry[1] - a->y, entry[2] - a->z) > BOARD_REACH)
                continue;
        } else if (!race_bot && d->seats == VEHICLE_SEATS && v->seat[SEAT_PASSENGER] == NO_ACTOR) {
            fx entry[3], distance;

            vehicle_marker(v, halo_hog_passenger_entry, entry);
            distance = fx_dist3d(entry[0] - a->x, entry[1] - a->y, entry[2] - a->z);
            if (distance < center && distance <= BOARD_REACH) first = SEAT_PASSENGER;
        }
#endif
        if (first == 0 && center > BOARD_REACH
#ifdef HALO_IMPORT
            && v->kind != HALO_V_SCORPION
#endif
        ) continue;
        for (s = first; s < d->seats; s++) {
            if (v->seat[s] == NO_ACTOR) {
                v->seat[s] = (int8_t)index;
                a->vehicle = (int8_t)i;
                a->seat = (int8_t)s;
                a->crouched = 0;
                a->reload = 0;
                a->zoom = 0;
#ifdef HALO_IMPORT
                if (a->charge && index == link_player()) {
                    halo_audio_stop_sound(HALO_WAVE_PLASMA_PISTOL_CHARGE_START);
                    halo_audio_stop_sound(HALO_WAVE_PLASMA_PISTOL_CHARGE);
                }
                a->charge = 0;
                a->throw_ticks = 0;
                a->charge_release = a->fire_spin = 0;
                a->shotgun_pump_pending = a->sniper_bolt = a->shell_bump_ticks = 0;
                a->fire_fraction = 255;
                vehicle_aim_on_entry(a, v);
#endif
                return 1;
            }
        }
    }
    return 0;
}

#ifdef HALO_IMPORT
void vehicle_switch_seat(int index)
{
    actor *a = &game.actors[index];
    vehicle *v = &game.vehicles[a->vehicle];
    int seats = vehicles[v->kind].seats;
    int seat = a->seat;

    if (v->kind == HALO_V_SCORPION) return; /* The track seat requires a driver. */
    do {
        if (++seat == seats) seat = 0;
        if (seat == a->seat) return;
    } while (v->seat[seat] != NO_ACTOR);
    v->seat[a->seat] = NO_ACTOR;
    v->seat[seat] = (int8_t)index;
    a->seat = (int8_t)seat;
    a->yaw16 = v->yaw16;
    a->pitch16 = 0;
    if (a->charge && index == link_player()) {
        halo_audio_stop_sound(HALO_WAVE_PLASMA_PISTOL_CHARGE_START);
        halo_audio_stop_sound(HALO_WAVE_PLASMA_PISTOL_CHARGE);
    }
    a->reload = a->zoom = a->charge = 0;
    a->shotgun_pump_pending = a->sniper_bolt = a->shell_bump_ticks = 0;
}
#endif

void vehicle_leave(int index)
{
    actor *a = &game.actors[index];
    vehicle *v;
    fx side;

    if (a->vehicle < 0) {
        return;
    }
    v = &game.vehicles[a->vehicle];
    if (!a->alive) {
        v->seat[a->seat] = NO_ACTOR;
        a->vehicle = -1;
        a->seat = -1;
        return;
    }
    /* Step out sideways, or the other way if there's no room. */
    side = vehicles[v->kind].radius + (1 << 15);
    {
        int32_t yaw = v->yaw16 >> 4;
        fx ox = FX_MUL(vbe_sin_q16(yaw + 256), side);
        fx oz = -FX_MUL(vbe_sin_q16(yaw), side);

        if (world_blocked(v->x + ox, v->y, v->z + oz, ACTOR_RADIUS, ACTOR_HEIGHT)) {
            ox = -ox;
            oz = -oz;
#ifdef HALO_IMPORT
            if (v->alive && v->y >= arena.death_floor &&
                world_blocked(v->x + ox, v->y, v->z + oz, ACTOR_RADIUS, ACTOR_HEIGHT)) return;
#endif
        }
        a->x = v->x + ox;
        a->z = v->z + oz;
    }
    v->seat[a->seat] = NO_ACTOR;
#ifdef HALO_IMPORT
    a->last_vehicle = a->vehicle;
    a->vehicle_exit_protect = HALO_VEHICLE_EXIT_PROTECT;
#endif
    a->vehicle = -1;
    a->seat = -1;
    a->y = v->y + (1 << 14);
    a->vx = a->vz = a->vy = 0;
    a->on_ground = 0;
    a->fall_from = (int16_t)(a->y >> 12);
}

static void destroy(int index, int attacker)
{
    vehicle *v = &game.vehicles[index];
    int s;

    v->alive = 0;
#ifdef HALO_IMPORT
    v->wait = 0;
    v->recoil_ticks = 0;
    halo_world_sound(HALO_WAVE_EXPLODE_ROCKET, v->x, v->y + (1 << 16), v->z, HALO_WORLD_BLAST);
    sim_effect(v->x, v->y + (1 << 16), v->z, HALO_ROCKET_FX);
    {
        fx floor_y = world_ground(v->x, v->z, v->y);
        if (v->y - floor_y <= 78643) {
            sim_effect_owned(HALO_SCORCH_FX, v->x, floor_y + 2048, v->z, -1, EFFECT_FLAG_PERSIST);
        }
    }
#else
    v->wait = VEHICLE_RESPAWN;
    sim_effect(v->x, v->y + (1 << 16), v->z, 1);
#endif
    game.sfx_flags |= SFX_BOOM;
    for (s = 0; s < vehicles[v->kind].seats; s++) {
        int who = v->seat[s];

        if (who != NO_ACTOR) {
            vehicle_leave(who);
            sim_damage(who, attacker, 200, 100);
        }
    }
}

void vehicle_damage(int index, int amount, int attacker)
{
    vehicle *v = &game.vehicles[index];

    if (!v->alive || vehicles[v->kind].health == 0) {
        return;
    }
    v->health = (int16_t)(v->health - amount);
    if (v->health <= 0) {
        destroy(index, attacker);
    }
}

static void drive(vehicle *v, const vehicle_def *d, const actor_cmd *cmd)
{
#ifdef HALO_IMPORT
    int yaw = v->yaw16 >> 4;
    fx sy = vbe_sin_q16(yaw), cy = vbe_sin_q16(yaw + 256);
    fx forward = FX_MUL(v->vx, sy) + FX_MUL(v->vz, cy);
    fx side = FX_MUL(v->vx, cy) - FX_MUL(v->vz, sy);
    int pc = pc_warthog(v);
    fx reverse = v->kind == HALO_V_ROCKET_HOG ? HALO_HOG_REVERSE :
                 pc ? HALO_WARTHOG_PC_REVERSE : HALO_WARTHOG_REVERSE;
    fx grip = v->kind == HALO_V_ROCKET_HOG ? HALO_ROCKET_HOG_GRIP :
              pc ? HALO_WARTHOG_PC_GRIP : HALO_WARTHOG_GRIP;
    fx target = cmd->forward > 0 ? vehicle_top_speed(v) : cmd->forward < 0 ? -reverse : 0;
    uint8_t ground = 1;

    if ((target < 0 && v->tread_speed > 0) || (target > 0 && v->tread_speed < 0)) target = 0;
    v->tread_speed = approach(v->tread_speed, target,
                             !target ? HALO_WARTHOG_DECEL : pc ? HALO_WARTHOG_PC_ACCEL : d->accel);
    v->yaw16 = (v->yaw16 + FX_MUL(forward, cmd->strafe * d->turn)) & 16383;
    yaw = v->yaw16 >> 4;
    sy = vbe_sin_q16(yaw);
    cy = vbe_sin_q16(yaw + 256);
    forward += FX_MUL(v->tread_speed - forward, grip);
    side -= FX_MUL(side, grip);
    if (!v->tread_speed && fx_dist2d(forward, side) < FX_ONE / 200) forward = side = 0;
    v->vx = FX_MUL(sy, forward) + FX_MUL(cy, side);
    v->vz = FX_MUL(cy, forward) - FX_MUL(sy, side);
    v->vy -= GRAVITY;
    world_move(&v->x, &v->y, &v->z, &v->vx, &v->vy, &v->vz, d->radius, VEHICLE_H, &ground);
#else
    int32_t yaw;
    fx sy, cy, speed, top = d->top;
    uint8_t ground = 1;

    v->yaw16 += (cmd->strafe + cmd->turn) * d->turn / 2;
    yaw = v->yaw16 >> 4;
    sy = vbe_sin_q16(yaw);
    cy = vbe_sin_q16(yaw + 256);
    v->vx += FX_MUL(sy, d->accel) * cmd->forward;
    v->vz += FX_MUL(cy, d->accel) * cmd->forward;
    /* Wheels grip sideways; hover craft slide. */
    if (!d->hover) {
        fx along = FX_MUL(v->vx, sy) + FX_MUL(v->vz, cy);

        v->vx = FX_MUL(sy, along);
        v->vz = FX_MUL(cy, along);
    }
    v->vx = FX_MUL(v->vx, 62000);
    v->vz = FX_MUL(v->vz, 62000);
    speed = fx_dist2d(v->vx, v->vz);
    if (speed > top && speed > 0) {
        int32_t scale = (int32_t)(((uint32_t)top << 8) / (uint32_t)((speed >> 8) + 1));

        v->vx = FX_MUL(v->vx, scale);
        v->vz = FX_MUL(v->vz, scale);
    }
    if (d->flies) {
        v->vy = cmd->look * (1 << 12) * 2;
        v->y += v->vy;
        if (v->y > (14 << 16)) v->y = 14 << 16;
    } else {
        v->vy -= GRAVITY;
    }
    {
        fx before_y = v->y;

        if (d->flies) {
            fx floor_y = world_ground(v->x, v->z, v->y) + (1 << 15);
            fx vy = 0;

            world_move(&v->x, &v->y, &v->z, &v->vx, &vy, &v->vz, d->radius, VEHICLE_H, &ground);
            v->y = before_y < floor_y ? floor_y : before_y;
        } else {
            world_move(&v->x, &v->y, &v->z, &v->vx, &v->vy, &v->vz, d->radius, VEHICLE_H, &ground);
        }
    }
#endif
}

#ifdef HALO_IMPORT
static void rocket_hog_shot(vehicle *v, int shooter)
{
    const actor *a = &game.actors[shooter];
    int yaw = a->yaw16 >> 4, pitch = a->pitch16 >> 4;
    fx pivot[3], from[3], dir[3], hit;

    vehicle_marker(v, halo_rocket_hog_pivot, pivot);
    mounted_offset(pivot, halo_rocket_hog_muzzle, yaw, pitch, from);
    if (world_ray(pivot, from, &hit)) {
        fx fraction = hit > FX_ONE / 64 ? hit - FX_ONE / 64 : 0;

        for (int i = 0; i < 3; ++i) from[i] = pivot[i] + FX_MUL(from[i] - pivot[i], fraction);
    }
    mounted_direction(yaw, pitch, dir);
    v->cool = ++v->fired == HALO_HOG_ROUNDS ? HALO_HOG_CHAMBER : HALO_HOG_SHOT;
    v->recoil_ticks = 3;
    if (shooter == link_player()) ++game.player_shots;
    sim_effect(from[0], from[1], from[2], HALO_TANK_COAX_FX);
    halo_fire_sound(shooter, HALO_WAVE_VEHICLE_RWARTHOG_FIRE_0, from[0], from[1], from[2]);
    sim_launch(shooter, PROJ_HOG_ROCKET, from, dir, HALO_HOG_ROCKET_SPEED, HALO_HOG_ROCKET_DAMAGE,
               HALO_HOG_ROCKET_RADIUS, HALO_HOG_ROCKET_LIFE);
}
#else
static void fire_gun(int index, vehicle *v, const vehicle_def *d, int shooter)
{
    const actor *a = &game.actors[shooter];
    const weapon_def *w = &weapons[d->gun];
    int32_t yaw = a->yaw16 >> 4, pitch = a->pitch16 >> 4;
    fx cp = vbe_sin_q16(pitch + 256);
    fx dir[3], from[3];

    dir[0] = FX_MUL(vbe_sin_q16(yaw), cp);
    dir[1] = vbe_sin_q16(pitch);
    dir[2] = FX_MUL(vbe_sin_q16(yaw + 256), cp);
    from[0] = v->x + FX_MUL(dir[0], d->radius + (1 << 15));
    from[1] = v->y + (3 << 15);
    from[2] = v->z + FX_MUL(dir[2], d->radius + (1 << 15));
    v->cool = w->shot_ticks;
    if (w->kind == 1) {
        sim_launch(shooter, PROJ_ROCKET, from, dir, w->speed, w->damage, w->splash, 4 * TICK_HZ);
        game.sfx_flags |= SFX_HEAVY;
    } else {
        sim_hitscan(shooter, from, dir, w, shooter);
        game.sfx_flags |= SFX_SHOT;
    }
    (void)index;
}
#endif

#ifdef HALO_IMPORT
int vehicle_sight(const actor *a, fx from[3], fx dir[3])
{
    const vehicle *v = &game.vehicles[a->vehicle];
    int yaw = a->yaw16 >> 4, pitch = a->pitch16 >> 4;
    fx pivot[3] = {v->x, v->y, v->z};
    const int32_t *marker;
    int muzzle_pitch;
    static const int32_t warthog_pivot[3] = {0, HALO_WARTHOG_PIVOT_Y, HALO_WARTHOG_PIVOT_FORWARD};
    static const int32_t warthog_marker[3] = {0, HALO_WARTHOG_MUZZLE_Y, HALO_WARTHOG_MUZZLE_FORWARD};
    static const int32_t turret_pivot[3] = {0, HALO_TURRET_PIVOT_Y, HALO_TURRET_PIVOT_FORWARD};

    switch (v->kind) {
    case HALO_V_ROCKET_HOG:
    case HALO_V_WARTHOG:
        if (a->seat != SEAT_GUNNER) return 0;
        vehicle_marker(v, v->kind == HALO_V_ROCKET_HOG ? halo_rocket_hog_pivot : warthog_pivot, pivot);
        marker = v->kind == HALO_V_ROCKET_HOG ? halo_rocket_hog_muzzle : warthog_marker;
        muzzle_pitch = pitch;
        break;
    case HALO_V_GHOST:
        yaw = v->yaw16 >> 4;
        marker = halo_ghost_muzzles[v->fired & 1];
        muzzle_pitch = 0;
        break;
    case HALO_V_BANSHEE:
        yaw = v->yaw16 >> 4;
        pitch = (v->gun_pitch16 - HALO_BANSHEE_GUN_PITCH) >> 4;
        marker = halo_banshee_muzzles[v->fired & 1];
        muzzle_pitch = v->gun_pitch16 >> 4;
        break;
    case HALO_V_GUN_TURRET:
        vehicle_marker(v, turret_pivot, pivot);
        yaw = v->gun_yaw16 >> 4;
        muzzle_pitch = pitch = v->gun_pitch16 >> 4;
        marker = halo_turret_muzzles[v->fired % 3];
        break;
    case HALO_V_SCORPION:
        if (a->seat != SEAT_DRIVER) return 0;
        vehicle_tank_pivot(v, pivot);
        yaw = v->gun_yaw16 >> 4;
        muzzle_pitch = pitch = v->gun_pitch16 >> 4;
        marker = halo_scorpion_shell_muzzle;
        break;
    default:
        return 0;
    }
    mounted_offset(pivot, marker, yaw, muzzle_pitch, from);
    mounted_direction(yaw, pitch, dir);
    return 1;
}

static void alien_shot(vehicle *v, int driver, const int32_t muzzle[3], int fuel)
{
    int banshee = v->kind == HALO_V_BANSHEE;
    int yaw = v->yaw16 >> 4, pitch = game.actors[driver].pitch16 >> 4;
    fx sy = vbe_sin_q16(yaw), cy = vbe_sin_q16(yaw + 256);
    fx cp = vbe_sin_q16(pitch + 256), forward = muzzle[2], height = muzzle[1];
    fx dir[3], from[3], hit;

    if (banshee) {
        int hull = v->gun_pitch16 >> 4;
        fx sp = vbe_sin_q16(hull), hp = vbe_sin_q16(hull + 256);

        forward = FX_MUL(muzzle[2], hp) - FX_MUL(muzzle[1], sp);
        height = FX_MUL(muzzle[2], sp) + FX_MUL(muzzle[1], hp);
        pitch = (v->gun_pitch16 - HALO_BANSHEE_GUN_PITCH) >> 4;
        cp = vbe_sin_q16(pitch + 256);
    }
    from[0] = v->x + FX_MUL(sy, forward) + FX_MUL(cy, muzzle[0]);
    from[1] = v->y + height;
    from[2] = v->z + FX_MUL(cy, forward) - FX_MUL(sy, muzzle[0]);
    dir[0] = FX_MUL(sy, cp);
    dir[1] = vbe_sin_q16(pitch);
    dir[2] = FX_MUL(cy, cp);
    {
        const fx origin[3] = {v->x, from[1], v->z};

        if (!world_ray(origin, from, &hit)) {
            sim_effect(from[0], from[1], from[2], fuel ? HALO_CHARGED_IMPACT_FX : HALO_PR_IMPACT_FX);
            if (fuel) {
                v->recoil_ticks = 4;
                sim_launch(driver, PROJ_BANSHEE_FUEL, from, dir, HALO_BANSHEE_FUEL_SPEED,
                           HALO_BANSHEE_FUEL_DAMAGE, HALO_BANSHEE_FUEL_RADIUS, 5 * TICK_HZ);
            } else {
                sim_launch(driver, PROJ_GHOST, from, dir, banshee ? HALO_BANSHEE_BOLT_SPEED : HALO_GHOST_BOLT_SPEED,
                           HALO_GHOST_BOLT_DAMAGE, 0, banshee ? HALO_BANSHEE_BOLT_LIFE : HALO_GHOST_BOLT_LIFE);
            }
        }
    }
    if (driver == link_player()) ++game.player_shots;
    halo_fire_sound(driver, fuel ? HALO_WAVE_VEHICLE_BANSHEE_FIRE_1 : banshee ? HALO_WAVE_VEHICLE_BANSHEE_FIRE_0 :
                    HALO_WAVE_VEHICLE_GHOST_FIRE_0, from[0], from[1], from[2]);
}

static void alien_plasma(vehicle *v, int driver, const actor_cmd *cmd)
{
    const unsigned period = TICK_HZ * HALO_GHOST_SPIN_MAX;

    v->gun_phase += HALO_GHOST_ROF_MIN * HALO_GHOST_SPIN_MAX + HALO_GHOST_ROF_RANGE * v->gun_spin;
    if (!cmd || !(cmd->buttons & CMD_FIRE)) {
        v->gun_spin = v->gun_spin > HALO_GHOST_SPIN_DOWN ? v->gun_spin - HALO_GHOST_SPIN_DOWN : 0;
        if (v->gun_phase > period) v->gun_phase = period;
        return;
    }
    if (v->gun_spin < HALO_GHOST_SPIN_MAX) ++v->gun_spin;
    if (v->gun_phase < period) return;
    v->gun_phase -= period;
    alien_shot(v, driver, v->kind == HALO_V_BANSHEE ? halo_banshee_muzzles[v->fired] :
               halo_ghost_muzzles[v->fired], 0);
    v->fired ^= 1;
}

static void ghost_tick(int index, vehicle *v, const vehicle_def *d, const actor_cmd *cmds)
{
    int driver = v->seat[0];
    const actor_cmd *cmd = driver == NO_ACTOR ? 0 : &cmds[driver];
    fx ground;
    uint8_t on_ground = 0;

    if (!cmd && !v->vx && !v->vy && !v->vz && !v->gun_spin &&
        v->gun_phase == TICK_HZ * HALO_GHOST_SPIN_MAX) return;
    if (cmd) {
        actor *a = &game.actors[driver];
        int32_t turn;
        fx sy, cy, forward, sideways, dx, dz, distance;
        fx top = cmd->forward && cmd->strafe ? FX_MUL(d->top, 46341) : d->top;

        a->yaw16 += cmd->turn * (TURN_SPEED / 5);
        a->pitch16 += cmd->look * (LOOK_SPEED / 5);
        if (a->pitch16 > PITCH_LIMIT * 16) a->pitch16 = PITCH_LIMIT * 16;
        if (a->pitch16 < -PITCH_LIMIT * 16) a->pitch16 = -PITCH_LIMIT * 16;
        turn = (int32_t)(((uint32_t)a->yaw16 - v->yaw16 + 8192u) & 16383u) - 8192;
        if (turn > d->turn) turn = d->turn;
        if (turn < -d->turn) turn = -d->turn;
        v->yaw16 = (v->yaw16 + turn) & 16383;
        sy = vbe_sin_q16(v->yaw16 >> 4);
        cy = vbe_sin_q16((v->yaw16 >> 4) + 256);
        forward = top * cmd->forward;
        sideways = top * cmd->strafe;
        dx = FX_MUL(sy, forward) + FX_MUL(cy, sideways) - v->vx;
        dz = FX_MUL(cy, forward) - FX_MUL(sy, sideways) - v->vz;
        distance = fx_dist2d(dx, dz);
        if (distance > d->accel) {
            int32_t fraction = (int32_t)(((uint32_t)d->accel << 8) / (uint32_t)((distance + 255) >> 8));

            dx = FX_MUL(dx, fraction);
            dz = FX_MUL(dz, fraction);
        }
        v->vx += dx;
        v->vz += dz;
    }
    if (!cmd && !v->vx && !v->vy && !v->vz &&
        v->x == v->home_x && v->z == v->home_z && game.tick > 4) {
        alien_plasma(v, driver, cmd);
        return;
    }
    v->vx = FX_MUL(v->vx, HALO_GHOST_FRICTION);
    v->vz = FX_MUL(v->vz, HALO_GHOST_FRICTION);
    if (!cmd && fx_dist2d(v->vx, v->vz) < FX_ONE / 200) v->vx = v->vz = 0;
    ground = world_ground(v->x, v->z, v->y);
    if (cmd && v->y <= ground + HALO_GHOST_HOVER + FX_ONE)
        v->vy += (ground + HALO_GHOST_HOVER - v->y - v->vy) / 4;
    else if (v->y > ground + HALO_GHOST_REST)
        v->vy -= GRAVITY;
    else {
        v->y = ground + HALO_GHOST_REST;
        v->vy = 0;
    }
    if (v->vx || v->vy || v->vz)
        world_move(&v->x, &v->y, &v->z, &v->vx, &v->vy, &v->vz, d->radius, VEHICLE_H, &on_ground);
    if (!cmd && on_ground) v->y += HALO_GHOST_REST;
    if (v->y < arena.death_floor) {
        destroy(index, NO_ACTOR);
        return;
    }
    if (cmd) {
        actor *a = &game.actors[driver];

        a->x = v->x;
        a->y = v->y + HALO_GHOST_DRIVER_Y;
        a->z = v->z;
        a->on_ground = 1;
    }
    alien_plasma(v, driver, cmd);
}

static void banshee_tick(int index, vehicle *v, const vehicle_def *d, const actor_cmd *cmds)
{
    int driver = v->seat[0];
    const actor_cmd *cmd = driver == NO_ACTOR ? 0 : &cmds[driver];
    uint8_t on_ground = 0;

    if (v->cool) --v->cool;
    if (cmd) {
        actor *a = &game.actors[driver];
        int yaw, pitch, turn;
        fx speed, horizontal, dx, dy, dz, distance, accel;

        a->yaw16 += cmd->turn * (TURN_SPEED / 5);
        a->pitch16 += cmd->look * (LOOK_SPEED / 5);
        if (a->pitch16 > PITCH_LIMIT * 16) a->pitch16 = PITCH_LIMIT * 16;
        if (a->pitch16 < -PITCH_LIMIT * 16) a->pitch16 = -PITCH_LIMIT * 16;
        turn = (int32_t)(((uint32_t)a->yaw16 - v->yaw16 + 8192u) & 16383u) - 8192;
        v->yaw16 = (v->yaw16 + FX_MUL(turn, HALO_BANSHEE_GAIN)) & 16383;
        v->gun_pitch16 += FX_MUL(a->pitch16 + HALO_BANSHEE_GUN_PITCH - v->gun_pitch16, HALO_BANSHEE_GAIN);
        yaw = v->yaw16 >> 4;
        pitch = v->gun_pitch16 >> 4;
        speed = cmd->forward > 0 ? d->top : cmd->forward < 0 ? -HALO_BANSHEE_REVERSE : 0;
        horizontal = FX_MUL(speed, vbe_sin_q16(pitch + 256));
        dx = FX_MUL(horizontal, vbe_sin_q16(yaw)) - v->vx;
        dy = FX_MUL(speed, vbe_sin_q16(pitch)) - v->vy;
        dz = FX_MUL(horizontal, vbe_sin_q16(yaw + 256)) - v->vz;
        distance = fx_dist3d(dx, dy, dz);
        accel = cmd->forward ? d->accel : HALO_BANSHEE_DECEL;
        if (distance > accel) {
            fx fraction = (int32_t)(((uint32_t)accel << 8) / (uint32_t)((distance + 255) >> 8));

            dx = FX_MUL(dx, fraction);
            dy = FX_MUL(dy, fraction);
            dz = FX_MUL(dz, fraction);
        }
        v->vx += dx;
        v->vy += dy;
        v->vz += dz;
    } else if (v->vx || v->vy || v->vz) {
        v->vy -= GRAVITY;
        v->gun_pitch16 -= FX_MUL(v->gun_pitch16, HALO_BANSHEE_GAIN);
    }
    if (cmd || v->vx || v->vy || v->vz) {
        v->vx = FX_MUL(v->vx, HALO_BANSHEE_FRICTION);
        v->vy = FX_MUL(v->vy, HALO_BANSHEE_FRICTION);
        v->vz = FX_MUL(v->vz, HALO_BANSHEE_FRICTION);
        world_move(&v->x, &v->y, &v->z, &v->vx, &v->vy, &v->vz, d->radius, VEHICLE_H, &on_ground);
        if (!cmd && on_ground) v->vx = v->vz = 0;
        if (cmd && on_ground && !world_blocked(v->x, v->y + HALO_BANSHEE_HOVER, v->z, d->radius, VEHICLE_H))
            v->y += HALO_BANSHEE_HOVER;
    }
    if (v->y < arena.death_floor) {
        destroy(index, NO_ACTOR);
        return;
    }
    if (cmd) {
        actor *a = &game.actors[driver];

        a->x = v->x;
        a->y = v->y + HALO_BANSHEE_DRIVER_Y;
        a->z = v->z;
        a->on_ground = on_ground;
        if (!v->cool && cmd->buttons & CMD_GRENADE) {
            alien_shot(v, driver, halo_banshee_muzzles[2], 1);
            v->cool = HALO_BANSHEE_FUEL_CHAMBER;
        }
    }
    alien_plasma(v, driver, cmd);
}

static void warthog_gun(vehicle *v, int shooter, unsigned buttons)
{
    const unsigned period = TICK_HZ * HALO_WARTHOG_SPIN_MAX;
    const actor *a;
    int yaw, pitch, base_yaw, spread;
    fx sy, cy, sp, cp, forward;
    fx dir[3], from[3], pivot[3], hit;
    int kind;

    v->gun_phase += HALO_WARTHOG_ROF_MIN * HALO_WARTHOG_SPIN_MAX + HALO_WARTHOG_ROF_RANGE * v->gun_spin;
    if (shooter == NO_ACTOR || !(buttons & CMD_FIRE)) {
        if (v->gun_spin) --v->gun_spin;
        if (v->gun_phase > period) v->gun_phase = period;
        return;
    }
    if (v->gun_spin <= HALO_WARTHOG_SPIN_MAX - HALO_WARTHOG_SPIN_UP)
        v->gun_spin += HALO_WARTHOG_SPIN_UP;
    if (v->gun_phase < period) return;
    v->gun_phase -= period;

    a = &game.actors[shooter];
    yaw = a->yaw16 >> 4;
    pitch = a->pitch16 >> 4;
    base_yaw = v->yaw16 >> 4;
    sy = vbe_sin_q16(yaw);
    cy = vbe_sin_q16(yaw + 256);
    sp = vbe_sin_q16(pitch);
    cp = vbe_sin_q16(pitch + 256);
    forward = FX_MUL(HALO_WARTHOG_MUZZLE_FORWARD, cp) - FX_MUL(HALO_WARTHOG_MUZZLE_Y, sp);
    pivot[0] = v->x + FX_MUL(vbe_sin_q16(base_yaw), HALO_WARTHOG_PIVOT_FORWARD);
    pivot[1] = v->y + HALO_WARTHOG_PIVOT_Y;
    pivot[2] = v->z + FX_MUL(vbe_sin_q16(base_yaw + 256), HALO_WARTHOG_PIVOT_FORWARD);
    from[0] = pivot[0] + FX_MUL(sy, forward);
    from[1] = pivot[1] + FX_MUL(HALO_WARTHOG_MUZZLE_FORWARD, sp) + FX_MUL(HALO_WARTHOG_MUZZLE_Y, cp);
    from[2] = pivot[2] + FX_MUL(cy, forward);
    spread = HALO_WARTHOG_SPREAD_MIN + (HALO_WARTHOG_SPREAD_MAX - HALO_WARTHOG_SPREAD_MIN) *
             v->gun_spin / HALO_WARTHOG_SPIN_MAX;
    yaw += (int)(game_rand() % (2 * spread + 1)) - spread;
    pitch += (int)(game_rand() % (2 * spread + 1)) - spread;
    cp = vbe_sin_q16(pitch + 256);
    dir[0] = FX_MUL(vbe_sin_q16(yaw), cp);
    dir[1] = vbe_sin_q16(pitch);
    dir[2] = FX_MUL(vbe_sin_q16(yaw + 256), cp);
    kind = v->fired ? PROJ_WARTHOG : PROJ_WARTHOG_TRACE;
    if (++v->fired == HALO_WARTHOG_TRACE_EVERY) v->fired = 0;
    if (!world_ray(pivot, from, &hit)) {
        sim_launch(shooter, kind, from, dir, HALO_WARTHOG_BULLET_SPEED, HALO_WARTHOG_DAMAGE, 0, 2 * TICK_HZ);
        if (kind == PROJ_WARTHOG_TRACE) {
            fx tto[3] = {
                from[0] + FX_MUL(dir[0], 24 * FX_ONE),
                from[1] + FX_MUL(dir[1], 24 * FX_ONE),
                from[2] + FX_MUL(dir[2], 24 * FX_ONE)
            };
            int32_t thit;

            if (world_ray(from, tto, &thit)) {
                tto[0] = from[0] + FX_MUL(tto[0] - from[0], thit);
                tto[1] = from[1] + FX_MUL(tto[1] - from[1], thit);
                tto[2] = from[2] + FX_MUL(tto[2] - from[2], thit);
            }
            sim_tracer(from, tto, TRACER_CHAINGUN, 4);
            sim_effect(from[0], from[1], from[2], HALO_TANK_COAX_FX);
        }
    }
    if (shooter == link_player()) ++game.player_shots;
    halo_fire_sound(shooter, HALO_WAVE_VEHICLE_WARTHOG_FIRE_0, from[0], from[1], from[2]);
}

static void turret_tick(vehicle *v, const vehicle_def *d, const actor_cmd *cmd)
{
    int shooter = v->seat[0];
    actor *a = &game.actors[shooter];
    int step = cmd->turn * (TURN_SPEED / 5);

    if (step > d->turn) step = d->turn;
    if (step < -d->turn) step = -d->turn;
    v->gun_yaw16 = (v->gun_yaw16 + step) & 16383;
    v->gun_pitch16 += cmd->look * (LOOK_SPEED / 5);
    if (v->gun_pitch16 > HALO_TURRET_MAX_PITCH) v->gun_pitch16 = HALO_TURRET_MAX_PITCH;
    if (v->gun_pitch16 < HALO_TURRET_MIN_PITCH) v->gun_pitch16 = HALO_TURRET_MIN_PITCH;
    a->x = v->x;
    a->y = v->y + HALO_TURRET_SEAT_Y;
    a->z = v->z;
    a->on_ground = 1;
    a->yaw16 = v->gun_yaw16;
    a->pitch16 = v->gun_pitch16;

    if (!v->cool && (cmd->buttons & CMD_FIRE)) {
        const int32_t *muzzle = halo_turret_muzzles[v->fired % 3];
        int yaw = a->yaw16 >> 4, pitch = a->pitch16 >> 4;
        const int32_t pivot[3] = {0, HALO_TURRET_PIVOT_Y, HALO_TURRET_PIVOT_FORWARD};
        fx base[3], from[3], dir[3], hit;

        vehicle_marker(v, pivot, base);
        mounted_offset(base, muzzle, yaw, pitch, from);
        mounted_direction(yaw, pitch, dir);
        /* A barrel that crosses nearby geometry must not fire through it. */
        if (!world_ray(base, from, &hit)) {
            sim_effect(from[0], from[1], from[2], HALO_PR_IMPACT_FX);
            sim_launch(shooter, PROJ_TURRET, from, dir, HALO_TURRET_BOLT_SPEED,
                       HALO_TURRET_BOLT_DAMAGE, 0, 5 * TICK_HZ);
        }
        v->cool = ((v->fired % HALO_TURRET_ROF + 1) * TICK_HZ) / HALO_TURRET_ROF -
                  ((v->fired % HALO_TURRET_ROF) * TICK_HZ) / HALO_TURRET_ROF;
        if (++v->fired == 3 * HALO_TURRET_ROF) v->fired = 0;
        if (shooter == link_player()) ++game.player_shots;
        halo_fire_sound(shooter, HALO_WAVE_VEHICLE_TURRET_FIRE_0, from[0], from[1], from[2]);
    }
}

static fx approach(fx value, fx target, fx step)
{
    if (value < target) return target - value < step ? target : value + step;
    return value - target < step ? target : value - step;
}

static void scorpion_shot(vehicle *v, int driver, int coax)
{
    const int32_t *marker = coax ? halo_scorpion_coax_muzzle : halo_scorpion_shell_muzzle;
    int yaw = v->gun_yaw16 >> 4, pitch = v->gun_pitch16 >> 4;
    fx sy = vbe_sin_q16(yaw), cy = vbe_sin_q16(yaw + 256);
    fx sp = vbe_sin_q16(pitch), cp = vbe_sin_q16(pitch + 256);
    fx forward = FX_MUL(marker[2], cp) - FX_MUL(marker[1], sp);
    fx at[3], from[3], dir[3], hit;
    int kind;

    vehicle_tank_pivot(v, at);
    from[0] = at[0] + FX_MUL(sy, forward) + FX_MUL(cy, marker[0]);
    from[1] = at[1] + FX_MUL(marker[2], sp) + FX_MUL(marker[1], cp);
    from[2] = at[2] + FX_MUL(cy, forward) - FX_MUL(sy, marker[0]);
    if (world_ray(at, from, &hit)) {
        /* Keep the mounted weapon functional with its long barrel beside a wall. */
        fx fraction = hit > FX_ONE / 64 ? hit - FX_ONE / 64 : 0;

        for (int i = 0; i < 3; ++i) from[i] = at[i] + FX_MUL(from[i] - at[i], fraction);
    }
    sim_effect(from[0], from[1], from[2], coax ? HALO_TANK_COAX_FX : HALO_TANK_FLASH_FX);
    if (coax) {
        int spread = HALO_SCORPION_COAX_SPREAD_MIN +
                     (HALO_SCORPION_COAX_SPREAD_MAX - HALO_SCORPION_COAX_SPREAD_MIN) * v->gun_spin / 255;

        yaw += (int)(game_rand() % (2 * spread + 1)) - spread;
        pitch += (int)(game_rand() % (2 * spread + 1)) - spread;
    }
    cp = vbe_sin_q16(pitch + 256);
    dir[0] = FX_MUL(vbe_sin_q16(yaw), cp);
    dir[1] = vbe_sin_q16(pitch);
    dir[2] = FX_MUL(vbe_sin_q16(yaw + 256), cp);
    if (coax) {
        kind = v->fired ? PROJ_TANK_COAX : PROJ_TANK_COAX_TRACE;
        if (++v->fired == HALO_SCORPION_COAX_TRACE) v->fired = 0;
        sim_launch(driver, kind, from, dir, HALO_SCORPION_COAX_SPEED, HALO_SCORPION_COAX_DAMAGE,
                   0, HALO_SCORPION_COAX_LIFE);
        if (kind == PROJ_TANK_COAX_TRACE) {
            fx tto[3] = {
                from[0] + FX_MUL(dir[0], 26 * FX_ONE),
                from[1] + FX_MUL(dir[1], 26 * FX_ONE),
                from[2] + FX_MUL(dir[2], 26 * FX_ONE)
            };
            int32_t thit;

            if (world_ray(from, tto, &thit)) {
                tto[0] = from[0] + FX_MUL(tto[0] - from[0], thit);
                tto[1] = from[1] + FX_MUL(tto[1] - from[1], thit);
                tto[2] = from[2] + FX_MUL(tto[2] - from[2], thit);
            }
            sim_tracer(from, tto, TRACER_CHAINGUN, 4);
        }
    } else {
        const fx kick = 3072;
        fx tto[3] = {
            from[0] + FX_MUL(dir[0], 5 * FX_ONE),
            from[1] + FX_MUL(dir[1], 5 * FX_ONE),
            from[2] + FX_MUL(dir[2], 5 * FX_ONE)
        };
        int32_t thit;

        v->recoil_ticks = 8;
        v->vx -= FX_MUL(sy, kick);
        v->vz -= FX_MUL(cy, kick);
        if (world_ray(from, tto, &thit)) {
            tto[0] = from[0] + FX_MUL(tto[0] - from[0], thit);
            tto[1] = from[1] + FX_MUL(tto[1] - from[1], thit);
            tto[2] = from[2] + FX_MUL(tto[2] - from[2], thit);
        }
        sim_tracer(from, tto, TRACER_SNIPER, 4);
        sim_launch(driver, PROJ_TANK_SHELL, from, dir, HALO_SCORPION_SHELL_SPEED,
                   HALO_SCORPION_SHELL_DAMAGE, HALO_SCORPION_SHELL_RADIUS, HALO_SCORPION_SHELL_LIFE);
        halo_world_sound(HALO_WAVE_VEHICLE_SCORPION_SUSPENSION, v->x, v->y, v->z, HALO_WORLD_IMPACT);
    }
    if (driver == link_player()) ++game.player_shots;
    halo_fire_sound(driver, coax ? HALO_WAVE_VEHICLE_SCORPION_FIRE_1 : HALO_WAVE_VEHICLE_SCORPION_FIRE_0,
                    from[0], from[1], from[2]);
}

static void scorpion_tick(int index, vehicle *v, const vehicle_def *d, const actor_cmd *cmds)
{
    int driver = v->seat[SEAT_DRIVER], rider = v->seat[SEAT_GUNNER];
    const actor_cmd idle = {0};
    const actor_cmd *cmd = driver == NO_ACTOR ? &idle : &cmds[driver];
    fx target = cmd->forward > 0 ? d->top : cmd->forward < 0 ? -HALO_SCORPION_REVERSE : 0;
    int32_t turn = 0;

    if (v->cool) --v->cool;
    if (driver == NO_ACTOR && !v->vx && !v->vy && !v->vz && !v->tread_speed && !v->tread_turn &&
        !v->recoil_ticks && rider == NO_ACTOR)
        return;
    if ((target > 0 && v->tread_speed < 0) || (target < 0 && v->tread_speed > 0)) target = 0;
    v->tread_speed = approach(v->tread_speed, target, target ? d->accel : HALO_SCORPION_DECEL);
    v->tread_turn = approach(v->tread_turn, v->tread_speed ? d->top * cmd->strafe : 0, 2 * d->accel);
    if (v->tread_turn) {
        /* Differential steering: twice tread speed divided by track width, in radians. */
        turn = v->tread_turn * 5215 / HALO_SCORPION_TRACK;
        v->yaw16 = (v->yaw16 + turn) & 16383;
    }
    if (v->tread_speed || v->vx || v->vy || v->vz) {
        int yaw = v->yaw16 >> 4;
        fx sy = vbe_sin_q16(yaw), cy = vbe_sin_q16(yaw + 256);
        fx nx, nz, ground, ny;
        /* Vehicle bodies span wider slopes than the infantry step probe.
         * Use the source chassis ground-depth clearance during horizontal tests. */
        fx lift = HALO_SCORPION_GROUND_DEPTH;


        v->vx += FX_MUL(FX_MUL(sy, v->tread_speed) - v->vx, HALO_SCORPION_GRIP);
        v->vz += FX_MUL(FX_MUL(cy, v->tread_speed) - v->vz, HALO_SCORPION_GRIP);
        if (!v->tread_speed && fx_dist2d(v->vx, v->vz) < FX_ONE / 200) v->vx = v->vz = 0;
        v->vy -= GRAVITY;
        nx = v->x + v->vx;
        nz = v->z + v->vz;
        if (v->vx && world_blocked(nx, v->y + lift, v->z, d->radius, HALO_SCORPION_HEIGHT - lift)) {
            nx = v->x;
            v->vx = 0;
        }
        if (v->vz && world_blocked(nx, v->y + lift, nz, d->radius, HALO_SCORPION_HEIGHT - lift)) {
            nz = v->z;
            v->vz = 0;
        }
        ground = world_ground(nx, nz, v->y);
        ny = v->y + v->vy;
        if (ny <= ground) {
            ny = ground;
            v->vy = 0;
        }
        v->x = nx; v->y = ny; v->z = nz;
    }
    if (v->y < arena.death_floor) {
        destroy(index, NO_ACTOR);
        return;
    }
    if (rider != NO_ACTOR) {
        actor *a = &game.actors[rider];
        const actor_cmd *aim = &cmds[rider];
        int center = v->yaw16 - 4096;
        int delta = ((a->yaw16 + turn + aim->turn * (TURN_SPEED / 5) - center + 8192) & 16383) - 8192;
        fx at[3];

        if (delta < -HALO_SCORPION_PASS_YAW) delta = -HALO_SCORPION_PASS_YAW;
        if (delta > HALO_SCORPION_PASS_YAW) delta = HALO_SCORPION_PASS_YAW;
        a->yaw16 = (center + delta) & 16383;
        a->pitch16 += aim->look * (LOOK_SPEED / 5);
        if (a->pitch16 < HALO_SCORPION_PASS_PITCH_MIN) a->pitch16 = HALO_SCORPION_PASS_PITCH_MIN;
        if (a->pitch16 > HALO_SCORPION_PASS_PITCH_MAX) a->pitch16 = HALO_SCORPION_PASS_PITCH_MAX;
        vehicle_rider_position(a, at);
        a->x = at[0]; a->y = at[1]; a->z = at[2]; a->on_ground = 1;
    }
    if (driver != NO_ACTOR) {
        actor *a = &game.actors[driver];
        int fire = (cmd->buttons & CMD_FIRE) != 0;
        int coax = (cmd->buttons & CMD_GRENADE) != 0;
        int delta;
        fx at[3];

        vehicle_rider_position(a, at);
        a->x = at[0]; a->y = at[1]; a->z = at[2]; a->on_ground = 1;
        a->yaw16 = (a->yaw16 + cmd->turn * (TURN_SPEED / 5)) & 16383;
        a->pitch16 += cmd->look * (LOOK_SPEED / 5);
        if (a->pitch16 < HALO_SCORPION_PITCH_MIN) a->pitch16 = HALO_SCORPION_PITCH_MIN;
        if (a->pitch16 > HALO_SCORPION_PITCH_MAX) a->pitch16 = HALO_SCORPION_PITCH_MAX;
        delta = ((a->yaw16 - v->gun_yaw16 + 8192) & 16383) - 8192;
        v->gun_yaw16 = (v->gun_yaw16 + approach(0, delta, HALO_SCORPION_TURRET_TURN)) & 16383;
        v->gun_pitch16 = approach(v->gun_pitch16, a->pitch16, HALO_SCORPION_TURRET_TURN);
        if (coax) {
            v->gun_spin = (uint8_t)approach(v->gun_spin, 255, HALO_SCORPION_COAX_SPIN_UP);
            v->gun_phase += HALO_SCORPION_COAX_ROF;
            if (v->gun_phase >= TICK_HZ) {
                v->gun_phase -= TICK_HZ;
                scorpion_shot(v, driver, 1);
            }
        } else {
            v->gun_phase = TICK_HZ - HALO_SCORPION_COAX_ROF;
            v->gun_spin = (uint8_t)approach(v->gun_spin, 0, HALO_SCORPION_COAX_SPIN_DOWN);
        }
        if (fire && !v->tank_fire_held && !v->cool) {
            scorpion_shot(v, driver, 0);
            v->cool = HALO_SCORPION_CHAMBER;
        }
        v->tank_fire_held = (uint8_t)fire;
    } else {
        v->tank_fire_held = v->gun_spin = 0;
        v->gun_phase = TICK_HZ - HALO_SCORPION_COAX_ROF;
    }
}

/* The port uses the existing vehicle hull radius and height for the contact
 * sweep. A world ray keeps the expanded hull from reaching through BSP. */
static void vehicle_contact(int index, const vehicle *v, const vehicle_def *d, const fx before[3])
{
    int driver = v->seat[SEAT_DRIVER];
    fx step[3] = {v->x - before[0], v->y - before[1], v->z - before[2]};

    if ((unsigned)driver >= MAX_ACTORS || !v->alive || !(HALO_VEHICLE_CONTACT_MASK & (1u << v->kind)) ||
        !(step[0] || step[1] || step[2])) return;

    const actor *owner = &game.actors[driver];
    if (!owner->alive || owner->vehicle != index || owner->seat != SEAT_DRIVER) return;

    fx length2 = FX_MUL(step[0], step[0]) + FX_MUL(step[1], step[1]) + FX_MUL(step[2], step[2]);
    const fx height = v->kind == HALO_V_SCORPION ? HALO_SCORPION_HEIGHT : VEHICLE_H;
    const fx radius = d->radius + ACTOR_RADIUS;
    const fx body_threshold = FX_MUL(HALO_VEHICLE_CONTACT_BODY_SPEED, HALO_VEHICLE_CONTACT_BODY_SPEED);
    const fx rel_threshold = FX_MUL(HALO_VEHICLE_CONTACT_REL_SPEED, HALO_VEHICLE_CONTACT_REL_SPEED);
    const fx reach_x = radius + (step[0] < 0 ? -step[0] : step[0]);
    const fx reach_z = radius + (step[2] < 0 ? -step[2] : step[2]);

    for (int i = 0; i < MAX_ACTORS; ++i) {
        const actor *a = &game.actors[i];
        if (i == driver || !a->alive || a->spawn_guard || a->vehicle >= 0 ||
            (a->vehicle_exit_protect && a->last_vehicle == index) || game_allies(owner, a))
            continue;
        fx x = a->x - before[0], z = a->z - before[2];
        if (x < -reach_x || x > reach_x || z < -reach_z || z > reach_z) continue;
        if (length2 <= body_threshold) {
            fx dx = step[0] - a->vx, dy = step[1] - a->vy, dz = step[2] - a->vz;
            if (FX_MUL(dx, dx) + FX_MUL(dy, dy) + FX_MUL(dz, dz) <= rel_threshold) continue;
        }

        const fx y = a->y + ACTOR_HEIGHT / 2 - (before[1] + height / 2);
        const fx dot = FX_MUL(x, step[0]) + FX_MUL(y, step[1]) + FX_MUL(z, step[2]);
        fx t, hull[3], chest[3], hit;

        if (dot < 0) continue;
        t = dot >= length2 ? FX_ONE : fx_ratio(dot, length2);
        hull[0] = before[0] + FX_MUL(step[0], t);
        hull[1] = before[1] + FX_MUL(step[1], t);
        hull[2] = before[2] + FX_MUL(step[2], t);
        x = a->x - hull[0];
        z = a->z - hull[2];
        if (a->y >= hull[1] + height || a->y + ACTOR_HEIGHT <= hull[1] ||
            FX_MUL(x, x) + FX_MUL(z, z) >= FX_MUL(radius, radius)) continue;
        chest[0] = a->x; chest[1] = a->y + ACTOR_HEIGHT / 2; chest[2] = a->z;
        hull[1] += height / 2;
        if (!world_ray(hull, chest, &hit))
            sim_damage(i, driver, HALO_VEHICLE_CONTACT_DAMAGE, HALO_VEHICLE_CONTACT_SHIELD_PCT);
    }
}
/* Solid vehicle hull separation: prevent on-foot actors from walking into or
 * standing inside a vehicle's 3P hull/sprite while preserving splatter contact. */
static void vehicle_push_actors(int index, const vehicle *v, const vehicle_def *d)
{
    const fx height = v->kind == HALO_V_SCORPION ? HALO_SCORPION_HEIGHT : VEHICLE_H;
    const fx min_r = d->radius + ACTOR_RADIUS + 4096;
    int occupied = 0;

    if (!v->alive) return;
    for (int s = 0; s < d->seats; ++s) {
        if (v->seat[s] != NO_ACTOR) { occupied = 1; break; }
    }
    if (!occupied) return;
    for (int i = 0; i < MAX_ACTORS; ++i) {
        actor *a = &game.actors[i];
        fx dx, dz, dist, nx, nz;

        if (!a->alive || a->vehicle >= 0 ||
            (a->vehicle_exit_protect && a->last_vehicle == index))
            continue;
        if (a->y >= v->y + height || a->y + ACTOR_HEIGHT <= v->y)
            continue;
        dx = a->x - v->x;
        dz = a->z - v->z;
        if (dx <= -min_r || dx >= min_r || dz <= -min_r || dz >= min_r)
            continue;
        dist = fx_dist2d(dx, dz);
        if (dist >= min_r) continue;
        if (dist < 1024) {
            int yaw = (v->yaw16 >> 4) - 256;
            dx = vbe_sin_q16(yaw);
            dz = vbe_sin_q16(yaw + 256);
            dist = FX_ONE;
        }
        {
            int32_t d8 = dist >> 8;
            int32_t m8 = min_r >> 8;

            if (d8 <= 0) continue;
            nx = v->x + (((dx >> 8) * m8 / d8) << 8);
            nz = v->z + (((dz >> 8) * m8 / d8) << 8);
            if (!world_blocked(nx, a->y, nz, ACTOR_RADIUS, ACTOR_HEIGHT)) {
                a->x = nx;
                a->z = nz;
            } else {
                /* If pinned against a wall, slide tangentially around the hull. */
                fx tx = v->x + (((-dz >> 8) * m8 / d8) << 8);
                fx tz = v->z + (((dx >> 8) * m8 / d8) << 8);
                if (!world_blocked(tx, a->y, tz, ACTOR_RADIUS, ACTOR_HEIGHT)) {
                    a->x = tx;
                    a->z = tz;
                }
            }
            if (FX_MUL(a->vx, dx) + FX_MUL(a->vz, dz) < 0) {
                a->vx = 0;
                a->vz = 0;
            }
        }
    }
}
#endif

void vehicle_tick(const actor_cmd *cmds)
{
    int i, s;
#ifdef HALO_IMPORT
    unsigned setting = game.setup.vehicle_respawn;
    unsigned respawn_ticks = vehicle_respawn_seconds[setting < VEHICLE_RESPAWN_CHOICES ? setting : VEHICLE_RESPAWN_60] * TICK_HZ;
#endif

    for (i = 0; i < game.vehicle_count; i++) {
        vehicle *v = &game.vehicles[i];
        const vehicle_def *d = &vehicles[v->kind];
        int gunner;

#ifdef HALO_IMPORT
        vehicle_idle_return(v, d, respawn_ticks);
        if (!v->alive) continue;
        if (v->recoil_ticks) --v->recoil_ticks;
        const fx before[3] = {v->x, v->y, v->z};
        if (v->kind == HALO_V_GUN_TURRET) {
            if (v->cool) --v->cool;
            if (v->seat[0] != NO_ACTOR) turret_tick(v, d, &cmds[v->seat[0]]);
            continue;
        }
#else
        if (!v->alive) {
            if (--v->wait == 0) {
                v->alive = 1;
                v->health = d->health;
                v->x = v->home_x;
                v->y = v->home_y;
                v->z = v->home_z;
                v->yaw16 = v->home_yaw16;
                v->vx = v->vy = v->vz = 0;
            }
            continue;
        }
#endif
#ifdef HALO_IMPORT
        if (v->kind == HALO_V_GHOST) {
            ghost_tick(i, v, d, cmds);
            vehicle_contact(i, v, d, before);
            continue;
        }
        if (v->kind == HALO_V_BANSHEE) {
            banshee_tick(i, v, d, cmds);
            vehicle_contact(i, v, d, before);
            continue;
        }
        if (v->kind == HALO_V_SCORPION) {
            scorpion_tick(i, v, d, cmds);
            vehicle_contact(i, v, d, before);
            continue;
        }
#endif
        if (v->cool) {
            v->cool--;
#ifdef HALO_IMPORT
            if (!v->cool && v->fired == HALO_HOG_ROUNDS) v->fired = 0;
#endif
        }
        if (v->seat[0] != NO_ACTOR && d->top > 0) {
#ifdef HALO_IMPORT
            int32_t yaw = v->yaw16;
#endif
            drive(v, d, &cmds[v->seat[0]]);
#ifdef HALO_IMPORT
            game.actors[v->seat[0]].yaw16 += v->yaw16 - yaw;
            if (d->seats == VEHICLE_SEATS && v->seat[SEAT_PASSENGER] != NO_ACTOR)
                game.actors[v->seat[SEAT_PASSENGER]].yaw16 += v->yaw16 - yaw;
#endif
#ifdef HALO_IMPORT
        } else if (d->top > 0 && (v->vx || v->vy || v->vz || v->tread_speed)) {
#else
        } else if (d->top > 0) {
#endif
            actor_cmd idle = { 0, 0, 0, 0, 0 };

            drive(v, d, &idle);
        }
#ifdef HALO_IMPORT
        if (v->y < arena.death_floor) {
            destroy(i, NO_ACTOR);
            continue;
        }
#endif
        gunner = d->seats > 1 ? v->seat[1] : v->seat[0];
#ifndef HALO_IMPORT
        if (gunner != NO_ACTOR && d->gun >= 0 && !v->cool && cmds[gunner].buttons & CMD_FIRE) {
            fire_gun(i, v, d, gunner);
        }
#endif
        for (s = 0; s < d->seats; s++) {
            int who = v->seat[s];

            if (who != NO_ACTOR) {
                actor *a = &game.actors[who];

                a->x = v->x;
                a->y = v->y + (1 << 14);
                a->z = v->z;
#ifdef HALO_IMPORT
                a->y = v->y + (s == SEAT_GUNNER ? HALO_HOG_GUNNER_Y : HALO_HOG_DRIVER_Y);
                if (s == SEAT_PASSENGER) {
                    fx at[3];

                    vehicle_marker(v, halo_hog_passenger_seat, at);
                    a->x = at[0];
                    a->y = at[1];
                    a->z = at[2];
                }
#endif
                a->on_ground = 1;
                int turn = cmds[who].turn * (TURN_SPEED / 5);
#ifdef HALO_IMPORT
                if (s == SEAT_GUNNER) turn = approach(0, turn, HALO_HOG_GUNNER_TURN);
#endif
                a->yaw16 += turn;
                a->pitch16 += cmds[who].look * (LOOK_SPEED / 5);
#ifdef HALO_IMPORT
                if (s == SEAT_PASSENGER) {
                    int delta = ((a->yaw16 - v->yaw16 + 8192) & 16383) - 8192;

                    if (delta < -HALO_HOG_PASSENGER_YAW) delta = -HALO_HOG_PASSENGER_YAW;
                    if (delta > HALO_HOG_PASSENGER_YAW) delta = HALO_HOG_PASSENGER_YAW;
                    a->yaw16 = (v->yaw16 + delta) & 16383;
                    if (a->pitch16 < HALO_HOG_PASSENGER_PITCH_MIN) a->pitch16 = HALO_HOG_PASSENGER_PITCH_MIN;
                    if (a->pitch16 > HALO_HOG_PASSENGER_PITCH_MAX) a->pitch16 = HALO_HOG_PASSENGER_PITCH_MAX;
                    continue;
                }
                if (s == SEAT_GUNNER) {
                    if (a->pitch16 < HALO_HOG_GUNNER_PITCH_MIN) a->pitch16 = HALO_HOG_GUNNER_PITCH_MIN;
                    if (a->pitch16 > HALO_HOG_GUNNER_PITCH_MAX) a->pitch16 = HALO_HOG_GUNNER_PITCH_MAX;
                    continue;
                }
#endif
                if (a->pitch16 > PITCH_LIMIT * 16) a->pitch16 = PITCH_LIMIT * 16;
                if (a->pitch16 < -PITCH_LIMIT * 16) a->pitch16 = -PITCH_LIMIT * 16;
            }
        }
#ifdef HALO_IMPORT
        if (v->kind == HALO_V_WARTHOG)
            warthog_gun(v, gunner, gunner == NO_ACTOR ? 0 : cmds[gunner].buttons);
        else if (v->kind == HALO_V_ROCKET_HOG && gunner != NO_ACTOR && !v->cool &&
                 (cmds[gunner].buttons & CMD_FIRE))
            rocket_hog_shot(v, gunner);
        vehicle_contact(i, v, d, before);
        vehicle_push_actors(i, v, d);
#endif
    }
}
