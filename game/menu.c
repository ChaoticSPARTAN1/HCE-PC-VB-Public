/* Title, match setup and settings. */
#include "game.h"

#ifdef HALO_IMPORT
#define GAME_TITLE "HALO COMBAT EVOLVED"
#else
#define GAME_TITLE "IRONLIGHT"
#endif

enum { PAGE_TITLE, PAGE_MAIN, PAGE_MATCH, PAGE_SETTINGS, PAGE_CREDITS, PAGE_LINK,
       PAGE_MAP, PAGE_MULTIPLAYER, PAGE_RULE, PAGE_SYSTEM, PAGE_PROFILE_NAME };

#ifndef HALO_DEFAULT_FAST_WORLD
#define HALO_DEFAULT_FAST_WORLD 0
#endif
player_profile profile = { 5, 0, 2, 1, HALO_DEFAULT_FAST_WORLD, 0, 1,
#ifdef HALO_IMPORT
                           ""
#else
                           "PLAYER"
#endif
};

static uint8_t page, cursor, repeat;
static uint32_t last_pad;
static uint8_t arena_choice, rule, bots = 3, difficulty = 1, limit_index = 1, start_weapons = 2;
static uint8_t sandbox;
static int8_t link_status;
static uint8_t link_host, humans_together;
#ifdef HALO_IMPORT
static uint8_t map_choice;
static uint8_t host_setup, link_back, use_vehicles = VEHICLES_OFF;
static uint8_t rule_back;
static uint8_t free_for_all;
static uint8_t source_rules;
static uint8_t vehicle_respawn = VEHICLE_RESPAWN_60;
static uint8_t pause_page, pause_cursor;
static int menu_x_shift;
enum { SETTING_CREDITS = 8, SETTING_PROFILE = 9 };
static char profile_draft[HALO_PROFILE_NAME_BYTES];
static const int8_t profile_keys[4][11] = {
    {-1, 0, 1, 2, 3, 4, 5, 6, 7, 8, 9},
    {-2, 10, 11, 12, 13, 14, 15, 16, 17, 18, 19},
    {-3, 20, 21, 22, 23, 24, 25, 26, 27, 28, 29},
    {-4, 30, 31, 32, 33, 34, 35, -5, -5, -5, -5}
};
enum { PROFILE_DONE = -1, PROFILE_SPACE = -2, PROFILE_CLEAR = -3,
       PROFILE_CANCEL = -4, PROFILE_BACKSPACE = -5 };
enum { MATCH_ARENA, MATCH_RULE, MATCH_BOTS, MATCH_DIFFICULTY, MATCH_LIMIT, MATCH_WEAPONS,
       MATCH_VARIANT, MATCH_SANDBOX, MATCH_VEHICLES, MATCH_SOURCE, MATCH_RESPAWN, MATCH_START };
enum { RULE_PICKER_SOLO_SLAYER = RULE_COUNT, RULE_PICKER_COUNT };
static const uint8_t rule_order[RULE_PICKER_COUNT] = {
    RULE_SLAYER, RULE_BEACON, RULE_ZONE, RULE_ODDBALL, RULE_RACE, RULE_SLAYER
};

uint32_t halo_menu_probe(void)
{
    return page | ((uint32_t)cursor << 8) | ((uint32_t)map_choice << 16) |
        ((uint32_t)(halo_menu_maps[map_choice].card != 0) << 24);
}
#else
static uint8_t use_vehicles = 1;
#endif

static const uint8_t limits[5] = { 5, 10, 15, 25, 50 };
#ifdef HALO_IMPORT
static uint8_t ctf_limit_index = 2, flag_at_home;
static uint8_t slayer_limit_index = 2;
static const uint8_t ctf_limits[5] = { 1, 2, 3, 5, 10 };
static uint8_t king_limit_index = 3, oddball_limit_index = 3, moving_hill;
static uint8_t race_limit_index = 1, rally_limit_index = 2, race_type;
static const uint8_t time_limits[5] = { 30, 60, 90, 120, 180 };
static const uint8_t race_limits[5] = { 1, 3, 5, 10, 15 };
static const char *const race_names[] = { "NORMAL", "ANY ORDER", "RALLY" };
static const char *const rule_names[RULE_COUNT] = {
    "TEAM SLAYER", "KING OF THE HILL", "CAPTURE THE FLAG", "TEAM ODDBALL", "TEAM RACE"
};
#else
static const char *const rule_names[RULE_COUNT] = { "TEAM SLAYER", "HOLD THE ZONE", "BEACON RUN" };
#endif
static const char *const difficulty_names[4] = { "EASY", "NORMAL", "HARD", "BRUTAL" };
static const char *const assist_names[5] = { "OFF", "LOW", "NORMAL", "HIGH", "MAX" };

static int page_rows(void);

#ifdef HALO_IMPORT
static int match_extra_vehicles(void)
{
    return rule != RULE_SLAYER && world_has_edition_vehicles(arena_choice, rule, source_rules);
}

static int match_selects_source(void)
{
    return world_default_source_rules(arena_choice) == SOURCE_XBOX && world_supports_pc_rules(arena_choice);
}

static int match_selects_respawn(void)
{
    return world_has_vehicle_selection(arena_choice, rule, source_rules, use_vehicles);
}

static const char *match_vehicle_selection(void)
{
    static const char *const selections[] = { "OFF", "ALL ALLOWED", "SOURCE DEFAULT" };
    if (!world_has_edition_vehicles(arena_choice, rule, source_rules)) return "UNAVAILABLE";
    if (use_vehicles == VEHICLES_SOURCE_DEFAULT && !match_selects_respawn())
        return "SOURCE DEFAULT (NONE)";
    return selections[use_vehicles];
}

static int match_row_kind(int row)
{
    if (row <= MATCH_SANDBOX) return row;
    if (match_extra_vehicles()) {
        if (row == MATCH_VEHICLES) return MATCH_VEHICLES;
        --row;
    }
    if (match_selects_source()) {
        if (row == MATCH_VEHICLES) return MATCH_SOURCE;
        --row;
    }
    if (match_selects_respawn() && row == MATCH_VEHICLES) return MATCH_RESPAWN;
    return MATCH_START;
}
#endif

#define SAVE_MAGIC 0x49
#define SAVE_SIZE  8
#ifdef HALO_IMPORT
enum { PROFILE_RECORD_SIZE = SAVE_SIZE + HALO_PROFILE_NAME_BYTES + 2, PROFILE_NAME_MAGIC = 0x4E };

int menu_valid_profile_name(const char *name)
{
    unsigned i;
    int ended = 0;

    for (i = 0; i < HALO_PROFILE_NAME_BYTES; ++i) {
        unsigned ch = (unsigned char)name[i];

        if (!ch) ended = 1;
        else if (ended || !((ch >= 'A' && ch <= 'Z') || (ch >= '0' && ch <= '9') || ch == ' '))
            return 0;
    }
    return ended;
}

static unsigned profile_name_length(const char *name)
{
    unsigned size = 0;

    while (size + 1 < HALO_PROFILE_NAME_BYTES && name[size]) ++size;
    return size;
}

static uint8_t profile_name_check(const uint8_t *data)
{
    uint8_t value = PROFILE_NAME_MAGIC;
    unsigned i;

    for (i = 0; i < HALO_PROFILE_NAME_BYTES; ++i)
        value = (uint8_t)(((value << 1) | (value >> 7)) ^ data[i]);
    return value;
}
#else
#define PROFILE_RECORD_SIZE SAVE_SIZE
#endif

static void save_profile(void)
{
    uint8_t data[PROFILE_RECORD_SIZE];

    data[0] = SAVE_MAGIC;
    data[1] = profile.sensitivity;
    data[2] = profile.invert;
    data[3] = profile.aim_assist;
    data[4] = profile.stereo;
#ifdef HALO_IMPORT
    /* The marker distinguishes this byte from the original stereo-only save. */
    data[4] |= 0x80 | (profile.quality << 1);
#endif
    data[5] = profile.sidearm_auto;
    data[6] = profile.music;
    data[7] = (uint8_t)(data[0] + data[1] + data[2] + data[3] + data[4] + data[5] + data[6]);
#ifdef HALO_IMPORT
    {
        unsigned i;
        for (i = 0; i < HALO_PROFILE_NAME_BYTES; ++i) data[SAVE_SIZE + i] = (uint8_t)profile.name[i];
        data[PROFILE_RECORD_SIZE - 2] = PROFILE_NAME_MAGIC;
        data[PROFILE_RECORD_SIZE - 1] = profile_name_check(data + SAVE_SIZE);
    }
#endif
    plat_save_write(data, sizeof data);
}

static void load_profile(void)
{
    uint8_t data[PROFILE_RECORD_SIZE];

    if (!plat_save_read(data, sizeof data) || data[0] != SAVE_MAGIC ||
        data[7] != (uint8_t)(data[0] + data[1] + data[2] + data[3] + data[4] + data[5] + data[6]) ||
        data[1] < 1 || data[1] > 10 || data[3] > 4) {
        return;
    }
    profile.sensitivity = data[1];
    profile.invert = data[2] & 1;
    profile.aim_assist = data[3];
    profile.stereo = data[4] & 1;
#ifdef HALO_IMPORT
    if (data[4] & 0x80) profile.quality = (data[4] >> 1) & (VIDEO_FAST_WORLD | VIDEO_HIDE_RING);
    if (data[PROFILE_RECORD_SIZE - 2] == PROFILE_NAME_MAGIC &&
        data[PROFILE_RECORD_SIZE - 1] == profile_name_check(data + SAVE_SIZE) &&
        menu_valid_profile_name((const char *)data + SAVE_SIZE)) {
        unsigned i;
        for (i = 0; i < HALO_PROFILE_NAME_BYTES; ++i) profile.name[i] = (char)data[SAVE_SIZE + i];
    }
#endif
    profile.sidearm_auto = data[5] & 1;
    profile.music = data[6] & 1;
}

void menu_init(void)
{
    page = PAGE_TITLE;
    cursor = 0;
    load_profile();
}

void menu_results(uint32_t pad)
{
    last_pad = pad;
#ifdef HALO_IMPORT
    if (page == PAGE_LINK && game.setup.humans == 2) return;
    page = PAGE_MATCH;
    cursor = (uint8_t)(page_rows() - 1);
#else
    page = PAGE_MAIN;
    cursor = 0;
#endif
}

void menu_link_status(int status)
{
    link_status = (int8_t)status;
}

#ifdef HALO_IMPORT
static void profile_editor(uint32_t pressed)
{
    unsigned r = cursor / 11, c = cursor % 11;
    int key = profile_keys[r][c];
    unsigned size = profile_name_length(profile_draft);

    if (pressed & PAD_B || ((pressed & PAD_A) && key == PROFILE_CANCEL)) {
        page = PAGE_SETTINGS;
        cursor = SETTING_PROFILE;
        game.sfx_flags |= SFX_BACK;
        return;
    }
    if (pressed & PAD_START || ((pressed & PAD_A) && key == PROFILE_DONE)) {
        for (unsigned i = 0; i < HALO_PROFILE_NAME_BYTES; ++i) profile.name[i] = profile_draft[i];
        while (size && profile.name[size - 1] == ' ') profile.name[--size] = 0;
        save_profile();
        page = PAGE_SETTINGS;
        cursor = SETTING_PROFILE;
        game.sfx_flags |= SFX_SELECT;
        return;
    }
    if (pressed & PAD_A) {
        if (key == PROFILE_BACKSPACE) {
            if (size) profile_draft[size - 1] = 0;
        } else if (key == PROFILE_CLEAR) {
            while (size) profile_draft[--size] = 0;
        } else if (size + 1 < HALO_PROFILE_NAME_BYTES && (size || key != PROFILE_SPACE)) {
            profile_draft[size] = key == PROFILE_SPACE ? ' ' : halo_keyboard_keys[key];
        } else {
            game.sfx_flags |= SFX_ERROR;
            return;
        }
        game.sfx_flags |= SFX_SELECT;
    } else if (pressed & (PAD_LU | PAD_LD | PAD_LL | PAD_LR)) {
        unsigned row_step = pressed & PAD_LU ? 3 : pressed & PAD_LD ? 1 : 0;
        unsigned col_step = pressed & PAD_LL ? 10 : pressed & PAD_LR ? 1 : 0;

        do {
            r = (r + row_step) % 4;
            c = (c + col_step) % 11;
        } while (profile_keys[r][c] == key);
        cursor = (uint8_t)(r * 11 + c);
        game.sfx_flags |= SFX_MOVE;
    }
}
#endif

static int page_rows(void)
{
    switch (page) {
    case PAGE_MAIN:     return 4;
    case PAGE_MATCH:
#ifdef HALO_IMPORT
        return 9 + match_extra_vehicles() + match_selects_source() + match_selects_respawn();
#else
        return 9;
#endif
#ifdef HALO_IMPORT
    case PAGE_SETTINGS: return SETTING_PROFILE + 1;
#else
    case PAGE_SETTINGS: return 6;
#endif
    case PAGE_MULTIPLAYER:
    case PAGE_SYSTEM:   return 2;
    default:            return 1;
    }
}

#ifdef HALO_IMPORT
static void enter_link(int host, uint8_t back)
{
    link_host = (uint8_t)host;
    link_back = back;
    link_status = 0;
    page = PAGE_LINK;
    cursor = 0;
}

static uint8_t rule_cursor(void)
{
    uint8_t index = 0;

    if (free_for_all) return RULE_PICKER_SOLO_SLAYER;
    while (rule_order[index] != rule) ++index;
    return index;
}

static void select_rule(unsigned index)
{
    rule = rule_order[index];
    free_for_all = index == RULE_PICKER_SOLO_SLAYER;
}

static const char *rule_title(unsigned mode, int solo)
{
    return solo ? "SLAYER" : rule_names[mode];
}

static void enter_rules(uint8_t back)
{
    rule_back = back;
    page = PAGE_RULE;
    cursor = rule_cursor();
}
#endif

static void cycle(uint8_t *value, int count, int delta)
{
    *value = (uint8_t)((*value + count + delta) % count);
}

#ifdef HALO_IMPORT
static void cycle_vehicles(int delta)
{
    if (!world_has_edition_vehicles(arena_choice, rule, source_rules)) return;
    /* Enum values retain old ON semantics while the spinner advances from Off
     * to the original preset before offering every allowed spawn. */
    cycle(&use_vehicles, 3, -delta);
}
#endif

static void build_setup(match_setup *out, int humans)
{
    match_setup setup = {0};
    int i, slots;

    setup.arena = arena_choice;
    setup.rule = rule;
    setup.bots = bots;
    setup.difficulty = difficulty;
    setup.score_limit = limits[limit_index];
    setup.start_weapons = start_weapons;
#ifdef HALO_IMPORT
    setup.source_rules = source_rules;
    setup.vehicle_respawn = vehicle_respawn;
    setup.free_for_all = free_for_all;
    setup.vehicles = world_has_edition_vehicles(arena_choice, rule, source_rules) ? use_vehicles : VEHICLES_OFF;
    setup.flag_at_home = flag_at_home;
    setup.moving_hill = moving_hill;
    setup.race_type = race_type;
    if (free_for_all) setup.score_limit = limits[slayer_limit_index];
    if (rule == RULE_BEACON) setup.score_limit = ctf_limits[ctf_limit_index];
    if (rule == RULE_ZONE) setup.score_limit = time_limits[king_limit_index];
    if (rule == RULE_ODDBALL) setup.score_limit = time_limits[oddball_limit_index];
    if (rule == RULE_RACE)
        setup.score_limit = race_limits[race_type == RACE_RALLY ? rally_limit_index : race_limit_index];
#else
    setup.vehicles = use_vehicles;
#endif
    setup.sandbox = (uint8_t)(sandbox && humans == 1);
    setup.humans = (uint8_t)humans;
    setup.aim_assist = profile.aim_assist;
    setup.sidearm_auto = profile.sidearm_auto;
    setup.seed = plat_ticks() * 2654435761u + 12345u;
    slots = humans + bots;
    if (slots > MAX_ACTORS) {
        slots = MAX_ACTORS;
    }
    /* Teams alternate, so one human plus bots always gets a teammate first. */
    for (i = 0; i < MAX_ACTORS; i++) {
        setup.team_of[i] = (uint8_t)(i < slots ? (i >> 1) : 2);
    }
    if (humans == 2) {
        setup.team_of[0] = 0;
        setup.team_of[1] = 1;
        setup.team_of[2] = 0;
        setup.team_of[3] = 1;
    }
    *out = setup;
}

static void adjust_match(int row, int delta)
{
#ifdef HALO_IMPORT
    row = match_row_kind(row);
#endif
    switch (row) {
    case 0:
#ifndef HALO_IMPORT
        cycle(&arena_choice, world_arena_count(), delta);
#endif
        break;
#ifdef HALO_IMPORT
    case 1: {
        uint8_t index = rule_cursor();

        do {
            cycle(&index, RULE_PICKER_COUNT, delta);
        } while (!world_supports_rule(arena_choice, rule_order[index]));
        select_rule(index);
        break;
    }
#else
    case 1: cycle(&rule, RULE_COUNT, delta); break;
#endif
    case 2:
#ifdef HALO_IMPORT
        cycle(&bots, 4, delta);
#else
        bots = (uint8_t)(bots + delta < 1 ? 3 : bots + delta > 3 ? 1 : bots + delta);
#endif
        break;
    case 3: cycle(&difficulty, 4, delta); break;
    case 4:
#ifdef HALO_IMPORT
        if (rule == RULE_BEACON) cycle(&ctf_limit_index, 5, delta);
        else if (rule == RULE_ZONE) cycle(&king_limit_index, 5, delta);
        else if (rule == RULE_ODDBALL) cycle(&oddball_limit_index, 5, delta);
        else if (rule == RULE_RACE) cycle(race_type == RACE_RALLY ? &rally_limit_index : &race_limit_index, 5, delta);
        else if (free_for_all) cycle(&slayer_limit_index, 5, delta);
        else
#endif
            cycle(&limit_index, 5, delta);
        break;
    case 5: start_weapons = start_weapons == 1 ? 2 : 1; break;
#ifdef HALO_IMPORT
    case 6:
        if (rule == RULE_BEACON) flag_at_home ^= 1;
        else if (rule == RULE_ZONE) moving_hill ^= 1;
        else if (rule == RULE_RACE) cycle(&race_type, 3, delta);
        else cycle_vehicles(delta);
        break;
    case MATCH_VEHICLES: cycle_vehicles(delta); break;
    case MATCH_SOURCE:
        source_rules = source_rules == SOURCE_XBOX ? SOURCE_PC : SOURCE_XBOX;
        cursor = (uint8_t)(MATCH_VEHICLES + match_extra_vehicles());
        break;
    case MATCH_RESPAWN:
        cycle(&vehicle_respawn, VEHICLE_RESPAWN_CHOICES, delta);
        break;
#else
    case 6: use_vehicles ^= 1; break;
#endif
    case 7: sandbox ^= 1; break;
    default: break;
    }
}

static void adjust_settings(int row, int delta)
{
    switch (row) {
    case 0: {
        int s = profile.sensitivity + delta;

        profile.sensitivity = (uint8_t)(s < 1 ? 10 : s > 10 ? 1 : s);
        break;
    }
    case 1: profile.invert ^= 1; break;
    case 2: cycle(&profile.aim_assist, 5, delta); break;
    case 3: profile.stereo ^= 1; break;
    case 4: profile.sidearm_auto ^= 1; break;
    case 5: profile.music ^= 1; audio_music(profile.music); break;
#ifdef HALO_IMPORT
    case 6: profile.quality ^= VIDEO_FAST_WORLD; break;
    case 7: profile.quality ^= VIDEO_HIDE_RING; break;
#endif
    default: return;
    }
    save_profile();
}

#ifdef HALO_IMPORT
enum { PAUSE_MAIN, PAUSE_SETTINGS, PAUSE_CONTROLS, PAUSE_CONFIRM };

void menu_pause_begin(void)
{
    pause_page = PAUSE_MAIN;
    pause_cursor = 0;
}

int menu_pause_tick(uint32_t pressed)
{
    int rows = pause_page == PAUSE_SETTINGS ? 5 : pause_page == PAUSE_MAIN ? 4 : 0;
    int step = !!(pressed & PAD_LD) - !!(pressed & PAD_LU);

    if (pause_page == PAUSE_CONFIRM) {
        if (pressed & PAD_A) {
            game.sfx_flags |= SFX_SELECT;
            return MENU_LEAVE;
        }
        if (pressed & (PAD_B | PAD_START)) {
            menu_pause_begin();
            game.sfx_flags |= SFX_BACK;
        }
        return MENU_STAY;
    }
    if (pressed & PAD_START) {
        game.sfx_flags |= SFX_SELECT;
        return MENU_RESUME;
    }
    if (pressed & PAD_B) {
        pause_page = pause_page == PAUSE_MAIN ? PAUSE_CONFIRM : PAUSE_MAIN;
        pause_cursor = 0;
        game.sfx_flags |= SFX_BACK;
        return MENU_STAY;
    }
    if (rows && step) {
        cycle(&pause_cursor, rows, step);
        game.sfx_flags |= SFX_MOVE;
    }
    if (pause_page == PAUSE_SETTINGS) {
        static const uint8_t settings_rows[] = { 0, 1, 3, 6, 7 };
        int delta = !!(pressed & PAD_LR) - !!(pressed & PAD_LL);
        if (delta) {
            adjust_settings(settings_rows[pause_cursor], delta);
            game.sfx_flags |= SFX_MOVE;
        }
    }
    if (!(pressed & PAD_A) || pause_page != PAUSE_MAIN) return MENU_STAY;
    game.sfx_flags |= SFX_SELECT;
    if (!pause_cursor) return MENU_RESUME;
    pause_page = pause_cursor == 1 ? PAUSE_SETTINGS :
                 pause_cursor == 2 ? PAUSE_CONTROLS : PAUSE_CONFIRM;
    pause_cursor = 0;
    return MENU_STAY;
}

int menu_result_tick(uint32_t pressed, int linked, int lost)
{
    (void)linked;
    if (pressed & PAD_B || (lost && (pressed & (PAD_A | PAD_START))))
        return MENU_LEAVE;
    if (pressed & (PAD_A | PAD_START)) return MENU_REMATCH;
    return MENU_STAY;
}
#endif

/* Returns 1 for a local match, 2 to host, 3 to join, or -1 to cancel link. */
int menu_tick(uint32_t pad, match_setup *out)
{
    uint32_t pressed = pad & ~last_pad;
    int rows = page_rows();
    int delta = 0;

    if (pad & (PAD_LU | PAD_LD | PAD_LL | PAD_LR)) {
        if (++repeat > 8) {
            repeat = 6;
            pressed |= pad & (PAD_LU | PAD_LD | PAD_LL | PAD_LR);
        }
    } else {
        repeat = 0;
    }
    last_pad = pad;
    if (page == PAGE_LINK && link_status > 0) {
        if (pressed & PAD_B) {
            link_status = 0;
            game.sfx_flags |= SFX_BACK;
            return -1;
        }
        return 0;
    }
    if (page == PAGE_TITLE) {
        if (pressed & (PAD_A | PAD_START)) {
            page = PAGE_MAIN;
            cursor = 0;
            game.sfx_flags |= SFX_SELECT;
        }
        return 0;
    }
#ifdef HALO_IMPORT
    if (page == PAGE_PROFILE_NAME) {
        profile_editor(pressed);
        return 0;
    }
    if (page == PAGE_MAP) {
        int step = (pressed & (PAD_LD | PAD_LR)) != 0;
        step -= (pressed & (PAD_LU | PAD_LL)) != 0;
        if (pressed & PAD_B) {
            page = host_setup ? PAGE_SYSTEM : PAGE_MULTIPLAYER;
            cursor = host_setup ? 1 : 0;
            game.sfx_flags |= SFX_BACK;
        } else if ((pressed & PAD_SELECT) && !host_setup) {
            enter_link(0, PAGE_MAP);
            game.sfx_flags |= SFX_SELECT;
        } else if (step) {
            cycle(&map_choice, halo_menu_map_count, step);
            game.sfx_flags |= SFX_MOVE;
        } else if (pressed & (PAD_A | PAD_START)) {
            int arena_index = halo_menu_maps[map_choice].arena;

            if (arena_index < 0) {
                game.sfx_flags |= SFX_ERROR;
            } else {
                if (arena_choice != arena_index || !match_selects_source())
                    source_rules = (uint8_t)world_default_source_rules(arena_index);
                arena_choice = (uint8_t)arena_index;
                if (!world_supports_rule(arena_choice, rule)) select_rule(0);
                enter_rules(PAGE_MAP);
                game.sfx_flags |= SFX_SELECT;
            }
        }
        return 0;
    }
    if (page == PAGE_RULE) {
        int step = (pressed & (PAD_LD | PAD_LR)) != 0;
        step -= (pressed & (PAD_LU | PAD_LL)) != 0;

        if (pressed & PAD_B) {
            page = rule_back;
            cursor = page == PAGE_MATCH ? 1 : 0;
            game.sfx_flags |= SFX_BACK;
        } else if (step) {
            do {
                cycle(&cursor, RULE_PICKER_COUNT, step);
            } while (!world_supports_rule(arena_choice, rule_order[cursor]));
            game.sfx_flags |= SFX_MOVE;
        } else if (pressed & (PAD_A | PAD_START)) {
            select_rule(cursor);
            page = PAGE_MATCH;
            cursor = rule_back == PAGE_MATCH ? 1 : 0;
            game.sfx_flags |= SFX_SELECT;
        }
        return 0;
    }
#endif
    if (pressed & PAD_LU) {
        cursor = (uint8_t)((cursor + rows - 1) % rows);
        game.sfx_flags |= SFX_MOVE;
    }
    if (pressed & PAD_LD) {
        cursor = (uint8_t)((cursor + 1) % rows);
        game.sfx_flags |= SFX_MOVE;
    }
    if (pressed & PAD_LL) delta = -1;
    if (pressed & PAD_LR) delta = 1;
    if (pressed & PAD_B && page != PAGE_MAIN) {
#ifdef HALO_IMPORT
        cursor = page == PAGE_SETTINGS ? 2 : page == PAGE_MULTIPLAYER ? 1 : 0;
        if (page == PAGE_MATCH) {
            enter_rules(PAGE_MAP);
        } else if (page == PAGE_SYSTEM) {
            page = PAGE_MULTIPLAYER;
            cursor = 1;
        } else if (page == PAGE_LINK) {
            page = link_back;
        } else if (page == PAGE_CREDITS) {
            page = PAGE_SETTINGS;
            cursor = SETTING_CREDITS;
        } else page = PAGE_MAIN;
#else
        page = PAGE_MAIN;
        cursor = 0;
#endif
        game.sfx_flags |= SFX_BACK;
        return 0;
    }
    switch (page) {
    case PAGE_MAIN:
#ifdef HALO_IMPORT
        if (pressed & PAD_B) {
            page = PAGE_TITLE;
            cursor = 0;
            game.sfx_flags |= SFX_BACK;
            break;
        }
#endif
        if (pressed & (PAD_A | PAD_START)) {
#ifdef HALO_IMPORT
            static const uint8_t targets[4] = { PAGE_MAIN, PAGE_MULTIPLAYER, PAGE_SETTINGS, PAGE_MAIN };
            if (targets[cursor] == PAGE_MAIN) {
                game.sfx_flags |= SFX_ERROR;
                return 0;
            }
#else
            static const uint8_t targets[4] = { PAGE_MATCH, PAGE_LINK, PAGE_SETTINGS, PAGE_CREDITS };
#endif
            page = targets[cursor];
            cursor = 0;
            game.sfx_flags |= SFX_SELECT;
        }
        break;
#ifdef HALO_IMPORT
    case PAGE_MULTIPLAYER:
        if (pressed & (PAD_A | PAD_START)) {
            host_setup = 0;
            page = cursor ? PAGE_SYSTEM : PAGE_MAP;
            cursor = 0;
            game.sfx_flags |= SFX_SELECT;
        }
        break;
    case PAGE_SYSTEM:
        if (pressed & (PAD_A | PAD_START)) {
            if (!cursor) {
                enter_link(0, PAGE_SYSTEM);
            } else {
                host_setup = 1;
                page = PAGE_MAP;
                cursor = 0;
            }
            game.sfx_flags |= SFX_SELECT;
        }
        break;
#endif
    case PAGE_MATCH:
#ifdef HALO_IMPORT
        if ((pressed & PAD_A) && cursor == MATCH_ARENA) {
            page = PAGE_MAP;
            game.sfx_flags |= SFX_SELECT;
            break;
        }
        if ((pressed & PAD_A) && cursor == 1) {
            enter_rules(PAGE_MATCH);
            game.sfx_flags |= SFX_SELECT;
            break;
        }
        if ((pressed & PAD_SELECT) || (host_setup &&
            ((pressed & PAD_START) || ((pressed & PAD_A) && cursor == rows - 1)))) {
            enter_link(1, PAGE_MATCH);
            game.sfx_flags |= SFX_SELECT;
            break;
        }
        if (host_setup && (cursor == 2 || cursor == 7)) delta = 0;
#endif
        if (delta) {
            adjust_match(cursor, delta);
            game.sfx_flags |= SFX_MOVE;
            break;
        }
        if (pressed & PAD_START || (pressed & PAD_A && cursor == rows - 1)) {
            build_setup(out, 1);
            game.sfx_flags |= SFX_SELECT;
            return 1;
        }
        break;
    case PAGE_SETTINGS:
#ifdef HALO_IMPORT
        if (cursor == SETTING_PROFILE && (pressed & (PAD_A | PAD_START))) {
            for (unsigned i = 0; i < HALO_PROFILE_NAME_BYTES; ++i) profile_draft[i] = profile.name[i];
            page = PAGE_PROFILE_NAME;
            cursor = 0;
            game.sfx_flags |= SFX_SELECT;
            break;
        }
        if (cursor == SETTING_CREDITS && (pressed & (PAD_A | PAD_START))) {
            page = PAGE_CREDITS;
            cursor = 0;
            game.sfx_flags |= SFX_SELECT;
            break;
        }
#endif
        if (delta) {
            adjust_settings(cursor, delta);
            game.sfx_flags |= SFX_MOVE;
        }
        break;
    case PAGE_LINK:
#ifdef HALO_IMPORT
        if (link_host && delta && !free_for_all) {
            humans_together ^= 1;
            game.sfx_flags |= SFX_MOVE;
        }
#endif
        if (pressed & (PAD_A | PAD_START)) {
#ifndef HALO_IMPORT
            link_host = (pad & PAD_L) != 0;
#endif
            build_setup(out, 2);
            if (humans_together
#ifdef HALO_IMPORT
                && !free_for_all
#endif
            ) out->team_of[1] = 0;
            link_status = 1;
            game.sfx_flags |= SFX_SELECT;
            return link_host ? 2 : 3;
        }
        break;
    default:
        break;
    }
    return 0;
}

static void row(uint32_t *fb, int index, const char *label, const char *value, int number)
{
    int y = 44 + index * 15;
    int shade = cursor == index ? 3 : 2;
    int shift = 0;

#ifdef HALO_IMPORT
    if (page == PAGE_MATCH) y = 42 + index * (page_rows() > 11 ? 13 : 15);
    shift = menu_x_shift;
    shade = 3;
    if (cursor == index) {
        hud_rect(fb, 56 + shift, y - 3, 290, 13, 1);
        hud_rect(fb, 56 + shift, y - 3, 2, 13, 3);
    }
#endif
    if (cursor == index) hud_text(fb, 60 + shift, y, ">", 3);
    hud_text(fb, 72 + shift, y, label, shade);
    if (value) {
        hud_text(fb, 210 + shift, y, value, shade);
    } else if (number >= 0) {
        hud_number(fb, 210 + shift, y, number, shade);
    }
}

#ifdef HALO_IMPORT
static void menu_text(uint32_t *fb, int x, int y, const char *text, int shade)
{
    hud_text(fb, x + menu_x_shift, y, text, shade);
}

static void menu_number(uint32_t *fb, int x, int y, int value, int shade)
{
    hud_number(fb, x + menu_x_shift, y, value, shade);
}

static void menu_rect(uint32_t *fb, int x, int y, int width, int height, int shade)
{
    hud_rect(fb, x + menu_x_shift, y, width, height, shade);
}

static void draw_title_subtitle(uint32_t *fb)
{
    static const char text[] = "VIRTUAL BOY";
    const int left = (VBE_W - ((sizeof(text) - 1) * 12 - 2)) / 2;
    int outline, letter, column, row;

    for (outline = 1; outline >= 0; --outline) {
        for (letter = 0; text[letter]; ++letter) {
            const uint8_t *glyph = &art_font[(text[letter] - ' ') * 5];
            for (column = 0; column < 5; ++column) {
                for (row = 0; row < 7; ++row) {
                    if (glyph[column] & (1u << row))
                        menu_rect(fb, left + letter * 12 + column * 2 - outline,
                                 90 + row * 2 - outline, 2 + 2 * outline,
                                 2 + 2 * outline, outline ? 0 : 3);
                }
            }
        }
    }
}

static inline uint32_t plate_word(const uint8_t **pixels)
{
    const uint8_t *source = *pixels;
    unsigned index = *source++;
    uint32_t word;

    if (index == 255) {
        word = (uint32_t)source[0] | ((uint32_t)source[1] << 8) |
            ((uint32_t)source[2] << 16) | ((uint32_t)source[3] << 24);
        source += 4;
    } else {
        word = halo_plate_words[index];
    }
    *pixels = source;
    return word;
}

static void draw_plate(uint32_t *fb, const uint8_t *pixels, int x, int y, int width, int words)
{
    int column, row;

    for (column = 0; column < width; ++column) {
        uint32_t *target = fb + (x + column) * VBE_FB_STRIDE + y;

        for (row = 0; row < words; ++row) target[row] = plate_word(&pixels);
    }
}

static void menu_plate(uint32_t *fb, const uint8_t *pixels, int x, int y, int width, int words)
{
    draw_plate(fb, pixels, x + menu_x_shift, y, width, words);
}
#else
#define menu_text hud_text
#define menu_number hud_number
#define menu_rect hud_rect
#endif

#ifdef HALO_IMPORT
static void draw_main_items(uint32_t *fb)
{
    unsigned i;

    for (i = 0; i < 4; ++i) {
        const halo_main_item *item = &halo_main_items[i];
        int selected = cursor == i;
        int disabled = i == 0 || i == 3;
        const uint8_t *pixels = item->bitmap[selected];
        int y = item->y + 8;
        unsigned shift = (y & 15) * 2;
        uint32_t box = 0xFFFFFFFFu;
        int x;

        menu_rect(fb, item->x + 10, y - 1, 135, 17, 0);
        for (x = item->x; x < item->x + 154; ++x) {
            uint32_t *dst = fb + (x + menu_x_shift) * VBE_FB_STRIDE + (y >> 4);
            uint32_t word = plate_word(&pixels);

            if (!word) continue;
            if (disabled) word = (word | (word >> 1)) & 0x55555555u;
            else if (!selected) word = ((word | (word >> 1)) & 0x55555555u) << 1;
            dst[0] = (dst[0] & ~(box << shift)) | (word << shift);
            if (shift) dst[1] = (dst[1] & ~(box >> (32 - shift))) | (word >> (32 - shift));
        }
        if (selected) {
            menu_rect(fb, item->x + 10, y, 2, 16, 3);
        }
    }
}

void menu_waypoint(uint32_t *fb, unsigned kind, int x, int y)
{
    const uint8_t *pixels = halo_waypoints[kind];
    unsigned shift = (y & 15) * 2;
    int column;

    for (column = 0; column < 16; ++column) {
        uint32_t *dst = fb + (x + column) * VBE_FB_STRIDE + (y >> 4);
        uint32_t word = plate_word(&pixels);
        uint32_t mask = (word | (word >> 1)) & 0x55555555u;

        mask |= mask << 1;
        dst[0] = (dst[0] & ~(mask << shift)) | (word << shift);
        if (shift) dst[1] = (dst[1] & ~(mask >> (32 - shift))) | (word >> (32 - shift));
    }
}

void menu_damage_arrow(uint32_t *fb, unsigned direction)
{
    static const uint16_t x[] = { 128, 358, 128, 10 };
    static const uint8_t y[] = { 2, 3, 11, 3 };
    const uint8_t *pixels = halo_damage_arrows[direction];
    int width = direction & 1 ? 16 : 128;
    int height_words = direction & 1 ? 8 : 1;
    int column, row;

    for (column = 0; column < width; ++column) {
        uint32_t *dst = fb + (x[direction] + column) * VBE_FB_STRIDE + y[direction];

        for (row = 0; row < height_words; ++row) {
            uint32_t word = plate_word(&pixels);
            uint32_t mask = (word | (word >> 1)) & 0x55555555u;

            mask |= mask << 1;
            dst[row] = (dst[row] & ~mask) | word;
        }
    }
}

static void draw_halo_catalog(uint32_t *fb)
{
    const halo_menu_map *entry = &halo_menu_maps[map_choice];

    menu_plate(fb, halo_menu_headers[1], 48, 1, 224, 2);
    menu_text(fb, 48, 55, host_setup ? "SYSTEM LINK" : "LOCAL GAME", 3);
    menu_text(fb, 48, 72, entry->title, 3);
    menu_text(fb, 48, 91, entry->pc ? "PC EXCLUSIVE" : "XBOX ORIGINAL", 3);
    menu_number(fb, 48, 111, map_choice + 1, 3);
    menu_text(fb, 67, 111, "/", 2);
    menu_number(fb, 78, 111, halo_menu_map_count, 2);
    if (entry->card) menu_plate(fb, entry->card, 232, 4, 96, 4);
    if (entry->arena < 0) {
        menu_text(fb, 48, 145, entry->card ? "PREVIEW ONLY" : "PREVIEW UNAVAILABLE", 3);
        menu_text(fb, 48, 158, entry->pack, 2);
    }
    menu_text(fb, 48, 175, entry->arena >= 0 ? "D-PAD MAP    A SELECT    B BACK" : "D-PAD MAP    B BACK", 2);
}

static void centered_text(uint32_t *fb, int y, const char *text, int shade)
{
    int length = 0;
    while (text[length]) ++length;
    menu_text(fb, (VBE_W - (length * 6 - 1)) / 2, y, text, shade);
}

static void menu_panel(uint32_t *fb, int x, int y, int width, int height)
{
    menu_rect(fb, x, y, width, height, 0);
    menu_rect(fb, x, y, width, 1, 2);
    menu_rect(fb, x, y + height - 1, width, 1, 2);
}

void menu_pause_draw(uint32_t *fb, int shift)
{
    static const char *const actions[] = { "RESUME GAME", "CHANGE SETTINGS", "CONTROLS", "LEAVE GAME" };
    static const char *const video_names[] = {
        "LOOK SENSITIVITY", "INVERT LOOK", "3D DEPTH", "WORLD RESOLUTION", "SKY RING"
    };
    int i;

    menu_x_shift = shift;
    menu_plate(fb, halo_pause_panel, 68, 2, 248, 9);
    if (pause_page == PAUSE_CONFIRM) {
        centered_text(fb, 55, "LEAVE GAME?", 3);
        centered_text(fb, 83, game.setup.humans == 2 ? "ENDS THE MATCH ON BOTH CONSOLES" : "RETURN TO MATCH SETUP", 3);
        centered_text(fb, 144, "A LEAVE    B CANCEL", 2);
    } else if (pause_page == PAUSE_CONTROLS) {
        centered_text(fb, 49, "CONTROLS", 3);
        menu_text(fb, 82, 68, "LEFT PAD MOVE     RIGHT PAD AIM", 3);
        menu_text(fb, 82, 82, "R FIRE            L THROW GRENADE", 3);
        menu_text(fb, 82, 96, "A JUMP            B RELOAD / USE", 3);
        menu_text(fb, 82, 110, "A+B MELEE         SELECT SWITCH", 3);
        menu_text(fb, 82, 124, "HOLD SELECT FOR RADIAL MENU", 3);
        centered_text(fb, 150, "B BACK    START RESUME", 2);
    } else if (pause_page == PAUSE_SETTINGS) {
        const char *values[] = {
            0, profile.invert ? "ON" : "OFF", profile.stereo ? "ON" : "OFF",
            profile.quality & VIDEO_FAST_WORLD ? "25%" : "50%",
            profile.quality & VIDEO_HIDE_RING ? "OFF" : "ON"
        };

        centered_text(fb, 49, "CHANGE SETTINGS", 3);
        for (i = 0; i < 5; ++i) {
            int y = 68 + i * 14;
            int shade = 3;

            if (pause_cursor == i) menu_text(fb, 82, y, ">", 3);
            menu_text(fb, 94, y, video_names[i], shade);
            if (values[i]) menu_text(fb, 226, y, values[i], shade);
            else menu_number(fb, 226, y, profile.sensitivity, shade);
        }
        centered_text(fb, 150, "LEFT / RIGHT CHANGE    B BACK", 2);
    } else {
        for (i = 0; i < 4; ++i) {
            int y = 59 + i * 18;

            if (pause_cursor == i) menu_text(fb, 95, y, ">", 3);
            menu_text(fb, 107, y, actions[i], 3);
        }
        centered_text(fb, 150, "A SELECT    START RESUME", 2);
    }
}

void menu_result_draw(uint32_t *fb, int player, int linked, int lost, int ready, int shift)
{
    int i;

    menu_x_shift = shift;
    draw_plate(fb, halo_carnage_panel, 0, 0, VBE_W, VBE_H / 16);
    if (lost && !game.over) {
        centered_text(fb, 71, "CONNECTION LOST", 3);
        centered_text(fb, 96, "CHECK THE LINK CABLE AND REJOIN", 2);
        centered_text(fb, 194, "A / B BACK TO LOBBY", 3);
        return;
    }
    centered_text(fb, 49, world_arena_title(game.setup.arena), 3);
    centered_text(fb, 62, rule_title(game.setup.rule, game.setup.free_for_all), 2);
    if (game.setup.free_for_all) {
        centered_text(fb, 76, game.winner == player ? "YOU WIN" : "WINNER", 3);
        centered_text(fb, 93, hud_player_name(game.winner), 3);
    } else {
        centered_text(fb, 76, game.winner == game.actors[player].team ? "YOUR TEAM WINS" : "YOUR TEAM LOSES", 3);
        menu_text(fb, 45, 93, "RED TEAM", 2);
        menu_number(fb, 99, 93, game.team_score[0], 3);
        menu_text(fb, 229, 93, "BLUE TEAM", 2);
        menu_number(fb, 288, 93, game.team_score[1], 3);
    }
    menu_text(fb, 29, 114, "PLAYER", 2);
    menu_text(fb, 96, 114, game.setup.free_for_all ? "RANK" : "TEAM", 2);
    menu_text(fb, 140, 114, "KILLS", 2);
    menu_text(fb, 180, 114, "ASSISTS", 2);
    menu_text(fb, 232, 114, "DEATHS", 2);
    menu_text(fb, 279, 114, "SUICIDES", 2);
    menu_text(fb, 334, 114, "SCORE", 2);
    for (i = 0; i < MAX_ACTORS; ++i) {
        const actor *a = &game.actors[i];
        int y = 128 + i * 13;
        int shade = i == player ? 3 : 2;

        if (a->team >= 2) continue;
        menu_text(fb, 29, y, hud_player_name(i), shade);
        if (game.setup.free_for_all) menu_number(fb, 96, y, hud_player_place(a), shade);
        else menu_text(fb, 96, y, a->team ? "BLUE" : "RED", shade);
        menu_number(fb, 140, y, a->kills, shade);
        menu_number(fb, 180, y, a->assists, shade);
        menu_number(fb, 232, y, a->deaths, shade);
        menu_number(fb, 279, y, a->suicides, shade);
        menu_number(fb, 334, y, hud_player_score(a), shade);
    }
    if (lost) centered_text(fb, 194, "LINK LOST    A / B BACK TO LOBBY", 3);
    else if (linked && (ready & 1)) centered_text(fb, 194, "WAITING FOR PARTNER    B LOBBY", 3);
    else if (linked && (ready & 2)) centered_text(fb, 194, "PARTNER READY    A REMATCH    B LOBBY", 3);
    else centered_text(fb, 194, linked ? "A PLAY AGAIN    B LOBBY" : "A PLAY AGAIN    B MATCH SETUP", 3);
}

static void draw_rules(uint32_t *fb)
{
    static const char *const instructions[RULE_PICKER_COUNT] = {
        "ELIMINATE ENEMY PLAYERS TO SCORE",
        "TAKE THE ENEMY FLAG BACK TO YOUR BASE",
        "HOLD THE HILL TO SCORE TIME",
        "HOLD THE SKULL TO SCORE TIME",
        "RACE THROUGH THE CHECKPOINTS",
        "EVERY PLAYER FOR THEMSELVES"
    };
    unsigned i;

    menu_plate(fb, halo_menu_headers[2], 48, 1, 224, 2);
    centered_text(fb, 51, world_arena_title(arena_choice), 2);
    for (i = 0; i < RULE_PICKER_COUNT; ++i) {
        int x = 14 + i * 60;
        int selected = i == cursor;
        int enabled = world_supports_rule(arena_choice, rule_order[i]);

        if (selected) menu_rect(fb, x - 2, 62, 60, 52, 3);
        if (enabled) menu_plate(fb, halo_rule_icons[rule_order[i]], x, 4, 56, 3);
        else menu_text(fb, x + 17, 84, "N/A", 2);
        if (i == 0 || i == RULE_PICKER_SOLO_SLAYER)
            menu_text(fb, x + 16, 123, i == 0 ? "TEAM" : "SOLO", selected ? 3 : 2);
    }
    centered_text(fb, 155, rule_title(rule_order[cursor], cursor == RULE_PICKER_SOLO_SLAYER), 3);
    centered_text(fb, 172, instructions[cursor], 2);
    centered_text(fb, 193, "A SELECT    B BACK", 2);
}

static void draw_profile_name(uint32_t *fb)
{
    static const char *const actions[] = { "DONE", "SPACE", "CLEAR", "CANCEL", "DELETE" };
    unsigned r, c;

    menu_panel(fb, 30, 22, 324, 179);
    menu_plate(fb, halo_keyboard_panel, 72, 4, 240, 7);
    centered_text(fb, 36, "PROFILE NAME", 3);
    menu_rect(fb, 137, 52, 110, 15, 0);
    centered_text(fb, 56, profile_draft[0] ? profile_draft : "PLAYER", 3);
    for (r = 0; r < 4; ++r) {
        for (c = 0; c < 11; ++c) {
            int key = profile_keys[r][c];
            int active = r == cursor / 11 && key == profile_keys[r][cursor % 11];
            int x = c ? 118 + (c - 1) * 20 : 52;
            int y = 76 + r * 22;
            int width = !c ? 59 : key == PROFILE_BACKSPACE ? 78 : 18;
            char letter[2];
            const char *text;
            int n = 0;

            if (c && key == profile_keys[r][c - 1]) continue;
            if (key < 0) text = actions[-key - 1];
            else {
                letter[0] = halo_keyboard_keys[key];
                letter[1] = 0;
                text = letter;
            }
            while (text[n]) ++n;
            menu_rect(fb, x, y, width, 16, active ? 3 : 1);
            menu_rect(fb, x + 1, y + 1, width - 2, 14, 0);
            menu_text(fb, x + (width - n * 6) / 2, y + 5, text, 3);
        }
    }
    centered_text(fb, 174, "D-PAD MOVE    A KEY", 3);
    centered_text(fb, 187, "START SAVE    B CANCEL", 3);
}

static void action_row(uint32_t *fb, unsigned index, const char *label)
{
    int y = 64 + index * 18;

    if (cursor == index) {
        menu_rect(fb, 56, y - 3, 274, 13, 1);
        menu_rect(fb, 56, y - 3, 2, 13, 3);
        menu_text(fb, 60, y, ">", 3);
    }
    menu_text(fb, 72, y, label, 3);
}
#endif

static void draw_page(uint32_t *fb)
{
    switch (page) {
    case PAGE_TITLE:
#ifdef HALO_IMPORT
        draw_title_subtitle(fb);
        menu_panel(fb, 145, 110, 94, 20);
        centered_text(fb, 117, "PRESS START", 3);
#else
        menu_text(fb, 165, 80, GAME_TITLE, 3);
        menu_rect(fb, 150, 92, 84, 1, 2);
        menu_text(fb, 138, 110, "PRESS A TO START", (game.tick >> 4) & 1 ? 3 : 2);
#endif
        break;
    case PAGE_MAIN:
#ifdef HALO_IMPORT
        draw_title_subtitle(fb);
        draw_main_items(fb);
        break;
    case PAGE_MULTIPLAYER:
        menu_panel(fb, 40, 14, 304, 176);
        menu_plate(fb, halo_menu_headers[0], 48, 1, 224, 2);
        action_row(fb, 0, "LOCAL GAME");
        action_row(fb, 1, "SYSTEM LINK PLAY");
        menu_text(fb, 72, 175, "A SELECT    B BACK", 2);
        break;
    case PAGE_SYSTEM:
        menu_panel(fb, 40, 14, 304, 176);
        menu_plate(fb, halo_menu_headers[3], 48, 1, 224, 2);
        action_row(fb, 0, "JOIN GAME");
        action_row(fb, 1, "CREATE GAME");
        menu_text(fb, 72, 112, cursor ? "CHOOSE THE MAP AND RULES" : "LOOK FOR A LINKED GAME", 2);
        menu_text(fb, 72, 136, "PROFILE", 2);
        menu_text(fb, 132, 136, profile.name[0] ? profile.name : "PLAYER", 3);
        menu_text(fb, 72, 175, "A SELECT    B BACK", 2);
        break;
    case PAGE_PROFILE_NAME:
        draw_profile_name(fb);
        break;
    case PAGE_RULE:
        menu_panel(fb, 8, 14, 368, 194);
        draw_rules(fb);
        break;
    case PAGE_MAP:
        menu_panel(fb, 40, 14, 304, 176);
        draw_halo_catalog(fb);
#else
        menu_text(fb, 165, 20, GAME_TITLE, 3);
        row(fb, 0, "LOCAL MATCH", 0, -1);
        row(fb, 1, "LINKED MATCH", 0, -1);
        row(fb, 2, "SETTINGS", 0, -1);
        row(fb, 3, "CREDITS", 0, -1);
#endif
        break;
    case PAGE_MATCH:
#ifdef HALO_IMPORT
        menu_panel(fb, 49, 12, 306, 204);
        menu_text(fb, 132, 20, host_setup ? "HOST MATCH SETUP" : "MULTIPLAYER SETUP", 3);
#else
        menu_text(fb, 150, 20, "LOCAL MATCH", 3);
#endif
        row(fb, 0, "MAP", world_arena_title(arena_choice), -1);
#ifdef HALO_IMPORT
        row(fb, 1, "GAME TYPE", rule_title(rule, free_for_all), -1);
        row(fb, 2, "BOTS", 0, host_setup ? 2 : bots);
#else
        row(fb, 1, "GAME TYPE", rule_names[rule], -1);
        row(fb, 2, "BOTS", 0, bots);
#endif
        row(fb, 3, "DIFFICULTY", difficulty_names[difficulty], -1);
#ifdef HALO_IMPORT
        if (rule == RULE_ZONE) row(fb, 4, "SECONDS TO WIN", 0, time_limits[king_limit_index]);
        else if (rule == RULE_ODDBALL) row(fb, 4, "SECONDS TO WIN", 0, time_limits[oddball_limit_index]);
        else if (rule == RULE_RACE) row(fb, 4, race_type == RACE_RALLY ? "CHECKPOINTS TO WIN" : "LAPS TO WIN",
                                      0, race_limits[race_type == RACE_RALLY ? rally_limit_index : race_limit_index]);
        else if (free_for_all) row(fb, 4, "KILLS TO WIN", 0, limits[slayer_limit_index]);
        else row(fb, 4, "SCORE LIMIT", 0, rule == RULE_BEACON ? ctf_limits[ctf_limit_index] : limits[limit_index]);
#else
        row(fb, 4, "SCORE LIMIT", 0, limits[limit_index]);
#endif
        row(fb, 5, "START WEAPONS", start_weapons == 1 ? "PISTOL" : "PISTOL / RIFLE", -1);
#ifdef HALO_IMPORT
        if (rule == RULE_BEACON) row(fb, 6, "FLAG HOME TO SCORE", flag_at_home ? "YES" : "NO", -1);
        else if (rule == RULE_ZONE) row(fb, 6, "HILL", moving_hill ? "CRAZY KING" : "FIXED", -1);
        else if (rule == RULE_RACE) row(fb, 6, "RACE TYPE", race_names[race_type], -1);
        else row(fb, 6, "VEHICLES", match_vehicle_selection(), -1);
#else
        row(fb, 6, "VEHICLES", use_vehicles ? "ON" : "OFF", -1);
#endif
#ifdef HALO_IMPORT
        row(fb, 7, "SANDBOX", sandbox && !host_setup ? "ON" : "OFF", -1);
        if (match_extra_vehicles()) row(fb, 8, "VEHICLES", match_vehicle_selection(), -1);
        if (match_selects_source()) row(fb, 8 + match_extra_vehicles(), "SOURCE RULES",
                                        source_rules == SOURCE_PC ? "PC" : "XBOX", -1);
        if (match_selects_respawn()) row(fb, 8 + match_extra_vehicles() + match_selects_source(),
                                        "VEHICLE RESPAWN (SEC)", vehicle_respawn ? 0 : "OFF",
                                        vehicle_respawn_seconds[vehicle_respawn]);
        row(fb, page_rows() - 1, host_setup ? "LINK LOBBY" : "START", 0, -1);
        menu_text(fb, 60, 204, host_setup ? "LEFT/RIGHT CHANGE   START LINK   B BACK" :
                  "LEFT/RIGHT CHANGE   START PLAY   B BACK", 2);
#else
        row(fb, 7, "SANDBOX", sandbox ? "ON" : "OFF", -1);
        row(fb, 8, "START", 0, -1);
#endif
        break;
    case PAGE_SETTINGS:
#ifdef HALO_IMPORT
        menu_panel(fb, 43, 14, 306, 186);
        menu_plate(fb, halo_menu_headers[4], 48, 1, 224, 2);
#else
        menu_text(fb, 165, 20, "SETTINGS", 3);
#endif
        row(fb, 0, "SENSITIVITY", 0, profile.sensitivity);
        row(fb, 1, "INVERT LOOK", profile.invert ? "ON" : "OFF", -1);
        row(fb, 2, "AIM ASSIST", assist_names[profile.aim_assist], -1);
        row(fb, 3, "3D DEPTH", profile.stereo ? "ON" : "OFF", -1);
#ifdef HALO_IMPORT
        row(fb, 4, "M6D FIRE MODE", profile.sidearm_auto ? "FULL AUTO" : "SINGLE SHOT", -1);
#else
        row(fb, 4, "SIDEARM", profile.sidearm_auto ? "AUTO" : "SEMI", -1);
#endif
        row(fb, 5, "MUSIC", profile.music ? "ON" : "OFF", -1);
#ifdef HALO_IMPORT
        row(fb, 6, "WORLD RESOLUTION", profile.quality & VIDEO_FAST_WORLD ? "25%" : "50%", -1);
        row(fb, 7, "SKY RING", profile.quality & VIDEO_HIDE_RING ? "OFF" : "ON", -1);
        row(fb, SETTING_CREDITS, "CREDITS", 0, -1);
        row(fb, SETTING_PROFILE, "PROFILE NAME", profile.name[0] ? profile.name : "PLAYER", -1);
        menu_text(fb, 60, 195, "LEFT / RIGHT CHANGE    A SELECT    B BACK", 2);
#endif
        break;
    case PAGE_CREDITS:
#ifdef HALO_IMPORT
        menu_panel(fb, 89, 33, 206, 129);
        centered_text(fb, 48, "CREDITS", 3);
        centered_text(fb, 76, "VIRTUAL BOY PORT BY", 3);
        menu_plate(fb, halo_credit_name, (VBE_W - 160) / 2, 6, 160, 2);
        centered_text(fb, 145, "B BACK", 2);
#else
        menu_text(fb, 165, 40, GAME_TITLE, 3);
        menu_text(fb, 84, 70, "ENGINE, GAME AND ART MADE FOR", 2);
        menu_text(fb, 84, 84, "THIS VIRTUAL BOY PROJECT", 2);
        menu_text(fb, 84, 112, "B TO GO BACK", 1);
#endif
        break;
    default:
#ifdef HALO_IMPORT
        menu_panel(fb, 46, 22, 292, 145);
        menu_text(fb, 60, 40, link_host ? "HOST SYSTEM LINK" : "JOIN SYSTEM LINK", 3);
        if (link_host) {
            menu_text(fb, 60, 68, world_arena_title(arena_choice), 3);
            menu_text(fb, 225, 68, rule_title(rule, free_for_all), 2);
            if (free_for_all) menu_text(fb, 60, 84, "2 HUMANS + 2 BOTS", 2);
            else {
                menu_text(fb, 60, 84, humans_together ? "2 HUMANS VS 2 BOTS" : "1 HUMAN AND 1 BOT PER TEAM", 2);
                menu_text(fb, 60, 100, "LEFT / RIGHT CHANGES TEAMS", 2);
            }
        } else {
            menu_text(fb, 60, 68, "USE THE SAME ROM BUILD AS THE HOST", 2);
            menu_text(fb, 60, 84, "HOST CHOOSES THE MAP AND RULES", 2);
        }
#else
        menu_text(fb, 132, 40, "SYSTEM LINK", 3);
#endif
        if (link_status > 0)
            menu_text(fb, 60, 122, "WAITING FOR LINK PARTNER", 3);
        else if (link_status < 0)
            menu_text(fb, 60, 122, "LINK FAILED. CHECK CABLE AND ROM.", 3);
        menu_text(fb, 60, 148, link_status > 0 ? "B CANCEL" : link_host ? "A HOST    B BACK" : "A JOIN    B BACK", 2);
#ifndef HALO_IMPORT
        menu_text(fb, 60, 170, "HOLD L WITH A TO HOST", 2);
#endif
        break;
    }
}

void menu_draw(uint32_t *left, uint32_t *right)
{
#ifdef HALO_IMPORT
    unsigned frame = 0;

    if (page == PAGE_TITLE || page == PAGE_MAIN) {
        unsigned last = halo_menu_animation_frames - 1;
        unsigned phase = (game.tick >> 3) % (2 * last);

        frame = 1 + (phase <= last ? phase : 2 * last - phase);
    }
    draw_plate(left, halo_menu_backgrounds[frame], 0, 0, VBE_W, VBE_H / 16);
    if (!profile.stereo) {
        menu_x_shift = 0;
        draw_page(left);
    }
    {
        int column, row;
        for (column = 0; column < VBE_W; ++column) {
            int base = column * VBE_FB_STRIDE;
            for (row = 0; row < VBE_H / 16; ++row) right[base + row] = left[base + row];
        }
    }
    if (profile.stereo) {
        menu_x_shift = 3;
        draw_page(left);
        menu_x_shift = -3;
        draw_page(right);
    }
#else
    draw_page(left);
    draw_page(right);
#endif
}
