#!/usr/bin/env python3
"""One-off edit of vbe.c: per-column open-span lists replace the coverage mask."""
import os
path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "engine", "src", "vbe.c")
s = open(path).read()

def swap(old, new):
    global s
    assert old in s, old[:50]
    s = s.replace(old, new)

swap("""static uint16_t coverage[VBE_W][VBE_COV_WORDS];
static uint8_t  open_top[VBE_W]; /* first and last coverage word not yet full */
static uint8_t  open_bot[VBE_W];
static int16_t  edge_a[VBE_W];
static int16_t  edge_b[VBE_W];
static uint16_t spread[256];     /* 8 coverage bits to 16 framebuffer bits */
static uint32_t patterns[7][2];
""", """/* Rows of each column still open, as a short list of [lo, hi) ranges. Polygons
 * arrive front to back, so an open range only ever shrinks or splits. */
static uint8_t  span_n[VBE_W];
static uint8_t  span_lo[VBE_W][VBE_SPANS];
static uint8_t  span_hi[VBE_W][VBE_SPANS];
static int16_t  edge_a[VBE_W];
static int16_t  edge_b[VBE_W];
static uint32_t patterns[7][2];
""")
swap("""    int i, b, level, parity;

    for (i = 0; i < 256; i++) {
        uint16_t v = 0;
        for (b = 0; b < 8; b++) {
            if (i & (1 << b)) {
                v |= (uint16_t)(3u << (b * 2));
            }
        }
        spread[i] = v;
    }
    for (level""", """    int b, level, parity;

    for (level""")
swap("""    return (uint32_t)(sizeof(vcache) + sizeof(coverage) + sizeof(open_top) +
                      sizeof(open_bot) + sizeof(edge_a) + sizeof(edge_b) +
                      sizeof(spread) + sizeof(patterns));
""", """    return (uint32_t)(sizeof(vcache) + sizeof(span_n) + sizeof(span_lo) +
                      sizeof(span_hi) + sizeof(edge_a) + sizeof(edge_b) +
                      sizeof(patterns));
""")
a = s.index("static void fill_column(")
b = s.index("static void fill_polygon(")
s = s[:a] + """/* Writes rows [y0, y1) of one column. Nothing has been drawn there yet, and the
 * buffer arrives zeroed, so whole words store directly and edges merge. */
static inline void write_span(uint32_t *col, int32_t y0, int32_t y1, uint32_t pat)
{
    int32_t w0 = y0 >> 4;
    int32_t w1 = (y1 - 1) >> 4;
    uint32_t m0 = 0xFFFFFFFFu << ((y0 & 15) * 2);
    uint32_t m1 = 0xFFFFFFFFu >> ((15 - ((y1 - 1) & 15)) * 2);
    int32_t w;

    VBE_COUNT(words_written);
    if (w0 == w1) {
        col[w0] |= pat & m0 & m1;
        return;
    }
    col[w0] |= pat & m0;
    for (w = w0 + 1; w < w1; w++) {
        col[w] = pat;
    }
    col[w1] |= pat & m1;
}

static void fill_column(int32_t c, int32_t a, int32_t b, const uint32_t *pattern)
{
    uint8_t *lo = span_lo[c];
    uint8_t *hi = span_hi[c];
    int32_t n = span_n[c];
    uint32_t *col = fb + c * VBE_FB_STRIDE;
    uint32_t pat = pattern[c & 1];
    int32_t i;

    for (i = 0; i < n; i++) {
        int32_t l = lo[i];
        int32_t h = hi[i];
        int32_t s, e;

        if (b <= l || a >= h) {
            continue;
        }
        s = a > l ? a : l;
        e = b < h ? b : h;
        write_span(col, s, e, pat);
        if (s == l && e == h) {
            n--;
            lo[i] = lo[n];
            hi[i] = hi[n];
            i--;
        } else if (s == l) {
            lo[i] = (uint8_t)e;
        } else if (e == h) {
            hi[i] = (uint8_t)s;
        } else if (n < VBE_SPANS) {
            lo[n] = (uint8_t)e;
            hi[n] = (uint8_t)h;
            n++;
            hi[i] = (uint8_t)s;
        } else if (s - l >= h - e) {
            hi[i] = (uint8_t)s; /* out of slots: keep the larger piece */
        } else {
            lo[i] = (uint8_t)e;
        }
    }
    span_n[c] = (uint8_t)n;
    if (n == 0) {
        open_columns--;
    }
}

""" + s[b:]
swap("""        if (open_top[c] > open_bot[c]) {
            continue;
        }
        if (a > b) {""", """        if (span_n[c] == 0) {
            continue;
        }
        if (a > b) {""")
swap("""    for (c = c0; c <= c1; c++) {
        int32_t top = open_top[c];
        int32_t bot = open_bot[c];

        if (top <= bot && r1 >= top * 16 && r0 <= bot * 16 + 15) {
            return 0;
        }
    }
    return 1;
""", """    for (c = c0; c <= c1; c++) {
        int32_t n = span_n[c];

        for (i = 0; i < n; i++) {
            if (r1 >= span_lo[c][i] && r0 < span_hi[c][i]) {
                return 0;
            }
        }
    }
    return 1;
""")
swap("""    memset(coverage, 0, sizeof(coverage));
    memset(open_top, 0, sizeof(open_top));
    memset(open_bot, VBE_COV_WORDS - 1, sizeof(open_bot));
    open_columns = VBE_W;
""", """    for (i = 0; i < VBE_W; i++) {
        span_n[i] = 1;
        span_lo[i][0] = 0;
        span_hi[i][0] = VBE_H;
    }
    open_columns = VBE_W;
""")
open(path, "w").write(s)

path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "engine", "include", "vbe.h")
s = open(path).read()
swap("#define VBE_COV_WORDS 14   /* 16-pixel groups in the 224 visible rows */\n",
     "#define VBE_SPANS     4    /* open row ranges tracked per column */\n")
open(path, "w").write(s)

path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "game", "platform_vb.c")
s = open(path).read()
swap("    return 0xFFFFu - ((high << 8) | low);\n", "    return 0xFFFFu - ((high << 8) | low); /* differences need & 0xFFFF */\n")
open(path, "w").write(s)

path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "game", "bench.c")
s = open(path).read()
swap("        status_block.render_ticks = t1 - t0;\n", "        status_block.render_ticks = (t1 - t0) & 0xFFFFu;\n")
swap("        dt = plat_ticks() - t0;\n", "        dt = (plat_ticks() - t0) & 0xFFFFu;\n")
swap("""        if (status_block.frames > 8 && t1 - t0 > status_block.worst_ticks) {
            status_block.worst_ticks = t1 - t0;
        }
        bucket = (t1 - t0) / 100;
""", """        if (status_block.frames > 8 && status_block.render_ticks > status_block.worst_ticks) {
            status_block.worst_ticks = status_block.render_ticks;
        }
        bucket = status_block.render_ticks / 100;
""")
open(path, "w").write(s)
print("patched")
