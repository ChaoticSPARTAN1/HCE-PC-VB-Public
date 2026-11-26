/* Virtual Boy hardware layer.
 *
 * Buffer flip, as measured in Lemur (build/perf/probe): with drawing off the
 * display holds one buffer. Turning drawing on until the display changes shows
 * the finished back buffer intact and has the VIP clear the old front buffer,
 * so the game gets double buffering and a free clear. Not yet seen on hardware.
 */
#include "platform.h"

#define VIP_INTENB 0x01
#define VIP_FRAMESTART 0x0010
#define VIP_INTCLR 0x02
#define VIP_DPSTTS 0x10
#define VIP_DPCTRL 0x11
#define VIP_BRTA   0x12
#define VIP_BRTB   0x13
#define VIP_BRTC   0x14
#define VIP_REST   0x15
#define VIP_FRMCYC 0x17
#define VIP_XPSTTS 0x20
#define VIP_XPCTRL 0x21
#define VIP_BKCOL  0x38

#define DP_DISP   0x0002
#define DP_RE     0x0100
#define DP_SYNCE  0x0200
#define XP_XPEN   0x0002
#define XP_BUSY   0x000C
#define DP_BANK1  0x0030
#define DP_ANY    0x003C

static volatile uint16_t *const vip = (volatile uint16_t *)0x0005F800;
static volatile uint16_t *const column_table = (volatile uint16_t *)0x0003DC00;
static volatile uint16_t *const worlds = (volatile uint16_t *)0x0003D800;
static volatile uint8_t *const hw = (volatile uint8_t *)0x02000000;
static volatile uint8_t *const sram = (volatile uint8_t *)0x06000000;
static volatile uint8_t *const vsu = (volatile uint8_t *)0x01000000;

#define HW_CCR   0x00
#define HW_CCSR  0x04
#define HW_CDTR  0x08
#define HW_CDRR  0x0C
#define HW_SDLR  0x10
#define HW_SDHR  0x14
#define HW_TLR   0x18
#define HW_THR   0x1C
#define HW_TCR   0x20
#define HW_SCR   0x28

volatile game_status status_block;

static int back_bank = 1;
#ifdef HALO_PIPELINED_FLIP
static unsigned pending_front;
volatile uint32_t halo_flip_wait_ticks, halo_flip_metadata_ticks;
#endif

#ifdef HALO_IMPORT
#include "halo_music.h"
extern const uint8_t halo_menu_pcm[];
volatile uint32_t halo_music_position, halo_music_samples;
volatile uint32_t halo_effect_samples, halo_effect_signal;
volatile uint16_t halo_effect_completed_signal[128];
static const uint8_t *volatile effect_pcm;
static volatile unsigned effect_size, effect_wave;
static volatile uint8_t effect_loop;
volatile uint32_t halo_feedback_samples, halo_feedback_signal;
static const uint8_t *volatile feedback_pcm;
static volatile unsigned feedback_size;
static const uint8_t *volatile world_pcm;
static volatile unsigned world_cursor, world_size;
static volatile uint8_t world_levels[16];
static const uint8_t *volatile flame_pcm;
static volatile unsigned flame_size, flame_delay, flame_gain = 16;
volatile uint32_t halo_flame_samples, halo_flame_signal;
static volatile uint32_t clock_samples;
static const uint8_t *volatile engine_pcm;
static volatile unsigned engine_limit, engine_pitch;
static unsigned engine_cursor;
static uint32_t clock_bias;
static int sample_timer;
static volatile int music_active;
static volatile uint8_t audio_active_mask;

#define AUDIO_BIT_MUSIC    0x01u
#define AUDIO_BIT_FEEDBACK 0x02u
#define AUDIO_BIT_EFFECT   0x04u
#define AUDIO_BIT_FLAME    0x08u
#define AUDIO_BIT_ENGINE   0x10u
#define AUDIO_BIT_WORLD    0x20u

static inline uint32_t audio_irq_save(void)
{
    uint32_t psw;

    __asm__ volatile("stsr psw, %0\n\tsei" : "=r"(psw) :: "memory");
    return psw;
}

static inline void audio_irq_restore(uint32_t psw)
{
    __asm__ volatile("ldsr %0, psw" :: "r"(psw) : "cc", "memory");
}
#endif

/* The ROM links without a C library. */
void *memset(void *target, int value, unsigned long size)
{
    uint8_t *p = (uint8_t *)target;
    uint32_t word = (uint8_t)value * 0x01010101u;

    while (size && ((uint32_t)p & 3)) {
        *p++ = (uint8_t)value;
        size--;
    }
    while (size >= 4) {
        *(uint32_t *)p = word;
        p += 4;
        size -= 4;
    }
    while (size) {
        *p++ = (uint8_t)value;
        size--;
    }
    return target;
}

void *memcpy(void *target, const void *source, unsigned long size)
{
    uint8_t *d = (uint8_t *)target;
    const uint8_t *s = (const uint8_t *)source;

    if ((((uint32_t)d | (uint32_t)s) & 3u) == 0) {
        while (size >= 16) {
            uint32_t *dw = (uint32_t *)d;
            const uint32_t *sw = (const uint32_t *)s;
            dw[0] = sw[0]; dw[1] = sw[1]; dw[2] = sw[2]; dw[3] = sw[3];
            d += 16; s += 16; size -= 16;
        }
        while (size >= 4) {
            *(uint32_t *)d = *(const uint32_t *)s;
            d += 4; s += 4; size -= 4;
        }
    }
    while (size--) {
        *d++ = *s++;
    }
    return target;
}

void plat_copy_fb(uint32_t *dst, const uint32_t *src)
{
    uint32_t *d = dst;
    const uint32_t *s = src;
    uint32_t *end = dst + 384 * 16;

    do {
        uint32_t w0 = s[0], w1 = s[1], w2 = s[2], w3 = s[3];
        uint32_t w4 = s[4], w5 = s[5], w6 = s[6], w7 = s[7];
        d[0] = w0; d[1] = w1; d[2] = w2; d[3] = w3;
        d[4] = w4; d[5] = w5; d[6] = w6; d[7] = w7;
        {
            uint32_t w8 = s[8], w9 = s[9], w10 = s[10], w11 = s[11];
            uint32_t w12 = s[12], w13 = s[13];
            d[8] = w8; d[9] = w9; d[10] = w10; d[11] = w11;
            d[12] = w12; d[13] = w13;
        }
        s += 16;
        d += 16;
    } while (d < end);
}

static uint32_t displayed_bank(void)
{
    uint32_t s;

    do {
        s = vip[VIP_DPSTTS] & DP_ANY;
    } while (s == 0);
    return (s & DP_BANK1) ? 1u : 0u;
}

void plat_init(void)
{
    int i;
    volatile uint32_t *fb;

    /* A peer can clock the cable before this console opens its link lobby. */
    hw[HW_CCSR] = 0xAA;
    hw[HW_CCR] = 0x80;
    vip[VIP_INTENB] = 0;
    vip[VIP_INTCLR] = 0xFFFF;
    vip[VIP_XPCTRL] = 0;
    for (i = 0; i < 512; i++) {
        column_table[i] = 0x3C; /* flat table, not yet checked on hardware */
    }
    worlds[31 * 16] = 0x0040;   /* first world is END: the VIP only clears */
    vip[VIP_BKCOL] = 0;
    vip[VIP_REST] = 0;
    vip[VIP_FRMCYC] = 0;
    vip[VIP_DPCTRL] = DP_SYNCE | DP_RE | DP_DISP;
    vip[VIP_BRTA] = 32;
    vip[VIP_BRTB] = 64;
    vip[VIP_BRTC] = 32;

    for (fb = (volatile uint32_t *)0; fb < (volatile uint32_t *)0x6000; fb++) {
        fb[0] = 0;
        fb[0x2000] = 0;
        fb[0x4000] = 0;
        fb[0x6000] = 0;
    }
    back_bank = (int)(displayed_bank() ^ 1u);

    /* Free-running 100us timer, counting down from 0xFFFF and reloading. */
    hw[HW_TCR] = 0;
    hw[HW_TLR] = 0xFF;
    hw[HW_THR] = 0xFF;
    hw[HW_TCR] = 1;
    status_block.magic = 0x4C524E49u; /* "INRL" */
}

typedef struct {
    uint16_t keys, clock;
} pad_transition;

#ifdef HALO_IMPORT
#define PAD_QUEUE_SIZE 128
#else
#define PAD_QUEUE_SIZE 32
#endif
#define PAD_CLOCK_HALF_RANGE 32768u
#define PAD_CLOCK_BACKLOG 10000u /* one second, matching the simulation limit */
static volatile pad_transition pad_queue[PAD_QUEUE_SIZE];
static volatile uint16_t pad_write, pad_read;
static volatile uint16_t pad_latest, pad_transfer_clock;
static volatile uint8_t pad_transfer;
static uint16_t pad_replayed;
static int pad_latch_on;
#ifdef HALO_IMPORT
static uint16_t pad_queue_limit = 32;
static volatile uint8_t pad_overflow;
#endif

static uint16_t pad_result(void)
{
    uint32_t forced = status_block.test_pad;

    return forced ? forced & 0xFFFFu : ((uint16_t)hw[HW_SDHR] << 8) | hw[HW_SDLR];
}

static uint16_t read_pad(void)
{
    hw[HW_SCR] = 0x84;
    while (hw[HW_SCR] & 0x02) {
    }
    return pad_result();
}

/* The interrupt is the producer except while main code masks FRAMESTART. */
static void record_pad(uint16_t keys, uint16_t clock)
{
    uint16_t write = pad_write;

    if (keys == pad_latest) return;
#ifdef HALO_IMPORT
    if ((uint16_t)(write - pad_read) >= pad_queue_limit) {
        pad_overflow = 1;
        return;
    }
#else
    if ((uint16_t)(write - pad_read) >= PAD_QUEUE_SIZE) return;
#endif
    pad_latest = keys;
    pad_queue[write & (PAD_QUEUE_SIZE - 1)].keys = keys;
    pad_queue[write & (PAD_QUEUE_SIZE - 1)].clock = clock;
    pad_write = write + 1;
}

/* Finish the previous asynchronous controller read, then begin the next. */
__attribute__((interrupt_handler)) void plat_pad_interrupt(void)
{
    vip[VIP_INTCLR] = VIP_FRAMESTART;
    if (hw[HW_SCR] & 0x02) return;
    if (pad_transfer) record_pad(pad_result(), pad_transfer_clock);
    pad_transfer_clock = (uint16_t)plat_ticks();
    hw[HW_SCR] = 0x84;
    pad_transfer = 1;
}

void plat_pad_buffer_enable(int enabled)
{
    if (pad_latch_on == enabled) return;
    vip[VIP_INTENB] = 0;
    pad_latch_on = enabled;
    pad_read = pad_write = 0;
    pad_transfer = 0;
#ifdef HALO_IMPORT
    pad_overflow = 0;
#endif
    if (enabled) {
        pad_replayed = pad_latest = read_pad();
        vip[VIP_INTCLR] = VIP_FRAMESTART;
        __asm__ volatile("ldsr r0, psw" ::: "cc", "memory");
        vip[VIP_INTENB] = VIP_FRAMESTART;
    }
}

/* Local history covers every 50-Hz change in the 2.5-second recovery window.
 * Link has the same logical 32-event capacity as before. */
void plat_pad_history_mode(int local)
{
#ifdef HALO_IMPORT
    pad_queue_limit = local ? PAD_QUEUE_SIZE : 32;
#else
    (void)local;
#endif
}

int plat_pad_history_lost(void)
{
#ifdef HALO_IMPORT
    return pad_overflow != 0;
#else
    return 0;
#endif
}

uint32_t plat_pad_resync(void)
{
    plat_pad_buffer_enable(0);
    plat_pad_buffer_enable(1);
    return pad_replayed;
}

/* Strictly older transitions seed held state; the cutoff event is retained.
 * Upper-word flag 1: trigger released; flag 2: Select changed in the prefix.
 * A producer snapshot bounds work to one physical queue. */
uint32_t plat_pad_trim(uint32_t now, uint32_t keep)
{
    uint16_t read = pad_read, write = pad_write;
    uint32_t flags = 0;

    while (read != write) {
        const volatile pad_transition *event = &pad_queue[read & (PAD_QUEUE_SIZE - 1)];
        uint16_t age = (uint16_t)(now - event->clock);

        if (age >= PAD_CLOCK_HALF_RANGE || age <= keep) break;
        if (pad_replayed & ~event->keys & PAD_R) flags |= 0x10000u;
        if ((pad_replayed ^ event->keys) & PAD_SELECT) flags |= 0x20000u;
        pad_replayed = event->keys;
        pad_read = ++read;
    }
    return pad_replayed | flags;
}

#ifdef HALO_COOPERATIVE_RENDER
/* The paused menu needs each edge, even when it is older than a match tick. */
int plat_pad_next(uint32_t *pad)
{
    uint16_t read = pad_read;

    if (!pad_latch_on || read == pad_write) return 0;
    *pad = pad_replayed = pad_queue[read & (PAD_QUEUE_SIZE - 1)].keys;
    pad_read = read + 1;
    return 1;
}
#endif

uint32_t plat_pad_tick(uint32_t clock, uint32_t fallback)
{
    uint16_t read, rising = 0;

    if (!pad_latch_on) return fallback;
    read = pad_read;
    while (read != pad_write) {
        const volatile pad_transition *event = &pad_queue[read & (PAD_QUEUE_SIZE - 1)];
        uint16_t age = (uint16_t)(clock - event->clock);

        if (age >= PAD_CLOCK_HALF_RANGE) break;
        /* Preserve a momentary pulse that both rose and fell inside this tick. */
        if (age < 400u && (rising & ~event->keys)) break;
        rising |= (uint16_t)(event->keys & ~pad_replayed);
        pad_replayed = event->keys;
        pad_read = ++read;
    }
    return pad_replayed;
}

uint32_t plat_pad(void)
{
    uint16_t clock;

    if (!pad_latch_on) return read_pad();
    vip[VIP_INTENB] = 0;
    if (pad_transfer) {
        while (hw[HW_SCR] & 0x02) {
        }
        record_pad(pad_result(), pad_transfer_clock);
        pad_transfer = 0;
    }
    clock = (uint16_t)plat_ticks();
    uint16_t sample = read_pad();
    record_pad(sample, clock);
    vip[VIP_INTENB] = VIP_FRAMESTART;
    return sample;
}

uint32_t plat_ticks(void)
{
    uint32_t low, high;
#ifdef HALO_IMPORT
    if (sample_timer) return clock_bias + clock_samples * 2;
#endif

    do {
        high = hw[HW_THR];
        low = hw[HW_TLR];
    } while (high != hw[HW_THR]);
    low = 0xFFFFu - ((high << 8) | low); /* differences need & 0xFFFF */
#ifdef HALO_IMPORT
    low += clock_bias;
#endif
    return low;
}

#ifdef HALO_IMPORT
static unsigned pcm_level(const uint8_t *pcm, unsigned sample)
{
    return (pcm[sample >> 1] >> ((sample & 1) << 2)) & 15;
}

/* Keep 8 as the silent DAC level while scaling the signed sample around it. */
static unsigned pcm_gain(unsigned level, unsigned gain)
{
    return (level * gain + 136 - 8 * gain) >> 4;
}

__attribute__((interrupt_handler)) void plat_music_interrupt(void)
{
    uint8_t active;

    hw[HW_TCR] = 0;
    hw[HW_TCR] = 4; /* Disable the timer and IRQ while clearing the zero flag. */
    hw[HW_TCR] = 9;
    ++clock_samples;
    active = audio_active_mask;
    if (!active) return;
    if (active & AUDIO_BIT_MUSIC) {
        unsigned index = halo_music_position;
        unsigned level = pcm_level(halo_menu_pcm, index);
        vsu[0x444] = (level << 4) | level;
        ++halo_music_samples;
        ++index;
        halo_music_position = index == HALO_MUSIC_END ? HALO_MUSIC_LOOP : index;
    } else if (active & AUDIO_BIT_FEEDBACK) {
        unsigned index = halo_feedback_samples;
        unsigned level = pcm_level(feedback_pcm, index);

        vsu[0x444] = (level << 4) | level;
        if (level != 8) ++halo_feedback_signal;
        halo_feedback_samples = ++index;
        if (index == feedback_size) {
            feedback_size = 0;
            audio_active_mask &= (uint8_t)~AUDIO_BIT_FEEDBACK;
            vsu[0x444] = 0x88;
        }
    }
    if (active & AUDIO_BIT_EFFECT) {
        unsigned index = halo_effect_samples;
        unsigned level = pcm_level(effect_pcm, index);

        vsu[0x404] = (level << 4) | level;
        if (level != 8) ++halo_effect_signal;
        ++index;
        if (index == effect_size) {
            if (effect_loop) {
                halo_effect_samples = 0;
            } else {
                halo_effect_samples = index;
                halo_effect_completed_signal[effect_wave] =
                    halo_effect_signal > UINT16_MAX ? UINT16_MAX : (uint16_t)halo_effect_signal;
                effect_size = 0;
                audio_active_mask &= (uint8_t)~AUDIO_BIT_EFFECT;
                vsu[0x404] = 0x88;
            }
        } else {
            halo_effect_samples = index;
        }
    }
    if (active & AUDIO_BIT_FLAME) {
        if (flame_delay) {
            --flame_delay;
        } else {
            unsigned index = halo_flame_samples;
            unsigned level = pcm_level(flame_pcm, index);
            unsigned gain = flame_gain;

            if (gain != 16) level = pcm_gain(level, gain);
            vsu[0x484] = (level << 4) | level;
            if (level != 8) ++halo_flame_signal;
            halo_flame_samples = index + 1 == flame_size ? 0 : index + 1;
        }
    }
    if (active & AUDIO_BIT_ENGINE) {
        unsigned cursor = engine_cursor;
        unsigned level = pcm_level(engine_pcm, cursor >> 8);

        vsu[0x4c4] = (level << 4) | level;
        cursor += engine_pitch;
        engine_cursor = cursor >= engine_limit ? cursor - engine_limit : cursor;
    }
    if (active & AUDIO_BIT_WORLD) {
        unsigned index = world_cursor;

        vsu[0x504] = world_levels[pcm_level(world_pcm, index)];
        world_cursor = ++index;
        if (index == world_size) {
            world_size = 0;
            audio_active_mask &= (uint8_t)~AUDIO_BIT_WORLD;
            vsu[0x504] = 0x88;
        }
    }
}

static void set_sample_timer(int on)
{
    uint32_t psw, now;

    if (on == sample_timer) return;
    psw = audio_irq_save();
    now = plat_ticks();
    hw[HW_TCR] = 0;
    hw[HW_TCR] = 4;
    clock_bias = now;
    clock_samples = 0;
    if (on) {
        hw[HW_TLR] = 1; /* One countdown tick and one reload tick at 100 us each. */
        hw[HW_THR] = 0;
        sample_timer = 1;
        hw[HW_TCR] = 9;
        __asm__ volatile("ldsr r0, psw" ::: "cc", "memory");
    } else {
        hw[HW_TLR] = 0xFF;
        hw[HW_THR] = 0xFF;
        sample_timer = 0;
        hw[HW_TCR] = 1;
        audio_irq_restore(psw);
    }
}

void plat_music_timer(int on)
{
    uint32_t psw;

    if (on == music_active) return;
    if (on) {
        plat_flame_loop(0, 0, 0);
        psw = audio_irq_save();
        feedback_size = 0;
        halo_music_position = halo_music_samples = 0;
        music_active = 1;
        audio_active_mask = (uint8_t)((audio_active_mask & ~AUDIO_BIT_FEEDBACK) | AUDIO_BIT_MUSIC);
        audio_irq_restore(psw);
        set_sample_timer(1);
    } else {
        psw = audio_irq_save();
        music_active = 0;
        audio_active_mask &= (uint8_t)~AUDIO_BIT_MUSIC;
        audio_irq_restore(psw);
        if (!audio_active_mask)
            set_sample_timer(0);
    }
}

void plat_audio_play(const uint8_t *pcm, unsigned count, unsigned wave)
{
    uint32_t psw = audio_irq_save();

    effect_size = 0;
    effect_loop = 0;
    effect_wave = wave;
    halo_effect_completed_signal[wave] = 0;
    effect_pcm = pcm;
    halo_effect_samples = halo_effect_signal = 0;
    vsu[0x404] = 0x88;
    effect_size = count;
    if (count)
        audio_active_mask |= AUDIO_BIT_EFFECT;
    else
        audio_active_mask &= (uint8_t)~AUDIO_BIT_EFFECT;
    audio_irq_restore(psw);
    if (count) set_sample_timer(1);
    else if (!audio_active_mask) set_sample_timer(0);
}

void plat_audio_loop(const uint8_t *pcm, unsigned count, unsigned wave)
{
    uint32_t psw = audio_irq_save();

    effect_size = 0;
    effect_loop = 0;
    vsu[0x404] = 0x88;
    if (pcm && count) {
        effect_wave = wave;
        effect_pcm = pcm;
        halo_effect_samples = halo_effect_signal = 0;
        effect_loop = 1;
        effect_size = count;
        audio_active_mask |= AUDIO_BIT_EFFECT;
    } else {
        audio_active_mask &= (uint8_t)~AUDIO_BIT_EFFECT;
    }
    audio_irq_restore(psw);
    if (pcm && count) set_sample_timer(1);
    else if (!audio_active_mask) set_sample_timer(0);
}

void plat_audio_stop_wave(unsigned wave)
{
    uint32_t psw = audio_irq_save();

    if (effect_size && effect_wave == wave) {
        effect_size = 0;
        effect_loop = 0;
        audio_active_mask &= (uint8_t)~AUDIO_BIT_EFFECT;
        vsu[0x404] = 0x88;
    }
    audio_irq_restore(psw);
    if (!audio_active_mask) set_sample_timer(0);
}

void plat_feedback_play(const uint8_t *pcm, unsigned count)
{
    uint32_t psw;

    if (music_active) return;
    psw = audio_irq_save();
    feedback_size = 0;
    audio_active_mask &= (uint8_t)~AUDIO_BIT_FEEDBACK;
    vsu[0x444] = 0x88;
    if (!count) {
        audio_irq_restore(psw);
        if (!audio_active_mask) set_sample_timer(0);
        return;
    }
    feedback_pcm = pcm;
    halo_feedback_samples = halo_feedback_signal = 0;
    feedback_size = count;
    audio_active_mask |= AUDIO_BIT_FEEDBACK;
    audio_irq_restore(psw);
    set_sample_timer(1);
}

void plat_world_play(const uint8_t *pcm, unsigned count, unsigned gain)
{
    uint32_t psw = audio_irq_save();

    world_size = 0;
    audio_active_mask &= (uint8_t)~AUDIO_BIT_WORLD;
    vsu[0x504] = 0x88;
    if (!count) {
        audio_irq_restore(psw);
        if (!audio_active_mask) set_sample_timer(0);
        return;
    }
    for (unsigned i = 0; i < sizeof world_levels; ++i)
        world_levels[i] = pcm_gain(i, gain) * 0x11;
    world_pcm = pcm;
    world_cursor = 0;
    world_size = count;
    audio_active_mask |= AUDIO_BIT_WORLD;
    audio_irq_restore(psw);
    set_sample_timer(1);
}

unsigned plat_world_elapsed(void)
{
    return world_size ? world_cursor : UINT32_MAX;
}

void plat_flame_loop(const uint8_t *pcm, unsigned count, unsigned delay)
{
    uint32_t psw = audio_irq_save();

    flame_size = 0;
    vsu[0x484] = 0x88;
    halo_flame_samples = halo_flame_signal = 0;
    flame_pcm = pcm;
    flame_delay = delay;
    flame_size = count;
    if (count)
        audio_active_mask |= AUDIO_BIT_FLAME;
    else
        audio_active_mask &= (uint8_t)~AUDIO_BIT_FLAME;
    audio_irq_restore(psw);
    if (count) set_sample_timer(1);
    else if (!audio_active_mask) set_sample_timer(0);
}

void plat_flame_gain(unsigned gain)
{
    flame_gain = gain;
}

void plat_engine_loop(const uint8_t *pcm, unsigned count, unsigned pitch)
{
    uint32_t psw = audio_irq_save();

    engine_limit = 0;
    vsu[0x4c4] = 0x88;
    if (count) {
        engine_pcm = pcm;
        engine_cursor = 0;
        engine_pitch = pitch;
        engine_limit = count << 8;
        audio_active_mask |= AUDIO_BIT_ENGINE;
    } else {
        audio_active_mask &= (uint8_t)~AUDIO_BIT_ENGINE;
    }
    audio_irq_restore(psw);
    if (count) set_sample_timer(1);
    else if (!audio_active_mask) set_sample_timer(0);
}

void plat_engine_pitch(unsigned pitch)
{
    engine_pitch = pitch;
}

int plat_feedback_busy(void)
{
    return feedback_size != 0;
}

int plat_audio_busy(void)
{
    int playing = effect_size != 0 && !effect_loop;

    if (!audio_active_mask)
        set_sample_timer(0);
    return playing;
}

int plat_audio_looping(unsigned wave)
{
    return effect_loop != 0 && effect_size != 0 && effect_wave == wave;
}
#endif

uint32_t *plat_left(void)
{
    return (uint32_t *)(back_bank ? 0x00008000 : 0x00000000);
}

uint32_t *plat_right(void)
{
    return (uint32_t *)(back_bank ? 0x00018000 : 0x00010000);
}

void plat_wait_clear(void)
{
    while (vip[VIP_XPSTTS] & XP_BUSY) {
    }
}

#ifdef HALO_PIPELINED_FLIP
void plat_flip_begin(void)
{
    pending_front = (unsigned)back_bank ^ 1u;
    vip[VIP_XPCTRL] = XP_XPEN;
}

void plat_flip_finish(void)
{
    uint32_t start = plat_ticks();

    while (displayed_bank() == pending_front) {
    }
    vip[VIP_XPCTRL] = 0;
    back_bank = (int)pending_front;
    halo_flip_wait_ticks = (plat_ticks() - start) & 0xffffu;
}
#endif

void plat_flip(void)
{
#ifdef HALO_PIPELINED_FLIP
    plat_flip_begin();
    plat_flip_finish();
#else
    uint32_t shown = displayed_bank();
    vip[VIP_XPCTRL] = XP_XPEN;
    while (displayed_bank() == shown) {
    }
    vip[VIP_XPCTRL] = 0;
    back_bank = (int)shown;
#endif
}

void plat_vsu_write(uint32_t reg, uint32_t value)
{
    vsu[reg] = (uint8_t)value;
}

void plat_wave_write(uint32_t table, const uint8_t *samples)
{
    volatile uint8_t *w = vsu + table * 0x80;
    int i;

    for (i = 0; i < 32; i++) {
        w[i * 4] = samples[i];
    }
}

static uint8_t link_armed;
static uint32_t link_released;

static unsigned link_elapsed(uint32_t start)
{
    return (plat_ticks() - start) & 0xFFFFu;
}

void plat_link_reset(void)
{
    uint32_t start = plat_ticks();

    /* Release COMCNT and inhibit COMCNT IRQ (both bit 7 and bit 5). */
    hw[HW_CCSR] = 0xAA;
    if (link_armed) {
        /* Keep external clock while letting any in-flight host-clocked byte finish. */
        hw[HW_CCR] = 0x90;
        while ((hw[HW_CCR] & 2) && link_elapsed(start) < 4) {}
    }
    if (hw[HW_CCR] & 2) {
        /* No host clocking: drain the local shift register cleanly. */
        start = plat_ticks();
        hw[HW_CCR] = 0x80;
        while ((hw[HW_CCR] & 2) && link_elapsed(start) < 20) {}
    } else {
        hw[HW_CCR] = 0x80;
    }
    link_armed = 0;
    link_released = plat_ticks();
}

int plat_link_exchange(uint8_t out, uint8_t *in, int host, unsigned wait_ticks)
{
    uint32_t start;

    if (host) {
        start = plat_ticks();
        while (hw[HW_CCSR] & 1) {
            if (link_elapsed(start) >= wait_ticks) return 0;
        }
        hw[HW_CDTR] = out;
        hw[HW_CCR] = 0x84; /* Start with the host's internal clock. */
        start = plat_ticks();
        while ((hw[HW_CCR] & 2) || !(hw[HW_CCSR] & 1)) {
            if (link_elapsed(start) >= 20000) return -1;
        }
        *in = hw[HW_CDRR];
    } else {
        if (!link_armed) {
            /* Leave COMCNT high long enough (~60 us) for the host to observe
             * completion without stalling 600 us/byte under the 5 kHz audio timer. */
            volatile int spin;
            for (spin = 0; spin < 160; ++spin) {}
            hw[HW_CDTR] = out;
            hw[HW_CCR] = 0x94; /* Arm with the guest's external clock. */
            hw[HW_CCSR] = 0xA8;
            link_armed = 1;
        }
        start = plat_ticks();
        while (hw[HW_CCR] & 2) {
            if (link_elapsed(start) >= wait_ticks) return 0;
        }
        *in = hw[HW_CDRR];
        hw[HW_CCSR] = 0xAA;
        link_released = plat_ticks();
        link_armed = 0;
    }
    return 1;
}

/* Cartridge SRAM has an 8-bit bus on even addresses. */
void plat_save_write(const uint8_t *data, uint32_t size)
{
    uint32_t i;

    for (i = 0; i < size; i++) {
        sram[i * 2] = data[i];
    }
}

int plat_save_read(uint8_t *data, uint32_t size)
{
    uint32_t i;

    for (i = 0; i < size; i++) {
        data[i] = sram[i * 2];
    }
    return 1;
}
