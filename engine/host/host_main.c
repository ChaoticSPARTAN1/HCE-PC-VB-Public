/* Host harness: renders every camera in a list to raw VIP-layout PGM images. */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "vbe.h"

static uint32_t left_fb[VBE_W * VBE_FB_STRIDE];
static uint32_t right_fb[VBE_W * VBE_FB_STRIDE];

static void write_pgm(const char *path, const uint32_t *image)
{
    FILE *f = fopen(path, "wb");
    int x, y;

    if (!f) {
        fprintf(stderr, "cannot write %s\n", path);
        exit(1);
    }
    fprintf(f, "P5\n%d %d\n3\n", VBE_W, VBE_H);
    for (y = 0; y < VBE_H; y++) {
        for (x = 0; x < VBE_W; x++) {
            uint32_t word = image[x * VBE_FB_STRIDE + (y >> 4)];
            fputc((int)((word >> ((y & 15) * 2)) & 3u), f);
        }
    }
    fclose(f);
}

int main(int argc, char **argv)
{
    static vbe_level level;
    FILE *f;
    long size;
    void *blob;
    double x, y, z, eye;
    int yaw, pitch, index = 0;
    char path[512];

    if (argc != 4) {
        fprintf(stderr, "usage: %s level.bin cameras.txt outdir\n", argv[0]);
        return 2;
    }
    f = fopen(argv[1], "rb");
    if (!f) {
        return 1;
    }
    fseek(f, 0, SEEK_END);
    size = ftell(f);
    fseek(f, 0, SEEK_SET);
    blob = malloc((size_t)size);
    if (fread(blob, 1, (size_t)size, f) != (size_t)size) {
        return 1;
    }
    fclose(f);
    if (vbe_level_bind(&level, blob, (uint32_t)size) != 0) {
        fprintf(stderr, "bad level\n");
        return 1;
    }
    printf("{\"work_bytes\":%u,\"level_bytes\":%ld}\n", vbe_work_bytes(), size);

    f = fopen(argv[2], "r");
    if (!f) {
        return 1;
    }
    while (fscanf(f, "%lf %lf %lf %d %d %lf", &x, &y, &z, &yaw, &pitch, &eye) == 6) {
        vbe_camera cam;
        vbe_stats s;

        cam.x = (fx)(x * FX_ONE);
        cam.y = (fx)(y * FX_ONE);
        cam.z = (fx)(z * FX_ONE);
        cam.yaw = yaw;
        cam.pitch = pitch;
        cam.eye_half = (fx)(eye * FX_ONE);
        cam.zoom_shift = 0;
        memset(left_fb, 0, sizeof(left_fb));
        memset(right_fb, 0, sizeof(right_fb));
        vbe_render(&level, &cam, left_fb, right_fb, &s);
        snprintf(path, sizeof(path), "%s/cam%02d_L.pgm", argv[3], index);
        write_pgm(path, left_fb);
        snprintf(path, sizeof(path), "%s/cam%02d_R.pgm", argv[3], index);
        write_pgm(path, right_fb);
        printf("{\"cam\":%d,\"nodes\":%u,\"frustum\":%u,\"occl\":%u,\"tested\":%u,"
               "\"clipped\":%u,\"filled\":%u,\"columns\":%u,\"words\":%u,"
               "\"vhit\":%u,\"vmiss\":%u,\"depth\":%u}\n",
               index, s.nodes_visited, s.nodes_frustum_culled, s.nodes_occlusion_culled,
               s.polys_tested, s.polys_clipped, s.polys_filled, s.columns_walked,
               s.words_written, s.vcache_hits, s.vcache_misses, s.max_depth);
        index++;
    }
    fclose(f);
    return 0;
}
