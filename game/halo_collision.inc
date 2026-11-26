/* Imported collision planes are in metres, in the render coordinate basis. */
static const uint32_t *collision_data(void)
{
    return (const uint32_t *)arena.solids;
}

typedef struct { int32_t plane, back, front; } halo_node;
typedef struct { uint16_t plane, back, front; } halo_packed_node;

static inline int collision_packed(void)
{
#ifdef HALO_PACKED_COLLISION
    return HALO_PACKED_COLLISION;
#else
    return (collision_data()[0] & 0x80000000u) != 0;
#endif
}

static inline unsigned collision_count(void)
{
    return collision_data()[0] & 0x7FFFFFFFu;
}

static const fx *collision_planes(void)
{
    const uint32_t *data = collision_data();
    unsigned count = data[0] & 0x7FFFFFFFu;
    unsigned bytes = collision_packed() ? (count * sizeof(halo_packed_node) + 3u) & ~3u :
                     count * sizeof(halo_node);

    return (const fx *)((const uint8_t *)(data + 2) + bytes);
}

static inline int collision_branch(int index, unsigned count, int packed)
{
    return packed ? (unsigned)index < count : index >= 0;
}

static inline int collision_solid_leaf(int index, int packed)
{
    return index == (packed ? 0xFFFF : -1);
}

static __attribute__((always_inline)) inline halo_node collision_node_at(const void *nodes, int index, int packed)
{
    if (packed) {
        const halo_packed_node *n = &((const halo_packed_node *)nodes)[index];

        return (halo_node){n->plane, n->back, n->front};
    }
    return ((const halo_node *)nodes)[index];
}

/* Exact axis-aligned plane fast path: skips FX_MUL for zero or unit components. */
static __attribute__((always_inline)) inline fx plane_distance(const fx *p, const fx xyz[3])
{
    fx d = -p[3];
    fx nx = p[0], ny = p[1], nz = p[2];

    if (nx) d += nx == FX_ONE ? xyz[0] : (nx == -FX_ONE ? -xyz[0] : FX_MUL(nx, xyz[0]));
    if (ny) d += ny == FX_ONE ? xyz[1] : (ny == -FX_ONE ? -xyz[1] : FX_MUL(ny, xyz[1]));
    if (nz) d += nz == FX_ONE ? xyz[2] : (nz == -FX_ONE ? -xyz[2] : FX_MUL(nz, xyz[2]));
    return d;
}

static int point_solid(const fx xyz[3])
{
    const uint32_t *data = collision_data();
    const void *nodes = data + 2;
    const fx *planes = collision_planes();
    int packed = collision_packed();
    unsigned count = data[0] & 0x7FFFFFFFu;
    int node = 0;

    while (collision_branch(node, count, packed)) {
        halo_node n = collision_node_at(nodes, node, packed);

        node = plane_distance(planes + n.plane * 4, xyz) >= 0 ? n.front : n.back;
    }
    return collision_solid_leaf(node, packed);
}

/* Crossing endpoints have opposite signs, so the fraction is nonnegative.
 * Use pure 32-bit scaled division so V810 never pulls in software ___udivdi3. */
static fx segment_fraction(fx a, fx b)
{
    uint32_t numerator = a < 0 ? 0u - (uint32_t)a : (uint32_t)a;
    uint32_t denominator = a < 0 ? (uint32_t)b - (uint32_t)a : (uint32_t)a - (uint32_t)b;
    uint32_t q;

    if (numerator <= 0xFFFFu) {
        q = (numerator << 16) / denominator;
    } else if (numerator <= 0xFFFFFu) {
        q = (numerator << 12) / (denominator >> 4);
    } else if (numerator <= 0xFFFFFFu) {
        q = (numerator << 8) / (denominator >> 8);
    } else if (numerator <= 0xFFFFFFFu) {
        q = (numerator << 4) / (denominator >> 12);
    } else {
        q = numerator / (denominator >> 16);
    }
    if (q > (uint32_t)FX_ONE)
        q = (uint32_t)FX_ONE;
    return (fx)q;
}

/* Visit the segment's near interval before the far interval using an explicit
 * stack to avoid V810 recursive frame overhead on every plane crossing. */
typedef struct {
    int node;
    fx from[3], to[3], lo, hi;
} seg_frame;

static int segment_walk(const void *nodes, const fx *planes, unsigned count, int packed,
                        int node, const fx from_in[3], const fx to_in[3], fx lo, fx hi, fx *hit)
{
    seg_frame stack[40];
    int sp = 0;
    fx from[3] = {from_in[0], from_in[1], from_in[2]};
    fx to[3] = {to_in[0], to_in[1], to_in[2]};

    for (;;) {
        while (collision_branch(node, count, packed)) {
            halo_node n = collision_node_at(nodes, node, packed);
            const fx *p = planes + n.plane * 4;
            fx a = plane_distance(p, from);
            fx b = plane_distance(p, to);

            if (a >= 0 && b >= 0) {
                node = n.front;
            } else if (a < 0 && b < 0) {
                node = n.back;
            } else {
                fx middle[3], fraction = segment_fraction(a, b);
                fx at = lo + FX_MUL(hi - lo, fraction);
                int first = a >= 0 ? n.front : n.back;
                int second = a >= 0 ? n.back : n.front;

                middle[0] = from[0] + FX_MUL(to[0] - from[0], fraction);
                middle[1] = from[1] + FX_MUL(to[1] - from[1], fraction);
                middle[2] = from[2] + FX_MUL(to[2] - from[2], fraction);
                if (sp < 40) {
                    seg_frame *f = &stack[sp++];
                    f->node = second;
                    f->from[0] = middle[0]; f->from[1] = middle[1]; f->from[2] = middle[2];
                    f->to[0] = to[0]; f->to[1] = to[1]; f->to[2] = to[2];
                    f->lo = at; f->hi = hi;
                    to[0] = middle[0]; to[1] = middle[1]; to[2] = middle[2];
                    hi = at;
                    node = first;
                } else {
                    return segment_walk(nodes, planes, count, packed, first, from, middle, lo, at, hit) ||
                           segment_walk(nodes, planes, count, packed, second, middle, to, at, hi, hit);
                }
            }
        }
        if (collision_solid_leaf(node, packed)) {
            *hit = lo;
            return 1;
        }
        if (sp == 0) return 0;
        {
            const seg_frame *f = &stack[--sp];
            node = f->node;
            from[0] = f->from[0]; from[1] = f->from[1]; from[2] = f->from[2];
            to[0] = f->to[0]; to[1] = f->to[1]; to[2] = f->to[2];
            lo = f->lo; hi = f->hi;
        }
    }
}

/* Floor and clearance probes share x and z at both endpoints. Reuse those
 * products and avoid recursive calls with a compact explicit stack. */
typedef struct {
    int node;
    fx y0, y1, lo, hi;
} vseg_frame;

static int segment_vertical_walk(const void *nodes, const fx *planes, unsigned count, int packed,
                                 int node, fx x, fx z, fx y0, fx y1, fx lo, fx hi, fx *hit)
{
    vseg_frame stack[40];
    int sp = 0;

    for (;;) {
        while (collision_branch(node, count, packed)) {
            halo_node n = collision_node_at(nodes, node, packed);
            const fx *p = planes + n.plane * 4;
            fx nx = p[0], ny = p[1], nz = p[2];
            fx xz = -p[3];
            fx a, b;

            if (nx) xz += nx == FX_ONE ? x : (nx == -FX_ONE ? -x : FX_MUL(nx, x));
            if (nz) xz += nz == FX_ONE ? z : (nz == -FX_ONE ? -z : FX_MUL(nz, z));
            if (ny == 0) {
                node = xz >= 0 ? n.front : n.back;
                continue;
            }
            if (ny == FX_ONE) {
                a = xz + y0;
                b = xz + y1;
            } else if (ny == -FX_ONE) {
                a = xz - y0;
                b = xz - y1;
            } else {
                a = xz + FX_MUL(ny, y0);
                b = xz + FX_MUL(ny, y1);
            }
            if (a >= 0 && b >= 0) {
                node = n.front;
            } else if (a < 0 && b < 0) {
                node = n.back;
            } else {
                fx fraction = segment_fraction(a, b);
                fx mid_y = y0 + FX_MUL(y1 - y0, fraction);
                fx at = lo + FX_MUL(hi - lo, fraction);
                int first = a >= 0 ? n.front : n.back;
                int second = a >= 0 ? n.back : n.front;

                if (sp < 40) {
                    vseg_frame *f = &stack[sp++];
                    f->node = second;
                    f->y0 = mid_y; f->y1 = y1;
                    f->lo = at; f->hi = hi;
                    y1 = mid_y;
                    hi = at;
                    node = first;
                } else {
                    return segment_vertical_walk(nodes, planes, count, packed, first, x, z, y0, mid_y, lo, at, hit) ||
                           segment_vertical_walk(nodes, planes, count, packed, second, x, z, mid_y, y1, at, hi, hit);
                }
            }
        }
        if (collision_solid_leaf(node, packed)) {
            *hit = lo;
            return 1;
        }
        if (sp == 0) return 0;
        {
            const vseg_frame *f = &stack[--sp];
            node = f->node;
            y0 = f->y0; y1 = f->y1;
            lo = f->lo; hi = f->hi;
        }
    }
}

int world_ray(const fx from[3], const fx to[3], int32_t *t16)
{
    const uint32_t *data = collision_data();
    const void *nodes = data + 2;
    const fx *planes = collision_planes();
    int packed = collision_packed();
    unsigned count = data[0] & 0x7FFFFFFFu;

    if (from[0] == to[0] && from[2] == to[2])
        return segment_vertical_walk(nodes, planes, count, packed, 0, from[0], from[2], from[1], to[1], 0, FX_ONE, t16);
    return segment_walk(nodes, planes, count, packed, 0, from, to, 0, FX_ONE, t16);
}

static const uint8_t *collision_impact_materials;

static void collision_load_impact_materials(void)
{
    unsigned count = collision_data()[1];
    const uint8_t *materials = (const uint8_t *)(collision_planes() + 4 * count);
    unsigned bytes = ((count + 1) / 2 + 3) & ~3u;

    /* Older arena blobs end at the plane table. */
    collision_impact_materials =
        materials + bytes == (const uint8_t *)arena.grid_index ? materials : 0;
}

/* Iterative near-first BSP clipping carrying the separating plane back along
 * the winning branch (eliminates per-plane recursion overhead on Shotgun bursts). */
typedef struct {
    int node;
    int split_plane;
    fx from[3], to[3], lo, hi;
} impact_frame;

static int segment_impact(const void *nodes, const fx *planes, unsigned count, int packed,
                          int node, const fx from_in[3], const fx to_in[3], fx lo, fx hi, fx *hit)
{
    impact_frame stack[40];
    int sp = 0;
    int split_plane = -1;
    fx from[3] = {from_in[0], from_in[1], from_in[2]};
    fx to[3] = {to_in[0], to_in[1], to_in[2]};

    for (;;) {
        while (collision_branch(node, count, packed)) {
            halo_node n = collision_node_at(nodes, node, packed);
            const fx *p = planes + n.plane * 4;
            fx a = plane_distance(p, from), b = plane_distance(p, to);

            if (a >= 0 && b >= 0) {
                node = n.front;
            } else if (a < 0 && b < 0) {
                node = n.back;
            } else {
                fx fraction = segment_fraction(a, b);
                fx at = lo + FX_MUL(hi - lo, fraction);
                fx middle[3];
                int first = a >= 0 ? n.front : n.back;
                int second = a >= 0 ? n.back : n.front;

                middle[0] = from[0] + FX_MUL(to[0] - from[0], fraction);
                middle[1] = from[1] + FX_MUL(to[1] - from[1], fraction);
                middle[2] = from[2] + FX_MUL(to[2] - from[2], fraction);
                if (sp < 40) {
                    impact_frame *f = &stack[sp++];
                    f->node = second;
                    f->split_plane = (int)n.plane;
                    f->from[0] = middle[0]; f->from[1] = middle[1]; f->from[2] = middle[2];
                    f->to[0] = to[0]; f->to[1] = to[1]; f->to[2] = to[2];
                    f->lo = at; f->hi = hi;
                    to[0] = middle[0]; to[1] = middle[1]; to[2] = middle[2];
                    hi = at;
                    node = first;
                } else {
                    int found = segment_impact(nodes, planes, count, packed, first, from, middle, lo, at, hit);
                    if (found) return found == 1 && split_plane >= 0 ? split_plane + 2 : found;
                    found = segment_impact(nodes, planes, count, packed, second, middle, to, at, hi, hit);
                    return found == 1 ? (int)n.plane + 2 : found;
                }
            }
        }
        if (collision_solid_leaf(node, packed)) {
            *hit = lo;
            return split_plane >= 0 ? split_plane + 2 : 1;
        }
        if (sp == 0) return 0;
        {
            const impact_frame *f = &stack[--sp];
            node = f->node;
            split_plane = f->split_plane;
            from[0] = f->from[0]; from[1] = f->from[1]; from[2] = f->from[2];
            to[0] = f->to[0]; to[1] = f->to[1]; to[2] = f->to[2];
            lo = f->lo; hi = f->hi;
        }
    }
}

/* Returns -1 for a clear ray, zero for a hit without an exact material. */
int world_weapon_ray(const fx from[3], const fx to[3], int32_t *t16)
{
    const uint32_t *data = collision_data();
    const void *nodes = data + 2;
    const fx *planes = collision_planes();
    int packed = collision_packed();
    unsigned count = data[0] & 0x7FFFFFFFu;
    int result;
    unsigned plane;

    if (!collision_impact_materials)
        return world_ray(from, to, t16) ? HALO_MAT_UNKNOWN : -1;
    result = segment_impact(nodes, planes, count, packed, 0, from, to, 0, FX_ONE, t16);
    if (result < 2) return result - 1;
    plane = (unsigned)result - 2;
    return (collision_impact_materials[plane >> 1] >> (4 * (plane & 1))) & 15;
}

fx world_ground(fx x, fx z, fx feet)
{
    const uint32_t *data = collision_data();
    const void *nodes = data + 2;
    const fx *planes = collision_planes();
    int packed = collision_packed();
    unsigned count = data[0] & 0x7FFFFFFFu;
    fx top_y = feet + STEP_HEIGHT;
    fx floor_limit = arena.death_floor - FX_ONE;
    fx a[3] = {x, top_y, z};
    fx mid_y, hit;

    if (top_y <= floor_limit) return floor_limit;
    if (point_solid(a)) {
        a[1] = feet + (FX_ONE >> 7);
        if (point_solid(a)) {
            return feet;
        }
        top_y = a[1];
    }
    /* Fast short probe (2 m below feet) hits immediately for grounded actors/vehicles,
     * avoiding splitting deep map BSP planes far below the current floor. */
    mid_y = feet - 2 * FX_ONE;
    if (mid_y > floor_limit) {
        if (segment_vertical_walk(nodes, planes, count, packed, 0, x, z, top_y, mid_y, 0, FX_ONE, &hit)) {
            return top_y + FX_MUL(mid_y - top_y, hit) + (FX_ONE >> 7);
        }
        if (segment_vertical_walk(nodes, planes, count, packed, 0, x, z, mid_y, floor_limit, 0, FX_ONE, &hit)) {
            return mid_y + FX_MUL(floor_limit - mid_y, hit) + (FX_ONE >> 7);
        }
        return floor_limit;
    }
    if (segment_vertical_walk(nodes, planes, count, packed, 0, x, z, top_y, floor_limit, 0, FX_ONE, &hit)) {
        return top_y + FX_MUL(floor_limit - top_y, hit) + (FX_ONE >> 7);
    }
    return floor_limit;
}

int world_blocked(fx x, fx y, fx z, fx radius, fx height)
{
    static const int8_t offsets[5][2] = {{0,0}, {1,0}, {-1,0}, {0,1}, {0,-1}};
    const uint32_t *data = collision_data();
    const void *nodes = data + 2;
    const fx *planes = collision_planes();
    int packed = collision_packed();
    unsigned count = data[0] & 0x7FFFFFFFu;
    fx y0 = y + STEP_HEIGHT, y1 = y + height;
    int node = 0;
    unsigned i;

    /* Each probe offsets x or z by at most the radius. The imported plane
     * normals are unit length, so use that radius to skip shared ancestors. */
    while (collision_branch(node, count, packed)) {
        halo_node n = collision_node_at(nodes, node, packed);
        const fx *p = planes + n.plane * 4;
        fx nx = p[0], ny = p[1], nz = p[2];
        fx xz = -p[3];
        fx a, b;
        fx bound = (nx | nz) == 0 ? 0 : radius;

        if ((uint32_t)nx + FX_ONE > 2u * FX_ONE ||
            (uint32_t)nz + FX_ONE > 2u * FX_ONE) break;
        if (nx) xz += nx == FX_ONE ? x : (nx == -FX_ONE ? -x : FX_MUL(nx, x));
        if (nz) xz += nz == FX_ONE ? z : (nz == -FX_ONE ? -z : FX_MUL(nz, z));
        if (ny == 0) {
            a = b = xz;
        } else if (ny == FX_ONE) {
            a = xz + y0; b = xz + y1;
        } else if (ny == -FX_ONE) {
            a = xz - y0; b = xz - y1;
        } else {
            a = xz + FX_MUL(ny, y0); b = xz + FX_MUL(ny, y1);
        }

        if (a >= bound && b >= bound) node = n.front;
        else if (a < -bound && b < -bound) node = n.back;
        else break;
    }
    if (!collision_branch(node, count, packed)) return collision_solid_leaf(node, packed);

    for (i = 0; i < 5; ++i) {
        fx hit;

        if (segment_vertical_walk(nodes, planes, count, packed, node,
                                  x + radius * offsets[i][0], z + radius * offsets[i][1],
                                  y0, y1, 0, FX_ONE, &hit)) {
            return 1;
        }
    }
    return 0;
}
