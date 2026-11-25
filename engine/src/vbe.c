#include "vbe.h"

#include <string.h>

/* Experimental, opt-in only: VBE_SURFACE_SPAN_FAST with VBE_SURFACE_TEXTURES.
 * VBE_SURFACE_SPAN_VERIFY additionally compares every packed write with the
 * original writer on the host. It is deliberately unavailable in V810 ROMs. */
#ifdef VBE_SURFACE_SPAN_VERIFY
#if !defined(VBE_SURFACE_SPAN_FAST) || !defined(VBE_SURFACE_TEXTURES) || defined(__v810__)
#error VBE_SURFACE_SPAN_VERIFY requires host surface textures and the fast path
#endif
#include <assert.h>
#ifdef NDEBUG
#error VBE_SURFACE_SPAN_VERIFY requires assertions enabled
#endif
#endif

#include "sintab.h"

#define CX4 (192 * 16) /* screen centre in 28.4 */
#define CY4 (112 * 16)

#define OC_NEAR   1
#define OC_RIGHT  2
#define OC_LEFT   4
#define OC_TOP    8
#define OC_BOTTOM 16
/* These bits reject whole polygons beyond the padded vertical viewport. */
#define OC_OFFTOP    32
#define OC_OFFBOTTOM 64
#define OC_CLIP      31

#define FRUSTUM_HORIZONTAL 7
#define FRUSTUM_ALL        31

#ifdef VBE_NO_STATS
#define VBE_COUNT(field) ((void)0)
#else
#define VBE_COUNT(field) (st->field++)
#endif

typedef struct {
    fx       x, y, z; /* centre-camera view space */
    int16_t  sx[2], sy; /* screen coordinates are needed only for inside vertices */
    uint8_t  code[2];
    uint32_t tag;     /* frame << 16 | vertex id */
} vcache_entry;

typedef struct { fx x, y, z; } cvert;

/* tools/bspc.py writes these layouts directly. */
typedef char check_vert[sizeof(vbe_vert) == 12 ? 1 : -1];
typedef char check_poly[sizeof(vbe_poly) == 8 ? 1 : -1];
typedef char check_node[sizeof(vbe_node) == VBE_NODE_BYTES ? 1 : -1];

static vcache_entry vcache[VBE_VCACHE];
/* Rows of each column still open, as a short list of [lo, hi) ranges. Polygons
 * arrive front to back, so an open range only ever shrinks or splits. */
typedef struct {
    uint16_t n;
    uint16_t rows[VBE_SPANS]; /* low byte: first row, high byte: exclusive end */
} column_spans;

static inline uint16_t row_range(int32_t lo, int32_t hi)
{
    return (uint16_t)(lo | (hi << 8));
}

static inline int range_overlaps(uint16_t range, int32_t lo, int32_t hi)
{
    return (hi >= (range & 255)) & (lo < (range >> 8));
}

#if VBE_MAX_NODES > 16384
static column_spans spans[VBE_COLS * 2];
#else
static column_spans spans[VBE_COLS];
#endif
/* Active eye column spans. In shared-stereo mode this switches between
 * left/right halves of spans; in single-eye mode it points to spans. */
static column_spans *stereo_columns = spans;
static int16_t  edge_a[VBE_COLS];
static int16_t  edge_b[VBE_COLS];
static uint32_t patterns[7][2];

#ifdef VBE_STEREO_SPANS
enum { STEREO_SPAN_SLOTS = 16, STEREO_SPAN_WIDTH = 24 };
typedef struct {
    uint32_t key;
    int16_t first, last;
    int16_t rows_a[STEREO_SPAN_WIDTH], rows_b[STEREO_SPAN_WIDTH];
} stereo_span_entry;
static stereo_span_entry stereo_spans[STEREO_SPAN_SLOTS];
static unsigned stereo_spans_saved, stereo_spans_reused;
volatile unsigned vbe_stereo_saved, vbe_stereo_reused;
#endif

static const vbe_billboard *bb_list;
static int      bb_count;
static int      bb_active;
static const uint8_t *vbe_shield_noise;
static int32_t  bb_slot[VBE_MAX_BILLBOARDS];
typedef struct {
    fx x;
    int32_t focal, base, width, height;
} billboard_projection;

static billboard_projection bb_projected[VBE_MAX_BILLBOARDS];
/* 1 and 2 mark slots with sprites. 4 keeps their ancestor path open. */
#if VBE_MAX_NODES > 16384
/* Exactly three live bits: two sprite slots and their ancestor path. The
 * saved fourth nibble bit funds independent full-width eye coverage. */
static uint8_t bb_mark[(VBE_MAX_NODES * 3 + 7) / 8];

static inline unsigned billboard_marks(int32_t index)
{
    unsigned bit = (unsigned)index * 3u, byte = bit >> 3, shift = bit & 7u;
    unsigned value = bb_mark[byte] >> shift;

    if (shift > 5u) value |= (unsigned)bb_mark[byte + 1] << (8u - shift);
    return value & 7u;
}

static inline void set_billboard_marks(int32_t index, unsigned bits)
{
    unsigned bit = (unsigned)index * 3u, byte = bit >> 3, shift = bit & 7u;
    unsigned value = bb_mark[byte];

    bits &= 7u;
    if (shift <= 5u) {
        bb_mark[byte] = (uint8_t)((value & ~(7u << shift)) | (bits << shift));
    } else {
        value |= (unsigned)bb_mark[byte + 1] << 8;
        value = (value & ~(7u << shift)) | (bits << shift);
        bb_mark[byte] = (uint8_t)value;
        bb_mark[byte + 1] = (uint8_t)(value >> 8);
    }
}
#else
static uint8_t bb_mark[VBE_MAX_NODES];

static inline unsigned billboard_marks(int32_t index)
{
    return bb_mark[index];
}

static inline void set_billboard_marks(int32_t index, unsigned bits)
{
    bb_mark[index] = (uint8_t)bits;
}
#endif

static const vbe_level *lvl;
static const vbe_level *background;
#ifdef HALO_DISTANT_RING
static const vbe_level *distant_background;
#endif
static vbe_stats *st;
static uint32_t *fb;
static uint32_t frame_tag;
static int      spread_ready;
static int32_t  open_columns;
static fx       eye_dx;          /* added to view x for the current eye */
static fx       stereo_dx;
static int      eye_index;
static fx       eye_x, eye_y, eye_z;
static fx       right_v[3], up_v[3], fwd_v[3];
static fx       cam_x, cam_y, cam_z;
static int8_t   level_camera, wide_zoom;
static int      cardinal_yaw;
static int32_t  zoom_shift;      /* scope: view x and y scaled by 1 << this */
static fx       plane_n[5][3];   /* world-space frustum */
static fx       plane_d[5];
static uint8_t  far_corner[5][3];
static uint32_t depth;

#ifdef VBE_RUNTIME_XSHIFT
#if VBE_XSHIFT != 1
#error Runtime world resolution requires half-width column storage
#endif
static int world_shift = 1, world_cols = VBE_COLS, show_sky = 1;

void vbe_set_render_options(int quarter_width, int sky_visible)
{
    world_shift = quarter_width ? 2 : 1;
    world_cols = VBE_W >> world_shift;
    show_sky = sky_visible;
}
#else
#define world_shift VBE_XSHIFT
#define world_cols VBE_COLS
#define show_sky 1
#endif

#ifdef VBE_SURFACE_TEXTURES
typedef struct {
    fx n[3], distance, u[3], v[3], u_offset, v_offset;
    unsigned material, water;
    fx density;
    unsigned detail, detail_scale, max_depth, fine;
} surface_chart;

#include "halo_surface_textures.h"

typedef struct {
    const uint8_t *tile, *detail;
    unsigned shade, detail_scale, x, max_depth, step;
    fx detail_limit;
    fx distance, n_center, n_vertical, u_center, u_vertical, v_center, v_vertical;
    fx u_eye, v_eye, density;
} surface_ink;

typedef struct {
    surface_ink center;
    fx n_side, u_side, v_side;
} surface_projection;

static uint32_t surface_ticks;
static uint8_t surface_dither[13][2];
#ifdef VBE_SURFACE_SPAN_FAST
/* [step == 8][sample]: phase 0 in the low halfword, phase 1 in the high.
 * Each halfword holds exactly one 4- or 8-row sample group at native 2bpp. */
static uint32_t surface_span_patterns[2][13];

static int surface_column_open(const column_spans *sp, int a, int b)
{
    for (int i = 0; i < sp->n; ++i) {
        uint16_t range = sp->rows[i];
        if (a < (range >> 8) && b > (range & 255))
            return 1;
    }
    return 0;
}
#endif

static fx surface_dot(const fx a[3], const fx b[3])
{
    return FX_MUL(a[0], b[0]) + FX_MUL(a[1], b[1]) + FX_MUL(a[2], b[2]);
}

static int project_surface(surface_projection *out, unsigned id, unsigned shade)
{
    const surface_chart *chart = &surface_charts[id - 1];
    fx eye[3] = {eye_x, eye_y, eye_z};
    surface_ink *ink = &out->center;

    ink->distance = chart->distance - surface_dot(chart->n, eye);
    /* An unzoomed corner ray is at most 1.54 times its forward depth. */
    if (ink->distance > (fx)(chart->max_depth * (FX_ONE * 3 / 2 + FX_ONE / 16)) ||
        ink->distance < -(fx)(chart->max_depth * (FX_ONE * 3 / 2 + FX_ONE / 16)))
        return 0;
    ink->tile = surface_pixels[chart->material];
    ink->detail = chart->detail ? surface_pixels[SURFACE_BASE_TEXTURE_COUNT + chart->detail - 1] + 4 * 512 : 0;
    ink->detail_scale = chart->detail_scale;
    ink->detail_limit = chart->detail ? (8 * FX_ONE) / chart->detail_scale : 0;
    ink->shade = shade - 1;
    ink->density = chart->density;
    ink->max_depth = chart->max_depth * 1024;
    ink->step = chart->fine ? 4 : 8;
    ink->u_eye = chart->u_offset + surface_dot(chart->u, eye);
    ink->v_eye = chart->v_offset + surface_dot(chart->v, eye);
    if (chart->water)
        ink->v_eye += (fx)((surface_ticks * 131u) & 65535u);
    ink->n_center = surface_dot(chart->n, fwd_v);
    ink->n_vertical = -surface_dot(chart->n, up_v);
    ink->u_center = surface_dot(chart->u, fwd_v);
    ink->u_vertical = -surface_dot(chart->u, up_v);
    ink->v_center = surface_dot(chart->v, fwd_v);
    ink->v_vertical = -surface_dot(chart->v, up_v);
    out->n_side = surface_dot(chart->n, right_v);
    out->u_side = surface_dot(chart->u, right_v);
    out->v_side = surface_dot(chart->v, right_v);
    return 1;
}

static void surface_column(surface_ink *ink, const surface_projection *p, int column)
{
    int width = 1 << world_shift;
    int x = column * width + width / 2 - 192;
    fx ray = (x * (65536 / 3)) >> (6 + zoom_shift);
    *ink = p->center;
    ink->x = column * width;
    ink->n_center += FX_MUL(ray, p->n_side);
    ink->u_center += FX_MUL(ray, p->u_side);
    ink->v_center += FX_MUL(ray, p->v_side);
}

static int surface_span_near(const surface_ink *ink, int a, int b)
{
    int row = ink->n_vertical < 0 ? a : b;
    fx distance = ink->distance;
    fx vertical = ink->n_vertical;

    if (distance < 0) {
        distance = -distance;
        vertical = -vertical;
        row = vertical < 0 ? a : b;
    }
    fx ray = ((row - 112) * (65536 / 3)) >> (6 + zoom_shift);
    fx max_normal = (ink->distance < 0 ? -ink->n_center : ink->n_center) + FX_MUL(ray, vertical);
    return max_normal > 0 && distance <= FX_MUL(max_normal + 512, ink->max_depth << 6);
}

static inline int surface_sample_at(const surface_ink *ink, int y, int ray_shift,
                                    int density_shift, int numerator)
{
    /* Small row groups share one ray/plane intersection and one texel.
     * Sampling on absolute screen rows keeps neighboring BSP fragments aligned. */
    fx ray = ((y + (int)(ink->step >> 1) - 112) * (65536 / 3)) >> ray_shift;
    fx normal = ink->n_center + FX_MUL(ray, ink->n_vertical);
    int z;
    fx u, v;
    unsigned bits, index, pixel;
    const uint8_t *tile;

    if (normal > -256 && normal < 256)
        return -1;
    z = numerator / normal;
    if (z < 128 || (unsigned)z > ink->max_depth)
        return -1;
    u = ink->u_eye + mul_shift(ink->u_center + FX_MUL(ray, ink->u_vertical), z, 10);
    v = ink->v_eye + mul_shift(ink->v_center + FX_MUL(ray, ink->v_vertical), z, 10);
    fx repeats = mul_shift(ink->density, z, density_shift);
    if (repeats > 12 * FX_ONE) {
        bits = 2;
        tile = ink->tile + 4032 + ink->shade * 8;
    } else if (repeats > 6 * FX_ONE) {
        bits = 3;
        tile = ink->tile + 3840 + ink->shade * 32;
    } else if (repeats > 3 * FX_ONE) {
        bits = 4;
        tile = ink->tile + 3072 + ink->shade * 128;
    } else {
        bits = 5;
        tile = ink->tile + ink->shade * 512;
    }
    index = ((((unsigned)v & 65535u) >> (16 - bits)) << bits)
            | (((unsigned)u & 65535u) >> (16 - bits));
    pixel = (tile[index >> 1] >> ((index & 1u) * 4)) & 15u;
    if (ink->detail && repeats < ink->detail_limit) {
        unsigned du = ((unsigned)u * ink->detail_scale >> 11) & 31u;
        unsigned dv = ((unsigned)v * ink->detail_scale >> 11) & 31u;
        unsigned at = dv * 32 + du;
        unsigned detail = (ink->detail[at >> 1] >> ((at & 1u) * 4)) & 15u;
        if (detail < 9 && pixel > 2) pixel--;
        if (detail > 11 && pixel < 12) pixel++;
    }
    return (int)pixel;
}

#if !defined(VBE_SURFACE_SPAN_FAST) || defined(VBE_SURFACE_SPAN_VERIFY)
static int surface_sample(const surface_ink *ink, int y)
{
    if (ink->distance < -2048 * FX_ONE || ink->distance > 2047 * FX_ONE)
        return -1;
    return surface_sample_at(ink, y, 6 + zoom_shift, 10 + zoom_shift, ink->distance * 1024);
}
#endif

void vbe_set_surface_ticks(uint32_t ticks)
{
    surface_ticks = ticks;
}
#endif

#ifdef VBE_WALL_TEXTURES
typedef struct {
    fx nx, nz, distance, u_tangent, u_offset, v_tangent, v_height, v_offset;
    unsigned material;
} wall_chart;

#include "halo_wall_textures.h"

typedef struct {
    const wall_chart *chart;
    fx distance, tangent, v_center, normal, normal_step, side, side_step;
    fx v_pitch;
    unsigned shade;
} wall_projection;

typedef struct {
    const uint32_t *pixels;
    unsigned mask, word, shift;
} wall_ink;

static int project_wall(wall_projection *wall, unsigned id, unsigned shade, int first)
{
    const wall_chart *chart = &wall_charts[id - 1];
    fx distance = chart->distance - FX_MUL(eye_x, chart->nx) - FX_MUL(eye_z, chart->nz);
    fx tangent = FX_MUL(eye_x, chart->nz) - FX_MUL(eye_z, chart->nx);
    fx normal_side = FX_MUL(right_v[0], chart->nx) + FX_MUL(right_v[2], chart->nz);
    fx tangent_side = FX_MUL(right_v[0], chart->nz) - FX_MUL(right_v[2], chart->nx);
    int pixels = 1 << world_shift;
    int from_center = first * pixels + pixels / 2 - 192;

    if (distance < 0) {
        distance = -distance;
        normal_side = -normal_side;
        wall->normal = -FX_MUL(fwd_v[0], chart->nx) - FX_MUL(fwd_v[2], chart->nz);
    } else {
        wall->normal = FX_MUL(fwd_v[0], chart->nx) + FX_MUL(fwd_v[2], chart->nz);
    }
    if (distance > 16 * FX_ONE)
        return 0;
    wall->chart = chart;
    wall->distance = distance;
    wall->tangent = tangent;
    wall->v_center = chart->v_offset + FX_MUL(eye_y, chart->v_height);
    wall->v_pitch = FX_MUL(fwd_v[1], chart->v_height);
    wall->normal += normal_side * from_center / 192;
    wall->normal_step = normal_side * pixels * 64 / 192;
    wall->side = FX_MUL(fwd_v[0], chart->nz) - FX_MUL(fwd_v[2], chart->nx)
                 + tangent_side * from_center / 192;
    wall->side_step = tangent_side * pixels * 64 / 192;
    wall->shade = (shade - 2) >> 1;
    if (chart->v_height > 0)
        wall->shade = wall->shade * 2 + 1;
    else
        wall->shade *= 2;
    return 1;
}

static void prepare_wall_ink(const wall_projection *wall, int column, wall_ink *ink)
{
    const wall_chart *chart;
    fx z, step, normal, tangent, u, v;
    unsigned height, base, mask, phase;

    ink->pixels = 0;
    normal = wall->normal + ((wall->normal_step * column) >> 6);
    if (normal < FX_ONE / 8)
        return;
    /* Keep the division in 32 bits. The 1/1024 metre depth quantization
     * is below the resolution of the cooked texture lookup. */
    z = (wall->distance << 10) / normal;
    if (z < 128 || z > 16 * 1024)
        return;
    chart = wall->chart;
    step = FX_MUL(z << 6, chart->v_height < 0 ? -chart->v_height : chart->v_height);
    if (step > 34 * FX_ONE)
        return;
    if (step > 17 * FX_ONE) {
        height = 8; base = 0; mask = 0;
    } else if (step > (17 * FX_ONE) / 2) {
        height = 16; base = 16; mask = 0;
    } else if (step > (17 * FX_ONE) / 4) {
        height = 32; base = 32; mask = 1;
    } else {
        height = 64; base = 64; mask = 3;
    }
    tangent = wall->tangent + FX_MUL(z << 6, wall->side + ((wall->side_step * column) >> 6));
    u = chart->u_offset + FX_MUL(tangent, chart->u_tangent);
    /* For shallow pitch, anchor at the exact centre ray. The pre-scaled
     * column approximates the small change in ray depth above/below it. */
    v = wall->v_center + FX_MUL(tangent, chart->v_tangent) + FX_MUL(z << 6, wall->v_pitch);
    if (chart->v_height > 0)
        v = -v;
    phase = (((unsigned)v & 65535u) * height >> 16) - 112u;
    ink->pixels = &wall_pixels[chart->material][wall->shade * 128 + base
                            + (((unsigned)u >> 12) & 15u) * (mask + 1)];
    ink->mask = mask;
    ink->word = (phase >> 4) & mask;
    ink->shift = (phase & 15u) * 2;
}
#else
typedef void wall_projection;
typedef void wall_ink;
#endif

static void init_tables(void)
{
    int b, level, parity;

    for (level = 0; level < 7; level++) {
        for (parity = 0; parity < 2; parity++) {
            uint32_t word = 0;
            for (b = 0; b < 16; b++) {
                uint32_t value = (uint32_t)(level >> 1) +
                                 (uint32_t)(level & 1 & ((parity ^ b) & 1));
                word |= value << (b * 2);
            }
            patterns[level][parity] = word;
        }
    }
#ifdef VBE_SURFACE_TEXTURES
    static const uint8_t bayer[2][2] = {{0, 2}, {3, 1}};
    for (level = 0; level <= 12; ++level) {
        for (int x = 0; x < 2; ++x) {
            unsigned word = 0;
            for (b = 0; b < 4; ++b)
                word |= ((level + bayer[b & 1][x]) / 4) << (2 * b);
            surface_dither[level][x] = (uint8_t)word;
        }
#ifdef VBE_SURFACE_SPAN_FAST
        uint32_t even = surface_dither[level][0], odd = surface_dither[level][1];
        surface_span_patterns[0][level] = even | (odd << 16);
        surface_span_patterns[1][level] = even | (even << 8) | (odd << 16) | (odd << 24);
#endif
    }
#endif
    spread_ready = 1;
}

int vbe_level_bind(vbe_level *level, const void *blob, uint32_t size)
{
    const vbe_level_header *h = (const vbe_level_header *)blob;
    const uint8_t *p = (const uint8_t *)blob + sizeof(*h);
    uint32_t need;

    if (size < sizeof(*h) || h->magic != VBE_MAGIC || h->version != VBE_VERSION) {
        return -1;
    }
#ifdef VBE_COMPACT_NODES
    if (h->node_count > 0x8000u || h->poly_count > 0xFFFFu) return -1;
#endif
    need = (uint32_t)sizeof(*h) + h->vert_count * (uint32_t)sizeof(vbe_vert) +
           h->poly_count * (uint32_t)sizeof(vbe_poly) +
           ((h->index_count * 2u + 3u) & ~3u) +
           h->node_count * (uint32_t)sizeof(vbe_node);
#ifdef VBE_PACKED_BOUNDS
    if (h->reserved > 16) return -1;
    need += 4;
#endif
    if (need != size || h->vert_count > 0xFFFFu || h->node_count > VBE_MAX_NODES) {
        return -1;
    }
    level->verts = (const vbe_vert *)p;
    p += h->vert_count * sizeof(vbe_vert);
    level->polys = (const vbe_poly *)p;
    p += h->poly_count * sizeof(vbe_poly);
    level->indices = (const uint16_t *)p;
    p += (h->index_count * 2u + 3u) & ~3u;
    level->nodes = (const vbe_node *)p;
    level->root = h->root;
    level->vert_count = h->vert_count;
#ifdef VBE_PACKED_BOUNDS
    level->bound_shift = h->reserved;
    level->floor = *(const fx *)(level->nodes + h->node_count);
#endif
    return 0;
}

fx vbe_sin_q16(int32_t angle)
{
    return vbe_sin[angle & 1023];
}

uint32_t vbe_work_bytes(void)
{
    uint32_t bytes = (uint32_t)(sizeof(vcache) + sizeof(spans) + sizeof(edge_a) +
                      sizeof(edge_b) + sizeof(patterns) + sizeof(bb_mark) +
                      sizeof(bb_slot) + sizeof(bb_projected));
#ifdef VBE_STEREO_SPANS
    bytes += sizeof(stereo_spans);
#endif
#if defined(VBE_SURFACE_TEXTURES) && defined(VBE_SURFACE_SPAN_FAST)
    bytes += sizeof(surface_span_patterns);
#endif
    return bytes;
}

static int32_t recip_focal(fx z)
{
    /* 2^30 / (z * 2^10) = 2^20 / z, then scaled by the focal length. */
    return (int32_t)((0x40000000u / (uint32_t)(z >> 6)) * 192u);
}

/* A narrow FOV on long terrain can overflow scaled 16.16 coordinates.
 * Keep them unscaled until clipping and compare against the scaled planes. */
static int outside_wide(fx value, fx limit)
{
    return value > (limit >> zoom_shift);
}

static unsigned wide_horizontal_code(fx x, fx z)
{
    return (outside_wide(x, z) ? OC_RIGHT : 0) |
           (outside_wide(-x, z) ? OC_LEFT : 0);
}

static void project_wide_vertex(vcache_entry *e)
{
    int scale = 1 << zoom_shift;
    fx stereo = stereo_dx >> zoom_shift;
    fx x_left = e->x + stereo, x_right = e->x - stereo;
    fx z = e->z, y = e->y;
    fx padded = (z >> 1) + (z >> 3);
    unsigned code = z < FX_NEAR ? OC_NEAR : 0;

    if (outside_wide(y, z)) code |= OC_TOP;
    if (outside_wide(-y, z)) code |= OC_BOTTOM;
    if (outside_wide(y, padded)) code |= OC_OFFTOP;
    if (outside_wide(-y, padded)) code |= OC_OFFBOTTOM;
    e->code[0] = (uint8_t)(code | wide_horizontal_code(x_left, z));
    e->code[1] = (uint8_t)(code | wide_horizontal_code(x_right, z));

    if (!(e->code[0] & OC_CLIP) || (stereo_dx && !(e->code[1] & OC_CLIP))) {
        int32_t rf = recip_focal(z);

        e->sy = (int16_t)(CY4 - MUL_HI(y * scale, rf));
        if (!(e->code[0] & OC_CLIP))
            e->sx[0] = (int16_t)((CX4 + MUL_HI(x_left * scale, rf)) >> world_shift);
        if (stereo_dx && !(e->code[1] & OC_CLIP))
            e->sx[1] = (int16_t)((CX4 + MUL_HI(x_right * scale, rf)) >> world_shift);
    }
}

static unsigned horizontal_code(fx x, fx z)
{
    return (x > z ? OC_RIGHT : 0) | (x < -z ? OC_LEFT : 0);
}

/* Keep cache hits on the polygon loop's fast path. */
static __attribute__((noinline)) void project_vertex_unscaled(vcache_entry *e, uint32_t id, uint32_t tag)
{
    const vbe_vert *v = &lvl->verts[id];
    fx dx = v->x - cam_x;
    fx dy = v->y - cam_y;
    fx dz = v->z - cam_z;

    VBE_COUNT(vcache_misses);
    e->tag = tag;
    if (cardinal_yaw >= 0) {
        fx x = cardinal_yaw & 1 ? -dz : dx;
        fx z = cardinal_yaw & 1 ? dx : dz;

        e->x = (cardinal_yaw & 2 ? -x : x);
        e->y = dy;
        e->z = cardinal_yaw & 2 ? -z : z;
    } else {
        e->x = (FX_MUL(dx, right_v[0]) + FX_MUL(dz, right_v[2]));
        e->z = FX_MUL(dx, fwd_v[0]) + FX_MUL(dz, fwd_v[2]);
        if (level_camera) {
            e->y = dy;
        } else {
            e->y = (FX_MUL(dx, up_v[0]) + FX_MUL(dy, up_v[1]) + FX_MUL(dz, up_v[2]));
            e->z += FX_MUL(dy, fwd_v[1]);
        }
    }
    project_wide_vertex(e);
}

static __attribute__((noinline)) void project_vertex(vcache_entry *e, uint32_t id, uint32_t tag)
{
    const vbe_vert *v = &lvl->verts[id];
    fx dx = v->x - cam_x;
    fx dy = v->y - cam_y;
    fx dz = v->z - cam_z;
    unsigned code = 0;

    VBE_COUNT(vcache_misses);
    e->tag = tag;
    if (cardinal_yaw >= 0) {
        fx x = cardinal_yaw & 1 ? -dz : dx;
        fx z = cardinal_yaw & 1 ? dx : dz;

        e->x = (cardinal_yaw & 2 ? -x : x) << zoom_shift;
        e->y = dy << zoom_shift;
        e->z = cardinal_yaw & 2 ? -z : z;
    } else {
        e->x = (FX_MUL(dx, right_v[0]) + FX_MUL(dz, right_v[2])) << zoom_shift;
        e->z = FX_MUL(dx, fwd_v[0]) + FX_MUL(dz, fwd_v[2]);
        if (level_camera) {
            e->y = dy << zoom_shift;
        } else {
            e->y = (FX_MUL(dx, up_v[0]) + FX_MUL(dy, up_v[1]) + FX_MUL(dz, up_v[2])) << zoom_shift;
            e->z += FX_MUL(dy, fwd_v[1]);
        }
    }
    if (e->z < FX_NEAR) code |= OC_NEAR;
    if (e->y > e->z) code |= OC_TOP;
    if (e->y < -e->z) code |= OC_BOTTOM;
    fx vertical = (e->z >> 1) + (e->z >> 3);
    if (e->y > vertical) code |= OC_OFFTOP;
    if (e->y < -vertical) code |= OC_OFFBOTTOM;
    e->code[0] = (uint8_t)(code | horizontal_code(e->x + stereo_dx, e->z));
    e->code[1] = (uint8_t)(code | horizontal_code(e->x - stereo_dx, e->z));
    if (!(e->code[0] & OC_CLIP) || (stereo_dx && !(e->code[1] & OC_CLIP))) {
        int32_t rf = recip_focal(e->z);
        e->sy = (int16_t)(CY4 - MUL_HI(e->y, rf));
        if (!(e->code[0] & OC_CLIP))
            e->sx[0] = (int16_t)((CX4 + MUL_HI(e->x + stereo_dx, rf)) >> world_shift);
        if (stereo_dx && !(e->code[1] & OC_CLIP))
            e->sx[1] = (int16_t)((CX4 + MUL_HI(e->x - stereo_dx, rf)) >> world_shift);
    }
}

static inline const vcache_entry *fetch_vertex(uint32_t id)
{
    vcache_entry *e = &vcache[id & (VBE_VCACHE - 1)];
    uint32_t tag = frame_tag | id;

    if (e->tag != tag) {
        if (wide_zoom)
            project_vertex_unscaled(e, id, tag);
        else
            project_vertex(e, id, tag);
    } else VBE_COUNT(vcache_hits);
    return e;
}

static fx plane_distance(const cvert *v, int plane)
{
    switch (plane) {
    case 0:  return v->z - FX_NEAR;
    case 1:  return v->z - v->x;
    case 2:  return v->z + v->x;
    case 3:  return v->z - v->y;
    default: return v->z + v->y;
    }
}

static fx lerp_q16(fx a, fx b, int32_t t)
{
    return a + FX_MUL(b - a, t);
}

/* Fraction along an edge whose endpoints straddle a plane, in Q16. */
static int32_t crossing(fx d0, fx d1)
{
    int32_t num = d0 < 0 ? -d0 : d0;
    int32_t den = (d0 < d1 ? d1 - d0 : d0 - d1);

    while (den >= 0x8000) {
        den >>= 1;
        num >>= 1;
    }
    if (den == 0) {
        return 0;
    }
    return (int32_t)(((uint32_t)num << 16) / (uint32_t)den);
}

static int clip_polygon(cvert *a, int n, cvert *b, uint32_t mask)
{
    int plane;

    for (plane = 0; plane < 5 && n >= 3; plane++) {
        int i, out = 0;
        fx first, dp;
        cvert *t;

        if (!(mask & (1u << plane))) {
            continue;
        }
        first = dp = plane_distance(a, plane);
        for (i = 0; i < n; i++) {
            const cvert *p = &a[i];
            const cvert *q = &a[i + 1 == n ? 0 : i + 1];
            fx dq = i + 1 == n ? first : plane_distance(q, plane);

            if (dp >= 0 && out < VBE_MAX_VERTS) {
                b[out++] = *p;
            }
            if ((dp < 0) != (dq < 0) && out < VBE_MAX_VERTS) {
                int32_t f = crossing(dp, dq);
                b[out].x = lerp_q16(p->x, q->x, f);
                b[out].y = lerp_q16(p->y, q->y, f);
                b[out].z = lerp_q16(p->z, q->z, f);
                out++;
            }
            dp = dq;
        }
        n = out;
        t = a; a = b; b = t;
    }
    return n; /* in a, or in b when an odd number of planes ran */
}

static int64_t wide_plane_distance(const cvert *v, int plane)
{
    /* Shift the signed product's unsigned representation to retain its sign. */
    int64_t x = (int64_t)((uint64_t)(int64_t)v->x << zoom_shift);
    int64_t y = (int64_t)((uint64_t)(int64_t)v->y << zoom_shift);

    switch (plane) {
    case 0: return v->z - FX_NEAR;
    case 1: return v->z - x;
    case 2: return v->z + x;
    case 3: return v->z - y;
    default: return v->z + y;
    }
}

static int32_t wide_crossing(int64_t a, int64_t b)
{
    uint64_t numerator = a < 0 ? -a : a;
    uint64_t denominator = a < b ? b - a : a - b;

    while (denominator >= 0x8000) {
        denominator >>= 1;
        numerator >>= 1;
    }
    return denominator ? ((uint32_t)numerator << 16) / (uint32_t)denominator : 0;
}

static __attribute__((noinline)) int clip_wide_polygon(cvert *a, int n, cvert *b, uint32_t mask)
{
    int plane;

    for (plane = 0; plane < 5 && n >= 3; plane++) {
        int i, out = 0;
        int64_t first, dp;
        cvert *t;

        if (!(mask & (1u << plane))) {
            continue;
        }
        first = dp = wide_plane_distance(a, plane);
        for (i = 0; i < n; i++) {
            const cvert *p = &a[i];
            const cvert *q = &a[i + 1 == n ? 0 : i + 1];
            int64_t dq = i + 1 == n ? first : wide_plane_distance(q, plane);

            if (dp >= 0 && out < VBE_MAX_VERTS) {
                b[out++] = *p;
            }
            if ((dp < 0) != (dq < 0) && out < VBE_MAX_VERTS) {
                int32_t f = wide_crossing(dp, dq);
                b[out].x = lerp_q16(p->x, q->x, f);
                b[out].y = lerp_q16(p->y, q->y, f);
                b[out].z = lerp_q16(p->z, q->z, f);
                out++;
            }
            dp = dq;
        }
        n = out;
        t = a; a = b; b = t;
    }
    return n; /* in a, or in b when an odd number of planes ran */
}

static void walk_edge(int32_t xa, int32_t ya, int32_t xb, int32_t yb, int16_t *table)
{
    int32_t c0 = (xa + 7) >> 4;
    int32_t c1 = (xb + 7) >> 4;
    int32_t slope, y, c;

    if (c0 < 0) c0 = 0;
    if (c1 > world_cols) c1 = world_cols;
    if (c0 >= c1) {
        return;
    }
    slope = (int32_t)(((yb - ya) * 65536) / (xb - xa));
    y = (ya << 12) + mul_shift(slope, c0 * 16 + 8 - xa, 4) + 0x7FFF;
    if (ya >= 0 && yb >= 0 && ya <= VBE_H * 16 && yb <= VBE_H * 16) {
        for (c = c0; c < c1; c++) { /* both ends on screen: no clamping needed */
            table[c] = (int16_t)(y >> 16);
            y += slope;
        }
    } else {
        for (c = c0; c < c1; c++) {
            int32_t row = y >> 16;
            if (row < 0) row = 0;
            if (row > VBE_H) row = VBE_H;
            table[c] = (int16_t)row;
            y += slope;
        }
    }
}

/* Writes rows [y0, y1) of one logical column. Nothing has been drawn there yet
 * and the buffer arrives zeroed, so whole words store directly and edges merge. */
static inline void write_span(uint32_t *col, int32_t y0, int32_t y1, uint32_t pat, const wall_ink *ink)
{
    int32_t w0 = y0 >> 4;
    int32_t w1 = (y1 - 1) >> 4;
    uint32_t m0 = 0xFFFFFFFFu << ((y0 & 15) * 2);
    uint32_t m1 = 0xFFFFFFFFu >> ((15 - ((y1 - 1) & 15)) * 2);
    int32_t w;

    VBE_COUNT(words_written);
#ifdef VBE_WALL_TEXTURES
    if (ink && ink->pixels) {
        const uint32_t *pixels = ink->pixels;
        unsigned mask = ink->mask, shift = ink->shift;

        for (w = w0; w <= w1; w++) {
            unsigned word = (ink->word + w) & mask;
            uint32_t value = pixels[word] >> shift;
            if (shift)
                value |= pixels[(word + 1) & mask] << (32 - shift);
            if (w == w0) value &= m0;
            if (w == w1) value &= m1;
            col[w] |= value;
            col[w + VBE_FB_STRIDE] |= value;
            if (world_shift == 2) {
                col[w + 2 * VBE_FB_STRIDE] |= value;
                col[w + 3 * VBE_FB_STRIDE] |= value;
            }
        }
        return;
    }
#endif
    if (w0 == w1) {
        uint32_t v = pat & m0 & m1;
        col[w0] |= v;
#if VBE_XSHIFT
        col[w0 + VBE_FB_STRIDE] |= v;
#endif
        if (world_shift == 2) {
            col[w0 + 2 * VBE_FB_STRIDE] |= v;
            col[w0 + 3 * VBE_FB_STRIDE] |= v;
        }
        return;
    }
    col[w0] |= pat & m0;
    col[w1] |= pat & m1;
#if VBE_XSHIFT
    col[w0 + VBE_FB_STRIDE] |= pat & m0;
    col[w1 + VBE_FB_STRIDE] |= pat & m1;
#endif
    if (world_shift == 2) {
        col[w0 + 2 * VBE_FB_STRIDE] |= pat & m0;
        col[w1 + 2 * VBE_FB_STRIDE] |= pat & m1;
        col[w0 + 3 * VBE_FB_STRIDE] |= pat & m0;
        col[w1 + 3 * VBE_FB_STRIDE] |= pat & m1;
    }
    for (w = w0 + 1; w < w1; w++) {
        col[w] = pat;
#if VBE_XSHIFT
        col[w + VBE_FB_STRIDE] = pat;
#endif
        if (world_shift == 2) {
            col[w + 2 * VBE_FB_STRIDE] = pat;
            col[w + 3 * VBE_FB_STRIDE] = pat;
        }
    }
}

#ifdef VBE_SURFACE_TEXTURES
#if !defined(VBE_SURFACE_SPAN_FAST) || defined(VBE_SURFACE_SPAN_VERIFY)
#ifdef VBE_SURFACE_SPAN_VERIFY
static void write_surface_span_reference(uint32_t *col, int lo, int hi, uint32_t pattern, const surface_ink *ink)
#else
static void write_surface_span(uint32_t *col, int lo, int hi, uint32_t pattern, const surface_ink *ink)
#endif
{
    const int copies = 1 << world_shift;
    const int step = (int)ink->step;
    for (int word = lo >> 4; word <= (hi - 1) >> 4; ++word) {
        int start = word * 16;
        int a = lo > start ? lo - start : 0;
        int b = hi < start + 16 ? hi - start : 16;
        uint32_t value[4] = {0, 0, 0, 0};
        uint32_t mask = (0xffffffffu << (a * 2)) & (0xffffffffu >> ((16 - b) * 2));
        for (int row = a & ~(step - 1); row < b; row += step) {
            int sample = surface_sample(ink, start + row);
            for (int x = 0; x < copies; ++x) {
                unsigned ink_bits;
                if (sample < 0) {
                    ink_bits = pattern & (step == 8 ? 65535u : 255u);
                } else {
                    unsigned phase = (ink->x + x) & 1u;
                    ink_bits = surface_dither[sample][phase];
                    if (step == 8)
                        ink_bits *= 257u;
                }
                value[x] |= ink_bits << (row * 2);
            }
        }
        for (int x = 0; x < copies; ++x)
            col[word + x * VBE_FB_STRIDE] |= value[x] & mask;
    }
}
#endif

#ifdef VBE_SURFACE_SPAN_FAST
static inline uint32_t surface_group(const surface_ink *ink, int y, int ray_shift, int density_shift,
                                     int numerator, int valid, uint32_t fallback, const uint32_t *groups)
{
    int sample = valid ? surface_sample_at(ink, y, ray_shift, density_shift, numerator) : -1;

    return sample < 0 ? fallback : groups[sample];
}

static void write_surface_span(uint32_t *col, int lo, int hi, uint32_t pattern, const surface_ink *ink)
{
    const int step = (int)ink->step; /* project_surface supplies only 4 or 8 */
    const uint32_t *groups = surface_span_patterns[step >> 3];
    uint32_t fallback = pattern & (step == 8 ? 65535u : 255u);
    const int last = (hi - 1) >> 4;
    int a = lo & 15;
    const int ray_shift = 6 + zoom_shift;
    const int density_shift = 10 + zoom_shift;
    const int distance_in_range = ink->distance >= -2048 * FX_ONE && ink->distance <= 2047 * FX_ONE;
    const int numerator = distance_in_range ? ink->distance * 1024 : 0;
#ifdef VBE_SURFACE_SPAN_VERIFY
    uint32_t expected[4 * VBE_FB_STRIDE];
    uint32_t *original_col = col;
    const unsigned bytes = (1u << world_shift) * VBE_FB_STRIDE * sizeof(*col);

    memcpy(expected, col, bytes);
    write_surface_span_reference(expected, lo, hi, pattern, ink);
#endif

    fallback |= fallback << 16;
    col += lo >> 4;
    for (int word = lo >> 4; word <= last; ++word, ++col) {
        int b = word == last ? ((hi - 1) & 15) + 1 : 16;
        uint32_t even = 0, odd = 0;
        uint32_t value0;
#if VBE_XSHIFT
        uint32_t value1;
#endif

        /* The groups are screen-aligned. Assemble four 8-bit groups or
         * two 16-bit groups with constant shifts for each column phase. */
        int row = a & ~(step - 1);
        int y = word << 4;
        uint32_t packed;

        if (step == 4) {
            switch (row) {
            case 0:
                if (b > 0) {
                    packed = surface_group(ink, y, ray_shift, density_shift, numerator, distance_in_range, fallback, groups);
                    even |= packed & 255u;
                    odd |= packed >> 16;
                }
                /* fall through */
            case 4:
                if (b > 4) {
                    packed = surface_group(ink, y + 4, ray_shift, density_shift, numerator, distance_in_range, fallback, groups);
                    even |= (packed & 255u) << 8;
                    odd |= (packed >> 16) << 8;
                }
                /* fall through */
            case 8:
                if (b > 8) {
                    packed = surface_group(ink, y + 8, ray_shift, density_shift, numerator, distance_in_range, fallback, groups);
                    even |= (packed & 255u) << 16;
                    odd |= (packed >> 16) << 16;
                }
                /* fall through */
            default:
                if (b > 12) {
                    packed = surface_group(ink, y + 12, ray_shift, density_shift, numerator, distance_in_range, fallback, groups);
                    even |= packed << 24;
                    odd |= (packed >> 16) << 24;
                }
            }
        } else {
            if (!row) {
                packed = surface_group(ink, y, ray_shift, density_shift, numerator, distance_in_range, fallback, groups);
                even |= packed & 65535u;
                odd |= packed >> 16;
            }
            if (b > 8) {
                packed = surface_group(ink, y+8, ray_shift, density_shift, numerator, distance_in_range, fallback, groups);
                even |= packed << 16;
                odd |= packed & 0xffff0000u;
            }
        }
#if VBE_XSHIFT
        /* Replicated logical columns always start at an even screen x. */
        value0 = even;
        value1 = odd;
#else
        value0 = (ink->x & 1u) ? odd : even;
#endif
        /* A full word lies entirely in an open span: every bit was zero on
         * entry (the same invariant used by write_span). Merge partial words
         * so earlier polygons/sprites in other rows remain untouched. */
        if (a == 0 && b == 16) {
            col[0] = value0;
#if VBE_XSHIFT
            col[VBE_FB_STRIDE] = value1;
            if (world_shift == 2) {
                col[2 * VBE_FB_STRIDE] = value0;
                col[3 * VBE_FB_STRIDE] = value1;
            }
#endif
        } else {
            uint32_t mask = (0xffffffffu << (a << 1)) & (0xffffffffu >> ((16 - b) << 1));
            col[0] |= value0 & mask;
#if VBE_XSHIFT
            col[VBE_FB_STRIDE] |= value1 & mask;
            if (world_shift == 2) {
                col[2 * VBE_FB_STRIDE] |= value0 & mask;
                col[3 * VBE_FB_STRIDE] |= value1 & mask;
            }
#endif
        }
        a = 0;
    }
#ifdef VBE_SURFACE_SPAN_VERIFY
    /* Compare all words, including untouched rows/columns and framebuffer
     * padding, against the original writer with identical initial contents. */
    assert(memcmp(original_col, expected, bytes) == 0);
#endif
}
#endif
#endif

static void fill_column(column_spans *sp, uint32_t *col, int32_t a, int32_t b, uint32_t pat,
                        const wall_ink *ink
#ifdef VBE_SURFACE_TEXTURES
                        , const surface_ink *surface
#endif
                        )
{
    int32_t n = sp->n;
    int32_t i;

    for (i = 0; i < n; i++) {
        uint16_t range = sp->rows[i];
        int32_t l = range & 255;
        int32_t h = range >> 8;
        int32_t s, e;

        if (b <= l || a >= h) {
            continue;
        }
        s = a > l ? a : l;
        e = b < h ? b : h;
#ifdef VBE_SURFACE_TEXTURES
        if (surface)
            write_surface_span(col, s, e, pat, surface);
        else
#endif
            write_span(col, s, e, pat, ink);
        if (s == l && e == h) {
            n--;
            sp->rows[i] = sp->rows[n];
            i--;
        } else if (s == l) {
            sp->rows[i] = row_range(e, h);
        } else if (e == h) {
            sp->rows[i] = row_range(l, s);
        } else if (n < VBE_SPANS) {
            sp->rows[n] = row_range(e, h);
            n++;
            sp->rows[i] = row_range(l, s);
        } else if (s - l >= h - e) {
            sp->rows[i] = row_range(l, s); /* out of slots: keep the larger piece */
        } else {
            sp->rows[i] = row_range(e, h);
        }
    }
    sp->n = (uint16_t)n;
    if (n == 0) {
        open_columns--;
    }
}

/* Reuse the projected column bounds for rasterization. Pad the vertical
 * bounds by a row on each side to cover fixed-point edge rounding. */
static int polygon_visible(int n, const int32_t *sx, const int32_t *sy,
                           int32_t *first, int32_t *last, int *left)
{
    int i, c, c0, c1, r0, r1;
    int xmin = sx[0], xmax = sx[0], ymin = sy[0], ymax = sy[0];

    for (i = 1; i < n; ++i) {
        if (sx[i] < xmin) {
            xmin = sx[i];
            *left = i;
        }
        if (sx[i] > xmax) xmax = sx[i];
        if (sy[i] < ymin) ymin = sy[i];
        if (sy[i] > ymax) ymax = sy[i];
    }
    c0 = (xmin + 7) >> 4;
    c1 = (xmax + 7) >> 4;
    r0 = (ymin >> 4) - 1;
    r1 = (ymax >> 4) + 1;
    if (c0 < 0) c0 = 0;
    if (c1 > world_cols) c1 = world_cols;
    *first = c0;
    *last = c1;
    for (c = c0; c < c1; ++c) {
        const column_spans *sp = &spans[c];
        int k, count = sp->n;

        for (k = 0; k < count; ++k) {
            if (range_overlaps(sp->rows[k], r0, r1)) return 1;
        }
    }
    return 0;
}

static inline void paint_column(column_spans *sp, uint32_t *col, int a, int b,
                                uint32_t pattern, const wall_projection *wall, int c)
{
    int count = sp->n;
    const wall_ink *ink = 0;
#ifdef VBE_WALL_TEXTURES
    wall_ink prepared;
#endif

    if (a > b) {
        int t = a; a = b; b = t;
    }
    VBE_COUNT(columns_walked);
    if (a >= b)
        return;
    if (count == 1) {
        uint16_t range = sp->rows[0];
        int l = range & 255, h = range >> 8;

        if (b <= l || a >= h)
            return;
#ifdef VBE_WALL_TEXTURES
        if (wall) {
            prepare_wall_ink(wall, c, &prepared);
            ink = &prepared;
        }
#endif
        if (a <= l) {
            int e = b < h ? b : h;

            write_span(col, l, e, pattern, ink);
            if (e == h) {
                sp->n = 0;
                open_columns--;
            } else {
                sp->rows[0] = row_range(e, h);
            }
            return;
        }
        if (b >= h) {
            write_span(col, a, h, pattern, ink);
            sp->rows[0] = row_range(l, a);
            return;
        }
#if VBE_SPANS > 1
        write_span(col, a, b, pattern, ink);
        sp->rows[1] = row_range(b, h);
        sp->rows[0] = row_range(l, a);
        sp->n = 2;
        return;
#endif
    }
#ifdef VBE_WALL_TEXTURES
    if (wall && count != 1) {
        prepare_wall_ink(wall, c, &prepared);
        ink = &prepared;
    }
#endif
    fill_column(sp, col, a, b, pattern, ink
#ifdef VBE_SURFACE_TEXTURES
                , 0
#endif
                );
}

#ifdef VBE_EDGE_SPANS
typedef struct {
    int32_t end, y, slope;
    int clip;
} edge_run;

/* A clipped convex polygon has two monotone chains. Check their rounded
 * intervals before writing pixels so degenerate chains can use the old walk. */
static int edge_chain(int n, const int32_t *sx, const int32_t *sy, int left,
                      int direction, int first, int last, edge_run *runs)
{
    int start = first, i = left, count = 0;

    while (start < last) {
        int j = i + direction;
        int a, b, slope;

        if (j == n) j = 0;
        if (j < 0) j = n - 1;
        a = (sx[i] + 7) >> 4;
        b = (sx[j] + 7) >> 4;
        if (a < first) a = first;
        if (b > last) b = last;
        if (b < start && sx[j] < sx[i])
            return 0;
        if (b > a) {
            if (a != start)
                return 0;
            slope = ((sy[j] - sy[i]) * 65536) / (sx[j] - sx[i]);
            runs[count].end = b;
            runs[count].slope = slope;
            runs[count].y = sy[i] * 4096 + mul_shift(slope, a * 16 + 8 - sx[i], 4) + 0x7fff;
            runs[count].clip = (unsigned)sy[i] > VBE_H * 16u || (unsigned)sy[j] > VBE_H * 16u;
            start = b;
            count++;
        }
        i = j;
        if (i == left)
            return 0;
    }
    return count;
}

static int clamp_row(int y)
{
    if (y < 0) return 0;
    if (y > VBE_H) return VBE_H;
    return y;
}

static int fill_edge_spans(column_spans *cols, int n, const int32_t *sx, const int32_t *sy, int left,
                           int first, int last, const uint32_t *pattern, unsigned style)
{
    edge_run sides_a[VBE_MAX_VERTS], sides_b[VBE_MAX_VERTS];
    edge_run *a = sides_a, *b = sides_b;
    int c = first;
    const int stride = VBE_FB_STRIDE << world_shift;
    uint32_t *col = fb + first * stride;
    column_spans *sp = &cols[first];

    if (!edge_chain(n, sx, sy, left, 1, first, last, a)
        || !edge_chain(n, sx, sy, left, -1, first, last, b))
        return 0;
    VBE_COUNT(polys_filled);
    while (c < last) {
        int end = a->end < b->end ? a->end : b->end;
        int ya = a->y, yb = b->y;
        int sa = a->slope, sb = b->slope;
        int clip = a->clip || b->clip;

        for (; c < end; ++c, ++sp, col += stride, ya += sa, yb += sb) {
            int lo, hi;
            if (!sp->n || (style && ((unsigned)c & 3u) >= style))
                continue;
            lo = ya >> 16;
            hi = yb >> 16;
            if (clip) {
                lo = clamp_row(lo);
                hi = clamp_row(hi);
            }
            paint_column(sp, col, lo, hi, pattern[c & 1], 0, 0);
        }
        if (c == a->end) a++;
        else a->y = ya;
        if (c == b->end) b++;
        else b->y = yb;
    }
    return 1;
}
#endif

static inline void paint_edge_arrays(int first, int last, const uint32_t *pattern, unsigned style,
                                     const wall_projection *wall, const int16_t *side_a,
                                     const int16_t *side_b)
{
    const int stride = VBE_FB_STRIDE << world_shift;
    uint32_t *col = fb + first * stride;
    column_spans *sp = &spans[first];
    int c;

    for (c = first; c < last; ++c, ++sp, ++side_a, ++side_b, col += stride) {
        if (sp->n && (!style || ((unsigned)c & 3u) < style))
            paint_column(sp, col, *side_a, *side_b, pattern[c & 1], wall, c - first);
    }
}

static void fill_polygon(int n, const int32_t *sx, const int32_t *sy, uint32_t shade, unsigned style)
{
    const uint32_t *pattern = patterns[shade];
    int32_t xmin, xmax;
    int i, left = 0;

    if (!polygon_visible(n, sx, sy, &xmin, &xmax, &left)) return;
#ifdef VBE_EDGE_SPANS
#if defined(VBE_SURFACE_TEXTURES) || defined(VBE_WALL_TEXTURES)
    if (style < 4 && fill_edge_spans(spans, n, sx, sy, left, xmin, xmax, pattern, style))
        return;
#else
#ifdef VBE_SURFACE_STYLES
    style &= 3u;
#endif
    if (fill_edge_spans(spans, n, sx, sy, left, xmin, xmax, pattern, style))
        return;
#endif
#endif
    for (i = 0; i < n; i++) {
        int j = i + 1 == n ? 0 : i + 1;
        if (sx[i] < sx[j]) {
            walk_edge(sx[i], sy[i], sx[j], sy[j], edge_a);
        } else if (sx[i] > sx[j]) {
            walk_edge(sx[j], sy[j], sx[i], sy[i], edge_b);
        }
    }
    VBE_COUNT(polys_filled);
#ifdef VBE_SURFACE_TEXTURES
    if (style >= 4) {
        surface_projection surface;
        const int stride = VBE_FB_STRIDE << world_shift;
        uint32_t *col = fb + xmin * stride;

        if (!project_surface(&surface, style >> 2, shade)) {
            paint_edge_arrays(xmin, xmax, pattern, style & 3u, 0, &edge_a[xmin], &edge_b[xmin]);
            return;
        }
        style &= 3u;
        for (int c = xmin; c < xmax; ++c, col += stride) {
            column_spans *sp = &spans[c];
            int a = edge_a[c], b = edge_b[c];
            surface_ink ink;

            if (!sp->n || (style && ((unsigned)c & 3u) >= style) || a == b)
                continue;
            if (a > b) {
                int t = a; a = b; b = t;
            }
#ifdef VBE_SURFACE_SPAN_FAST
            /* Closed columns were rejected above; also reject columns whose
             * remaining open rows all miss [a,b), before any projection math.
             * Do not tighten a/b: the existing near/fallback decision uses the
             * whole polygon interval, not just its visible fragments. */
            if (!surface_column_open(sp, a, b))
                continue;
#endif
            surface_column(&ink, &surface, c);
            if (!surface_span_near(&ink, a, b)) {
                paint_column(sp, col, a, b, pattern[c & 1], 0, 0);
                continue;
            }
            fill_column(sp, col, a, b, pattern[c & 1], 0, &ink);
        }
        return;
    }
#endif
#ifdef VBE_SURFACE_STYLES
    style &= 3u;
#endif
#ifdef VBE_WALL_TEXTURES
    wall_projection wall;
    if (style >= 4 && !zoom_shift && fwd_v[1] >= -FX_ONE / 12 && fwd_v[1] <= FX_ONE / 12
        && up_v[1] > 0 && project_wall(&wall, style >> 2, shade, xmin)) {
        paint_edge_arrays(xmin, xmax, pattern, 0, &wall, &edge_a[xmin], &edge_b[xmin]);
        return;
    }
    style &= 3u;
#endif
    paint_edge_arrays(xmin, xmax, pattern, style, 0, &edge_a[xmin], &edge_b[xmin]);
}

#ifdef VBE_STEREO_SPANS
/* Only distant, untextured polygons enter here. Equal disparity in every
 * projected vertex is necessary to preserve both slopes and column phase. */
static void fill_shared_polygon(int n, const int32_t *sx, const int32_t *sy, unsigned shade,
                                unsigned key, int shift)
{
    int32_t first, last;
    int left = 0;
    stereo_span_entry *entry = &stereo_spans[(key * 2654435761u) >> 28];

    if (!polygon_visible(n, sx, sy, &first, &last, &left)) return;
    if (last - first > STEREO_SPAN_WIDTH) {
        fill_polygon(n, sx, sy, shade, 0);
        return;
    }
    if (eye_index == 1 && entry->key == key && entry->first + shift == first
        && entry->last + shift == last) {
        ++stereo_spans_reused;
        VBE_COUNT(polys_filled);
        paint_edge_arrays(first, last, patterns[shade], 0, 0, entry->rows_a, entry->rows_b);
        return;
    }
    fill_polygon(n, sx, sy, shade, 0);
    if (eye_index == 0) {
        entry->key = key;
        entry->first = (int16_t)first;
        entry->last = (int16_t)last;
        for (int i = first; i < last; ++i) {
            entry->rows_a[i - first] = edge_a[i];
            entry->rows_b[i - first] = edge_b[i];
        }
        ++stereo_spans_saved;
    }
}
#endif

static inline void draw_poly(const vbe_poly *p, int share_distant)
{
    const uint16_t *ids = &lvl->indices[p->first];
    int32_t sx[VBE_MAX_VERTS], sy[VBE_MAX_VERTS];
    uint32_t any = 0, all = 0xFFu;
    int n = p->count, i, eye = eye_index;
#ifdef VBE_STEREO_SPANS
    int shift4 = 0, share = share_distant;
#endif

    VBE_COUNT(polys_tested);
    /* Most static faces are triangles. Read each cache entry before the
     * next fetch can replace it, and reject common outcodes immediately. */
    if (n == 3 && !share_distant) {
        const vcache_entry *a = fetch_vertex(ids[0]);
        unsigned ca = a->code[eye];
        sx[0] = a->sx[eye];
        sy[0] = a->sy;
        const vcache_entry *b = fetch_vertex(ids[1]);
        unsigned cb = b->code[eye];
        sx[1] = b->sx[eye];
        sy[1] = b->sy;
        const vcache_entry *c = fetch_vertex(ids[2]);
        unsigned cc = c->code[eye];
        if (ca & cb & cc)
            return;
        sx[2] = c->sx[eye];
        sy[2] = c->sy;
        any = ca | cb | cc;
        all = 0;
    } else {
        for (i = 0; i < n; i++) {
            const vcache_entry *v = fetch_vertex(ids[i]);
            unsigned code = v->code[eye];

            any |= code;
            all &= code;
            sx[i] = v->sx[eye];
            sy[i] = v->sy;
#ifdef VBE_STEREO_SPANS
            if (share) {
                int delta = v->sx[1] - v->sx[0];
                if (i == 0) shift4 = delta;
                if (v->code[0] || v->code[1] || (delta & 15) || delta != shift4)
                    share = 0;
            }
#endif
        }
    }
    if (all) {
        return;
    }
    any &= OC_CLIP;
    if (any) {
        cvert a[VBE_MAX_VERTS], b[VBE_MAX_VERTS];
        const cvert *out;
        int planes = 0, bit;

        for (i = 0; i < n; i++) {
            /* Copy immediately so a later cache miss cannot replace this vertex. */
            const vcache_entry *v = fetch_vertex(ids[i]);
            a[i].x = v->x + (wide_zoom ? eye_dx >> zoom_shift : eye_dx);
            a[i].y = v->y;
            a[i].z = v->z;
        }
        for (bit = 0; bit < 5; bit++) {
            planes += (int)((any >> bit) & 1u);
        }
        n = wide_zoom ? clip_wide_polygon(a, n, b, any) : clip_polygon(a, n, b, any);
        out = (planes & 1) ? b : a;
        VBE_COUNT(polys_clipped);
        if (n < 3) {
            return;
        }
        for (i = 0; i < n; i++) {
            int32_t rf = recip_focal(out[i].z < FX_NEAR ? FX_NEAR : out[i].z);
            int scale = wide_zoom ? 1 << zoom_shift : 1;

            sx[i] = (CX4 + MUL_HI(out[i].x * scale, rf)) >> world_shift;
            sy[i] = CY4 - MUL_HI(out[i].y * scale, rf);
        }
    }
#ifdef VBE_STEREO_SPANS
    if (share && !any) {
        unsigned key = (unsigned)(p - lvl->polys) + 1;
        fill_shared_polygon(n, sx, sy, p->shade, key, shift4 / 16);
        return;
    }
#endif
    fill_polygon(n, sx, sy, p->shade, p->style);
}

/* A child inherits planes its parent's subtree is wholly inside. */
static int frustum_planes(const vbe_node *node, unsigned pending)
{
    unsigned bit;
    int i;

    for (i = 0, bit = 1; pending >= bit; i++, bit <<= 1) {
        if (!(pending & bit)) continue;
        const fx *n = plane_n[i];
        const uint8_t *corner = far_corner[i];
        if (level_camera && i < 3) {
            fx px = vbe_bound(lvl, corner[0] ? node->max[0] : node->min[0]);
            fx pz = vbe_bound(lvl, corner[2] ? node->max[2] : node->min[2]);

            if (FX_MUL(n[0], px) + FX_MUL(n[2], pz) < plane_d[i]) return -1;
            px = vbe_bound(lvl, corner[0] ? node->min[0] : node->max[0]);
            pz = vbe_bound(lvl, corner[2] ? node->min[2] : node->max[2]);
            if (FX_MUL(n[0], px) + FX_MUL(n[2], pz) >= plane_d[i])
                pending &= ~bit;
            continue;
        }
        fx px = vbe_bound(lvl, corner[0] ? node->max[0] : node->min[0]);
        fx py = vbe_bound(lvl, corner[1] ? node->max[1] : node->min[1]);
        fx pz = vbe_bound(lvl, corner[2] ? node->max[2] : node->min[2]);

        if (FX_MUL(n[0], px) + FX_MUL(n[1], py) + FX_MUL(n[2], pz) < plane_d[i]) {
            return -1;
        }
        px = vbe_bound(lvl, corner[0] ? node->min[0] : node->max[0]);
        py = vbe_bound(lvl, corner[1] ? node->min[1] : node->max[1]);
        pz = vbe_bound(lvl, corner[2] ? node->min[2] : node->max[2]);
        if (FX_MUL(n[0], px) + FX_MUL(n[1], py) + FX_MUL(n[2], pz) >= plane_d[i])
            pending &= ~bit;
    }
    return (int)pending;
}

static inline void view_extents(const fx lo[3], const fx hi[3], const fx axis[3], fx *minimum, fx *maximum)
{
    fx a = FX_MUL(lo[0], axis[0]), b = FX_MUL(hi[0], axis[0]);
    fx c = FX_MUL(lo[1], axis[1]), d = FX_MUL(hi[1], axis[1]);
    fx e = FX_MUL(lo[2], axis[2]), f = FX_MUL(hi[2], axis[2]);

    *minimum = (axis[0] < 0 ? b : a) + (axis[1] < 0 ? d : c) + (axis[2] < 0 ? f : e);
    *maximum = (axis[0] < 0 ? a : b) + (axis[1] < 0 ? c : d) + (axis[2] < 0 ? e : f);
}

/* Bound the box by independent view-space extents. Projecting an extreme at
 * the depth that moves it furthest out encloses every corner with two divides. */
static __attribute__((noinline)) int occluded(const vbe_node *node)
{
    const fx lo[3] = {vbe_bound(lvl, node->min[0]) - cam_x, vbe_bound(lvl, node->min[1]) - cam_y,
                     vbe_bound(lvl, node->min[2]) - cam_z};
    const fx hi[3] = {vbe_bound(lvl, node->max[0]) - cam_x, vbe_bound(lvl, node->max[1]) - cam_y,
                     vbe_bound(lvl, node->max[2]) - cam_z};
    int32_t c0, c1, r0, r1, c, i;
    int32_t x0, x1, y0, y1, rnear, rfar;
    fx near, far, xmin, xmax, ymin, ymax;

    if (cardinal_yaw >= 0) {
        int d = cardinal_yaw & 1 ? 0 : 2;
        int x = 2 - d;
        int reverse_x = cardinal_yaw == 1 || cardinal_yaw == 2;

        near = cardinal_yaw & 2 ? -hi[d] : lo[d];
        if (near < FX_NEAR) return 0;
        far = cardinal_yaw & 2 ? -lo[d] : hi[d];
        xmin = reverse_x ? -hi[x] : lo[x];
        xmax = reverse_x ? -lo[x] : hi[x];
        ymin = lo[1];
        ymax = hi[1];
    } else {
        if (level_camera) {
            fx zx = fwd_v[0], zz = fwd_v[2];

            near = FX_MUL(zx < 0 ? hi[0] : lo[0], zx) + FX_MUL(zz < 0 ? hi[2] : lo[2], zz);
            if (near < FX_NEAR) return 0;
            far = FX_MUL(zx < 0 ? lo[0] : hi[0], zx) + FX_MUL(zz < 0 ? lo[2] : hi[2], zz);
            ymin = lo[1];
            ymax = hi[1];
        } else {
            view_extents(lo, hi, fwd_v, &near, &far);
            if (near < FX_NEAR) return 0;
            view_extents(lo, hi, up_v, &ymin, &ymax);
        }
        {
            fx rx = right_v[0], rz = right_v[2];

            xmin = FX_MUL(rx < 0 ? hi[0] : lo[0], rx) + FX_MUL(rz < 0 ? hi[2] : lo[2], rz);
            xmax = FX_MUL(rx < 0 ? lo[0] : hi[0], rx) + FX_MUL(rz < 0 ? lo[2] : hi[2], rz);
        }
    }
    if (wide_zoom) {
        fx safe = (1 << 29) >> zoom_shift;

        if (xmin < -safe || xmax > safe || ymin < -safe || ymax > safe)
            return 0;
    }
    xmin = (xmin << zoom_shift) + eye_dx;
    xmax = (xmax << zoom_shift) + eye_dx;
    ymin <<= zoom_shift;
    ymax <<= zoom_shift;
    rnear = recip_focal(near);
    rfar = recip_focal(far);
    x0 = CX4 + MUL_HI(xmin, xmin < 0 ? rnear : rfar);
    x1 = CX4 + MUL_HI(xmax, xmax > 0 ? rnear : rfar);
    y0 = CY4 - MUL_HI(ymax, ymax > 0 ? rnear : rfar);
    y1 = CY4 - MUL_HI(ymin, ymin < 0 ? rnear : rfar);
    c0 = (x0 >> (4 + world_shift)) - 1;
    c1 = (x1 >> (4 + world_shift)) + 1;
    r0 = (y0 >> 4) - 1;
    r1 = (y1 >> 4) + 1;
    if (c0 < 0) c0 = 0;
    if (c1 > world_cols - 1) c1 = world_cols - 1;
    for (c = c0; c <= c1; c++) {
        const column_spans *sp = &spans[c];
        int32_t n = sp->n;

        for (i = 0; i < n; i++) {
            if (range_overlaps(sp->rows[i], r0, r1)) {
                return 0;
            }
        }
    }
    return 1;
}

#ifdef HALO_COOPERATIVE_RENDER
static void (*render_checkpoint)(void);
static unsigned render_work;

void vbe_set_render_checkpoint(void (*checkpoint)(void))
{
    render_checkpoint = checkpoint;
    render_work = 0;
}

static inline void inspect_render_progress(void)
{
    if (render_checkpoint && (++render_work & 63u) == 0) render_checkpoint();
}
#else
#define inspect_render_progress() ((void)0)
#endif

static void draw_list(uint32_t first, uint32_t count)
{
    uint32_t i;

#ifdef VBE_STEREO_SPANS
    if ((frame_tag & 0x80000000u) && stereo_dx && !zoom_shift) {
        for (i = 0; i < count && open_columns > 0; i++) {
            const vbe_poly *poly = &lvl->polys[first + i];
            draw_poly(poly, !poly->style);
            inspect_render_progress();
        }
        return;
    }
#endif
    for (i = 0; i < count && open_columns > 0; i++) {
        draw_poly(&lvl->polys[first + i], 0);
        inspect_render_progress();
    }
}

/* One opaque run of a sprite column, scaled onto rows [ya, yb) of column c. */
static void sprite_run(int32_t c, int32_t ya, int32_t yb, const uint8_t *src,
                       int32_t step, const uint8_t *remap, int32_t first, int packed)
{
    column_spans *sp = &stereo_columns[c];
    uint32_t *col = fb + ((uint32_t)c << world_shift) * VBE_FB_STRIDE;
    int32_t n = sp->n;
    int32_t i;

    for (i = 0; i < n; i++) {
        uint16_t range = sp->rows[i];
        int32_t l = range & 255;
        int32_t h = range >> 8;
        int32_t s0 = ya > l ? ya : l;
        int32_t e0 = yb < h ? yb : h;
        int32_t y, at;

        if (s0 >= e0) {
            continue;
        }
        at = ((s0 - ya) * step) + (first << 8);
        for (y = s0; y < e0; y++) {
            int32_t row = at >> 8;
            unsigned pixel = packed ? (src[row >> 2] >> ((row & 3) * 2)) & 3 : src[row];
            uint32_t v = (uint32_t)remap[pixel] << ((y & 15) * 2);

            col[y >> 4] |= v;
#if VBE_XSHIFT
            col[(y >> 4) + VBE_FB_STRIDE] |= v;
#endif
            if (world_shift == 2) {
                col[(y >> 4) + 2 * VBE_FB_STRIDE] |= v;
                col[(y >> 4) + 3 * VBE_FB_STRIDE] |= v;
            }
            at += step;
        }
        if (s0 == l && e0 == h) {
            n--;
            sp->rows[i] = sp->rows[n];
            i--;
        } else if (s0 == l) {
            sp->rows[i] = row_range(e0, h);
        } else if (e0 == h) {
            sp->rows[i] = row_range(l, s0);
        } else if (n < VBE_SPANS) {
            sp->rows[n] = row_range(e0, h);
            n++;
            sp->rows[i] = row_range(l, s0);
        } else if (s0 - l >= h - e0) {
            sp->rows[i] = row_range(l, s0);
        } else {
            sp->rows[i] = row_range(e0, h);
        }
    }
    sp->n = (uint16_t)n;
    if (n == 0) {
        open_columns--;
    }
}

/* 3P Fresnel silhouette-rim shield static (hit/pop/recharge/overshield).
 * Runs only when fx_flags selects a shield mode; zero multiplies/divides per pixel. */
static void sprite_run_fx(int32_t c, int32_t ya, int32_t yb, int32_t run_top, int32_t run_bot,
                          const uint8_t *src, int32_t step, const uint8_t *remap, int32_t first,
                          int packed, unsigned fx_mode, unsigned fx_param, int col_rim,
                          int32_t wipe_y0, int32_t wipe_y1)
{
    column_spans *sp = &stereo_columns[c];
    uint32_t *col = fb + ((uint32_t)c << world_shift) * VBE_FB_STRIDE;
    const uint8_t *noise_lut = vbe_shield_noise;
    unsigned nbase = (((unsigned)c << 1) + (unsigned)c + ((fx_param << 3) - fx_param)) & 63u;
    int32_t rim_top = run_top + 2;
    int32_t rim_bot = run_bot - 2;
    int32_t n = sp->n;
    int32_t i;

    for (i = 0; i < n; i++) {
        uint16_t range = sp->rows[i];
        int32_t l = range & 255;
        int32_t h = range >> 8;
        int32_t s0 = ya > l ? ya : l;
        int32_t e0 = yb < h ? yb : h;
        int32_t y, at;
        unsigned nidx;

        if (s0 >= e0) {
            continue;
        }
        at = ((s0 - ya) * step) + (first << 8);
        nidx = (nbase + (((unsigned)s0 << 2) + (unsigned)s0)) & 63u;
        for (y = s0; y < e0; y++) {
            int32_t row = at >> 8;
            unsigned pixel = packed ? (src[row >> 2] >> ((row & 3) * 2)) & 3u : src[row];
            unsigned shade = remap[pixel];
            unsigned noise = noise_lut ? (noise_lut[nidx] & 3u) : (((unsigned)c ^ (unsigned)y ^ fx_param) & 3u);
            int is_rim = col_rim || y < rim_top || y >= rim_bot;
            uint32_t v;

            nidx = (nidx + 5u) & 63u;
            if (fx_mode == VBE_BB_FX_SHIELD_HIT) {
                if (is_rim) {
                    if (noise >= 2u) shade = 3u;
                    else if (noise == 1u && shade < 2u) shade = 2u;
                } else if (noise == 3u && ((c ^ y) & 1) == 0) {
                    shade = 3u;
                }
            } else if (fx_mode == VBE_BB_FX_SHIELD_POP) {
                if (is_rim) {
                    shade = noise ? 3u : 2u;
                } else if (noise >= 2u) {
                    shade = 3u;
                }
            } else if (fx_mode == VBE_BB_FX_SHIELD_RECHARGE) {
                if (y >= wipe_y0 && y < wipe_y1) {
                    if (is_rim) {
                        shade = noise ? 3u : 2u;
                    } else if (noise == 3u) {
                        shade = 3u;
                    } else if (noise == 2u && shade < 2u) {
                        shade = 2u;
                    }
                } else if (is_rim && noise == 3u && shade < 2u) {
                    shade = 2u;
                }
            } else if (fx_mode == VBE_BB_FX_OVERSHIELD) {
                if (is_rim) {
                    shade = noise ? 3u : 2u;
                } else if (noise == 3u && (((unsigned)c + (unsigned)y + fx_param) & 3u) == 0u) {
                    shade = 3u;
                }
            }
            v = (uint32_t)shade << ((y & 15) * 2);
            col[y >> 4] |= v;
#if VBE_XSHIFT
            col[(y >> 4) + VBE_FB_STRIDE] |= v;
#endif
            if (world_shift == 2) {
                col[(y >> 4) + 2 * VBE_FB_STRIDE] |= v;
                col[(y >> 4) + 3 * VBE_FB_STRIDE] |= v;
            }
            at += step;
        }
        if (s0 == l && e0 == h) {
            n--;
            sp->rows[i] = sp->rows[n];
            i--;
        } else if (s0 == l) {
            sp->rows[i] = row_range(e0, h);
        } else if (e0 == h) {
            sp->rows[i] = row_range(l, s0);
        } else if (n < VBE_SPANS) {
            sp->rows[n] = row_range(e0, h);
            n++;
            sp->rows[i] = row_range(l, s0);
        } else if (s0 - l >= h - e0) {
            sp->rows[i] = row_range(l, s0);
        } else {
            sp->rows[i] = row_range(e0, h);
        }
    }
    sp->n = (uint16_t)n;
    if (n == 0) {
        open_columns--;
    }
}

static void sprite_glow_run(int32_t c, int32_t ya, int32_t yb)
{
    column_spans *sp = &stereo_columns[c];
    uint32_t *col = fb + ((uint32_t)c << world_shift) * VBE_FB_STRIDE;

    /* Preserve room for the rest of the scene when the energy mask is dense. */
    if (sp->n >= VBE_SPANS - 2) {
        unsigned i;

        for (i = 0; i < sp->n; ++i) {
            uint16_t range = sp->rows[i];

            if (ya > (range & 255) && yb < (range >> 8)) return;
        }
    }
    fill_column(sp, col, ya, yb, 0xFFFFFFFFu, 0
#ifdef VBE_SURFACE_TEXTURES
                , 0
#endif
                );
}

static void draw_billboard_layer(const vbe_billboard *b, const vbe_sprite *sprite,
                                 const billboard_projection *p, int32_t sx, int32_t clip_after)
{
    int32_t base = p->base, wpx = p->width, hpx = p->height;
    int32_t c0, c1, right_col, c, ustep, vstep, u, left;
    unsigned mask = b->column_mask & 15u;
    int glow = b->column_mask & VBE_BILLBOARD_GLOW;
    unsigned fx_mode = b->fx_flags & 7u;
    unsigned fx_param = b->fx_flags >> 3;
    int use_shield_fx = !glow && fx_mode >= VBE_BB_FX_SHIELD_HIT && fx_mode <= VBE_BB_FX_OVERSHIELD;
    int32_t rim_cols = world_shift == 0 ? 2 : 1;
    int32_t wipe_y0 = 0, wipe_y1 = 0;

    if (use_shield_fx && fx_mode == VBE_BB_FX_SHIELD_RECHARGE) {
        int32_t wipe_center = base - ((hpx * (int32_t)fx_param) >> 5);
        int32_t band_half = (hpx >> 3) + 2;

        wipe_y0 = wipe_center - band_half;
        wipe_y1 = wipe_center + band_half;
    }
    c0 = (sx - (wpx >> 1)) >> world_shift;
    left = c0;
    c1 = (sx + (wpx >> 1)) >> world_shift;
    if (c1 <= c0) {
        c1 = c0 + 1;
    }
    right_col = c1;
    ustep = ((int32_t)sprite->w << 8) / (c1 - c0);
    vstep = ((int32_t)sprite->h << 8) / hpx;
    u = 0;
    if (c0 < 0) {
        u = -c0 * ustep;
        c0 = 0;
    }
    if (c1 > world_cols) {
        c1 = world_cols;
    }
    for (c = c0; c < c1; c++, u += ustep) {
        const uint8_t *run;
        int32_t src = u >> 8;
        int col_rim = 0;

        if (stereo_columns[c].n == 0) {
            continue;
        }
        if (mask && !(mask & (1u << ((c - left) & 3)))) continue;
        if (src >= sprite->w) {
            src = sprite->w - 1;
        }
        if (b->flip) {
            src = sprite->w - 1 - src;
        }
        if (sprite->packed) {
            src -= sprite->first_column;
            if ((unsigned)src >= sprite->column_count) continue;
        }
        if (use_shield_fx) {
            col_rim = (c - left < rim_cols) || (right_col - 1 - c < rim_cols);
            if (sprite->packed && (src < 2 || src >= (int32_t)sprite->column_count - 2))
                col_rim = 1;
        }
        run = sprite->data + sprite->columns[src];
        while (run[1] != 0) {
            int32_t top = run[0];
            int32_t len = run[1];
            int32_t ya_orig = base - hpx + ((top << 8) / vstep);
            int32_t yb_orig = base - hpx + (((top + len) << 8) / vstep);
            int32_t ya, yb;

            if (ya_orig >= clip_after) break;
            if (yb_orig <= ya_orig) {
                yb_orig = ya_orig + 1;
            }
            ya = ya_orig;
            yb = yb_orig;
            if (ya < 0 || yb > clip_after) {
                int32_t skip = ya < 0 ? -ya : 0;

                if (ya < 0) ya = 0;
                if (yb > clip_after) yb = clip_after;
                if (ya < yb) {
                    if (glow) sprite_glow_run(c, ya, yb);
                    else if (use_shield_fx)
                        sprite_run_fx(c, ya, yb, ya_orig, yb_orig, run + 2, vstep, b->remap,
                                      (skip * vstep) >> 8, sprite->packed, fx_mode, fx_param,
                                      col_rim, wipe_y0, wipe_y1);
                    else sprite_run(c, ya, yb, run + 2, vstep, b->remap,
                                    (skip * vstep) >> 8, sprite->packed);
                }
            } else {
                if (glow) sprite_glow_run(c, ya, yb);
                else if (use_shield_fx)
                    sprite_run_fx(c, ya, yb, ya_orig, yb_orig, run + 2, vstep, b->remap, 0,
                                  sprite->packed, fx_mode, fx_param, col_rim, wipe_y0, wipe_y1);
                else sprite_run(c, ya, yb, run + 2, vstep, b->remap, 0, sprite->packed);
            }
            run += 2 + (sprite->packed ? (len + 3) >> 2 : len);
            if (stereo_columns[c].n == 0) {
                break;
            }
        }
    }
}

static void draw_billboard(int index)
{
    const vbe_billboard *b = &bb_list[index];
    const billboard_projection *p = &bb_projected[index];
    int32_t sx = (CX4 + MUL_HI(p->x + eye_dx, p->focal)) >> 4;
    int32_t clip_after = VBE_H;

    if (b->split_row) {
        int32_t step = ((int32_t)b->sprite->h << 8) / p->height;
        int32_t seam = p->base - p->height + ((b->split_row << 8) / step);

        if (seam < clip_after) clip_after = seam;
    }
    if (clip_after > 0) draw_billboard_layer(b, b->sprite, p, sx, clip_after);
    if (b->lower_sprite) draw_billboard_layer(b, b->lower_sprite, p, sx, VBE_H);
}

/* Billboards hang off the empty child slot their position falls into. */
static void draw_slot(int32_t slot)
{
    int i;

    for (i = 0; i < bb_count; i++) {
        if (bb_slot[i] == slot) {
            draw_billboard(i);
        }
    }
}

/* Exact axis-aligned plane fast path: skips FX_MUL for zero or unit components. */
static inline fx node_plane_side(const vbe_node *n, fx x, fx y, fx z)
{
    fx side = -n->d;

    if (n->nx) side += n->nx == FX_ONE ? x : (n->nx == -FX_ONE ? -x : FX_MUL(n->nx, x));
    if (n->ny) side += n->ny == FX_ONE ? y : (n->ny == -FX_ONE ? -y : FX_MUL(n->ny, y));
    if (n->nz) side += n->nz == FX_ONE ? z : (n->nz == -FX_ONE ? -z : FX_MUL(n->nz, z));
    return side;
}

static void walk(int32_t index, int planes, int near_branch)
{
#ifndef VBE_NO_STATS
    uint32_t parent_depth = depth;
#endif
    while (index >= 0 && open_columns > 0) {
        const vbe_node *n = &lvl->nodes[index];
        unsigned marks = bb_active ? billboard_marks(index) : 0u;
        int32_t near_child, far_child, back;
        uint32_t first, count;
        fx side;

        VBE_COUNT(nodes_visited);
        inspect_render_progress();
        if (!(marks & 4u)) {
            if (planes && (planes = frustum_planes(n, (unsigned)planes)) < 0) {
                VBE_COUNT(nodes_frustum_culled);
                break;
            }
            /* Near branches usually reach open pixels. Keep the cheaper
             * frustum test there and reserve projection for the far side. */
            if (!near_branch && n->subtree_polys >= VBE_OCC_MIN && occluded(n)) {
                VBE_COUNT(nodes_occlusion_culled);
                break;
            }
        }
#ifndef VBE_NO_STATS
        if (++depth > st->max_depth) st->max_depth = depth;
#endif
        side = node_plane_side(n, eye_x, eye_y, eye_z);
        back = side < 0;
        near_child = back ? n->back : n->front;
        far_child = back ? n->front : n->back;
        first = n->poly_first + (back ? n->front_count : 0);
        count = back ? n->back_count : n->front_count;

        if (near_child >= 0) walk(near_child, planes, 1);
        else if (marks & (1u << back)) draw_slot(index * 2 + back);
        if (count) draw_list(first, count);
        if (far_child < 0 && (marks & (1u << (back ^ 1))))
            draw_slot(index * 2 + (back ^ 1));
        /* The far child is last in draw order and needs no new stack frame. */
        index = far_child;
        near_branch = 0;
    }
#ifndef VBE_NO_STATS
    depth = parent_depth;
#endif
}

/* Test the same projected sprite bounds used by the draw path, with room
 * for either eye. Off-screen sprites cannot force a BSP path to stay open. */
static int project_billboard(const vbe_billboard *b, billboard_projection *p, fx stereo)
{
    fx dx = b->x - cam_x, dy = b->y - cam_y, dz = b->z - cam_z;
    fx z = FX_MUL(dx, fwd_v[0]) + FX_MUL(dy, fwd_v[1]) + FX_MUL(dz, fwd_v[2]);
    fx y;
    int32_t left, right, half_width, step, bottom;

    if (z < FX_NEAR * 2) return 0;
    p->focal = recip_focal(z);
    p->width = MUL_HI(b->width << zoom_shift, p->focal) >> 4;
    p->height = MUL_HI(b->height << zoom_shift, p->focal) >> 4;
    if ((b->fx_flags & 7u) == VBE_BB_FX_TINY_BLOOD) {
        int32_t param = (int32_t)(b->fx_flags >> 3);
        int32_t clamp_px = (param >= 2 && param <= 5) ? param : 4;

        if (p->width < 2) p->width = 2;
        else if (p->width > clamp_px) p->width = clamp_px;
        if (p->height < 2) p->height = 2;
        else if (p->height > clamp_px) p->height = clamp_px;
    }
    if (p->width < 2 || p->height < 2) return 0;

    p->x = (FX_MUL(dx, right_v[0]) + FX_MUL(dz, right_v[2])) << zoom_shift;
    left = (CX4 + MUL_HI(p->x - stereo, p->focal)) >> 4;
    right = (CX4 + MUL_HI(p->x + stereo, p->focal)) >> 4;
    half_width = p->width >> 1;
    if (left - half_width >= VBE_W || right + half_width < 0) return 0;

    y = (FX_MUL(dx, up_v[0]) + FX_MUL(dy, up_v[1]) + FX_MUL(dz, up_v[2])) << zoom_shift;
    p->base = (CY4 - MUL_HI(y, p->focal)) >> 4;
    step = ((int32_t)b->sprite->h << 8) / p->height;
    if (step == 0) return 0;
    bottom = p->base - p->height + (((int32_t)b->sprite->h << 8) / step) + 1;
    return p->base - p->height < VBE_H && bottom > 0;
}

/* Finds each billboard's slot and forces the path to it open, so a node whose
 * polygons are off screen can't hide a sprite standing in its empty space. */
static void place_billboards(fx stereo)
{
    int i;

    bb_active = 0;
    for (i = 0; i < bb_count; i++) {
        const vbe_billboard *b = &bb_list[i];
        int32_t index = lvl->root;

        bb_slot[i] = -1;
        if (!project_billboard(b, &bb_projected[i], stereo)) continue;
        bb_active = 1;
        while (index >= 0) {
            const vbe_node *n = &lvl->nodes[index];
            fx side = node_plane_side(n, b->x, b->y + b->height / 2, b->z);
            int32_t which = side >= 0 ? 0 : 1;
            int32_t child = which ? n->back : n->front;

            unsigned marks = billboard_marks(index) | 4u;
            if (child < 0) {
                marks |= 1u << which;
                bb_slot[i] = index * 2 + which;
            }
            set_billboard_marks(index, marks);
            index = child;
        }
    }
}

static void clear_billboard_marks(void)
{
    int i;

    if (!bb_active) return;
    for (i = 0; i < bb_count; i++) {
        const vbe_billboard *b = &bb_list[i];
        int32_t index = lvl->root;

        if (bb_slot[i] < 0) continue;
        while (index >= 0) {
            const vbe_node *n = &lvl->nodes[index];
            fx side = node_plane_side(n, b->x, b->y + b->height / 2, b->z);

            set_billboard_marks(index, 0);
            index = side >= 0 ? n->front : n->back;
        }
    }
    bb_active = 0;
}

void vbe_set_billboards(const vbe_billboard *list, int count)
{
    bb_list = list;
    bb_count = count > VBE_MAX_BILLBOARDS ? VBE_MAX_BILLBOARDS : count;
}

void vbe_set_shield_noise(const uint8_t *noise64)
{
    vbe_shield_noise = noise64;
}

void vbe_set_background(const vbe_level *level)
{
    background = level;
}

#ifdef HALO_DISTANT_RING
void vbe_set_distant_background(const vbe_level *level)
{
    distant_background = level;
}
#endif

static void set_plane(int i, fx nx, fx ny, fx nz)
{
    plane_n[i][0] = nx;
    plane_n[i][1] = ny;
    plane_n[i][2] = nz;
    far_corner[i][0] = nx >= 0;
    far_corner[i][1] = ny >= 0;
    far_corner[i][2] = nz >= 0;
    plane_d[i] = FX_MUL(nx, eye_x) + FX_MUL(ny, eye_y) + FX_MUL(nz, eye_z);
    /* Rounding after reducing the plane scale can only widen culling here. */
    if (wide_zoom && i) plane_d[i] -= FX_ONE / 2;
}

static void set_view_planes(void)
{
    int i;
    wide_zoom = 0;
    if (zoom_shift >= 2) {
        const vbe_node *root = &lvl->nodes[lvl->root];
        const fx camera[3] = {cam_x, cam_y, cam_z};
        uint32_t sum = 0, largest_absolute = 0;
        const uint32_t scale = 1u << zoom_shift;

        for (i = 0; i < 3; ++i) {
            fx low = vbe_bound(lvl, root->min[i]);
            fx high = vbe_bound(lvl, root->max[i]);
            uint32_t abs_low = low < 0 ? 0u - (uint32_t)low : (uint32_t)low;
            uint32_t abs_high = high < 0 ? 0u - (uint32_t)high : (uint32_t)high;
            uint32_t far = abs_low > abs_high ? abs_low : abs_high;
            fx a = low - camera[i], b = high - camera[i];
            uint32_t abs_a = a < 0 ? 0u - (uint32_t)a : (uint32_t)a;
            uint32_t abs_b = b < 0 ? 0u - (uint32_t)b : (uint32_t)b;

            if (far > largest_absolute) largest_absolute = far;
            sum += abs_a > abs_b ? abs_a : abs_b;
        }
        wide_zoom = sum >= (uint32_t)INT32_MAX / (2u * (scale + 1u)) ||
                    largest_absolute >= (uint32_t)INT32_MAX / (2u * scale);
    }
    set_plane(0, fwd_v[0], fwd_v[1], fwd_v[2]);
    plane_d[0] += FX_NEAR;
    for (i = 0; i < 4; i++) {
        const fx *side = i < 2 ? right_v : up_v;
        fx sign = (i & 1) ? 1 : -1;
        /* The vertical viewport is 112/192 of the horizontal one. A 5/8
         * culling plane leaves eight rows of margin beyond either edge. */
        fx limit = i < 2 ? FX_ONE : 40960;
        int scale = wide_zoom ? 1 : 1 << zoom_shift;
        if (wide_zoom) limit >>= zoom_shift;
        set_plane(i + 1, FX_MUL(fwd_v[0], limit) + sign * (side[0] * scale),
                  FX_MUL(fwd_v[1], limit) + sign * (side[1] * scale),
                  FX_MUL(fwd_v[2], limit) + sign * (side[2] * scale));
    }
    depth = 0;
}

static void render_eye(uint32_t *target, fx dx, int index)
{
    int i;

    fb = target;
    eye_dx = dx;
    eye_index = index;
    stereo_columns = spans;
    eye_x = cam_x - FX_MUL(dx >> zoom_shift, right_v[0]);
    eye_y = cam_y - FX_MUL(dx >> zoom_shift, right_v[1]);
    eye_z = cam_z - FX_MUL(dx >> zoom_shift, right_v[2]);
    for (i = 0; i < world_cols; i++) {
        spans[i].n = 1;
        spans[i].rows[0] = row_range(0, VBE_H);
    }
    open_columns = world_cols;
    set_view_planes();
    /* At shallow pitch, polygon outcodes and coverage retain vertical
     * rejection while skipping the less useful vertical subtree tests. */
    walk(lvl->root, (fwd_v[1] >= -FX_ONE / 6 && fwd_v[1] <= FX_ONE / 6) ?
         FRUSTUM_HORIZONTAL : FRUSTUM_ALL, 0);
}

#if !defined(VBE_SURFACE_TEXTURES) && !defined(VBE_WALL_TEXTURES) && !defined(VBE_STEREO_SPANS)
static int polygon_visible_stereo(int n, const int32_t *sx, const int32_t *sy,
                                  int32_t *first, int32_t *last, int *left)
{
    int i, c, c0, c1, r0, r1;
    int xmin = sx[0], xmax = sx[0], ymin = sy[0], ymax = sy[0];

    for (i = 1; i < n; ++i) {
        if (sx[i] < xmin) {
            xmin = sx[i];
            *left = i;
        }
        if (sx[i] > xmax) xmax = sx[i];
        if (sy[i] < ymin) ymin = sy[i];
        if (sy[i] > ymax) ymax = sy[i];
    }
    c0 = (xmin + 7) >> 4;
    c1 = (xmax + 7) >> 4;
    r0 = (ymin >> 4) - 1;
    r1 = (ymax >> 4) + 1;
    if (c0 < 0) c0 = 0;
    if (c1 > world_cols) c1 = world_cols;
    *first = c0;
    *last = c1;
    for (c = c0; c < c1; ++c) {
        const column_spans *sp = &stereo_columns[c];
        int k, count = sp->n;

        for (k = 0; k < count; ++k) {
            if (range_overlaps(sp->rows[k], r0, r1)) return 1;
        }
    }
    return 0;
}

static inline void paint_edge_arrays_stereo(int first, int last, const uint32_t *pattern, unsigned style,
                                            const wall_projection *wall, const int16_t *side_a,
                                            const int16_t *side_b)
{
    const int stride = VBE_FB_STRIDE << world_shift;
    uint32_t *col = fb + first * stride;
    column_spans *sp = &stereo_columns[first];
    int c;

    for (c = first; c < last; ++c, ++sp, ++side_a, ++side_b, col += stride) {
        if (sp->n && (!style || ((unsigned)c & 3u) < style))
            paint_column(sp, col, *side_a, *side_b, pattern[c & 1], wall, c - first);
    }
}

static void fill_polygon_stereo(int n, const int32_t *sx, const int32_t *sy, uint32_t shade, unsigned style)
{
    const uint32_t *pattern = patterns[shade];
    int32_t xmin, xmax;
    int i, left = 0;

    if (!polygon_visible_stereo(n, sx, sy, &xmin, &xmax, &left)) return;
#ifdef VBE_SURFACE_STYLES
    style &= 3u;
#endif
#ifdef VBE_EDGE_SPANS
    if (fill_edge_spans(stereo_columns, n, sx, sy, left, xmin, xmax, pattern, style))
        return;
#endif
    for (i = 0; i < n; i++) {
        int j = i + 1 == n ? 0 : i + 1;
        if (sx[i] < sx[j]) {
            walk_edge(sx[i], sy[i], sx[j], sy[j], edge_a);
        } else if (sx[i] > sx[j]) {
            walk_edge(sx[j], sy[j], sx[i], sy[i], edge_b);
        }
    }
    VBE_COUNT(polys_filled);
    paint_edge_arrays_stereo(xmin, xmax, pattern, style, 0, &edge_a[xmin], &edge_b[xmin]);
}

static inline void draw_poly_stereo(const vbe_poly *p)
{
    const uint16_t *ids = &lvl->indices[p->first];
    int32_t sx[VBE_MAX_VERTS], sy[VBE_MAX_VERTS];
    uint32_t any = 0, all = 0xFFu;
    int n = p->count, i, eye = eye_index;

    VBE_COUNT(polys_tested);
    if (n == 3) {
        const vcache_entry *a = fetch_vertex(ids[0]);
        unsigned ca = a->code[eye];
        sx[0] = a->sx[eye];
        sy[0] = a->sy;
        const vcache_entry *b = fetch_vertex(ids[1]);
        unsigned cb = b->code[eye];
        sx[1] = b->sx[eye];
        sy[1] = b->sy;
        const vcache_entry *c = fetch_vertex(ids[2]);
        unsigned cc = c->code[eye];
        if (ca & cb & cc)
            return;
        sx[2] = c->sx[eye];
        sy[2] = c->sy;
        any = ca | cb | cc;
        all = 0;
    } else {
        for (i = 0; i < n; i++) {
            const vcache_entry *v = fetch_vertex(ids[i]);
            unsigned code = v->code[eye];

            any |= code;
            all &= code;
            sx[i] = v->sx[eye];
            sy[i] = v->sy;
        }
    }
    if (all) {
        return;
    }
    any &= OC_CLIP;
    if (any) {
        cvert a[VBE_MAX_VERTS], b[VBE_MAX_VERTS];
        const cvert *out;
        int planes = 0, bit;

        for (i = 0; i < n; i++) {
            const vcache_entry *v = fetch_vertex(ids[i]);
            a[i].x = v->x + (wide_zoom ? eye_dx >> zoom_shift : eye_dx);
            a[i].y = v->y;
            a[i].z = v->z;
        }
        for (bit = 0; bit < 5; bit++) {
            planes += (int)((any >> bit) & 1u);
        }
        n = wide_zoom ? clip_wide_polygon(a, n, b, any) : clip_polygon(a, n, b, any);
        out = (planes & 1) ? b : a;
        VBE_COUNT(polys_clipped);
        if (n < 3) {
            return;
        }
        for (i = 0; i < n; i++) {
            int32_t rf = recip_focal(out[i].z < FX_NEAR ? FX_NEAR : out[i].z);
            int scale = wide_zoom ? 1 << zoom_shift : 1;

            sx[i] = (CX4 + MUL_HI(out[i].x * scale, rf)) >> world_shift;
            sy[i] = CY4 - MUL_HI(out[i].y * scale, rf);
        }
    }
    fill_polygon_stereo(n, sx, sy, p->shade, p->style);
}

static __attribute__((noinline)) int occluded_stereo(const vbe_node *node)
{
    const fx lo[3] = {vbe_bound(lvl, node->min[0]) - cam_x, vbe_bound(lvl, node->min[1]) - cam_y,
                     vbe_bound(lvl, node->min[2]) - cam_z};
    const fx hi[3] = {vbe_bound(lvl, node->max[0]) - cam_x, vbe_bound(lvl, node->max[1]) - cam_y,
                     vbe_bound(lvl, node->max[2]) - cam_z};
    int32_t c0, c1, r0, r1, c, i;
    int32_t x0, x1, y0, y1, rnear, rfar;
    fx near, far, xmin, xmax, ymin, ymax;

    if (cardinal_yaw >= 0) {
        int d = cardinal_yaw & 1 ? 0 : 2;
        int x = 2 - d;
        int reverse_x = cardinal_yaw == 1 || cardinal_yaw == 2;

        near = cardinal_yaw & 2 ? -hi[d] : lo[d];
        if (near < FX_NEAR) return 0;
        far = cardinal_yaw & 2 ? -lo[d] : hi[d];
        xmin = reverse_x ? -hi[x] : lo[x];
        xmax = reverse_x ? -lo[x] : hi[x];
        ymin = lo[1];
        ymax = hi[1];
    } else {
        if (level_camera) {
            fx zx = fwd_v[0], zz = fwd_v[2];

            near = FX_MUL(zx < 0 ? hi[0] : lo[0], zx) + FX_MUL(zz < 0 ? hi[2] : lo[2], zz);
            if (near < FX_NEAR) return 0;
            far = FX_MUL(zx < 0 ? lo[0] : hi[0], zx) + FX_MUL(zz < 0 ? lo[2] : hi[2], zz);
            ymin = lo[1];
            ymax = hi[1];
        } else {
            view_extents(lo, hi, fwd_v, &near, &far);
            if (near < FX_NEAR) return 0;
            view_extents(lo, hi, up_v, &ymin, &ymax);
        }
        {
            fx rx = right_v[0], rz = right_v[2];

            xmin = FX_MUL(rx < 0 ? hi[0] : lo[0], rx) + FX_MUL(rz < 0 ? hi[2] : lo[2], rz);
            xmax = FX_MUL(rx < 0 ? lo[0] : hi[0], rx) + FX_MUL(rz < 0 ? lo[2] : hi[2], rz);
        }
    }
    if (wide_zoom) {
        fx safe = (1 << 29) >> zoom_shift;

        if (xmin < -safe || xmax > safe || ymin < -safe || ymax > safe)
            return 0;
    }
    xmin = (xmin << zoom_shift) + eye_dx;
    xmax = (xmax << zoom_shift) + eye_dx;
    ymin <<= zoom_shift;
    ymax <<= zoom_shift;
    rnear = recip_focal(near);
    rfar = recip_focal(far);
    x0 = CX4 + MUL_HI(xmin, xmin < 0 ? rnear : rfar);
    x1 = CX4 + MUL_HI(xmax, xmax > 0 ? rnear : rfar);
    y0 = CY4 - MUL_HI(ymax, ymax > 0 ? rnear : rfar);
    y1 = CY4 - MUL_HI(ymin, ymin < 0 ? rnear : rfar);
    c0 = (x0 >> (4 + world_shift)) - 1;
    c1 = (x1 >> (4 + world_shift)) + 1;
    r0 = (y0 >> 4) - 1;
    r1 = (y1 >> 4) + 1;
    if (c0 < 0) c0 = 0;
    if (c1 > world_cols - 1) c1 = world_cols - 1;
    for (c = c0; c <= c1; c++) {
        const column_spans *sp = &stereo_columns[c];
        int32_t n = sp->n;

        for (i = 0; i < n; i++) {
            if (range_overlaps(sp->rows[i], r0, r1)) {
                return 0;
            }
        }
    }
    return 1;
}

static void draw_list_stereo(uint32_t first, uint32_t count)
{
    uint32_t i;

    for (i = 0; i < count && open_columns > 0; i++) {
        draw_poly_stereo(&lvl->polys[first + i]);
        inspect_render_progress();
    }
}

static void walk_single_stereo(int32_t index, int planes, int near_branch)
{
#ifndef VBE_NO_STATS
    uint32_t parent_depth = depth;
#endif
    while (index >= 0 && open_columns > 0) {
        const vbe_node *n = &lvl->nodes[index];
        unsigned marks = bb_active ? billboard_marks(index) : 0u;
        int32_t near_child, far_child, back;
        uint32_t first, count;
        fx side;

        VBE_COUNT(nodes_visited);
        inspect_render_progress();
        if (!(marks & 4u)) {
            if (planes && (planes = frustum_planes(n, (unsigned)planes)) < 0) {
                VBE_COUNT(nodes_frustum_culled);
                break;
            }
            if (!near_branch && n->subtree_polys >= VBE_OCC_MIN && occluded_stereo(n)) {
                VBE_COUNT(nodes_occlusion_culled);
                break;
            }
        }
#ifndef VBE_NO_STATS
        if (++depth > st->max_depth) st->max_depth = depth;
#endif
        side = node_plane_side(n, eye_x, eye_y, eye_z);
        back = side < 0;
        near_child = back ? n->back : n->front;
        far_child = back ? n->front : n->back;
        first = n->poly_first + (back ? n->front_count : 0);
        count = back ? n->back_count : n->front_count;

        if (near_child >= 0) walk_single_stereo(near_child, planes, 1);
        else if (marks & (1u << back)) draw_slot(index * 2 + back);
        if (count) draw_list_stereo(first, count);
        if (far_child < 0 && (marks & (1u << (back ^ 1))))
            draw_slot(index * 2 + (back ^ 1));
        index = far_child;
        near_branch = 0;
    }
#ifndef VBE_NO_STATS
    depth = parent_depth;
#endif
}

static void render_background_stereo(void)
{
    const vbe_level *world = lvl;
    fx x = cam_x, y = cam_y, z = cam_z;
    int saved_bb = bb_active;

    bb_active = 0;
    lvl = background;
#ifdef HALO_DISTANT_RING
    if (distant_background && !zoom_shift)
        lvl = distant_background;
#endif
    cam_x = cam_y = cam_z = 0;
    eye_x = -FX_MUL(eye_dx >> zoom_shift, right_v[0]);
    eye_y = 0;
    eye_z = -FX_MUL(eye_dx >> zoom_shift, right_v[2]);
    frame_tag ^= 0x80000000u;
    set_view_planes();
    walk_single_stereo(lvl->root, (fwd_v[1] >= -FX_ONE / 6 && fwd_v[1] <= FX_ONE / 6) ?
         FRUSTUM_HORIZONTAL : FRUSTUM_ALL, 0);
    frame_tag ^= 0x80000000u;
    cam_x = x;
    cam_y = y;
    cam_z = z;
    lvl = world;
    bb_active = saved_bb;
}

typedef struct {
    uint32_t *target;
    column_spans *columns;
    fx dx, x, y, z, distances[5];
    int open, index;
} stereo_eye_state;

static inline void select_stereo_eye(stereo_eye_state *e, int planes)
{
    fb = e->target;
    eye_dx = e->dx;
    eye_index = e->index;
    stereo_columns = e->columns;
    open_columns = e->open;
    if (planes) {
        eye_x = e->x; eye_y = e->y; eye_z = e->z;
        memcpy(plane_d, e->distances, sizeof(plane_d));
    }
}

static void stereo_slot(int32_t slot, stereo_eye_state eyes[2])
{
    for (int eye = 0; eye < 2; ++eye) {
        if (eyes[eye].open <= 0) continue;
        select_stereo_eye(&eyes[eye], 0);
        draw_slot(slot);
        eyes[eye].open = open_columns;
    }
}

static void stereo_list(uint32_t first, uint32_t count, stereo_eye_state eyes[2])
{
    for (uint32_t i = 0; i < count; ++i) {
        for (int eye = 0; eye < 2; ++eye) {
            if (eyes[eye].open <= 0) continue;
            select_stereo_eye(&eyes[eye], 0);
            draw_poly_stereo(&lvl->polys[first + i]);
            eyes[eye].open = open_columns;
        }
        inspect_render_progress();
    }
}

/* Frustum normals and chosen box corners are equal for the two eyes;
 * only the plane distances differ. Preserve both original comparisons. */
static void frustum_planes_pair(const vbe_node *node, int pending[2],
                                const stereo_eye_state eyes[2])
{
    unsigned mask = (unsigned)(pending[0] | pending[1]);

    for (unsigned i = 0, bit = 1; mask >= bit; ++i, bit <<= 1) {
        if (!(mask & bit)) continue;
        const fx *n = plane_n[i];
        const uint8_t *corner = far_corner[i];
        fx px = vbe_bound(lvl, corner[0] ? node->max[0] : node->min[0]);
        fx pz = vbe_bound(lvl, corner[2] ? node->max[2] : node->min[2]);
        fx maximum = FX_MUL(n[0], px) + FX_MUL(n[2], pz);
        if (!(level_camera && i < 3)) {
            fx py = vbe_bound(lvl, corner[1] ? node->max[1] : node->min[1]);
            maximum += FX_MUL(n[1], py);
        }
        unsigned remaining = 0;
        for (int eye = 0; eye < 2; ++eye) {
            if (pending[eye] < 0 || !(pending[eye] & bit)) continue;
            if (maximum < eyes[eye].distances[i]) pending[eye] = -1;
            else remaining |= 1u << eye;
        }
        if (!remaining) continue;
        px = vbe_bound(lvl, corner[0] ? node->min[0] : node->max[0]);
        pz = vbe_bound(lvl, corner[2] ? node->min[2] : node->max[2]);
        fx minimum = FX_MUL(n[0], px) + FX_MUL(n[2], pz);
        if (!(level_camera && i < 3)) {
            fx py = vbe_bound(lvl, corner[1] ? node->min[1] : node->max[1]);
            minimum += FX_MUL(n[1], py);
        }
        for (int eye = 0; eye < 2; ++eye)
            if ((remaining & (1u << eye)) && minimum >= eyes[eye].distances[i])
                pending[eye] &= ~bit;
    }
}

static __attribute__((noinline)) unsigned occluded_pair(const vbe_node *node, const stereo_eye_state eyes[2])
{
    const fx lo[3] = {vbe_bound(lvl, node->min[0]) - cam_x, vbe_bound(lvl, node->min[1]) - cam_y,
                     vbe_bound(lvl, node->min[2]) - cam_z};
    const fx hi[3] = {vbe_bound(lvl, node->max[0]) - cam_x, vbe_bound(lvl, node->max[1]) - cam_y,
                     vbe_bound(lvl, node->max[2]) - cam_z};
    int32_t c0, c1, r0, r1, c, i;
    int32_t x0, x1, y0, y1, rnear, rfar;
    fx near, far, xmin, xmax, ymin, ymax;

    if (cardinal_yaw >= 0) {
        int d = cardinal_yaw & 1 ? 0 : 2;
        int x = 2 - d;
        int reverse_x = cardinal_yaw == 1 || cardinal_yaw == 2;

        near = cardinal_yaw & 2 ? -hi[d] : lo[d];
        if (near < FX_NEAR) return 0;
        far = cardinal_yaw & 2 ? -lo[d] : hi[d];
        xmin = reverse_x ? -hi[x] : lo[x];
        xmax = reverse_x ? -lo[x] : hi[x];
        ymin = lo[1];
        ymax = hi[1];
    } else {
        if (level_camera) {
            fx zx = fwd_v[0], zz = fwd_v[2];

            near = FX_MUL(zx < 0 ? hi[0] : lo[0], zx) + FX_MUL(zz < 0 ? hi[2] : lo[2], zz);
            if (near < FX_NEAR) return 0;
            far = FX_MUL(zx < 0 ? lo[0] : hi[0], zx) + FX_MUL(zz < 0 ? lo[2] : hi[2], zz);
            ymin = lo[1];
            ymax = hi[1];
        } else {
            view_extents(lo, hi, fwd_v, &near, &far);
            if (near < FX_NEAR) return 0;
            view_extents(lo, hi, up_v, &ymin, &ymax);
        }
        {
            fx rx = right_v[0], rz = right_v[2];

            xmin = FX_MUL(rx < 0 ? hi[0] : lo[0], rx) + FX_MUL(rz < 0 ? hi[2] : lo[2], rz);
            xmax = FX_MUL(rx < 0 ? lo[0] : hi[0], rx) + FX_MUL(rz < 0 ? lo[2] : hi[2], rz);
        }
    }
    if (wide_zoom) {
        fx safe = (1 << 29) >> zoom_shift;

        if (xmin < -safe || xmax > safe || ymin < -safe || ymax > safe)
            return 0;
    }

    xmin <<= zoom_shift;
    xmax <<= zoom_shift;
    ymin <<= zoom_shift;
    ymax <<= zoom_shift;
    rnear = recip_focal(near);
    rfar = recip_focal(far);
    y0 = CY4 - MUL_HI(ymax, ymax > 0 ? rnear : rfar);
    y1 = CY4 - MUL_HI(ymin, ymin < 0 ? rnear : rfar);
    r0 = (y0 >> 4) - 1;
    r1 = (y1 >> 4) + 1;
    unsigned rejected = 0;
    for (int eye = 0; eye < 2; ++eye) {
        fx left = xmin + eyes[eye].dx, right = xmax + eyes[eye].dx;
        x0 = CX4 + MUL_HI(left, left < 0 ? rnear : rfar);
        x1 = CX4 + MUL_HI(right, right > 0 ? rnear : rfar);
        c0 = (x0 >> (4 + world_shift)) - 1;
        c1 = (x1 >> (4 + world_shift)) + 1;
        if (c0 < 0) c0 = 0;
        if (c1 > world_cols - 1) c1 = world_cols - 1;
        int visible = 0;
        for (c = c0; c <= c1 && !visible; ++c) {
            const column_spans *sp = &eyes[eye].columns[c];
            for (i = 0; i < sp->n; ++i) {
                if (range_overlaps(sp->rows[i], r0, r1)) {
                    visible = 1;
                    break;
                }
            }
        }
        if (!visible) rejected |= 1u << eye;
    }
    return rejected;
}

static int32_t finish_stereo_node(int32_t index, int back, stereo_eye_state eyes[2])
{
    const vbe_node *n = &lvl->nodes[index];
    unsigned marks = bb_active ? billboard_marks(index) : 0u;
    uint32_t first = n->poly_first + (back ? n->front_count : 0);
    uint32_t count = back ? n->back_count : n->front_count;
    int32_t far_child = back ? n->front : n->back;

    if (count) stereo_list(first, count, eyes);
    if (far_child < 0 && (marks & (1u << (back ^ 1))))
        stereo_slot(index * 2 + (back ^ 1), eyes);
    return far_child;
}

/* Save only the pending node, its two plane masks and its facing choice.
 * A bounded explicit stack avoids one large C frame for every near child.
 * If its capacity is reached, the original per-eye walker finishes that
 * whole untouched subtree before pending parents resume. */
static void walk_stereo(int32_t index, int left_planes, int right_planes,
                        int near_branch, stereo_eye_state eyes[2])
{
    uint32_t pending[128];
    unsigned count = 0;

    for (;;) {
        while (index >= 0) {
            const vbe_node *n = &lvl->nodes[index];
            int planes[2] = {left_planes, right_planes};
            unsigned active = 0, marks = bb_active ? billboard_marks(index) : 0u;

            inspect_render_progress();
            if (eyes[0].open <= 0 && eyes[1].open <= 0) return;
            if (eyes[0].open <= 0 || eyes[1].open <= 0) {
                for (int eye = 0; eye < 2; ++eye) {
                    if (eyes[eye].open <= 0) continue;
                    select_stereo_eye(&eyes[eye], 1);
                    walk_single_stereo(index, planes[eye], near_branch);
                    eyes[eye].open = open_columns;
                }
                break;
            }
            if (!(marks & 4u)) frustum_planes_pair(n, planes, eyes);
            for (int eye = 0; eye < 2; ++eye) {
                VBE_COUNT(nodes_visited);
                if (planes[eye] < 0) {
                    VBE_COUNT(nodes_frustum_culled);
                    continue;
                }
                active |= 1u << eye;
            }
            if (active == 3u && !(marks & 4u) && !near_branch && n->subtree_polys >= VBE_OCC_MIN) {
                unsigned rejected = occluded_pair(n, eyes);
#ifndef VBE_NO_STATS
                if (rejected & 1u) VBE_COUNT(nodes_occlusion_culled);
                if (rejected & 2u) VBE_COUNT(nodes_occlusion_culled);
#endif
                active &= ~rejected;
            }
            if (!active) break;
            if (active != 3u || count == 128u) {
                for (int eye = 0; eye < 2; ++eye) {
                    if (!(active & (1u << eye))) continue;
                    select_stereo_eye(&eyes[eye], 1);
                    walk_single_stereo(index, planes[eye], near_branch);
                    eyes[eye].open = open_columns;
                }
                break;
            }
            int back[2];
            fx base = -n->d;
            if (n->ny) base += n->ny == FX_ONE ? eyes[0].y : (n->ny == -FX_ONE ? -eyes[0].y : FX_MUL(n->ny, eyes[0].y));
            if (n->nx == 0 && n->nz == 0) {
                back[0] = back[1] = base < 0;
            } else {
                for (int eye = 0; eye < 2; ++eye) {
                    fx side = base;
                    if (n->nx) side += n->nx == FX_ONE ? eyes[eye].x : (n->nx == -FX_ONE ? -eyes[eye].x : FX_MUL(n->nx, eyes[eye].x));
                    if (n->nz) side += n->nz == FX_ONE ? eyes[eye].z : (n->nz == -FX_ONE ? -eyes[eye].z : FX_MUL(n->nz, eyes[eye].z));
                    back[eye] = side < 0;
                }
            }
            if (back[0] != back[1]) {
                for (int eye = 0; eye < 2; ++eye) {
                    select_stereo_eye(&eyes[eye], 1);
                    walk_single_stereo(index, planes[eye], near_branch);
                    eyes[eye].open = open_columns;
                }
                break;
            }
            int side = back[0];
            int32_t near_child = side ? n->back : n->front;
            if (near_child >= 0) {
                pending[count++] = ((uint32_t)index << 11) | (unsigned)planes[0] |
                                   ((unsigned)planes[1] << 5) | ((unsigned)side << 10);
                index = near_child;
                left_planes = planes[0]; right_planes = planes[1];
                near_branch = 1;
                continue;
            }
            if (marks & (1u << side)) stereo_slot(index * 2 + side, eyes);
            index = finish_stereo_node(index, side, eyes);
            left_planes = planes[0]; right_planes = planes[1];
            near_branch = 0;
        }
        if (!count) return;
        uint32_t frame = pending[--count];
        index = (int32_t)(frame >> 11);
        left_planes = frame & 31u;
        right_planes = (frame >> 5) & 31u;
        index = finish_stereo_node(index, (frame >> 10) & 1u, eyes);
        near_branch = 0;
    }
}

static void render_stereo_shared(uint32_t *left, uint32_t *right)
{
    stereo_eye_state eyes[2];

    for (int eye = 0; eye < 2; ++eye) {
        stereo_eye_state *e = &eyes[eye];
        e->target = eye ? right : left;
        e->dx = eye ? -stereo_dx : stereo_dx;
        e->index = eye;
        e->columns = spans + eye * world_cols;
        e->x = cam_x - FX_MUL(e->dx >> zoom_shift, right_v[0]);
        e->y = cam_y - FX_MUL(e->dx >> zoom_shift, right_v[1]);
        e->z = cam_z - FX_MUL(e->dx >> zoom_shift, right_v[2]);
        e->open = world_cols;
        select_stereo_eye(e, 0);
        eye_x = e->x; eye_y = e->y; eye_z = e->z;
        for (int i = 0; i < world_cols; ++i) {
            stereo_columns[i].n = 1;
            stereo_columns[i].rows[0] = row_range(0, VBE_H);
        }
        set_view_planes();
        memcpy(e->distances, plane_d, sizeof(plane_d));
    }
    int planes = (fwd_v[1] >= -FX_ONE / 6 && fwd_v[1] <= FX_ONE / 6) ? FRUSTUM_HORIZONTAL : FRUSTUM_ALL;
    walk_stereo(lvl->root, planes, planes, 0, eyes);
    if (bb_active) clear_billboard_marks();
    for (int eye = 0; eye < 2; ++eye) {
        if (show_sky && background && eyes[eye].open > 0) {
            select_stereo_eye(&eyes[eye], 1);
            render_background_stereo();
        }
    }
    stereo_columns = spans;
}
#endif

static void render_background(void)
{
    const vbe_level *world = lvl;
    fx x = cam_x, y = cam_y, z = cam_z;
    int saved_bb = bb_active;

    bb_active = 0;
    lvl = background;
#ifdef HALO_DISTANT_RING
    if (distant_background && !zoom_shift)
        lvl = distant_background;
#endif
    cam_x = cam_y = cam_z = 0;
    eye_x = -FX_MUL(eye_dx >> zoom_shift, right_v[0]);
    eye_y = 0;
    eye_z = -FX_MUL(eye_dx >> zoom_shift, right_v[2]);
    /* Use a different cache key space for the background's vertex IDs. */
    frame_tag ^= 0x80000000u;
    set_view_planes();
    walk(lvl->root, (fwd_v[1] >= -FX_ONE / 6 && fwd_v[1] <= FX_ONE / 6) ?
         FRUSTUM_HORIZONTAL : FRUSTUM_ALL, 0);
    frame_tag ^= 0x80000000u;
    cam_x = x;
    cam_y = y;
    cam_z = z;
    lvl = world;
    bb_active = saved_bb;
}

void vbe_render(const vbe_level *level, const vbe_camera *camera,
                uint32_t *left, uint32_t *right, vbe_stats *stats)
{
    static uint32_t frame;
    fx sy = vbe_sin[camera->yaw & 1023];
    fx cy = vbe_sin[(camera->yaw + 256) & 1023];
    fx sp = vbe_sin[camera->pitch & 1023];
    fx cp = vbe_sin[(camera->pitch + 256) & 1023];

    if (!spread_ready) {
        init_tables();
    }
    memset(stats, 0, sizeof(*stats));
    st = stats;
    lvl = level;
#ifdef VBE_STEREO_SPANS
    for (unsigned i = 0; i < STEREO_SPAN_SLOTS; ++i)
        stereo_spans[i].key = 0;
    stereo_spans_saved = stereo_spans_reused = 0;
#endif
    frame = (frame + 1) & 0x7FFFu;
    if (frame == 0) {
        memset(vcache, 0, sizeof(vcache));
        frame = 1;
    }
    frame_tag = frame << 16;
    zoom_shift = camera->zoom_shift;
    cam_x = camera->x;
    cam_y = camera->y;
    cam_z = camera->z;
    right_v[0] = cy;
    right_v[1] = 0;
    right_v[2] = -sy;
    up_v[0] = -FX_MUL(sy, sp);
    up_v[1] = cp;
    up_v[2] = -FX_MUL(cy, sp);
    fwd_v[0] = FX_MUL(sy, cp);
    fwd_v[1] = sp;
    fwd_v[2] = FX_MUL(cy, cp);
    level_camera = sp == 0 && cp == FX_ONE;
    /* A level cardinal view is an exact signed permutation of world axes. */
    cardinal_yaw = level_camera && !(camera->yaw & 255) ? (camera->yaw & 1023) >> 8 : -1;

    {
        stereo_dx = camera->eye_half << zoom_shift;
        if (bb_count)
            place_billboards(stereo_dx < 0 ? -stereo_dx : stereo_dx);
        else
            bb_active = 0;
        /* The left eye sits to the left, so scene points move right in view. */
#if !defined(VBE_SURFACE_TEXTURES) && !defined(VBE_WALL_TEXTURES) && !defined(VBE_STEREO_SPANS)
#if VBE_MAX_NODES > 16384
        if (stereo_dx) {
#else
        if (stereo_dx && world_cols * 2 <= VBE_COLS) {
#endif
            render_stereo_shared(left, right);
        } else
#endif
        {
            render_eye(left, stereo_dx, 0);
            if (stereo_dx) {
                if (show_sky && background && open_columns > 0) {
                    if (bb_active) clear_billboard_marks();
                    render_background();
                    if (bb_count) place_billboards(stereo_dx < 0 ? -stereo_dx : stereo_dx);
                }
                render_eye(right, -stereo_dx, 1);
            }
            if (bb_active) clear_billboard_marks();
            if (show_sky && background && open_columns > 0) render_background();
        }
        if (!stereo_dx) {
            int column, row;
            for (column = 0; column < VBE_W; ++column) {
                int base = column * VBE_FB_STRIDE;
                for (row = 0; row < VBE_H / 16; ++row) right[base + row] = left[base + row];
            }
        }
    }
#ifdef VBE_STEREO_SPANS
    vbe_stereo_saved = stereo_spans_saved;
    vbe_stereo_reused = stereo_spans_reused;
#endif
}
