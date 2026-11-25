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

static const fx *collision_planes(void)
{
    const uint32_t *data = collision_data();
    unsigned count = data[0] & 0x7FFFFFFFu;
    unsigned bytes = collision_packed() ? (count * sizeof(halo_packed_node) + 3u) & ~3u :
                     count * sizeof(halo_node);

    return (const fx *)((const uint8_t *)(data + 2) + bytes);
}

static inline unsigned collision_count(void)
{
    return collision_data()[0] & 0x7FFFFFFFu;
}

static inline int collision_branch(int index, unsigned count, int packed)
{
    return packed ? (unsigned)index < count : index >= 0;
}

static inline int collision_solid_leaf(int index, int packed)
{
    return index == (packed ? 0xFFFF : -1);
}

static __attribute__((always_inline)) inline halo_node collision_node(int index, int packed)
{
    const void *data = collision_data() + 2;

    if (packed) {
        const halo_packed_node *n = &((const halo_packed_node *)data)[index];

        return (halo_node){n->plane, n->back, n->front};
    }
    return ((const halo_node *)data)[index];
}

static __attribute__((always_inline)) inline fx plane_distance(const fx *p, const fx xyz[3])
{
    return FX_MUL(p[0], xyz[0]) + FX_MUL(p[1], xyz[1]) + FX_MUL(p[2], xyz[2]) - p[3];
}

static int point_solid(const fx xyz[3])
{
    const fx *planes = collision_planes();
    int packed = collision_packed();
    unsigned count = collision_count();
    int node = 0;

    while (collision_branch(node, count, packed)) {
        halo_node n = collision_node(node, packed);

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

/* Visit the segment's near interval before the far interval. Negative child
 * values other than -1 are open leaves in the extracted collision BSP. */
static int segment(int node, const fx from[3], const fx to[3], fx lo, fx hi, fx *hit)
{
    const fx *planes = collision_planes();
    int packed = collision_packed();
    unsigned count = collision_count();

    while (collision_branch(node, count, packed)) {
        halo_node n = collision_node(node, packed);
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
            int i;

            for (i = 0; i < 3; ++i) {
                middle[i] = from[i] + FX_MUL(to[i] - from[i], fraction);
            }
            return segment(first, from, middle, lo, at, hit) ||
                   segment(second, middle, to, at, hi, hit);
        }
    }
    if (!collision_solid_leaf(node, packed)) {
        return 0;
    }
    *hit = lo;
    return 1;
}

/* Floor and clearance probes share x and z at both endpoints. Reuse those
 * products and the same interval math and child order as the general ray. */
static int segment_vertical(int node, const fx from[3], const fx to[3], fx lo, fx hi, fx *hit)
{
    const fx *planes = collision_planes();
    int packed = collision_packed();
    unsigned count = collision_count();

    while (collision_branch(node, count, packed)) {
        halo_node n = collision_node(node, packed);
        const fx *p = planes + n.plane * 4;
        fx ny = p[1];
        fx xz = FX_MUL(p[0], from[0]) + FX_MUL(p[2], from[2]) - p[3];
        fx a, b;

        if (ny == 0) {
            node = xz >= 0 ? n.front : n.back;
            continue;
        }
        a = xz + FX_MUL(ny, from[1]);
        b = xz + FX_MUL(ny, to[1]);
        if (a >= 0 && b >= 0) {
            node = n.front;
        } else if (a < 0 && b < 0) {
            node = n.back;
        } else {
            fx fraction = segment_fraction(a, b);
            fx middle[3] = {from[0], from[1] + FX_MUL(to[1] - from[1], fraction), from[2]};
            fx at = lo + FX_MUL(hi - lo, fraction);
            int first = a >= 0 ? n.front : n.back;
            int second = a >= 0 ? n.back : n.front;

            return segment_vertical(first, from, middle, lo, at, hit) ||
                   segment_vertical(second, middle, to, at, hi, hit);
        }
    }
    if (!collision_solid_leaf(node, packed)) {
        return 0;
    }
    *hit = lo;
    return 1;
}

int world_ray(const fx from[3], const fx to[3], int32_t *t16)
{
    if (from[0] == to[0] && from[2] == to[2])
        return segment_vertical(0, from, to, 0, FX_ONE, t16);
    return segment(0, from, to, 0, FX_ONE, t16);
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

/* The same near-first clipping as segment, with the separating plane carried
 * back only along the winning branch. A hit at this interval's start has
 * no local plane; the caller's far crossing supplies it. */
static int segment_impact(int node, const fx from[3], const fx to[3], fx lo, fx hi, fx *hit)
{
    const fx *planes = collision_planes();
    int packed = collision_packed();
    unsigned count = collision_count();

    while (collision_branch(node, count, packed)) {
        halo_node n = collision_node(node, packed);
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
            int found, i;

            for (i = 0; i < 3; ++i) {
                middle[i] = from[i] + FX_MUL(to[i] - from[i], fraction);
            }
            found = segment_impact(first, from, middle, lo, at, hit);
            if (found) return found;
            found = segment_impact(second, middle, to, at, hi, hit);
            return found == 1 ? n.plane + 2 : found;
        }
    }
    if (!collision_solid_leaf(node, packed)) return 0;
    *hit = lo;
    return 1;
}

/* Returns -1 for a clear ray, zero for a hit without an exact material. */
int world_weapon_ray(const fx from[3], const fx to[3], int32_t *t16)
{
    int result;
    unsigned plane;

    if (!collision_impact_materials)
        return world_ray(from, to, t16) ? HALO_MAT_UNKNOWN : -1;
    result = segment_impact(0, from, to, 0, FX_ONE, t16);
    if (result < 2) return result - 1;
    plane = (unsigned)result - 2;
    return (collision_impact_materials[plane >> 1] >> (4 * (plane & 1))) & 15;
}

fx world_ground(fx x, fx z, fx feet)
{
    fx a[3] = {x, feet + STEP_HEIGHT, z};
    fx b[3] = {x, arena.death_floor - FX_ONE, z};
    fx hit;

    if (a[1] <= b[1]) return b[1];
    if (point_solid(a)) {
        a[1] = feet + (FX_ONE >> 7);
        if (point_solid(a)) {
            return feet;
        }
    }
    if (world_ray(a, b, &hit)) {
        /* Put feet slightly above the quantized plane. */
        return a[1] + FX_MUL(b[1] - a[1], hit) + (FX_ONE >> 7);
    }
    return b[1];
}

int world_blocked(fx x, fx y, fx z, fx radius, fx height)
{
    static const int8_t offsets[5][2] = {{0,0}, {1,0}, {-1,0}, {0,1}, {0,-1}};
    const fx *planes = collision_planes();
    int packed = collision_packed();
    unsigned count = collision_count();
    fx y0 = y + STEP_HEIGHT, y1 = y + height;
    int node = 0;
    unsigned i;

    /* Each probe offsets x or z by at most the radius. The imported plane
     * normals are unit length, so use that radius to skip shared ancestors. */
    while (collision_branch(node, count, packed)) {
        halo_node n = collision_node(node, packed);
        const fx *p = planes + n.plane * 4;
        fx xz = FX_MUL(p[0], x) + FX_MUL(p[2], z) - p[3];
        fx a = xz + FX_MUL(p[1], y0), b = xz + FX_MUL(p[1], y1);
        fx bound = (p[0] | p[2]) == 0 ? 0 : radius;

        if ((uint32_t)p[0] + FX_ONE > 2u * FX_ONE ||
            (uint32_t)p[2] + FX_ONE > 2u * FX_ONE) break;

        if (a >= bound && b >= bound) node = n.front;
        else if (a < -bound && b < -bound) node = n.back;
        else break;
    }
    if (!collision_branch(node, count, packed)) return collision_solid_leaf(node, packed);

    for (i = 0; i < 5; ++i) {
        fx a[3] = {x + radius * offsets[i][0], y0, z + radius * offsets[i][1]};
        fx b[3] = {a[0], y1, a[2]};
        fx hit;

        if (segment_vertical(node, a, b, 0, FX_ONE, &hit)) {
            return 1;
        }
    }
    return 0;
}

