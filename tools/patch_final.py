#!/usr/bin/env python3
"""One-off edits: a larger gun, ammunition moved clear of it, and self-test steps
for vehicles, both other rules, melee through walls, and lockstep determinism."""
import os

root = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")


def edit(rel, pairs):
    path = os.path.join(root, *rel.split("/"))
    s = open(path).read()
    for old, new in pairs:
        assert old in s, old[:60]
        s = s.replace(old, new)
    open(path, "w").write(s)


edit("tools/gen_art.py", [
    ("""    model = [(x, y + 1.15, z, hx, hy, hz, t) for (x, y, z, hx, hy, hz, t) in gun_model(index)]
    image = render(model, math.radians(-24), 150, 110, 3.3, 2.4, pitch=math.radians(14))
""", """    model = [(x, y + 0.62, z, hx, hy, hz, t) for (x, y, z, hx, hy, hz, t) in gun_model(index)]
    image = render(model, math.radians(-24), 150, 110, 1.9, 1.4, pitch=math.radians(14))
"""),
    ("""            x0, y0 = 196, 118 + (46 if frame == 2 else -4 if frame == 1 else 0)
""", """            x0, y0 = 210, 116 + (50 if frame == 2 else -5 if frame == 1 else 0)
"""),
])

edit("game/hud.c", [
    ("""        hud_text(fb, 280 + parallax, 192, vehicles[v->kind].name, 3);
        hud_number(fb, 340 + parallax, 192, v->health, 2);
""", """        hud_text(fb, 12 + parallax, 196, vehicles[v->kind].name, 3);
        hud_number(fb, 72 + parallax, 196, v->health, 2);
"""),
    ("""        hud_text(fb, 280 + parallax, 182, w->name, 2);
""", """        hud_text(fb, 12 + parallax, 186, w->name, 2);
"""),
    ("""            hud_text(fb, 280 + parallax, 192, me->heat_lock ? "OVERHEAT" : "HEAT", 3);
            hud_number(fb, 340 + parallax, 192, me->heat / 16, 3);
""", """            hud_text(fb, 12 + parallax, 196, me->heat_lock ? "OVERHEAT" : "HEAT", 3);
            hud_number(fb, 72 + parallax, 196, me->heat / 16, 3);
"""),
    ("""            hud_number(fb, 280 + parallax, 192, me->clip[me->slot], 3);
            hud_text(fb, 304 + parallax, 192, "/", 1);
            hud_number(fb, 314 + parallax, 192, me->reserve[me->slot], 2);
""", """            hud_number(fb, 12 + parallax, 196, me->clip[me->slot], 3);
            hud_text(fb, 36 + parallax, 196, "/", 1);
            hud_number(fb, 46 + parallax, 196, me->reserve[me->slot], 2);
"""),
    ("""    hud_text(fb, 280 + parallax, 172, me->gren_type ? "MINE" : "FRAG", 2);
    hud_number(fb, 310 + parallax, 172, me->grenades[me->gren_type], 3);
""", """    hud_text(fb, 12 + parallax, 176, me->gren_type ? "MINE" : "FRAG", 2);
    hud_number(fb, 42 + parallax, 176, me->grenades[me->gren_type], 3);
"""),
])

edit("game/platform_host.c", [
    ("""    ammo_px = lit_pixels(280, 192, 340, 200);
""", """    ammo_px = lit_pixels(12, 196, 72, 204);
"""),
    ("""    fprintf(f, "\\n]}\\n");
    fclose(f);
    return failed;
""", """    failed |= extra_steps(f, &first);
    fprintf(f, "\\n]}\\n");
    fclose(f);
    return failed;
"""),
    ("""static int self_test(const char *path)
{
""", """/* A digest of everything the simulation decides, for comparing two runs. */
static uint32_t state_hash(void)
{
    uint32_t h = 2166136261u;
    int i;

    for (i = 0; i < MAX_ACTORS; i++) {
        const actor *a = &game.actors[i];
        uint32_t v[7] = { (uint32_t)a->x, (uint32_t)a->y, (uint32_t)a->z, (uint32_t)a->yaw16,
                          (uint32_t)a->shield, (uint32_t)a->health, (uint32_t)a->kills };
        int k;

        for (k = 0; k < 7; k++) {
            h = (h ^ v[k]) * 16777619u;
        }
    }
    return (h ^ game.rng ^ game.tick) * 16777619u;
}

static uint32_t scripted_run(void)
{
    match_setup s = test_setup(4, RULE_SLAYER);
    actor_cmd cmds[MAX_ACTORS];
    int t;

    world_load(s.arena);
    sim_start(&s);
    memset(cmds, 0, sizeof(cmds));
    for (t = 0; t < 1500; t++) {
        cmds[0].forward = (int8_t)((t >> 5) & 1);
        cmds[0].turn = (int8_t)(((t >> 6) & 1) ? 5 : -5);
        cmds[0].buttons = (uint16_t)((t & 8) ? CMD_FIRE : 0);
        sim_tick(cmds);
    }
    return state_hash();
}

static int extra_steps(FILE *f, int *first)
{
    actor_cmd cmds[MAX_ACTORS];
    char text[160];
    int failed = 0, ok, t, i;

    /* Lockstep rests on this: the same seed and inputs must give identical matches. */
    {
        uint32_t a = scripted_run(), b = scripted_run();

        sprintf(text, "two 60 s runs ended in state %08x and %08x", a, b);
        ok = a == b;
        step(f, first, "lockstep", ok, text);
        failed |= !ok;
    }

    /* Vehicle: board, drive, and step out. Arena 1 has skimmers. */
    {
        match_setup s = test_setup(1, RULE_SLAYER);
        actor *me;
        vehicle *v;
        fx x0, z0, moved;
        int boarded, left;

        s.bots = 0;
        s.team_of[1] = s.team_of[2] = s.team_of[3] = 2;
        world_load(s.arena);
        sim_start(&s);
        me = &game.actors[0];
        v = &game.vehicles[0];
        me->x = v->x + (1 << 16);
        me->y = v->y;
        me->z = v->z;
        memset(cmds, 0, sizeof(cmds));
        cmds[0].buttons = CMD_RELOAD;
        sim_tick(cmds);
        boarded = me->vehicle == 0;
        x0 = v->x;
        z0 = v->z;
        cmds[0].buttons = 0;
        cmds[0].forward = 1;
        for (t = 0; t < 50; t++) {
            sim_tick(cmds);
        }
        moved = fx_dist2d(v->x - x0, v->z - z0);
        cmds[0].forward = 0;
        sim_tick(cmds);
        cmds[0].buttons = CMD_RELOAD;
        sim_tick(cmds);
        left = me->vehicle < 0;
        sprintf(text, "boarded %d, drove %.1f m in 2 s, stepped out %d", boarded, moved / 65536.0, left);
        ok = boarded && moved > (5 << 16) && left;
        step(f, first, "vehicle", ok, text);
        failed |= !ok;
    }

    /* Melee must never land through a wall. */
    {
        match_setup s = test_setup(9, RULE_SLAYER);
        actor *me, *other;
        int through, open;

        s.team_of[1] = 1;
        s.team_of[2] = s.team_of[3] = 2;
        s.humans = 2;
        world_load(s.arena);
        sim_start(&s);
        me = &game.actors[0];
        other = &game.actors[1];
        memset(cmds, 0, sizeof(cmds));
        /* Either side of the wall at x = 16..17, away from its doorways. */
        me->x = (15 << 16) + (1 << 15);
        me->z = 15 << 16;
        me->y = 0;
        me->yaw16 = 256 << 4;
        other->x = (17 << 16) + (1 << 15);
        other->z = 15 << 16;
        other->y = 0;
        me->spawn_guard = other->spawn_guard = 0;
        cmds[0].buttons = CMD_MELEE;
        sim_tick(cmds);
        through = other->shield == SHIELD_MAX * 16;
        /* The same distance with nothing between them. */
        cmds[0].buttons = 0;
        for (t = 0; t < MELEE_TIME + 2; t++) {
            sim_tick(cmds);
        }
        me->x = 6 << 16;
        me->z = 3 << 16;
        other->x = (7 << 16) + (1 << 15);
        other->z = 3 << 16;
        cmds[0].buttons = CMD_MELEE;
        sim_tick(cmds);
        open = other->shield < SHIELD_MAX * 16;
        sprintf(text, "blocked by wall %d, lands in the open %d", through, open);
        ok = through && open;
        step(f, first, "melee", ok, text);
        failed |= !ok;
    }

    /* Zone: standing in it alone scores. */
    {
        match_setup s = test_setup(0, RULE_ZONE);
        actor *me;

        s.bots = 0;
        s.team_of[1] = s.team_of[2] = s.team_of[3] = 2;
        world_load(s.arena);
        sim_start(&s);
        me = &game.actors[0];
        me->x = arena.zones[0].x;
        me->y = arena.zones[0].y;
        me->z = arena.zones[0].z;
        memset(cmds, 0, sizeof(cmds));
        for (t = 0; t < 110; t++) {
            sim_tick(cmds);
        }
        sprintf(text, "held the zone 4.4 s, team score %d", game.team_score[0]);
        ok = game.team_score[0] >= 3 && game.team_score[0] <= 5;
        step(f, first, "zone", ok, text);
        failed |= !ok;
    }

    /* Beacon: take theirs, carry it home, score. */
    {
        match_setup s = test_setup(0, RULE_BEACON);
        actor *me;
        int took;

        s.bots = 0;
        s.team_of[1] = s.team_of[2] = s.team_of[3] = 2;
        world_load(s.arena);
        sim_start(&s);
        me = &game.actors[0];
        memset(cmds, 0, sizeof(cmds));
        me->x = game.beacons[1].x;
        me->y = game.beacons[1].y;
        me->z = game.beacons[1].z;
        sim_tick(cmds);
        took = me->carrying == 1;
        me->x = game.beacons[0].home_x;
        me->y = game.beacons[0].home_y;
        me->z = game.beacons[0].home_z;
        sim_tick(cmds);
        sprintf(text, "took beacon %d, team score %d, carrying %d", took, game.team_score[0],
                me->carrying);
        ok = took && game.team_score[0] == 1 && me->carrying < 0;
        step(f, first, "beacon", ok, text);
        failed |= !ok;
    }

    /* Every weapon fires and uses what it should. */
    {
        match_setup s = test_setup(0, RULE_SLAYER);
        actor *me;
        int good = 0;

        s.bots = 0;
        s.team_of[1] = s.team_of[2] = s.team_of[3] = 2;
        s.sidearm_auto = 1;
        world_load(s.arena);
        sim_start(&s);
        me = &game.actors[0];
        memset(cmds, 0, sizeof(cmds));
        for (i = 0; i < WEAPON_COUNT; i++) {
            int before, after;

            me->weapon[0] = (int8_t)i;
            me->slot = 0;
            me->clip[0] = weapons[i].magazine;
            me->reserve[0] = weapons[i].reserve;
            me->cool = me->reload = me->charge = 0;
            me->heat = 0;
            me->heat_lock = 0;
            before = me->clip[0];
            cmds[0].buttons = CMD_FIRE;
            for (t = 0; t < 40; t++) {
                sim_tick(cmds);
            }
            cmds[0].buttons = 0;
            sim_tick(cmds);
            after = me->clip[0];
            if (after < before || me->reload) {
                good++;
            }
        }
        sprintf(text, "%d of %d weapons fired", good, WEAPON_COUNT);
        ok = good == WEAPON_COUNT;
        step(f, first, "weapons", ok, text);
        failed |= !ok;
    }
    return failed;
}

static int self_test(const char *path)
{
"""),
])
print("patched")
