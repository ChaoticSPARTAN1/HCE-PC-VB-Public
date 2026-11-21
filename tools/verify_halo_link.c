#include "game.h"
#include "vb.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static VB *machines[2];
static unsigned status[2], state[2], audio_pc[2], mode_addr[2], lobby_addr[2], profile_addr[2];
static unsigned arena_pack_addr[2];
static unsigned tick_at[2][64], hash_at[2][64], matches;
static uint8_t ram[2][65536];
static int stage_oddball, skull_staged[2];
static int stage_king, king_phase[2];
static int stage_race;
static unsigned race_phase[2], race_stamp[2], rally_flag[2];
static int stage_ffa, ffa_phase[2];
static int wire_fault;
static unsigned wire_write[2];
static int ffa_score_before[2], ffa_kills_before[2];
static unsigned ffa_striker_speed[2], ffa_victim_speed[2];
#define CHECK(x)                                                                                   \
    do {                                                                                           \
        if (!(x)) {                                                                                \
            fprintf(stderr, "failed line %d: %s\n", __LINE__, #x);                                 \
            diagnostics();                                                                         \
            exit(1);                                                                               \
        }                                                                                          \
    } while (0)
static unsigned word(int i, unsigned addr)
{
    return (unsigned)vbRead(machines[i], addr, VB_S32);
}
static unsigned byte(int i, unsigned addr)
{
    return (unsigned)vbRead(machines[i], addr, VB_S8) & 255;
}
static unsigned mode(int i)
{
    return byte(i, mode_addr[i]);
}
static unsigned page(int i)
{
    return word(i, status[i] + 37 * 4) & 255;
}
static unsigned menu_cursor(int i)
{
    return (word(i, status[i] + 37 * 4) >> 8) & 255;
}
static unsigned tick(int i)
{
    return word(i, state[i] + offsetof(game_state, tick));
}
static void diagnostics(void)
{
    for (int i = 0; i < 2; i++)
        fprintf(
            stderr,
            "P%d mode=%u page=%u lobby=%u tick=%u pc=%08x CCR=%02x CCSR=%02x CDTR=%02x CDRR=%02x\n",
            i, mode(i), page(i), byte(i, lobby_addr[i]), tick(i), vbGetProgramCounter(machines[i]),
            byte(i, 0x02000000), byte(i, 0x02000004), byte(i, 0x02000008), byte(i, 0x0200000c));
}
static int inject_rule_fault(VB *vb, uint32_t address, int type, int32_t *value, uint32_t *cycles, int *cancel)
{
    (void)type;
    (void)cycles;
    (void)cancel;
    unsigned i = vb == machines[1];

    if (address == 0x02000008 && i == 0 && !wire_write[i] && *value == 0x4c) wire_write[i] = 1;
    else if (address == 0x02000008 && wire_write[i]) {
        if (++wire_write[i] == 12 && wire_fault == 14) *value = RULE_BEACON;
        if (wire_write[i] == 18 && wire_fault == 15) *value |= 1;
    }
    return 0;
}
static void run(unsigned ms)
{
    uint32_t clocks = ms * 20000u;
    while (clocks)
        CHECK(vbEmulateEx(machines, 2, &clocks) == 0);
}
static void press(int i, unsigned pad)
{
    vbSetKeys(machines[i], pad);
    run(180);
    vbSetKeys(machines[i], 0);
    run(180);
}
static unsigned actor_byte(int unit, int i, size_t field)
{
    return byte(unit,
                state[unit] + offsetof(game_state, actors) + sizeof(actor) * i + (unsigned)field);
}
static unsigned actor_word(int unit, int i, size_t field)
{
    return word(unit,
                state[unit] + offsetof(game_state, actors) + sizeof(actor) * i + (unsigned)field);
}

static unsigned actor_address(int console, unsigned index)
{
    return state[console] + offsetof(game_state, actors) + sizeof(actor) * index;
}

static int actor_half(int console, unsigned index, size_t field)
{
    return (int16_t)vbRead(machines[console], actor_address(console,index) + (unsigned)field, VB_S16);
}

static void place_ffa(int console, unsigned actor_index, fx x, fx y, fx z)
{
    unsigned at = actor_address(console, actor_index);
    VB *vb = machines[console];

    vbWrite(vb, at + offsetof(actor,x), VB_S32, x);
    vbWrite(vb, at + offsetof(actor,y), VB_S32, y);
    vbWrite(vb, at + offsetof(actor,z), VB_S32, z);
    vbWrite(vb, at + offsetof(actor,vx), VB_S32, 0);
    vbWrite(vb, at + offsetof(actor,vy), VB_S32, 0);
    vbWrite(vb, at + offsetof(actor,vz), VB_S32, 0);
    vbWrite(vb, at + offsetof(actor,spawn_guard), VB_S16, 0);
}

static void stage_solo_slayer(int i)
{
    VB *vb = machines[i];
    unsigned victim = actor_address(i,0);
    unsigned striker = actor_address(i,2);
    const fx x = 4423201, y = -42769, z = -4069375;
    unsigned t = tick(i);

    if (!ffa_phase[i] && t >= 40) {
        vbWrite(vb, victim + offsetof(actor,y), VB_S32, (uint32_t)(-1000 * FX_ONE));
        ++ffa_phase[i];
    } else if (ffa_phase[i] == 1 && !actor_byte(i,0,offsetof(actor,alive))) {
        CHECK(actor_half(i,0,offsetof(actor,score)) == -1);
        CHECK(actor_half(i,0,offsetof(actor,suicides)) == 1);
        CHECK(actor_half(i,0,offsetof(actor,respawn)) == 10 * TICK_HZ);
        ++ffa_phase[i];
    } else if (ffa_phase[i] == 2 && actor_byte(i,0,offsetof(actor,alive))) {
        /* Stage only opponent positions and initial health. Bot input, melee,
         * damage, pause/cable, scores, and Results run through the ROM. */
        place_ffa(i,0,x,y,z);
        place_ffa(i,2,x,y,z + FX_ONE);
        vbWrite(vb, victim + offsetof(actor,shield), VB_S16, 0);
        vbWrite(vb, victim + offsetof(actor,health), VB_S16, 16);
        vbWrite(vb, striker + offsetof(actor,yaw16), VB_S32, 8192);
        vbWrite(vb, striker + offsetof(actor,last_buttons), VB_S16, 0);
        vbWrite(vb, striker + offsetof(actor,melee), VB_S16, 0);
        vbWrite(vb, striker + offsetof(actor,target), VB_S8, 0);
        vbWrite(vb, striker + offsetof(actor,react), VB_S8, 0);
        ffa_score_before[i] = actor_half(i,2,offsetof(actor,score));
        ffa_kills_before[i] = actor_half(i,2,offsetof(actor,kills));
        ffa_striker_speed[i] = actor_byte(i,2,offsetof(actor,slayer_speed_percent));
        ffa_victim_speed[i] = actor_byte(i,0,offsetof(actor,slayer_speed_percent));
        ++ffa_phase[i];
    } else if (ffa_phase[i] == 3 && !actor_byte(i,0,offsetof(actor,alive))) {
        CHECK(actor_half(i,0,offsetof(actor,score)) == -1);
        CHECK(actor_half(i,2,offsetof(actor,score)) == ffa_score_before[i] + 1);
        CHECK(actor_half(i,2,offsetof(actor,kills)) == ffa_kills_before[i] + 1);
        CHECK(actor_half(i,0,offsetof(actor,respawn)) == RESPAWN_DELAY);
        CHECK(actor_byte(i,0,offsetof(actor,slayer_speed_percent)) > ffa_victim_speed[i]);
        CHECK(actor_byte(i,2,offsetof(actor,slayer_speed_percent)) < ffa_striker_speed[i]);
        CHECK(actor_byte(i,0,offsetof(actor,team)) == 0 && actor_byte(i,2,offsetof(actor,team)) == 0);
        vbWrite(vb, striker + offsetof(actor,score), VB_S16, 4);
        ++ffa_phase[i];
    } else if (ffa_phase[i] == 4 && actor_byte(i,0,offsetof(actor,alive))) {
        place_ffa(i,0,x,y,z);
        place_ffa(i,2,x,y,z + FX_ONE);
        vbWrite(vb, victim + offsetof(actor,shield), VB_S16, 0);
        vbWrite(vb, victim + offsetof(actor,health), VB_S16, 16);
        vbWrite(vb, striker + offsetof(actor,yaw16), VB_S32, 8192);
        vbWrite(vb, striker + offsetof(actor,last_buttons), VB_S16, 0);
        vbWrite(vb, striker + offsetof(actor,melee), VB_S16, 0);
        vbWrite(vb, striker + offsetof(actor,target), VB_S8, 0);
        vbWrite(vb, striker + offsetof(actor,react), VB_S8, 0);
        ffa_kills_before[i] = actor_half(i,2,offsetof(actor,kills));
        ++ffa_phase[i];
    }
}

static void place_actor(int unit, int player, unsigned position, int32_t shift_x)
{
    VB *vb = machines[unit];
    unsigned dest = state[unit] + offsetof(game_state, actors) + sizeof(actor) * player;

    vbWrite(vb, dest + offsetof(actor, x), VB_S32, word(unit, position) + shift_x);
    vbWrite(vb, dest + offsetof(actor, y), VB_S32, word(unit, position + 4));
    vbWrite(vb, dest + offsetof(actor, z), VB_S32, word(unit, position + 8));
    vbWrite(vb, dest + offsetof(actor, vx), VB_S32, 0);
    vbWrite(vb, dest + offsetof(actor, vy), VB_S32, 0);
    vbWrite(vb, dest + offsetof(actor, vz), VB_S32, 0);
    vbWrite(vb, dest + offsetof(actor, spawn_guard), VB_S16, 3 * TICK_HZ);
}

static void stage_hill(int i)
{
    unsigned pack = arena_pack_addr[i];
    unsigned arena = byte(i, state[i] + offsetof(match_setup, arena));
    unsigned head = pack + word(i, pack + 8 + arena * 4);
    unsigned zones = word(i, head + offsetof(arena_head, zones));
    unsigned hill = head + word(i, head + offsetof(arena_head, off_zones));
    unsigned owner = byte(i, state[i] + offsetof(game_state, zone_owner));
    unsigned index = byte(i, state[i] + offsetof(game_state, zone_index));
    unsigned score = state[i] + offsetof(game_state, team_score);

    CHECK(zones > 1);
    if (!king_phase[i] && tick(i) >= 5) {
        CHECK(index == 0);
        place_actor(i, 1, hill, 0);
        king_phase[i] = 1;
    } else if (king_phase[i] == 1 && owner == 1 && byte(i, score + 2) >= 1) {
        CHECK(byte(i, score) == 0 && index == 0);
        place_actor(i, 0, hill, FX_ONE / 4);
        king_phase[i] = 2;
    } else if (king_phase[i] == 2 && owner == 3 && byte(i, score) >= 1 && byte(i, score + 2) >= 2) {
        CHECK(index == 0);
        king_phase[i] = 3;
        if (stage_king == 2)
            vbWrite(machines[i], state[i] + offsetof(game_state, zone_move), VB_S16, 60 * TICK_HZ - 1);
    } else if (king_phase[i] == 3 && stage_king == 2 && index != 0) {
        CHECK(index < zones && vbRead(machines[i], state[i] + offsetof(game_state, zone_move), VB_S16) == 0);
        king_phase[i] = 4;
    }
}

static void stage_race_course(int i)
{
    unsigned pack = arena_pack_addr[i];
    unsigned arena = byte(i, state[i] + offsetof(match_setup, arena));
    unsigned head = pack + word(i, pack + 8 + arena * 4);
    unsigned count = word(i, head + offsetof(arena_head, race_checkpoints));
    unsigned points = head + word(i, head + offsetof(arena_head, off_race_checkpoints));
    unsigned visited = state[i] + offsetof(game_state, race_visited);
    unsigned score = state[i] + offsetof(game_state, team_score);
    unsigned t = tick(i), phase = race_phase[i];

    CHECK(count > 3 && count <= 32);
    /* Let Rally compare a baseline before staging its two winning visits. */
    if (t < (stage_race == 2 ? 12u : 5u) || t == race_stamp[i]) return;
    race_stamp[i] = t;
    if (stage_race == 2) {
        unsigned target = byte(i, state[i] + offsetof(game_state, rally_target));

        CHECK(target < count);
        if (phase == 0) {
            CHECK(byte(i, score) == 0);
            place_actor(i, 0, points + target * sizeof(nav_point), 0);
            rally_flag[i] = target;
        } else if (phase == 1) {
            CHECK(target != rally_flag[i]);
            CHECK(actor_byte(i, 0, offsetof(actor, score)) == 1 && byte(i, score) == 0);
            place_actor(i, 2, points + target * sizeof(nav_point), 0);
        } else {
            return;
        }
    } else if (stage_race == 3) {
        unsigned actor_index = phase <= count ? 0 : 2;
        unsigned step = phase <= count ? phase : phase - count - 1;
        unsigned checkpoint = step == count ? count - 1 : count - 1 - step;
        unsigned start = state[i] + offsetof(game_state, race_start) + actor_index;
        unsigned inside = state[i] + offsetof(game_state, race_inside) + actor_index;
        unsigned marks = visited + actor_index * sizeof(uint32_t);

        if (phase > 2 * count + 1) return;
        if (actor_index == 2) CHECK(actor_byte(i, 0, offsetof(actor, score)) == 1 && byte(i, score) == 0);
        if (!step) {
            /* Isolate the out-of-order lap from incidental hits during spawn
             * or while the actor waits for the first test lap to finish. */
            vbWrite(machines[i], marks, VB_S32, 0);
            vbWrite(machines[i], start, VB_S8, 255);
            vbWrite(machines[i], inside, VB_S8, 255);
        } else {
            uint32_t expected = (UINT32_MAX >> (32u - step)) << (count - step);

            CHECK(word(i, marks) == expected);
            CHECK(byte(i, start) == count - 1);
        }
        place_actor(i, actor_index, points + checkpoint * sizeof(nav_point), 0);
    } else if (phase == 0) {
        /* A later authored point cannot advance Normal Race. */
        place_actor(i, 0, points + sizeof(nav_point), 0);
    } else if (phase <= count + 1) {
        unsigned checkpoint = phase <= count ? phase - 1 : 0;
        unsigned expected = phase > 1 ? UINT32_MAX >> (33u - phase) : 0;

        CHECK(word(i, visited) == expected);
        place_actor(i, 0, points + checkpoint * sizeof(nav_point), 0);
    } else if (phase <= 2 * count + 2) {
        unsigned checkpoint = phase <= 2 * count + 1 ? phase - count - 2 : 0;

        CHECK(actor_byte(i, 0, offsetof(actor, score)) == 1 && byte(i, score) == 0);
        place_actor(i, 2, points + checkpoint * sizeof(nav_point), 0);
    } else {
        return;
    }
    ++race_phase[i];
}

static int compare_ticks(VB *vb, uint32_t addr, const uint16_t *code, int len)
{
    int i = vb == machines[1];
    if (addr != audio_pc[i] || mode(i) != 1 ||
        byte(i, state[i] + offsetof(match_setup, humans)) != 2)
        return 0;
    if (stage_oddball && !skull_staged[i] && tick(i) >= 5) {
        unsigned ball = state[i] + offsetof(game_state, beacons) + CARRY_ODDBALL * sizeof(beacon);

        place_actor(i, 1, ball, 0);
        vbWrite(vb, state[i] + offsetof(game_state, tick), VB_S32, ODDBALL_START - 2);
        skull_staged[i] = 1;
    }
    if (stage_king) stage_hill(i);
    if (stage_race) stage_race_course(i);
    if (stage_ffa) stage_solo_slayer(i);
    unsigned t = tick(i), slot = t & 63, hash = 2166136261u;
    if (!t || tick_at[i][slot] == t)
        return 0;
    for (unsigned pos = 0; pos < offsetof(game_state, sfx_flags); pos += 4) {
        hash ^= word(i, state[i] + pos);
        hash *= 16777619u;
    }
    if (stage_race) {
        for (unsigned pos = offsetof(game_state, race_visited); pos < sizeof(game_state); pos += 4) {
            hash ^= word(i, state[i] + pos);
            hash *= 16777619u;
        }
    }
    tick_at[i][slot] = t;
    hash_at[i][slot] = hash;
    if (tick_at[i ^ 1][slot] == t) {
        CHECK(hash == hash_at[i ^ 1][slot]);
        matches++;
    }
    return 0;
}
static void wait_mode(unsigned target, unsigned ms)
{
    for (unsigned waited = 0; waited < ms; waited += 40) {
        if (mode(0) == target && mode(1) == target)
            return;
        run(40);
    }
    CHECK(mode(0) == target && mode(1) == target);
}
static void linked_key(int unit, unsigned pad, unsigned target)
{
    vbSetKeys(machines[unit], pad);
    wait_mode(target, 6000);
    vbSetKeys(machines[unit], 0);
    run(650);
}
int main(int argc, char **argv)
{
    /* Keep existing staged harness invocations usable. */
    int stride = argc == 20 ? 9 : 8;
    if (argc != 18 && argc != 20)
        return 2;
    int team_mode = atoi(argv[1]);
    int mismatch = team_mode == 2;
    int ctf = team_mode == 3;
    int oddball = team_mode == 4;
    int king = team_mode == 5 || team_mode == 6;
    int race = team_mode == 7 || team_mode == 8 || team_mode == 9;
    int pc_rules = team_mode == 10 || team_mode == 11 || team_mode == 12;
    int pc_default = team_mode == 11;
    int pc_choices = team_mode == 10 || team_mode == 11;
    wire_fault = team_mode >= 14 ? team_mode : 0;
    stage_ffa = team_mode >= 13;
    stage_race = race ? team_mode - 6 : 0;
    stage_king = king ? team_mode - 4 : 0;
    stage_oddball = oddball;
    team_mode = team_mode == 1;
    for (int i = 0; i < 2; i++) {
        char **args = argv + 2 + i * stride;
        FILE *f = fopen(args[0], "rb");
        if (!f) return 2;
        long size = fseek(f, 0, SEEK_END) ? -1 : ftell(f);
        if ((size != 4L * 1024 * 1024 && size != 16L * 1024 * 1024) || fseek(f, 0, SEEK_SET)) {
            fclose(f);
            return 2;
        }
        uint8_t *rom = malloc((size_t)size);
        if (!rom || fread(rom, 1, (size_t)size, f) != (size_t)size) {
            fclose(f);
            free(rom);
            return 2;
        }
        fclose(f);
        status[i] = strtoul(args[1], 0, 16);
        state[i] = strtoul(args[2], 0, 16);
        audio_pc[i] = strtoul(args[3], 0, 16);
        mode_addr[i] = strtoul(args[4], 0, 16);
        lobby_addr[i] = strtoul(args[5], 0, 16);
        profile_addr[i] = strtoul(args[6], 0, 16);
        arena_pack_addr[i] = strtoul(args[7], 0, 16);
        machines[i] = vbInit(calloc(1, vbSizeOf()));
        if (!machines[i])
            return 2;
        if (vbSetCartROM(machines[i], rom, (uint32_t)size)) return 2;
        vbSetCartRAM(machines[i], ram[i], sizeof(ram[i]));
        vbReset(machines[i]);
    }
    vbSetPeer(machines[0], machines[1]);
    run(1200);
    for (int i = 0; i < 2; i++) {
        press(i, VB_STA);
        press(i, VB_LD);
        press(i, VB_A);
        CHECK(page(i) == 6 || page(i) == 7);
    }
    int host_hub = page(0) == 7;
    int guest_hub = page(1) == 7;
    if (host_hub) {
        press(0, VB_LD);
        press(0, VB_A);
        if (page(0) == 9) {
            press(0, VB_B);
            CHECK(page(0) == 7);
            press(0, VB_A);
            CHECK(page(0) == 9);
            press(0, VB_LD);
            press(0, VB_A);
        }
        CHECK(page(0) == 6);
    }
    /* Legacy case 10–12 invocations explicitly target Blood Gulch. */
    unsigned first_map = stride == 9 ? strtoul(argv[10], 0, 10) : pc_rules ? 9 : 0;
    for (int i = 0; i < 19 && ((word(0, status[0] + 37 * 4) >> 16) & 255) != first_map; ++i)
        press(0, VB_LR);
    CHECK(((word(0, status[0] + 37 * 4) >> 16) & 255) == first_map);
    press(0, VB_STA);
    int rule_page = page(0) == 8;
    if (rule_page) {
        if (ctf) press(0, VB_LR);
        if (oddball) {
            press(0, VB_LL);
            if (menu_cursor(0) == 5) press(0, VB_LL);
            if (menu_cursor(0) == 4) press(0, VB_LL);
        }
        if (race || stage_ffa) {
            press(0, VB_LL);
            if (race && menu_cursor(0) == 5) press(0, VB_LL);
            if (stage_ffa) CHECK(menu_cursor(0) == 5);
        }
        if (king) {
            press(0, VB_LR);
            press(0, VB_LR);
        }
        press(0, VB_A);
    }
    CHECK(page(0) == 2);
    if (stage_ffa) {
        for (int i=0; menu_cursor(0) != 4 && i<12; ++i) press(0,VB_LD);
        CHECK(menu_cursor(0) == 4);
        press(0,VB_LL);
        press(0,VB_LL);
    }
    if (pc_rules) {
        for (int i = 0; i < 6; ++i) press(0, VB_LD);
        CHECK(menu_cursor(0) == 6);
        press(0, VB_LR); /* Select original vehicle placements. */
        if (pc_choices && !pc_default) press(0, VB_LR); /* Include every source-allowed position. */
        press(0, VB_LD);
        press(0, VB_LD);
        CHECK(menu_cursor(0) == 8);
        press(0, VB_LR); /* Select PC source rules. */
        if (pc_choices) {
            press(0, VB_LD);
            CHECK(menu_cursor(0) == 9);
            press(0, VB_LL); /* 60 to 30 seconds. */
        }
    }
    if (ctf) {
        if (!rule_page) {
            press(0, VB_LD);
            press(0, VB_LR);
        }
        for (int i = 0; i < (rule_page ? 6 : 5); ++i) press(0, VB_LD);
        press(0, VB_LR);
    }
    if (stage_king == 2) {
        for (int i = 0; i < 6; ++i) press(0, VB_LD);
        press(0, VB_LR);
    }
    if (race) {
        if (stage_race > 1) {
            for (int i = 0; menu_cursor(0) != 6 && i < 12; ++i) press(0, VB_LD);
            CHECK(menu_cursor(0) == 6);
            press(0, stage_race == 2 ? VB_LL : VB_LR);
        }
        for (int i = 0; menu_cursor(0) != 4 && i < 12; ++i) press(0, VB_LD);
        CHECK(menu_cursor(0) == 4);
        press(0, VB_LL);
        if (stage_race == 2) press(0, VB_LL);
    }
    if (host_hub && team_mode) {
        press(0, VB_LU); /* From Arena, wrap to the visible Link Lobby row. */
        press(0, VB_A);
    } else {
        press(0, host_hub ? VB_STA : VB_SEL);
    }
    if (guest_hub) {
        press(1, VB_LD);
        press(1, VB_A);
        unsigned join_parent = page(1) == 9 ? 9 : 7;
        if (join_parent == 7) {
            /* Legacy host setup opens the map directly. */
            CHECK(page(1) == 6);
            press(1, VB_B);
            press(1, VB_LD);
        }
        press(1, VB_A);
        CHECK(page(1) == 5);
        press(1, VB_B);
        CHECK(page(1) == join_parent);
        press(1, VB_A);
    } else {
        press(1, VB_SEL);
    }
    CHECK(page(0) == 5 && page(1) == 5);
    if (team_mode == 1)
        press(0, VB_LR);
    int first = team_mode == 1;
    if (host_hub && guest_hub) {
        press(first, VB_A);
        CHECK(byte(first, lobby_addr[first]) == 1);
        press(first, VB_B);
        CHECK(page(first) == 5 && byte(first, lobby_addr[first]) == 0);
    }
    press(first, VB_A); /* Host-first and guest-first are separate cases. */
    run(600);
    CHECK(mode(0) == 0 && mode(1) == 0 && byte(first, lobby_addr[first]) == 1);
    if (wire_fault) vbSetWriteCallback(machines[0], inject_rule_fault);
    press(first ^ 1, VB_A);
    if (mismatch || wire_fault) {
        run(1000);
        CHECK(mode(0) == 0 && mode(1) == 0);
        CHECK(byte(0, lobby_addr[0]) == 255 && byte(1, lobby_addr[1]) == 255);
        if (wire_fault) {
            CHECK(wire_write[0] >= 18);
            printf("invalid FFA rules (%d) rejected by both consoles\n",wire_fault);
        }
        else puts("different ROM packs rejected by both consoles");
        return 0;
    }
    wait_mode(1, 5000);
    for (int i = 0; i < 2; i++)
        vbSetExecuteCallback(machines[i], compare_ticks);
    run(1300);
    for (int i = 0; i < 2; i++) {
        CHECK(word(i, status[i] + 43 * 4) == (0x100u | i));
        CHECK(word(i, status[i] + 25 * 4) == (stage_ffa ? 4u : 0x202u));
        CHECK(byte(i, state[i] + offsetof(match_setup, humans)) == 2);
        CHECK(byte(i, state[i] + offsetof(match_setup, rule)) ==
              (ctf ? RULE_BEACON : oddball ? RULE_ODDBALL : king ? RULE_ZONE : race ? RULE_RACE : RULE_SLAYER));
        CHECK(byte(i, state[i] + offsetof(match_setup, flag_at_home)) == (unsigned)ctf);
        if (king) CHECK(byte(i, state[i] + offsetof(match_setup, moving_hill)) == (unsigned)(stage_king == 2));
        CHECK(byte(i, state[i] + offsetof(match_setup, free_for_all)) == (unsigned)stage_ffa);
        if (stage_ffa) {
            CHECK(byte(i,state[i]+offsetof(match_setup,score_limit)) == 5);
            for (unsigned j=0; j<MAX_ACTORS; ++j) {
                CHECK(actor_byte(i,j,offsetof(actor,team)) == 0);
                CHECK(actor_byte(i,j,offsetof(actor,alive)));
            }
        } else {
            CHECK(actor_byte(i, 0, offsetof(actor, team)) == 0);
            CHECK(actor_byte(i, 1, offsetof(actor, team)) == (team_mode ? 0 : 1));
            CHECK(actor_byte(i, 2, offsetof(actor, team)) == (team_mode ? 1 : 0));
            CHECK(actor_byte(i, 3, offsetof(actor, team)) == 1);
        }
    }
    if (stage_ffa) {
        wait_mode(3,45000);
        for (int i=0;i<2;++i) {
            CHECK(ffa_phase[i] == 5);
            CHECK(actor_half(i,0,offsetof(actor,score)) == -1);
            CHECK(actor_half(i,2,offsetof(actor,score)) == 5);
            CHECK(actor_half(i,2,offsetof(actor,kills)) == ffa_kills_before[i] + 1);
            CHECK(byte(i,state[i]+offsetof(game_state,winner)) == 2);
            CHECK(!word(i,state[i]+offsetof(game_state,team_score)));
        }
        CHECK(matches >= 12);
        printf("Paired ROM Slayer: four independent actors, signed suicide, bot melee and actor winner matched across %u ticks.\n",matches);
        press(1, VB_B);
        wait_mode(0,9000);
        return 0;
    }
    if (pc_rules) {
        for (int i = 0; i < 100 && matches < 8; ++i) run(60);
        for (int i = 0; i < 2; ++i) {
            unsigned count = byte(i, state[i] + offsetof(game_state, vehicle_count));
            unsigned kinds = 0;

            CHECK(byte(i, state[i] + offsetof(match_setup, source_rules)) == SOURCE_PC);
            CHECK(byte(i, state[i] + offsetof(match_setup, vehicles)) ==
                  (pc_default ? VEHICLES_SOURCE_DEFAULT : VEHICLES_ALL_ALLOWED));
            if (pc_choices) CHECK(byte(i, state[i] + offsetof(match_setup, vehicle_respawn)) == VEHICLE_RESPAWN_30);
            CHECK(count == (unsigned)(pc_default ? 4 : 28));
            for (unsigned j = 0; j < count; ++j)
                kinds |= 1u << byte(i, state[i] + offsetof(game_state, vehicles) + j * sizeof(vehicle) + offsetof(vehicle, kind));
            CHECK(kinds & 1u << HALO_V_ROCKET_HOG);
            if (pc_default)
                CHECK(kinds == ((1u << HALO_V_WARTHOG) | (1u << HALO_V_ROCKET_HOG)));
            else
                CHECK(kinds & 1u << HALO_V_BANSHEE);
        }
        CHECK(matches >= 4);
        printf("Paired ROM PC Blood Gulch: %s vehicles%s matched across %u ticks.\n",
               pc_default ? "4 source-default" : "28 source-allowed", pc_choices ? " and 30-second return" : "", matches);
        return 0;
    }
    if (race) {
        wait_mode(3, 18000);
        for (int i = 0; i < 2; ++i) {
            CHECK(byte(i, state[i] + offsetof(match_setup, score_limit)) == 1);
            CHECK(byte(i, state[i] + offsetof(match_setup, race_type)) ==
                  (unsigned)(stage_race == 2 ? RACE_RALLY : stage_race == 3 ? RACE_ANY_ORDER : RACE_NORMAL));
            CHECK(actor_byte(i, 0, offsetof(actor, score)) == 1);
            CHECK(actor_byte(i, 2, offsetof(actor, score)) == 1);
            CHECK(byte(i, state[i] + offsetof(game_state, team_score)) == 1);
            CHECK(byte(i, state[i] + offsetof(game_state, winner)) == 0);
        }
        CHECK(matches >= 5);
        printf("Paired ROM Team %s: both teammates reached the goal across %u matching ticks.\n",
               stage_race == 2 ? "Rally" : stage_race == 3 ? "Race Any Order" : "Race Normal", matches);
        if (stage_race == 1) {
            stage_race = 0;
            memset(tick_at, 0, sizeof(tick_at));
            press(0, VB_A);
            CHECK(mode(0) == 3 && mode(1) == 3);
            press(1, VB_A);
            wait_mode(1, 9000);
            CHECK(word(0, state[0] + offsetof(match_setup, seed)) == word(1, state[1] + offsetof(match_setup, seed)));
            CHECK(!byte(0, state[0] + offsetof(game_state, team_score)) && !byte(1, state[1] + offsetof(game_state, team_score)));
            puts("Paired postgame rematch waited for both players and reset the match with an identical seed.");
        } else {
            press(1, VB_B);
            wait_mode(0, 9000);
            puts("Guest left postgame and both consoles returned to their menus.");
        }
        return 0;
    }
    if (king) {
        int target = stage_king == 2 ? 4 : 3;

        for (int i = 0; i < 150 && (king_phase[0] < target || king_phase[1] < target); ++i) run(120);
        CHECK(king_phase[0] == target && king_phase[1] == target);
        CHECK(matches >= 2 * TICK_HZ);
        CHECK(byte(0, state[0] + offsetof(game_state, zone_index)) == byte(1, state[1] + offsetof(game_state, zone_index)));
        printf("Paired ROM %s: solo and contested scoring matched across %u ticks%s.\n",
               stage_king == 2 ? "Crazy King" : "King of the Hill", matches,
               stage_king == 2 ? ", including hill rotation" : "");
        return 0;
    }
    unsigned old_yaw = actor_word(0, 1, offsetof(actor, yaw16));
    if (oddball) {
        unsigned score[2];

        for (int i = 0; i < 2; ++i)
            score[i] = state[i] + offsetof(game_state, team_score) + sizeof(int16_t);
        for (int i = 0; i < 200 && (!byte(0, score[0]) || !byte(1, score[1])); ++i) run(120);
        for (int i = 0; i < 2; ++i) {
            CHECK(skull_staged[i] && byte(i, score[i]) >= 1);
            CHECK(actor_byte(i, 1, offsetof(actor, carrying)) == CARRY_ODDBALL);
        }
        CHECK(matches >= TICK_HZ);
        printf("Paired ROM Team Oddball: guest pickup and scoring matched across %u ticks.\n", matches);
        return 0;
    }
    unsigned old_x = actor_word(0, 0, offsetof(actor, x));
    unsigned old_z = actor_word(0, 0, offsetof(actor, z));
    unsigned old_host_yaw = actor_word(0, 0, offsetof(actor, yaw16));
    /* A sensitivity of 10 catches signed look/turn truncation in the wire format. */
    vbWrite(machines[1], profile_addr[1], VB_S8, 10);
    vbSetKeys(machines[0], VB_LU | VB_RL | VB_RT);
    vbSetKeys(machines[1], VB_RR | VB_RT);
    run(3600);
    vbSetKeys(machines[0], 0);
    vbSetKeys(machines[1], 0);
    run(1200);
    CHECK(actor_word(0, 1, offsetof(actor, yaw16)) != old_yaw);
    CHECK(actor_word(0, 0, offsetof(actor, yaw16)) != old_host_yaw);
    CHECK(actor_word(0, 0, offsetof(actor, x)) != old_x ||
          actor_word(0, 0, offsetof(actor, z)) != old_z);
    CHECK(word(0, state[0] + offsetof(game_state, player_shots)) > 0);
    CHECK(word(1, state[1] + offsetof(game_state, player_shots)) > 0);
    CHECK(matches >= 12);
    linked_key(1, VB_STA, 2);
    unsigned paused_tick = tick(0);
    run(800);
    CHECK(tick(0) == paused_tick && tick(1) == paused_tick);
    linked_key(0, VB_A, 1);
    /* Both peers can leave the pause state before finishing their first
     * rendered frame. Wait for the next shared simulation tick. */
    for (unsigned waited = 0; waited < 3000 && (tick(0) <= paused_tick || tick(1) <= paused_tick); waited += 40)
        run(40);
    CHECK(mode(0) == 1 && mode(1) == 1 && tick(0) > paused_tick && tick(1) > paused_tick);
    if (team_mode) {
        linked_key(0, VB_STA, 2);
#ifdef HALO_CONFIRM_LINK_LEAVE
        /* A short time-based press can fit wholly inside a slow paused frame.
         * Wait for the guest to sample and render both press and release. */
        unsigned frame = word(1, status[1] + 4);
        vbSetKeys(machines[1], VB_B);
        for (unsigned waited = 0; waited < 7500 && word(1, status[1] + 4) < frame + 2; waited += 40)
            run(40);
        CHECK(word(1, status[1] + 4) >= frame + 2);
        frame = word(1, status[1] + 4);
        vbSetKeys(machines[1], 0);
        for (unsigned waited = 0; waited < 7500 && word(1, status[1] + 4) < frame + 2; waited += 40)
            run(40);
        CHECK(word(1, status[1] + 4) >= frame + 2);
        CHECK(mode(0) == 2 && mode(1) == 2 && tick(0) == tick(1));
        linked_key(1, VB_A, 0);
#else
        linked_key(1, VB_B, 0);
#endif
        if (host_hub) CHECK(page(0) == 5);
        if (guest_hub) CHECK(page(1) == 5);
        if (host_hub && guest_hub) {
            for (int i = 0; i < 2; ++i) vbSetExecuteCallback(machines[i], 0);
            press(1, VB_A);
            press(0, VB_A);
            wait_mode(1, 5000);
            CHECK(actor_byte(0, 1, offsetof(actor, team)) == 0);
            puts("returned to both lobbies and started a rematch");
        }
    } else {
        vbSetPeer(machines[0], 0);
        wait_mode(3, 8000);
        if (host_hub && guest_hub) {
            for (int i = 0; i < 2; ++i) {
                vbSetExecuteCallback(machines[i], 0);
                vbSetKeys(machines[i], VB_B);
            }
            wait_mode(0, 6000);
            for (int i = 0; i < 2; ++i) vbSetKeys(machines[i], 0);
            run(650); /* Let both menus publish the lobby page after the mode changes. */
            for (int i = 0; i < 2; ++i)
                CHECK(page(i) == 5 && byte(i, lobby_addr[i]) == 255);
            vbSetPeer(machines[0], machines[1]);
            press(1, VB_A);
            press(0, VB_A);
            wait_mode(1, 5000);
            puts("both consoles reconnected after cable loss");
        }
    }
    printf("paired ROM %s: %u matching simulation ticks, host moved and aimed together, "
           "both players aimed and fired, pause/resume and %s passed\n",
            ctf ? "capture the flag" : team_mode ? "humans vs bots" : "split humans", matches,
           team_mode ? "quit" : "cable loss");
    return 0;
}
