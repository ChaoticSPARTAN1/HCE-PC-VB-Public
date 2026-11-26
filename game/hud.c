/* On-screen information, drawn straight into a framebuffer column by column. */
#include "game.h"
#ifdef HALO_IMPORT
#include "halo_needler.h"
#endif

#define STRIDE VBE_FB_STRIDE

/* Replaces up to 16 rows of one column, clipped to the visible framebuffer. */
#ifdef HALO_IMPORT
enum { TRACKER_HISTORY = 8 };
typedef struct {
    int8_t x, z;
    uint8_t kind;
} tracker_contact;

static tracker_contact tracker[TRACKER_HISTORY][MAX_ACTORS];
static uint8_t tracker_cursor;
static int16_t hud_shield_trail, hud_health_trail;
static uint32_t hud_trail_tick;


#ifdef HALO_COOPERATIVE_RENDER
typedef struct {
    actor actors[MAX_ACTORS];
    vehicle mounted;
    beacon beacons[3];
    tracker_contact tracker[TRACKER_HISTORY][MAX_ACTORS];
    const nav_point *race;
    uint32_t tick, last_death_tick;
    int16_t team_score[2];
    uint16_t zone_move;
    uint8_t tracker_cursor, zone_index, zone_owner, last_death_victim;
    int8_t last_death_attacker;
    uint8_t personal_weapon;
} hud_snapshot;

/* Only set during the presentation pass, after sim checkpoints stop. */
static const hud_snapshot *hud_frame;
#define hud_actors() (hud_frame ? hud_frame->actors : game.actors)
#define hud_vehicle(i) (hud_frame ? &hud_frame->mounted : &game.vehicles[i])
#define hud_personal_weapon(me) (hud_frame ? hud_frame->personal_weapon : vehicle_has_personal_weapon(me))
#define HUD_FIELD(name) (hud_frame ? hud_frame->name : game.name)
#define HUD_TEAM_SCORE() (hud_frame ? hud_frame->team_score : game.team_score)
#define HUD_BEACONS() (hud_frame ? hud_frame->beacons : game.beacons)
#define HUD_RACE_TARGET(player) (hud_frame ? hud_frame->race : race_target(player))
#define HUD_TRACKER() (hud_frame ? hud_frame->tracker : (const tracker_contact (*)[MAX_ACTORS])tracker)
#define HUD_TRACKER_CURSOR() (hud_frame ? hud_frame->tracker_cursor : tracker_cursor)
#endif
#endif

#ifndef HALO_COOPERATIVE_RENDER
#define hud_actors() (game.actors)
#define hud_vehicle(i) (&game.vehicles[i])
#define hud_personal_weapon(me) vehicle_has_personal_weapon(me)
#define HUD_FIELD(name) (game.name)
#define HUD_TEAM_SCORE() (game.team_score)
#define HUD_BEACONS() (game.beacons)
#define HUD_RACE_TARGET(player) race_target(player)
#define HUD_TRACKER() (tracker)
#define HUD_TRACKER_CURSOR() (tracker_cursor)
#endif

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
    int x0 = x < 0 ? 0 : x;
    int x1 = x + w > VBE_W ? VBE_W : x + w;
    int y0 = y < 0 ? 0 : y;
    int y1 = y + h > VBE_H ? VBE_H : y + h;
    uint32_t row, m0, m1, v0, v1;
    int w0, w1, c;

    if (x0 >= x1 || y0 >= y1) return;
    row = (uint32_t)shade * 0x55555555u;
    w0 = y0 >> 4;
    w1 = (y1 - 1) >> 4;
    m0 = 0xFFFFFFFFu << ((y0 & 15) * 2);
    m1 = 0xFFFFFFFFu >> ((15 - ((y1 - 1) & 15)) * 2);
    if (w0 == w1) {
        uint32_t m = m0 & m1;
        uint32_t nm = ~m;
        uint32_t v = row & m;
        uint32_t *col = fb + x0 * STRIDE + w0;

        for (c = x0; c < x1; ++c, col += STRIDE) {
            *col = (*col & nm) | v;
        }
        return;
    }
    v0 = row & m0;
    v1 = row & m1;
    {
        uint32_t nm0 = ~m0, nm1 = ~m1;
        uint32_t *col = fb + x0 * STRIDE;
        int mid;

        for (c = x0; c < x1; ++c, col += STRIDE) {
            col[w0] = (col[w0] & nm0) | v0;
            for (mid = w0 + 1; mid < w1; ++mid) {
                col[mid] = row;
            }
            col[w1] = (col[w1] & nm1) | v1;
        }
    }
}

static void glyph(uint32_t *fb, int x, int y, int ch, int shade)
{
    static const uint8_t expand4[16] = {
        0x00, 0x01, 0x04, 0x05, 0x10, 0x11, 0x14, 0x15,
        0x40, 0x41, 0x44, 0x45, 0x50, 0x51, 0x54, 0x55
    };
    const uint8_t *g;
    int c;

    if (ch >= 'a' && ch <= 'z') {
        ch -= 32;
    }
    if (ch < 32 || ch > 95) {
        return;
    }
    g = &art_font[(ch - 32) * 5];
    if ((unsigned)x <= VBE_W - 6u && (unsigned)y <= VBE_H - 7u) {
        uint32_t *col = fb + x * STRIDE + (y >> 4);
        int shift = (y & 15) * 2;
        uint32_t mask_lo = ~(0x3FFFu << shift);
        uint32_t spill = shift ? (0x3FFFu >> (32 - shift)) : 0u;
        uint32_t mask_hi = ~spill;
        uint32_t sh = (uint32_t)shade;

        if (!spill) {
            for (c = 0; c < 5; c++, col += STRIDE) {
                uint32_t lines = g[c];
                uint32_t b = (uint32_t)expand4[lines & 15u] |
                             ((uint32_t)expand4[lines >> 4] << 8);
                uint32_t bits = sh == 3u ? (b | (b << 1)) : sh == 2u ? (b << 1) : sh ? b : 0u;
                col[0] = (col[0] & mask_lo) | (bits << shift);
            }
            col[0] &= mask_lo;
        } else {
            int rshift = 32 - shift;
            for (c = 0; c < 5; c++, col += STRIDE) {
                uint32_t lines = g[c];
                uint32_t b = (uint32_t)expand4[lines & 15u] |
                             ((uint32_t)expand4[lines >> 4] << 8);
                uint32_t bits = sh == 3u ? (b | (b << 1)) : sh == 2u ? (b << 1) : sh ? b : 0u;
                col[0] = (col[0] & mask_lo) | (bits << shift);
                col[1] = (col[1] & mask_hi) | (bits >> rshift);
            }
            col[0] &= mask_lo;
            col[1] &= mask_hi;
        }
        return;
    }
    for (c = 0; c < 5; c++) {
        uint32_t lines = g[c];
        uint32_t bits = ((uint32_t)expand4[lines & 15u] |
                         ((uint32_t)expand4[lines >> 4] << 8)) * (uint32_t)shade;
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
        const actor *other = &hud_actors()[i];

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
    int victim = HUD_FIELD(last_death_victim), attacker = HUD_FIELD(last_death_attacker);
    int len;

    if (!HUD_FIELD(last_death_tick) || HUD_FIELD(tick) - HUD_FIELD(last_death_tick) >= 3 * TICK_HZ) return;
    if (attacker == player && victim != player) {
        at = hud_append(at, game_allies(&hud_actors()[attacker], &hud_actors()[victim]) ?
                        "YOU BETRAYED " : "YOU KILLED ");
        at = hud_append(at, hud_player_name(victim));
    } else {
        at = hud_append(at, hud_player_name(victim));
        if (attacker == victim)
            at = hud_append(at, " COMMITTED SUICIDE");
        else if (attacker < 0)
            at = hud_append(at, " DIED");
        else {
            at = hud_append(at, game_allies(&hud_actors()[attacker], &hud_actors()[victim]) ?
                            " WAS BETRAYED BY " : " WAS KILLED BY ");
            at = hud_append(at, hud_player_name(attacker));
        }
    }
    *at = 0;
    len = (int)(at - text);
    hud_rect(fb, 22 + depth, 46, len * 6 + 4, 11, 0);
    hud_text(fb, 24 + depth, 48, text, 3);
}

static void visor_streak_banner(uint32_t *fb, int mid)
{
    static const char *const titles[6] = {
        "", "DOUBLE KILL!", "TRIPLE KILL!", "KILLTACULAR!", "KILLING SPREE!", "RUNNING RIOT!"
    };
    const char *label;
    int len = 0, w, x;

    if (!halo_streak_ticks || !halo_streak_kind || halo_streak_kind > 5) return;
    label = titles[halo_streak_kind];
    while (label[len]) ++len;
    w = len * 6 + 10;
    x = mid - (w >> 1);
    hud_rect(fb, x, 60, w, 13, 3);
    hud_rect(fb, x + 1, 61, w - 2, 11, 0);
    hud_text(fb, x + 5, 63, label, 3);
}

static void visor_target_status(uint32_t *fb, int aim)
{
    int sw, hw, x = aim - 15;

    if (halo_hud_targeted != 1) return;
    sw = (int)halo_target_shield * 26 / 100;
    hw = (int)halo_target_health * 26 / 100;
    if (halo_target_shield && !sw) sw = 1;
    if (halo_target_health && !hw) hw = 1;
    hud_rect(fb, x, 121, 30, 9, halo_target_over && (HUD_FIELD(tick) & 2) ? 3 : 0);
    hud_rect(fb, x + 1, 122, 28, 7, 0);
    if (sw > 0) hud_rect(fb, x + 2, 123, sw, 2, 3);
    else hud_rect(fb, x + 2, 123, 26, 1, 1);
    if (hw > 0) hud_rect(fb, x + 2, 126, hw, 2, 2);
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

/* First-person weapon columns are stored as sparse framebuffer words.
 * Supports pixel-accurate signed vertical offset dy (+down, -up) across 16-px words. */
static void draw_gun(uint32_t *fb, const uint32_t *gun, int dx, int dy)
{
    uint32_t columns = *gun++;
    uint32_t i;
    int word_off = dy >= 0 ? (dy >> 4) : -(((-dy) + 15) >> 4);
    int sh = (dy - (word_off << 4)) << 1;
    int rsh = 32 - sh;

    for (i = 0; i < columns; i++) {
        uint32_t head = *gun++;
#ifdef HALO_IMPORT
        const uint16_t *column = halo_gun_columns + (head >> 9);
        uint32_t occupied = *column++;
        int dst_row = word_off;
        int x = (int)(head & 0x1FFu) + dx;
        static const uint32_t dither[5][2] = {
            {0, 0}, {0x33333333u, 0}, {0x33333333u, 0xCCCCCCCCu},
            {0xFFFFFFFFu, 0xCCCCCCCCu}, {0xFFFFFFFFu, 0xFFFFFFFFu}
        };
        uint32_t coverage = dither[gun_coverage][head & 1u];
        uint32_t *col_fb;

        if ((unsigned)x >= VBE_W) continue;
        col_fb = fb + x * STRIDE;
        if (!(occupied & 0xFFu)) { occupied >>= 8; dst_row += 8; }
        if (!(occupied & 0xFu)) { occupied >>= 4; dst_row += 4; }
        if (!sh) {
            if (gun_coverage == 4u) {
                for (; occupied; occupied >>= 1, ++dst_row) {
                    if (occupied & 1u) {
                        unsigned index = *column++;
                        if ((unsigned)dst_row < VBE_H / 16) {
                            blend_gun_word(col_fb + dst_row, halo_gun_pixel_words[index]);
                        }
                    }
                }
            } else {
                for (; occupied; occupied >>= 1, ++dst_row) {
                    if (occupied & 1u) {
                        unsigned index = *column++;
                        if ((unsigned)dst_row < VBE_H / 16) {
                            blend_gun_word(col_fb + dst_row, halo_gun_pixel_words[index] & coverage);
                        }
                    }
                }
            }
        } else {
            for (; occupied; occupied >>= 1, ++dst_row) {
                if (occupied & 1u) {
                    unsigned index = *column++;
                    uint32_t px = gun_coverage == 4u ? halo_gun_pixel_words[index] : (halo_gun_pixel_words[index] & coverage);
                    if (px) {
                        uint32_t lo = px << sh;
                        uint32_t hi = px >> rsh;
                        if (lo && (unsigned)dst_row < VBE_H / 16)
                            blend_gun_word(col_fb + dst_row, lo);
                        if (hi && (unsigned)(dst_row + 1) < VBE_H / 16)
                            blend_gun_word(col_fb + dst_row + 1, hi);
                    }
                }
            }
        }
#else
        int x = (int)(head & 0xFFFFu) + dx;
        uint32_t count = head >> 16;
        uint32_t k;
        uint32_t *col_fb;

        if (x < 0 || x >= VBE_W) {
            gun += count * 3;
            continue;
        }
        col_fb = fb + x * STRIDE;
        for (k = 0; k < count; k++) {
            int dst_row = (int)gun[0] + word_off;

            if (!sh) {
                if ((unsigned)dst_row < VBE_H / 16) {
                    col_fb[dst_row] = (col_fb[dst_row] & ~gun[2]) | gun[1];
                }
            } else {
                uint32_t m_lo = gun[2] << sh, p_lo = gun[1] << sh;
                uint32_t m_hi = gun[2] >> rsh, p_hi = gun[1] >> rsh;
                if (m_lo && (unsigned)dst_row < VBE_H / 16) {
                    col_fb[dst_row] = (col_fb[dst_row] & ~m_lo) | p_lo;
                }
                if (m_hi && (unsigned)(dst_row + 1) < VBE_H / 16) {
                    col_fb[dst_row + 1] = (col_fb[dst_row + 1] & ~m_hi) | p_hi;
                }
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
        const actor *o = &hud_actors()[i];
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
    int w = sprite->w, h = sprite->h;

    if (x >= 0 && x + w <= VBE_W && y >= 0 && y + h <= VBE_H) {
        int rows = (h + 15) >> 4;
        int w_base = y >> 4;
        int shift = (y & 15) * 2;
        int rshift = 32 - shift;
        uint32_t *col_fb = fb + x * STRIDE + w_base;

        if (!shift) {
            for (col = 0; col < w; ++col, col_fb += STRIDE) {
                for (row = 0; row < rows; ++row) {
                    uint32_t pixels = *data++;
                    uint32_t nz = (pixels | (pixels >> 1)) & 0x55555555u;
                    uint32_t mask = coverage ? *coverage++ : (nz | (nz << 1));
                    if (mask) col_fb[row] = (col_fb[row] & ~mask) | pixels;
                }
            }
        } else {
            for (col = 0; col < w; ++col, col_fb += STRIDE) {
                for (row = 0; row < rows; ++row) {
                    uint32_t pixels = *data++;
                    uint32_t nz = (pixels | (pixels >> 1)) & 0x55555555u;
                    uint32_t mask = coverage ? *coverage++ : (nz | (nz << 1));
                    if (mask) {
                        uint32_t m_lo = mask << shift;
                        uint32_t m_hi = mask >> rshift;
                        col_fb[row] = (col_fb[row] & ~m_lo) | (pixels << shift);
                        if (m_hi) col_fb[row + 1] = (col_fb[row + 1] & ~m_hi) | (pixels >> rshift);
                    }
                }
            }
        }
        return;
    }

    for (col = 0; col < w; ++col) {
        for (row = 0; row < h; row += 16) {
            uint32_t pixels = *data++;
            uint32_t mask = (pixels | (pixels >> 1)) & 0x55555555u;

            mask = coverage ? *coverage++ : mask | (mask << 1);
            if (mask) put_rows(fb, x + col, y + row, pixels, mask);
        }
    }
}


static void visor_draw_reticle(uint32_t *fb, int x, int y, const visor_sprite *idle_ret,
                               const visor_sprite *target_ret, int targeted)
{
    const visor_sprite *sprite;
    const uint32_t *data;
    const uint32_t *coverage;
    int col, row;

    if (targeted <= 0) {
        visor_draw(fb, x, y, idle_ret);
        return;
    }
    sprite = target_ret;
    data = sprite->pixels;
    coverage = sprite->mask;
    if (targeted == 1) {
        /* Enemy lock-on: boost every lit reticle pixel to bright shade 3. */
        for (col = 0; col < sprite->w; ++col) {
            for (row = 0; row < sprite->h; row += 16) {
                uint32_t pixels = *data++;
                uint32_t nz = (pixels | (pixels >> 1)) & 0x55555555u;
                uint32_t bright = nz | (nz << 1);
                uint32_t mask = coverage ? *coverage++ : bright;

                if (mask) put_rows(fb, x + col, y + row, bright, mask);
            }
        }
    } else {
        /* Ally under reticle: distinct dim/dithered indicator (alternating columns + shade 1/2). */
        for (col = 0; col < sprite->w; ++col) {
            for (row = 0; row < sprite->h; row += 16) {
                uint32_t pixels = *data++;
                uint32_t mask = (pixels | (pixels >> 1)) & 0x55555555u;

                mask = coverage ? *coverage++ : mask | (mask << 1);
                if ((col & 1) && mask) {
                    uint32_t hi = (pixels >> 1) & 0x55555555u;
                    uint32_t lo = pixels & 0x55555555u;
                    /* Remap 3->2, 2->1, 1->1, 0->0 for crisp dim ally tone. */
                    uint32_t dim = ((hi & lo) << 1) | (hi ^ lo);
                    put_rows(fb, x + col, y + row, dim, mask);
                }
            }
        }
        hud_rect(fb, x - 2, y + 7, 2, 2, 1);
        hud_rect(fb, x + sprite->w, y + 7, 2, 2, 1);
    }
}


void hud_tracker_reset(void)
{
    unsigned i, j;

    for (i = 0; i < TRACKER_HISTORY; ++i)
        for (j = 0; j < MAX_ACTORS; ++j)
            tracker[i][j].kind = 0;
    tracker_cursor = 0;
    hud_shield_trail = SHIELD_MAX * 16;
    hud_health_trail = HEALTH_MAX * 16;
    hud_trail_tick = 0;
}

void hud_tracker_tick(int player)
{
    const actor *me = &hud_actors()[player];
    int scan = HUD_FIELD(tick) == 1 || (2 * HUD_FIELD(tick)) % TICK_HZ <= 1;
    unsigned next = (tracker_cursor + 1) & (TRACKER_HISTORY - 1);
    int i;

    for (i = 0; i < MAX_ACTORS; ++i) {
        tracker_contact *contact = &tracker[next][i];
        const actor *a = &hud_actors()[i];
        fx dx, dz, vx, vy, vz;
        int32_t vx8, vy8, vz8;
        uint32_t speed2;

        if (!scan) {
            *contact = tracker[tracker_cursor][i];
            continue;
        }
        contact->kind = 0;
        if (a == me || !a->alive || a->team >= 2) continue;
        vx = a->vehicle >= 0 ? game.vehicles[a->vehicle].vx : a->vx;
        vy = a->vehicle >= 0 ? game.vehicles[a->vehicle].vy : a->vy;
        vz = a->vehicle >= 0 ? game.vehicles[a->vehicle].vz : a->vz;
        vx8 = vx >> 8;
        vy8 = vy >> 8;
        vz8 = vz >> 8;
        speed2 = (uint32_t)(vx8 * vx8) + (uint32_t)(vy8 * vy8) + (uint32_t)(vz8 * vz8);
        if (!(a->last_buttons & CMD_FIRE) && !a->throw_ticks &&
            speed2 < (HALO_TRACKER_SPEED_SQUARED >> 16)) continue;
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
    const tracker_contact (*trail)[MAX_ACTORS] = HUD_TRACKER();
    unsigned cursor = HUD_TRACKER_CURSOR();

    visor_draw(fb, x, y, &visor_motion_tracker);
    visor_draw(fb, x + 14, y + 14, &visor_tracker_player);
    for (age = TRACKER_HISTORY - 1; age >= 0; --age) {
        unsigned frame = (cursor - age) & (TRACKER_HISTORY - 1);

        for (i = 0; i < MAX_ACTORS; ++i) {
            const tracker_contact *c = &trail[frame][i];
            int dx, dy;

            if (!c->kind) continue;
            if (age && c->kind == trail[cursor][i].kind &&
                c->x == trail[cursor][i].x && c->z == trail[cursor][i].z) continue;
            dx = ((c->x * cy - c->z * sy) * 13) >> 23;
            dy = ((c->x * sy + c->z * cy) * 13) >> 23;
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
    uint32_t tick = HUD_FIELD(tick);
    int clamped_shield = shield > SHIELD_MAX * 16 ? SHIELD_MAX * 16 : (shield < 0 ? 0 : shield);
    int clamped_health = health > HEALTH_MAX * 16 ? HEALTH_MAX * 16 : (health < 0 ? 0 : health);

    if (tick != hud_trail_tick) {
        if (tick < hud_trail_tick || hud_trail_tick == 0) {
            hud_shield_trail = (int16_t)clamped_shield;
            hud_health_trail = (int16_t)clamped_health;
        } else {
            int steps = (int)(tick - hud_trail_tick);
            if (steps > 16) steps = 16;
            if (clamped_shield >= hud_shield_trail) {
                hud_shield_trail = (int16_t)clamped_shield;
            } else {
                hud_shield_trail -= (int16_t)(steps * 24);
                if (hud_shield_trail < clamped_shield) hud_shield_trail = (int16_t)clamped_shield;
            }
            if (clamped_health >= hud_health_trail) {
                hud_health_trail = (int16_t)clamped_health;
            } else {
                hud_health_trail -= (int16_t)(steps * 18);
                if (hud_health_trail < clamped_health) hud_health_trail = (int16_t)clamped_health;
            }
        }
        hud_trail_tick = tick;
    }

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
    if (hud_shield_trail > clamped_shield) {
        int cur_w = clamped_shield * 60 / (SHIELD_MAX * 16);
        int tr_w = (hud_shield_trail * 60 + SHIELD_MAX * 16 - 1) / (SHIELD_MAX * 16);
        if (tr_w > 60) tr_w = 60;
        if (tr_w > cur_w) hud_rect(fb, x + 2 + cur_w, 19, tr_w - cur_w, 2, 1);
    }
    if (hud_health_trail > clamped_health) {
        int cur_w = clamped_health * 60 / (HEALTH_MAX * 16);
        int tr_w = (hud_health_trail * 60 + HEALTH_MAX * 16 - 1) / (HEALTH_MAX * 16);
        if (tr_w > 60) tr_w = 60;
        if (tr_w > cur_w) hud_rect(fb, x + 2 + cur_w, 29, tr_w - cur_w, 2, 1);
    }
    if (extra > 0) {
        int first = extra > SHIELD_MAX * 16 ? SHIELD_MAX * 16 : extra;

        hud_rect(fb, x + 2, 11, (first * 60 + SHIELD_MAX * 16 - 1) / (SHIELD_MAX * 16), 1, 2);
        if (extra > first)
            hud_rect(fb, x + 2, 8, ((extra - first) * 60 + SHIELD_MAX * 16 - 1) /
                     (SHIELD_MAX * 16), 2, 3);
    } else if (shield <= 0 && (tick & 4)) {
        hud_rect(fb, x + 2, 11, 60, 1, 3);
    } else if (shield > 0 && shield < (SHIELD_MAX * 16) / 4 && (tick & 4)) {
        /* Low-shield warning pulse around shield bar border. */
        hud_rect(fb, x + 2, 11, 60, 1, 2);
        hud_rect(fb, x + 2, 20, 60, 1, 2);
        hud_rect(fb, x - 1, 11, 1, 10, 3);
        hud_rect(fb, x + 64, 11, 1, 10, 3);
    }
    if (shield <= 0) hud_text(fb, x - 2, 33, "SHIELDS DOWN", 3);
    else if (extra > 0) hud_text(fb, x - 2, 33, "OVERSHIELD", 3);
}

static void visor_border_flash(uint32_t *fb, const actor *me, int depth)
{
    uint32_t tick = HUD_FIELD(tick);
    int x0 = 5 + depth;
    int x1 = VBE_W - 8 + depth;
    int w = x1 - x0 + 3;
    int seg;

    if (!me->visor_flash_ticks || !me->visor_flash_kind) return;
    if (me->visor_flash_kind == 1) {
        /* Hit shimmer: crisp 2 px foreground perimeter in shade 2 with corner emphasis. */
        int corner = me->visor_flash_ticks > 2 ? 3 : 2;
        hud_rect(fb, x0, 2, w, 2, 2);
        hud_rect(fb, x0, VBE_H - 4, w, 2, 2);
        hud_rect(fb, x0, 4, 2, VBE_H - 8, 2);
        hud_rect(fb, x1 + 1, 4, 2, VBE_H - 8, 2);
        hud_rect(fb, x0, 2, 18, 2, corner);
        hud_rect(fb, x1 - 15, 2, 18, 2, corner);
        hud_rect(fb, x0, VBE_H - 4, 18, 2, corner);
        hud_rect(fb, x1 - 15, VBE_H - 4, 18, 2, corner);
    } else if (me->visor_flash_kind == 2) {
        /* Shield pop: bright shade-3 dashed crackle around the visor perimeter. */
        for (seg = 0; seg < w; seg += 12) {
            if (((seg >> 3) + (int)tick) & 3) {
                int len = seg + 8 <= w ? 8 : w - seg;
                hud_rect(fb, x0 + seg, 2, len, 3, 3);
                hud_rect(fb, x0 + seg, VBE_H - 5, len, 3, 3);
            }
        }
        for (seg = 6; seg < VBE_H - 6; seg += 10) {
            if (((seg >> 3) + (int)tick + 1) & 3) {
                int len = seg + 6 <= VBE_H - 6 ? 6 : VBE_H - 6 - seg;
                hud_rect(fb, x0, seg, 3, len, 3);
                hud_rect(fb, x1, seg, 3, len, 3);
            }
        }
    } else if (me->visor_flash_kind == 3) {
        /* Shield recharge: subtle rising edge ticks synced to bottom-to-top wipe row. */
        int band_y = VBE_H - 14 - (((int)(me->shield_recharge_row & 31) * (VBE_H - 28)) >> 5);
        hud_rect(fb, x0, band_y, 2, 10, 3);
        hud_rect(fb, x1 + 1, band_y, 2, 10, 3);
        if (band_y + 14 < VBE_H - 4) {
            hud_rect(fb, x0, band_y + 14, 2, 8, 2);
            hud_rect(fb, x1 + 1, band_y + 14, 2, 8, 2);
        }
        if (band_y + 26 < VBE_H - 4) {
            hud_rect(fb, x0, band_y + 26, 2, 6, 1);
            hud_rect(fb, x1 + 1, band_y + 26, 2, 6, 1);
        }
    }
}

#ifdef HALO_LOW_BATTERY_WARNINGS
/* Local presentation state, shared by the two eyes; no match-state mutation. */
static uint32_t battery_warning_at;
static uint8_t battery_warning_key = UINT8_MAX;

static void draw_low_battery_warning(uint32_t *fb, const actor *me, int weapon, int center)
{
    unsigned key = (unsigned)(me - hud_actors()) * 64 + weapon * 2 + me->slot;
    unsigned period = visor_low_battery[weapon].period;
    unsigned length = visor_low_battery[weapon].length;
    unsigned cycle, phase, shade;
    unsigned battery = me->clip[me->slot];

    if (!me->alive || !period || !battery || battery > visor_low_battery[weapon].cutoff * 10u) {
        battery_warning_key = UINT8_MAX;
        return;
    }
    if (battery_warning_key != key || HUD_FIELD(tick) < battery_warning_at) {
        battery_warning_key = (uint8_t)key;
        battery_warning_at = HUD_FIELD(tick);
    }
    /* Authored seconds are quantized to 1/400 s, exact for these source tags. */
    phase = (((HUD_FIELD(tick) - battery_warning_at) % period) * 400u / TICK_HZ) % period;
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
    v = hud_vehicle(me->vehicle);
    if (v->kind != HALO_V_WARTHOG && v->kind != HALO_V_ROCKET_HOG) return;
    for (seat = SEAT_GUNNER; seat <= SEAT_PASSENGER; ++seat) {
        int index = v->seat[seat], i;
        int x = 274 + depth;
        const actor *rider;

        if (index < 0 || index >= MAX_ACTORS) continue;
        rider = &hud_actors()[index];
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
        (me->vehicle >= 0 && !hud_personal_weapon(me)))
        battery_warning_key = UINT8_MAX;
#endif
    if (me->vehicle >= 0 && !hud_personal_weapon(me)) {
        const vehicle *v = hud_vehicle(me->vehicle);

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
    if (hud_personal_weapon(me)) {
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
        hud_number(fb, score_x + 26, score_y, HUD_TEAM_SCORE()[me->team], 3);
        hud_text(fb, score_x + 49, score_y, "-", 2);
        hud_number(fb, score_x + 58, score_y, HUD_TEAM_SCORE()[me->team ^ 1], 3);
    }
    if (game.setup.rule == RULE_RACE) {
        const nav_point *target = HUD_RACE_TARGET((int)(me - hud_actors()));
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
    if (me->vehicle >= 0 && !hud_personal_weapon(me)) {
        int kind = hud_vehicle(me->vehicle)->kind;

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
        visor_draw_reticle(fb, aim - 8, 104, &visor_reticles[weapon][0],
                           &visor_reticles[weapon][1], halo_hud_targeted);
#ifdef HALO_LOW_BATTERY_WARNINGS
        draw_low_battery_warning(fb, me, weapon, aim);
#endif
        if (me->hit_marker) visor_draw(fb, aim - 4, 108, &visor_hit_marker);
        visor_target_status(fb, aim);
    }
    visor_streak_banner(fb, mid);
    if (me->carrying == CARRY_ODDBALL) hud_text(fb, mid - 33, 30, "SELECT DROP", 3);
    else if (me->carrying >= 0) hud_text(fb, mid - 42, 30, "RETURN TO BASE", 3);
    if (game.setup.rule == RULE_BEACON) {
        const beacon *own = &HUD_BEACONS()[me->team];
        const beacon *enemy = &HUD_BEACONS()[me->team ^ 1];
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
        const beacon *ball = &HUD_BEACONS()[CARRY_ODDBALL];
        const char *status;

        if (HUD_FIELD(tick) < ODDBALL_START) {
            hud_text(fb, 12 + depth, 47, "SKULL IN", 3);
            hud_number(fb, 66 + depth, 47, (ODDBALL_START - HUD_FIELD(tick) + TICK_HZ - 1) / TICK_HZ, 3);
        } else {
            unsigned bearing = (fx_atan2(ball->x - me->x, ball->z - me->z) - (me->yaw16 >> 4) + 128) & 1023u;
            static const char *const labels[] = {"SKULL AHEAD", "SKULL RIGHT", "SKULL BEHIND", "SKULL LEFT"};

            status = ball->carrier < 0 ? labels[bearing >> 8] : me->carrying == CARRY_ODDBALL ? "YOU HAVE THE SKULL" :
                hud_actors()[ball->carrier].team == me->team ? "ALLY HAS THE SKULL" : "ENEMY HAS THE SKULL";
            hud_text(fb, 12 + depth, 47, status, 3);
        }
    } else if (game.setup.rule == RULE_ZONE && arena.head->zones) {
        const zone_point *hill = &arena.zones[HUD_FIELD(zone_index)];
        const char *status;

        if (world_in_hill(hill, me))
            status = HUD_FIELD(zone_owner) == 3 ? "HILL CONTESTED" : "IN THE HILL";
        else {
            unsigned bearing = (fx_atan2(hill->x - me->x, hill->z - me->z) - (me->yaw16 >> 4) + 128) & 1023u;
            static const char *const labels[] = {"HILL AHEAD", "HILL RIGHT", "HILL BEHIND", "HILL LEFT"};

            status = labels[bearing >> 8];
        }
        hud_text(fb, 12 + depth, 47, status, 3);
        if (game.setup.moving_hill) {
            hud_number(fb, 12 + depth, 58, 60 - HUD_FIELD(zone_move) / TICK_HZ, 2);
            hud_text(fb, 30 + depth, 58, "SEC TO HILL MOVE", 2);
        }
    }
    if (me->teleport_blocked)
        hud_text(fb, mid - 51, 69, "TELEPORT BLOCKED", 3);
    else if (me->telefrag)
        hud_text(fb, mid - 48, 69, "CLEAR TELEPORTER", 3);
    if (me->teleport_flash) {
        int shade = me->teleport_flash > TICK_HZ / 2 ? 3 : 2;
        int tx0 = 5 + depth;
        int tx1 = VBE_W - 7 + depth;
        hud_rect(fb, tx0, 0, tx1 - tx0 + 2, 2, shade);
        hud_rect(fb, tx0, 2, 2, 38, shade);
        hud_rect(fb, tx1, 2, 2, 38, shade);
    }
    visor_border_flash(fb, me, depth);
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

static void draw_needler_overlay(uint32_t *fb, unsigned recoil, unsigned rounds, int dx, int dy)
{
    static int previous_pose = -1;
    static unsigned previous_rounds;
    const halo_needler_pose *pose = &halo_needler_poses[recoil];
    int column, x = (int)pose->x + dx;
    int word_off = dy >= 0 ? (dy >> 4) : -(((-dy) + 15) >> 4);
    int sh = (dy - (word_off << 4)) << 1;
    int rsh = 32 - sh;
    int base_row = (int)pose->row + word_off;

    if (rounds > HALO_NEEDLER_ROUNDS) rounds = HALO_NEEDLER_ROUNDS;
    if (previous_pose != (int)recoil || previous_rounds != rounds) {
        load_needler_overlay(pose, rounds);
        previous_pose = (int)recoil;
        previous_rounds = rounds;
    }
    for (column = 0; column < pose->width; ++column, ++x) {
        const uint32_t *pixels = needler_overlay + column * pose->rows;
        uint32_t *col_fb;
        unsigned i;

        if ((unsigned)x >= VBE_W) continue;
        col_fb = fb + x * STRIDE;
        if (!sh) {
            for (i = 0; i < pose->rows; ++i) {
                int dst_row = base_row + (int)i;
                if (pixels[i] && (unsigned)dst_row < VBE_H / 16)
                    blend_gun_word(col_fb + dst_row, pixels[i]);
            }
        } else {
            for (i = 0; i < pose->rows; ++i) {
                if (pixels[i]) {
                    int dst_row = base_row + (int)i;
                    uint32_t lo = pixels[i] << sh;
                    uint32_t hi = pixels[i] >> rsh;
                    if (lo && (unsigned)dst_row < VBE_H / 16)
                        blend_gun_word(col_fb + dst_row, lo);
                    if (hi && (unsigned)(dst_row + 1) < VBE_H / 16)
                        blend_gun_word(col_fb + dst_row + 1, hi);
                }
            }
        }
    }
}

static inline unsigned arm_mask_bit(const halo_arm_mask *mask, unsigned bx, unsigned by)
{
    unsigned idx = by * mask->w + bx;
    return (mask->bits[idx >> 3] >> (idx & 7u)) & 1u;
}

static inline void hud_put_px(uint32_t *fb, int x, int y, uint32_t shade)
{
    uint32_t *w;
    unsigned sh;

    if ((unsigned)x >= VBE_W || (unsigned)y >= VBE_H) return;
    w = fb + x * STRIDE + (y >> 4);
    sh = (unsigned)(y & 15) << 1;
    *w = (*w & ~(3u << sh)) | (shade << sh);
}

/* 1P weapon muzzle flashes, Plasma Pistol charge core, and overheat vent steam/sparks. */
static void draw_fp_weapon_fx(uint32_t *fb, const actor *me, int weapon, int dx, int dy, int flash)
{
    static const uint16_t muzzle_x[WEAPON_COUNT] = { 232, 224, 218, 222, 228, 250, 234, 218, 240, 216 };
    static const uint8_t  muzzle_y[WEAPON_COUNT] = { 142, 144, 130, 134, 134, 142, 146, 142, 148, 146 };
    uint32_t tick = HUD_FIELD(tick);
    int mx = (int)muzzle_x[weapon] + dx;
    int my = (int)muzzle_y[weapon] + dy;
    int firing = (!me->reload && !me->melee && !me->swap) &&
                 (me->fire_flash > 0 || flash == HALO_PRESENT_FIRE ||
                  (weapon == HALO_W_PLASMA_PISTOL && me->charge_release >= HALO_PP_RELEASE_TICKS - 3));

    /* 1P Muzzle Flash: crisp starburst rays (no dotted circle stamp); skip Needler/Flamethrower
     * since they already draw dedicated source-derived muzzle flash sprites. */
    if (firing && weapon != HALO_W_NEEDLER && weapon != HALO_W_FLAMETHROWER) {
        int big = weapon == HALO_W_SHOTGUN || weapon == HALO_W_SNIPER_RIFLE ||
                  weapon == HALO_W_ROCKET_LAUNCHER || weapon == HALO_W_FUEL_ROD ||
                  (weapon == HALO_W_PLASMA_PISTOL && me->charge_release > 0);
        int rad = big ? 14 : 9;
        int decay = me->fire_flash > 0 ? (int)me->fire_flash : 3;
        int r = (rad * (decay > 3 ? 3 : decay)) / 3;
        int k;

        int r23, r34;

        if (r < 4) r = 4;
        r23 = (r * 2) / 3;
        r34 = (r * 3) >> 2;
        /* Bright starburst rays along 8 directions with subtle dark base accent for bright walls. */
        for (k = -r; k <= r; ++k) {
            int ak = k < 0 ? -k : k;
            int diag = (k * 45) >> 6;
            uint32_t sh = ak <= r23 ? 3 : 2;
            hud_put_px(fb, mx + k, my, sh);
            hud_put_px(fb, mx, my + k, sh);
            if (ak <= r34) {
                hud_put_px(fb, mx + diag, my + diag, sh);
                hud_put_px(fb, mx + diag, my - diag, sh);
            }
            if (ak <= 2) {
                hud_put_px(fb, mx + k, my - 1, 3);
                hud_put_px(fb, mx + k, my + 1, 3);
                hud_put_px(fb, mx - 1, my + k, 3);
                hud_put_px(fb, mx + 1, my + k, 3);
            }
        }
    }

    /* 1P Plasma Pistol Charge Orb: organic pulsing plasma core + crackling arcs between prongs. */
    if (weapon == HALO_W_PLASMA_PISTOL && me->charge >= 4 && !me->reload && !me->melee) {
        int ch = me->charge > HALO_PP_CHARGE ? HALO_PP_CHARGE : (int)me->charge;
        int r = 3 + (ch * 7) / HALO_PP_CHARGE + ((ch >= HALO_PP_CHARGE && (tick & 1u)) ? 2 : 0);
        int r2 = r * r;
        int core2 = r2 / 3;
        int x, y;

        for (y = -r; y <= r; ++y) {
            for (x = -r; x <= r; ++x) {
                int d2 = x * x + y * y;
                if (d2 <= r2) {
                    uint8_t n = halo_shield_noise[((unsigned)(x + 16) * 3u + (unsigned)(y + 16) * 5u + tick * 7u) & 63u];
                    if (d2 <= core2) hud_put_px(fb, mx + x, my + y, 3);
                    else if (n >= 2) hud_put_px(fb, mx + x, my + y, 3);
                    else if (n == 1) hud_put_px(fb, mx + x, my + y, 2);
                }
            }
        }
        if (ch >= HALO_PP_CHARGE) {
            int sp;
            for (sp = 0; sp < 6; ++sp) {
                static const int8_t sx[6] = { 1, -1, 1, -1, 0, 0 };
                static const int8_t sy[6] = { 1, 1, -1, -1, 1, -1 };
                int len = r + 3 + (int)((tick + (unsigned)sp) & 3u);
                int k;
                for (k = r - 1; k <= len; ++k) {
                    int px = mx + sx[sp] * k;
                    int py = my + sy[sp] * k;
                    hud_put_px(fb, px, py, (k == len) ? 2 : 3);
                }
            }
        }
    }

    /* 1P Overheat Venting Plumes: soft billowing plasma steam & hot embers rising from vents. */
    if (me->heat_lock[me->slot] > 0 && !me->reload && !me->melee) {
        int vent = (int)me->heat_lock[me->slot];
        int p;

        for (p = 0; p < 7; ++p) {
            int phase = (int)((tick * 3u + (unsigned)p * 5u) & 31u);
            int px = mx - 8 + ((p * 9) % 24) + ((phase & 4) ? 2 : -1);
            int py = my - 2 - phase - (p & 3) * 2;
            int pr = phase < 10 ? 5 : (phase < 22 ? 4 : 3);
            int pr2 = pr * pr;
            int pr2_half = pr2 >> 1;
            int ux, uy;

            if (vent < 8 && phase > 16) continue;
            for (uy = -pr; uy <= pr; ++uy) {
                for (ux = -pr; ux <= pr; ++ux) {
                    int d2 = ux * ux + uy * uy;
                    uint8_t n;
                    if (d2 > pr2) continue;
                    n = halo_shield_noise[((unsigned)(ux + px) * 3u + (unsigned)(uy + py) * 5u + tick * 7u) & 63u];
                    if (n < 2) continue;
                    if (phase < 12 && d2 <= pr2_half) hud_put_px(fb, px + ux, py + uy, 3);
                    else hud_put_px(fb, px + ux, py + uy, n == 3 ? 2 : 1);
                }
            }
        }
    }
}

/* Paint 1P arm-only Fresnel shield static in exact lockstep with (dx, dy). */
static void draw_fp_arm_shield(uint32_t *fb, const actor *me, int weapon, int is_fire_pose, int dx, int dy)
{
    int kind = me->shield_fx_ticks > 0 ? me->shield_fx_kind : 0;
    int overshield = !kind && me->bonus_shield > 0;
    const halo_arm_mask *mask;
    uint32_t tick;
    int wipe_by = 0;
    unsigned bx, by;

    if (!kind && !overshield) return;
    if (weapon < 0 || weapon >= WEAPON_COUNT) return;
    mask = halo_fp_arm_masks[weapon][is_fire_pose ? 1 : 0];
    if (!mask || !mask->bits || !mask->w || !mask->h) return;

    tick = HUD_FIELD(tick);
    if (kind == 3) {
        wipe_by = (int)mask->h - 1 - (((int)(me->shield_recharge_row & 31) * (int)mask->h) >> 5);
    }

    for (by = 0; by < mask->h; ++by) {
        int sy = (int)mask->y0 + (int)(by << 1) + dy;

        if (sy <= -2 || sy >= VBE_H) continue;
        if (kind == 3 && (int)by < wipe_by) continue;
        for (bx = 0; bx < mask->w; ++bx) {
            int sx, shade = 0;
            uint8_t n;

            if (!arm_mask_bit(mask, bx, by)) continue;
            sx = (int)mask->x0 + (int)(bx << 1) + dx;
            if (sx <= -2 || sx >= VBE_W) continue;
            n = halo_shield_noise[(bx * 3u + by * 5u + tick * 7u) & 63u];

            if (kind == 1) {
                shade = n >= 2 ? 3 : (n == 1 && me->shield_fx_ticks > 2 ? 2 : 0);
            } else if (kind == 2) {
                shade = ((bx ^ by ^ tick) & 1u) ? (n ? 3 : 2) : (n >= 2 ? 3 : 0);
            } else if (kind == 3) {
                if ((int)by <= wipe_by + 4) shade = n >= 1 ? 3 : 2;
                else if (n == 3 && (((bx + by + tick) & 3u) == 0)) shade = 2;
            } else {
                /* Overshield: crisp bright-red Fresnel edge shimmer on arm boundary blocks. */
                int is_edge = bx == 0 || bx + 1 == mask->w || by == 0 || by + 1 == mask->h ||
                              !arm_mask_bit(mask, bx - 1, by) || !arm_mask_bit(mask, bx + 1, by) ||
                              !arm_mask_bit(mask, bx, by - 1) || !arm_mask_bit(mask, bx, by + 1);
                if (is_edge) shade = n >= 1 ? 3 : 2;
                else if (n == 3 && (((bx + (by << 1) + tick) & 7u) == 0)) shade = 2;
            }

            if (shade) {
                uint32_t bits2 = (uint32_t)shade | ((uint32_t)shade << 2);
                put_rows(fb, sx, sy, bits2, 0xFu);
                put_rows(fb, sx + 1, sy, bits2, 0xFu);
            }
        }
    }
}

static void draw_halo_weapon(uint32_t *fb, const actor *me, int weapon, int parallax, int flash)
{
    static const int8_t bob_x[16] = { 0, 1, 1, 2, 2, 2, 1, 1, 0, -1, -1, -2, -2, -2, -1, -1 };
    static const int8_t bob_y[16] = { 0, 1, 2, 3, 3, 2, 1, 0, 0, 1, 2, 3, 3, 2, 1, 0 };
    static const int8_t kick_x[WEAPON_COUNT] = { 2, 1, 4, 4, 5, 4, 1, 1, 2, 1 };
    static const int8_t kick_y[WEAPON_COUNT] = { -7, -3, -10, -11, -10, -8, -3, -2, -5, -3 };
    static const int8_t pump_x[HALO_SHOTGUN_CHAMBER_TICKS] = { 0, -1, -2, -2, -2, -1, 0, 1, 1, 0 };
    static const int8_t pump_y[HALO_SHOTGUN_CHAMBER_TICKS] = { 2, 5, 8, 10, 10, 8, 4, 0, -2, -1 };
    static const int8_t bolt_x[10] = { 0, 1, 2, 3, 3, 2, 1, 0, 0, 0 };
    static const int8_t bolt_y[10] = { 0, 2, 5, 7, 8, 7, 5, 3, 2, 1 };
    static const int8_t melee_x[16] = { -2, -4, -6, -8, -8, -7, -5, -3, -2, -1, 0, 0, 0, 0, 0, 0 };
    static const int8_t melee_y[16] = { 1, 3, 5, 6, 5, 4, 3, 2, 1, 0, 0, 0, 0, 0, 0, 0 };
    int frame = 0, charge_pose = 0, release_pose = -1;
    int charge_flash = flash == HALO_PRESENT_CHARGED;
    int walk_dx = 0, walk_dy = 0;
    int recoil_dx = 0, recoil_dy = 0;
    int dx, dy;

    if (me->on_ground && (me->vx > 1024 || me->vx < -1024 || me->vz > 1024 || me->vz < -1024)) {
        unsigned wp = me->walk_phase & 15u;
        walk_dx = bob_x[wp];
        walk_dy = bob_y[wp];
    }

    if (me->throw_ticks) {
        int elapsed = HALO_THROW_TICKS - me->throw_ticks;
        int phase = me->throw_ticks > HALO_THROW_RELEASE ? (elapsed >= 3) : 2;

        dx = parallax + walk_dx - HALO_VIEWMODEL_X_CROP;
        dy = walk_dy;
        draw_gun(fb, halo_throw_poses[weapon * HALO_THROW_POSES + halo_throw_pose(me->throw_ticks)], dx, dy);
        halo_drawn_poses |= 1u << (HALO_GUN_FRAMES + phase);
        return;
    }

    /* Per-weapon recoil kick (with crisp chatter on full-auto weapons). */
    {
        int r = me->recoil_ticks;
        if (!r && flash == HALO_PRESENT_FIRE) r = 3;
        if (r > 0) {
            if (r > 4) r = 4;
            recoil_dx += (kick_x[weapon] * r) >> 2;
            recoil_dy += (kick_y[weapon] * r) >> 2;
            if (weapon == HALO_W_ASSAULT_RIFLE || weapon == HALO_W_PLASMA_RIFLE ||
                weapon == HALO_W_NEEDLER || weapon == HALO_W_FLAMETHROWER) {
                recoil_dx += (HUD_FIELD(tick) & 1u) ? 1 : -1;
            }
        }
    }

    /* Shotgun pump-action rack dip/snap synced with 10-tick chamber cycle. */
    if (weapon == HALO_W_SHOTGUN && me->shotgun_chamber > 0 &&
        me->shotgun_chamber <= HALO_SHOTGUN_CHAMBER_TICKS) {
        unsigned p = HALO_SHOTGUN_CHAMBER_TICKS - me->shotgun_chamber;
        recoil_dx += pump_x[p];
        recoil_dy += pump_y[p];
    }

    /* Sniper bolt cycle mid-cycle dip and return. */
    if (weapon == HALO_W_SNIPER_RIFLE && me->sniper_bolt > 0) {
        unsigned b = me->sniper_bolt < 10 ? me->sniper_bolt : 9;
        recoil_dx += bolt_x[b];
        recoil_dy += bolt_y[b];
    }

    if (me->melee) {
        unsigned m = MELEE_TIME > me->melee ? MELEE_TIME - me->melee : 0;
        frame = HALO_GUN_MELEE + (MELEE_TIME - me->melee) * 4 / MELEE_TIME;
        if (m < 16) {
            recoil_dx += melee_x[m];
            recoil_dy += melee_y[m];
        }
    } else if (me->reload) {
        unsigned duration = weapons[weapon].reload_ticks;

        if (duration && me->reload <= duration) {
            unsigned elapsed = duration - me->reload;
            frame = HALO_GUN_RELOAD + elapsed * 4 / duration;
            if (elapsed < 3) recoil_dy += (int)(elapsed + 1) * 2;
            else if (me->reload <= 3) recoil_dy += (int)me->reload * 2;
            else recoil_dy += 4;
        }
        if (weapon == HALO_W_SHOTGUN && me->shell_bump_ticks > 0) {
            int b = me->shell_bump_ticks > 4 ? 4 : me->shell_bump_ticks;
            recoil_dy -= b * 2;
            if (b > 1) recoil_dx -= 1;
        }
    } else if (me->swap) {
        recoil_dy += me->swap > 6 ? 18 : (int)me->swap * 3;
    } else if (weapon == HALO_W_PLASMA_PISTOL && (me->charge_release || charge_flash)) {
        release_pose = me->charge_release && !charge_flash ?
            (HALO_PP_RELEASE_TICKS - me->charge_release) * 4 / HALO_PP_RELEASE_TICKS : 0;
    } else if (me->fire_flash || flash == HALO_PRESENT_FIRE || flash == HALO_PRESENT_RECOIL) {
        frame = flash == HALO_PRESENT_FIRE || (flash != HALO_PRESENT_RECOIL &&
                me->fire_flash > HALO_FIRE_TICKS / 2) ? HALO_GUN_FIRE : HALO_GUN_RECOIL;
    } else if (weapon == HALO_W_PLASMA_PISTOL && me->charge >= 5) {
        charge_pose = 1 + (me->charge >= HALO_PP_CHARGE);
    }

    dx = parallax + walk_dx + recoil_dx - HALO_VIEWMODEL_X_CROP;
    dy = walk_dy + recoil_dy;

    if (release_pose >= 0) {
        draw_gun(fb, halo_pp_release_poses[release_pose], dx, dy);
    } else if (charge_pose) {
        draw_gun(fb, halo_pp_charge_poses[charge_pose - 1], dx, dy);
    } else if (weapon == HALO_W_NEEDLER && (frame <= HALO_GUN_RECOIL || frame == HALO_GUN_RELOAD)) {
        unsigned recoil = frame == HALO_GUN_FIRE || frame == HALO_GUN_RECOIL;

        if (frame == HALO_GUN_FIRE) draw_gun(fb, halo_needler_flash, dx, dy);
        draw_gun(fb, art_guns[weapon * HALO_GUN_FRAMES + recoil * HALO_GUN_RECOIL], dx, dy);
        draw_needler_overlay(fb, recoil, me->clip[me->slot], dx, dy);
    } else {
        if (weapon == HALO_W_FLAMETHROWER && (frame == HALO_GUN_FIRE || frame == HALO_GUN_RECOIL)) {
            draw_gun(fb, halo_flame_muzzle[(HUD_FIELD(tick) >> 1) & 3], dx, dy);
            halo_drawn_poses |= 1u << (HALO_GUN_FRAMES + 9);
        }
        draw_gun(fb, art_guns[weapon * HALO_GUN_FRAMES + frame], dx, dy);
    }
    if (frame <= HALO_GUN_RECOIL) {
        if (weapon == HALO_W_PLASMA_PISTOL) {
            int pose = release_pose >= 0 ? 5 + release_pose : charge_pose ? 2 : frame != 0;
            int battery = me->clip[me->slot] / 250;

            draw_gun(fb, halo_energy_gauges[pose][battery], dx, dy);
        } else if (weapon == HALO_W_PLASMA_RIFLE) {
            int heat = weapon_heat(me, &halo_weapon_rules[weapon]);

            draw_gun(fb, halo_energy_gauges[3 + (frame != 0)][heat / 400], dx, dy);
        }
    }
    if (weapon == HALO_W_ASSAULT_RIFLE && frame <= HALO_GUN_RECOIL) {
        unsigned rounds = me->clip[me->slot];
        unsigned recoil = frame != 0;
        /* The source strip runs counterclockwise from the up arrow. */
        unsigned heading = (((me->yaw16 >> 4) + 64) & 1023) >> 7;

        if (rounds > 99) rounds = 99;
        draw_gun(fb, halo_ar_digits[recoil][0][rounds / 10], dx, dy);
        draw_gun(fb, halo_ar_digits[recoil][1][rounds % 10], dx, dy);
        draw_gun(fb, halo_ar_arrows[recoil][heading], dx, dy);
    }
    /* Paint 1P arm-only Fresnel shield static in exact lockstep with (dx, dy). */
    if (release_pose < 0 && !charge_pose && frame <= HALO_GUN_RECOIL) {
        draw_fp_arm_shield(fb, me, weapon, frame != 0, dx, dy);
    }
    draw_fp_weapon_fx(fb, me, weapon, dx, dy, flash);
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
    const actor *me = &hud_actors()[player];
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
    personal_weapon |= hud_personal_weapon(me);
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
            draw_gun(fb, halo_carried_flags[me->carrying], parallax - (me->melee ? 18 : 0), me->melee ? 16 : 0);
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
        int shift = visor_depth;
        if (shift < -10) shift = -10;
        if (shift > 10) shift = 10;
        menu_damage_arrow(fb, direction >> 8, shift);
    }
#else
    (void)visor_depth;
    crosshair(fb, mid, VBE_H / 2, me->hit_marker ? 3 : 2);
    /* Shield bar across the top, health pips under it. */
    hud_rect(fb, 12 + parallax, 8, 102, 7, 1);
    hud_rect(fb, 13 + parallax, 9, 100, 5, 0);
    hud_rect(fb, 13 + parallax, 9, shield > 100 ? 100 : shield, 5, shield > 100 ? 3 : 2);
    if (shield < 25 && (HUD_FIELD(tick) & 4)) {
        hud_text(fb, 120 + parallax, 8, "SHIELD LOW", 3);
    }
    for (i = 0; i < 10; i++) {
        hud_rect(fb, 13 + parallax + i * 10, 17, 8, 3, health > i * 10 ? 3 : 1);
    }

    /* Weapon and ammunition, bottom right. */
    if (me->vehicle >= 0) {
        const vehicle *v = hud_vehicle(me->vehicle);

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
    hud_number(fb, 330 + parallax, 8, HUD_TEAM_SCORE()[me->team], 3);
    hud_text(fb, 344 + parallax, 8, "-", 1);
    hud_number(fb, 352 + parallax, 8, HUD_TEAM_SCORE()[me->team ^ 1], 2);
    draw_radar(fb, me, 340 + parallax, 20);
    if (me->carrying >= 0) {
        hud_text(fb, mid - 30, 24, "RUN IT HOME", 3);
    }
#endif
}

static void draw_wheel(uint32_t *fb, int selected, int sandbox, int depth)
{
    static const char *const names[8] = {
        "ZOOM", "GRENADE", "LIGHT", "CROUCH", "SCORES", "RELOAD", "MELEE", "PAUSE"
    };
    static const int8_t px[8] = { 0, 60, 84, 60, 0, -60, -84, -60 };
    static const int8_t py[8] = { -60, -42, 0, 42, 60, 42, 0, -42 };
    int i;

    for (i = 0; i < 8; i++) {
        const char *name = names[i];
        int x = 192 + depth + px[i] - 21, y = 112 + py[i];

        if (i == 7 && sandbox) {
            name = "NEXT GUN";
        }
        hud_rect(fb, x - 3, y - 3, 54, 13, i == selected ? 2 : 0);
        hud_text(fb, x, y, name, 3);
    }
}

void hud_wheel(uint32_t *fb, int selected, int sandbox)
{
    int depth = 0;

#ifdef HALO_IMPORT
    if (profile.stereo) {
        if (fb == plat_left()) depth = 5;
        else if (fb == plat_right()) depth = -5;
    }
#endif
    draw_wheel(fb, selected, sandbox, depth);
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
        const actor *a = &hud_actors()[i];
        int rank = count;
        int score = hud_player_rank_score(a);

        if (a->team >= 2) continue;
        while (rank > 0) {
            const actor *previous = &hud_actors()[ranked[rank - 1]];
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
        hud_number(fb, left + 40, 79, HUD_TEAM_SCORE()[0], 3);
        hud_text(fb, left + 127, 79, "BLUE", 2);
        hud_number(fb, left + 158, 79, HUD_TEAM_SCORE()[1], 3);
    }
    hud_rect(fb, left + 13, 91, 207, 1, 1);
    hud_text(fb, left + 14, 97, "RANK", 2);
    hud_text(fb, left + 51, 97, "PLAYER", 2);
    if (!game.setup.free_for_all) hud_text(fb, left + 116, 97, "TEAM", 2);
    hud_text(fb, left + 163, 97, score_label, 2);
    for (row = 0; row < count; ++row) {
        int index = ranked[row];
        const actor *a = &hud_actors()[index];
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
        const actor *a = &hud_actors()[i];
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

#ifdef HALO_COOPERATIVE_RENDER
void hud_draw_local_frame(int player, uint32_t *left, uint32_t *right, int depth,
                          int visor_depth, int flash, int scores, int wheel, int wedge)
{
    const actor *me = &game.actors[player];
    hud_snapshot snapshot;

    for (int i = 0; i < MAX_ACTORS; ++i) snapshot.actors[i] = game.actors[i];
    if (me->vehicle >= 0) snapshot.mounted = game.vehicles[me->vehicle];
    snapshot.personal_weapon = vehicle_has_personal_weapon(me);
    for (int i = 0; i < 3; ++i) snapshot.beacons[i] = game.beacons[i];
    for (unsigned frame = 0; frame < TRACKER_HISTORY; ++frame)
        for (unsigned i = 0; i < MAX_ACTORS; ++i)
            snapshot.tracker[frame][i] = tracker[frame][i];
    snapshot.race = game.setup.rule == RULE_RACE ? race_target(player) : 0;
    snapshot.tick = game.tick;
    snapshot.last_death_tick = game.last_death_tick;
    snapshot.last_death_victim = game.last_death_victim;
    snapshot.last_death_attacker = game.last_death_attacker;
    snapshot.team_score[0] = game.team_score[0];
    snapshot.team_score[1] = game.team_score[1];
    snapshot.zone_move = game.zone_move;
    snapshot.zone_index = game.zone_index;
    snapshot.zone_owner = game.zone_owner;
    snapshot.tracker_cursor = tracker_cursor;

    if (!profile.stereo && depth == 0 && visor_depth == 0) {
        view_draw(player, left, 0);
        hud_frame = &snapshot;
        hud_draw(player, left, 0, 0, flash);
        if (scores) {
            hud_scores(left, player, 0);
        } else if (wheel) {
            draw_wheel(left, wedge, game.setup.sandbox, 0);
        }
        hud_frame = 0;
        plat_copy_fb(right, left);
        return;
    }

    view_draw(player, left, right);
    hud_frame = &snapshot;
    hud_draw(player, left, depth, visor_depth, flash);
    hud_draw(player, right, -depth, -visor_depth, flash);
    if (scores) {
        hud_scores(left, player, visor_depth);
        hud_scores(right, player, -visor_depth);
    } else if (wheel) {
        draw_wheel(left, wedge, game.setup.sandbox, visor_depth);
        draw_wheel(right, wedge, game.setup.sandbox, -visor_depth);
    }
    hud_frame = 0;
}
#endif
