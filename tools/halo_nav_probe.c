/* Installer-only walk verifier. Compile the actual static simulation routines
 * into this translation unit; native cartridge code has no extra wrapper. */
#include <stdio.h>
#include <stdlib.h>
#include <stddef.h>
#include "sim.c"

const uint8_t arena_pack[1] = {0}, halo_ring_pack[1] = {0};

int link_player(void) { return 0; }
void halo_queue_sound(unsigned cue) { (void)cue; }
void halo_feedback_sound(unsigned cue) { (void)cue; }
void halo_announce(unsigned cue) { (void)cue; }
void halo_weapon_sound(int weapon, int action) { (void)weapon; (void)action; }
void halo_world_sound(unsigned cue, fx x, fx y, fx z, int kind) { (void)cue; (void)x; (void)y; (void)z; (void)kind; }
void halo_fire_sound(int owner, unsigned cue, fx x, fx y, fx z) { (void)owner; (void)cue; (void)x; (void)y; (void)z; }
void halo_weapon_fire(int owner, int weapon) { (void)owner; (void)weapon; }
void halo_projectile_sound(int type, int material, fx x, fx y, fx z) { (void)type; (void)material; (void)x; (void)y; (void)z; }
void halo_audio_loop_sound(unsigned cue) { (void)cue; }
void halo_audio_stop_sound(unsigned cue) { (void)cue; }
int plat_audio_busy(void) { return 0; }
int plat_audio_looping(unsigned wave) { (void)wave; return 0; }
void halo_flame_audio(int owner) { (void)owner; }
void halo_flame_stop(void) {}
const halo_fx_anim halo_effects[64] = {{0}};
const uint8_t halo_material_effects[HALO_IMPACT_TYPES][HALO_MAT_COUNT] = {{0}};
const uint8_t halo_charged_water_fx = 0;
const int halo_ball_melee_damage = 55;
const uint32_t halo_powerup_collections[8][2] = {{0}};
unsigned halo_drawn_poses;

static const teleporter *gates;
static unsigned gate_count;
static const nav_point *points;
static arena_head probe_head;

static unsigned first_gate(const actor *a, fx radius)
{
    for (unsigned i = 0; i < gate_count; ++i) {
        if (portal_near(a, &gates[i].from, radius)) return i + 1;
    }
    return 0;
}

static int at_destination(const actor *a, const nav_point *point)
{
    return a->x == point->x && a->y == point->y && a->z == point->z;
}

static unsigned validate_walk(unsigned from, unsigned to, unsigned arrival, unsigned approach)
{
    const nav_point *start = arrival ? &gates[arrival - 1].to : &points[from];
    const nav_point *finish = &points[to];
    actor *a = &game.actors[0];
    fx grounded_y;

    memset(&game, 0, sizeof(game));
    a->alive = 1;
    a->carrying = -1;
    a->vehicle = -1;
    a->shield = SHIELD_MAX * 16;
    a->health = HEALTH_MAX * 16;
    a->x = start->x;
    a->y = start->y;
    a->z = start->z;
    if (arrival) {
        const nav_point *entry = &gates[arrival - 1].from;
        a->x = entry->x;
        a->y = entry->y;
        a->z = entry->z;
        teleporter_tick();
        if (!at_destination(a, start) || !a->teleport_lock ||
            first_gate(a, PORTAL_TRIGGER) != a->teleport_lock) return 0;
    }
    grounded_y = world_ground(a->x, a->z, a->y);
    if (a->y - grounded_y > STEP_HEIGHT ||
        world_blocked(a->x, grounded_y, a->z, ACTOR_RADIUS, ACTOR_HEIGHT)) return 0;
    if (!arrival) {
        a->y = grounded_y;
        a->on_ground = 1;
    }
    a->fall_from = a->y >> 12;
    for (unsigned tick = 1; tick <= 180; ++tick) {
        const actor_cmd cmd = {.forward = 1};
        unsigned trigger;

        a->yaw16 = fx_atan2(finish->x - a->x, finish->z - a->z) * 16;
        /* The production sim checks pads before moving the actor. */
        trigger = first_gate(a, PORTAL_TRIGGER);
        teleporter_tick();
        if (a->teleport_flash == TICK_HZ) {
            if (trigger && trigger == approach && at_destination(a, &gates[trigger - 1].to))
                return tick;
            return 0;
        }
        move_actor(0, &cmd);
        if (!a->alive || a->ladder || a->health != HEALTH_MAX * 16 || a->shield != SHIELD_MAX * 16)
            return 0;
        if (!approach && a->on_ground &&
            fx_dist3d(a->x - finish->x, a->y - finish->y, a->z - finish->z) < FX_ONE * 3 / 4) {
            trigger = first_gate(a, PORTAL_TRIGGER);
            return !trigger || trigger == a->teleport_lock ? tick : 0;
        }
    }
    return 0;
}

static int collision_layout_valid(const uint8_t *blob, size_t size)
{
    uint32_t header[2], nodes;
    unsigned stride;
    size_t bytes;

    memcpy(header, blob, sizeof(header));
    nodes = header[0] & 0x7FFFFFFF;
    if (!nodes || !header[1] || (header[0] >> 31) != HALO_PACKED_COLLISION) return 0;
    stride = HALO_PACKED_COLLISION ? 6 : 12;
    if (nodes > (size - 8) / stride) return 0;
    bytes = (8 + nodes * stride + 3u) & ~3u;
    if (bytes > size || header[1] > (size - bytes) / 16) return 0;
    for (unsigned i = 0; i < nodes; ++i) {
        const uint8_t *row = blob + 8 + i * stride;

        if (HALO_PACKED_COLLISION) {
            uint16_t words[3];
            memcpy(words, row, sizeof(words));
            if (words[0] >= header[1] ||
                (words[1] >= nodes && words[1] < 0xFFFE) ||
                (words[2] >= nodes && words[2] < 0xFFFE)) return 0;
        } else {
            int32_t words[3];
            memcpy(words, row, sizeof(words));
            if ((uint32_t)words[0] >= header[1] || words[1] >= (int32_t)nodes ||
                words[2] >= (int32_t)nodes) return 0;
        }
    }
    return 1;
}

int main(int argc, char **argv)
{
    uint32_t info[5];
    size_t size;
    unsigned char *blob;
    FILE *file;
    unsigned from, to, arrival, approach;

    if (argc != 2 || !(file = fopen(argv[1], "rb"))) return 2;
    if (fread(info, sizeof(*info), 5, file) != 5 || info[0] != 0x424E5648 ||
        info[1] < 8 || info[1] > (2u << 20) || (info[1] & 3) ||
        !info[2] || info[2] > 4096 || info[3] > 30 || info[4] > 255) {
        fclose(file);
        return 2;
    }
    size = info[1] + sizeof(*points) * info[2] + sizeof(*gates) * info[3] + sizeof(ladder_point) * info[4];
    blob = malloc(size);
    if (!blob || fread(blob, 1, size, file) != size || fgetc(file) != EOF ||
        !collision_layout_valid(blob, info[1])) {
        free(blob);
        fclose(file);
        return 2;
    }
    fclose(file);
    gate_count = info[3];
    points = (const nav_point *)(blob + info[1]);
    gates = (const teleporter *)(points + info[2]);
    probe_head.teleporters = gate_count;
    arena.head = &probe_head;
    arena.solids = (const solid *)blob;
    arena.teleporters = gates;
    arena.ladders = (const ladder_point *)(gates + gate_count);
    probe_head.ladders = info[4];
    arena.death_floor = -600 * FX_ONE;

    for (;;) {
        int scanned = scanf("%u %u %u %u", &from, &to, &arrival, &approach);
        unsigned ticks;

        if (scanned == EOF) break;
        if (scanned != 4 || from >= info[2] || to >= info[2] || from == to ||
            arrival > gate_count || approach > gate_count) {
            free(blob);
            return 2;
        }
        ticks = validate_walk(from, to, arrival, approach);
        printf("%u %u %u %u %u\n", from, to, arrival, approach, ticks);
    }
    free(blob);
    return ferror(stdin) ? 2 : 0;
}
