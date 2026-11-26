/* The host clocks the cable. Both machines advance only on a complete packet. */
#include "game.h"

#ifdef HALO_IMPORT
#include "halo_link_id.h"
#define LINK_RULE_FLAG_LIMIT 128
#else
#define LINK_BUILD_ID 0x49524c02u
#define LINK_RULE_FLAG_LIMIT 8
#endif

static uint8_t linked, host, sequence;
static uint32_t last_packet;
#ifdef HALO_IMPORT
static char peer_name[HALO_PROFILE_NAME_BYTES];

const char *link_peer_name(void)
{
    return peer_name;
}
#endif

int link_active(void)
{
    return linked;
}

int link_player(void)
{
    return game.setup.humans == 2 && !host;
}

void link_setup(int is_host)
{
    plat_link_reset();
    host = (uint8_t)is_host;
    linked = sequence = 0;
#ifdef HALO_IMPORT
    peer_name[0] = 0;
#endif
}

void link_stop(void)
{
    linked = 0;
    plat_link_reset();
}

static int exchange(const uint8_t *out, uint8_t *in, int count, unsigned first_wait)
{
    int i;
    for (i = 0; i < count; ++i) {
        int result = plat_link_exchange(out[i], &in[i], host, i ? 20000 : first_wait);
        if (result != 1) return i ? -1 : result;
    }
    return 1;
}

static void put_u32(uint8_t *p, uint32_t word)
{
    unsigned i;
    for (i = 0; i < 4; ++i) p[i] = (uint8_t)(word >> (i * 8));
}

static uint32_t get_u32(const uint8_t *p)
{
    return (uint32_t)p[0] | ((uint32_t)p[1] << 8) |
        ((uint32_t)p[2] << 16) | ((uint32_t)p[3] << 24);
}

int link_handshake(match_setup *setup)
{
    uint8_t out[18] = {0x4c}, in[18];
    uint8_t ready, peer_ready;
    int result, valid;
    const uint8_t *rules;

    put_u32(out + 1, LINK_BUILD_ID);
    out[5] = host;
    if (host) {
        put_u32(out + 6, setup->seed);
        out[10] = setup->arena;
        out[11] = setup->rule;
        out[12] = setup->difficulty;
        out[13] = setup->score_limit;
        out[14] = setup->start_weapons;
        out[15] = setup->aim_assist;
        out[16] = !!setup->vehicles | (setup->sidearm_auto << 1) | (setup->flag_at_home << 2);
#ifdef HALO_IMPORT
        out[16] |= (setup->moving_hill << 3) | (setup->race_type << 4) |
            ((setup->source_rules == SOURCE_PC || world_default_source_rules(setup->arena) == SOURCE_PC) << 6);
#endif
        out[17] = setup->team_of[1] == 0;
#ifdef HALO_IMPORT
        out[17] |= setup->vehicle_respawn << 1;
        if (setup->vehicles == VEHICLES_SOURCE_DEFAULT) out[17] |= 16;
        if (setup->free_for_all) out[17] = (out[17] & ~1u) | 32u;
#endif
    }
    result = exchange(out, in, sizeof(out), 160);
    if (result != 1) {
        /* A powered-off peer pulls COMCNT low on byte 0: keep waiting cleanly. */
        if (result < 0 && host) {
            plat_link_reset();
            return 0;
        }
        return result;
    }
    rules = host ? out : in;
    valid = in[0] == 0x4c && get_u32(in + 1) == LINK_BUILD_ID && in[5] == (host ^ 1)
        && rules[10] < world_arena_count() && rules[11] < RULE_COUNT
        && rules[12] < 4 && rules[13] && rules[14] >= 1 && rules[14] <= 2
        && rules[15] <= 4 && rules[16] < LINK_RULE_FLAG_LIMIT;
#ifdef HALO_IMPORT
    if (valid) {
        unsigned edition = (rules[16] >> 6) & 1;

        valid = rules[17] < 64 && ((rules[17] >> 1) & 7) < VEHICLE_RESPAWN_CHOICES &&
            (!(rules[17] & 16) || (rules[16] & 1)) &&
            (!(rules[17] & 32) || (rules[11] == RULE_SLAYER && !(rules[17] & 1))) &&
            ((rules[16] >> 4) & 3) < RACE_TYPE_COUNT && world_supports_rule(rules[10], rules[11]) &&
            (edition == SOURCE_PC ? world_supports_pc_rules(rules[10]) : world_default_source_rules(rules[10]) == SOURCE_XBOX);
    }
#else
    valid = valid && rules[17] <= 1;
#endif
    ready = valid ? 0xac : 0;
    if (exchange(&ready, &peer_ready, 1, 20000) != 1 || !valid || peer_ready != 0xac) return -1;

#ifdef HALO_IMPORT
    {
        uint8_t name[HALO_PROFILE_NAME_BYTES];
        unsigned i;

        if (exchange((const uint8_t *)profile.name, name, sizeof name, 20000) != 1) return -1;
        if (menu_valid_profile_name((const char *)name))
            for (i = 0; i < sizeof name; ++i) peer_name[i] = (char)name[i];
    }
#endif
    setup->seed = get_u32(rules + 6);
    setup->arena = rules[10];
    setup->rule = rules[11];
    setup->difficulty = rules[12];
    setup->score_limit = rules[13];
    setup->start_weapons = rules[14];
    setup->aim_assist = rules[15];
    setup->vehicles = rules[16] & 1;
    setup->sidearm_auto = (rules[16] >> 1) & 1;
    setup->flag_at_home = (rules[16] >> 2) & 1;
#ifdef HALO_IMPORT
    setup->moving_hill = (rules[16] >> 3) & 1;
    setup->race_type = (rules[16] >> 4) & 3;
    setup->source_rules = (rules[16] >> 6) & 1;
    setup->vehicle_respawn = (rules[17] >> 1) & 7;
    setup->free_for_all = (rules[17] >> 5) & 1;
    if (rules[17] & 16) setup->vehicles = VEHICLES_SOURCE_DEFAULT;
#endif
    setup->sandbox = 0;
    setup->humans = setup->bots = 2;
    setup->team_of[0] = 0;
    setup->team_of[1] = (rules[17] & 1) ? 0 : 1;
    setup->team_of[2] = (rules[17] & 1) ? 1 : 0;
    setup->team_of[3] = 1;
    linked = 1;
    last_packet = plat_ticks();
    return 1;
}

static uint8_t check(const uint8_t *packet)
{
    unsigned i;
    uint8_t value = 0xa7;
    for (i = 0; i < 6; ++i) {
        value = (uint8_t)((value << 1) | (value >> 7));
        value ^= packet[i];
    }
    return value;
}

int link_exchange(const actor_cmd *mine, actor_cmd *theirs)
{
    uint8_t out[7], in[7];
    uint8_t ready, peer_ready;
    int result, valid;

    out[0] = sequence;
    out[1] = (uint8_t)((mine->forward + 1) | ((mine->strafe + 1) << 2));
    out[2] = (uint8_t)mine->turn;
    out[3] = (uint8_t)mine->look;
    out[4] = (uint8_t)mine->buttons;
    out[5] = (uint8_t)(mine->buttons >> 8);
    out[6] = check(out);
    {
        int attempt;

        for (attempt = 0; attempt < 3; ++attempt) {
            result = exchange(out, in, sizeof(out), attempt ? 20000 : 800);
            if (result != 1)
                return result < 0 || ((plat_ticks() - last_packet) & 0xFFFFu) >= 30000 ? -1 : 0;
            valid = in[0] == sequence && in[6] == check(in) && (in[1] & 3) <= 2 && (in[1] >> 2) <= 2
                && (int8_t)in[2] >= -10 && (int8_t)in[2] <= 10
                && (int8_t)in[3] >= -10 && (int8_t)in[3] <= 10;
            ready = valid ? 0xac : 0;
            if (exchange(&ready, &peer_ready, 1, 20000) != 1) return -1;
            if (valid && peer_ready == 0xac) break;
            if (attempt == 2) return -1;
        }
    }
    ++sequence;
    last_packet = plat_ticks();
    theirs->forward = (int8_t)((in[1] & 3) - 1);
    theirs->strafe = (int8_t)((in[1] >> 2) - 1);
    theirs->turn = (int8_t)in[2];
    theirs->look = (int8_t)in[3];
    theirs->buttons = (uint16_t)(in[4] | (in[5] << 8));
    return 1;
}
