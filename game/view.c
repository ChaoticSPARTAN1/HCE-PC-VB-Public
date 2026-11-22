/* What one player sees: the camera, and every sprite standing in the world. */
#include "game.h"
#ifdef HALO_IMPORT
#include "halo_actor_art.h"
#include "halo_portal_fields.h"

/* Render telemetry is separate from the deterministic match state. */
uint16_t halo_actor_frames[MAX_ACTORS];
static uint8_t actor_shots[MAX_ACTORS];

void view_clear_actor_shots(void)
{
    unsigned i;

    for (i = 0; i < MAX_ACTORS; ++i) actor_shots[i] = 0;
}

void view_capture_actor_shots(void)
{
    unsigned i;

    for (i = 0; i < MAX_ACTORS; ++i) {
        const actor *a = &game.actors[i];

        if (!a->alive || a->vehicle >= 0) actor_shots[i] = 0;
        else if (a->fire_flash == HALO_FIRE_TICKS) {
            int weapon = a->weapon[a->slot];

            /* A charged bolt has its own projectile effect. It has no
             * primary-shot muzzle flash in the source firing effect. */
            actor_shots[i] = weapon == HALO_W_PLASMA_PISTOL && a->charge_release ? 0 : (uint8_t)(weapon + 1);
        }
    }
}
#endif

static vbe_billboard boards[VBE_MAX_BILLBOARDS];
static int board_count;
static vbe_stats stats;

/* Pixel value to shade. Teams differ by brightness, not only by outline. */
static const uint8_t remap_bright[4] = { 0, 1, 2, 3 };
static const uint8_t remap_dim[4] = { 0, 3, 1, 2 };

static vbe_billboard *add(fx x, fx y, fx z, fx w, fx h, const vbe_sprite *sprite,
                         const uint8_t *remap, int flip)
{
    vbe_billboard *b;

    if (board_count >= VBE_MAX_BILLBOARDS || !sprite->w || !sprite->h) {
        return 0;
    }
    b = &boards[board_count++];
    b->x = x;
    b->y = y;
    b->z = z;
    b->width = w;
    b->height = h;
    b->sprite = sprite;
    b->remap = remap;
    b->flip = (uint8_t)flip;
    b->column_mask = 0;
    b->split_row = 0;
    b->lower_sprite = 0;
    return b;
}

/* Which of five drawn angles to show, and whether to mirror it. */
#ifndef HALO_IMPORT
static int view_index(int32_t facing, fx dx, fx dz, int *flip)
{
    int32_t rel = (fx_atan2(dx, dz) - facing + 512 + 64) & 1023;
    int32_t oct = rel >> 7;   /* 0: facing the camera, 4: facing away */

    *flip = oct > 4;
    return oct > 4 ? 8 - oct : oct;
}

#endif

#ifdef HALO_IMPORT
static vbe_billboard *add_rider(const actor *a, const actor *me, const uint8_t *remap, unsigned *pose)
{
    const vehicle *v = &game.vehicles[a->vehicle];
    const fx size = ACTOR_HEIGHT * 96 / 46;
    int row, facing, yaw = v->yaw16;
    fx at[3];

    if (v->kind == HALO_V_BANSHEE || (v->kind == HALO_V_SCORPION && a->seat == SEAT_DRIVER)) return 0;
#ifdef HALO_PASSENGER_MODELS
    if (vehicle_has_personal_weapon(a)) {
        int weapon = a->weapon[a->slot];
        const int scorpion = v->kind == HALO_V_SCORPION;

        if (weapon < 0 || weapon >= WEAPON_COUNT) weapon = HALO_W_PISTOL;
        row = scorpion * WEAPON_COUNT + weapon;
        if (scorpion) yaw -= 4096;
        vehicle_rider_position(a, at);
        facing = (((yaw >> 4) - fx_atan2(me->x - at[0], me->z - at[2]) + 64) & 1023) >> 7;
        *pose = (HALO_SEATED_SCORPION_RIFLE + 1 + row) * HALO_ACTOR_FACINGS + facing;
        return add(at[0], at[1] - halo_passenger_lifts[row] - ACTOR_HEIGHT * 16 / 46,
                   at[2], size, size, &halo_passenger_sprites[row * HALO_ACTOR_FACINGS + facing], remap, 0);
    }
#endif
    if (v->kind == HALO_V_SCORPION) {
        row = HALO_SEATED_SCORPION_RIFLE;
        yaw -= 4096;
    } else if (v->kind == HALO_V_GUN_TURRET) {
        row = HALO_SEATED_TURRET_GUNNER;
        yaw = v->gun_yaw16;
    } else if (v->kind == HALO_V_GHOST) {
        row = HALO_SEATED_GHOST_DRIVER;
    } else if (a->seat == SEAT_GUNNER) {
        row = HALO_SEATED_HOG_GUNNER;
        yaw = a->yaw16;
    } else if (a->seat == SEAT_PASSENGER) {
        int weapon = a->weapon[a->slot];

        if (weapon == HALO_W_PISTOL || weapon == HALO_W_PLASMA_PISTOL)
            row = HALO_SEATED_HOG_PISTOL;
        else if (weapon == HALO_W_ROCKET_LAUNCHER || weapon == HALO_W_FUEL_ROD)
            row = HALO_SEATED_HOG_MISSILE;
        else
            row = HALO_SEATED_HOG_RIFLE;
    } else {
        row = HALO_SEATED_HOG_DRIVER;
    }
    vehicle_rider_position(a, at);
    facing = (((yaw >> 4) - fx_atan2(me->x - at[0], me->z - at[2]) + 64) & 1023) >> 7;
    *pose = row * HALO_ACTOR_FACINGS + facing;
    return add(at[0], at[1] - halo_seated_lifts[row] - ACTOR_HEIGHT * 16 / 46,
               at[2], size, size, &halo_seated_riders[row * HALO_ACTOR_FACINGS + facing], remap, 0);
}

static void actor_camo(vbe_billboard *board, const actor *a)
{
    static const uint8_t masks[] = {0, 1, 5, 13, 0};

    if (board && a->camo_ticks) board->column_mask = masks[halo_camo_coverage(a)];
}

static unsigned source_pose(unsigned tick, unsigned duration, unsigned poses)
{
    unsigned period = (duration * TICK_HZ + 15) / 30;

    if (!period) return 0;
    return (tick % period) * poses / period;
}

static void actor_frame(const actor *a, unsigned kind, unsigned pose, unsigned facing)
{
    halo_actor_frames[a - game.actors] = (uint16_t)((kind << 8) | (pose << 3) | facing);
}

#ifdef HALO_ACTOR_LEG_PHASES
static int actor_move_direction(const actor *a)
{
    int32_t heading;

    if (!a->on_ground || a->crouched || a->ladder ||
        fx_dist2d(a->vx, a->vz) <= FX_ONE / 100)
        return -1;
    heading = fx_atan2(a->vx, a->vz) - (a->yaw16 >> 4);
    return ((heading + 128) & 1023) >> 8;
}

static void actor_legs(vbe_billboard *board, const actor *a, unsigned weapon, unsigned facing,
                       unsigned direction, unsigned upper_index)
{
    unsigned style, phase;

    if (!board) return;
    style = halo_actor_leg_styles[weapon];
    phase = source_pose(a->walk_phase, halo_actor_leg_source_frames[style][direction],
                        HALO_ACTOR_LEG_PHASES);
    if (upper_index)
        board->sprite = &halo_actor_leg_uppers[upper_index - 1];
    else
        board->split_row = HALO_ACTOR_LEG_ROW;
    board->lower_sprite = &halo_actor_leg_sprites[
        (((style * 4 + direction) * HALO_ACTOR_LEG_PHASES + phase) * HALO_ACTOR_FACINGS) + facing];
}
#endif
#endif

static void add_actor(const actor *a, const actor *me)
{
#ifdef HALO_IMPORT
    /* The 96px source cells put a standing actor's feet at y=80, and a
     * falling actor's anchor at y=64. Keep both across every weapon and pose. */
    const fx size = ACTOR_HEIGHT * 96 / 46;
    static const uint8_t allied[4] = {0, 1, 2, 2};
    const uint8_t *remap = a->team ? remap_bright : allied;
    const vbe_sprite *sprite;
    vbe_billboard *board;
    int weapon, facing, pose, pending_shot;
#ifdef HALO_ACTOR_LEG_PHASES
    int direction;
    int split_pose = -1;
#endif

    if (a->team >= 2) return;
    if (a->vehicle >= 0) {
        unsigned pose_index;
        vbe_billboard *board = add_rider(a, me, remap, &pose_index);

        if (board) {
            actor_frame(a, 0x30, pose_index / HALO_ACTOR_FACINGS, pose_index % HALO_ACTOR_FACINGS);
            actor_camo(board, a);
        }
        return;
    }
    facing = (((a->yaw16 >> 4) - fx_atan2(me->x - a->x, me->z - a->z) + 64) & 1023) >> 7;
    if (!a->alive) {
        unsigned age = RESPAWN_DELAY - a->respawn;
#ifdef HALO_ACTOR_DEATH_SOURCE_FRAMES
        pose = age * 30 * HALO_ACTOR_DEATH_POSES / (HALO_ACTOR_DEATH_SOURCE_FRAMES * TICK_HZ);
#else
        pose = age / 3;
#endif
        if (age >= RESPAWN_DELAY) return;
        if (pose >= HALO_ACTOR_DEATH_POSES) pose = HALO_ACTOR_DEATH_POSES - 1;
        sprite = &art_trooper_death[pose * HALO_ACTOR_FACINGS + facing];
        actor_frame(a, 0x20, pose, facing);
        add(a->x, a->y - ACTOR_HEIGHT * 32 / 46, a->z, size, size, sprite, remap, 0);
        return;
    }
    if (a->throw_ticks) {
        pose = halo_throw_pose(a->throw_ticks);
        sprite = &halo_trooper_throw[pose * HALO_ACTOR_FACINGS + facing];
        actor_frame(a, 0x10, pose, facing);
        actor_camo(add(a->x, a->y - ACTOR_HEIGHT * 16 / 46, a->z, size, size, sprite, remap, 0), a);
        return;
    }
    weapon = a->weapon[a->slot];
    if (weapon < 0 || weapon >= WEAPON_COUNT) weapon = HALO_W_PISTOL;
    pending_shot = actor_shots[a - game.actors] == weapon + 1;
#ifdef HALO_ACTOR_LEG_PHASES
    direction = actor_move_direction(a);
#endif
    if (a->melee) {
        pose = HALO_ACTOR_MELEE + (MELEE_TIME - a->melee) * 4 / MELEE_TIME;
    } else if (pending_shot || (a->fire_flash && (weapon != HALO_W_PLASMA_PISTOL || !a->charge_release))) {
        /* Match ticks can consume the whole flash between two view draws. */
        pose = HALO_ACTOR_FIRE + (pending_shot ? 0 :
            (HALO_FIRE_TICKS - a->fire_flash) * 4 / HALO_FIRE_TICKS);
#ifdef HALO_ACTOR_LEG_PHASES
        split_pose = HALO_ACTOR_SPLIT_FIRE + pose - HALO_ACTOR_FIRE;
#endif
    } else if (a->reload) {
        unsigned duration = weapons[weapon].reload_ticks;
        pose = HALO_ACTOR_RELOAD + (duration && a->reload <= duration ? (duration - a->reload) * 4 / duration : 0);
#ifdef HALO_ACTOR_LEG_PHASES
        split_pose = HALO_ACTOR_SPLIT_RELOAD + pose - HALO_ACTOR_RELOAD;
#endif
#ifdef HALO_ACTOR_CHAMBER_SOURCE_FRAMES
    } else if (weapon == HALO_W_SHOTGUN && a->shotgun_chamber &&
               a->shotgun_chamber <= HALO_SHOTGUN_CHAMBER_TICKS) {
        unsigned age = HALO_SHOTGUN_CHAMBER_TICKS - a->shotgun_chamber;

        pose = age * HALO_ACTOR_CHAMBER_POSES / HALO_SHOTGUN_CHAMBER_TICKS;
        sprite = &halo_trooper_chamber[pose * HALO_ACTOR_FACINGS + facing];
        actor_frame(a, 0x40, pose, facing);
        board = add(a->x, a->y - ACTOR_HEIGHT * 16 / 46, a->z, size, size, sprite, remap, 0);
#ifdef HALO_ACTOR_LEG_PHASES
        if (direction >= 0) actor_legs(board, a, weapon, facing, direction, 0);
#endif
        actor_camo(board, a);
        return;
#endif
    } else if (!a->on_ground && !a->ladder) {
        pose = HALO_ACTOR_AIR + (a->vy < 0);
    } else if (a->crouched) {
#ifdef HALO_ACTOR_DEATH_SOURCE_FRAMES
        pose = HALO_ACTOR_CROUCH + source_pose(game.tick, halo_actor_source_frames[weapon][2], 2);
#else
        pose = HALO_ACTOR_CROUCH + ((game.tick >> 4) & 1);
#endif
    } else if (a->ladder || fx_dist2d(a->vx, a->vz) > FX_ONE / 100) {
#ifdef HALO_ACTOR_LEG_PHASES
        if (direction > 0) {
            pose = HALO_ACTOR_IDLE + source_pose(game.tick, halo_actor_source_frames[weapon][0], 2);
            split_pose = HALO_ACTOR_SPLIT_IDLE + pose - HALO_ACTOR_IDLE;
        } else
#endif
#ifdef HALO_ACTOR_DEATH_SOURCE_FRAMES
        pose = HALO_ACTOR_WALK + source_pose(a->walk_phase, halo_actor_source_frames[weapon][1], 8);
#else
        pose = HALO_ACTOR_WALK + ((a->walk_phase >> 1) & 7);
#endif
    } else {
#ifdef HALO_ACTOR_DEATH_SOURCE_FRAMES
        pose = HALO_ACTOR_IDLE + source_pose(game.tick, halo_actor_source_frames[weapon][0], 2);
#else
        pose = HALO_ACTOR_IDLE + ((game.tick >> 4) & 1);
#endif
    }
    sprite = &art_trooper[(weapon * HALO_ACTOR_POSES + pose) * HALO_ACTOR_FACINGS + facing];
    actor_frame(a, weapon, pose, facing);
    board = add(a->x, a->y - ACTOR_HEIGHT * 16 / 46, a->z, size, size, sprite, remap, 0);
#ifdef HALO_ACTOR_LEG_PHASES
    if (direction >= 0 && split_pose >= 0)
        actor_legs(board, a, weapon, facing, direction, halo_actor_leg_upper_index[weapon][split_pose][facing]);
#endif
    actor_camo(board, a);
#else
    int flip, view, pose;
    const uint8_t *remap = a->team ? remap_dim : remap_bright;

    if (a->team >= 2) {
        return;
    }
    if (!a->alive) {
        if (a->respawn + 25 > RESPAWN_DELAY) {
            add(a->x, a->y, a->z, 2 << 16, 3 << 14, &art_trooper[4 * 5], remap, 0);
        }
        return;
    }
    if (a->vehicle >= 0) {
        return;
    }
    view = view_index(a->yaw16 >> 4, me->x - a->x, me->z - a->z, &flip);
    pose = a->fire_flash ? 3 : (a->vx | a->vz) ? 1 + ((a->walk_phase >> 2) & 1) : 0;
    add(a->x, a->y, a->z, 1 << 16, a->crouched ? (5 << 14) : ACTOR_HEIGHT,
        &art_trooper[pose * 5 + view], remap, flip);
#endif
}

#ifdef HALO_IMPORT
static void add_vehicles(const actor *me, const vbe_camera *cam)
{
    fx sy = vbe_sin_q16(cam->yaw), cy = vbe_sin_q16(cam->yaw + 256);
    fx sp = vbe_sin_q16(cam->pitch), cp = vbe_sin_q16(cam->pitch + 256);
    fx fwd_x = FX_MUL(sy, cp), fwd_z = FX_MUL(cy, cp);
    int i;

    for (i = 0; i < game.vehicle_count; i++) {
        const vehicle *v = &game.vehicles[i];
        fx width = 432584; /* 48 source pixels at 22.1646 px per Halo unit. */
        fx dx = cam->x - v->x, dz = cam->z - v->z;
        int facing, above, flip;

        if (!v->alive || (me->vehicle == i && me->seat != SEAT_DRIVER)) continue;
        /* The billboard projects its base point. Avoid consuming a slot
         * when that point is behind the camera, in both eyes. */
        if (FX_MUL(-dx, fwd_x) + FX_MUL(v->y - cam->y, sp) + FX_MUL(-dz, fwd_z) <= 0) continue;
        if (v->kind == HALO_V_SCORPION) {
            fx pivot[3];
            int angle = fx_atan2(dx, dz);
            int elevation = fx_atan2(cam->y - v->y, fx_dist2d(dx, dz));
            int turret_angle, turret_elev, cell;
            fx side, bottom;

            vehicle_tank_pivot(v, pivot);
            turret_angle = fx_atan2(cam->x - pivot[0], cam->z - pivot[2]);
            turret_elev = fx_atan2(cam->y - pivot[1], fx_dist2d(cam->x - pivot[0], cam->z - pivot[2]));
            if (turret_elev >= 512) turret_elev -= 1024;
            turret_elev -= v->gun_pitch16 >> 4;
            cell = 27 + (turret_elev < -17 ? 0 : turret_elev > 17 ? 32 : 16) +
                   (((turret_angle - (v->gun_yaw16 >> 4) + 32) & 1023) >> 6);
            width = HALO_SCORPION_WIDTH;
            add(pivot[0], pivot[1] - width / 2, pivot[2], width, width,
                &halo_scorpion_sprites[cell], remap_bright, 0);
            if (elevation >= 512) elevation -= 1024;
            facing = ((angle - (v->yaw16 >> 4) + 32) & 1023) >> 6;
            flip = facing > 8;
            if (flip) facing = 16 - facing;
            cell = (elevation < -17 ? 0 : elevation > 17 ? 18 : 9) + facing;
            side = (flip ? -halo_scorpion_anchors[cell][0] : halo_scorpion_anchors[cell][0]) * width / 48;
            bottom = halo_scorpion_anchors[cell][1] * width / 48;
            add(v->x + FX_MUL(cy, side), v->y - bottom, v->z - FX_MUL(sy, side),
                width, width, &halo_scorpion_sprites[cell], remap_bright, flip);
            continue;
        }
        if (v->kind == HALO_V_GUN_TURRET) {
            int angle = fx_atan2(dx, dz);
            int elev = fx_atan2(cam->y - v->y - HALO_TURRET_PIVOT_Y, fx_dist2d(dx, dz));
            int tilt, aim_facing, aim_flip;

            if (elev >= 512) elev -= 1024;
            tilt = elev - (v->gun_pitch16 >> 4);
            aim_facing = ((angle - (v->gun_yaw16 >> 4) + 32) & 1023) >> 6;
            aim_flip = aim_facing > 8;
            if (aim_flip) aim_facing = 16 - aim_facing;
            facing = ((angle - (v->yaw16 >> 4) + 32) & 1023) >> 6;
            flip = facing > 8;
            if (flip) facing = 16 - facing;
            width = 388102; /* 48 source pixels at 24.7058 px per Halo unit. */
            /* Billboards at the same depth are drawn front to back. */
            add(v->x, v->y, v->z, width, width * 2 / 3,
                &halo_turret_sprites[27 + (tilt < -17 ? 0 : tilt > 17 ? 18 : 9) + aim_facing],
                remap_bright, aim_flip);
            add(v->x, v->y, v->z, width, width * 2 / 3,
                &halo_turret_sprites[(elev < -17 ? 0 : elev > 17 ? 18 : 9) + facing], remap_bright, flip);
            continue;
        }
        facing = ((fx_atan2(dx, dz) - (v->yaw16 >> 4) + 32) & 1023) >> 6;
        above = cam->y - v->y > fx_dist2d(dx, dz) / 9;
        flip = facing > 8;
        if (flip) facing = 16 - facing;
        if (v->kind == HALO_V_GHOST || v->kind == HALO_V_BANSHEE) {
            int banshee = v->kind == HALO_V_BANSHEE;
            if (banshee) {
                int elevation = fx_atan2(cam->y - v->y, fx_dist2d(dx, dz));
                if (elevation >= 512) elevation -= 1024;
                elevation -= v->gun_pitch16 >> 4;
                above = elevation < -17 ? 0 : elevation > 17 ? 2 : 1;
            }
            int cell = above * 9 + facing;
            const vbe_sprite *sprite = &(banshee ? halo_banshee_sprites : halo_ghost_sprites)[cell];
            const int8_t *anchor = (banshee ? halo_banshee_anchors : halo_ghost_anchors)[cell];
            width = banshee ? HALO_BANSHEE_WIDTH : HALO_GHOST_WIDTH;
            fx side = (flip ? -anchor[0] : anchor[0]) * width / sprite->w;
            fx bottom = anchor[1] * width / sprite->w;

            add(v->x + FX_MUL(cy, side), v->y - bottom, v->z - FX_MUL(sy, side),
                width, width * sprite->h / sprite->w,
                sprite, remap_bright, flip);
        } else {
            add(v->x, v->y, v->z, width, width * 35 / 48,
                &(v->kind == HALO_V_WARTHOG ? halo_warthog_sprites : art_vehicles)[above * 9 + facing],
                remap_bright, flip);
        }
    }
}

static void draw_portal_field(const vbe_camera *cam, unsigned index)
{
    const halo_portal_field *field = &halo_portal_fields[index];
    const unsigned view = ((fx_atan2(cam->x - field->x, cam->z - field->z) -
                            256 - field->yaw + 64) & 1023) >> 7;
    const unsigned phase = ((game.tick + index * 3) >> 3) & 3;
    vbe_billboard *placed = add(field->x, field->y, field->z,
                                HALO_PORTAL_FIELD_WIDTH, HALO_PORTAL_FIELD_HEIGHT,
                                &halo_portal_field_sprites[view][phase], remap_bright, 0);

    if (placed) placed->column_mask = VBE_BILLBOARD_GLOW;
}

static void add_portal_fields(const vbe_camera *cam)
{
    enum { MAX_FIELDS = 2, CENTER_PROBES = 8, SECOND_FIELD_SEARCH = 3, EDGE_FIELDS = 4 };
    struct { unsigned index; fx depth; } nearby[CENTER_PROBES];
    const unsigned first = halo_portal_field_offsets[game.setup.arena];
    const unsigned end = halo_portal_field_offsets[game.setup.arena + 1];
    const int initial = board_count;
    const int limit = board_count + MAX_FIELDS < VBE_MAX_BILLBOARDS ?
                      board_count + MAX_FIELDS : VBE_MAX_BILLBOARDS;
    const fx from[3] = {cam->x, cam->y, cam->z};
    fx sy, cy, sp, cp, zx, zz, yx, yz;
    unsigned i, count = 0, blocked = 0;
    int32_t hit;

    if (first == end || board_count == limit) return;
    sy = vbe_sin_q16(cam->yaw);
    cy = vbe_sin_q16(cam->yaw + 256);
    sp = vbe_sin_q16(cam->pitch);
    cp = vbe_sin_q16(cam->pitch + 256);
    zx = FX_MUL(sy, cp);
    zz = FX_MUL(cy, cp);
    yx = -FX_MUL(sy, sp);
    yz = -FX_MUL(cy, sp);
    for (i = first; i < end; ++i) {
        const halo_portal_field *field = &halo_portal_fields[i];
        const fx dx = field->x - cam->x;
        const fx dy = field->y - cam->y;
        const fx dz = field->z - cam->z;
        const fx depth = FX_MUL(dx, zx) + FX_MUL(dy, sp) + FX_MUL(dz, zz);
        const fx extent = depth >> cam->zoom_shift;
        fx x, y, vertical;
        unsigned slot;

        if (depth < FX_NEAR || depth >= 48 * FX_ONE) continue;
        if (count == CENTER_PROBES && depth >= nearby[count - 1].depth) continue;
        x = FX_MUL(dx, cy) - FX_MUL(dz, sy);
        if (x < -extent - HALO_PORTAL_FIELD_WIDTH || x > extent + HALO_PORTAL_FIELD_WIDTH) continue;
        y = FX_MUL(dx, yx) + FX_MUL(dy, cp) + FX_MUL(dz, yz);
        vertical = (extent >> 1) + (extent >> 3) + HALO_PORTAL_FIELD_WIDTH;
        if (y > vertical || y + HALO_PORTAL_FIELD_HEIGHT < -vertical) continue;

        slot = count == CENTER_PROBES ? count - 1 : count++;
        while (slot && depth < nearby[slot - 1].depth) {
            nearby[slot] = nearby[slot - 1];
            --slot;
        }
        nearby[slot].index = i;
        nearby[slot].depth = depth;
    }
    for (i = 0; i < count && board_count < limit; ++i) {
        const halo_portal_field *field = &halo_portal_fields[nearby[i].index];
        const fx center[3] = {field->x, field->y + HALO_PORTAL_FIELD_HEIGHT / 2, field->z};

        if (!world_ray(from, center, &hit)) draw_portal_field(cam, nearby[i].index);
        else blocked |= 1u << i;
        /* Expand past nearby occluders only until one field can draw. */
        if (board_count > initial && i + 1 >= SECOND_FIELD_SEARCH) return;
    }
    if (board_count > initial) return;
    /* A doorway edge may hide all centers and leave nearby fields partly
     * visible. Limit both passes to 16 rays. The BSP clips queued fields. */
    for (i = 0; i < count && i < EDGE_FIELDS && board_count < limit; ++i) {
        const halo_portal_field *field = &halo_portal_fields[nearby[i].index];
        const fx side_x = FX_MUL(cy, HALO_PORTAL_FIELD_WIDTH / 3);
        const fx side_z = FX_MUL(sy, HALO_PORTAL_FIELD_WIDTH / 3);
        fx edge[3] = {field->x + side_x, field->y + HALO_PORTAL_FIELD_HEIGHT / 2, field->z - side_z};

        if (!(blocked & (1u << i))) continue;
        if (world_ray(from, edge, &hit)) {
            edge[0] = field->x - side_x;
            edge[2] = field->z + side_z;
            if (world_ray(from, edge, &hit)) continue;
        }
        draw_portal_field(cam, nearby[i].index);
    }
}

static void add_pickups(const vbe_camera *cam)
{
    const fx width = 3 << 14, height = 1 << 15;
    const fx sy = vbe_sin_q16(cam->yaw), cy = vbe_sin_q16(cam->yaw + 256);
    const fx sp = vbe_sin_q16(cam->pitch), cp = vbe_sin_q16(cam->pitch + 256);
    const fx zx = FX_MUL(sy, cp), zz = FX_MUL(cy, cp);
    const fx yx = -FX_MUL(sy, sp), yz = -FX_MUL(cy, sp);
    const int first = board_count;
    fx depths[VBE_MAX_BILLBOARDS];
    int i;

    if (first == VBE_MAX_BILLBOARDS) return;
    for (i = 0; i < game.pickup_count; ++i) {
        const pickup *p = &game.pickups[i];
        fx dx, dy, dz, depth, extent, x, y;
        int slot = board_count;

        if (!p->active) continue;
        dx = p->x - cam->x;
        dy = p->y - cam->y;
        dz = p->z - cam->z;
        depth = FX_MUL(dx, zx) + FX_MUL(dy, sp) + FX_MUL(dz, zz);
        if (depth < FX_NEAR * 2) continue;
        extent = depth >> cam->zoom_shift;
        if (extent > 49 * FX_ONE) continue; /* projects to under two rows */
        x = FX_MUL(dx, cy) + FX_MUL(dz, -sy);
        if (x > extent + width / 2 + cam->eye_half + 512 ||
            x < -extent - width / 2 - cam->eye_half - 512) continue;
        y = FX_MUL(dx, yx) + FX_MUL(dy, cp) + FX_MUL(dz, yz);
        /* A slightly wider vertical bound leaves room for projection rounding. */
        extent = (extent >> 1) + (extent >> 3) + 512;
        if (y > extent || y + height < -extent) continue;

        if (slot == VBE_MAX_BILLBOARDS) {
            int j;

            slot = first;
            for (j = first + 1; j < board_count; ++j) {
                if (depths[j] > depths[slot]) slot = j;
            }
            if (depth >= depths[slot]) continue;
        } else {
            ++board_count;
        }
        depths[slot] = depth;
        boards[slot] = (vbe_billboard){
            .x = p->x, .y = p->y, .z = p->z, .width = width, .height = height,
            .sprite = &art_items[p->kind], .remap = remap_bright
        };
    }
}
#endif

static void build_list(const actor *me, int player, const vbe_camera *cam)
{
    int i;

    board_count = 0;
    for (i = 0; i < MAX_ACTORS; i++) {
#ifdef HALO_IMPORT
        halo_actor_frames[i] = UINT16_MAX;
#endif
        if (i != player) {
            add_actor(&game.actors[i], me);
        }
    }
#ifdef HALO_IMPORT
    /* Reserve room for the objectives before effects and pickups fill the list. */
    if (game.setup.rule == RULE_BEACON) {
        static const uint8_t blue[4] = {0, 1, 1, 2};

        for (i = 0; i < 2; i++) {
            const beacon *f = &game.beacons[i];

            if (f->carrier == player) continue;
            add(f->x, f->y, f->z, 98304, 147456, &halo_flag_sprites[i], i ? blue : remap_bright, 0);
        }
    } else if (game.setup.rule == RULE_ODDBALL && game.tick >= ODDBALL_START) {
        const beacon *ball = &game.beacons[CARRY_ODDBALL];

        if (ball->carrier != player)
            add(ball->x, ball->y + (ball->carrier >= 0 ? ACTOR_HEIGHT : 0), ball->z,
                FX_ONE * 3 / 4, FX_ONE * 3 / 4, &halo_ball_sprite, remap_bright, 0);
    } else if (game.setup.rule == RULE_ZONE && arena.head->zones) {
        const zone_point *hill = &arena.zones[game.zone_index];
        const nav_point *outline = arena.hill_vertices + hill->first;
        const uint8_t *shade = game.zone_owner < 2 && game.zone_owner != me->team ? remap_dim : remap_bright;
        unsigned j, posts = hill->count < 8 ? hill->count : 8;

        add(hill->x, hill->y, hill->z, FX_ONE / 2, 2 * FX_ONE, &halo_hill_marker, shade, 0);
        for (j = 0; j < posts; ++j) {
            const nav_point *p = &outline[j * hill->count / posts];

            add(p->x, p->y, p->z, FX_ONE / 3, FX_ONE, &halo_hill_marker, shade, 0);
        }
    }
#else
    (void)cam;
    for (i = 0; i < game.vehicle_count; i++) {
        const vehicle *v = &game.vehicles[i];
        int flip, view;
        fx size;

        if (!v->alive || (me->vehicle >= 0 && &game.vehicles[me->vehicle] == v)) {
            continue;
        }
        view = view_index(v->yaw16 >> 4, me->x - v->x, me->z - v->z, &flip);
        size = vehicles[v->kind].radius * 2 + (1 << 15);
        add(v->x, v->y, v->z, size, size * 3 / 4, &art_vehicles[v->kind * 5 + view],
            remap_bright, flip);
    }
#endif
    for (i = 0; i < MAX_EFFECTS; i++) {
        const effect *e = &game.effects[i];

        if (e->age) {
#ifdef HALO_IMPORT
            const halo_fx_anim *anim = &halo_effects[e->kind];
            if (anim->count) {
                const vbe_sprite *sprite = &anim->frames[(e->age - 1) / anim->frame_ticks];
                fx size = (fx)anim->size_quarters << 14;
                add(e->x, e->y - (size >> 1), e->z, size,
                    size * sprite->h / sprite->w, sprite, remap_bright, 0);
            }
#else
            fx size = e->kind ? (fx)(e->age + 2) << 15 : 1 << 15;
            add(e->x, e->y - size / 2, e->z, size, size, &art_effects[e->kind], remap_bright, 0);
#endif
        }
    }
    for (i = 0; i < MAX_PROJ; i++) {
        const projectile *p = &game.proj[i];

        if (p->kind != PROJ_NONE) {
            const vbe_sprite *sprite = &art_effects[2];
#ifdef HALO_IMPORT
            if (p->kind == PROJ_FRAG) sprite = &art_items[10];
            if (p->kind == PROJ_MINE) sprite = &art_items[11];
            if (p->kind >= PROJ_ROCKET && p->kind <= PROJ_SWARM)
                sprite = &halo_projectile_sprites[p->kind - PROJ_ROCKET];
            else if (p->kind == PROJ_HOG_ROCKET)
                sprite = &halo_projectile_sprites[0];
            if (p->kind == PROJ_WARTHOG || p->kind == PROJ_TANK_COAX) continue;
            if (p->kind == PROJ_WARTHOG_TRACE) sprite = halo_effects[HALO_AR_TRACE_FX].frames;
            else if (p->kind == PROJ_TANK_SHELL || p->kind == PROJ_TANK_COAX_TRACE)
                sprite = &halo_tank_projectiles[p->kind == PROJ_TANK_COAX_TRACE];
            else if (p->kind == PROJ_TURRET || p->kind == PROJ_GHOST)
                sprite = &halo_projectile_sprites[3]; /* Both use the plasma contrail in the GBA bake. */
            else if (p->kind == PROJ_BANSHEE_FUEL)
                sprite = &halo_projectile_sprites[PROJ_BOMB - PROJ_ROCKET];
            else if (p->kind >= PROJ_PLASMA)
                sprite = &halo_projectile_sprites[p->kind - PROJ_PLASMA + 3];
            if (p->kind == PROJ_OVERCHARGE) {
                const fx size = FX_ONE * 3 / 4;
                add(p->x, p->y - size / 2, p->z, size, size, sprite, remap_bright, 0);
                continue;
            }
            if (p->kind == PROJ_FLAME || p->kind == PROJ_BOMB || p->kind == PROJ_BANSHEE_FUEL) {
                add(p->x, p->y - (1 << 14), p->z, 1 << 15, 1 << 15, sprite, remap_bright, 0);
                continue;
            }
#endif
            add(p->x, p->y - (1 << 13), p->z, 1 << 14, 1 << 14, sprite, remap_bright, 0);
        }
    }
#ifdef HALO_IMPORT
    add_vehicles(me, cam);
    add_portal_fields(cam);
    add_pickups(cam);
#else
    for (i = 0; i < game.pickup_count; i++) {
        const pickup *p = &game.pickups[i];

        if (p->active) {
            add(p->x, p->y, p->z, 3 << 14, 1 << 15, &art_items[p->kind], remap_bright, 0);
        }
    }
    if (game.setup.rule == RULE_BEACON) {
        for (i = 0; i < 2; i++) {
            const beacon *f = &game.beacons[i];

            add(f->x, f->y, f->z, 1 << 15, 2 << 16, &art_effects[3], i ? remap_dim : remap_bright, 0);
        }
    }
#endif
}

#ifdef HALO_IMPORT
uint8_t halo_hud_targeted;
int16_t halo_vehicle_sight_x, halo_vehicle_sight_y;
static uint32_t chase_tick;
static fx chase_fraction;
static int8_t chase_vehicle = -1, chase_player;

static void chase_destination(const vehicle *v, const vbe_camera *cam, fx sy, fx cy, fx at[3])
{
    int pitch = ((cam->pitch + 512) & 1023) - 512;
    int point = pitch + 256;
    fx local[3];

    if (point < 0) point = 0;
    if (point >= 512) point = 511;
    const int32_t (*track)[3] = halo_chase_points[v->kind];
    const int32_t *lo = track[point >> 6], *hi = track[(point >> 6) + 1];
    int weight = point & 63;

    for (int i = 0; i < 3; ++i) local[i] = lo[i] + ((hi[i] - lo[i]) * weight >> 6);
    at[0] = v->x + FX_MUL(cy, local[0]) + FX_MUL(sy, local[2]);
    at[1] = v->y + local[1];
    at[2] = v->z - FX_MUL(sy, local[0]) + FX_MUL(cy, local[2]);
}

static void vehicle_sight_offset(const actor *me, const vbe_camera *cam)
{
    fx from[3], dir[3], to[3], hit;

    if (!vehicle_sight(me, from, dir)) return;
    fx range = halo_vehicle_sight_ranges[game.vehicles[me->vehicle].kind];
    for (int i = 0; i < 3; ++i) to[i] = from[i] + FX_MUL(dir[i], range);
    if (world_ray(from, to, &hit))
        for (int i = 0; i < 3; ++i) to[i] = from[i] + FX_MUL(to[i] - from[i], hit);
    fx sy = vbe_sin_q16(cam->yaw), cy = vbe_sin_q16(cam->yaw + 256);
    fx sp = vbe_sin_q16(cam->pitch), cp = vbe_sin_q16(cam->pitch + 256);
    fx dx = to[0] - cam->x, dy = to[1] - cam->y, dz = to[2] - cam->z;
    fx side = FX_MUL(dx, cy) - FX_MUL(dz, sy);
    fx depth = FX_MUL(dx, sy) + FX_MUL(dz, cy);
    fx up = FX_MUL(dy, cp) - FX_MUL(depth, sp);
    fx forward = FX_MUL(depth, cp) + FX_MUL(dy, sp);
    int divisor = forward > FX_ONE / 32 ? forward >> 8 : FX_ONE / 32 >> 8;
    int x = (side >> 8) * (VBE_W / 2) / divisor;
    int y = -(up >> 8) * (VBE_W / 2) / divisor;

    halo_vehicle_sight_x = x < -168 ? -168 : x > 168 ? 168 : x;
    halo_vehicle_sight_y = y < -70 ? -70 : y > 70 ? 70 : y;
}

static int view_targeted(const vbe_camera *cam, int player, int weapon)
{
    const actor *me = &game.actors[player];
    const fx range = halo_reticle_tunings[weapon].range;
    fx sy = vbe_sin_q16(cam->yaw), cy = vbe_sin_q16(cam->yaw + 256);
    fx sp = vbe_sin_q16(cam->pitch), cp = vbe_sin_q16(cam->pitch + 256);
    fx fwd_x = FX_MUL(sy, cp), fwd_z = FX_MUL(cy, cp);
    const fx from[3] = { cam->x, cam->y, cam->z };
    fx nearest = range;
    int index, target = -1;

    for (index = 0; index < MAX_ACTORS; ++index) {
        const actor *other = &game.actors[index];
        fx dx, dy, dz, forward, side, up;

        if (index == player || !other->alive || game_allies(other, me) ||
            other->team >= 2 || !halo_camo_visibility(other)) continue;
        dx = other->x - cam->x;
        dy = other->y + ACTOR_HEIGHT / 2 - cam->y;
        dz = other->z - cam->z;
        forward = FX_MUL(dx, fwd_x) + FX_MUL(dy, sp) + FX_MUL(dz, fwd_z);
        if (forward <= 0 || forward >= nearest) continue;
        side = FX_MUL(dx, cy) - FX_MUL(dz, sy);
        if (side <= -ACTOR_RADIUS || side >= ACTOR_RADIUS) continue;
        up = FX_MUL(dy, cp) - FX_MUL(FX_MUL(dx, sy) + FX_MUL(dz, cy), sp);
        if (up <= -ACTOR_HEIGHT / 2 || up >= ACTOR_HEIGHT / 2) continue;
        nearest = forward;
        target = index;
    }
    if (target >= 0) {
        const actor *other = &game.actors[target];
        const fx to[3] = {other->x, other->y + ACTOR_HEIGHT / 2, other->z};
        int32_t hit;

        return !world_ray(from, to, &hit);
    }
    return 0;
}

static void draw_objective_waypoint(const vbe_camera *cam, int player, uint32_t *left, uint32_t *right)
{
    const actor *me = &game.actors[player];
    const nav_point *target = 0;
    nav_point objective;
    fx dx, dy, dz, side, up, forward, limit, sy, cy, sp, cp;
    unsigned kind = 0;
    int x, y, parallax;

    if (!me->alive) return;
    if (game.setup.rule == RULE_RACE) {
        target = race_target(player);
    } else if (game.setup.rule == RULE_ZONE && arena.head->zones) {
        const zone_point *hill = &arena.zones[game.zone_index];

        if (world_in_hill(hill, me)) return;
        objective = (nav_point){hill->x, hill->bottom, hill->z};
        target = &objective;
    } else if (game.setup.rule == RULE_BEACON || game.setup.rule == RULE_ODDBALL) {
        int oddball = game.setup.rule == RULE_ODDBALL;
        const beacon *b;

        if (oddball && (game.tick < ODDBALL_START || me->carrying == CARRY_ODDBALL)) return;
        b = &game.beacons[oddball ? CARRY_ODDBALL : me->carrying < 0 ? me->team ^ 1 : me->team];
        kind = oddball ? 2 : 1;
        if (!oddball && me->carrying >= 0)
            objective = (nav_point){b->home_x, b->home_y, b->home_z};
        else if (b->carrier < 0)
            objective = (nav_point){b->x, b->y, b->z};
        else {
            const actor *holder = &game.actors[b->carrier];
            objective = (nav_point){holder->x, holder->y + ACTOR_HEIGHT / 2, holder->z};
        }
        target = &objective;
    }
    if (!target) return;
    dx = target->x - cam->x;
    dy = target->y + FX_ONE - cam->y;
    dz = target->z - cam->z;
    sy = vbe_sin_q16(cam->yaw);
    cy = vbe_sin_q16(cam->yaw + 256);
    sp = vbe_sin_q16(cam->pitch);
    cp = vbe_sin_q16(cam->pitch + 256);
    side = FX_MUL(dx, cy) - FX_MUL(dz, sy);
    forward = FX_MUL(dx, sy) + FX_MUL(dz, cy);
    up = FX_MUL(dy, cp) - FX_MUL(forward, sp);
    forward = FX_MUL(forward, cp) + FX_MUL(dy, sp);
    if (forward <= FX_ONE / 4) return;
    limit = forward >> cam->zoom_shift;
    if (side < -limit || side > limit || up < -limit || up > limit) return;
    side *= 1 << cam->zoom_shift;
    up *= 1 << cam->zoom_shift;
    x = VBE_W / 2 + ((side >> 8) * (VBE_W / 2)) / (forward >> 8) - 8;
    y = VBE_H / 2 - ((up >> 8) * (VBE_W / 2)) / (forward >> 8) - 8;
    if (x < 16 || x > VBE_W - 32 || y < 56 || y > 172) return;
    parallax = ((cam->eye_half >> 8) * (VBE_W / 2) << cam->zoom_shift) / (forward >> 8);
    if (parallax > 6) parallax = 6;
    menu_waypoint(left, kind, x + parallax, y);
    menu_waypoint(right, kind, x - parallax, y);
}
#endif

void view_draw(int player, uint32_t *left, uint32_t *right)
{
    const actor *me = &game.actors[player];
    vbe_camera cam;
    int weapon = me->weapon[me->slot];

    cam.x = me->x;
    cam.y = me->y + (me->vehicle >= 0 ? (3 << 15) : me->crouched ? EYE_CROUCH : EYE_STAND);
    cam.z = me->z;
    cam.yaw = (me->yaw16 >> 4) & 1023;
    cam.pitch = (me->pitch16 >> 4) & 1023;
#ifdef HALO_IMPORT
    halo_vehicle_sight_x = halo_vehicle_sight_y = 0;
    if (me->vehicle < 0 || me->seat != SEAT_DRIVER) chase_vehicle = -1;
    if (me->vehicle >= 0) {
        const vehicle *v = &game.vehicles[me->vehicle];
        fx sy = vbe_sin_q16(cam.yaw), cy = vbe_sin_q16(cam.yaw + 256);

        if (vehicle_has_personal_weapon(me)) {
            fx eye[3];

            vehicle_passenger_eye(me, eye);
            cam.x = eye[0];
            cam.y = eye[1];
            cam.z = eye[2];
        } else if (me->seat == SEAT_DRIVER) {
            int turret = v->kind == HALO_V_GUN_TURRET;
            fx camera_y = v->kind == HALO_V_GHOST ? HALO_GHOST_DRIVER_Y : HALO_HOG_CAMERA_Y;
            if (v->kind == HALO_V_BANSHEE) camera_y = HALO_BANSHEE_DRIVER_Y;
            fx from[3] = {v->x, v->y + (turret ? HALO_TURRET_SEAT_Y : camera_y), v->z};
            fx to[3], delta[3];
            fx hit, fraction = FX_ONE;

            if (v->kind == HALO_V_SCORPION) vehicle_tank_pivot(v, from);
            chase_destination(v, &cam, sy, cy, to);
            for (int i = 0; i < 3; ++i) delta[i] = to[i] - from[i];
            if (world_ray(from, to, &hit)) fraction = hit > 4096 ? hit - 4096 : 0;
            /* Curtail immediately at a new obstruction. Ease the retreat back to full distance. */
            if (chase_vehicle == me->vehicle && chase_player == player && game.tick >= chase_tick &&
                game.tick - chase_tick < 6) {
                fx allowed = chase_fraction + (game.tick - chase_tick) * (FX_ONE / 6);

                if (fraction > allowed) fraction = allowed;
            }
            chase_vehicle = me->vehicle;
            chase_player = (int8_t)player;
            chase_tick = game.tick;
            chase_fraction = fraction;
            cam.x = from[0] + FX_MUL(delta[0], fraction);
            cam.y = from[1] + FX_MUL(delta[1], fraction);
            cam.z = from[2] + FX_MUL(delta[2], fraction);
        } else {
            cam.x = v->x + FX_MUL(sy, HALO_HOG_CAMERA_FORWARD);
            cam.y = v->y + HALO_HOG_CAMERA_Y;
            cam.z = v->z + FX_MUL(cy, HALO_HOG_CAMERA_FORWARD);
        }
        vehicle_sight_offset(me, &cam);
    }
    cam.eye_half = profile.stereo ? halo_eye_half : 0;
#else
    cam.eye_half = profile.stereo ? EYE_HALF : 0;
#endif
    cam.zoom_shift = 0;
    if (me->zoom && weapon >= 0) {
#ifdef HALO_IMPORT
        const halo_reticle_tuning *tuning = &halo_reticle_tunings[weapon];
        unsigned zoom = me->zoom == 1 ? tuning->min_zoom : tuning->max_zoom;
        cam.zoom_shift = zoom >= 8 ? 3 : zoom >= 4 ? 2 : zoom >= 2 ? 1 : 0;
#else
        cam.zoom_shift = weapons[weapon].zoom >= 4 ? 2 : 1;
#endif
    }
    if (!me->alive) {
        cam.y = me->y + (1 << 15);   /* fallen: the view drops to the floor */
    }
    build_list(me, player, &cam);
#ifdef HALO_IMPORT
    view_clear_actor_shots();
#endif
    vbe_set_billboards(boards, board_count);
#ifdef VBE_RUNTIME_XSHIFT
    vbe_set_render_options(profile.quality & VIDEO_FAST_WORLD, !(profile.quality & VIDEO_HIDE_RING));
#endif
#ifdef VBE_SURFACE_TEXTURES
    vbe_set_surface_ticks(game.tick);
#endif
    vbe_render(&arena.level, &cam, left, right, &stats);
#ifdef HALO_IMPORT
    halo_hud_targeted = (uint8_t)(me->alive && weapon >= 0 && me->carrying < 0 &&
        (me->vehicle < 0 || vehicle_has_personal_weapon(me)) && view_targeted(&cam, player, weapon));
    if (game.setup.rule != RULE_SLAYER) draw_objective_waypoint(&cam, player, left, right);
#endif
}
