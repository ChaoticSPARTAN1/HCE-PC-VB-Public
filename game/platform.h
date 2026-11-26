/* Everything the game needs from the machine. platform_vb.c is the real target;
 * platform_host.c runs the same game code on a PC for tests and screenshots. */
#ifndef PLATFORM_H
#define PLATFORM_H

#include <stdint.h>

/* Pad bits, as the Virtual Boy controller reports them. */
#define PAD_A      0x0004
#define PAD_B      0x0008
#define PAD_R      0x0010
#define PAD_L      0x0020
#define PAD_RU     0x0040
#define PAD_RR     0x0080
#define PAD_LR     0x0100
#define PAD_LL     0x0200
#define PAD_LD     0x0400
#define PAD_LU     0x0800
#define PAD_START  0x1000
#define PAD_SELECT 0x2000
#define PAD_RL     0x4000
#define PAD_RD     0x8000

/* Written by the game so tests can read it from outside over the debug port. */
typedef struct {
    uint32_t magic;
    uint32_t frames;
    uint32_t last_ticks;   /* whole frame, 100us units */
    uint32_t sim_ticks;
    uint32_t render_ticks;
    uint32_t worst_ticks;
    uint32_t mode;
    uint32_t arena;
    uint32_t test_pad;     /* non-zero replaces the controller (debug port input) */
    uint32_t hist[16];     /* frame count by 10ms bucket */
#ifdef HALO_IMPORT
    uint32_t extra[19];
#else
    uint32_t extra[8];
#endif
} game_status;

extern volatile game_status status_block;

void      plat_init(void);
uint32_t  plat_pad(void);
void      plat_pad_buffer_enable(int enabled);
void      plat_pad_history_mode(int local);
int       plat_pad_history_lost(void);
uint32_t  plat_pad_resync(void);
#ifdef HALO_COOPERATIVE_RENDER
int       plat_pad_next(uint32_t *pad);
#endif
uint32_t  plat_pad_trim(uint32_t now, uint32_t keep);
uint32_t  plat_pad_tick(uint32_t clock, uint32_t fallback);
uint32_t  plat_ticks(void);          /* free-running, 100us units */
#ifdef HALO_IMPORT
void      plat_music_timer(int on);
void      plat_audio_play(const uint8_t *pcm, unsigned count, unsigned wave);
void      plat_audio_loop(const uint8_t *pcm, unsigned count, unsigned wave);
void      plat_audio_stop_wave(unsigned wave);
int       plat_audio_looping(unsigned wave);
void      plat_feedback_play(const uint8_t *pcm, unsigned count);
int       plat_feedback_busy(void);
void      plat_world_play(const uint8_t *pcm, unsigned count, unsigned gain);
unsigned  plat_world_elapsed(void);
void      plat_flame_loop(const uint8_t *pcm, unsigned count, unsigned delay);
void      plat_flame_gain(unsigned gain);
void      plat_engine_loop(const uint8_t *pcm, unsigned count, unsigned pitch);
void      plat_engine_pitch(unsigned pitch);
int       plat_audio_busy(void);
#endif
uint32_t *plat_left(void);           /* back buffer, cleared */
uint32_t *plat_right(void);
void      plat_copy_fb(uint32_t *dst, const uint32_t *src);
void      plat_wait_clear(void);     /* back buffer is ready to draw */
void      plat_flip(void);           /* show the back buffer */
#ifdef HALO_PIPELINED_FLIP
void      plat_flip_begin(void);     /* arm VIP after both eye buffers are ready */
void      plat_flip_finish(void);    /* wait before drawing in the previous front buffer */
#endif

/* Audio registers, by channel. */
void      plat_vsu_write(uint32_t reg, uint32_t value);
void      plat_wave_write(uint32_t table, const uint8_t *samples);

/* Link port: a one-byte exchange. Returns 1 and fills *in when it completed. */
int       plat_link_exchange(uint8_t out, uint8_t *in, int host, unsigned wait_ticks);
void      plat_link_reset(void);

/* Cartridge save memory. */
void      plat_save_write(const uint8_t *data, uint32_t size);
int       plat_save_read(uint8_t *data, uint32_t size);

#endif
