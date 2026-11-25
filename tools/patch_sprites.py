#!/usr/bin/env python3
"""One-off edit of the renderer: shared fixed-point helpers in vbe.h, and
billboards drawn inside the BSP walk so walls hide them correctly."""
import os

root = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
path = os.path.join(root, "engine", "src", "vbe.c")
s = open(path).read()


def swap(old, new):
    global s
    assert old in s, old[:60]
    s = s.replace(old, new)


# The multiply helpers move to the header so game code shares them.
a = s.index("/* GCC lowers 64-bit products")
b = s.index("typedef struct {\n    fx       x, y, z; /* centre-camera view space */")
s = s[:a] + s[b:]

swap("""static void walk(int32_t index)
{
    const vbe_node *n;
    fx side;

    if (index < 0 || open_columns <= 0) {
        return;
    }
    n = &lvl->nodes[index];
    VBE_COUNT(nodes_visited);
    if (outside_frustum(n)) {
        VBE_COUNT(nodes_frustum_culled);
        return;
    }
    if (n->subtree_polys >= VBE_OCC_MIN && occluded(n)) {
        VBE_COUNT(nodes_occlusion_culled);
        return;
    }
""", """/* One opaque run of a sprite column, scaled onto rows [ya, yb) of column c. */
static void sprite_run(int32_t c, int32_t ya, int32_t yb, const uint8_t *src,
                       int32_t step, const uint8_t *remap)
{
    column_spans *sp = &spans[c];
    uint32_t *col = fb + ((uint32_t)c << VBE_XSHIFT) * VBE_FB_STRIDE;
    int32_t n = sp->n;
    int32_t i;

    for (i = 0; i < n; i++) {
        int32_t l = sp->lo[i];
        int32_t h = sp->hi[i];
        int32_t s0 = ya > l ? ya : l;
        int32_t e0 = yb < h ? yb : h;
        int32_t y, at;

        if (s0 >= e0) {
            continue;
        }
        at = (s0 - ya) * step;
        for (y = s0; y < e0; y++) {
            uint32_t v = (uint32_t)remap[src[at >> 8]] << ((y & 15) * 2);

            col[y >> 4] |= v;
#if VBE_XSHIFT
            col[(y >> 4) + VBE_FB_STRIDE] |= v;
#endif
            at += step;
        }
        if (s0 == l && e0 == h) {
            n--;
            sp->lo[i] = sp->lo[n];
            sp->hi[i] = sp->hi[n];
            i--;
        } else if (s0 == l) {
            sp->lo[i] = (int16_t)e0;
        } else if (e0 == h) {
            sp->hi[i] = (int16_t)s0;
        } else if (n < VBE_SPANS) {
            sp->lo[n] = (int16_t)e0;
            sp->hi[n] = (int16_t)h;
            n++;
            sp->hi[i] = (int16_t)s0;
        } else if (s0 - l >= h - e0) {
            sp->hi[i] = (int16_t)s0;
        } else {
            sp->lo[i] = (int16_t)e0;
        }
    }
    sp->n = (int16_t)n;
    if (n == 0) {
        open_columns--;
    }
}

static void draw_billboard(const vbe_billboard *b)
{
    const vbe_sprite *sprite = b->sprite;
    fx dx = b->x - cam_x;
    fx dy = b->y - cam_y;
    fx dz = b->z - cam_z;
    fx vx = FX_MUL(dx, right_v[0]) + FX_MUL(dy, right_v[1]) + FX_MUL(dz, right_v[2]) + eye_dx;
    fx vy = FX_MUL(dx, up_v[0]) + FX_MUL(dy, up_v[1]) + FX_MUL(dz, up_v[2]);
    fx vz = FX_MUL(dx, fwd_v[0]) + FX_MUL(dy, fwd_v[1]) + FX_MUL(dz, fwd_v[2]);
    int32_t rf, sx, base, wpx, hpx, c0, c1, c, ustep, vstep, u;

    if (vz < FX_NEAR * 2) {
        return;
    }
    rf = recip_focal(vz);
    sx = (CX4 + MUL_HI(vx, rf)) >> 4;              /* centre, full-width pixels */
    base = (CY4 - MUL_HI(vy, rf)) >> 4;            /* feet row */
    wpx = MUL_HI(b->width, rf) >> 4;
    hpx = MUL_HI(b->height, rf) >> 4;
    if (wpx < 2 || hpx < 2) {
        return;
    }
    c0 = (sx - (wpx >> 1)) >> VBE_XSHIFT;
    c1 = (sx + (wpx >> 1)) >> VBE_XSHIFT;
    if (c1 <= c0) {
        c1 = c0 + 1;
    }
    ustep = ((int32_t)sprite->w << 8) / (c1 - c0);
    vstep = ((int32_t)sprite->h << 8) / hpx;
    u = 0;
    if (c0 < 0) {
        u = -c0 * ustep;
        c0 = 0;
    }
    if (c1 > VBE_COLS) {
        c1 = VBE_COLS;
    }
    for (c = c0; c < c1; c++, u += ustep) {
        const uint8_t *run;
        int32_t src = u >> 8;

        if (spans[c].n == 0) {
            continue;
        }
        if (src >= sprite->w) {
            src = sprite->w - 1;
        }
        if (b->flip) {
            src = sprite->w - 1 - src;
        }
        run = sprite->data + sprite->columns[src];
        while (run[1] != 0) {
            int32_t top = run[0];
            int32_t len = run[1];
            int32_t ya = base - hpx + ((top << 8) / vstep);
            int32_t yb = base - hpx + (((top + len) << 8) / vstep);

            if (yb <= ya) {
                yb = ya + 1;
            }
            if (ya < 0 || yb > VBE_H) {
                int32_t skip = ya < 0 ? -ya : 0;
                const uint8_t *from = run + 2 + ((skip * vstep) >> 8);

                if (ya < 0) ya = 0;
                if (yb > VBE_H) yb = VBE_H;
                if (ya < yb) {
                    sprite_run(c, ya, yb, from, vstep, b->remap);
                }
            } else {
                sprite_run(c, ya, yb, run + 2, vstep, b->remap);
            }
            run += 2 + len;
            if (spans[c].n == 0) {
                break;
            }
        }
    }
}

/* Billboards hang off the empty child slot their position falls into. */
static void draw_slot(int32_t slot)
{
    int i;

    for (i = 0; i < bb_count; i++) {
        if (bb_slot[i] == slot) {
            draw_billboard(&bb_list[i]);
        }
    }
}

static void walk(int32_t index);

static inline void visit(int32_t child, int32_t parent, int32_t which)
{
    if (child >= 0) {
        walk(child);
    } else if (bb_mark[parent] & (1u << which)) {
        draw_slot(parent * 2 + which);
    }
}

static void walk(int32_t index)
{
    const vbe_node *n;
    fx side;

    if (index < 0 || open_columns <= 0) {
        return;
    }
    n = &lvl->nodes[index];
    VBE_COUNT(nodes_visited);
    if (!(bb_mark[index] & 4u)) {
        if (outside_frustum(n)) {
            VBE_COUNT(nodes_frustum_culled);
            return;
        }
        if (n->subtree_polys >= VBE_OCC_MIN && occluded(n)) {
            VBE_COUNT(nodes_occlusion_culled);
            return;
        }
    }
""")
swap("""        walk(n->front);
        draw_list(n->poly_first, n->front_count);
        walk(n->back);
    } else {
        walk(n->back);
        draw_list(n->poly_first + n->front_count, n->back_count);
        walk(n->front);
    }
""", """        visit(n->front, index, 0);
        draw_list(n->poly_first, n->front_count);
        visit(n->back, index, 1);
    } else {
        visit(n->back, index, 1);
        draw_list(n->poly_first + n->front_count, n->back_count);
        visit(n->front, index, 0);
    }
""")
swap("""static void set_plane(int i, fx nx, fx ny, fx nz)
""", """/* Finds each billboard's slot and forces the path to it open, so a node whose
 * polygons are off screen can't hide a sprite standing in its empty space. */
static void place_billboards(void)
{
    int i;

    for (i = 0; i < bb_count; i++) {
        const vbe_billboard *b = &bb_list[i];
        int32_t index = lvl->root;

        bb_slot[i] = -1;
        while (index >= 0) {
            const vbe_node *n = &lvl->nodes[index];
            fx side = FX_MUL(n->nx, b->x) + FX_MUL(n->ny, b->y + b->height / 2) +
                      FX_MUL(n->nz, b->z) - n->d;
            int32_t which = side >= 0 ? 0 : 1;
            int32_t child = which ? n->back : n->front;

            bb_mark[index] |= 4u;
            if (child < 0) {
                bb_mark[index] |= (uint8_t)(1u << which);
                bb_slot[i] = index * 2 + which;
            }
            index = child;
        }
    }
}

static void clear_billboard_marks(void)
{
    int i;

    for (i = 0; i < bb_count; i++) {
        const vbe_billboard *b = &bb_list[i];
        int32_t index = lvl->root;

        while (index >= 0) {
            const vbe_node *n = &lvl->nodes[index];
            fx side = FX_MUL(n->nx, b->x) + FX_MUL(n->ny, b->y + b->height / 2) +
                      FX_MUL(n->nz, b->z) - n->d;

            bb_mark[index] = 0;
            index = side >= 0 ? n->front : n->back;
        }
    }
}

void vbe_set_billboards(const vbe_billboard *list, int count)
{
    bb_list = list;
    bb_count = count > VBE_MAX_BILLBOARDS ? VBE_MAX_BILLBOARDS : count;
}

static void set_plane(int i, fx nx, fx ny, fx nz)
""")
swap("""static const vbe_level *lvl;
""", """static const vbe_billboard *bb_list;
static int      bb_count;
static int32_t  bb_slot[VBE_MAX_BILLBOARDS];
static uint8_t  bb_mark[VBE_MAX_NODES]; /* 1, 2: slot holds sprites; 4: keep path */

static const vbe_level *lvl;
""")
swap("""    /* The left eye sits to the left, so scene points move right in view. */
    render_eye(left, camera->eye_half);
    render_eye(right, -camera->eye_half);
""", """    place_billboards();
    /* The left eye sits to the left, so scene points move right in view. */
    render_eye(left, camera->eye_half);
    render_eye(right, -camera->eye_half);
    clear_billboard_marks();
""")
swap("""    return (uint32_t)(sizeof(vcache) + sizeof(spans) + sizeof(edge_a) +
                      sizeof(edge_b) + sizeof(patterns));
""", """    return (uint32_t)(sizeof(vcache) + sizeof(spans) + sizeof(edge_a) +
                      sizeof(edge_b) + sizeof(patterns) + sizeof(bb_mark) +
                      sizeof(bb_slot));
""")
swap("""    if (need != size || h->vert_count > 0xFFFFu) {
        return -1;
    }
""", """    if (need != size || h->vert_count > 0xFFFFu || h->node_count > VBE_MAX_NODES) {
        return -1;
    }
""")
open(path, "w").write(s)

path = os.path.join(root, "engine", "include", "vbe.h")
s = open(path).read()
swap("""typedef int32_t fx; /* 16.16 */

#define FX_ONE  65536
#define FX_NEAR 16384 /* 0.25 units */
""", """#ifndef VBE_MAX_BILLBOARDS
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

    __asm__("mul %2, %0\\n\\tmov r30, %1"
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
    int32_t hi;

    (void)mul_parts(a, b, &hi);
    return hi;
}

/* Arithmetic shift right of the 64-bit product; shift is a constant 1..31. */
static inline int32_t mul_shift(int32_t a, int32_t b, int shift)
{
    int32_t hi;
    uint32_t lo = (uint32_t)mul_parts(a, b, &hi);

    return (int32_t)((lo >> shift) | ((uint32_t)hi << (32 - shift)));
}

#define FX_MUL(a, b) ((fx)mul_shift((a), (b), 16))
""")
swap("""/* Returns 0 on success. The blob must stay valid and be 4-byte aligned. */
""", """/* A scaled sprite. columns[x] is an offset into data, where each column is a list
 * of opaque runs: top row, length, then one pixel per row (1..3). Length 0 ends. */
typedef struct {
    uint16_t        w, h;
    const uint16_t *columns;
    const uint8_t  *data;
} vbe_sprite;

/* A sprite standing in the world. Depth order against walls comes from the BSP
 * walk, so it needs no z-buffer. x, y, z is the point on the ground beneath it. */
typedef struct {
    fx                x, y, z;
    fx                width, height;
    const vbe_sprite *sprite;
    const uint8_t    *remap;  /* four entries: pixel value to shade */
    uint8_t           flip;
} vbe_billboard;

/* The list stays in use until replaced, and must outlive the render calls. */
void vbe_set_billboards(const vbe_billboard *list, int count);

/* Returns 0 on success. The blob must stay valid and be 4-byte aligned. */
""")
open(path, "w").write(s)
print("patched")
