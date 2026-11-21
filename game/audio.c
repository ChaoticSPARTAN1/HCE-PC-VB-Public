/* Sound effects and a short original march on the Virtual Boy sound unit.
 *
 * Channels 1-2 play the music, 3-4 play tone effects, 6 plays noise effects.
 * The music and every effect here were written for this game.
 */
#include "game.h"

#define CH(n)     (0x400 + (n) * 0x40)
#define SxINT     0x00
#define SxLRV     0x04
#define SxFQL     0x08
#define SxFQH     0x0C
#define SxEV0     0x10
#define SxEV1     0x14
#define SxRAM     0x18
#define SSTOP     0x580

static uint8_t music_on;
static uint16_t music_at;
static uint8_t music_wait;

/* Frequency register values for two octaves of A minor, from A3 up. */
static const uint16_t notes[15] = {
    1640, 1687, 1729, 1768, 1804, 1834, 1864, 1890,
    1914, 1936, 1956, 1974, 1990, 2005, 2018
};

/* One bar per line: melody note (0 rest, else index + 1) at 8 steps per bar. */
static const uint8_t melody[64] = {
    1, 0, 3, 5, 8, 0, 7, 5,
    6, 0, 5, 3, 5, 0, 0, 0,
    1, 0, 3, 5, 8, 0, 10, 8,
    12, 0, 10, 8, 7, 0, 0, 0,
    8, 0, 10, 12, 10, 0, 8, 7,
    5, 0, 7, 8, 7, 0, 5, 3,
    1, 0, 5, 3, 6, 0, 5, 3,
    2, 0, 3, 0, 1, 0, 0, 0
};

static const uint8_t bass[16] = { 1, 1, 6, 6, 1, 1, 5, 5, 8, 8, 5, 5, 6, 6, 2, 1 };

static const uint8_t wave_soft[32] = {
    32, 38, 44, 49, 54, 58, 61, 63, 63, 63, 61, 58, 54, 49, 44, 38,
    32, 26, 20, 15, 10, 6, 3, 1, 1, 1, 3, 6, 10, 15, 20, 26
};
static const uint8_t wave_square[32] = {
    56, 56, 56, 56, 56, 56, 56, 56, 56, 56, 56, 56, 56, 56, 56, 56,
    8, 8, 8, 8, 8, 8, 8, 8, 8, 8, 8, 8, 8, 8, 8, 8
};

static void voice(int ch, uint32_t freq, uint32_t volume, uint32_t decay, uint32_t wave, uint32_t ms)
{
    uint32_t base = CH(ch);

    plat_vsu_write(base + SxLRV, volume * 0x11);
    plat_vsu_write(base + SxFQL, freq & 0xFF);
    plat_vsu_write(base + SxFQH, freq >> 8);
    plat_vsu_write(base + SxEV0, (volume << 4) | decay);
    plat_vsu_write(base + SxEV1, 1);
    if (ch < 5) {
        plat_vsu_write(base + SxRAM, wave);
    } else {
        plat_vsu_write(base + SxEV1, 1 | (wave << 4));
    }
    plat_vsu_write(base + SxINT, 0x80 | 0x20 | ms);
}

void audio_init(void)
{
    plat_vsu_write(SSTOP, 1);
    plat_wave_write(0, wave_soft);
    plat_wave_write(1, wave_square);
    music_at = 0;
    music_wait = 0;
}

void audio_music(int on)
{
    music_on = (uint8_t)on;
    if (!on) {
        plat_vsu_write(CH(0) + SxINT, 0);
        plat_vsu_write(CH(1) + SxINT, 0);
    }
}

static void music_tick(void)
{
    uint32_t note;

    if (!music_on || music_wait--) {
        return;
    }
    music_wait = 3;
    note = melody[music_at & 63];
    if (note) {
        voice(0, notes[note - 1], 6, 2, 0, 12);
    }
    if ((music_at & 3) == 0) {
        voice(1, notes[bass[(music_at >> 2) & 15] - 1] - 410, 5, 3, 1, 20);
    }
    music_at++;
}

void audio_tick(uint32_t events)
{
    music_tick();
    if (events & SFX_BOOM) {
        voice(5, 1400, 15, 4, 3, 28);
    } else if (events & SFX_HEAVY) {
        voice(5, 1700, 13, 2, 4, 14);
    } else if (events & SFX_SHOT) {
        voice(5, 1950, 11, 1, 1, 6);
    } else if (events & SFX_DEATH) {
        voice(5, 1500, 12, 3, 5, 18);
    }
    if (events & SFX_ENERGY) {
        voice(2, 1960, 11, 1, 1, 6);
    } else if (events & SFX_HURT) {
        voice(2, 1400, 10, 1, 1, 6);
    } else if (events & SFX_EMPTY) {
        voice(2, 1200, 7, 0, 1, 2);
    }
    if (events & SFX_PICKUP) {
        voice(3, 1930, 10, 2, 0, 8);
    } else if (events & SFX_RELOAD) {
        voice(3, 1500, 8, 1, 1, 4);
    } else if (events & SFX_SELECT) {
        voice(3, 1956, 10, 1, 0, 6);
    } else if (events & SFX_MOVE) {
        voice(3, 1834, 7, 0, 0, 3);
    } else if (events & SFX_BACK) {
        voice(3, 1640, 8, 1, 0, 5);
    } else if (events & SFX_ERROR) {
        voice(3, 1100, 10, 1, 1, 8);
    }
}
