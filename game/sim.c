/* The match: movement, weapons, damage, pickups and rules, one tick at a time. */
#include <string.h>

#include "game.h"

#define ZONE_RADIUS  (4 << 16)
#define PICKUP_REACH (3 << 15)   /* 1.5 m */
#define BEACON_REACH (3 << 15)
#define HIT_RADIUS   36000       /* about 0.55 m */
#define ZONE_MOVE    (40 * TICK_HZ)
#ifdef HALO_IMPORT
#define PORTAL_TRIGGER 99877  /* 0.5 source world units */
#define PORTAL_RESET  199754  /* 1.0 source world units */
#define TELEFRAG_TICKS (3 * TICK_HZ)
#define WEAPON_DROP_TICKS (30 * TICK_HZ)

static void drop_weapon(const actor *a)
{
    int slot = a->slot;
    int kind = a->weapon[slot];
    unsigned i;
    fx ground;

    if (kind < 0 || a->y <= arena.death_floor) return;
    for (i = arena.head->items; i < game.pickup_count; ++i) {
        if (!game.pickups[i].active) break;
    }
    if (i >= MAX_PICKUPS) return;
    ground = world_ground(a->x, a->z, a->y);
    if (ground <= arena.death_floor) return;

    game.pickups[i] = (pickup){
        .x = a->x, .y = ground, .z = a->z, .kind = (uint8_t)kind, .active = 1,
        .wait = WEAPON_DROP_TICKS, .clip = a->clip[slot], .reserve = a->reserve[slot]
    };
    if (i == game.pickup_count) ++game.pickup_count;
}

static void consume_pickup(unsigned i)
{
    pickup *p = &game.pickups[i];

    p->active = 0;
    p->wait = i < arena.head->items ?
        (uint16_t)(((arena.items[i].kind >> 8) & 0xFFFFu) * TICK_HZ) : 0;
}

static uint8_t placed_pickup_kind(unsigned i)
{
    unsigned kind = (uint8_t)arena.items[i].kind;

    if (kind >= HALO_ITEM_COLLECTION) {
        const uint32_t *limits = halo_powerup_collections[kind - HALO_ITEM_COLLECTION];
        unsigned roll = game_rand() >> 16;

        kind = roll < limits[0] ? HALO_ITEM_CAMO :
               roll < limits[1] ? HALO_ITEM_OVERSHIELD : HALO_ITEM_HEALTH;
    }
    return (uint8_t)kind;
}

static void reveal_camo(actor *a, unsigned reveal)
{
    if (a->camo_ticks) {
        unsigned total = a->camo_reveal + reveal;
        a->camo_reveal = total > 256 ? 256 : total;
    }
}

static void tick_camo(actor *a)
{
    if (a->camo_ticks) {
        int weapon = a->weapon[a->slot];
        unsigned recovery = halo_weapon_rules[weapon >= 0 ? weapon : HALO_W_ASSAULT_RIFLE].camo_recover;

        --a->camo_ticks;
        a->camo_reveal = a->camo_reveal > recovery ? a->camo_reveal - recovery : 0;
    }
}
#endif

static void forward_of(const actor *a, fx dir[3])
{
    int32_t yaw = a->yaw16 >> 4;
    int32_t pitch = a->pitch16 >> 4;
    fx cp = vbe_sin_q16(pitch + 256);

    dir[0] = FX_MUL(vbe_sin_q16(yaw), cp);
    dir[1] = vbe_sin_q16(pitch);
    dir[2] = FX_MUL(vbe_sin_q16(yaw + 256), cp);
}

static void eye_of(const actor *a, fx at[3]);

#ifdef HALO_IMPORT
static void cancel_charge(actor *a)
{
    if (a->charge && a == &game.actors[link_player()]) {
        halo_audio_stop_sound(HALO_WAVE_PLASMA_PISTOL_CHARGE_START);
        halo_audio_stop_sound(HALO_WAVE_PLASMA_PISTOL_CHARGE);
    }
    a->charge = 0;
}

void sim_effect_owned(int kind, fx x, fx y, fx z, int owner, uint8_t flags)
{
    int i, slot = -1, oldest = -1, oldest_persist = -1, persist_count = 0;

    if (owner >= 0 && owner < MAX_ACTORS) {
        const actor *oa = &game.actors[owner];
        fx origin[3], dst[3] = { x, y, z };
        int32_t t;

        if (flags & (EFFECT_FLAG_BLOOD | EFFECT_FLAG_SHIELD)) {
            origin[0] = oa->x;
            origin[1] = oa->y + (oa->crouched ? 39322 : 58982);
            origin[2] = oa->z;
        } else {
            eye_of(oa, origin);
        }
        if (world_ray(origin, dst, &t)) {
            fx frac = t > 1024 ? t - 1024 : 0;

            x = origin[0] + FX_MUL(dst[0] - origin[0], frac);
            y = origin[1] + FX_MUL(dst[1] - origin[1], frac);
            z = origin[2] + FX_MUL(dst[2] - origin[2], frac);
        }
    }
    if (!(flags & (EFFECT_FLAG_BLOOD | EFFECT_FLAG_SHIELD))) {
        fx floor_y = world_ground(x, z, y);

        if (floor_y > y && floor_y - y < FX_ONE / 4) {
            y = floor_y + 4096;
        }
    }
    for (i = 0; i < MAX_EFFECTS; i++) {
        const effect *e = &game.effects[i];

        if (e->age == 0) {
            if (slot < 0) slot = i;
            continue;
        }
        if (e->flags & EFFECT_FLAG_PERSIST) {
            ++persist_count;
            if (oldest_persist < 0 || e->age > game.effects[oldest_persist].age) {
                oldest_persist = i;
            }
        } else if (oldest < 0 || e->age > game.effects[oldest].age) {
            oldest = i;
        }
    }
    if (flags & EFFECT_FLAG_PERSIST) {
        if (persist_count >= 8) {
            slot = oldest_persist;
        } else if (slot < 0) {
            if (oldest_persist >= 0) slot = oldest_persist;
            else return;
        }
    } else if (slot < 0) {
        slot = oldest >= 0 ? oldest : oldest_persist;
        if (slot < 0) slot = 0;
    }
    game.effects[slot].x = x;
    game.effects[slot].y = y;
    game.effects[slot].z = z;
    game.effects[slot].kind = (uint8_t)kind;
    game.effects[slot].age = 1;
    game.effects[slot].owner = (int8_t)owner;
    game.effects[slot].flags = flags;
}

halo_tracer halo_tracers[MAX_TRACERS];
uint8_t halo_streak_kind;
uint8_t halo_streak_ticks;

void sim_tracer(const fx from[3], const fx to[3], uint8_t kind, uint8_t max_age)
{
    int i, slot = -1, oldest = 0;

    if (!kind || !max_age) return;
    for (i = 0; i < MAX_TRACERS; ++i) {
        if (halo_tracers[i].kind == TRACER_NONE) {
            slot = i;
            break;
        }
        if (halo_tracers[i].age > halo_tracers[oldest].age) {
            oldest = i;
        }
    }
    if (slot < 0) slot = oldest;
    halo_tracers[slot].x0 = from[0];
    halo_tracers[slot].y0 = from[1];
    halo_tracers[slot].z0 = from[2];
    halo_tracers[slot].x1 = to[0];
    halo_tracers[slot].y1 = to[1];
    halo_tracers[slot].z1 = to[2];
    halo_tracers[slot].kind = kind;
    halo_tracers[slot].age = 1;
    halo_tracers[slot].max_age = max_age;
    halo_tracers[slot].pad = 0;
}

void sim_effect(fx x, fx y, fx z, int kind)
{
    sim_effect_owned(kind, x, y, z, -1, 0);
}
#else
void sim_effect(fx x, fx y, fx z, int kind)
{
    int i, oldest = 0;

    for (i = 0; i < MAX_EFFECTS; i++) {
        if (game.effects[i].age == 0) {
            oldest = i;
            break;
        }
        if (game.effects[i].age > game.effects[oldest].age) {
            oldest = i;
        }
    }
    game.effects[oldest].x = x;
    game.effects[oldest].y = y;
    game.effects[oldest].z = z;
    game.effects[oldest].kind = (uint8_t)kind;
    game.effects[oldest].age = 1;
}
#endif

static void drop_beacon(actor *a, int index)
{
    int b = a->carrying;

    if (b >= 0) {
        game.beacons[b].carrier = NO_ACTOR;
        game.beacons[b].idle = 0;
        game.beacons[b].x = a->x;
        game.beacons[b].y = a->y;
        game.beacons[b].z = a->z;
        a->carrying = -1;
#ifdef HALO_IMPORT
        if (b == CARRY_ODDBALL) {
            game.oddball_vy = -1;
            game.oddball_dropper = (int8_t)index;
            game.oddball_drop_lock = TICK_HZ;
        }
#endif
    }
    (void)index;
}

#ifdef HALO_IMPORT
static void record_enemy_kill(int attacker)
{
    unsigned multi = game.multi_kills[attacker];
    unsigned spree = game.killing_spree[attacker];
    int cue = -1;

    /* CE GBA kill_actor uses an inclusive four-second window between kills. */
    if (game.tick - game.last_enemy_kill[attacker] > 4u * TICK_HZ) multi = 0;
    if (multi < 4) ++multi;
    if (spree < 11) ++spree;   /* Keep a completed spree past its final award. */
    game.last_enemy_kill[attacker] = game.tick;
    game.multi_kills[attacker] = (uint8_t)multi;
    game.killing_spree[attacker] = (uint8_t)spree;
    if (attacker != link_player()) return;
    if (multi == 2) { cue = HALO_WAVE_ANN_DOUBLE_KILL; halo_streak_kind = 1; halo_streak_ticks = 55; }
    else if (multi == 3) { cue = HALO_WAVE_ANN_TRIPLE_KILL; halo_streak_kind = 2; halo_streak_ticks = 60; }
    else if (multi == 4) { cue = HALO_WAVE_ANN_KILLTACULAR; halo_streak_kind = 3; halo_streak_ticks = 65; }
    else if (spree == 5) { cue = HALO_WAVE_ANN_KILLING_SPREE; halo_streak_kind = 4; halo_streak_ticks = 60; }
    else if (spree == 10) { cue = HALO_WAVE_ANN_RUNNING_RIOT; halo_streak_kind = 5; halo_streak_ticks = 65; }
    if (cue >= 0) halo_announce((unsigned)cue);
}
#endif

static void kill_actor(int victim, int attacker)
{
    actor *a = &game.actors[victim];

    a->alive = 0;
    a->health = 0;
    a->shield = 0;
    a->deaths++;
    a->respawn = RESPAWN_DELAY;
    a->zoom = 0;
    game.sfx_flags |= SFX_DEATH;
#ifdef HALO_IMPORT
    game.killing_spree[victim] = 0;
    cancel_charge(a);
    a->sniper_bolt = a->recoil_ticks = a->shell_bump_ticks = a->shotgun_pump_pending = 0;
    a->fire_buffer = a->turn_hold = 0;
    a->shield_fx_ticks = a->shield_fx_kind = 0;
    if (victim == link_player()) {
        static const uint8_t death_waves[5] = {
            HALO_WAVE_DEATH_0, HALO_WAVE_DEATH_1, HALO_WAVE_DEATH_2,
            HALO_WAVE_DEATH_3, HALO_WAVE_DEATH_4
        };
        unsigned idx = a->deaths > 0 ? (unsigned)(a->deaths - 1) % 5u : 0u;

        halo_feedback_sound(death_waves[idx]);
    }
    game.last_death_victim = (uint8_t)victim;
    game.last_death_attacker = (int8_t)attacker;
    game.last_death_tick = game.tick;
    if (attacker == victim) ++a->suicides;
    if (attacker >= 0 && attacker != victim && !game_allies(&game.actors[attacker], a)) {
        unsigned credited_damage = a->damage_from[attacker];
        int i;

        record_enemy_kill(attacker);
        for (i = 0; i < MAX_ACTORS; ++i)
            /* The original qualifies contributions greater than 40% of the killer's damage. */
            if (i != attacker && credited_damage && a->damage_from[i] * 5u > credited_damage * 2u &&
                (game.setup.free_for_all ? i != victim : game_allies(&game.actors[i], &game.actors[attacker])))
                ++game.actors[i].assists;
    }
    drop_weapon(a);
#endif
    drop_beacon(a, victim);
    if (a->vehicle >= 0) {
        vehicle_leave(victim);
    }
#ifdef HALO_IMPORT
    if (game.setup.free_for_all) {
        if (attacker >= 0 && attacker != victim) {
            actor *killer = &game.actors[attacker];
            int speed = killer->slayer_speed_percent - 2;
            int bonus = a->slayer_speed_percent + 10;

            killer->kills++;
            killer->score++;
            if (speed >= 100) speed = speed > 115 ? speed - 15 : 100;
            killer->slayer_speed_percent = speed < 90 ? 90 : speed;
            if (bonus <= 100) bonus = bonus < 90 ? bonus + 10 : 100;
            a->slayer_speed_percent = bonus > 150 ? 150 : bonus;
        } else {
            if (attacker == victim && a->score > INT16_MIN) --a->score;
            a->respawn = 10 * TICK_HZ;
        }
        return;
    }
#endif
    if (attacker >= 0 && attacker != victim) {
        actor *k = &game.actors[attacker];

        if (k->team != a->team) {
            k->kills++;
            if (game.setup.rule == RULE_SLAYER) {
                game.team_score[k->team]++;
            }
        } else {
            k->kills--;
        }
    } else if (game.setup.rule == RULE_SLAYER) {
        if (game.team_score[a->team] > 0) {
            game.team_score[a->team]--;   /* falling or blowing yourself up costs a point */
        }
    }
}

static void damage_actor(int victim, int attacker, int amount, int shield_pct, unsigned reveal)
{
    actor *a = &game.actors[victim];
    int32_t dmg = amount * 16;

    if (!a->alive || a->spawn_guard) {
        return;
    }
    if (attacker >= 0 && attacker != victim && game_allies(&game.actors[attacker], a)) {
        return;   /* no team damage */
    }
    if (a->vehicle >= 0) {
#ifdef HALO_IMPORT
        const vehicle *v = &game.vehicles[a->vehicle];
        int rider_damage = HALO_HOG_RIDER_DAMAGE;

        if (v->kind == HALO_V_GUN_TURRET) rider_damage = HALO_TURRET_RIDER_DAMAGE;
        if (v->kind == HALO_V_GHOST) rider_damage = HALO_GHOST_RIDER_DAMAGE;
        if (v->kind == HALO_V_BANSHEE) rider_damage = HALO_BANSHEE_RIDER_DAMAGE;
        if (v->kind == HALO_V_SCORPION) rider_damage = HALO_SCORPION_RIDER_DAMAGE;
        dmg = dmg * rider_damage / 100;
#else
        vehicle_damage(a->vehicle, amount, attacker);
        return;
#endif
    }
#ifdef HALO_IMPORT
    if (dmg > 0) {
        reveal_camo(a, reveal);
        if (attacker >= 0 && attacker != victim) {
            unsigned total = a->damage_from[attacker] + dmg;
            a->damage_from[attacker] = (uint16_t)(total > UINT16_MAX ? UINT16_MAX : total);
        }
    }
    a->damage_yaw = -1;
    if (attacker >= 0 && attacker != victim) {
        const actor *source = &game.actors[attacker];
        a->damage_yaw = (int16_t)(fx_atan2(source->x - a->x, source->z - a->z) & 1023);
    }
#else
    (void)reveal;
#endif
    a->shield_wait = SHIELD_DELAY;
    a->hurt_flash = 4;
    game.sfx_flags |= SFX_HURT;
    {
#ifdef HALO_IMPORT
        int16_t shield_before = a->shield;
        fx hx = a->x, hy = a->y + (a->crouched ? 39322 : 58982), hz = a->z;

        if (a->damage_yaw >= 0) {
            hx += FX_MUL(vbe_sin_q16(a->damage_yaw), ACTOR_RADIUS);
            hz += FX_MUL(vbe_sin_q16(a->damage_yaw + 256), ACTOR_RADIUS);
        }
#endif
        if (a->shield > 0) {
            int32_t hit = dmg * shield_pct / 100;

            if (hit <= a->shield) {
                a->shield = (int16_t)(a->shield - hit);
                dmg = 0;
            } else {
                dmg = (hit - a->shield) * 100 / shield_pct;
                a->shield = 0;
            }
#ifdef HALO_IMPORT
            if (hit > 0) {
                int popped = a->shield <= 0;
                int sparks = popped ? 3 : 1;

                a->shield_fx_ticks = (uint8_t)(popped ? 18 : 10);
                a->shield_fx_kind = (uint8_t)(popped ? 2 : 1);
                a->visor_flash_ticks = (uint8_t)(popped ? 8 : 4);
                a->visor_flash_kind = (uint8_t)(popped ? 2 : 1);
                if (victim == link_player()) {
                    halo_feedback_sound(popped ? HALO_WAVE_SHIELD_DOWN : HALO_WAVE_SHIELD_HIT);
                }
                if (a->shield > 0 && a->shield < (SHIELD_MAX * 16) / 4 && !a->shield_low_cool) {
                    if (victim == link_player()) halo_queue_sound(HALO_WAVE_SHIELD_LOW);
                    a->shield_low_cool = 25;
                }
                if (popped || dmg >= 20 || !(game.shots_fired & 3)) {
                    for (int s = 0; s < sparks; ++s) {
                        fx jx = (fx)(game_rand() % 19661u) - 9830;
                        fx jy = (fx)(game_rand() % 19661u) - 9830;
                        fx jz = (fx)(game_rand() % 19661u) - 9830;

                        sim_effect_owned(HALO_SHIELD_SPARK_FX, hx + jx, hy + jy, hz + jz,
                                         victim, EFFECT_FLAG_SHIELD);
                    }
                }
            }
#endif
            if (dmg <= 0) {
                return;
            }
        }
#ifdef HALO_IMPORT
        if (dmg > 0) {
            int sprays = dmg < 20 ? 1 : 3;
            if (dmg >= 20 || !(game.shots_fired & 1)) {
                for (int d = 0; d < sprays; ++d) {
                    fx jx = (fx)(game_rand() % 19661u) - 9830;
                    fx jy = (fx)(game_rand() % 19661u) - 9830;
                    fx jz = (fx)(game_rand() % 19661u) - 9830;

                    sim_effect_owned(HALO_BLOOD_SPRAY_FX, hx + jx, hy + jy, hz + jz,
                                     victim, EFFECT_FLAG_BLOOD);
                }
            }
            if (victim == link_player() && dmg < a->health && shield_before <= 0) {
                halo_feedback_sound(HALO_WAVE_HIT_FLESH);
            } else {
                halo_world_sound(HALO_WAVE_HIT_FLESH, hx, hy, hz, HALO_WORLD_IMPACT);
            }
        }
#endif
        if (dmg >= a->health) {
            kill_actor(victim, attacker);
        } else {
            a->health = (int16_t)(a->health - dmg);
        }
    }
}

void sim_damage(int victim, int attacker, int amount, int shield_pct)
{
    damage_actor(victim, attacker, amount, shield_pct, 256);
}

static void sim_splash_falloff(fx x, fx y, fx z, fx radius, int damage, int attacker, int effect_kind,
                               fx core, int edge)
{
    fx at[3] = { x, y, z };
    int i;

    sim_effect(x, y, z, effect_kind);
    game.sfx_flags |= SFX_BOOM;
    for (i = 0; i < MAX_ACTORS; i++) {
        actor *a = &game.actors[i];
        fx to[3];
        fx d;
        int32_t t;

        if (!a->alive) {
            continue;
        }
        to[0] = a->x;
        to[1] = a->y + (1 << 16);
        to[2] = a->z;
        d = fx_dist3d(to[0] - x, to[1] - y, to[2] - z);
        if (d >= radius || world_ray(at, to, &t)) {
            continue;   /* walls stop blasts */
        }
        sim_damage(i, attacker, d <= core ? damage :
                   damage - (damage - edge) * ((d - core) >> 8) / ((radius - core) >> 8), 100);
    }
    for (i = 0; i < game.vehicle_count; i++) {
        vehicle *v = &game.vehicles[i];

        if (v->alive && fx_dist3d(v->x - x, v->y - y, v->z - z) < radius) {
            vehicle_damage(i, damage / 2, attacker);
        }
    }
}

static void sim_splash(fx x, fx y, fx z, fx radius, int damage, int attacker, int effect_kind)
{
    sim_splash_falloff(x, y, z, radius, damage, attacker, effect_kind, 0, 0);
}

/* Nearest enemy along a ray, out to a limit. Returns the actor or -1. */
static int ray_actor(int shooter, const fx from[3], const fx dir[3], fx limit, fx *along_out,
                     int *headshot_out)
{
    int best = -1, best_head = 0, i;
    fx best_along = limit;
    fx radius = HIT_RADIUS + game.setup.aim_assist * 5000;

    for (i = 0; i < MAX_ACTORS; i++) {
        const actor *a = &game.actors[i];
        fx vx, vy, vz, along, px, py, pz;

        if (i == shooter || !a->alive ||
            (shooter >= 0 && game_allies(a, &game.actors[shooter]))) {
            continue;
        }
        fx mid_y = a->crouched ? 42000 : 58982;
        fx half_h = a->crouched ? 42000 : 58000;

        vx = a->x - from[0];
        vy = a->y + mid_y - from[1];   /* chest height */
        vz = a->z - from[2];
        along = FX_MUL(vx, dir[0]) + FX_MUL(vy, dir[1]) + FX_MUL(vz, dir[2]);
        if (along <= 0 || along >= best_along) {
            continue;
        }
        px = vx - FX_MUL(dir[0], along);
        py = vy - FX_MUL(dir[1], along);
        pz = vz - FX_MUL(dir[2], along);
        if (fx_dist2d(px, pz) < radius && py > -half_h && py < half_h) {
            fx hit_y = from[1] + FX_MUL(dir[1], along);
            fx head_y = a->y + (a->crouched ? 62000 : 92000);

            best = i;
            best_along = along;
            best_head = hit_y > head_y;
        }
    }
    *along_out = best_along;
    if (headshot_out) {
        *headshot_out = best_head;
    }
    return best;
}

static void add_spread(fx dir[3], int32_t spread)
{
    int a;

    if (spread <= 0) {
        return;
    }
    for (a = 0; a < 3; a++) {
        int32_t r = (int32_t)(game_rand() % (uint32_t)(spread * 2 + 1)) - spread;

        dir[a] += r * 402;   /* one angle unit is about 402/65536 radians */
    }
}

#ifdef HALO_IMPORT
static int material_effect(int type, int material, int fallback)
{
    unsigned index = halo_material_effects[type][material];

    return index == 255 ? fallback : (int)index;
}
#endif

/* A hitscan shot from an eye point along a direction. */
void sim_hitscan(int shooter, const fx from[3], const fx aim[3], const weapon_def *w, int attacker)
{
    fx dir[3], to[3], along;
    int32_t t;
    int a, hit;
    fx limit = w->range;
#ifdef HALO_IMPORT
    int material;
#endif

    for (a = 0; a < 3; a++) {
        dir[a] = aim[a];
    }
    add_spread(dir, w->spread);
    for (a = 0; a < 3; a++) {
        to[a] = from[a] + FX_MUL(dir[a], w->range);
    }
#ifdef HALO_IMPORT
    material = world_weapon_ray(from, to, &t);
    if (material >= 0) {
#else
    if (world_ray(from, to, &t)) {
#endif
        limit = FX_MUL(w->range, t);
    }
    int headshot = 0;

    hit = ray_actor(shooter, from, dir, limit, &along, &headshot);
    game.shots_fired++;
    if (hit >= 0) {
        fx x = from[0] + FX_MUL(dir[0], along);
        fx y = from[1] + FX_MUL(dir[1], along);
        fx z = from[2] + FX_MUL(dir[2], along);

        game.shots_hit++;
        if (attacker >= 0) {
            game.actors[attacker].hit_marker = 3;
        }
#ifdef HALO_IMPORT
        {
            int weapon_id = (int)(w - weapons);
            int dmg = w->damage;
            int spct = w->shield_pct;
            int allow_headshot = attacker < game.setup.humans || game.setup.difficulty >= 2;

            if (headshot && allow_headshot) {
                if (weapon_id == HALO_W_SNIPER_RIFLE) {
                    dmg = 250;
                    spct = 100;
                } else if (weapon_id == HALO_W_PISTOL && game.actors[hit].shield <= 0) {
                    dmg = HEALTH_MAX + 50;
                }
            }
            halo_projectile_sound(weapon_id, game.actors[hit].shield > 0 ? HALO_SOUND_SHIELD : HALO_SOUND_ARMOR,
                                  x, y, z);
            damage_actor(hit, attacker, dmg, spct, halo_weapon_rules[weapon_id].camo_hit);
        }
#else
        (void)headshot;
        sim_damage(hit, attacker, w->damage, w->shield_pct);
#endif
        if (w != &weapons[HALO_W_SHOTGUN] || !(game.shots_fired & 3)) {
            sim_effect(x, y, z,
#ifdef HALO_IMPORT
                       w == &weapons[HALO_W_SHOTGUN] ? HALO_PELLET_IMPACT_FX :
#endif
                       0);
        }
    } else if (limit < w->range) {
        fx visible = limit > FX_ONE / 64 ? limit - FX_ONE / 64 : 0;
        fx x = from[0] + FX_MUL(dir[0], visible);
        fx y = from[1] + FX_MUL(dir[1], visible);
        fx z = from[2] + FX_MUL(dir[2], visible);

#ifdef HALO_IMPORT
        if (w != &weapons[HALO_W_SHOTGUN] || !(game.shots_fired & 3)) {
            halo_projectile_sound(w - weapons, material, x, y, z);
            sim_effect(x, y, z,
                       material_effect(w - weapons, material,
                                       w == &weapons[HALO_W_SHOTGUN] ? HALO_PELLET_IMPACT_FX : 0));
            if (material != HALO_MAT_WATER) {
                sim_effect_owned(HALO_SCORCH_FX, x, y, z, -1,
                                 EFFECT_FLAG_PERSIST | EFFECT_FLAG_SMALL_DECAL);
            }
        }
#else
        sim_effect(x, y, z, 0);
#endif
    }
#ifdef HALO_IMPORT
    {
        fx distance = hit >= 0 ? along : limit;
        uint8_t tkind = TRACER_NONE;
        uint8_t tage = 0;

        if (w == &weapons[HALO_W_SNIPER_RIFLE]) {
            tkind = TRACER_SNIPER;
            tage = 14;
        } else if (w == &weapons[HALO_W_ASSAULT_RIFLE] && !(game.shots_fired & 1)) {
            tkind = TRACER_BULLET;
            tage = 4;
        } else if (w == &weapons[HALO_W_PISTOL]) {
            tkind = TRACER_BULLET;
            tage = 3;
        } else if (w == &weapons[HALO_W_SHOTGUN] && !(game.shots_fired % 5)) {
            tkind = TRACER_BULLET;
            tage = 2;
        }
        if (tkind != TRACER_NONE && distance > FX_ONE / 3) {
            fx tfrom[3], tto[3];
            fx muzzle_off = FX_ONE / 3;

            tfrom[0] = from[0] + FX_MUL(dir[0], muzzle_off);
            tfrom[1] = from[1] + FX_MUL(dir[1], muzzle_off) - 10000;
            tfrom[2] = from[2] + FX_MUL(dir[2], muzzle_off);
            if (shooter >= 0 && shooter < MAX_ACTORS) {
                int yaw = game.actors[shooter].yaw16 >> 4;
                fx rx = vbe_sin_q16(yaw + 256);
                fx rz = -vbe_sin_q16(yaw);
                fx test[3] = {
                    tfrom[0] + FX_MUL(rx, 11000),
                    tfrom[1],
                    tfrom[2] + FX_MUL(rz, 11000)
                };
                int32_t rt;

                if (!world_ray(from, test, &rt)) {
                    tfrom[0] = test[0];
                    tfrom[1] = test[1];
                    tfrom[2] = test[2];
                } else {
                    tfrom[0] = from[0];
                    tfrom[1] = from[1] - 6000;
                    tfrom[2] = from[2];
                }
            }
            tto[0] = from[0] + FX_MUL(dir[0], distance);
            tto[1] = from[1] + FX_MUL(dir[1], distance);
            tto[2] = from[2] + FX_MUL(dir[2], distance);
            sim_tracer(tfrom, tto, tkind, tage);
        }
    }
#endif
}

static projectile *new_proj(void)
{
    int i;

    for (i = 0; i < MAX_PROJ; i++) {
        if (game.proj[i].kind == PROJ_NONE) {
            return &game.proj[i];
        }
    }
    return 0;
}

void sim_launch(int owner, int kind, const fx from[3], const fx dir[3], fx speed, int damage,
                fx splash, int life)
{
    projectile *p = new_proj();

    if (!p) {
        return;
    }
#ifdef HALO_IMPORT
    {
        fx spawn[3] = { from[0], from[1], from[2] };

        if (owner >= 0 && owner < MAX_ACTORS &&
            (game.actors[owner].vehicle < 0 || vehicle_has_personal_weapon(&game.actors[owner]))) {
            fx eye[3], muzzle[3];
            int32_t t;

            eye_of(&game.actors[owner], eye);
            muzzle[0] = from[0] + FX_MUL(dir[0], FX_ONE / 8);
            muzzle[1] = from[1] + FX_MUL(dir[1], FX_ONE / 8);
            muzzle[2] = from[2] + FX_MUL(dir[2], FX_ONE / 8);
            if (world_ray(eye, muzzle, &t)) {
                fx frac = t > 1024 ? t - 1024 : 0;

                spawn[0] = eye[0] + FX_MUL(muzzle[0] - eye[0], frac);
                spawn[1] = eye[1] + FX_MUL(muzzle[1] - eye[1], frac);
                spawn[2] = eye[2] + FX_MUL(muzzle[2] - eye[2], frac);
            } else {
                spawn[0] = muzzle[0];
                spawn[1] = muzzle[1];
                spawn[2] = muzzle[2];
            }
        }
        p->x = spawn[0];
        p->y = spawn[1];
        p->z = spawn[2];
    }
    p->attached = -1;
    if (owner == link_player()) game.player_projectile = kind == PROJ_HOG_ROCKET ? PROJ_ROCKET : (uint8_t)kind;
#else
    p->x = from[0] + FX_MUL(dir[0], 1 << 15);
    p->y = from[1] + FX_MUL(dir[1], 1 << 15);
    p->z = from[2] + FX_MUL(dir[2], 1 << 15);
#endif
    p->vx = FX_MUL(dir[0], speed);
    p->vy = FX_MUL(dir[1], speed);
    p->vz = FX_MUL(dir[2], speed);
    p->kind = (uint8_t)kind;
    p->owner = (int8_t)owner;
    p->target = -1;
    p->damage = (int16_t)damage;
    p->splash = splash;
    p->life = (uint16_t)life;
    p->armed = 0;
}

static void eye_of(const actor *a, fx at[3])
{
#ifdef HALO_IMPORT
    if (vehicle_has_personal_weapon(a)) {
        vehicle_passenger_eye(a, at);
        return;
    }
#endif
    at[0] = a->x;
    at[1] = a->y + (a->crouched ? EYE_CROUCH : EYE_STAND);
    at[2] = a->z;
}

static void fire_weapon(int index, const weapon_def *w)
{
    actor *a = &game.actors[index];
    fx eye[3], dir[3];
    int i;

    eye_of(a, eye);
    forward_of(a, dir);
#ifdef HALO_IMPORT
    a->fire_flash = HALO_FIRE_TICKS;
#else
    a->fire_flash = 2;
#endif
    a->cool = w->shot_ticks;
#ifdef HALO_IMPORT
    int id = a->weapon[a->slot];
    int kind = PROJ_NONE;
    int life = 4 * TICK_HZ;
    int heavy = (id == HALO_W_ROCKET_LAUNCHER || id == HALO_W_FUEL_ROD ||
                 id == HALO_W_SHOTGUN || id == HALO_W_SNIPER_RIFLE);

    a->recoil_ticks = (uint8_t)(heavy ? 8 : 6);
    if (id == HALO_W_SNIPER_RIFLE) a->sniper_bolt = 16;
    if (id == HALO_W_SHOTGUN) {
        a->shotgun_chamber = HALO_FIRE_TICKS + HALO_SHOTGUN_CHAMBER_TICKS;
        a->shotgun_pump_pending = 5;
    }
    reveal_camo(a, halo_weapon_rules[id].camo_fire);
    if (index == link_player()) {
        ++game.player_shots;
        game.player_projectile = PROJ_NONE;
    }
    halo_weapon_fire(index, id);
    switch (id) {
    case HALO_W_ROCKET_LAUNCHER: kind = PROJ_ROCKET; break;
    case HALO_W_FUEL_ROD: kind = PROJ_BOMB; break;
    case HALO_W_NEEDLER: kind = PROJ_SWARM; break;
    case HALO_W_PLASMA_RIFLE: kind = PROJ_PLASMA; break;
    case HALO_W_PLASMA_PISTOL: kind = PROJ_PLASMA_PISTOL; break;
    case HALO_W_FLAMETHROWER: kind = PROJ_FLAME; life = HALO_FLAME_LIFE; break;
    default: break;
    }
    if (kind != PROJ_NONE) {
        if (index < game.setup.humans && game.setup.aim_assist > 0 &&
            (kind == PROJ_PLASMA || kind == PROJ_PLASMA_PISTOL || kind == PROJ_SWARM)) {
            fx along, limit = w->range;
            int32_t wt;
            fx to[3] = { eye[0] + FX_MUL(dir[0], limit), eye[1] + FX_MUL(dir[1], limit),
                         eye[2] + FX_MUL(dir[2], limit) };
            if (world_ray(eye, to, &wt)) limit = FX_MUL(limit, wt);
            int locked = ray_actor(index, eye, dir, limit, &along, 0);
            if (locked >= 0 && !game_allies(&game.actors[locked], a) &&
                halo_camo_visibility(&game.actors[locked])) {
                const actor *t = &game.actors[locked];
                fx tx = t->x - eye[0];
                fx ty = t->y + (t->crouched ? 42000 : 58982) - eye[1];
                fx tz = t->z - eye[2];
                fx dist = fx_dist3d(tx, ty, tz);
                if (dist > FX_ONE) {
                    int32_t d10 = dist >> 10;
                    if (d10 > 0) {
                        dir[0] = ((tx >> 10) << 16) / d10;
                        dir[1] = ((ty >> 10) << 16) / d10;
                        dir[2] = ((tz >> 10) << 16) / d10;
                    }
                }
            }
        }
        add_spread(dir, w->spread);
        sim_launch(index, kind, eye, dir, w->speed, w->damage, w->splash, life);
        return;
    }
    for (i = 0; i < w->pellets; ++i) sim_hitscan(index, eye, dir, w, index);
#else
    switch (w->kind) {
    case 1:
        sim_launch(index, PROJ_ROCKET, eye, dir, w->speed, w->damage, w->splash, 4 * TICK_HZ);
        game.sfx_flags |= SFX_HEAVY;
        break;
    case 2:
        dir[1] += 16000;
        sim_launch(index, PROJ_BOMB, eye, dir, w->speed, w->damage, w->splash, 3 * TICK_HZ);
        game.sfx_flags |= SFX_HEAVY;
        break;
    case 6:
        add_spread(dir, w->spread);
        sim_launch(index, PROJ_SWARM, eye, dir, w->speed, w->damage, w->splash, 3 * TICK_HZ);
        game.sfx_flags |= SFX_ENERGY;
        break;
    case 3:
    case 4:
    case 5:
        sim_hitscan(index, eye, dir, w, index);
        game.sfx_flags |= SFX_ENERGY;
        break;
    default:
        for (i = 0; i < w->pellets; i++) {
            sim_hitscan(index, eye, dir, w, index);
        }
        game.sfx_flags |= SFX_SHOT;
        break;
    }
#endif
}

static void start_reload(actor *a, const weapon_def *w)
{
    int s = a->slot;

#ifdef HALO_IMPORT
    if (halo_weapon_rules[a->weapon[s]].vent_ticks) return;
#endif
    if (a->reload || w->kind == 4 || a->reserve[s] == 0 || a->clip[s] >= w->magazine) {
        return;
    }
    a->reload = w->reload_ticks;
    a->zoom = 0;
#ifdef HALO_IMPORT
    a->shotgun_pump_pending = 0;
    a->fire_buffer = 0;
    a->reload_shell = a->weapon[s] == HALO_W_SHOTGUN;
    if (a == &game.actors[link_player()]) halo_weapon_sound(a->weapon[s], HALO_SOUND_RELOAD);
    cancel_charge(a);
#else
    a->reload_shell = (w->pellets > 1);
    a->charge = 0;
#endif
    game.sfx_flags |= SFX_RELOAD;
}

static void finish_reload(actor *a, const weapon_def *w)
{
    int s = a->slot;

    if (a->reload_shell) {
        /* Shell by shell: firing interrupts it, and it carries on until full. */
        a->clip[s]++;
        a->reserve[s]--;
#ifdef HALO_IMPORT
        a->shell_bump_ticks = 4;
#endif
        if (a->clip[s] < w->magazine && a->reserve[s] > 0) {
            a->reload = w->reload_ticks;
    a->zoom = 0;
#ifdef HALO_IMPORT
            if (a == &game.actors[link_player()]) halo_weapon_sound(a->weapon[s], HALO_SOUND_RELOAD);
#endif
            game.sfx_flags |= SFX_RELOAD;
        }
#ifdef HALO_IMPORT
        else if (a->weapon[s] == HALO_W_SHOTGUN && a == &game.actors[link_player()]) {
            halo_queue_sound(HALO_WAVE_PUMP_SHOTGUN);
        }
#endif
    } else {
        int need = w->magazine - a->clip[s];

        if (need > a->reserve[s]) {
            need = a->reserve[s];
        }
        a->clip[s] = (uint16_t)(a->clip[s] + need);
        a->reserve[s] = (uint16_t)(a->reserve[s] - need);
    }
}

static void do_melee(int index)
{
    actor *a = &game.actors[index];
    fx eye[3], dir[3], along;
    int hit;
    int damage = MELEE_DAMAGE;

#ifdef HALO_IMPORT
    if (a->carrying == CARRY_ODDBALL) damage = halo_ball_melee_damage;
    reveal_camo(a, 256);
#endif
    a->melee = MELEE_TIME;
    a->reload = 0;
#ifdef HALO_IMPORT
    cancel_charge(a);
#endif
    eye_of(a, eye);
    forward_of(a, dir);
    hit = ray_actor(index, eye, dir, MELEE_REACH, &along, 0);
#ifdef HALO_IMPORT
    if (hit >= 0 && game.actors[hit].vehicle >= 0) hit = -1;
    {
        int lunge = hit >= 0 ? hit : ray_actor(index, eye, dir, 144179, &along, 0);

        if (lunge >= 0 && game.actors[lunge].vehicle < 0 && !game_allies(a, &game.actors[lunge])) {
            fx to[3];
            int32_t t;

            to[0] = game.actors[lunge].x;
            to[1] = game.actors[lunge].y + (1 << 16);
            to[2] = game.actors[lunge].z;
            if (!world_ray(eye, to, &t)) {
                fx ldx = to[0] - a->x, ldz = to[2] - a->z;
                fx ldist = fx_dist2d(ldx, ldz);

                if (ldist > ACTOR_RADIUS) {
                    int32_t lscale = (int32_t)(((uint32_t)WALK_SPEED << 8) / (uint32_t)((ldist >> 8) + 1));

                    a->vx += FX_MUL(ldx, lscale);
                    a->vz += FX_MUL(ldz, lscale);
                }
                if (hit < 0) hit = lunge;
            }
        }
    }
#endif
    if (hit >= 0) {
        fx to[3];
        int32_t t;

        to[0] = game.actors[hit].x;
        to[1] = game.actors[hit].y + (1 << 16);
        to[2] = game.actors[hit].z;
        if (!world_ray(eye, to, &t)) {   /* no hits through walls */
            a->hit_marker = 3;
#ifdef HALO_IMPORT
            {
                const actor *v = &game.actors[hit];
                int32_t dyaw = (((a->yaw16 >> 4) - (v->yaw16 >> 4) + 512) & 1023) - 512;

                if (dyaw < 0) dyaw = -dyaw;
                if (dyaw < 256) damage = 300;
            }
            halo_world_sound(HALO_WAVE_MELEE_HIT, to[0], to[1], to[2], HALO_WORLD_IMPACT);
#endif
            sim_damage(hit, index, damage, 100);
        }
    }
#ifdef HALO_IMPORT
    if (index == link_player()) {
        if (a->carrying == CARRY_ODDBALL) halo_queue_sound(HALO_WAVE_BALL_MELEE);
        else if (a->carrying >= 0) halo_queue_sound(HALO_WAVE_FLAG_MELEE);
        else halo_weapon_sound(a->weapon[a->slot], HALO_SOUND_MELEE);
    }
#else
    game.sfx_flags |= SFX_SHOT;
#endif
}

static void launch_grenade(int index, int type)
{
    actor *a = &game.actors[index];
    fx eye[3], dir[3];

    eye_of(a, eye);
    forward_of(a, dir);
    dir[1] += 13000;
    if (type == 0) {
        sim_launch(index, PROJ_FRAG, eye, dir, GRENADE_SPEED, FRAG_DAMAGE, FRAG_RADIUS, FRAG_FUSE);
    } else {
#ifdef HALO_IMPORT
        sim_launch(index, PROJ_MINE, eye, dir, GRENADE_SPEED, 150, 374537, 5 * TICK_HZ / 2);
#else
        sim_launch(index, PROJ_MINE, eye, dir, GRENADE_SPEED, MINE_DAMAGE, MINE_RADIUS, MINE_LIFE);
#endif
    }
#ifdef HALO_IMPORT
    if (index == link_player()) halo_queue_sound(HALO_WAVE_FRAG_THROW);
#endif
    a->cool = 10;
}

static void throw_grenade(int index)
{
    actor *a = &game.actors[index];
    int type = a->gren_type;

#ifdef HALO_IMPORT
    if (!a->grenades[type] && a->grenades[type ^ 1]) {
        a->gren_type = (uint8_t)(type ^= 1);
    }
#endif
    if (!a->grenades[type]) {
        if (index == link_player()) game.sfx_flags |= SFX_EMPTY;
        return;
    }
    a->grenades[type]--;
#ifdef HALO_IMPORT
    reveal_camo(a, 256);
    a->throw_type = (uint8_t)type;
    a->throw_ticks = HALO_THROW_TICKS;
    a->reload = 0;
    a->zoom = 0;
    cancel_charge(a);
#else
    launch_grenade(index, type);
#endif
}

#ifdef HALO_IMPORT
static void halo_cool_weapons(actor *a)
{
    int slot;
    for (slot = 0; slot < 2; ++slot) {
        if (a->heat_lock[slot]) {
            unsigned mask = 1u << slot;
            int cue_at = halo_weapon_rules[a->weapon[slot]].vent_ticks;

            if (a->charge_vent & mask) cue_at -= HALO_PP_VENT_DELAY;
            if (a->heat_lock[slot] == cue_at && slot == a->slot && a == &game.actors[link_player()])
                halo_weapon_sound(a->weapon[slot], HALO_SOUND_VENT);
            if (slot == a->slot && a->alive && (a->heat_lock[slot] % 5u) == 0u) {
                sim_effect_owned(HALO_PP_IMPACT_FX, a->x, a->y + EYE_STAND + 8192, a->z,
                                 (int)(a - game.actors), EFFECT_FLAG_HIDE_FP);
            }
            if (--a->heat_lock[slot] == 0) {
                a->heat[slot] = 0;
                a->charge_vent &= ~mask;
            }
        } else if (slot != a->slot || (!a->cool && a->charge < HALO_PP_CHARGE)) {
            int remaining = a->heat[slot] - HEAT_COOL;
            a->heat[slot] = (int16_t)(remaining > 0 ? remaining : 0);
        }
    }
}

static void halo_primary(int index, const actor_cmd *cmd, uint32_t pressed, const weapon_def *w)
{
    actor *a = &game.actors[index];
    int slot = a->slot, id = a->weapon[slot];
    const halo_weapon_rule *rule = &halo_weapon_rules[id];
    int held = (cmd->buttons & CMD_FIRE) != 0;
    int pressed_fire = (pressed & CMD_FIRE) != 0;
    int automatic = id == HALO_W_PISTOL ? game.setup.sidearm_auto :
                    id != HALO_W_PLASMA_PISTOL && rule->automatic;

    if (rule->rate_range) {
        int spin = a->fire_spin;

        if (held && !a->heat_lock[slot]) spin += rule->spin_up;
        else spin -= rule->spin_down;
        a->fire_spin = spin > 255 ? 255 : spin < 0 ? 0 : spin;
    }

    if (a->heat_lock[slot]) {
        cancel_charge(a);
        return;
    }
    if (id == HALO_W_PLASMA_PISTOL) {
        if (held && a->clip[slot] >= 50) {
            if (a->charge < HALO_PP_CHARGE) {
                ++a->charge;
                if (index == link_player()) {
                    if (a->charge == 5) halo_queue_sound(HALO_WAVE_PLASMA_PISTOL_CHARGE_START);
                    if (a->charge == HALO_PP_CHARGE) halo_audio_loop_sound(HALO_WAVE_PLASMA_PISTOL_CHARGE);
                }
            } else {
                if ((game.tick & 1u) && a->clip[slot] > 50) {
                    --a->clip[slot];
                }
                if (index == link_player() && !plat_audio_busy() &&
                    !plat_audio_looping(HALO_WAVE_PLASMA_PISTOL_CHARGE)) {
                    halo_audio_loop_sound(HALO_WAVE_PLASMA_PISTOL_CHARGE);
                }
            }
        } else {
            int was_charged = a->charge >= HALO_PP_CHARGE;

            cancel_charge(a);
            if (!held && was_charged && a->clip[slot] >= 50) {
                fx eye[3], dir[3];

                eye_of(a, eye);
                forward_of(a, dir);
                sim_launch(index, PROJ_OVERCHARGE, eye, dir, 65536, w->damage, 0, 4 * TICK_HZ);
                a->clip[slot] -= 50;
                a->heat[slot] = 1600;
                a->heat_lock[slot] = rule->vent_ticks;
                a->charge_vent |= 1u << slot;
                a->fire_flash = HALO_FIRE_TICKS;
                a->recoil_ticks = 8;
                a->charge_release = HALO_PP_RELEASE_TICKS;
                reveal_camo(a, rule->camo_fire);
                if (index == link_player()) {
                    ++game.player_shots;
                    halo_queue_sound(HALO_WAVE_FIRE_PLASMA_PISTOL_OVERCHARGE);
                } else {
                    halo_world_sound(HALO_WAVE_FIRE_PLASMA_PISTOL_OVERCHARGE,
                                     eye[0], eye[1], eye[2], HALO_WORLD_FIRE);
                }
            }
        }
    }
    if (a->fire_buffer) --a->fire_buffer;
    if (!automatic && pressed_fire && a->cool > 0 && a->cool <= 4 && !a->reload && !a->melee && !a->swap) {
        a->fire_buffer = (uint8_t)(a->cool + 1);
    }
    if (a->cool || (!automatic && !pressed_fire && !a->fire_buffer) || (automatic && !held)) return;
    if (!automatic && !held && !a->fire_buffer) return;
    a->fire_buffer = 0;
    if (!a->clip[slot] || (id != HALO_W_FUEL_ROD && a->clip[slot] < rule->cost)) {
        if (a->reserve[slot] > 0) start_reload(a, w);
        else if (pressed_fire && index == link_player()) game.sfx_flags |= SFX_EMPTY;
        return;
    }
    a->clip[slot] = a->clip[slot] < rule->cost ? 0 : a->clip[slot] - rule->cost;
    fire_weapon(index, w);
    if (rule->rate_low) {
        unsigned rate = rule->rate_low + rule->rate_range * a->fire_spin / 255;
        unsigned period = ((TICK_HZ << 16) + rate / 2) / rate + a->fire_fraction;

        a->cool = period >> 8;
        a->fire_fraction = period & 255;
    }
    a->heat[slot] += rule->heat;
    if (rule->vent_ticks && a->heat[slot] >= 1600) {
        a->heat_lock[slot] = rule->vent_ticks;
        a->heat[slot] = 1600;
        a->charge_vent &= ~(1u << slot);
    }
}
#endif

static void weapon_tick(int index, const actor_cmd *cmd, uint32_t pressed)
{
    actor *a = &game.actors[index];
    int s = a->slot;
    const weapon_def *w;

    if (a->cool) a->cool--;
    if (a->melee) a->melee--;
    if (a->swap) a->swap--;
#ifdef HALO_IMPORT
    halo_cool_weapons(a);
#else
    if (a->heat_lock) a->heat_lock--;
    if (a->heat > 0) {
        a->heat = (int16_t)(a->heat - HEAT_COOL);
        if (a->heat < 0) a->heat = 0;
    }
#endif
#ifdef HALO_IMPORT
    if (a->throw_ticks) {
        if (--a->throw_ticks == HALO_THROW_RELEASE) {
            launch_grenade(index, a->throw_type);
        }
        return;
    }
    if (a->carrying >= 0) {
        if (a->carrying == CARRY_ODDBALL && (pressed & CMD_SWAP)) drop_beacon(a, index);
        else if ((pressed & CMD_MELEE) && !a->melee) do_melee(index);
        return;
    }
#endif
    if (a->weapon[s] < 0) {
        return;
    }
    w = &weapons[a->weapon[s]];
    if (pressed & CMD_MELEE && !a->melee) {
        do_melee(index);
        return;
    }
    if (pressed & CMD_SWAP && a->weapon[s ^ 1] >= 0) {
        a->slot = (uint8_t)(s ^ 1);
        a->reload = 0;
        a->swap = 8;
#ifdef HALO_IMPORT
        cancel_charge(a);
        a->charge_release = a->fire_spin = 0;
        a->shotgun_chamber = a->shotgun_pump_pending = a->sniper_bolt = a->shell_bump_ticks = 0;
        a->fire_fraction = 255;
#else
        a->charge = 0;
#endif
        a->zoom = 0;
        return;
    }
    if (pressed & CMD_GTYPE) {
        a->gren_type ^= 1;
    }
    if (pressed & CMD_ZOOM && w->zoom > 1) {
#ifdef HALO_IMPORT
        a->zoom = a->zoom < (w->zoom == 4 ? 2 : 1) ? a->zoom + 1 : 0;
#else
        a->zoom = a->zoom ? 0 : 1;
#endif
    }
    if (pressed & CMD_GRENADE && !a->melee) {
        throw_grenade(index);
        return;
    }
    if (a->reload) {
        if (a->reload_shell && cmd->buttons & CMD_FIRE && a->clip[s] > 0) {
            a->reload = 0;   /* a shell reload stops for a shot */
        } else {
            a->reload--;
            if (a->reload == 0) {
                finish_reload(a, w);
            }
            return;
        }
    }
    if (a->melee || a->swap) {
        return;
    }
    if (pressed & (CMD_RELOAD | CMD_RELOAD_WEAPON)) {
        start_reload(a, w);
        return;
    }
#ifdef HALO_IMPORT
    halo_primary(index, cmd, pressed, w);
#else
    if (w->kind == 5) {
        /* Railpin: hold to charge, and it fires itself when full. */
        if (cmd->buttons & CMD_FIRE && a->clip[s] > 0 && !a->cool) {
            a->charge++;
            if (a->charge >= RAIL_CHARGE) {
                a->charge = 0;
                a->clip[s]--;
                fire_weapon(index, w);
            }
        } else {
            a->charge = 0;
        }
        return;
    }
    if (!(cmd->buttons & CMD_FIRE) || a->cool) {
        return;
    }
    if (w->kind == 0 && a->weapon[s] == 0 && !game.setup.sidearm_auto && !(pressed & CMD_FIRE)) {
        return;   /* semi-automatic sidearm: one shot per pull */
    }
    if (w->kind == 4) {
        if (a->heat_lock) {
            return;
        }
        a->heat = (int16_t)(a->heat + HEAT_PER_SHOT * 16);
        if (a->heat >= 100 * 16) {
            a->heat_lock = HEAT_LOCK;
            a->heat = 100 * 16;
        }
        if (a->clip[s] == 0) {
            game.sfx_flags |= SFX_EMPTY;
            return;
        }
        a->clip[s]--;
        fire_weapon(index, w);
        return;
    }
    if (a->clip[s] == 0) {
        if (a->reserve[s] > 0) {
            start_reload(a, w);
        } else if (pressed & CMD_FIRE) {
            game.sfx_flags |= SFX_EMPTY;
        }
        return;
    }
    a->clip[s]--;
    fire_weapon(index, w);
#endif
}

static void give_weapon(actor *a, int weapon, uint16_t clip, uint16_t reserve)
{
    int s = a->slot;

    if (a->weapon[s ^ 1] < 0) {
        s ^= 1;
        a->slot = (uint8_t)s;
    }
    a->weapon[s] = (int8_t)weapon;
#ifdef HALO_IMPORT
    a->cool = 10;  /* 12 ready ticks at the reference simulation's 30 Hz. */
    a->heat[s] = a->heat_lock[s] = 0;
    a->charge_vent &= ~(1u << s);
    a->charge_release = a->fire_spin = 0;
    a->shotgun_chamber = a->shotgun_pump_pending = a->sniper_bolt = a->shell_bump_ticks = 0;
    a->fire_fraction = 255;
    cancel_charge(a);
#else
    a->charge = 0;
#endif
    a->clip[s] = clip;
    a->reserve[s] = reserve;
    a->reload = 0;
    a->zoom = 0;
}

/* Walking over something useful takes it; a new weapon needs the button. */
static uint32_t pickup_tick(int index, uint32_t pressed)
{
    actor *a = &game.actors[index];
    int i, s;

    for (i = 0; i < game.pickup_count; i++) {
        pickup *p = &game.pickups[i];
        int kind = p->kind, taken = 0;
#ifdef HALO_IMPORT
        unsigned cue = HALO_WAVE_PICKUP_AMMO;
#endif

        if (!p->active || fx_dist3d(p->x - a->x, p->y - a->y, p->z - a->z) > PICKUP_REACH) {
            continue;
        }
        if (kind < WEAPON_COUNT) {
#ifdef HALO_IMPORT
            if (a->carrying == CARRY_ODDBALL) continue;
#endif
            for (s = 0; s < 2; s++) {
                if (a->weapon[s] == kind) {
#ifdef HALO_IMPORT
                    uint32_t cap = halo_weapon_rules[kind].reserve_cap;
                    if (a->reserve[s] < cap && p->reserve) {
                        uint16_t room = cap - a->reserve[s];
                        uint16_t rounds = p->reserve < room ? p->reserve : room;

                        a->reserve[s] += rounds;
                        p->reserve -= rounds;
                        if (p->reserve) {
                            if (index == link_player()) halo_queue_sound(cue);
                        } else {
                            taken = 1;
                        }
                    }
#else
                    uint32_t cap = weapons[kind].reserve;

                    if (a->reserve[s] < cap) {
                        uint32_t add = a->reserve[s] + weapons[kind].magazine;

                        a->reserve[s] = (uint16_t)(add > cap ? cap : add);
                        taken = 1;
                    }
#endif
                    break;
                }
            }
            if (s == 2 && !a->melee && (pressed & CMD_RELOAD || a->weapon[a->slot ^ 1] < 0)) {
#ifdef HALO_IMPORT
                uint16_t clip = p->clip, reserve = p->reserve;

                consume_pickup(i);
                if (a->weapon[a->slot ^ 1] >= 0) drop_weapon(a);
                give_weapon(a, kind, clip, reserve);
                if (index == link_player()) {
                    if (kind == HALO_W_SHOTGUN) halo_queue_sound(HALO_WAVE_PICKUP_SHOTGUN);
                    else if (kind == HALO_W_FUEL_ROD) halo_queue_sound(HALO_WAVE_PICKUP_FUEL_ROD);
                    else halo_queue_sound(HALO_WAVE_PICKUP_WEAPON);
                }
                return pressed & ~CMD_RELOAD;
#else
                give_weapon(a, kind, weapons[kind].magazine, weapons[kind].reserve);
                taken = 1;
#endif
            }
        } else if (kind == 10 || kind == 11) {
#ifdef HALO_IMPORT
            cue = HALO_WAVE_PICKUP_GRENADE;
#endif
            if (a->grenades[kind - 10] < GRENADE_MAX) {
                a->grenades[kind - 10]++;
                taken = 1;
            }
        } else if (kind == 12) {
#ifdef HALO_IMPORT
            cue = HALO_WAVE_PICKUP_HEALTH;
            if (a->health < HEALTH_MAX * 16) {
                a->health = HEALTH_MAX * 16;
                taken = 1;
            }
#else
            if (a->health < HEALTH_MAX * 16) {
                int32_t h = a->health + REPAIR_AMOUNT * 16;

                a->health = (int16_t)(h > HEALTH_MAX * 16 ? HEALTH_MAX * 16 : h);
                taken = 1;
            }
#endif
#ifdef HALO_IMPORT
        } else if (kind == HALO_ITEM_CAMO) {
            a->camo_ticks = HALO_CAMO_TICKS;
            a->camo_reveal = 0;
            cue = HALO_WAVE_PICKUP_CAMO;
            taken = 1;
        } else if (kind == HALO_ITEM_OVERSHIELD && a->bonus_shield == 0) {
            cue = HALO_WAVE_PICKUP_OVERSHIELD;
            a->bonus_shield = 2 * SHIELD_MAX * 16;
#else
        } else if (a->bonus_shield == 0) {
            a->bonus_shield = OVERCHARGE * 16;
#endif
            a->shield = SHIELD_MAX * 16 + a->bonus_shield;
            taken = 1;
        }
        if (taken) {
#ifdef HALO_IMPORT
            consume_pickup(i);
            if (index == link_player()) halo_queue_sound(cue);
#else
            p->active = 0;
            p->wait = PICKUP_RESPAWN;
#endif
            game.sfx_flags |= SFX_PICKUP;
        }
    }
    return pressed;
}

#ifdef HALO_IMPORT
/* GBA lift rises at 2 source world units per second. Its step onto the
 * landing uses the original player run speed, 2.25 source units per second. */
#define LADDER_RISE (399507 / TICK_HZ)
#define LADDER_STEP (449446 / TICK_HZ)
#define LADDER_REACH (ACTOR_RADIUS + 49938)  /* quarter source world unit */
#define LADDER_FOOT_MARGIN 39951            /* fifth source world unit */
#define LADDER_SIDE_MARGIN 9988             /* twentieth source world unit */
#define LADDER_DISMOUNT (FX_ONE * 2 / 5)     /* near the cooked upper platform */

static int ladder_contains(const ladder_point *ladder, const actor *a)
{
    fx x = a->x - ladder->centre.x, z = a->z - ladder->centre.z;
    fx out, along;
    fx limit = ladder->half_width + LADDER_REACH;

    if (x < -limit || x > limit || z < -limit || z > limit ||
        a->y < ladder->centre.y - LADDER_FOOT_MARGIN || a->y >= ladder->top) return 0;
    out = FX_MUL(x, ladder->nx) + FX_MUL(z, ladder->nz);
    along = FX_MUL(z, ladder->nx) - FX_MUL(x, ladder->nz);
    return out >= 0 && out <= LADDER_REACH &&
           along >= -ladder->half_width - LADDER_SIDE_MARGIN &&
           along <= ladder->half_width + LADDER_SIDE_MARGIN;
}

static int ladder_move(int index, int jump)
{
    actor *a = &game.actors[index];
    const ladder_point *ladder = 0;
    unsigned i;

    if (jump) {
        a->ladder = 0;
        return 0;
    }
    if (a->ladder && arena.ladders && a->ladder <= arena.head->ladders) {
        ladder = &arena.ladders[a->ladder - 1];
        if (a->y < ladder->top && !ladder_contains(ladder, a)) ladder = 0;
    }
    if (!ladder && arena.ladders) {
        a->ladder = 0;
        for (i = 0; i < arena.head->ladders; ++i) {
            if (!ladder_contains(&arena.ladders[i], a)) continue;
            ladder = &arena.ladders[i];
            a->ladder = (uint8_t)(i + 1);
            break;
        }
    }
    if (!ladder) return 0;
    a->on_ground = 0;
    a->crouched = 0;
    if (a->y < ladder->top) {
        fx into = FX_MUL(a->vx, ladder->nx) + FX_MUL(a->vz, ladder->nz);
        fx old_y = a->y;

        if (into < 0) {
            a->vx -= FX_MUL(into, ladder->nx);
            a->vz -= FX_MUL(into, ladder->nz);
        }
        if (a->vy < 0) a->vy = 0;
        a->vy += (LADDER_RISE - a->vy) / 4;
        if (a->y + a->vy > ladder->top) a->vy = ladder->top - a->y;
        world_move(&a->x, &a->y, &a->z, &a->vx, &a->vy, &a->vz, ACTOR_RADIUS, ACTOR_HEIGHT,
                   &a->on_ground);
        /* A blocked rider can move away, drop off, or try the other side.
         * Never raise them through a solid ledge to force a cooked link. */
        if (a->y == old_y && !a->vy) a->ladder = 0;
    } else {
        fx dx = ladder->landing.x - a->x, dz = ladder->landing.z - a->z;
        fx distance = fx_dist2d(dx, dz);
        fx scale = distance > LADDER_STEP ? (fx)((LADDER_STEP << 8) / (distance >> 8)) : FX_ONE;
        fx x = a->x + FX_MUL(dx, scale), z = a->z + FX_MUL(dz, scale);

        a->vx = a->vy = a->vz = 0;
        if (world_blocked(x, a->y, z, ACTOR_RADIUS, ACTOR_HEIGHT)) {
            a->ladder = 0;
            return 0;
        }
        a->x = x;
        a->z = z;
        if (distance <= LADDER_STEP) {
            fx floor = world_ground(x, z, a->y);

            if (floor <= a->y + STEP_HEIGHT && a->y - floor <= LADDER_DISMOUNT &&
                !world_blocked(x, floor, z, ACTOR_RADIUS, ACTOR_HEIGHT)) {
                a->y = floor;
                a->on_ground = 1;
            }
            a->ladder = 0;
        }
    }
    a->fall_from = (int16_t)(a->y >> 12);
    if (a->y < arena.death_floor) kill_actor(index, index);
    return 1;
}
#endif

#ifdef HALO_IMPORT
/* Fast check whether a live visible enemy lies inside the human aim friction cone. */
static int aim_target_friction(int index, const actor *a)
{
    fx eye[3], dir[3], along;
    int hit;

    if (!game.setup.aim_assist) return 0;
    eye_of(a, eye);
    forward_of(a, dir);
    hit = ray_actor(index, eye, dir, 48 * FX_ONE, &along, 0);
    if (hit < 0 || game_allies(&game.actors[hit], a) ||
        !halo_camo_visibility(&game.actors[hit])) {
        return 0;
    }
    {
        const actor *t = &game.actors[hit];
        fx target[3] = { t->x, t->y + (t->crouched ? 42000 : 58982), t->z };
        int32_t wt;
        if (world_ray(eye, target, &wt) && wt < FX_ONE - 1024) return 0;
    }
    return 1;
}
#endif

static void move_actor(int index, const actor_cmd *cmd)
{
    actor *a = &game.actors[index];
    int32_t yaw;
    fx sy, cy, wish_x, wish_z, top, ax, az;
    int32_t pitch_limit = PITCH_LIMIT * 16;
    int32_t dyaw = cmd->turn * (TURN_SPEED / 5);
    int32_t dpitch = cmd->look * (LOOK_SPEED / 5);

#ifdef HALO_IMPORT
    if (index < game.setup.humans) {
        int weapon = a->weapon[a->slot];
        int zshift = 0;
        if (a->zoom && weapon >= 0) {
            const halo_reticle_tuning *tuning = &halo_reticle_tunings[weapon];
            unsigned zoom = a->zoom == 1 ? tuning->min_zoom : tuning->max_zoom;
            zshift = zoom >= 8 ? 3 : zoom >= 4 ? 2 : zoom >= 2 ? 1 : 0;
        }
        if (dyaw || dpitch) {
            if (dyaw && dpitch) {
                dyaw = (dyaw * 23) >> 5;
                dpitch = (dpitch * 23) >> 5;
            }
            if (zshift) {
                if (dyaw) {
                    int32_t s = dyaw >> zshift;
                    dyaw = s ? s : (dyaw > 0 ? 1 : -1);
                }
                if (dpitch) {
                    int32_t s = dpitch >> zshift;
                    dpitch = s ? s : (dpitch > 0 ? 1 : -1);
                }
            }
            /* Smooth 2-tick micro-aim ramp for pinpoint tap adjustments (both hip & scoped). */
            if (a->turn_hold == 0) {
                if (dyaw) {
                    int32_t s = dyaw >> 1;
                    dyaw = s ? s : (dyaw > 0 ? 1 : -1);
                }
                if (dpitch) {
                    int32_t s = dpitch >> 1;
                    dpitch = s ? s : (dpitch > 0 ? 1 : -1);
                }
            } else if (a->turn_hold == 1) {
                dyaw = (dyaw * 3) >> 2;
                dpitch = (dpitch * 3) >> 2;
            }
            /* Subtle Halo CE sticky-reticle friction when tracking a visible enemy. */
            if (aim_target_friction(index, a)) {
                if (dyaw) {
                    int32_t s = (dyaw * 5) >> 3;
                    dyaw = s ? s : (dyaw > 0 ? 1 : -1);
                }
                if (dpitch) {
                    int32_t s = (dpitch * 5) >> 3;
                    dpitch = s ? s : (dpitch > 0 ? 1 : -1);
                }
            }
            if (a->turn_hold < 8) ++a->turn_hold;
        } else {
            a->turn_hold = 0;
        }
    }
#endif
    a->yaw16 += dyaw;
    a->pitch16 += dpitch;
    if (a->pitch16 > pitch_limit) a->pitch16 = pitch_limit;
    if (a->pitch16 < -pitch_limit) a->pitch16 = -pitch_limit;
    yaw = a->yaw16 >> 4;
    sy = vbe_sin_q16(yaw);
    cy = vbe_sin_q16(yaw + 256);
    a->crouched = (cmd->buttons & CMD_CROUCH) != 0 && a->on_ground;
    top = a->crouched ? CROUCH_SPEED : WALK_SPEED;
#ifdef HALO_IMPORT
    if (game.setup.free_for_all && a->slayer_speed_percent != 100)
        top = top * a->slayer_speed_percent / 100;
#endif
    if (a->carrying >= 0) {
        top = top * 3 / 4;
    }
    wish_x = cmd->forward * sy + cmd->strafe * cy;
    wish_z = cmd->forward * cy - cmd->strafe * sy;
    if (cmd->forward && cmd->strafe) {
        wish_x = FX_MUL(wish_x, 46341);   /* diagonal is no faster */
        wish_z = FX_MUL(wish_z, 46341);
    }
    if (a->on_ground) {
        a->vx = FX_MUL(a->vx, FRICTION);
        a->vz = FX_MUL(a->vz, FRICTION);
    }
    ax = FX_MUL(wish_x, a->on_ground ? GROUND_ACCEL : AIR_ACCEL);
    az = FX_MUL(wish_z, a->on_ground ? GROUND_ACCEL : AIR_ACCEL);
    a->vx += ax;
    a->vz += az;
    {
        fx speed = fx_dist2d(a->vx, a->vz);

        if (speed > top) {
            int32_t scale = (int32_t)(((uint32_t)top << 8) / (uint32_t)(speed >> 8));

            a->vx = FX_MUL(a->vx, scale);
            a->vz = FX_MUL(a->vz, scale);
        }
    }
#ifdef HALO_IMPORT
    if (ladder_move(index, cmd->buttons & CMD_JUMP)) {
        if (cmd->forward || cmd->strafe || a->vy > 0) a->walk_phase++;
        return;
    }
#endif
#ifdef HALO_IMPORT
    if (a->on_ground) {
        a->coyote_ticks = 3;
    } else if (a->coyote_ticks) {
        --a->coyote_ticks;
    }
    if ((cmd->buttons & CMD_JUMP) && !(a->last_buttons & CMD_JUMP)) {
        a->jump_buffer = 3;
    } else if (cmd->buttons & CMD_JUMP && a->on_ground) {
        a->jump_buffer = 1;
    } else if (a->jump_buffer) {
        --a->jump_buffer;
    }
    if (a->jump_buffer && a->coyote_ticks) {
        a->crouched = 0;
        a->vy = JUMP_SPEED;
        a->on_ground = 0;
        a->coyote_ticks = 0;
        a->jump_buffer = 0;
    }
#else
    if (cmd->buttons & CMD_JUMP && a->on_ground && !a->crouched) {
        a->vy = JUMP_SPEED;
        a->on_ground = 0;
    }
#endif
    if (!a->on_ground) {
        a->vy -= GRAVITY;
    }
#ifdef HALO_IMPORT
    if (a->on_ground && a->y > arena.death_floor) {
#else
    if (a->on_ground && a->y > (-(50 << 16))) {
#endif
        a->fall_from = (int16_t)(a->y >> 12);
    } else if ((int16_t)(a->y >> 12) > a->fall_from) {
        a->fall_from = (int16_t)(a->y >> 12);
    }
    {
        uint8_t was_air = !a->on_ground;

        a->on_ground = a->on_ground ? 1 : 0;
        world_move(&a->x, &a->y, &a->z, &a->vx, &a->vy, &a->vz, ACTOR_RADIUS, ACTOR_HEIGHT,
                   &a->on_ground);
        if (was_air && a->on_ground) {
            fx fell = ((fx)a->fall_from << 12) - a->y;

            if (fell > SAFE_FALL) {
                sim_damage(index, index, (int)((fell - SAFE_FALL) >> 13), 100);
            }
        }
    }
#ifdef HALO_IMPORT
    if (a->y < arena.death_floor) {
#else
    if (a->y < -(20 << 16)) {
#endif
        kill_actor(index, index);   /* fell out of the arena */
    }
#ifdef HALO_IMPORT
    if (fx_dist2d(a->vx, a->vz) > FX_ONE / 100) {
#else
    if (cmd->forward || cmd->strafe) {
#endif
        a->walk_phase++;
    }
}

static void regen_tick(actor *a)
{
    if (a->shield_wait) {
        a->shield_wait--;
#ifdef HALO_IMPORT
        if (!a->shield_wait && a->alive && a->shield < SHIELD_MAX * 16) {
            a->shield_fx_kind = 3;
            a->shield_fx_ticks = 4;
            a->shield_recharge_row = (uint8_t)(((unsigned)a->shield * 31u) / (SHIELD_MAX * 16u));
            a->visor_flash_ticks = 6;
            a->visor_flash_kind = 3;
            if (a == &game.actors[link_player()]) {
                halo_feedback_sound(HALO_WAVE_SHIELD_RECHARGE);
            }
        }
#endif
    } else if (a->shield < SHIELD_MAX * 16) {
        int32_t s = a->shield + SHIELD_RATE;

        a->shield = (int16_t)(s > SHIELD_MAX * 16 ? SHIELD_MAX * 16 : s);
#ifdef HALO_IMPORT
        if (a->alive) {
            a->shield_fx_kind = 3;
            a->shield_fx_ticks = 4;
            a->shield_recharge_row = (uint8_t)(((unsigned)a->shield * 31u) / (SHIELD_MAX * 16u));
        }
#endif
    }
    if (a->shield > SHIELD_MAX * 16 && (game.tick & 1) == 0) {
        a->shield--;   /* overcharge fades */
    }
    if (a->shield <= SHIELD_MAX * 16) {
        a->bonus_shield = 0;
    }
}

#ifdef HALO_IMPORT
static int solo_spawn(int index, const arena_head *h)
{
    /* Original Slayer penalizes starts within five world units of each
     * opponent. Squaring the rating preserves ordering with its sqrt draw. */
    const fx one_unit = 199754;
    uint32_t best = 0;
    int selected = -1;

    for (unsigned i = 0; i < h->spawns; ++i) {
        const spawn_point *point = &arena.spawns[i];
        fx rating = FX_ONE;

        if (!(point->pad & 1u)) continue;
        for (unsigned v = 0; v < game.vehicle_count; ++v) {
            const vehicle *vehicle = &game.vehicles[v];
            fx clearance = vehicles[vehicle->kind].radius + one_unit / 10;

            if (vehicle->alive && fx_dist3d(vehicle->x - point->x, vehicle->y - point->y,
                                           vehicle->z - point->z) < clearance) {
                rating = 0;
                break;
            }
        }
        for (int j = 0; rating && j < MAX_ACTORS; ++j) {
            const actor *opponent = &game.actors[j];
            fx distance;

            if (j == index || !opponent->alive) continue;
            distance = fx_dist3d(opponent->x - point->x, opponent->y - point->y, opponent->z - point->z);
            if (distance < 2 * one_unit) rating = 0;
            else if (distance < 5 * one_unit)
                rating = FX_MUL(rating, fx_ratio(distance - 2 * one_unit, 3 * one_unit));
        }
        uint32_t weighted = (uint32_t)(unsigned)FX_MUL(rating, rating) * (game_rand() >> 16);

        if (weighted > best) {
            best = weighted;
            selected = (int)i;
        }
    }
    return selected;
}
#endif

void sim_spawn(int index)
{
    actor *a = &game.actors[index];
    const arena_head *h = arena.head;
    uint32_t i, best = 0;
    fx best_score = -1;
    int weapon_count = game.setup.start_weapons;

#ifdef HALO_IMPORT
    if (game.setup.free_for_all) {
        int selected = solo_spawn(index, h);

        if (selected < 0) {
            a->respawn = 1;
            return;
        }
        best = (unsigned)selected;
    } else
#endif
    for (i = 0; i < h->spawns; i++) {
        const spawn_point *s = &arena.spawns[i];
        fx nearest = 200 << 16;
        int k;

#ifdef HALO_IMPORT
        unsigned mode = game.setup.rule == RULE_BEACON ? 2u << a->team :
            game.setup.rule == RULE_ZONE ? 8u : game.setup.rule == RULE_ODDBALL ? 16u :
            game.setup.rule == RULE_RACE ? 32u : 1u;
        if (!(s->pad & mode)) continue;
        if (game.setup.rule == RULE_SLAYER && s->team != a->team && s->team != 255 && h->spawns > 4) {
#else
        if (s->team != a->team && s->team != 255 && h->spawns > 4) {
#endif
            continue;
        }
        for (k = 0; k < MAX_ACTORS; k++) {
            const actor *o = &game.actors[k];

            if (k != index && o->alive) {
                fx d = fx_dist2d(o->x - s->x, o->z - s->z);

                if (game_allies(o, a)) {
                    d += 8 << 16;   /* a teammate nearby is fine */
                }
                if (d < nearest) {
                    nearest = d;
                }
            }
        }
        nearest += (fx)(game_rand() & 0x3FFFF);
        if (nearest > best_score) {
            best_score = nearest;
            best = i;
        }
    }
    {
        const spawn_point *s = &arena.spawns[best];

        a->x = s->x;
        a->y = s->y;
        a->z = s->z;
        a->yaw16 = (int32_t)s->yaw << 4;
    }
    a->pitch16 = 0;
    a->vx = a->vy = a->vz = 0;
    a->alive = 1;
    a->on_ground = 1;
    a->crouched = 0;
    a->shield = SHIELD_MAX * 16;
    a->health = HEALTH_MAX * 16;
    a->bonus_shield = 0;
    a->shield_wait = 0;
    a->spawn_guard = SPAWN_SHIELD;
    a->slot = 0;
    a->zoom = 0;
    a->weapon[0] = 0;
    a->clip[0] = weapons[0].magazine;
    a->reserve[0] = weapons[0].reserve;
    a->weapon[1] = weapon_count > 1 ? 1 : -1;
    a->clip[1] = weapon_count > 1 ? weapons[1].magazine : 0;
    a->reserve[1] = weapon_count > 1 ? weapons[1].reserve : 0;
    a->grenades[0] = 2;
    a->grenades[1] = 1;
    a->gren_type = 0;
    a->cool = a->reload = a->melee = a->swap = a->charge = 0;
#ifdef HALO_IMPORT
    a->throw_ticks = a->throw_type = a->burn_ticks = 0;
    a->camo_ticks = a->camo_reveal = 0;
    a->heat[0] = a->heat[1] = a->heat_lock[0] = a->heat_lock[1] = 0;
    a->charge_vent = 0;
    a->charge_release = a->fire_spin = 0;
    a->shotgun_chamber = 0;
    a->fire_fraction = 255;
#else
    a->heat = 0;
    a->heat_lock = 0;
#endif
    a->vehicle = -1;
    a->seat = -1;
    a->carrying = -1;
    a->fall_from = (int16_t)(a->y >> 12);
    a->target = -1;
    a->nav_goal = -1;
    a->nav_at = -1;
#ifdef HALO_IMPORT
    a->nav_from = a->nav_to = a->nav_next = -1;
    a->teleport_lock = a->teleport_flash = a->teleport_blocked = a->telefrag = 0;
    a->ladder = 0;
    a->vehicle_exit_protect = 0;
    a->shield_fx_ticks = a->shield_fx_kind = a->shield_recharge_row = 0;
    a->sniper_bolt = a->recoil_ticks = a->shell_bump_ticks = 0;
    a->shield_low_cool = a->visor_flash_ticks = a->visor_flash_kind = 0;
    a->shotgun_pump_pending = 0;
    a->fire_buffer = a->turn_hold = 0;
    memset(a->damage_from, 0, sizeof(a->damage_from));
#endif
    a->stuck = 0;
}

static void proj_explode(projectile *p)
{
    int effect_kind = 1;
#ifdef HALO_IMPORT
    int cue;
    fx core = 0;
    int edge = 0;

    switch (p->kind) {
    case PROJ_FRAG: effect_kind = HALO_FRAG_FX; cue = HALO_WAVE_EXPLODE_FRAG; break;
    case PROJ_MINE: effect_kind = HALO_PLASMA_FX; cue = HALO_WAVE_EXPLODE_PLASMA; break;
    case PROJ_ROCKET: effect_kind = HALO_ROCKET_FX; cue = HALO_WAVE_EXPLODE_ROCKET; break;
    case PROJ_HOG_ROCKET:
        effect_kind = HALO_ROCKET_FX; cue = HALO_WAVE_EXPLODE_ROCKET;
        core = HALO_HOG_ROCKET_CORE; edge = HALO_HOG_ROCKET_EDGE;
        break;
    case PROJ_BOMB: effect_kind = HALO_FUEL_FX; cue = HALO_WAVE_EXPLODE_FUEL_ROD; break;
    case PROJ_BANSHEE_FUEL:
        effect_kind = HALO_FUEL_FX; cue = HALO_WAVE_EXPLODE_FUEL_ROD;
        core = HALO_BANSHEE_FUEL_CORE; edge = HALO_BANSHEE_FUEL_EDGE;
        break;
    case PROJ_TANK_SHELL:
        effect_kind = HALO_TANK_BLAST_FX; cue = HALO_WAVE_TANK_SHELL_IMPACT;
        core = HALO_SCORPION_SHELL_CORE; edge = HALO_SCORPION_SHELL_EDGE;
        break;
    default: cue = -1; break;
    }
    if (cue >= 0) halo_world_sound((unsigned)cue, p->x, p->y, p->z, HALO_WORLD_BLAST);
    /* Halo CE direct plasma grenade stick guarantees a lethal blast on a normal Spartan. */
    if (p->kind == PROJ_MINE && p->attached >= 0 && p->attached < MAX_ACTORS &&
        game.actors[p->attached].alive) {
        damage_actor(p->attached, p->owner, 260, 100,
                     halo_weapon_rules[HALO_W_PLASMA_PISTOL].camo_hit);
    }
    sim_splash_falloff(p->x, p->y, p->z, p->splash, p->damage, p->owner, effect_kind, core, edge);
    if (cue >= 0) {
        fx floor_y = world_ground(p->x, p->z, p->y);

        if (p->y - floor_y <= 78643) {
            sim_effect_owned(HALO_SCORCH_FX, p->x, floor_y + 2048, p->z, -1, EFFECT_FLAG_PERSIST);
        }
    }
#else
    sim_splash(p->x, p->y, p->z, p->splash, p->damage, p->owner, effect_kind);
#endif
    p->kind = PROJ_NONE;
}

static void steer_swarm(projectile *p)
{
    int i, best = -1;
    fx best_d = 30 << 16;

    for (i = 0; i < MAX_ACTORS; i++) {
        const actor *a = &game.actors[i];

        if (a->alive && !game_allies(a, &game.actors[p->owner])) {
#ifdef HALO_IMPORT
            fx front = FX_MUL(a->x - p->x, p->vx) + FX_MUL(a->z - p->z, p->vz);
            fx ppos[3] = { p->x, p->y, p->z };
            fx apos[3] = { a->x, a->y + (1 << 16), a->z };
            int32_t wt;
            if (front <= 0 || !halo_camo_visibility(a)) continue;
            if (world_ray(ppos, apos, &wt) && wt < FX_ONE - 1024) continue;
#endif
            fx d = fx_dist3d(a->x - p->x, a->y - p->y, a->z - p->z);

            if (d < best_d) {
                best_d = d;
                best = i;
            }
        }
    }
    if (best >= 0) {
        const actor *a = &game.actors[best];
        fx speed = weapons[9].speed;
#ifdef HALO_IMPORT
        if (p->kind == PROJ_OVERCHARGE) speed = FX_ONE;
#endif
        fx dx = a->x - p->x, dy = a->y + (1 << 16) - p->y, dz = a->z - p->z;
        int32_t scale = (int32_t)(((uint32_t)speed << 8) / (uint32_t)((best_d >> 8) + 1));

        p->vx += (FX_MUL(dx, scale) - p->vx) >> 2;
        p->vy += (FX_MUL(dy, scale) - p->vy) >> 2;
        p->vz += (FX_MUL(dz, scale) - p->vz) >> 2;
    }
}

#ifdef HALO_IMPORT
/* Sweep the projectile through the visible part of the segment. This keeps
 * fast plasma and rockets from jumping past a player or shooting through walls. */
static int projectile_actor(const projectile *p, const fx from[3], const fx step[3], fx *limit)
{
    fx length2 = FX_MUL(step[0], step[0]) + FX_MUL(step[1], step[1]) + FX_MUL(step[2], step[2]);
    fx reach_x = HIT_RADIUS + (step[0] < 0 ? -step[0] : step[0]);
    fx reach_z = HIT_RADIUS + (step[2] < 0 ? -step[2] : step[2]);
    int best = -1, i;

    for (i = 0; i < MAX_ACTORS; ++i) {
        const actor *a = &game.actors[i];
        fx x = a->x - from[0], y = a->y + 58982 - from[1], z = a->z - from[2];
        fx dot, t;

        if (!a->alive || i == p->owner ||
            x < -reach_x || x > reach_x || z < -reach_z || z > reach_z) continue;
        dot = FX_MUL(x, step[0]) + FX_MUL(y, step[1]) + FX_MUL(z, step[2]);
        if (dot <= 0 || length2 <= 0) t = 0;
        else if (dot >= length2) t = FX_ONE;
        else t = fx_ratio(dot, length2);
        if (t > *limit || (best >= 0 && t == *limit)) continue;
        x -= FX_MUL(step[0], t);
        y -= FX_MUL(step[1], t);
        z -= FX_MUL(step[2], t);
        if (fx_dist2d(x, z) < HIT_RADIUS && y > -58000 && y < 58000) {
            *limit = t;
            best = i;
        }
    }
    return best;
}

static void attach_projectile(projectile *p, int victim)
{
    p->armed = 1;
    p->attached = (int8_t)victim;
    if (p->kind == PROJ_MINE && p->owner == link_player()) ++game.player_plasma_sticks;
    if (victim >= 0) {
        const actor *a = &game.actors[victim];
        p->vx = p->x - a->x;
        p->vy = p->y - a->y;
        p->vz = p->z - a->z;
    } else {
        p->vx = p->vy = p->vz = 0;
    }
}

static void projectile_impact_fx(const projectile *p)
{
    int kind;

    switch (p->kind) {
    case PROJ_PLASMA:
    case PROJ_TURRET:
    case PROJ_GHOST: kind = HALO_PR_IMPACT_FX; break;
    case PROJ_PLASMA_PISTOL: kind = HALO_PP_IMPACT_FX; break;
    case PROJ_OVERCHARGE: kind = HALO_CHARGED_IMPACT_FX; break;
    default: return;
    }
    sim_effect(p->x, p->y, p->z, kind);
}

static int projectile_material_type(unsigned kind)
{
    switch (kind) {
    case PROJ_PLASMA: return HALO_IMPACT_PLASMA_RIFLE;
    case PROJ_PLASMA_PISTOL: return HALO_IMPACT_PLASMA_PISTOL;
    case PROJ_GHOST: return HALO_IMPACT_GHOST;
    case PROJ_SWARM: return HALO_IMPACT_NEEDLE;
    case PROJ_WARTHOG:
    case PROJ_WARTHOG_TRACE: return HALO_IMPACT_HOG;
    case PROJ_TANK_COAX:
    case PROJ_TANK_COAX_TRACE: return HALO_IMPACT_COAX;
    default: return -1;
    }
}

static void projectile_sound(const projectile *p, int type, int material)
{
    if (p->kind == PROJ_TURRET) type = HALO_SOUND_TURRET;
    if (p->kind == PROJ_OVERCHARGE && material < HALO_MAT_COUNT)
        type = HALO_SOUND_CHARGED;
    if (type >= 0) {
        halo_projectile_sound(type, material, p->x, p->y, p->z);
    }
}

static void stick_grenade(projectile *p, int victim)
{
    attach_projectile(p, victim);
    sim_effect(p->x, p->y, p->z, HALO_PLASMA_STICK_FX);
    halo_world_sound(HALO_WAVE_PLASMA_STICK, p->x, p->y, p->z, HALO_WORLD_IMPACT);
}

static void projectile_hit(projectile *p, int victim)
{
    actor *a = &game.actors[victim];
    int id;

    projectile_sound(p, projectile_material_type(p->kind),
                     a->shield > 0 ? HALO_SOUND_SHIELD : HALO_SOUND_ARMOR);
    switch (p->kind) {
    case PROJ_ROCKET:
    case PROJ_HOG_ROCKET:
    case PROJ_BOMB:
    case PROJ_BANSHEE_FUEL:
    case PROJ_TANK_SHELL:
        proj_explode(p);
        return;
    case PROJ_MINE:
        stick_grenade(p, victim);
        return;
    case PROJ_SWARM: {
        int i, embedded = 0;

        attach_projectile(p, victim);
        p->life = HALO_NEEDLE_FUSE;
        for (i = 0; i < MAX_PROJ; ++i) {
            const projectile *q = &game.proj[i];
            if (q->kind == PROJ_SWARM && q->attached == victim) ++embedded;
        }
        if (embedded >= HALO_NEEDLE_SUPER) {
            for (i = 0; i < MAX_PROJ; ++i) {
                projectile *q = &game.proj[i];
                if (q->kind == PROJ_SWARM && q->attached == victim) q->kind = PROJ_NONE;
            }
            sim_splash(p->x, p->y, p->z, 3 * FX_ONE, 60, p->owner, HALO_NEEDLE_SUPER_FX);
            halo_world_sound(HALO_WAVE_NEEDLER_SUPERCOMBINE, p->x, p->y, p->z, HALO_WORLD_BLAST);
            {
                static const int16_t sx[6] = { 1000, -1000, 700, -700, 0, 0 };
                static const int16_t sy[6] = { 450, 350, -300, 600, 950, -450 };
                static const int16_t sz[6] = { 400, -600, 850, -850, 450, -900 };
                fx origin[3] = { p->x, p->y, p->z };
                int b;

                for (b = 0; b < 6; ++b) {
                    fx dst[3] = {
                        p->x + ((fx)sx[b] << 7),
                        p->y + ((fx)sy[b] << 7),
                        p->z + ((fx)sz[b] << 7)
                    };
                    int32_t bt;

                    if (world_ray(origin, dst, &bt)) {
                        dst[0] = origin[0] + FX_MUL(dst[0] - origin[0], bt);
                        dst[1] = origin[1] + FX_MUL(dst[1] - origin[1], bt);
                        dst[2] = origin[2] + FX_MUL(dst[2] - origin[2], bt);
                    }
                    sim_tracer(origin, dst, TRACER_SHARD_BURST, 9);
                }
            }
        }
        return;
    }
    case PROJ_PLASMA:
        id = HALO_W_PLASMA_RIFLE;
        break;
    case PROJ_TURRET:
        projectile_impact_fx(p);
        sim_damage(victim, p->owner, p->damage, HALO_TURRET_BOLT_SHIELD_PCT);
        game.actors[p->owner].hit_marker = 3;
        p->kind = PROJ_NONE;
        return;
    case PROJ_GHOST:
        projectile_impact_fx(p);
        sim_damage(victim, p->owner, p->damage, HALO_GHOST_BOLT_SHIELD_PCT);
        game.actors[p->owner].hit_marker = 3;
        p->kind = PROJ_NONE;
        return;
    case PROJ_WARTHOG:
    case PROJ_WARTHOG_TRACE:
    case PROJ_TANK_COAX:
    case PROJ_TANK_COAX_TRACE:
        sim_effect(p->x, p->y, p->z, 0);
        sim_damage(victim, p->owner, p->damage, 100);
        game.actors[p->owner].hit_marker = 3;
        p->kind = PROJ_NONE;
        return;
    case PROJ_FLAME:
        id = HALO_W_FLAMETHROWER;
        if (!a->spawn_guard && !game_allies(a, &game.actors[p->owner])) {
            a->burn_ticks = 2 * TICK_HZ;
            a->burn_owner = (uint8_t)p->owner;
        }
        break;
    default:
        id = HALO_W_PLASMA_PISTOL;
        break;
    }
    projectile_impact_fx(p);
    if (p->kind == PROJ_OVERCHARGE && a->shield > 0) {
        if (!a->spawn_guard && !game_allies(a, &game.actors[p->owner])) {
            sim_damage(victim, p->owner, 0, 100);
            a->shield = 0;
            a->shield_fx_ticks = 18;
            a->shield_fx_kind = 2;
            reveal_camo(a, halo_weapon_rules[id].camo_hit);
            a->visor_flash_ticks = 8;
            a->visor_flash_kind = 2;
            if (victim == link_player()) {
                halo_feedback_sound(HALO_WAVE_SHIELD_DOWN);
            }
            for (int s = 0; s < 2; ++s) {
                fx jx = (fx)(game_rand() % 19661u) - 9830;
                fx jy = (fx)(game_rand() % 19661u) - 9830;
                fx jz = (fx)(game_rand() % 19661u) - 9830;

                sim_effect_owned(HALO_SHIELD_SPARK_FX, p->x + jx, p->y + jy, p->z + jz,
                                 victim, EFFECT_FLAG_SHIELD);
            }
        }
    } else {
        damage_actor(victim, p->owner, p->damage, weapons[id].shield_pct, halo_weapon_rules[id].camo_hit);
    }
    game.actors[p->owner].hit_marker = 3;
    p->kind = PROJ_NONE;
}

static void proj_tick(void)
{
    int i;
    for (i = 0; i < MAX_PROJ; ++i) {
        projectile *p = &game.proj[i];
        fx from[3], to[3], step[3], wall_at, limit;
        int wall, hit, material_type, material = HALO_MAT_UNKNOWN;

        if (p->kind == PROJ_NONE) continue;
        if (p->attached >= 0) {
            const actor *a = &game.actors[p->attached];
            if (a->alive) {
                p->x = a->x + p->vx;
                p->y = a->y + p->vy;
                p->z = a->z + p->vz;
            } else {
                p->attached = -1;
            }
        }
        if (!p->life--) {
            if (p->kind == PROJ_SWARM && p->armed) {
                if (p->attached >= 0)
                    damage_actor(p->attached, p->owner, p->damage, 100, halo_weapon_rules[HALO_W_NEEDLER].camo_hit);
                sim_effect(p->x, p->y, p->z, HALO_NEEDLE_POP_FX);
                halo_world_sound(HALO_WAVE_NEEDLER_POP, p->x, p->y, p->z, HALO_WORLD_IMPACT);
            }
            if (p->kind == PROJ_MINE || p->kind == PROJ_FRAG) proj_explode(p);
            p->kind = PROJ_NONE;
            continue;
        }
        if (p->armed && p->kind != PROJ_FRAG) continue;
        if ((p->kind == PROJ_ROCKET || p->kind == PROJ_HOG_ROCKET) && !(p->life & 3))
            sim_effect(p->x, p->y, p->z, HALO_SMOKE_FX);
        if (p->kind == PROJ_SWARM || p->kind == PROJ_OVERCHARGE) steer_swarm(p);
        if (p->kind == PROJ_FRAG || p->kind == PROJ_MINE) p->vy -= GRAVITY;
        if (p->kind == PROJ_BOMB) p->vy -= HALO_FUEL_GRAVITY;
        if (p->kind == PROJ_BANSHEE_FUEL) p->vy -= FX_MUL(GRAVITY, HALO_BANSHEE_FUEL_GRAVITY_Q16);
        if (p->kind == PROJ_WARTHOG || p->kind == PROJ_WARTHOG_TRACE ||
            p->kind == PROJ_TANK_COAX || p->kind == PROJ_TANK_COAX_TRACE) p->vy -= GRAVITY;
        if (p->kind == PROJ_FLAME) {
            p->vy += 400;
            p->vx -= p->vx >> 4;
            p->vz -= p->vz >> 4;
        }
        from[0] = p->x; from[1] = p->y; from[2] = p->z;
        step[0] = p->vx; step[1] = p->vy; step[2] = p->vz;
        to[0] = from[0] + step[0]; to[1] = from[1] + step[1]; to[2] = from[2] + step[2];
        material_type = projectile_material_type(p->kind);
        if (material_type >= 0 || p->kind == PROJ_TURRET || p->kind == PROJ_OVERCHARGE) {
            material = world_weapon_ray(from, to, &wall_at);
            wall = material >= 0;
        } else {
            wall = world_ray(from, to, &wall_at);
        }
        limit = wall ? wall_at : FX_ONE;
        hit = p->kind == PROJ_FRAG ? -1 : projectile_actor(p, from, step, &limit);
        if (wall && hit < 0 && limit > 256) limit -= 256;  /* keep the blast just outside the wall */
        p->x += FX_MUL(step[0], limit);
        p->y += FX_MUL(step[1], limit);
        p->z += FX_MUL(step[2], limit);
        if (hit >= 0) {
            projectile_hit(p, hit);
        } else if (wall) {
            projectile_sound(p, material_type, material);
            switch (p->kind) {
            case PROJ_ROCKET:
            case PROJ_HOG_ROCKET:
            case PROJ_BOMB:
            case PROJ_BANSHEE_FUEL:
            case PROJ_TANK_SHELL:
                proj_explode(p);
                break;
            case PROJ_MINE:
                stick_grenade(p, -1);
                break;
            case PROJ_FRAG:
                halo_world_sound(HALO_WAVE_FRAG_BOUNCE, p->x, p->y, p->z, HALO_WORLD_IMPACT);
                p->vx = -(p->vx >> 1);
                p->vy = -(p->vy >> 1);
                p->vz = -(p->vz >> 1);
                p->y += 1 << 12;
                break;
            case PROJ_SWARM:
                attach_projectile(p, -1);
                p->life = TICK_HZ;
                sim_effect(p->x, p->y, p->z, material_effect(material_type, material, HALO_NEEDLE_IMPACT_FX));
                break;
            case PROJ_OVERCHARGE:
                if (material == HALO_MAT_WATER)
                    sim_effect(p->x, p->y, p->z, halo_charged_water_fx);
                else {
                    projectile_impact_fx(p);
                    sim_effect_owned(HALO_SCORCH_FX, p->x, p->y, p->z, -1,
                                     EFFECT_FLAG_PERSIST | EFFECT_FLAG_SMALL_DECAL);
                }
                p->kind = PROJ_NONE;
                break;
            case PROJ_WARTHOG:
            case PROJ_WARTHOG_TRACE:
            case PROJ_TANK_COAX:
            case PROJ_TANK_COAX_TRACE:
                sim_effect(p->x, p->y, p->z, material_effect(material_type, material, 0));
                if (material != HALO_MAT_WATER &&
                    (p->kind == PROJ_WARTHOG_TRACE || p->kind == PROJ_TANK_COAX_TRACE)) {
                    sim_effect_owned(HALO_SCORCH_FX, p->x, p->y, p->z, -1,
                                     EFFECT_FLAG_PERSIST | EFFECT_FLAG_SMALL_DECAL);
                }
                p->kind = PROJ_NONE;
                break;
            default:
                if (material_type >= 0 && material != HALO_MAT_UNKNOWN)
                    sim_effect(p->x, p->y, p->z, material_effect(material_type, material, 0));
                else
                    projectile_impact_fx(p);
                if (material != HALO_MAT_WATER && p->kind != PROJ_FLAME) {
                    sim_effect_owned(HALO_SCORCH_FX, p->x, p->y, p->z, -1,
                                     EFFECT_FLAG_PERSIST | EFFECT_FLAG_SMALL_DECAL);
                }
                p->kind = PROJ_NONE;
                break;
            }
        }
    }
}
#else
static void proj_tick(void)
{
    int i, k;

    for (i = 0; i < MAX_PROJ; i++) {
        projectile *p = &game.proj[i];
        fx from[3], to[3];
        int32_t t;

        if (p->kind == PROJ_NONE) {
            continue;
        }
        if (p->life == 0) {
            if (p->kind == PROJ_MINE && !p->armed) {
                p->kind = PROJ_NONE;
            } else {
                proj_explode(p);
            }
            continue;
        }
        p->life--;
        if (p->kind == PROJ_MINE && p->armed) {
            /* Stuck to a surface: wait for someone to come close. */
            if (p->armed > 1) {
                p->armed--;
                continue;
            }
            for (k = 0; k < MAX_ACTORS; k++) {
                const actor *a = &game.actors[k];

                if (a->alive && a->team != game.actors[p->owner].team &&
                    fx_dist3d(a->x - p->x, a->y + (1 << 16) - p->y, a->z - p->z) < MINE_TRIGGER) {
                    proj_explode(p);
                    break;
                }
            }
            continue;
        }
        if (p->kind == PROJ_SWARM) {
            steer_swarm(p);
        }
        if (p->kind == PROJ_BOMB || p->kind == PROJ_FRAG || p->kind == PROJ_MINE) {
            p->vy -= GRAVITY;
        }
        from[0] = p->x;
        from[1] = p->y;
        from[2] = p->z;
        to[0] = p->x + p->vx;
        to[1] = p->y + p->vy;
        to[2] = p->z + p->vz;
        if (world_ray(from, to, &t)) {
            p->x += FX_MUL(p->vx, t);
            p->y += FX_MUL(p->vy, t);
            p->z += FX_MUL(p->vz, t);
            if (p->kind == PROJ_FRAG) {
                /* Bounce: the slower it goes the sooner it settles. */
                p->vx = -(p->vx >> 1);
                p->vy = -(p->vy >> 1);
                p->vz = -(p->vz >> 1);
                p->y += 1 << 12;
            } else if (p->kind == PROJ_MINE) {
                p->vx = p->vy = p->vz = 0;
                p->armed = MINE_ARM + 1;
            } else {
                proj_explode(p);
            }
            continue;
        }
        p->x = to[0];
        p->y = to[1];
        p->z = to[2];
        if (p->kind == PROJ_FRAG || p->kind == PROJ_MINE) {
            continue;
        }
        for (k = 0; k < MAX_ACTORS; k++) {
            const actor *a = &game.actors[k];

            if (a->alive && k != p->owner &&
                fx_dist3d(a->x - p->x, a->y + (1 << 16) - p->y, a->z - p->z) < (1 << 16)) {
                proj_explode(p);
                break;
            }
        }
    }
}

#endif

#ifdef HALO_IMPORT
static int flag_home(const beacon *f)
{
    return f->carrier == NO_ACTOR && f->x == f->home_x && f->y == f->home_y && f->z == f->home_z;
}

static void return_flag(beacon *f)
{
    f->carrier = NO_ACTOR;
    f->x = f->home_x;
    f->y = f->home_y;
    f->z = f->home_z;
    f->idle = 0;
}

static void oddball_tick(void)
{
    beacon *ball = &game.beacons[CARRY_ODDBALL];
    int i, nearest = NO_ACTOR;
    fx reach = BEACON_REACH;

    if (game.tick == 2 * TICK_HZ) halo_announce(HALO_WAVE_ODDBALL_START);
    if (game.tick < ODDBALL_START) return;
    if (game.tick == ODDBALL_START) halo_announce(HALO_WAVE_PLAY_BALL);
    if (ball->carrier >= 0) {
        actor *carrier = &game.actors[ball->carrier];
        unsigned team = carrier->team;

        ball->x = carrier->x;
        ball->y = carrier->y;
        ball->z = carrier->z;
        if (carrier->score < INT16_MAX) ++carrier->score;
        if (++game.hill_ticks[team] >= TICK_HZ) {
            game.hill_ticks[team] = 0;
            ++game.team_score[team];
        }
        return;
    }
    if (game.oddball_vy) {
        fx next = ball->y + game.oddball_vy - GRAVITY;
        fx floor = world_ground(ball->x, ball->z, ball->y);

        game.oddball_vy -= GRAVITY;
        if (next <= floor) {
            next = floor;
            game.oddball_vy = 0;
        }
        ball->y = next;
    }
    if (++ball->idle >= ODDBALL_RETURN || ball->y < arena.death_floor) {
        return_flag(ball);
        game.oddball_vy = -1;
        game.oddball_drop_lock = 0;
        halo_queue_sound(HALO_WAVE_HILL_MOVE);
        return;
    }
    for (i = 0; i < MAX_ACTORS; ++i) {
        actor *a = &game.actors[i];
        fx distance;
        fx from[3], to[3], hit;

        if (!a->alive || a->team >= 2 || a->vehicle >= 0 ||
            (game.oddball_drop_lock && game.oddball_dropper == i)) continue;
        distance = fx_dist3d(a->x - ball->x, a->y - ball->y, a->z - ball->z);
        if (distance >= reach) continue;
        from[0] = a->x; from[1] = a->y + FX_ONE / 2; from[2] = a->z;
        to[0] = ball->x; to[1] = ball->y + FX_ONE / 2; to[2] = ball->z;
        if (world_ray(from, to, &hit)) continue;
        reach = distance;
        nearest = i;
    }
    if (game.oddball_drop_lock) --game.oddball_drop_lock;
    if (nearest != NO_ACTOR) {
        actor *a = &game.actors[nearest];

        ball->carrier = (int8_t)nearest;
        a->carrying = CARRY_ODDBALL;
        cancel_charge(a);
        a->reload = a->throw_ticks = a->zoom = a->swap = 0;
        if (nearest == link_player()) halo_queue_sound(HALO_WAVE_BALL_READY);
    }
}

static void beacon_tick(void)
{
    int team, i;

    for (team = 0; team < 2; ++team) {
        beacon *flag = &game.beacons[team];
        if (flag->carrier >= 0) {
            const actor *carrier = &game.actors[flag->carrier];
            flag->x = carrier->x;
            flag->y = carrier->y;
            flag->z = carrier->z;
            continue;
        }
        if (!flag_home(flag) && (++flag->idle >= BEACON_RETURN || flag->y < arena.death_floor)) {
            return_flag(flag);
            halo_announce(team ? HALO_WAVE_BLUE_TEAM_FLAG_RETURNED : HALO_WAVE_RED_TEAM_FLAG_RETURNED);
            continue;
        }
        for (i = 0; i < MAX_ACTORS; ++i) {
            actor *a = &game.actors[i];
            if (!a->alive || a->team >= 2 || a->vehicle >= 0 ||
                fx_dist3d(a->x - flag->x, a->y - flag->y, a->z - flag->z) > BEACON_REACH) continue;
            if (a->team == team) {
                if (!flag_home(flag)) {
                    return_flag(flag);
                    halo_announce(team ? HALO_WAVE_BLUE_TEAM_FLAG_RETURNED : HALO_WAVE_RED_TEAM_FLAG_RETURNED);
                    break;
                }
            } else if (a->carrying < 0) {
                flag->carrier = (int8_t)i;
                a->carrying = (int8_t)team;
                cancel_charge(a);
                a->reload = a->throw_ticks = a->zoom = a->swap = 0;
                halo_announce(a->team ? HALO_WAVE_BLUE_TEAM_HAS_THE_FLAG : HALO_WAVE_RED_TEAM_HAS_THE_FLAG);
                break;
            }
        }
    }
    for (i = 0; i < MAX_ACTORS; ++i) {
        actor *a = &game.actors[i];
        const beacon *own;
        if (!a->alive || a->carrying < 0) continue;
        own = &game.beacons[a->team];
        if ((game.setup.flag_at_home && !flag_home(own)) ||
            fx_dist3d(a->x - own->home_x, a->y - own->home_y, a->z - own->home_z) > BEACON_REACH)
            continue;
        return_flag(&game.beacons[a->carrying]);
        a->carrying = -1;
        ++a->score;
        halo_announce(a->team ? HALO_WAVE_BLUE_TEAM_SCORE : HALO_WAVE_RED_TEAM_SCORE);
        if (++game.team_score[a->team] >= game.setup.score_limit) break;
    }
}
#else
static void beacon_tick(void)
{
    int b, i;

    for (b = 0; b < 2; b++) {
        beacon *f = &game.beacons[b];
        int home = f->x == f->home_x && f->z == f->home_z;

        if (f->carrier != NO_ACTOR) {
            const actor *c = &game.actors[f->carrier];

            f->x = c->x;
            f->y = c->y;
            f->z = c->z;
            continue;
        }
        if (!home && ++f->idle >= BEACON_RETURN) {
            f->x = f->home_x;
            f->y = f->home_y;
            f->z = f->home_z;
        }
        for (i = 0; i < MAX_ACTORS; i++) {
            actor *a = &game.actors[i];

            if (!a->alive || a->vehicle >= 0 ||
                fx_dist3d(a->x - f->x, a->y - f->y, a->z - f->z) > BEACON_REACH) {
                continue;
            }
            if (a->team != b) {
                f->carrier = (int8_t)i;
                a->carrying = (int8_t)b;
                game.sfx_flags |= SFX_PICKUP;
                break;
            }
            if (!home) {
                f->x = f->home_x;   /* touching your own dropped beacon sends it home */
                f->y = f->home_y;
                f->z = f->home_z;
            } else if (a->carrying >= 0) {
                beacon *other = &game.beacons[a->carrying];

                other->carrier = NO_ACTOR;
                other->x = other->home_x;
                other->y = other->home_y;
                other->z = other->home_z;
                a->carrying = -1;
                a->score++;
                game.team_score[a->team]++;
                game.sfx_flags |= SFX_SELECT;
            }
        }
    }
}
#endif

#ifdef HALO_IMPORT
static void zone_tick(void)
{
    const zone_point *hill;
    const unsigned control_time = 10 * TICK_HZ;
    unsigned occupants = 0;
    unsigned owner;
    int i;

    if (!arena.head->zones) return;
    if (game.setup.moving_hill && arena.head->zones > 1 && ++game.zone_move >= 60 * TICK_HZ) {
        unsigned offset = 1 + game_rand() % (arena.head->zones - 1);

        game.zone_move = 0;
        game.zone_index = (uint8_t)((game.zone_index + offset) % arena.head->zones);
        game.zone_owner = 2;
        game.zone_timer = 0;
        for (i = game.setup.humans; i < MAX_ACTORS; ++i) game.actors[i].nav_goal = -1;
        halo_queue_sound(HALO_WAVE_HILL_MOVE);
    }
    hill = &arena.zones[game.zone_index];
    for (i = 0; i < MAX_ACTORS; ++i) {
        actor *a = &game.actors[i];

        if (a->alive && a->team < 2 && world_in_hill(hill, a)) {
            occupants |= 1u << a->team;
            if (a->score < INT16_MAX) ++a->score;
        }
    }
    owner = occupants == 0 ? 2 : occupants == 3 ? 3 : occupants >> 1;
    if (owner < 2 && owner == game.zone_owner) {
        if (game.zone_timer <= control_time && ++game.zone_timer == control_time)
            halo_announce(HALO_WAVE_HILL_CONTROLLED);
    } else {
        if (owner == 3 && game.zone_timer > control_time)
            halo_announce(HALO_WAVE_HILL_CONTESTED);
        game.zone_timer = 0;
    }
    game.zone_owner = (uint8_t)owner;
    for (i = 0; i < 2; ++i) {
        if ((occupants & (1u << i)) && ++game.hill_ticks[i] >= TICK_HZ) {
            game.hill_ticks[i] = 0;
            ++game.team_score[i];
        }
    }
}
#else
static void zone_tick(void)
{
    const zone_point *z;
    int in[2] = { 0, 0 };
    int i;

    if (arena.head->zones == 0) {
        return;
    }
    if (++game.zone_move >= ZONE_MOVE) {
        game.zone_move = 0;
        game.zone_index = (uint8_t)((game.zone_index + 1) % arena.head->zones);
    }
    z = &arena.zones[game.zone_index];
    for (i = 0; i < MAX_ACTORS; i++) {
        const actor *a = &game.actors[i];

        if (a->alive && a->team < 2 && fx_dist2d(a->x - z->x, a->z - z->z) < ZONE_RADIUS &&
            a->y - z->y < (3 << 16) && z->y - a->y < (3 << 16)) {
            in[a->team] = 1;
        }
    }
    game.zone_owner = (uint8_t)(in[0] && !in[1] ? 0 : in[1] && !in[0] ? 1 : 2);
    if (game.zone_owner < 2 && ++game.zone_timer >= ZONE_INTERVAL) {
        game.zone_timer = 0;
        game.team_score[game.zone_owner]++;
    }
}
#endif

#ifdef HALO_IMPORT
#define RACE_NONE 255u

static uint32_t race_mask(void)
{
    return UINT32_MAX >> (32u - arena.head->race_checkpoints);
}

static int race_accepts(int index, unsigned checkpoint)
{
    uint32_t visited = game.race_visited[index];
    uint32_t bit = UINT32_C(1) << checkpoint;

    if (game.actors[index].score >= game.setup.score_limit) return 0;
    if (game.setup.race_type == RACE_RALLY) return checkpoint == game.rally_target;
    if (visited == race_mask()) return checkpoint == game.race_start[index];
    if (visited & bit) return 0;
    if (game.setup.race_type == RACE_ANY_ORDER) return 1;
    return (visited & (bit - 1)) == bit - 1;
}

const nav_point *race_target(int index)
{
    const actor *a = &game.actors[index];
    const nav_point *target = 0;
    fx best = 0x7FFFFFFF;
    unsigned i;

    if (game.setup.rule != RULE_RACE || !arena.race_checkpoints) return 0;
    for (i = 0; i < arena.head->race_checkpoints; ++i) {
        const nav_point *p = &arena.race_checkpoints[i];
        fx d = fx_dist3d(a->x - p->x, a->y - p->y, a->z - p->z);

        if (d < best && race_accepts(index, i)) {
            target = p;
            best = d;
        }
    }
    return target;
}

static void race_tick(void)
{
    unsigned index;

    if (!arena.race_checkpoints) return;
    for (index = 0; index < MAX_ACTORS; ++index) {
        actor *a = &game.actors[index];
        const vehicle *v;
        unsigned current = RACE_NONE, i;
        fx threshold;
        fx x, y, z, radius;

        if (!a->alive) continue;
        v = a->vehicle >= 0 ? &game.vehicles[a->vehicle] : 0;
        x = v ? v->x : a->x;
        y = v ? v->y : a->y + ACTOR_HEIGHT / 2;
        z = v ? v->z : a->z;
        /* Original touch radii are 2.5 and 1.5 source units. Infantry get
         * the source 0.6-unit height allowance at ground flags. */
        radius = v ? 499384 : 299631;
        threshold = FX_MUL(radius, radius);
        for (i = 0; i < arena.head->race_checkpoints; ++i) {
            const nav_point *p = &arena.race_checkpoints[i];
            fx dx = x - p->x, dy = y - p->y, dz = z - p->z;

            if (dx < -radius || dx > radius || dz < -radius || dz > radius || dy < -radius || dy > radius) continue;
            if (!v && (dy < -119852 || dy > 119852)) continue;
            if (FX_MUL(dx, dx) + FX_MUL(dy, dy) + FX_MUL(dz, dz) <= threshold) {
                current = i;
                break;
            }
        }
        if (current == game.race_inside[index] && game.setup.race_type != RACE_RALLY) continue;
        game.race_inside[index] = (uint8_t)current;
        if (current == RACE_NONE || !race_accepts(index, current)) continue;
#ifdef HALO_WAVE_RACE_CHECKPOINT
        if ((int)index == link_player()) halo_queue_sound(HALO_WAVE_RACE_CHECKPOINT);
#endif
        if (game.setup.race_type == RACE_RALLY) {
            unsigned next = game_rand() % (arena.head->race_checkpoints - 1);

            game.rally_target = (uint8_t)(next + (next >= current));
        } else if (game.race_visited[index] != race_mask()) {
            if (game.race_start[index] == RACE_NONE) game.race_start[index] = (uint8_t)current;
            game.race_visited[index] |= UINT32_C(1) << current;
            continue;
        }
        game.race_visited[index] = game.setup.race_type == RACE_RALLY ? 0 : UINT32_C(1) << current;
        ++a->score;
        game.team_score[a->team] = a->score;
        for (i = 0; i < MAX_ACTORS; ++i) {
            const actor *mate = &game.actors[i];

            if (mate->team == a->team && mate->score < game.team_score[a->team])
                game.team_score[a->team] = mate->score;
        }
        if (game.team_score[a->team] >= game.setup.score_limit) break;
    }
}
#endif

void sim_start(const match_setup *setup)
{
    int i;
    uint32_t n;

    memset(&game, 0, sizeof(game));
#ifdef HALO_IMPORT
    halo_drawn_poses = 0;
    memset(halo_tracers, 0, sizeof(halo_tracers));
    halo_streak_kind = 0;
    halo_streak_ticks = 0;
#endif
    game.setup = *setup;
#ifdef HALO_IMPORT
    game.setup.free_for_all = setup->rule == RULE_SLAYER && setup->free_for_all;
    if (world_default_source_rules(setup->arena) == SOURCE_PC) game.setup.source_rules = SOURCE_PC;
    world_set_source_rules(setup->arena, game.setup.source_rules);
#endif
    game.rng = setup->seed | 1u;
    game.zone_owner = 2;
    for (i = 0; i < MAX_ACTORS; i++) {
        actor *a = &game.actors[i];

        a->team = setup->team_of[i];
#ifdef HALO_IMPORT
        if (game.setup.free_for_all) {
            if (a->team < 2) a->team = 0;
            a->slayer_speed_percent = 100;
        }
#endif
        a->vehicle = -1;
        a->carrying = -1;
    }
    n = arena.head->items;
#ifdef HALO_IMPORT
    if (n > MAX_MAP_PICKUPS) n = MAX_MAP_PICKUPS;
#else
    if (n > MAX_PICKUPS) {
        n = MAX_PICKUPS;
    }
#endif
    game.pickup_count = (uint8_t)n;
    for (i = 0; i < (int)n; i++) {
        game.pickups[i].x = arena.items[i].x;
        game.pickups[i].y = arena.items[i].y;
        game.pickups[i].z = arena.items[i].z;
        game.pickups[i].kind = (uint8_t)arena.items[i].kind;
#ifdef HALO_IMPORT
        if (game.pickups[i].kind < WEAPON_COUNT) {
            const weapon_def *w = &weapons[game.pickups[i].kind];

            game.pickups[i].clip = w->magazine;
            game.pickups[i].reserve = w->reserve;
        }
        game.pickups[i].active = (uint8_t)((arena.items[i].kind >>
            (setup->rule == RULE_BEACON ? 30 : setup->rule == RULE_ZONE ? 31 :
             setup->rule == RULE_ODDBALL ? 28 : setup->rule == RULE_RACE ? 27 : 29)) & 1u);
        if (game.pickups[i].active) game.pickups[i].kind = placed_pickup_kind(i);
#else
        game.pickups[i].active = 1;
#endif
    }
    for (i = 0; i < 2; i++) {
        beacon *f = &game.beacons[i];

        f->carrier = NO_ACTOR;
        if ((uint32_t)i < arena.head->beacons) {
            f->x = f->home_x = arena.beacon_points[i].x;
            f->y = f->home_y = arena.beacon_points[i].y;
            f->z = f->home_z = arena.beacon_points[i].z;
        }
    }
#ifdef HALO_IMPORT
    if (setup->rule == RULE_ODDBALL) {
        beacon *ball = &game.beacons[CARRY_ODDBALL];

        ball->home_x = arena.oddball_spawn->x;
        ball->home_y = arena.oddball_spawn->y;
        ball->home_z = arena.oddball_spawn->z;
        return_flag(ball);
        game.oddball_vy = -1;
    }
#endif
#ifdef HALO_IMPORT
    if (setup->rule == RULE_RACE && arena.race_checkpoints) {
        memset(game.race_start, setup->race_type == RACE_NORMAL ? 0 : RACE_NONE, sizeof(game.race_start));
        memset(game.race_inside, RACE_NONE, sizeof(game.race_inside));
        if (setup->race_type == RACE_RALLY) game.rally_target = (uint8_t)(game_rand() % arena.head->race_checkpoints);
    }
    if (game.setup.free_for_all) vehicle_setup();
#endif
    for (i = 0; i < MAX_ACTORS; i++) {
        if (game.actors[i].team < 2) {
            sim_spawn(i);
        }
    }
#ifdef HALO_IMPORT
    if (!game.setup.free_for_all)
#endif
        vehicle_setup();
}

#ifdef HALO_IMPORT
static int portal_near(const actor *a, const nav_point *p, fx radius)
{
    fx x = a->x - p->x, y = a->y - p->y, z = a->z - p->z;

    if (x > radius || x < -radius || z > radius || z < -radius ||
        y > radius || y < -radius) return 0;
    return FX_MUL(x, x) + FX_MUL(y, y) + FX_MUL(z, z) <= FX_MUL(radius, radius);
}

static void teleporter_tick(void)
{
    unsigned blocked = 0, count = arena.head->teleporters;
    int i, j;

    for (i = 0; i < MAX_ACTORS; ++i) {
        actor *a = &game.actors[i];
        unsigned p;

        a->teleport_blocked = 0;
        if (a->teleport_flash) --a->teleport_flash;
        if (!a->alive || a->vehicle >= 0) continue;
        if (a->teleport_lock && !portal_near(a, &arena.teleporters[a->teleport_lock - 1].from, PORTAL_RESET))
            a->teleport_lock = 0;
        for (p = 0; p < count; ++p) {
            const teleporter *gate = &arena.teleporters[p];

            if (!portal_near(a, &gate->from, PORTAL_TRIGGER)) continue;
            if (a->teleport_lock == p + 1) break;
            for (j = 0; j < game.vehicle_count; ++j) {
                const vehicle *v = &game.vehicles[j];
                fx dy = v->y - gate->to.y;

                if (!v->alive || dy >= ACTOR_HEIGHT || dy <= -ACTOR_HEIGHT) continue;
                if (fx_dist2d(v->x - gate->to.x, v->z - gate->to.z) >= vehicles[v->kind].radius + ACTOR_RADIUS)
                    continue;
                a->teleport_blocked = 1;
                break;
            }
            if (a->teleport_blocked) break;
            for (j = 0; j < MAX_ACTORS; ++j) {
                const actor *other = &game.actors[j];
                fx dy = other->y - gate->to.y;

                if (j == i || !other->alive || dy >= ACTOR_HEIGHT || dy <= -ACTOR_HEIGHT) continue;
                if (fx_dist2d(other->x - gate->to.x, other->z - gate->to.z) >= 2 * ACTOR_RADIUS) continue;
                if (other->vehicle < 0) blocked |= 1u << j;
                a->teleport_blocked = 1;
                break;
            }
            if (a->teleport_blocked) break;
            a->x = gate->to.x;
            a->y = gate->to.y;
            a->z = gate->to.z;
            a->yaw16 += (int32_t)gate->turn << 4;
            a->on_ground = 0;
            a->fall_from = (int16_t)(a->y >> 12);
            a->nav_at = -1;
            a->ladder = 0;
            a->teleport_lock = 0;
            for (p = 0; p < count; ++p) {
                if (portal_near(a, &arena.teleporters[p].from, PORTAL_RESET)) {
                    a->teleport_lock = (uint8_t)(p + 1);
                    break;
                }
            }
            a->teleport_flash = TICK_HZ;
            if (i == link_player()) halo_queue_sound(HALO_WAVE_MP_TELEPORTER_ACTIVATE);
            break;
        }
    }
    for (i = 0; i < MAX_ACTORS; ++i) {
        actor *a = &game.actors[i];

        if (!(blocked & (1u << i))) {
            if (a->telefrag) --a->telefrag;
        } else if (a->alive && ++a->telefrag >= TELEFRAG_TICKS) {
            a->telefrag = 0;
            kill_actor(i, NO_ACTOR);
        }
    }
}
#endif

void sim_tick(const actor_cmd *cmds)
{
    actor_cmd local[MAX_ACTORS];
#ifdef HALO_IMPORT
    uint16_t passenger_pressed[MAX_ACTORS] = {0};
#endif
    int i;

    game.tick++;
#ifdef HALO_IMPORT
    if (arena.head->teleporters) teleporter_tick();
#endif
    for (i = 0; i < MAX_ACTORS; i++) {
        local[i] = cmds[i];
        if (i >= game.setup.humans && game.actors[i].team < 2 && game.actors[i].alive) {
            bot_think(i, &local[i]);
        }
    }
    for (i = 0; i < MAX_ACTORS; i++) {
        actor *a = &game.actors[i];
        uint32_t pressed;

        if (a->team >= 2) {
            continue;
        }
        if (a->hurt_flash) a->hurt_flash--;
        if (a->fire_flash) a->fire_flash--;
#ifdef HALO_IMPORT
        if (a->charge_release) --a->charge_release;
        if (a->shotgun_chamber) --a->shotgun_chamber;
        if (a->shield_fx_ticks && --a->shield_fx_ticks == 0) a->shield_fx_kind = 0;
        if (a->visor_flash_ticks && --a->visor_flash_ticks == 0) a->visor_flash_kind = 0;
        if (a->sniper_bolt) --a->sniper_bolt;
        if (a->recoil_ticks) --a->recoil_ticks;
        if (a->shell_bump_ticks) --a->shell_bump_ticks;
        if (a->shield_low_cool) --a->shield_low_cool;
        if (a->shotgun_pump_pending && --a->shotgun_pump_pending == 0) {
            if (a->alive && !a->reload && a->vehicle < 0 &&
                a->weapon[a->slot] == HALO_W_SHOTGUN && i == link_player()) {
                halo_queue_sound(HALO_WAVE_PUMP_SHOTGUN);
            }
        }
#endif
        if (a->hit_marker) a->hit_marker--;
        if (!a->alive) {
            if (a->respawn && --a->respawn == 0) {
                sim_spawn(i);
            }
            continue;
        }
        if (a->spawn_guard) a->spawn_guard--;
#ifdef HALO_IMPORT
        if (a->vehicle_exit_protect) --a->vehicle_exit_protect;
#endif
#ifdef HALO_IMPORT
        tick_camo(a);
#endif
        pressed = local[i].buttons & ~a->last_buttons;
        a->last_buttons = local[i].buttons;
        if (pressed & CMD_LIGHT) {
            a->light ^= 1;
        }
        if (game.setup.sandbox && pressed & CMD_NEXTGUN) {
            int next = (a->weapon[a->slot] + 1) % WEAPON_COUNT;

            a->weapon[a->slot] = (int8_t)next;
            a->clip[a->slot] = weapons[next].magazine;
            a->reserve[a->slot] = weapons[next].reserve;
            a->reload = 0;
            a->zoom = 0;
#ifdef HALO_IMPORT
            cancel_charge(a);
            a->cool = a->heat[a->slot] = a->heat_lock[a->slot] = 0;
            a->charge_vent &= ~(1u << a->slot);
            a->charge_release = a->fire_spin = 0;
            a->shotgun_chamber = a->shotgun_pump_pending = a->sniper_bolt = a->shell_bump_ticks = 0;
            a->fire_fraction = 255;
#endif
        }
        if (a->vehicle >= 0) {
            if (pressed & CMD_RELOAD) {
                vehicle_leave(i);
            }
#ifdef HALO_IMPORT
            else if (pressed & CMD_SWAP) {
                vehicle_switch_seat(i);
            }
            if (vehicle_has_personal_weapon(a))
                passenger_pressed[i] = pressed & (CMD_FIRE | CMD_RELOAD_WEAPON);
            else
                regen_tick(a);
#endif
            continue;
        }
        if ((pressed & CMD_RELOAD) && !a->melee && vehicle_try_enter(i)) {
#ifdef HALO_IMPORT
            a->ladder = 0;
#endif
            continue;
        }
        move_actor(i, &local[i]);
        if (a->alive) {
            pressed = pickup_tick(i, pressed);
            weapon_tick(i, &local[i], pressed);
        }
#ifdef HALO_IMPORT
        if (a->burn_ticks && --a->burn_ticks % 3 == 0) {
            sim_damage(i, a->burn_owner, 2, 100);
        }
#endif
        regen_tick(a);
    }
    vehicle_tick(local);
#ifdef HALO_IMPORT
    for (i = 0; i < game.setup.humans; ++i) {
        actor *a = &game.actors[i];

        if (vehicle_has_personal_weapon(a) && a->alive) {
            const actor_cmd personal = {.buttons = local[i].buttons & CMD_FIRE};

            weapon_tick(i, &personal, passenger_pressed[i]);
            regen_tick(a);
        }
    }
#endif
    proj_tick();
    for (i = 0; i < game.pickup_count; i++) {
        pickup *p = &game.pickups[i];

#ifdef HALO_IMPORT
        if (i >= (int)arena.head->items) {
            if (p->active && --p->wait == 0) p->active = 0;
            continue;
        }
#endif
        if (!p->active && p->wait && --p->wait == 0) {
#ifdef HALO_IMPORT
            p->kind = placed_pickup_kind(i);
            if (p->kind < WEAPON_COUNT) {
                const weapon_def *w = &weapons[p->kind];

                p->clip = w->magazine;
                p->reserve = w->reserve;
            }
#endif
            p->active = 1;
        }
    }
    for (i = 0; i < MAX_EFFECTS; i++) {
        effect *e = &game.effects[i];

        int duration = e->kind ? 10 : 4;
#ifdef HALO_IMPORT
        duration = halo_effects[e->kind].count * halo_effects[e->kind].frame_ticks;
        if (duration > 250) duration = 250;
#endif
        if (e->age && ++e->age > duration) {
            e->age = 0;
        }
    }
#ifdef HALO_IMPORT
    for (i = 0; i < MAX_TRACERS; ++i) {
        if (halo_tracers[i].kind && ++halo_tracers[i].age > halo_tracers[i].max_age) {
            halo_tracers[i].kind = TRACER_NONE;
        }
    }
    if (halo_streak_ticks && --halo_streak_ticks == 0) {
        halo_streak_kind = 0;
    }
#endif
    if (game.setup.rule == RULE_BEACON) {
        beacon_tick();
#ifdef HALO_IMPORT
    } else if (game.setup.rule == RULE_ODDBALL) {
        oddball_tick();
    } else if (game.setup.rule == RULE_RACE) {
        race_tick();
#endif
    } else if (game.setup.rule == RULE_ZONE) {
        zone_tick();
#ifdef HALO_IMPORT
        i = game.team_score[1] > game.team_score[0];
        if (game.team_score[i] > game.team_score[i ^ 1] && game.team_score[i] >= game.setup.score_limit) {
            game.over = 1;
            game.winner = (uint8_t)i;
        }
        return;
#endif
    }
#ifdef HALO_IMPORT
    if (game.setup.free_for_all) {
        for (i = 0; i < MAX_ACTORS; ++i) {
            const actor *a = &game.actors[i];

            if (a->team < 2 && a->score >= game.setup.score_limit) {
                game.over = 1;
                game.winner = (uint8_t)i;
                break;
            }
        }
        return;
    }
#endif
    for (i = 0; i < 2; i++) {
        if (game.team_score[i] >= game.setup.score_limit) {
            game.over = 1;
            game.winner = (uint8_t)i;
        }
    }
}
