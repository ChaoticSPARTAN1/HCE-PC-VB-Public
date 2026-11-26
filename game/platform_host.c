/* PC test build: the same game code with a simulated machine, for automated
 * checks. --screenshot saves a frame and --self-test plays a scripted match.
 * Neither says anything about speed on a Virtual Boy; Lemur measures that. */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "game.h"

__asm__(".section .rdata\n.balign 4\n.global arena_pack\narena_pack:\n"
        ".incbin \"build/gen/arenas.bin\"\n.text\n");

void game_init(void);
void game_frame(void);
void game_begin_match(const match_setup *setup);
int  game_mode(void);

volatile game_status status_block;

static uint32_t buffers[4][VBE_W * VBE_FB_STRIDE];
static int back;
static uint32_t pad_now, ticks_now;
static uint8_t save_data[64];

void plat_init(void) {}
uint32_t plat_pad(void) { return pad_now; }
void plat_pad_buffer_enable(int enabled) { (void)enabled; }
void plat_pad_history_mode(int local) { (void)local; }
int plat_pad_history_lost(void) { return 0; }
uint32_t plat_pad_resync(void) { return pad_now; }
uint32_t plat_pad_trim(uint32_t now, uint32_t keep) { (void)now; (void)keep; return pad_now; }
uint32_t plat_pad_tick(uint32_t clock, uint32_t fallback) { (void)clock; return fallback; }
uint32_t plat_ticks(void) { return ticks_now & 0xFFFFu; }
uint32_t *plat_left(void) { return buffers[back * 2]; }
uint32_t *plat_right(void) { return buffers[back * 2 + 1]; }
void plat_copy_fb(uint32_t *dst, const uint32_t *src) { memcpy(dst, src, sizeof(buffers[0])); }
void plat_wait_clear(void) {}

void plat_flip(void)
{
    back ^= 1;
    memset(buffers[back * 2], 0, sizeof(buffers[0]));
    memset(buffers[back * 2 + 1], 0, sizeof(buffers[0]));
    ticks_now += 400;   /* one displayed frame is one 40 ms tick here */
}

void plat_vsu_write(uint32_t reg, uint32_t value) { (void)reg; (void)value; }
void plat_wave_write(uint32_t table, const uint8_t *samples) { (void)table; (void)samples; }
#ifdef HALO_IMPORT
void plat_audio_loop(const uint8_t *pcm, unsigned count, unsigned wave)
{
    (void)pcm; (void)count; (void)wave;
}
void plat_audio_stop_wave(unsigned wave) { (void)wave; }
int plat_audio_looping(unsigned wave) { (void)wave; return 0; }
#endif
void plat_link_reset(void) {}
int plat_link_exchange(uint8_t out, uint8_t *in, int host, unsigned wait_ticks)
{
    (void)out; (void)in; (void)host; (void)wait_ticks;
    return 0;
}
void plat_save_write(const uint8_t *data, uint32_t size) { memcpy(save_data, data, size); }
int plat_save_read(uint8_t *data, uint32_t size)
{
    memcpy(data, save_data, size);
    return 1;
}

static int pixel(const uint32_t *fb, int x, int y)
{
    return (int)((fb[x * VBE_FB_STRIDE + (y >> 4)] >> ((y & 15) * 2)) & 3u);
}

/* A plain PNG: stored deflate blocks, so no compression library is needed. */
static uint32_t crc_table[256];

static uint32_t crc(const uint8_t *p, size_t n, uint32_t c)
{
    size_t i;

    for (i = 0; i < n; i++) {
        c = crc_table[(c ^ p[i]) & 255] ^ (c >> 8);
    }
    return c;
}

static void chunk(FILE *f, const char *type, const uint8_t *data, uint32_t size)
{
    uint8_t head[8] = { (uint8_t)(size >> 24), (uint8_t)(size >> 16), (uint8_t)(size >> 8),
                        (uint8_t)size, (uint8_t)type[0], (uint8_t)type[1], (uint8_t)type[2],
                        (uint8_t)type[3] };
    uint32_t c = crc(head + 4, 4, 0xFFFFFFFFu);
    uint8_t tail[4];

    c = ~crc(data, size, c);
    tail[0] = (uint8_t)(c >> 24);
    tail[1] = (uint8_t)(c >> 16);
    tail[2] = (uint8_t)(c >> 8);
    tail[3] = (uint8_t)c;
    fwrite(head, 1, 8, f);
    fwrite(data, 1, size, f);
    fwrite(tail, 1, 4, f);
}

static int save_png(const char *path, const uint32_t *left, const uint32_t *right)
{
    static const uint8_t shades[4] = { 0, 85, 170, 255 };
    enum { W = VBE_W * 2, H = VBE_H, ROW = 1 + W * 3 };
    static uint8_t raw[ROW * H];
    static uint8_t z[ROW * H + (ROW * H / 65535 + 2) * 5 + 16];
    uint8_t ihdr[13] = { 0, 0, W >> 8, W & 255, 0, 0, H >> 8, H & 255, 8, 2, 0, 0, 0 };
    static const uint8_t sig[8] = { 137, 80, 78, 71, 13, 10, 26, 10 };
    uint32_t a = 1, b = 0, at = 0, i, done = 0;
    FILE *f = fopen(path, "wb");
    int x, y;

    if (!f) {
        return -1;
    }
    for (i = 0; i < 256; i++) {
        uint32_t c = i;
        int k;

        for (k = 0; k < 8; k++) {
            c = (c & 1) ? 0xEDB88320u ^ (c >> 1) : c >> 1;
        }
        crc_table[i] = c;
    }
    for (y = 0; y < H; y++) {
        uint8_t *row = raw + y * ROW;

        row[0] = 0;
        for (x = 0; x < W; x++) {
            int v = shades[x < VBE_W ? pixel(left, x, y) : pixel(right, x - VBE_W, y)];

            row[1 + x * 3] = (uint8_t)v;
            row[2 + x * 3] = 0;
            row[3 + x * 3] = 0;
        }
    }
    z[at++] = 0x78;
    z[at++] = 0x01;
    while (done < sizeof(raw)) {
        uint32_t n = sizeof(raw) - done > 65535 ? 65535 : (uint32_t)sizeof(raw) - done;

        z[at++] = done + n == sizeof(raw) ? 1 : 0;
        z[at++] = (uint8_t)n;
        z[at++] = (uint8_t)(n >> 8);
        z[at++] = (uint8_t)~n;
        z[at++] = (uint8_t)(~n >> 8);
        memcpy(z + at, raw + done, n);
        at += n;
        done += n;
    }
    for (i = 0; i < sizeof(raw); i++) {
        a = (a + raw[i]) % 65521;
        b = (b + a) % 65521;
    }
    z[at++] = (uint8_t)(b >> 8);
    z[at++] = (uint8_t)b;
    z[at++] = (uint8_t)(a >> 8);
    z[at++] = (uint8_t)a;
    fwrite(sig, 1, 8, f);
    chunk(f, "IHDR", ihdr, 13);
    chunk(f, "IDAT", z, at);
    chunk(f, "IEND", (const uint8_t *)"", 0);
    fclose(f);
    return 0;
}

static match_setup test_setup(int arena_index, int rule)
{
    match_setup s;

    memset(&s, 0, sizeof(s));
    s.arena = (uint8_t)arena_index;
    s.rule = (uint8_t)rule;
    s.bots = 3;
    s.difficulty = 1;
    s.score_limit = 50;
    s.start_weapons = 2;
    s.vehicles = 1;
    s.humans = 1;
    s.team_of[0] = 0;
    s.team_of[1] = 0;
    s.team_of[2] = 1;
    s.team_of[3] = 1;
    s.seed = 12345;
    return s;
}

static void frames(int count, uint32_t pad)
{
    int i;

    for (i = 0; i < count; i++) {
        pad_now = pad;
        game_frame();
    }
}

/* The frame just shown sits in the other buffer pair. */
static const uint32_t *shown_left(void) { return buffers[(back ^ 1) * 2]; }
static const uint32_t *shown_right(void) { return buffers[(back ^ 1) * 2 + 1]; }

static int screenshot(const char *path, int arena_index)
{
    match_setup s = test_setup(arena_index, RULE_SLAYER);

    game_init();
    game_begin_match(&s);
    frames(120, PAD_LU);
    return save_png(path, shown_left(), shown_right());
}

static int lit_pixels(int x0, int y0, int x1, int y1)
{
    int x, y, n = 0;

    for (x = x0; x < x1; x++) {
        for (y = y0; y < y1; y++) {
            n += pixel(shown_left(), x, y) != 0;
        }
    }
    return n;
}

static void step(FILE *f, int *first, const char *name, int passed, const char *detail)
{
    fprintf(f, "%s  {\"step\": \"%s\", \"passed\": %s, \"detail\": \"%s\"}",
            *first ? "" : ",\n", name, passed ? "true" : "false", detail);
    *first = 0;
    printf("%-8s %s  %s\n", name, passed ? "PASS" : "FAIL", detail);
}

/* A digest of everything the simulation decides, for comparing two runs. */
static uint32_t state_hash(void)
{
    uint32_t h = 2166136261u;
    int i;

    for (i = 0; i < MAX_ACTORS; i++) {
        const actor *a = &game.actors[i];
        uint32_t v[7] = { (uint32_t)a->x, (uint32_t)a->y, (uint32_t)a->z, (uint32_t)a->yaw16,
                          (uint32_t)a->shield, (uint32_t)a->health, (uint32_t)a->kills };
        int k;

        for (k = 0; k < 7; k++) {
            h = (h ^ v[k]) * 16777619u;
        }
    }
    return (h ^ game.rng ^ game.tick) * 16777619u;
}

static uint32_t scripted_run(void)
{
    match_setup s = test_setup(4, RULE_SLAYER);
    actor_cmd cmds[MAX_ACTORS];
    int t;

    world_load(s.arena);
    sim_start(&s);
    memset(cmds, 0, sizeof(cmds));
    for (t = 0; t < 1500; t++) {
        cmds[0].forward = (int8_t)((t >> 5) & 1);
        cmds[0].turn = (int8_t)(((t >> 6) & 1) ? 5 : -5);
        cmds[0].buttons = (uint16_t)((t & 8) ? CMD_FIRE : 0);
        sim_tick(cmds);
    }
    return state_hash();
}

static int extra_steps(FILE *f, int *first)
{
    actor_cmd cmds[MAX_ACTORS];
    char text[160];
    int failed = 0, ok, t, i;

    /* Lockstep rests on this: the same seed and inputs must give identical matches. */
    {
        uint32_t a = scripted_run(), b = scripted_run();

        sprintf(text, "two 60 s runs ended in state %08x and %08x", a, b);
        ok = a == b;
        step(f, first, "lockstep", ok, text);
        failed |= !ok;
    }

    /* Vehicle: board, drive, and step out. Arena 1 has skimmers. */
    {
        match_setup s = test_setup(1, RULE_SLAYER);
        actor *me;
        vehicle *v;
        fx x0, z0, moved;
        int boarded, left;

        s.bots = 0;
        s.team_of[1] = s.team_of[2] = s.team_of[3] = 2;
        world_load(s.arena);
        sim_start(&s);
        me = &game.actors[0];
        v = &game.vehicles[0];
        me->x = v->x + (1 << 16);
        me->y = v->y;
        me->z = v->z;
        memset(cmds, 0, sizeof(cmds));
        cmds[0].buttons = CMD_RELOAD;
        sim_tick(cmds);
        boarded = me->vehicle == 0;
        x0 = v->x;
        z0 = v->z;
        cmds[0].buttons = 0;
        cmds[0].forward = 1;
        for (t = 0; t < 50; t++) {
            sim_tick(cmds);
        }
        moved = fx_dist2d(v->x - x0, v->z - z0);
        cmds[0].forward = 0;
        sim_tick(cmds);
        cmds[0].buttons = CMD_RELOAD;
        sim_tick(cmds);
        left = me->vehicle < 0;
        sprintf(text, "boarded %d, drove %.1f m in 2 s, stepped out %d", boarded, moved / 65536.0, left);
        ok = boarded && moved > (5 << 16) && left;
        step(f, first, "vehicle", ok, text);
        failed |= !ok;
    }

    /* Melee must never land through a wall. */
    {
        match_setup s = test_setup(9, RULE_SLAYER);
        actor *me, *other;
        int through, open;

        s.team_of[1] = 1;
        s.team_of[2] = s.team_of[3] = 2;
        s.humans = 2;
        world_load(s.arena);
        sim_start(&s);
        me = &game.actors[0];
        other = &game.actors[1];
        memset(cmds, 0, sizeof(cmds));
        /* Either side of the wall at x = 16..17, away from its doorways. */
        me->x = (15 << 16) + (1 << 15);
        me->z = 15 << 16;
        me->y = 0;
        me->yaw16 = 256 << 4;
        other->x = (17 << 16) + (1 << 15);
        other->z = 15 << 16;
        other->y = 0;
        me->spawn_guard = other->spawn_guard = 0;
        cmds[0].buttons = CMD_MELEE;
        sim_tick(cmds);
        through = other->shield == SHIELD_MAX * 16;
        /* The same distance with nothing between them. */
        cmds[0].buttons = 0;
        for (t = 0; t < MELEE_TIME + 2; t++) {
            sim_tick(cmds);
        }
        me->x = 6 << 16;
        me->z = 3 << 16;
        other->x = (7 << 16) + (1 << 15);
        other->z = 3 << 16;
        cmds[0].buttons = CMD_MELEE;
        sim_tick(cmds);
        open = other->shield < SHIELD_MAX * 16;
        sprintf(text, "blocked by wall %d, lands in the open %d", through, open);
        ok = through && open;
        step(f, first, "melee", ok, text);
        failed |= !ok;
    }

    /* Zone: standing in it alone scores. */
    {
        match_setup s = test_setup(0, RULE_ZONE);
        actor *me;

        s.bots = 0;
        s.team_of[1] = s.team_of[2] = s.team_of[3] = 2;
        world_load(s.arena);
        sim_start(&s);
        me = &game.actors[0];
        me->x = arena.zones[0].x;
        me->y = arena.zones[0].y;
        me->z = arena.zones[0].z;
        memset(cmds, 0, sizeof(cmds));
        for (t = 0; t < 110; t++) {
            sim_tick(cmds);
        }
        sprintf(text, "held the zone 4.4 s, team score %d", game.team_score[0]);
        ok = game.team_score[0] >= 3 && game.team_score[0] <= 5;
        step(f, first, "zone", ok, text);
        failed |= !ok;
    }

    /* Beacon: take theirs, carry it home, score. */
    {
        match_setup s = test_setup(0, RULE_BEACON);
        actor *me;
        int took;

        s.bots = 0;
        s.team_of[1] = s.team_of[2] = s.team_of[3] = 2;
        world_load(s.arena);
        sim_start(&s);
        me = &game.actors[0];
        memset(cmds, 0, sizeof(cmds));
        me->x = game.beacons[1].x;
        me->y = game.beacons[1].y;
        me->z = game.beacons[1].z;
        sim_tick(cmds);
        took = me->carrying == 1;
        me->x = game.beacons[0].home_x;
        me->y = game.beacons[0].home_y;
        me->z = game.beacons[0].home_z;
        sim_tick(cmds);
        sprintf(text, "took beacon %d, team score %d, carrying %d", took, game.team_score[0],
                me->carrying);
        ok = took && game.team_score[0] == 1 && me->carrying < 0;
        step(f, first, "beacon", ok, text);
        failed |= !ok;
    }

    /* Quick wheel: the rules of the owner's radial design. */
    {
        match_setup s = test_setup(0, RULE_SLAYER);
        const actor *me = &game.actors[0];
        int tap, hold, point, at_once, once;
        int slot, gtype;

        s.bots = 0;
        s.team_of[1] = s.team_of[2] = s.team_of[3] = 2;
        game_begin_match(&s);
        frames(3, 0);
        slot = me->slot;
        frames(2, PAD_SELECT);
        frames(3, 0);
        tap = me->slot != slot;                  /* short tap swaps weapons */
        slot = me->slot;
        frames(12, PAD_SELECT);
        frames(3, 0);
        hold = me->slot == slot;                 /* long hold, no pointing: nothing */
        frames(2, PAD_SELECT | PAD_LL);
        frames(2, 0);
        point = me->melee > 0;                   /* point and release runs the wedge */
        frames(25, 0);
        gtype = me->gren_type;
        frames(2, PAD_SELECT | PAD_LU | PAD_LR);
        frames(2, PAD_SELECT | PAD_LU | PAD_LR | PAD_B);
        at_once = me->gren_type != gtype;        /* B runs it while Select is held */
        gtype = me->gren_type;
        frames(3, PAD_SELECT);
        frames(3, 0);
        once = me->gren_type == gtype;           /* and the release adds nothing */
        sprintf(text, "tap %d, long hold ignored %d, point %d, B at once %d, no repeat %d",
                tap, hold, point, at_once, once);
        ok = tap && hold && point && at_once && once;
        step(f, first, "wheel", ok, text);
        failed |= !ok;
    }

    /* Every weapon fires and uses what it should. */
    {
        match_setup s = test_setup(0, RULE_SLAYER);
        actor *me;
        int good = 0;

        s.bots = 0;
        s.team_of[1] = s.team_of[2] = s.team_of[3] = 2;
        s.sidearm_auto = 1;
        world_load(s.arena);
        sim_start(&s);
        me = &game.actors[0];
        memset(cmds, 0, sizeof(cmds));
        for (i = 0; i < WEAPON_COUNT; i++) {
            int before, after;

            me->weapon[0] = (int8_t)i;
            me->slot = 0;
            me->clip[0] = weapons[i].magazine;
            me->reserve[0] = weapons[i].reserve;
            me->cool = me->reload = me->charge = 0;
            me->heat = 0;
            me->heat_lock = 0;
            before = me->clip[0];
            cmds[0].buttons = CMD_FIRE;
            for (t = 0; t < 40; t++) {
                sim_tick(cmds);
            }
            cmds[0].buttons = 0;
            sim_tick(cmds);
            after = me->clip[0];
            if (after < before || me->reload) {
                good++;
            }
        }
        sprintf(text, "%d of %d weapons fired", good, WEAPON_COUNT);
        ok = good == WEAPON_COUNT;
        step(f, first, "weapons", ok, text);
        failed |= !ok;
    }
    return failed;
}

static int self_test(const char *path)
{
    match_setup s = test_setup(0, RULE_SLAYER);
    FILE *f = fopen(path, "w");
    char text[160];
    int first = 1, failed = 0, i;
    const actor *me = &game.actors[0];
    fx x0, z0, moved;
    int ammo0, fired0, shield_px, ammo_px, kills;

    if (!f) {
        return 1;
    }
    fprintf(f, "{\"version\": 1, \"steps\": [\n");
    game_init();
    game_begin_match(&s);

    /* move: walk forward for three seconds. */
    x0 = me->x;
    z0 = me->z;
    frames(75, PAD_LU);
    moved = fx_dist2d(me->x - x0, me->z - z0);
    sprintf(text, "walked %.1f m forward in 3 s", moved / 65536.0);
    step(f, &first, "move", moved > (3 << 16), text);
    failed |= moved <= (3 << 16);

    /* act: pull the trigger repeatedly. */
    ammo0 = me->clip[me->slot] + me->reserve[me->slot];
    for (i = 0; i < 8; i++) {
        frames(4, PAD_R);
        frames(4, 0);
    }
    fired0 = ammo0 - (me->clip[me->slot] + me->reserve[me->slot]);
    sprintf(text, "player fired %d of 8 trigger pulls", fired0);
    i = fired0 >= 6 && fired0 <= 8;
    step(f, &first, "act", i, text);
    failed |= !i;

    /* hud: the shield bar and ammunition are really in the framebuffer. */
    frames(1, 0);
    shield_px = lit_pixels(12, 8, 114, 15);
    ammo_px = lit_pixels(12, 196, 72, 204);
    sprintf(text, "shield bar %d lit pixels, ammunition %d lit pixels", shield_px, ammo_px);
    i = shield_px > 50 && ammo_px > 10;
    step(f, &first, "hud", i, text);
    failed |= !i;

    /* combat: leave the bots to it and confirm the match is really being played. */
    frames(25 * 90, 0);
    kills = 0;
    for (i = 0; i < MAX_ACTORS; i++) {
        kills += game.actors[i].deaths;
    }
    sprintf(text, "%d deaths in 90 s, score %d-%d", kills, game.team_score[0], game.team_score[1]);
    step(f, &first, "combat", kills > 0, text);
    failed |= kills == 0;

    /* All arenas load and draw something in both eyes. */
    {
        int count = world_arena_count(), good = 0;

        for (i = 0; i < count; i++) {
            match_setup each = test_setup(i, RULE_SLAYER);

            game_begin_match(&each);
            frames(10, PAD_LU);
            if (lit_pixels(0, 0, VBE_W, VBE_H) > 2000) {
                good++;
            }
        }
        sprintf(text, "%d of %d arenas load and draw", good, count);
        step(f, &first, "arenas", good == count, text);
        failed |= good != count;
    }
    failed |= extra_steps(f, &first);
    fprintf(f, "\n]}\n");
    fclose(f);
    return failed;
}

int main(int argc, char **argv)
{
    if (argc >= 3 && strcmp(argv[1], "--screenshot") == 0) {
        return screenshot(argv[2], argc >= 4 ? atoi(argv[3]) : 0) != 0;
    }
    if (argc >= 3 && strcmp(argv[1], "--self-test") == 0) {
        return self_test(argv[2]);
    }
    fprintf(stderr, "usage: %s --screenshot file.png [arena] | --self-test file.json\n", argv[0]);
    return 2;
}
