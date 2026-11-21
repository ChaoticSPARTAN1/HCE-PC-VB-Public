/* Small integer helpers. Everything is deterministic across machines. */
#include "game.h"

/* atan(i / 64) in angle units (1024 per turn), for i = 0..64. */
static const uint8_t atan_table[65] = {
    0, 3, 5, 8, 10, 13, 15, 18, 20, 23, 25, 28, 30, 32, 35, 37,
    40, 42, 44, 47, 49, 51, 54, 56, 58, 60, 62, 65, 67, 69, 71, 73,
    75, 77, 79, 81, 83, 85, 86, 88, 90, 92, 93, 95, 97, 98, 100, 101,
    103, 104, 106, 107, 109, 110, 111, 113, 114, 115, 116, 118, 119, 120, 121, 122,
    128
};

/* Angle whose sine is x and cosine is y, matching the renderer's yaw: 0 faces +z. */
int32_t fx_atan2(fx x, fx y)
{
    fx ax = x < 0 ? -x : x;
    fx ay = y < 0 ? -y : y;
    int32_t angle;

    if (ax == 0 && ay == 0) {
        return 0;
    }
    if (ax <= ay) {
        angle = atan_table[(ax >> 4) * 64 / ((ay >> 4) + 1)];
    } else {
        angle = 256 - atan_table[(ay >> 4) * 64 / ((ax >> 4) + 1)];
    }
    if (y < 0) {
        angle = 512 - angle;
    }
    if (x < 0) {
        angle = 1024 - angle;
    }
    return angle & 1023;
}

/* Octagonal estimate of a length: within about 3 percent, and no square root. */
fx fx_dist2d(fx dx, fx dz)
{
    fx a = dx < 0 ? -dx : dx;
    fx b = dz < 0 ? -dz : dz;
    fx hi = a > b ? a : b;
    fx lo = a > b ? b : a;

    return hi - (hi >> 5) + (lo >> 1) - (lo >> 4);
}

fx fx_dist3d(fx dx, fx dy, fx dz)
{
    return fx_dist2d(fx_dist2d(dx, dz), dy);
}

uint32_t game_rand(void)
{
    uint32_t x = game.rng;

    x ^= x << 13;
    x ^= x >> 17;
    x ^= x << 5;
    game.rng = x;
    return x;
}
