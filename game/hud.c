/* On-screen information, drawn straight into a framebuffer column by column. */
#include "game.h"
#ifdef HALO_IMPORT
#include "halo_needler.h"
#endif

#define STRIDE VBE_FB_STRIDE

/* Replaces up to 16 rows of one column, clipped to the visible framebuffer. */
static void put_rows(uint32_t *fb, int x, int y, uint32_t bits, uint32_t mask)
{
    uint32_t *col;
    int w, shift;

    if ((unsigned)x >= VBE_W || y <= -16 || y >= VBE_H) return;
    if (y < 0) {
        shift = -y * 2;
        bits >>= shift;
        mask >>= shift;
        y = 0;
    } else if (y > VBE_H - 16) {
        mask &= (1u << ((VBE_H - y) * 2)) - 1u;
        bits &= mask;
    }

    col = fb + x * STRIDE;
    w = y >> 4;
    shift = (y & 15) * 2;
    col[w] = (col[w] & ~(mask << shift)) | (bits << shift);
    if (shift) {
        uint32_t spill = mask >> (32 - shift);

        if (spill) col[w + 1] = (col[w + 1] & ~spill) | (bits >> (32 - shift));
    }
}

void hud_rect(uint32_t *fb, int x, int y, int w, int h, int shade)
{
    uint32_t row = (uint32_t)shade * 0x55555555u;
    int i;

    for (i = 0; i < w; i++) {
        int done = 0;

        while (done < h) {
            int n = h - done > 16 ? 16 : h - done;
            uint32_t mask = n == 16 ? 0xFFFFFFFFu : (1u << (n * 2)) - 1u;

            put_rows(fb, x + i, y + done, row & mask, mask);
            done += n;
        }
    }
}

static void glyph(uint32_t *fb, int x, int y, int ch, int shade)
{
    const uint8_t *g;
    int c;

    if (ch >= 'a' && ch <= 'z') {
        ch -= 32;
    }
    if (ch < 32 || ch > 95) {
        return;
    }
    g = &art_font[(ch - 32) * 5];
    for (c = 0; c < 5; c++) {
        uint32_t bits = 0;
        uint32_t lines = g[c];
        int r;

        for (r = 0; r < 7; r++) {
            if (lines & (1u << r)) {
                bits |= (uint32_t)shade << (r * 2);
            }
        }
        put_rows(fb, x + c, y, bits, 0x3FFFu);
    }
    put_rows(fb, x + 5, y, 0, 0x3FFFu);
}

void hud_text(uint32_t *fb, int x, int y, const char *text, int shade)
{
    const char *end = text;

    while (*end) {
        end++;
    }
    hud_rect(fb, x - 1, y - 1, (int)(end - text) * 6 + 1, 9, 0);
    while (*text) {
        glyph(fb, x, y, *text++, shade);
        x += 6;
    }
}

void hud_number(uint32_t *fb, int x, int y, int value, int shade)
{
    char buffer[12];
    int at = sizeof(buffer) - 1;
    unsigned magnitude = value < 0 ? 0u - (unsigned)value : (unsigned)value;

    buffer[at] = 0;
    do {
        buffer[--at] = (char)('0' + magnitude % 10);
        magnitude /= 10;
    } while (magnitude);
    if (value < 0) buffer[--at] = '-';
    hud_text(fb, x, y, &buffer[at], shade);
}

#ifdef HALO_IMPORT
const char *hud_player_name(int index)
{
    static const char *const labels[] = { "PLAYER 1", "PLAYER 2", "BOT 1", "BOT 2", "BOT 3" };

    if (index < game.setup.humans) {
        const char *name = index == link_player() ? profile.name : link_peer_name();

        if (name[0]) return name;
    }
    return labels[index < game.setup.humans ? index : 2 + index - game.setup.humans];
}

static int hud_player_rank_score(const actor *a)
{
    return game.setup.rule == RULE_SLAYER && !game.setup.free_for_all ? a->kills : a->score;
}

int hud_player_place(const actor *a)
{
    int i, rank = 1;
    int score = hud_player_rank_score(a);

    for (i = 0; i < MAX_ACTORS; ++i) {
        const actor *other = &game.actors[i];

        if (other->team < 2 && hud_player_rank_score(other) > score) ++rank;
    }
    return rank;
}

int hud_player_score(const actor *a)
{
    int score = hud_player_rank_score(a);

    if (game.setup.rule == RULE_ZONE || game.setup.rule == RULE_ODDBALL)
        score /= TICK_HZ;
    return score;
}

static char *hud_append(char *dst, const char *source)
{
    while (*source) *dst++ = *source++;
    return dst;
}

static void visor_death_notice(uint32_t *fb, int player, int depth)
{
    char text[42], *at = text;
    int victim = game.last_death_victim, attacker = game.last_death_attacker;

    if (!game.last_death_tick || game.tick - game.last_death_tick >= 3 * TICK_HZ) return;
    if (attacker == player && victim != player) {
        at = hud_append(at, game_allies(&game.actors[attacker], &game.actors[victim]) ?
                        "YOU BETRAYED " : "YOU KILLED ");
        at = hud_append(at, hud_player_name(victim));
    } else {
        at = hud_append(at, hud_player_name(victim));
        if (attacker == victim)
            at = hud_append(at, " COMMITTED SUICIDE");
        else if (attacker < 0)
            at = hud_append(at, " DIED");
        else {
            at = hud_append(at, game_allies(&game.actors[attacker], &game.actors[victim]) ?
                            " WAS BETRAYED BY " : " WAS KILLED BY ");
            at = hud_append(at, hud_player_name(attacker));
        }
    }
    *at = 0;
    hud_text(fb, 12 + depth, 82, text, 3);
}
#endif

#ifdef HALO_IMPORT
static unsigned gun_coverage;

static inline void blend_gun_word(uint32_t *word, uint32_t pixels)
{
    /* Zero is transparent. Expand each nonzero shade to its two mask bits. */
    uint32_t mask = (pixels | (pixels >> 1)) & 0x55555555u;
    *word = (*word & ~(mask | (mask << 1))) | pixels;
}
#endif

/* First-person weapon columns are stored as sparse framebuffer words. */
static void draw_gun(uint32_t *fb, const uint32_t *gun, int dx, unsigned drop_words)
{
    uint32_t columns = *gun++;
    uint32_t i;

    for (i = 0; i < columns; i++) {
        uint32_t head = *gun++;
#ifdef HALO_IMPORT
        const uint16_t *column = halo_gun_columns + (head >> 9);
        uint32_t occupied = *column++;
        unsigned row = drop_words;
        int x = (int)(head & 0x1FFu) + dx;
        static const uint32_t dither[5][2] = {
            {0, 0}, {0x33333333u, 0}, {0x33333333u, 0xCCCCCCCCu},
            {0xFFFFFFFFu, 0xCCCCCCCCu}, {0xFFFFFFFFu, 0xFFFFFFFFu}
        };
        uint32_t coverage = dither[gun_coverage][head & 1u];

        if ((unsigned)x >= VBE_W) continue;
        for (; occupied; occupied >>= 1, ++row) {
            if (occupied & 1u) {
                unsigned index = *column++;
                if (row < VBE_H / 16) {
                    blend_gun_word(fb + x * STRIDE + row, halo_gun_pixel_words[index] & coverage);
                }
            }
        }
#else
        int x = (int)(head & 0xFFFFu) + dx;
        uint32_t count = head >> 16;
        uint32_t k;

        if (x < 0 || x >= VBE_W) {
            gun += count * 3;
            continue;
        }
        for (k = 0; k < count; k++) {
            unsigned row = gun[0] + drop_words;

            if (row < VBE_H / 16) {
                uint32_t *word = fb + x * STRIDE + row;
                *word = (*word & ~gun[2]) | gun[1];
            }
            gun += 3;
        }
#endif
    }
}

#ifndef HALO_IMPORT
static void draw_radar(uint32_t *fb, const actor *me, int x, int y)
{
    int32_t yaw = me->yaw16 >> 4;
    fx sy = vbe_sin_q16(yaw), cy = vbe_sin_q16(yaw + 256);
    int i;

    hud_rect(fb, x, y, 33, 1, 1);
    hud_rect(fb, x, y + 32, 33, 1, 1);
    hud_rect(fb, x, y, 1, 33, 1);
    hud_rect(fb, x + 32, y, 1, 33, 1);
    hud_rect(fb, x + 16, y + 16, 1, 1, 3);
    for (i = 0; i < MAX_ACTORS; i++) {
        const actor *o = &game.actors[i];
        fx dx, dz, rx, rz;
        int px, pz;

        if (o == me || !o->alive || o->team >= 2) {
            continue;
        }
        dx = o->x - me->x;
        dz = o->z - me->z;
        if (fx_dist2d(dx, dz) > (24 << 16)) {
            continue;   /* short range only */
        }
        rx = FX_MUL(dx, cy) - FX_MUL(dz, sy);
        rz = FX_MUL(dx, sy) + FX_MUL(dz, cy);
        px = x + 16 + (int)(rx >> 16) * 2 / 3;
        pz = y + 16 - (int)(rz >> 16) * 2 / 3;
        hud_rect(fb, px - 1, pz - 1, 3, 3, o->team == me->team ? 1 : 3);
    }
}
#endif

static void crosshair(uint32_t *fb, int x, int y, int shade)
{
    hud_rect(fb, x - 6, y, 4, 1, shade);
    hud_rect(fb, x + 3, y, 4, 1, shade);
    hud_rect(fb, x, y - 6, 1, 4, shade);
    hud_rect(fb, x, y + 3, 1, 4, shade);
}

#ifdef HALO_IMPORT
typedef struct {
    uint8_t w, h;
    const uint32_t *pixels;
    const uint32_t *mask;
} visor_sprite;

typedef struct {
    int16_t x, y;
    visor_sprite image;
} visor_scope;

#include "halo_visor.h"

static void visor_draw(uint32_t *fb, int x, int y, const visor_sprite *sprite)
{
    const uint32_t *data = sprite->pixels;
    const uint32_t *coverage = sprite->mask;
    int col, row;

    for (col = 0; col < sprite->w; ++col) {
        for (row = 0; row < sprite->h; row += 16) {
            uint32_t pixels = *data++;
            uint32_t mask = (pixels | (pixels >> 1)) & 0x55555555u;

            mask = coverage ? *coverage++ : mask | (mask << 1);
            if (mask) put_rows(fb, x + col, y + row, pixels, mask);
        }
    }
}

enum { TRACKER_HISTORY = 8 };
typedef struct {
    int8_t x, z;
    uint8_t kind;
} tracker_contact;

static tracker_contact tracker[TRACKER_HISTORY][MAX_ACTORS];
static uint8_t tracker_cursor;

void hud_tracker_reset(void)
{
    unsigned i, j;

    for (i = 0; i < TRACKER_HISTORY; ++i)
        for (j = 0; j < MAX_ACTORS; ++j)
            tracker[i][j].kind = 0;
    tracker_cursor = 0;
}

void hud_tracker_tick(int player)
{
    const actor *me = &game.actors[player];
    int scan = game.tick == 1 || (2 * game.tick) % TICK_HZ <= 1;
    unsigned next = (tracker_cursor + 1) & (TRACKER_HISTORY - 1);
    int i;

    for (i = 0; i < MAX_ACTORS; ++i) {
        tracker_contact *contact = &tracker[next][i];
        const actor *a = &game.actors[i];
        fx dx, dz, vx, vy, vz;

        if (!scan) {
            *contact = tracker[tracker_cursor][i];
            continue;
        }
        contact->kind = 0;
        if (a == me || !a->alive || a->team >= 2) continue;
        vx = a->vehicle >= 0 ? game.vehicles[a->vehicle].vx : a->vx;
        vy = a->vehicle >= 0 ? game.vehicles[a->vehicle].vy : a->vy;
        vz = a->vehicle >= 0 ? game.vehicles[a->vehicle].vz : a->vz;
        if (!(a->last_buttons & CMD_FIRE) && !a->throw_ticks &&
            (int64_t)vx * vx + (int64_t)vy * vy + (int64_t)vz * vz < HALO_TRACKER_SPEED_SQUARED) continue;
        dx = a->x - me->x;
        dz = a->z - me->z;
        if (dx <= -HALO_TRACKER_RANGE || dx >= HALO_TRACKER_RANGE ||
            dz <= -HALO_TRACKER_RANGE || dz >= HALO_TRACKER_RANGE ||
            fx_dist2d(dx, dz) >= HALO_TRACKER_RANGE) continue;
        contact->x = (int8_t)((dx >> 8) * 127 / (HALO_TRACKER_RANGE >> 8));
        contact->z = (int8_t)((dz >> 8) * 127 / (HALO_TRACKER_RANGE >> 8));
        contact->kind = game_allies(a, me) ? 1 : 2;
    }
    tracker_cursor = (uint8_t)next;
}

static void visor_tracker(uint32_t *fb, const actor *me, int x, int y)
{
    int32_t yaw = me->yaw16 >> 4;
    fx sy = vbe_sin_q16(yaw), cy = vbe_sin_q16(yaw + 256);
    int age, i;

    visor_draw(fb, x, y, &visor_motion_tracker);
    visor_draw(fb, x + 14, y + 14, &visor_tracker_player);
    for (age = TRACKER_HISTORY - 1; age >= 0; --age) {
        unsigned frame = (tracker_cursor - age) & (TRACKER_HISTORY - 1);

        for (i = 0; i < MAX_ACTORS; ++i) {
            const tracker_contact *c = &tracker[frame][i];
            int dx, dy;

            if (!c->kind) continue;
            if (age && c->kind == tracker[tracker_cursor][i].kind &&
                c->x == tracker[tracker_cursor][i].x && c->z == tracker[tracker_cursor][i].z) continue;
            dx = (c->x * cy - c->z * sy) * 13 / (127 * FX_ONE);
            dy = (c->x * sy + c->z * cy) * 13 / (127 * FX_ONE);
            if (!age) {
                visor_draw(fb, x + 14 + dx, y + 14 - dy,
                           c->kind == 1 ? &visor_blip_friend : &visor_blip_enemy);
            } else if (age < 6) {
                int radius = 1 + (age > 2);
                int shade = age < 3 ? 2 : 1;
                int px = x + 15 + dx, py = y + 15 - dy;

                hud_rect(fb, px - radius, py, 2 * radius + 1, 1, shade);
                hud_rect(fb, px, py - radius, 1, 2 * radius + 1, shade);
            }
        }
    }
}

static void visor_vitals(uint32_t *fb, const actor *me, int x)
{
    int shield = me->shield, health = me->health, i;
    int extra = shield - SHIELD_MAX * 16;

    hud_rect(fb, x - 2, 7, 68, 25, 0);
    visor_draw(fb, x, 13, &visor_shield_left);
    visor_draw(fb, x + 56, 13, &visor_shield_right);
    visor_draw(fb, x, 22, &visor_health_left);
    visor_draw(fb, x + 56, 22, &visor_health_right);
    for (i = 0; i < 6; ++i) {
        int sx = x + 8 + i * 8;

        visor_draw(fb, sx, 13, shield * 6 > (2 * i + 1) * SHIELD_MAX * 8 ?
                   &visor_shield_full : &visor_shield_empty);
        visor_draw(fb, sx, 22, health * 6 > (2 * i + 1) * HEALTH_MAX * 8 ?
                   &visor_health_full : &visor_health_empty);
    }
    if (extra > 0) {
        int first = extra > SHIELD_MAX * 16 ? SHIELD_MAX * 16 : extra;

        hud_rect(fb, x + 2, 11, (first * 60 + SHIELD_MAX * 16 - 1) / (SHIELD_MAX * 16), 1, 2);
        if (extra > first)
            hud_rect(fb, x + 2, 8, ((extra - first) * 60 + SHIELD_MAX * 16 - 1) /
                     (SHIELD_MAX * 16), 2, 3);
    } else if (shield <= 0 && (game.tick & 4)) {
        hud_rect(fb, x + 2, 11, 60, 1, 3);
    }
    if (shield <= 0) hud_text(fb, x - 2, 33, "SHIELDS DOWN", 3);
    else if (extra > 0) hud_text(fb, x - 2, 33, "OVERSHIELD", 3);
}

#ifdef HALO_LOW_BATTERY_WARNINGS
/* Local presentation state, shared by the two eyes; no match-state mutation. */
static uint32_t battery_warning_at;
static uint8_t battery_warning_key = UINT8_MAX;

static void draw_low_battery_warning(uint32_t *fb, const actor *me, int weapon, int center)
{
    unsigned key = (unsigned)(me - game.actors) * 64 + weapon * 2 + me->slot;
    unsigned period = visor_low_battery[weapon].period;
    unsigned length = visor_low_battery[weapon].length;
    unsigned cycle, phase, shade;
    unsigned battery = me->clip[me->slot];

    if (!me->alive || !period || !battery || battery > visor_low_battery[weapon].cutoff * 10u) {
        battery_warning_key = UINT8_MAX;
        return;
    }
    if (battery_warning_key != key || game.tick < battery_warning_at) {
        battery_warning_key = (uint8_t)key;
        battery_warning_at = game.tick;
    }
    /* Authored seconds are quantized to 1/400 s, exact for these source tags. */
    phase = (((game.tick - battery_warning_at) % period) * 400u / TICK_HZ) % period;
    cycle = visor_low_battery[weapon].delay + length;
    if (phase >= cycle * visor_low_battery[weapon].count) return;
    if (!battery_warning_at) shade = 3; /* Source time-zero color special case. */
    else {
        phase %= cycle;
        if (phase >= length) return;
        /* Original flash curve sqrt((1-cos(2*pi*t/length))/2) on [0,length). */
        shade = ((unsigned)vbe_sin_q16(phase * 512u / length) * 3u + 32768u) >> 16;
    }
    if (shade)
        visor_draw(fb, center + visor_low_battery[weapon].x, 112 + visor_low_battery[weapon].y,
                   &visor_low_battery[weapon].shades[shade - 1]);
}
#endif

static int weapon_heat(const actor *me, const halo_weapon_rule *rule)
{
    int slot = me->slot;
    int vent = me->heat_lock[slot];

    return vent ? vent * 1600 / rule->vent_ticks : me->heat[slot];
}

static void visor_rider_health(uint32_t *fb, const actor *me, int depth)
{
    const vehicle *v;
    int seat, y = 48;

    if (me->vehicle < 0 || me->seat != SEAT_DRIVER) return;
    v = &game.vehicles[me->vehicle];
    if (v->kind != HALO_V_WARTHOG && v->kind != HALO_V_ROCKET_HOG) return;
    for (seat = SEAT_GUNNER; seat <= SEAT_PASSENGER; ++seat) {
        int index = v->seat[seat], i;
        int x = 274 + depth;
        const actor *rider;

        if (index < 0 || index >= MAX_ACTORS) continue;
        rider = &game.actors[index];
        if (!rider->alive) continue;
        hud_rect(fb, x - 2, y - 2, 100, 13, 0);
        hud_text(fb, x, y, seat == SEAT_GUNNER ? "GUNNER" : "PASSENGER", 3);
        for (i = 0; i < 4; ++i) {
            int filled = rider->health * 4 > (2 * i + 1) * HEALTH_MAX * 8;

            visor_draw(fb, x + 58 + i * 8, y, filled ? &visor_health_full : &visor_health_empty);
        }
        y += 14;
    }
}

static void visor_equipment(uint32_t *fb, const actor *me, int weapon, int x, int mid)
{
    int slot = me->slot, i;

#ifdef HALO_LOW_BATTERY_WARNINGS
    if (!me->alive || me->carrying >= 0 || weapon < 0 ||
        (me->vehicle >= 0 && !vehicle_has_personal_weapon(me)))
        battery_warning_key = UINT8_MAX;
#endif
    if (me->vehicle >= 0 && !vehicle_has_personal_weapon(me)) {
        const vehicle *v = &game.vehicles[me->vehicle];

        hud_text(fb, x, 9, vehicles[v->kind].name, 3);
        if (v->kind == HALO_V_BANSHEE) {
            hud_text(fb, x, 20, v->cool ? "FUEL ROD CHAMBERING" : "FUEL ROD READY", 3);
            hud_text(fb, x, 31, "R PLASMA  L FUEL  B EXIT", 2);
            return;
        }
        if (v->kind == HALO_V_SCORPION) {
            hud_text(fb, x, 20, v->cool ? "CANNON CHAMBERING" : "CANNON READY", 3);
            hud_text(fb, x, 31, "R CANNON  L COAX  B EXIT", 2);
            return;
        }
        if (v->kind == HALO_V_GUN_TURRET || v->kind == HALO_V_GHOST) {
            hud_text(fb, x, 20, v->kind == HALO_V_GHOST ? "DRIVER" : "GUNNER", 3);
            hud_text(fb, x, 31, "R FIRE  B EXIT", 2);
            return;
        }
        hud_text(fb, x, 20, me->seat ? "GUNNER" : "DRIVER", 3);
        hud_text(fb, x, 31, "SELECT SEAT  B EXIT", 2);
        if (me->seat == 1 && v->kind == HALO_V_ROCKET_HOG) {
            if (v->fired == HALO_HOG_ROUNDS)
                hud_text(fb, x + 45, 20, "CHAMBERING", 2);
            else
                hud_number(fb, x + 45, 20, HALO_HOG_ROUNDS - v->fired, 3);
        }
        return;
    }
    hud_rect(fb, x - 2, 7, 114, 36, 0);
    if (me->carrying >= 0) {
        hud_text(fb, x, 10, me->carrying == CARRY_ODDBALL ? "SKULL" : "FLAG", 3);
    } else if (weapon >= 0) {
        const halo_weapon_rule *rule = &halo_weapon_rules[weapon];
        const weapon_def *w = &weapons[weapon];
        int clip = me->clip[slot];

        visor_draw(fb, x, 9, &visor_weapons[weapon]);
        if (rule->vent_ticks) {
            int charge = weapon == HALO_W_PLASMA_PISTOL ? me->charge : 0;
            int vent = me->heat_lock[slot];
            int meter = charge ? charge * 1600 / HALO_PP_CHARGE : weapon_heat(me, rule);

            if (rule->cost) {
                hud_number(fb, x + 39, 10, (clip + 9) / 10, 3);
                hud_text(fb, x + 59, 10, "%", 3);
            }
            for (i = 0; i < 12; ++i)
                hud_rect(fb, x + i * 5, 21, 4, 2, meter * 12 > i * 1600 ? 3 : 1);
            if (vent) hud_text(fb, x + 65, 19, "VENTING", 3);
            else if (charge) hud_text(fb, x + 65, 19, charge >= HALO_PP_CHARGE ? "CHARGED" : "CHARGING", 3);
        } else {
            hud_number(fb, x + 39, 10, clip, 3);
            hud_text(fb, x + 57, 10, "/", 2);
            hud_number(fb, x + 65, 10, me->reserve[slot], 3);
            for (i = 0; i < 12; ++i)
                hud_rect(fb, x + i * 5, 21, 4, 2, clip * 12 > i * w->magazine ? 3 : 1);
            if (weapon == HALO_W_PISTOL)
                hud_text(fb, x + 65, 19, game.setup.sidearm_auto ? "AUTO" : "SEMI", 2);
        }
        if (me->reload) hud_text(fb, mid - 18, 126, "RELOAD", 3);
    }
    visor_draw(fb, x, 29, &visor_grenade_frag);
    visor_draw(fb, x + 29, 29, &visor_grenade_plasma);
    hud_number(fb, x + 10, 30, me->grenades[0], 3);
    hud_number(fb, x + 39, 30, me->grenades[1], 3);
    hud_rect(fb, x + (me->gren_type ? 29 : 0), 39, 16, 1, 3);
}

static void draw_visor(uint32_t *fb, const actor *me, int weapon, int depth, int aim)
{
    static const char *const places[] = { "1ST PLACE", "2ND PLACE", "3RD PLACE", "4TH PLACE" };
    int mid = 192 + depth;
    int score_x = 280 + depth;
    int score_y = 194;
    const char *score_units = game.setup.rule == RULE_ODDBALL || game.setup.rule == RULE_ZONE ?
        "SEC" : game.setup.rule == RULE_BEACON ? "CAP" :
        game.setup.rule == RULE_RACE ? (game.setup.race_type == RACE_RALLY ? "CHK" : "LAP") : "PTS";

    visor_vitals(fb, me, 306 + depth);
    visor_rider_health(fb, me, depth);
    visor_equipment(fb, me, weapon, 12 + depth, mid);
    visor_tracker(fb, me, 12 + depth, 171);
    if (vehicle_has_personal_weapon(me)) {
        hud_rect(fb, mid - 60, 7, 120, 25, 0);
        hud_text(fb, mid - 27, 10, "PASSENGER", 3);
        hud_text(fb, mid - 57, 21, "SELECT SEAT  B EXIT", 2);
    }
    hud_rect(fb, score_x - 4, score_y - 12, 93, 23, 0);
    if (game.setup.free_for_all) {
        hud_text(fb, score_x, score_y - 10, places[hud_player_place(me) - 1], 3);
        hud_text(fb, score_x, score_y, "SCORE", 2);
        hud_number(fb, score_x + 36, score_y, me->score, 3);
        hud_text(fb, score_x + 60, score_y, "/", 2);
        hud_number(fb, score_x + 70, score_y, game.setup.score_limit, 3);
    } else {
        hud_text(fb, score_x, score_y - 10, me->team == 0 ? "RED TEAM" : "BLUE TEAM", 3);
        hud_text(fb, score_x, score_y, score_units, 2);
        hud_number(fb, score_x + 26, score_y, game.team_score[me->team], 3);
        hud_text(fb, score_x + 49, score_y, "-", 2);
        hud_number(fb, score_x + 58, score_y, game.team_score[me->team ^ 1], 3);
    }
    if (game.setup.rule == RULE_RACE) {
        const nav_point *target = race_target((int)(me - game.actors));
        static const char *const labels[] = {
            "CHECKPOINT AHEAD", "CHECKPOINT RIGHT", "CHECKPOINT BEHIND", "CHECKPOINT LEFT"
        };

        if (target) {
            unsigned bearing = (fx_atan2(target->x - me->x, target->z - me->z) -
                (me->yaw16 >> 4) + 128) & 1023u;
            hud_text(fb, 12 + depth, 47, labels[bearing >> 8], 3);
        }
        hud_text(fb, 12 + depth, 58, game.setup.race_type == RACE_RALLY ? "CHECKS" : "LAPS", 2);
        hud_number(fb, 54 + depth, 58, me->score, 3);
        hud_text(fb, 72 + depth, 58, "/", 2);
        hud_number(fb, 84 + depth, 58, game.setup.score_limit, 2);
    }
    if (me->vehicle >= 0 && !vehicle_has_personal_weapon(me)) {
        int kind = game.vehicles[me->vehicle].kind;

        const visor_sprite *reticle = 0;
        int aim_x = aim + halo_vehicle_sight_x;
        int aim_y = VBE_H / 2 + halo_vehicle_sight_y;

        if (kind == HALO_V_GHOST) reticle = &visor_ghost_reticle;
        if (kind == HALO_V_BANSHEE) reticle = &visor_banshee_reticle;
        if (kind == HALO_V_SCORPION) reticle = &visor_scorpion_reticle;
        if (kind == HALO_V_GUN_TURRET) reticle = &visor_turret_reticle;
        if (kind == HALO_V_WARTHOG && me->seat == 1) reticle = &visor_warthog_reticle;
        if (kind == HALO_V_ROCKET_HOG && me->seat == 1) reticle = &visor_rwarthog_reticle;
        if (reticle) {
            visor_draw(fb, aim_x - reticle->w / 2, aim_y - reticle->h / 2, reticle);
            if (me->hit_marker)
                visor_draw(fb, aim_x - visor_hit_marker.w / 2, aim_y - visor_hit_marker.h / 2,
                           &visor_hit_marker);
        } else if (me->seat == SEAT_GUNNER) {
            crosshair(fb, aim_x, aim_y, 3);
        }
    } else if (weapon >= 0 && me->carrying < 0) {
        visor_draw(fb, aim - 8, 104, &visor_reticles[weapon][halo_hud_targeted]);
#ifdef HALO_LOW_BATTERY_WARNINGS
        draw_low_battery_warning(fb, me, weapon, aim);
#endif
        if (me->hit_marker) visor_draw(fb, aim - 4, 108, &visor_hit_marker);
    }
    if (me->carrying == CARRY_ODDBALL) hud_text(fb, mid - 33, 30, "SELECT DROP", 3);
    else if (me->carrying >= 0) hud_text(fb, mid - 42, 30, "RETURN TO BASE", 3);
    if (game.setup.rule == RULE_BEACON) {
        const beacon *own = &game.beacons[me->team];
        const beacon *enemy = &game.beacons[me->team ^ 1];
        const char *status = own->carrier >= 0 ? "OUR FLAG TAKEN" :
            (own->x != own->home_x || own->y != own->home_y || own->z != own->home_z) ?
            "OUR FLAG DROPPED" : "OUR FLAG AT BASE";

        hud_text(fb, 12 + depth, 47, status, 2);
        status = me->carrying >= 0 ? "YOU HAVE THE FLAG" :
            enemy->carrier >= 0 ? "ALLY HAS THEIR FLAG" :
            (enemy->x != enemy->home_x || enemy->y != enemy->home_y || enemy->z != enemy->home_z) ?
            "THEIR FLAG DROPPED" : "TAKE THE ENEMY FLAG";
        hud_text(fb, 12 + depth, 58, status, 3);
    } else if (game.setup.rule == RULE_ODDBALL) {
        const beacon *ball = &game.beacons[CARRY_ODDBALL];
        const char *status;

        if (game.tick < ODDBALL_START) {
            hud_text(fb, 12 + depth, 47, "SKULL IN", 3);
            hud_number(fb, 66 + depth, 47, (ODDBALL_START - game.tick + TICK_HZ - 1) / TICK_HZ, 3);
        } else {
            unsigned bearing = (fx_atan2(ball->x - me->x, ball->z - me->z) - (me->yaw16 >> 4) + 128) & 1023u;
            static const char *const labels[] = {"SKULL AHEAD", "SKULL RIGHT", "SKULL BEHIND", "SKULL LEFT"};

            status = ball->carrier < 0 ? labels[bearing >> 8] : me->carrying == CARRY_ODDBALL ? "YOU HAVE THE SKULL" :
                game.actors[ball->carrier].team == me->team ? "ALLY HAS THE SKULL" : "ENEMY HAS THE SKULL";
            hud_text(fb, 12 + depth, 47, status, 3);
        }
    } else if (game.setup.rule == RULE_ZONE && arena.head->zones) {
        const zone_point *hill = &arena.zones[game.zone_index];
        const char *status;

        if (world_in_hill(hill, me))
            status = game.zone_owner == 3 ? "HILL CONTESTED" : "IN THE HILL";
        else {
            unsigned bearing = (fx_atan2(hill->x - me->x, hill->z - me->z) - (me->yaw16 >> 4) + 128) & 1023u;
            static const char *const labels[] = {"HILL AHEAD", "HILL RIGHT", "HILL BEHIND", "HILL LEFT"};

            status = labels[bearing >> 8];
        }
        hud_text(fb, 12 + depth, 47, status, 3);
        if (game.setup.moving_hill) {
            hud_number(fb, 12 + depth, 58, 60 - game.zone_move / TICK_HZ, 2);
            hud_text(fb, 30 + depth, 58, "SEC TO HILL MOVE", 2);
        }
    }
    if (me->teleport_blocked)
        hud_text(fb, mid - 51, 69, "TELEPORT BLOCKED", 3);
    else if (me->telefrag)
        hud_text(fb, mid - 48, 69, "CLEAR TELEPORTER", 3);
    if (me->teleport_flash) {
        int shade = me->teleport_flash > TICK_HZ / 2 ? 3 : 2;
        hud_rect(fb, 0, 0, VBE_W, 2, shade);
        hud_rect(fb, 0, 2, 2, 38, shade);
        hud_rect(fb, VBE_W - 2, 2, 2, 38, shade);
    }
}

uint32_t halo_drawn_poses;

static uint32_t needler_overlay[HALO_NEEDLER_WORDS];

static void load_needler_overlay(const halo_needler_pose *pose, unsigned rounds)
{
    const uint8_t *patch = pose->patch;
    uint8_t *pixels = (uint8_t *)needler_overlay;
    uint8_t history[512];
    unsigned head = 0, position = 0, xor_next = 0, i;

    for (i = 0; i < (unsigned)pose->width * pose->rows; ++i) needler_overlay[i] = 0;
    for (;;) {
        unsigned token = *patch++;
        unsigned length = token + 1, distance = 0;

        if (token & 128u) {
            length = (token & 63u) + 3;
            distance = ((token & 64u) << 2) + *patch++ + 1;
        }
        while (length--) {
            uint8_t value = distance ? history[(head - distance) & 511u] : *patch++;

            history[head++ & 511u] = value;
            if (xor_next) {
                pixels[position++] ^= value;
                xor_next = 0;
            } else if (value == 255) {
                if (!rounds--) return;
                position = 0;
            } else {
                position += value;
                xor_next = value != 254;
            }
        }
    }
}

static void draw_needler_overlay(uint32_t *fb, unsigned recoil, unsigned rounds, int dx, unsigned drop)
{
    static int previous_pose = -1;
    static unsigned previous_rounds;
    const halo_needler_pose *pose = &halo_needler_poses[recoil];
    int column, x = (int)pose->x + dx;
    unsigned row = pose->row + drop;

    if (rounds > HALO_NEEDLER_ROUNDS) rounds = HALO_NEEDLER_ROUNDS;
    if (previous_pose != (int)recoil || previous_rounds != rounds) {
        load_needler_overlay(pose, rounds);
        previous_pose = (int)recoil;
        previous_rounds = rounds;
    }
    for (column = 0; column < pose->width; ++column, ++x) {
        const uint32_t *pixels = needler_overlay + column * pose->rows;
        unsigned i;

        if ((unsigned)x >= VBE_W) continue;
        for (i = 0; i < pose->rows && row + i < VBE_H / 16; ++i) {
            if (pixels[i]) blend_gun_word(fb + x * STRIDE + row + i, pixels[i]);
        }
    }
}

static void draw_halo_weapon(uint32_t *fb, const actor *me, int weapon, int parallax, int flash)
{
    int frame = 0, charge_pose = 0, release_pose = -1;
    int charge_flash = flash == HALO_PRESENT_CHARGED;
    unsigned drop = 0;
    int dx = parallax + ((me->walk_phase >> 1) & 3) - 2 - HALO_VIEWMODEL_X_CROP;

    if (me->throw_ticks) {
        int elapsed = HALO_THROW_TICKS - me->throw_ticks;
        int phase = me->throw_ticks > HALO_THROW_RELEASE ? (elapsed >= 3) : 2;

        draw_gun(fb, halo_throw_poses[weapon * HALO_THROW_POSES + halo_throw_pose(me->throw_ticks)], dx, 0);
        halo_drawn_poses |= 1u << (HALO_GUN_FRAMES + phase);
        return;
    }
    if (me->melee) {
        frame = HALO_GUN_MELEE + (MELEE_TIME - me->melee) * 4 / MELEE_TIME;
    } else if (me->reload) {
        unsigned duration = weapons[weapon].reload_ticks;

        if (duration && me->reload <= duration) {
            frame = HALO_GUN_RELOAD + (duration - me->reload) * 4 / duration;
        }
    } else if (me->swap) {
        drop = 1;
    } else if (weapon == HALO_W_PLASMA_PISTOL && (me->charge_release || charge_flash)) {
        release_pose = me->charge_release && !charge_flash ?
            (HALO_PP_RELEASE_TICKS - me->charge_release) * 4 / HALO_PP_RELEASE_TICKS : 0;
    } else if (me->fire_flash || flash == HALO_PRESENT_FIRE || flash == HALO_PRESENT_RECOIL) {
        frame = flash == HALO_PRESENT_FIRE || (flash != HALO_PRESENT_RECOIL &&
                me->fire_flash > HALO_FIRE_TICKS / 2) ? HALO_GUN_FIRE : HALO_GUN_RECOIL;
    } else if (weapon == HALO_W_PLASMA_PISTOL && me->charge >= 5) {
        charge_pose = 1 + (me->charge >= HALO_PP_CHARGE);
    }
    if (release_pose >= 0) {
        draw_gun(fb, halo_pp_release_poses[release_pose], dx, drop);
    } else if (charge_pose) {
        draw_gun(fb, halo_pp_charge_poses[charge_pose - 1], dx, drop);
    } else if (weapon == HALO_W_NEEDLER && (frame <= HALO_GUN_RECOIL || frame == HALO_GUN_RELOAD)) {
        unsigned recoil = frame == HALO_GUN_FIRE || frame == HALO_GUN_RECOIL;

        if (frame == HALO_GUN_FIRE) draw_gun(fb, halo_needler_flash, dx, drop);
        draw_gun(fb, art_guns[weapon * HALO_GUN_FRAMES + recoil * HALO_GUN_RECOIL], dx, drop);
        draw_needler_overlay(fb, recoil, me->clip[me->slot], dx, drop);
    } else {
        if (weapon == HALO_W_FLAMETHROWER && (frame == HALO_GUN_FIRE || frame == HALO_GUN_RECOIL)) {
            draw_gun(fb, halo_flame_muzzle[(game.tick >> 1) & 3], dx, drop);
            halo_drawn_poses |= 1u << (HALO_GUN_FRAMES + 9);
        }
        draw_gun(fb, art_guns[weapon * HALO_GUN_FRAMES + frame], dx, drop);
    }
    if (frame <= HALO_GUN_RECOIL) {
        if (weapon == HALO_W_PLASMA_PISTOL) {
            int pose = release_pose >= 0 ? 5 + release_pose : charge_pose ? 2 : frame != 0;
            int battery = me->clip[me->slot] / 250;

            draw_gun(fb, halo_energy_gauges[pose][battery], dx, drop);
        } else if (weapon == HALO_W_PLASMA_RIFLE) {
            int heat = weapon_heat(me, &halo_weapon_rules[weapon]);

            draw_gun(fb, halo_energy_gauges[3 + (frame != 0)][heat / 400], dx, drop);
        }
    }
    if (weapon == HALO_W_ASSAULT_RIFLE && frame <= HALO_GUN_RECOIL) {
        unsigned rounds = me->clip[me->slot];
        unsigned recoil = frame != 0;
        /* The source strip runs counterclockwise from the up arrow. */
        unsigned heading = (((me->yaw16 >> 4) + 64) & 1023) >> 7;

        if (rounds > 99) rounds = 99;
        draw_gun(fb, halo_ar_digits[recoil][0][rounds / 10], dx, drop);
        draw_gun(fb, halo_ar_digits[recoil][1][rounds % 10], dx, drop);
        draw_gun(fb, halo_ar_arrows[recoil][heading], dx, drop);
    }
    if (release_pose >= 0) {
        halo_drawn_poses |= 1u << (HALO_GUN_FRAMES + 5 + release_pose);
    } else if (charge_pose) {
        halo_drawn_poses |= 1u << (HALO_GUN_FRAMES + 2 + charge_pose);
    } else {
        halo_drawn_poses |= 1u << frame;
    }
}
#endif

void hud_draw(int player, uint32_t *fb, int parallax, int visor_depth, int charge_flash)
{
    const actor *me = &game.actors[player];
    int weapon = me->weapon[me->slot];
    int personal_weapon = me->vehicle < 0;
#ifndef HALO_IMPORT
    int shield = me->shield / 16;
    int health = me->health / 16;
    int i;
    (void)charge_flash;
#endif
    int mid = 192 + parallax;

#ifdef HALO_IMPORT
    gun_coverage = me->carrying < 0 ? halo_camo_coverage(me) : 4;
    personal_weapon |= vehicle_has_personal_weapon(me);
#endif

    if (!me->alive) {
        hud_text(fb, mid - 42, 96, "RESPAWNING", 3);
        hud_number(fb, mid - 3, 110, (me->respawn + TICK_HZ - 1) / TICK_HZ, 3);
#ifdef HALO_IMPORT
        visor_death_notice(fb, player, visor_depth);
#endif
        return;
    }
    if (weapon >= 0 && !me->zoom && personal_weapon) {
#ifdef HALO_IMPORT
        if (me->carrying == CARRY_ODDBALL) {
            int pose = me->melee ? 1 + (MELEE_TIME - me->melee) * 3 / MELEE_TIME : 0;

            draw_gun(fb, halo_carried_ball[pose], parallax, 0);
        } else if (me->carrying >= 0)
            draw_gun(fb, halo_carried_flags[me->carrying], parallax - (me->melee ? 18 : 0), me->melee ? 1 : 0);
        else
            draw_halo_weapon(fb, me, weapon, parallax, charge_flash);
#else
        int frame = me->reload || me->swap || me->melee ? 2 : me->fire_flash ? 1 : 0;

        draw_gun(fb, art_guns[weapon * 3 + frame], parallax + ((me->walk_phase >> 1) & 3) - 2, 0);
#endif
    }
    if (me->zoom && weapon >= 0) {
#ifdef HALO_IMPORT
        const visor_sprite *label = &visor_zoom_labels[weapon][game.setup.source_rules == SOURCE_PC][me->zoom - 1];

        if (weapon == HALO_W_SNIPER_RIFLE) {
            unsigned i;
            for (i = 0; i < sizeof(visor_sniper_scope) / sizeof(visor_sniper_scope[0]); ++i) {
                const visor_scope *part = &visor_sniper_scope[i];
                visor_draw(fb, mid + part->x, VBE_H / 2 + part->y, &part->image);
            }
        }
        if (label->pixels) visor_draw(fb, mid + 24, 128, label);
#else
        hud_rect(fb, 0, 0, VBE_W, 8, 0);
        hud_rect(fb, 0, 200, VBE_W, 8, 0);
#endif
    }

#ifdef HALO_IMPORT
    draw_visor(fb, me, weapon, visor_depth, mid);
    visor_death_notice(fb, player, visor_depth);
    if (me->camo_ticks) {
        hud_text(fb, 12 + visor_depth, 69, "CAMO", 3);
        hud_number(fb, 42 + visor_depth, 69, (me->camo_ticks + TICK_HZ - 1) / TICK_HZ, 3);
    }
    if (me->hurt_flash && me->damage_yaw >= 0) {
        unsigned direction = (me->damage_yaw - (me->yaw16 >> 4) + 128) & 1023u;
        menu_damage_arrow(fb, direction >> 8);
    }
#else
    (void)visor_depth;
    crosshair(fb, mid, VBE_H / 2, me->hit_marker ? 3 : 2);
    /* Shield bar across the top, health pips under it. */
    hud_rect(fb, 12 + parallax, 8, 102, 7, 1);
    hud_rect(fb, 13 + parallax, 9, 100, 5, 0);
    hud_rect(fb, 13 + parallax, 9, shield > 100 ? 100 : shield, 5, shield > 100 ? 3 : 2);
    if (shield < 25 && (game.tick & 4)) {
        hud_text(fb, 120 + parallax, 8, "SHIELD LOW", 3);
    }
    for (i = 0; i < 10; i++) {
        hud_rect(fb, 13 + parallax + i * 10, 17, 8, 3, health > i * 10 ? 3 : 1);
    }

    /* Weapon and ammunition, bottom right. */
    if (me->vehicle >= 0) {
        const vehicle *v = &game.vehicles[me->vehicle];

        hud_text(fb, 12 + parallax, 196, vehicles[v->kind].name, 3);
        hud_number(fb, 72 + parallax, 196, v->health, 2);
    } else if (weapon >= 0) {
        const weapon_def *w = &weapons[weapon];

        hud_text(fb, 12 + parallax, 186, w->name, 2);
        if (w->kind == 4) {
            hud_text(fb, 12 + parallax, 196, me->heat_lock ? "OVERHEAT" : "HEAT", 3);
            hud_number(fb, 72 + parallax, 196, me->heat / 16, 3);
        } else {
            hud_number(fb, 12 + parallax, 196, me->clip[me->slot], 3);
            hud_text(fb, 36 + parallax, 196, "/", 1);
            hud_number(fb, 46 + parallax, 196, me->reserve[me->slot], 2);
        }
        if (me->reload) {
            hud_text(fb, mid - 21, 126, "RELOAD", 3);
        }
    }
    hud_text(fb, 12 + parallax, 176, me->gren_type ? "MINE" : "FRAG", 2);
    hud_number(fb, 42 + parallax, 176, me->grenades[me->gren_type], 3);

    /* Score, top right, and the radar under it. */
    hud_number(fb, 330 + parallax, 8, game.team_score[me->team], 3);
    hud_text(fb, 344 + parallax, 8, "-", 1);
    hud_number(fb, 352 + parallax, 8, game.team_score[me->team ^ 1], 2);
    draw_radar(fb, me, 340 + parallax, 20);
    if (me->carrying >= 0) {
        hud_text(fb, mid - 30, 24, "RUN IT HOME", 3);
    }
#endif
}

void hud_wheel(uint32_t *fb, int selected, int sandbox)
{
    static const char *const names[8] = {
        "ZOOM", "GRENADE", "LIGHT", "CROUCH", "SCORES", "RELOAD", "MELEE", "PAUSE"
    };
    static const int8_t px[8] = { 0, 60, 84, 60, 0, -60, -84, -60 };
    static const int8_t py[8] = { -60, -42, 0, 42, 60, 42, 0, -42 };
    int i;

    for (i = 0; i < 8; i++) {
        const char *name = names[i];
        int x = 192 + px[i] - 21, y = 112 + py[i];

        if (i == 7 && sandbox) {
            name = "NEXT GUN";
        }
        hud_rect(fb, x - 3, y - 3, 54, 13, i == selected ? 2 : 0);
        hud_text(fb, x, y, name, 3);
    }
}

void hud_scores(uint32_t *fb, int player, int depth)
{
#ifdef HALO_IMPORT
    static const char *const modes[RULE_COUNT] = {
        "TEAM SLAYER", "KING OF THE HILL", "CAPTURE THE FLAG", "TEAM ODDBALL", "TEAM RACE"
    };
    static const char *const units[RULE_COUNT] = { "KILLS", "TIME", "CAPTURES", "TIME", "LAPS" };
    const char *title = modes[game.setup.rule];
    const char *score_label = units[game.setup.rule];
    int ranked[MAX_ACTORS], count = 0, i, row, place = 0, last_score = 0;
    int left = 75 + depth;
    int timed = game.setup.rule == RULE_ZONE || game.setup.rule == RULE_ODDBALL;

    if (game.setup.free_for_all) {
        title = "SLAYER";
        score_label = "SCORE";
    } else if (game.setup.rule == RULE_RACE && game.setup.race_type == RACE_RALLY) {
        title = "TEAM RALLY";
        score_label = "FLAGS";
    }
    for (i = 0; i < MAX_ACTORS; ++i) {
        const actor *a = &game.actors[i];
        int rank = count;
        int score = hud_player_rank_score(a);

        if (a->team >= 2) continue;
        while (rank > 0) {
            const actor *previous = &game.actors[ranked[rank - 1]];
            if (score <= hud_player_rank_score(previous)) break;
            ranked[rank] = ranked[rank - 1];
            --rank;
        }
        ranked[rank] = i;
        ++count;
    }

    hud_rect(fb, left, 54, 234, 115, 1);
    hud_rect(fb, left + 1, 55, 232, 113, 0);
    hud_text(fb, left + 14, 63, title, 3);
    if (game.setup.free_for_all) {
        hud_text(fb, left + 14, 79, "SCORE TO WIN", 2);
        hud_number(fb, left + 92, 79, game.setup.score_limit, 3);
    } else {
        hud_text(fb, left + 14, 79, "RED", 2);
        hud_number(fb, left + 40, 79, game.team_score[0], 3);
        hud_text(fb, left + 127, 79, "BLUE", 2);
        hud_number(fb, left + 158, 79, game.team_score[1], 3);
    }
    hud_rect(fb, left + 13, 91, 207, 1, 1);
    hud_text(fb, left + 14, 97, "RANK", 2);
    hud_text(fb, left + 51, 97, "PLAYER", 2);
    if (!game.setup.free_for_all) hud_text(fb, left + 116, 97, "TEAM", 2);
    hud_text(fb, left + 163, 97, score_label, 2);
    for (row = 0; row < count; ++row) {
        int index = ranked[row];
        const actor *a = &game.actors[index];
        int score = hud_player_score(a);
        int rank_score = hud_player_rank_score(a);
        int y = 111 + row * 13;
        int shade = index == player ? 3 : 2;

        if (index == player) hud_rect(fb, left + 7, y, 2, 7, 3);
        if (!row || rank_score != last_score) place = row + 1;
        last_score = rank_score;
        hud_number(fb, left + 14, y, place, shade);
        hud_text(fb, left + 51, y, hud_player_name(index), shade);
        if (!game.setup.free_for_all) hud_text(fb, left + 116, y, a->team ? "BLUE" : "RED", shade);
        if (timed) {
            char time[] = { (char)('0' + score / 60 % 10), ':',
                            (char)('0' + score / 10 % 6), (char)('0' + score % 10), 0 };
            hud_text(fb, left + 163, y, time, shade);
        } else {
            hud_number(fb, left + 163, y, score, shade);
        }
    }
#else
    int i;

    (void)player;
    (void)depth;
    hud_rect(fb, 96, 60, 192, 96, 0);
    hud_text(fb, 108, 66, "PLAYER    TEAM  KILLS DEATHS", 2);
    for (i = 0; i < MAX_ACTORS; i++) {
        const actor *a = &game.actors[i];
        int y = 82 + i * 14;

        if (a->team >= 2) {
            continue;
        }
        hud_text(fb, 108, y, i < game.setup.humans ? "HUMAN" : "BOT", 3);
        hud_number(fb, 174, y, a->team + 1, 3);
        hud_number(fb, 210, y, a->kills, 3);
        hud_number(fb, 252, y, a->deaths, 3);
    }
#endif
}
