#!/usr/bin/env python3
"""Write deliberately broken copies of the renderer for tools/controls.sh.

Each break must really change the source, so a failed replacement stops here
instead of quietly producing an unbroken control.
"""
import os
import sys

out = sys.argv[1]
src = open("engine/src/vbe.c").read()


def broken(text, pairs):
    for old, new in pairs:
        if old not in text:
            sys.exit("control source no longer contains: " + old.splitlines()[0])
        text = text.replace(old, new)
    return text


# Far side first: polygons arrive back to front, so near ones get hidden.
reverse = broken(src, [(
    "        visit(n->front, index, 0);\n"
    "        draw_list(n->poly_first, n->front_count);\n"
    "        visit(n->back, index, 1);\n",
    "        visit(n->back, index, 1);\n"
    "        draw_list(n->poly_first, n->front_count);\n"
    "        visit(n->front, index, 0);\n")])

# Spans never shrink, so every polygon draws over whatever came before it.
nospan = broken(src, [
    ("    sp->n = (int16_t)n;\n    if (n == 0) {\n        open_columns--;\n    }\n}\n\n"
     "static void fill_polygon",
     "    sp->n = 1; sp->lo[0] = 0; sp->hi[0] = VBE_H;\n}\n\n"
     "static void fill_polygon"),
    ("        if (count == 1) {\n            /* The usual case",
     "        if (0) {\n            /* The usual case"),
])

with open(os.path.join(out, "reverse.c"), "w") as f:
    f.write(reverse)
with open(os.path.join(out, "nospan.c"), "w") as f:
    f.write(nospan)
