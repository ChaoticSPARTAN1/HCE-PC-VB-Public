/* Renderer benchmark: a camera laps the arena while every frame is timed. */
#include "platform.h"
#include "vbe.h"

extern const uint8_t arena_pack[];

static const char rom_info[32] __attribute__((section(".rominfo"), used)) =
    "IRONLIGHT BENCH     \0\0\0\0\0" "00" "IRLB" "\x01";

static vbe_level level;
static vbe_stats stats;

typedef struct {
    uint32_t magic;
    char     title[24];
    uint32_t bsp_size;
} pack_head;

int main(void)
{
    const uint32_t *table = (const uint32_t *)arena_pack;
    const uint8_t *arena = arena_pack + table[2];
    const pack_head *head = (const pack_head *)arena;
    const uint32_t *offsets = (const uint32_t *)(arena + 4 + 24 + 4 * 10);
    int32_t step = 0;

    plat_init();
    if (vbe_level_bind(&level, arena + offsets[0], head->bsp_size) != 0) {
        status_block.mode = 0xBAD;
        for (;;) {
        }
    }
    status_block.mode = 1;
    for (;;) {
        vbe_camera cam;
        uint32_t t0 = plat_ticks(), t1, dt, bucket;
        int32_t ang = (step * 8) & 1023;

        cam.x = (24 << 16) + vbe_sin_q16(ang) * 15;
        cam.z = (20 << 16) + vbe_sin_q16(ang + 256) * 13;
        cam.y = (2 << 16) - (1 << 14);
        cam.yaw = (ang + 512 + ((step >> 3) & 1) * 96) & 1023;
        cam.pitch = 0;
        cam.eye_half = 2100;
        cam.zoom_shift = 0;
        plat_wait_clear();
        vbe_render(&level, &cam, plat_left(), plat_right(), &stats);
        t1 = plat_ticks();
        status_block.render_ticks = (t1 - t0) & 0xFFFFu;
        plat_flip();
        dt = (plat_ticks() - t0) & 0xFFFFu;
        status_block.last_ticks = dt;
        if (status_block.frames > 8 && status_block.render_ticks > status_block.worst_ticks) {
            status_block.worst_ticks = status_block.render_ticks;
        }
        bucket = status_block.render_ticks / 100;
        status_block.hist[bucket > 15 ? 15 : bucket]++;
        status_block.frames++;
        step++;
    }
}
