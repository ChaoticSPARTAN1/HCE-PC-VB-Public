/* Benchmark ROM: renders each test camera in both eyes, displays the result
 * and stores per-frame times in cartridge SRAM for tools/read_results.py. */
#include "vbe.h"

#include "cams.h"

#define VIP_INTENB 0x01
#define VIP_INTCLR 0x02
#define VIP_DPCTRL 0x11
#define VIP_BRTA   0x12
#define VIP_BRTB   0x13
#define VIP_BRTC   0x14
#define VIP_REST   0x15
#define VIP_FRMCYC 0x17
#define VIP_XPCTRL 0x21

#define DP_DISP  0x0002
#define DP_RE    0x0100
#define DP_SYNCE 0x0200

#define FB_WORDS (VBE_W * VBE_FB_STRIDE)

static volatile uint16_t *const vip = (volatile uint16_t *)0x0005F800;
static volatile uint16_t *const column_table = (volatile uint16_t *)0x0003DC00;
static volatile uint8_t *const timer_low = (volatile uint8_t *)0x02000018;
static volatile uint8_t *const timer_high = (volatile uint8_t *)0x0200001C;
static volatile uint8_t *const timer_control = (volatile uint8_t *)0x02000020;
static volatile uint8_t *const sram = (volatile uint8_t *)0x06000000;

extern const uint8_t level_blob[];
extern const uint8_t level_blob_end[];

static const char rom_info[32] __attribute__((section(".rominfo"), used)) =
    "VBE BENCH           \0\0\0\0\0" "00" "VBEB" "\x01";

static uint16_t frame_ticks[VBE_BENCH_CAMERAS];

/* Provided here because the ROM links without a C library. */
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

    while (size--) {
        *d++ = *s++;
    }
    return target;
}

static void display_init(void)
{
    int i;

    vip[VIP_INTENB] = 0;
    vip[VIP_INTCLR] = 0xFFFF;
    vip[VIP_XPCTRL] = 0; /* VIP drawing off: software owns the framebuffers */
    for (i = 0; i < 512; i++) {
        column_table[i] = 0x3C; /* flat table, not yet checked on hardware */
    }
    vip[VIP_REST] = 0;
    vip[VIP_FRMCYC] = 0;
    vip[VIP_DPCTRL] = DP_SYNCE | DP_RE | DP_DISP;
    vip[VIP_BRTA] = 32;
    vip[VIP_BRTB] = 64;
    vip[VIP_BRTC] = 32;
}

static void timer_start(void)
{
    *timer_control = 0;
    *timer_low = 0xFF;
    *timer_high = 0xFF;
    *timer_control = 1; /* enabled, 100us per tick */
}

static uint16_t timer_stop(void)
{
    uint32_t count;

    *timer_control = 0;
    count = (uint32_t)*timer_low | ((uint32_t)*timer_high << 8);
    return (uint16_t)(0xFFFFu - count);
}

static void clear_words(volatile uint32_t *p)
{
    int i;

    for (i = 0; i < FB_WORDS; i++) {
        p[i] = 0;
    }
}

static void copy_words(volatile uint32_t *to, const volatile uint32_t *from)
{
    int i;

    for (i = 0; i < FB_WORDS; i++) {
        to[i] = from[i];
    }
}

/* Cartridge SRAM has an 8-bit bus on even addresses. */
static void store_results(void)
{
    static const char magic[4] = { 'V', 'B', 'E', '1' };
    uint32_t at = 0;
    int i;

    for (i = 0; i < 4; i++) {
        sram[at] = (uint8_t)magic[i];
        at += 2;
    }
    sram[at] = VBE_BENCH_CAMERAS;
    at += 2;
    for (i = 0; i < VBE_BENCH_CAMERAS; i++) {
        sram[at] = (uint8_t)frame_ticks[i];
        at += 2;
        sram[at] = (uint8_t)(frame_ticks[i] >> 8);
        at += 2;
    }
}

int main(void)
{
    static vbe_level level;
    static vbe_stats stats;
    uint32_t *const left0 = (uint32_t *)0x00000000;
    uint32_t *const left1 = (uint32_t *)0x00008000;
    uint32_t *const right0 = (uint32_t *)0x00010000;
    uint32_t *const right1 = (uint32_t *)0x00018000;
    int pass = 0;

    display_init();
    if (vbe_level_bind(&level, level_blob,
                       (uint32_t)(level_blob_end - level_blob)) != 0) {
        for (;;) {
        }
    }
    for (;;) {
        int i;

        for (i = 0; i < VBE_BENCH_CAMERAS; i++) {
            uint16_t ticks;

            timer_start();
            clear_words(left0);
            clear_words(right0);
            vbe_render(&level, &vbe_bench_cameras[i], left0, right0, &stats);
            ticks = timer_stop();
            if (pass == 0) {
                frame_ticks[i] = ticks;
            }
            copy_words(left1, left0);
            copy_words(right1, right0);
        }
        if (pass == 0) {
            store_results();
        }
        pass = 1;
    }
}
