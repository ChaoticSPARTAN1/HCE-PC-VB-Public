/* vbe: fixed-point stereo BSP renderer for the Virtual Boy.
 *
 * Content-neutral and reusable. Levels come from tools/bspc.py, which accepts
 * any OBJ mesh. Rendering is front to back with an exact per-column coverage
 * mask, so every pixel is written once and no z-buffer is needed.
 *
 * Fixed horizontal FOV of 90 degrees (focal length 192 = half the screen
 * width), which makes the side clip planes |x| <= z and needs no multiplies.
 * Stereo convergence belongs to the VIP world parallax (GP), not this code.
 */
#ifndef VBE_INCLUDED
#define VBE_INCLUDED

#include <stdint.h>

#define VBE_W         384
#define VBE_H         224
#define VBE_FB_STRIDE 16   /* 32-bit words per column: 256 rows at 2bpp */
#ifndef VBE_SPANS
#define VBE_SPANS     7    /* open row ranges per column; 3 dropped pieces and failed the reference test */
#endif
#ifndef VBE_XSHIFT
#define VBE_XSHIFT    0    /* 1 or 2 draws the world in columns of two or four pixels */
#endif
#if VBE_XSHIFT < 0 || VBE_XSHIFT > 2
#error Unsupported world column width
#endif
#define VBE_COLS      (VBE_W >> VBE_XSHIFT)
#define VBE_MAX_VERTS 16   /* per polygon, after clipping */
#ifndef VBE_VCACHE
#define VBE_VCACHE    512  /* direct-mapped; the full level does not fit WRAM */
#endif
#ifndef VBE_OCC_MIN
#define VBE_OCC_MIN   12   /* minimum subtree polygons for an occlusion test */
#endif

#ifndef VBE_MAX_BILLBOARDS
#define VBE_MAX_BILLBOARDS 24
#endif
#ifndef VBE_MAX_NODES
#define VBE_MAX_NODES 2048
#endif

typedef int32_t fx; /* 16.16 */

#define FX_ONE  65536
#define FX_NEAR 16384 /* 0.25 units */

/* GCC lowers 64-bit products to a software ___muldi3 on this target, so the
 * V810 build uses MUL directly: low word in the operand, high word in r30. */
#ifdef __v810__
static inline int32_t mul_parts(int32_t a, int32_t b, int32_t *high)
{
    int32_t hi;

    __asm__("mul %2, %0\n\tmov r30, %1"
            : "+r"(a), "=&r"(hi) : "r"(b) : "r30", "cc");
    *high = hi;
    return a;
}
#else
static inline int32_t mul_parts(int32_t a, int32_t b, int32_t *high)
{
    int64_t product = (int64_t)a * b;

    *high = (int32_t)(product >> 32);
    return (int32_t)product;
}
#endif

static inline int32_t MUL_HI(int32_t a, int32_t b)
{
#ifdef __v810__
    __asm__("mul %1, %0\n\tmov r30, %0"
            : "+r"(a) : "r"(b) : "r30", "cc");
    return a;
#else
    int32_t hi;

    (void)mul_parts(a, b, &hi);
    return hi;
#endif
}

/* Arithmetic shift right of the 64-bit product; shift is a constant 1..31. */
static inline int32_t mul_shift(int32_t a, int32_t b, int shift)
{
    int32_t hi;
    uint32_t lo = (uint32_t)mul_parts(a, b, &hi);

    return (int32_t)((lo >> shift) | ((uint32_t)hi << (32 - shift)));
}

#ifdef __v810__
static inline int32_t mul_q16(int32_t a, int32_t b)
{
    __asm__("mul %1, %0\n\tshr 16, %0\n\tshl 16, r30\n\tor r30, %0"
            : "+r"(a) : "r"(b) : "r30", "cc");
    return a;
}
#define FX_MUL(a, b) ((fx)mul_q16((a), (b)))
#else
#define FX_MUL(a, b) ((fx)mul_shift((a), (b), 16))
#endif

typedef struct { fx x, y, z; } vbe_vert;

typedef struct {
    uint32_t first; /* into the index array */
    uint8_t  count;
    uint8_t  shade; /* 0..6: four VIP shades plus three dither mixes */
    uint16_t style; /* material coverage in quarters, zero for an opaque face */
} vbe_poly;

typedef struct {
    fx       nx, ny, nz, d;
#ifdef VBE_PACKED_BOUNDS
    int16_t  min[3], max[3];
#else
    fx       min[3], max[3];
#endif
#ifdef VBE_COMPACT_NODES
    int16_t  front, back;  /* node index, or -1 */
    uint16_t poly_first, front_count, back_count, subtree_polys;
#else
    int32_t  front, back;  /* node index, or -1 */
    uint32_t poly_first;   /* front-facing list, then back-facing list */
    uint16_t front_count;
    uint16_t back_count;
    uint32_t subtree_polys;
#endif
} vbe_node;

typedef struct {
    uint32_t magic; /* "VBSP" */
    uint32_t version;
    uint32_t vert_count;
    uint32_t poly_count;
    uint32_t index_count;
    uint32_t node_count;
    int32_t  root;
    uint32_t reserved;
} vbe_level_header;

#define VBE_MAGIC   0x50534256u
#if defined(VBE_PACKED_BOUNDS)
#if !defined(VBE_COMPACT_NODES)
#error VBE_PACKED_BOUNDS requires VBE_COMPACT_NODES
#endif
#define VBE_VERSION 3u
#define VBE_NODE_BYTES 40
#elif defined(VBE_COMPACT_NODES)
#define VBE_VERSION 2u
#define VBE_NODE_BYTES 52
#else
#define VBE_VERSION 1u
#define VBE_NODE_BYTES 60
#endif

typedef struct {
    const vbe_vert *verts;
    const vbe_poly *polys;
    const uint16_t *indices;
    const vbe_node *nodes;
    int32_t         root;
    uint32_t        vert_count;
#ifdef VBE_PACKED_BOUNDS
    uint32_t        bound_shift;
    fx              floor;
#endif
} vbe_level;

static inline fx vbe_bound(const vbe_level *level, int32_t value)
{
#ifdef VBE_PACKED_BOUNDS
    return (fx)((uint32_t)value << level->bound_shift);
#else
    (void)level;
    return value;
#endif
}

static inline fx vbe_level_floor(const vbe_level *level)
{
#ifdef VBE_PACKED_BOUNDS
    return level->floor;
#else
    return level->nodes[level->root].min[1];
#endif
}

typedef struct {
    fx      x, y, z;
    int32_t yaw, pitch; /* 1024 units per turn */
    fx      eye_half;   /* half the interocular distance */
    int32_t zoom_shift; /* 0 normal, 1 for 2x, 2 for 4x, 3 for 8x */
} vbe_camera;

typedef struct {
    uint32_t nodes_visited;
    uint32_t nodes_frustum_culled;
    uint32_t nodes_occlusion_culled;
    uint32_t polys_tested;
    uint32_t polys_clipped;
    uint32_t polys_filled;
    uint32_t columns_walked;
    uint32_t words_written;
    uint32_t vcache_hits;
    uint32_t vcache_misses;
    uint32_t max_depth;
} vbe_stats;

/* A scaled sprite. Each column is a list of opaque runs: top row, length, and
 * shades (1..3). Length 0 ends. Packed sprites store four shades per byte and
 * omit columns outside [first_column, first_column + column_count). */
typedef struct {
    uint16_t        w, h;
    const uint16_t *columns;
    const uint8_t  *data;
    uint8_t         packed, first_column, column_count;
} vbe_sprite;

/* A sprite standing in the world. Depth order against walls comes from the BSP
 * walk, so it needs no z-buffer. x, y, z is the point on the ground beneath it. */
typedef struct {
    fx                x, y, z;
    fx                width, height;
    const vbe_sprite *sprite;
    const uint8_t    *remap;  /* four entries: pixel value to shade */
    uint8_t           flip;
    uint8_t           column_mask; /* low bits repeat over columns; zero uses all columns */
    uint8_t           split_row; /* nonzero clips the main sprite at this source row */
    uint8_t           fx_flags; /* 3P Fresnel shield static / tiny blood clamping */
    const vbe_sprite *lower_sprite; /* optional same-size sprite behind the main sprite */
} vbe_billboard;

/* Full-bright masked scenery yields if a run would exhaust world spans. */
#define VBE_BILLBOARD_GLOW 0x80u

#define VBE_BB_FX_NONE            0u
#define VBE_BB_FX_SHIELD_HIT      1u
#define VBE_BB_FX_SHIELD_POP      2u
#define VBE_BB_FX_SHIELD_RECHARGE 3u
#define VBE_BB_FX_OVERSHIELD      4u
#define VBE_BB_FX_TINY_BLOOD      5u
#define VBE_BB_FX(mode, param) ((uint8_t)(((mode) & 7u) | (((param) & 31u) << 3)))

/* The list stays in use until replaced, and must outlive the render calls. */
void vbe_set_billboards(const vbe_billboard *list, int count);
void vbe_set_shield_noise(const uint8_t *noise64);
/* An optional camera-centered 3D layer drawn behind the level and billboards. */
void vbe_set_background(const vbe_level *level);
#ifdef VBE_SURFACE_TEXTURES
void vbe_set_surface_ticks(uint32_t ticks);
#endif
#ifdef HALO_DISTANT_RING
void vbe_set_distant_background(const vbe_level *level);
#endif
#ifdef VBE_RUNTIME_XSHIFT
void vbe_set_render_options(int quarter_width, int sky_visible);
#endif

/* Returns 0 on success. The blob must stay valid and be 4-byte aligned. */
int vbe_level_bind(vbe_level *level, const void *blob, uint32_t size);

/* Renders both eyes. Each buffer is VBE_W * VBE_FB_STRIDE words in the VIP
 * layout (column major, 2bpp, low bits topmost) and must arrive zeroed. */
#ifdef HALO_COOPERATIVE_RENDER
void vbe_set_render_checkpoint(void (*checkpoint)(void));
#endif
void vbe_render(const vbe_level *level, const vbe_camera *camera,
                uint32_t *left, uint32_t *right, vbe_stats *stats);

/* Sine of an angle (1024 units per turn), 16.16. */
fx vbe_sin_q16(int32_t angle);

/* Bytes of static working memory, for the 64KB WRAM budget. */
uint32_t vbe_work_bytes(void);

#endif
