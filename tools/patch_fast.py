#!/usr/bin/env python3
"""One-off edit of vbe.c: logical columns (VBE_XSHIFT), packed span records, and
a fast path for columns with a single open range."""
import os

root = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
path = os.path.join(root, "engine", "src", "vbe.c")
s = open(path).read()


def swap(old, new):
    global s
    assert old in s, old[:60]
    s = s.replace(old, new)


swap("""static uint8_t  span_n[VBE_W];
static uint8_t  span_lo[VBE_W][VBE_SPANS];
static uint8_t  span_hi[VBE_W][VBE_SPANS];
static int16_t  edge_a[VBE_W];
static int16_t  edge_b[VBE_W];
""", """typedef struct {
    int16_t n;
    int16_t lo[VBE_SPANS];
    int16_t hi[VBE_SPANS];
    int16_t pad;
} column_spans;

static column_spans spans[VBE_COLS];
static int16_t  edge_a[VBE_COLS];
static int16_t  edge_b[VBE_COLS];
""")
swap("""    return (uint32_t)(sizeof(vcache) + sizeof(span_n) + sizeof(span_lo) +
                      sizeof(span_hi) + sizeof(edge_a) + sizeof(edge_b) +
                      sizeof(patterns));
""", """    return (uint32_t)(sizeof(vcache) + sizeof(spans) + sizeof(edge_a) +
                      sizeof(edge_b) + sizeof(patterns));
""")
swap("""    if (c1 > VBE_W) c1 = VBE_W;
    if (c0 >= c1) {
        return;
    }
    slope = (int32_t)(((yb - ya) * 65536) / (xb - xa));
    y = (ya << 12) + mul_shift(slope, c0 * 16 + 8 - xa, 4);
    for (c = c0; c < c1; c++) {
        int32_t row = (y + 0x7FFF) >> 16;
        if (row < 0) row = 0;
        if (row > VBE_H) row = VBE_H;
        table[c] = (int16_t)row;
        y += slope;
    }
""", """    if (c1 > VBE_COLS) c1 = VBE_COLS;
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
""")

a = s.index("/* Writes rows [y0, y1) of one column.")
b = s.index("static void draw_poly(")
s = s[:a] + """/* Writes rows [y0, y1) of one logical column. Nothing has been drawn there yet
 * and the buffer arrives zeroed, so whole words store directly and edges merge. */
static inline void write_span(uint32_t *col, int32_t y0, int32_t y1, uint32_t pat)
{
    int32_t w0 = y0 >> 4;
    int32_t w1 = (y1 - 1) >> 4;
    uint32_t m0 = 0xFFFFFFFFu << ((y0 & 15) * 2);
    uint32_t m1 = 0xFFFFFFFFu >> ((15 - ((y1 - 1) & 15)) * 2);
    int32_t w;

    VBE_COUNT(words_written);
    if (w0 == w1) {
        uint32_t v = pat & m0 & m1;
        col[w0] |= v;
#if VBE_XSHIFT
        col[w0 + VBE_FB_STRIDE] |= v;
#endif
        return;
    }
    col[w0] |= pat & m0;
    col[w1] |= pat & m1;
#if VBE_XSHIFT
    col[w0 + VBE_FB_STRIDE] |= pat & m0;
    col[w1 + VBE_FB_STRIDE] |= pat & m1;
#endif
    for (w = w0 + 1; w < w1; w++) {
        col[w] = pat;
#if VBE_XSHIFT
        col[w + VBE_FB_STRIDE] = pat;
#endif
    }
}

static void fill_column(column_spans *sp, uint32_t *col, int32_t a, int32_t b, uint32_t pat)
{
    int32_t n = sp->n;
    int32_t i;

    for (i = 0; i < n; i++) {
        int32_t l = sp->lo[i];
        int32_t h = sp->hi[i];
        int32_t s, e;

        if (b <= l || a >= h) {
            continue;
        }
        s = a > l ? a : l;
        e = b < h ? b : h;
        write_span(col, s, e, pat);
        if (s == l && e == h) {
            n--;
            sp->lo[i] = sp->lo[n];
            sp->hi[i] = sp->hi[n];
            i--;
        } else if (s == l) {
            sp->lo[i] = (int16_t)e;
        } else if (e == h) {
            sp->hi[i] = (int16_t)s;
        } else if (n < VBE_SPANS) {
            sp->lo[n] = (int16_t)e;
            sp->hi[n] = (int16_t)h;
            n++;
            sp->hi[i] = (int16_t)s;
        } else if (s - l >= h - e) {
            sp->hi[i] = (int16_t)s; /* out of slots: keep the larger piece */
        } else {
            sp->lo[i] = (int16_t)e;
        }
    }
    sp->n = (int16_t)n;
    if (n == 0) {
        open_columns--;
    }
}

static void fill_polygon(int n, const int32_t *sx, const int32_t *sy, uint32_t shade)
{
    const uint32_t *pattern = patterns[shade];
    int32_t xmin = VBE_COLS, xmax = 0, c;
    int i;

    for (i = 0; i < n; i++) {
        int j = i + 1 == n ? 0 : i + 1;
        if (sx[i] < sx[j]) {
            walk_edge(sx[i], sy[i], sx[j], sy[j], edge_a, &xmin, &xmax);
        } else if (sx[i] > sx[j]) {
            walk_edge(sx[j], sy[j], sx[i], sy[i], edge_b, &xmin, &xmax);
        }
    }
    VBE_COUNT(polys_filled);
    for (c = xmin; c < xmax; c++) {
        column_spans *sp = &spans[c];
        int32_t count = sp->n;
        int32_t a, b;

        if (count == 0) {
            continue;
        }
        a = edge_a[c];
        b = edge_b[c];
        if (a > b) {
            int32_t t = a; a = b; b = t;
        }
        VBE_COUNT(columns_walked);
        if (a >= b) {
            continue;
        }
        if (count == 1) {
            /* The usual case: one open range, so test it without the list. */
            int32_t l = sp->lo[0];
            int32_t h = sp->hi[0];

            if (b <= l || a >= h) {
                continue;
            }
            if (a <= l) {
                int32_t e = b < h ? b : h;

                write_span(fb + ((uint32_t)c << VBE_XSHIFT) * VBE_FB_STRIDE, l, e, pattern[c & 1]);
                if (e == h) {
                    sp->n = 0;
                    open_columns--;
                } else {
                    sp->lo[0] = (int16_t)e;
                }
                continue;
            }
            if (b >= h) {
                write_span(fb + ((uint32_t)c << VBE_XSHIFT) * VBE_FB_STRIDE, a, h, pattern[c & 1]);
                sp->hi[0] = (int16_t)a;
                continue;
            }
        }
        fill_column(sp, fb + ((uint32_t)c << VBE_XSHIFT) * VBE_FB_STRIDE, a, b, pattern[c & 1]);
    }
}

""" + s[b:]

swap("""            sx[i] = CX4 + MUL_HI(v[i]->x + eye_dx, v[i]->rf);
            sy[i] = v[i]->sy;
""", """            sx[i] = (CX4 + MUL_HI(v[i]->x + eye_dx, v[i]->rf)) >> VBE_XSHIFT;
            sy[i] = v[i]->sy;
""")
swap("""            sx[i] = CX4 + MUL_HI(out[i].x, rf);
            sy[i] = CY4 - MUL_HI(out[i].y, rf);
""", """            sx[i] = (CX4 + MUL_HI(out[i].x, rf)) >> VBE_XSHIFT;
            sy[i] = CY4 - MUL_HI(out[i].y, rf);
""")
swap("""    c0 = (x0 >> 4) - 1;
    c1 = (x1 >> 4) + 1;
""", """    c0 = (x0 >> (4 + VBE_XSHIFT)) - 1;
    c1 = (x1 >> (4 + VBE_XSHIFT)) + 1;
""")
swap("""    if (c1 > VBE_W - 1) c1 = VBE_W - 1;
    for (c = c0; c <= c1; c++) {
        int32_t n = span_n[c];

        for (i = 0; i < n; i++) {
            if (r1 >= span_lo[c][i] && r0 < span_hi[c][i]) {
                return 0;
            }
        }
    }
""", """    if (c1 > VBE_COLS - 1) c1 = VBE_COLS - 1;
    for (c = c0; c <= c1; c++) {
        const column_spans *sp = &spans[c];
        int32_t n = sp->n;

        for (i = 0; i < n; i++) {
            if (r1 >= sp->lo[i] && r0 < sp->hi[i]) {
                return 0;
            }
        }
    }
""")
swap("""    for (i = 0; i < VBE_W; i++) {
        span_n[i] = 1;
        span_lo[i][0] = 0;
        span_hi[i][0] = VBE_H;
    }
    open_columns = VBE_W;
""", """    for (i = 0; i < VBE_COLS; i++) {
        spans[i].n = 1;
        spans[i].lo[0] = 0;
        spans[i].hi[0] = VBE_H;
    }
    open_columns = VBE_COLS;
""")
open(path, "w").write(s)

path = os.path.join(root, "engine", "include", "vbe.h")
s = open(path).read()
swap("""#define VBE_SPANS     4    /* open row ranges tracked per column */
""", """#define VBE_SPANS     3    /* open row ranges tracked per column */
#ifndef VBE_XSHIFT
#define VBE_XSHIFT    0    /* 1 draws the world in double-width columns */
#endif
#define VBE_COLS      (VBE_W >> VBE_XSHIFT)
""")
open(path, "w").write(s)
print("patched")
