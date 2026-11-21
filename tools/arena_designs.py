#!/usr/bin/env python3
"""The arena layouts. All nineteen are original designs for this game.

Item kinds: 0 sidearm, 1 carbine, 2 longshot, 3 breacher, 4 hammer, 5 lobber,
6 arc rifle, 7 scorcher, 8 railpin, 9 swarm, 10 frag, 11 cling mine, 12 repair
kit, 13 overcharge. Vehicle kinds: 0 rover, 1 skimmer, 2 crawler, 3 kite, 4 sentry.
Face counts stay low on purpose: the V810 has a budget of about a hundred visible
polygons, so shape comes from layout rather than surface detail.
"""
from arena_lib import Arena

EAST, WEST, NORTH, SOUTH = 256, 768, 0, 512


def bases(a, west_x, east_x, zs):
    """Spawns facing each other from two ends of the arena."""
    for z in zs:
        a.spawn(west_x, z, 0, EAST)
        a.spawn(east_x, z, 1, WEST)


def goals(a, west_x, east_x, z, zones):
    a.beacon(0, west_x, z)
    a.beacon(1, east_x, z)
    for x, zz in zones:
        a.zone(x, zz)


def pillars(a, points, size=1.0, height=4.0, tone=2):
    for x, z in points:
        a.box(x - size, 0, z - size, x + size, height, z + size, tone)


def foundry():
    a = Arena("foundry", "FOUNDRY", (48, 40))
    a.floor(tone=0)
    a.walls(7.0)
    a.box(20, 0, 16, 28, 4.5, 24, tone=2)          # furnace block
    a.box(14, 2.4, 10, 34, 2.8, 12, tone=1)        # raised ring walkway
    a.box(14, 2.4, 28, 34, 2.8, 30, tone=1)
    a.box(14, 2.4, 12, 16, 2.8, 28, tone=1)
    a.box(32, 2.4, 12, 34, 2.8, 28, tone=1)
    a.ramp(6, 10, 14, 12, 0, 2.8, "+x", tone=1)
    a.ramp(34, 28, 42, 30, 0, 2.8, "-x", tone=1)
    for x in (6, 40):
        a.box(x - 1.5, 0, 17, x + 1.5, 1.2, 19, tone=2)
        a.box(x - 1.5, 0, 22, x + 1.5, 1.2, 24, tone=2)
    pillars(a, ((12, 6), (36, 6), (12, 34), (36, 34)), 1.0, 3.0)
    bases(a, 3, 45, (20, 12, 28))
    a.item(1, 24, 6)
    a.item(3, 24, 34)
    a.item(4, 24, 11, 2.8)
    a.item(10, 8, 20)
    a.item(10, 40, 20)
    a.item(2, 15, 20, 2.8)
    a.item(12, 33, 20, 2.8)
    goals(a, 4, 44, 20, ((24, 11),))
    return a


def causeway():
    a = Arena("causeway", "CAUSEWAY", (72, 24))
    a.floor(tone=0)
    a.walls(6.0)
    a.box(24, 0, 0, 30, 1.0, 9, tone=2)            # two flanking blocks form a raised lane
    a.box(42, 0, 15, 48, 1.0, 24, tone=2)
    a.box(16, 0, 10, 56, 1.4, 14, tone=1)          # the causeway itself
    a.ramp(10, 10, 16, 14, 0, 1.4, "+x", tone=1)
    a.ramp(56, 10, 62, 14, 0, 1.4, "-x", tone=1)
    pillars(a, ((20, 4), (52, 20), (36, 4), (36, 20)), 1.0, 3.2)
    bases(a, 4, 68, (12, 6, 18))
    a.item(2, 36, 12, 1.4)
    a.item(1, 20, 19)
    a.item(1, 52, 5)
    a.item(10, 10, 4)
    a.item(10, 62, 20)
    a.item(13, 36, 21)
    a.vehicle(1, 8, 20, EAST, 0)
    a.vehicle(1, 64, 4, WEST, 1)
    goals(a, 3, 69, 12, ((36, 12),))
    return a


def spires():
    a = Arena("spires", "TWIN SPIRES", (56, 36))
    a.floor(tone=0)
    a.walls(9.0)
    for x, ramp_dir, rx in ((12, "+x", 2), (44, "-x", 46)):
        a.box(x - 4, 0, 14, x + 4, 4.0, 22, tone=2)
        a.ramp(rx, 22, rx + 8, 25, 0, 4.0, ramp_dir, tone=1)
    a.box(16, 3.6, 16.5, 40, 4.0, 19.5, tone=1)    # bridge between the spires
    pillars(a, ((28, 8), (28, 28)), 1.5, 3.0)
    a.box(22, 0, 3, 34, 1.2, 5, tone=2)
    a.box(22, 0, 31, 34, 1.2, 33, tone=2)
    bases(a, 3, 53, (8, 28, 18))
    a.item(2, 12, 18, 4.0)
    a.item(8, 44, 18, 4.0)
    a.item(4, 28, 18, 4.0)
    a.item(3, 28, 12)
    a.item(10, 28, 24)
    a.item(12, 7, 30)
    a.item(12, 49, 6)
    goals(a, 4, 52, 8, ((28, 18), (28, 12)))
    return a


def sump():
    a = Arena("sump", "SUMP", (44, 44))
    a.floor(tone=0)
    a.walls(7.0)
    # A raised rim around a sunken centre, reached by four ramps.
    a.box(0, 0, 0, 44, 2.5, 12, tone=1)
    a.box(0, 0, 32, 44, 2.5, 44, tone=1)
    a.box(0, 0, 12, 12, 2.5, 32, tone=1)
    a.box(32, 0, 12, 44, 2.5, 32, tone=1)
    a.ramp(12, 20, 19, 24, 0, 2.5, "-x", tone=1)
    a.ramp(25, 20, 32, 24, 0, 2.5, "+x", tone=1)
    a.ramp(20, 12, 24, 19, 0, 2.5, "-z", tone=1)
    a.ramp(20, 25, 24, 32, 0, 2.5, "+z", tone=1)
    pillars(a, ((16, 16), (28, 16), (16, 28), (28, 28)), 1.0, 2.5)
    for x, z in ((6, 6), (38, 6), (6, 38), (38, 38)):
        a.box(x - 1.5, 2.5, z - 1.5, x + 1.5, 4.2, z + 1.5, tone=2)
    a.spawn(4, 22, 0, EAST)
    a.spawn(22, 4, 0, SOUTH * 0 + NORTH)
    a.spawn(4, 12, 0, EAST)
    a.spawn(40, 22, 1, WEST)
    a.spawn(22, 40, 1, SOUTH)
    a.spawn(40, 32, 1, WEST)
    a.item(4, 22, 22)
    a.item(3, 8, 36)
    a.item(1, 36, 8)
    a.item(10, 14, 14)
    a.item(11, 30, 30)
    a.item(13, 30, 14)
    goals(a, 3, 41, 22, ((22, 22),))
    return a


def cloister():
    a = Arena("cloister", "CLOISTER", (48, 48))
    a.floor(tone=0)
    a.walls(6.0)
    # Inner ring of wall with four gaps around an open court.
    for x0, z0, x1, z1 in ((12, 12, 21, 13), (27, 12, 36, 13), (12, 35, 21, 36), (27, 35, 36, 36),
                           (12, 13, 13, 21), (12, 27, 13, 35), (35, 13, 36, 21), (35, 27, 36, 35)):
        a.box(x0, 0, z0, x1, 4.0, z1, tone=2)
    a.box(21, 0, 21, 27, 1.0, 27, tone=1)          # low central dais
    a.ramp(15, 22, 21, 26, 0, 1.0, "+x", tone=1)
    a.ramp(27, 22, 33, 26, 0, 1.0, "-x", tone=1)
    pillars(a, ((6, 6), (42, 6), (6, 42), (42, 42)), 1.2, 4.5)
    bases(a, 4, 44, (24, 16, 32))
    a.item(4, 24, 24, 1.0)
    a.item(1, 24, 6)
    a.item(3, 24, 42)
    a.item(10, 8, 24)
    a.item(10, 40, 24)
    a.item(12, 18, 18)
    a.item(13, 30, 30)
    goals(a, 3, 45, 24, ((24, 24), (24, 6)))
    return a


def gantry():
    a = Arena("gantry", "GANTRY", (52, 32))
    a.floor(tone=0)
    a.walls(11.0)
    # Three levels of catwalk, each joined to the next by a ramp.
    a.box(8, 2.6, 4, 44, 3.0, 8, tone=1)
    a.box(8, 2.6, 24, 44, 3.0, 28, tone=1)
    a.box(16, 5.6, 14, 36, 6.0, 18, tone=1)
    a.ramp(0, 4, 8, 8, 0, 3.0, "+x", tone=1)
    a.ramp(44, 24, 52, 28, 0, 3.0, "-x", tone=1)
    a.ramp(36, 8, 40, 16, 3.0, 6.0, "+z", tone=1)
    a.box(36, 5.6, 14, 40, 6.0, 18, tone=1)
    a.ramp(12, 16, 16, 24, 3.0, 6.0, "-z", tone=1)
    a.box(12, 5.6, 14, 16, 6.0, 16, tone=1)
    pillars(a, ((12, 16), (40, 16)), 1.0, 2.6)
    a.box(24, 0, 12, 28, 1.4, 20, tone=2)
    bases(a, 3, 49, (16, 12, 20))
    a.item(2, 26, 16, 6.0)
    a.item(1, 26, 6, 3.0)
    a.item(3, 26, 26, 3.0)
    a.item(9, 26, 6)
    a.item(10, 8, 16)
    a.item(11, 44, 16)
    a.item(12, 26, 26)
    goals(a, 3, 49, 16, ((26, 16),))
    return a


def quarry():
    a = Arena("quarry", "QUARRY", (60, 44))
    a.floor(tone=0)
    a.walls(9.0)
    # Terraces stepping up to the north and south edges.
    a.box(0, 0, 0, 60, 2.0, 8, tone=1)
    a.box(0, 2.0, 0, 60, 4.0, 4, tone=1)
    a.box(0, 0, 36, 60, 2.0, 44, tone=1)
    a.box(0, 2.0, 40, 60, 4.0, 44, tone=1)
    a.ramp(10, 8, 14, 14, 0, 2.0, "-z", tone=1)
    a.ramp(46, 30, 50, 36, 0, 2.0, "+z", tone=1)
    a.ramp(26, 4, 30, 8, 2.0, 4.0, "-z", tone=1)
    a.ramp(30, 36, 34, 40, 2.0, 4.0, "+z", tone=1)
    for x, z, s, h in ((22, 16, 3, 3.0), (38, 28, 3, 3.0), (30, 22, 2, 1.6), (14, 26, 2, 1.8),
                       (46, 18, 2, 1.8)):
        a.box(x - s, 0, z - s, x + s, h, z + s, tone=2)
    bases(a, 3, 57, (22, 14, 30))
    a.item(2, 30, 2, 4.0)
    a.item(5, 30, 42, 4.0)
    a.item(1, 22, 22)
    a.item(3, 38, 22)
    a.item(10, 8, 22)
    a.item(10, 52, 22)
    a.item(13, 30, 22, 1.6)
    a.vehicle(0, 8, 30, EAST, 0)
    a.vehicle(0, 52, 14, WEST, 1)
    goals(a, 3, 57, 22, ((30, 22), (30, 6)))
    return a


def relay():
    a = Arena("relay", "RELAY FIELD", (84, 68))
    a.floor(tone=0)
    a.walls(7.0)
    for x, z, s, h in ((22, 18, 4, 2.5), (62, 50, 4, 2.5), (42, 34, 5, 3.2), (24, 50, 3, 2.0),
                       (60, 18, 3, 2.0), (42, 10, 3, 1.6), (42, 58, 3, 1.6)):
        a.box(x - s, 0, z - s, x + s, h, z + s, tone=2)
    a.ramp(30, 32, 37, 36, 0, 3.2, "+x", tone=1)
    a.ramp(47, 32, 54, 36, 0, 3.2, "-x", tone=1)
    bases(a, 5, 79, (34, 26, 42))
    a.item(4, 42, 34, 3.2)
    a.item(2, 24, 50, 2.0)
    a.item(8, 60, 18, 2.0)
    a.item(1, 14, 12)
    a.item(1, 70, 56)
    a.item(3, 30, 60)
    a.item(3, 54, 8)
    a.item(10, 14, 50)
    a.item(10, 70, 18)
    a.vehicle(0, 10, 44, EAST, 0)
    a.vehicle(0, 74, 24, WEST, 1)
    a.vehicle(2, 10, 22, EAST, 0)
    a.vehicle(2, 74, 46, WEST, 1)
    goals(a, 4, 80, 34, ((42, 34), (42, 10), (42, 58)))
    return a


def dynamo():
    a = Arena("dynamo", "DYNAMO", (44, 44))
    a.floor(tone=0)
    a.walls(7.0)
    a.box(18, 0, 18, 26, 5.0, 26, tone=2)          # the core
    a.box(12, 2.2, 12, 32, 2.6, 18, tone=1)        # walkway on all four sides of it
    a.box(12, 2.2, 26, 32, 2.6, 32, tone=1)
    a.box(12, 2.2, 18, 18, 2.6, 26, tone=1)
    a.box(26, 2.2, 18, 32, 2.6, 26, tone=1)
    a.ramp(4, 12, 12, 16, 0, 2.6, "+x", tone=1)
    a.ramp(32, 28, 40, 32, 0, 2.6, "-x", tone=1)
    pillars(a, ((22, 6), (22, 38), (6, 22), (38, 22)), 1.4, 2.6)
    a.spawn(4, 34, 0, EAST)
    a.spawn(4, 22, 0, EAST)
    a.spawn(10, 40, 0, EAST)
    a.spawn(40, 10, 1, WEST)
    a.spawn(40, 22, 1, WEST)
    a.spawn(34, 4, 1, WEST)
    a.item(9, 15, 22, 2.6)
    a.item(6, 29, 22, 2.6)
    a.item(1, 22, 12)
    a.item(3, 22, 34)
    a.item(10, 6, 6)
    a.item(10, 38, 38)
    a.item(13, 22, 15, 2.6)
    goals(a, 3, 41, 34, ((22, 15), (22, 29)))
    return a


def bulkhead():
    a = Arena("bulkhead", "BULKHEAD", (48, 36))
    a.floor(tone=0)
    a.walls(5.0)
    # A three-by-two block of rooms, every wall broken by a doorway.
    for x in (16, 32):
        a.box(x, 0, 0, x + 1, 4.0, 7, tone=2)
        a.box(x, 0, 11, x + 1, 4.0, 25, tone=2)
        a.box(x, 0, 29, x + 1, 4.0, 36, tone=2)
    for x0, x1 in ((0, 6), (10, 16), (17, 22), (26, 32), (33, 38), (42, 48)):
        a.box(x0, 0, 17.5, x1, 4.0, 18.5, tone=2)
    a.box(6, 0, 7, 10, 1.1, 11, tone=1)
    a.box(38, 0, 25, 42, 1.1, 29, tone=1)
    a.box(22, 0, 8, 26, 1.1, 12, tone=1)
    bases(a, 3, 45, (6, 30, 12))
    a.item(3, 24, 26)
    a.item(1, 24, 4)
    a.item(7, 8, 28)
    a.item(6, 40, 8)
    a.item(10, 12, 12)
    a.item(11, 36, 24)
    a.item(12, 24, 32)
    goals(a, 3, 45, 6, ((24, 18), (8, 28), (40, 8)))
    return a


def ziggurat():
    a = Arena("ziggurat", "ZIGGURAT", (56, 56))
    a.floor(tone=0)
    a.walls(7.0)
    for half, y0, y1 in ((16, 0, 1.6), (11, 1.6, 3.2), (6, 3.2, 4.8)):
        a.box(28 - half, y0, 28 - half, 28 + half, y1, 28 + half, tone=1)
    a.ramp(6, 26, 12, 30, 0, 1.6, "+x", tone=1)
    a.ramp(44, 26, 50, 30, 0, 1.6, "-x", tone=1)
    a.ramp(12, 26, 17, 30, 1.6, 3.2, "+x", tone=1)
    a.ramp(39, 26, 44, 30, 1.6, 3.2, "-x", tone=1)
    a.ramp(17, 26, 22, 30, 3.2, 4.8, "+x", tone=1)
    a.ramp(34, 26, 39, 30, 3.2, 4.8, "-x", tone=1)
    pillars(a, ((6, 6), (50, 6), (6, 50), (50, 50)), 1.5, 4.0)
    bases(a, 3, 53, (14, 42, 28))
    a.item(4, 28, 28, 4.8)
    a.item(2, 14, 14, 1.6)
    a.item(8, 42, 42, 1.6)
    a.item(1, 28, 5)
    a.item(3, 28, 51)
    a.item(10, 5, 28)
    a.item(10, 51, 28)
    a.vehicle(1, 8, 44, EAST, 0)
    a.vehicle(1, 48, 12, WEST, 1)
    goals(a, 3, 53, 12, ((28, 28),))
    return a


def spillway():
    a = Arena("spillway", "SPILLWAY", (64, 40))
    a.floor(tone=0)
    a.walls(6.0)
    # Banks on both sides of a sunken channel, crossed by two bridges.
    a.box(0, 0, 0, 26, 2.0, 40, tone=1)
    a.box(38, 0, 0, 64, 2.0, 40, tone=1)
    a.box(26, 1.6, 8, 38, 2.0, 12, tone=2)
    a.box(26, 1.6, 28, 38, 2.0, 32, tone=2)
    a.ramp(26, 18, 31, 22, 0, 2.0, "-x", tone=1)
    a.ramp(33, 18, 38, 22, 0, 2.0, "+x", tone=1)
    for x in (12, 52):
        a.box(x - 2, 2.0, 14, x + 2, 3.6, 16, tone=2)
        a.box(x - 2, 2.0, 24, x + 2, 3.6, 26, tone=2)
    bases(a, 4, 60, (20, 10, 30))
    a.item(4, 32, 20)
    a.item(2, 32, 10, 2.0)
    a.item(3, 32, 30, 2.0)
    a.item(1, 20, 20)
    a.item(1, 44, 20)
    a.item(10, 8, 34)
    a.item(10, 56, 6)
    a.vehicle(4, 18, 6, EAST, 0)
    a.vehicle(4, 46, 34, WEST, 1)
    goals(a, 3, 61, 20, ((32, 20), (32, 10)))
    return a


def lattice():
    a = Arena("lattice", "LATTICE", (48, 48))
    a.floor(tone=0)
    a.walls(6.0)
    pillars(a, [(x, z) for x in (12, 24, 36) for z in (12, 24, 36) if (x, z) != (24, 24)], 1.2, 4.0)
    for x0, z0, x1, z1 in ((16, 11.5, 20, 12.5), (28, 35.5, 32, 36.5), (11.5, 28, 12.5, 32),
                           (35.5, 16, 36.5, 20)):
        a.box(x0, 0, z0, x1, 1.2, z1, tone=1)
    a.box(21, 0, 21, 27, 1.2, 27, tone=1)
    bases(a, 3, 45, (24, 6, 42))
    a.item(8, 24, 24, 1.2)
    a.item(1, 6, 18)
    a.item(1, 42, 30)
    a.item(3, 18, 6)
    a.item(3, 30, 42)
    a.item(10, 18, 30)
    a.item(11, 30, 18)
    goals(a, 3, 45, 24, ((24, 24), (6, 42), (42, 6)))
    return a


def hangar():
    a = Arena("hangar", "HANGAR", (72, 44))
    a.floor(tone=0)
    a.walls(11.0)
    a.box(0, 3.4, 0, 72, 3.8, 6, tone=1)           # side balconies
    a.box(0, 3.4, 38, 72, 3.8, 44, tone=1)
    a.ramp(14, 6, 18, 14, 0, 3.8, "-z", tone=1)
    a.ramp(54, 30, 58, 38, 0, 3.8, "+z", tone=1)
    a.box(30, 0, 16, 42, 2.4, 28, tone=2)          # a parked crate stack
    a.box(33, 2.4, 19, 39, 4.0, 25, tone=2)
    a.box(8, 0, 18, 12, 1.6, 26, tone=2)
    a.box(60, 0, 18, 64, 1.6, 26, tone=2)
    bases(a, 3, 69, (22, 12, 32))
    a.item(2, 36, 3, 3.8)
    a.item(4, 36, 22, 4.0)
    a.item(1, 22, 40, 3.8)
    a.item(3, 50, 40, 3.8)
    a.item(10, 20, 22)
    a.item(10, 52, 22)
    a.item(13, 36, 41, 3.8)
    a.vehicle(3, 10, 32, EAST, 0)
    a.vehicle(3, 62, 12, WEST, 1)
    goals(a, 3, 69, 22, ((36, 34), (36, 10)))
    return a


def terrace():
    a = Arena("terrace", "TERRACE", (56, 36))
    a.floor(tone=0)
    a.walls(7.0)
    # The west half sits high, the east half low; three ramps connect them.
    a.box(0, 0, 0, 24, 3.0, 36, tone=1)
    a.ramp(24, 2, 32, 6, 0, 3.0, "-x", tone=1)
    a.ramp(24, 16, 32, 20, 0, 3.0, "-x", tone=1)
    a.ramp(24, 30, 32, 34, 0, 3.0, "-x", tone=1)
    pillars(a, ((42, 10), (42, 26)), 1.5, 3.0)
    a.box(36, 0, 16, 40, 1.2, 20, tone=2)
    a.box(8, 3.0, 8, 12, 4.4, 12, tone=2)
    a.box(8, 3.0, 24, 12, 4.4, 28, tone=2)
    bases(a, 3, 53, (18, 8, 28))
    a.item(2, 20, 18, 3.0)
    a.item(5, 48, 18)
    a.item(1, 16, 4, 3.0)
    a.item(3, 40, 32)
    a.item(10, 34, 26)
    a.item(10, 34, 10)
    a.item(12, 4, 32, 3.0)
    goals(a, 3, 53, 18, ((30, 18), (20, 18)))
    return a


def crosswind():
    a = Arena("crosswind", "CROSSWIND", (52, 52))
    a.floor(tone=0)
    a.walls(6.0)
    # Four solid corners leave a plus-shaped set of lanes.
    for x0, z0 in ((0, 0), (34, 0), (0, 34), (34, 34)):
        a.box(x0, 0, z0, x0 + 18, 4.5, z0 + 18, tone=2)
    a.box(23, 0, 23, 29, 1.2, 29, tone=1)
    a.box(18, 0, 7, 20, 1.2, 9, tone=1) if False else None
    a.box(24, 0, 8, 28, 1.3, 10, tone=1)
    a.box(24, 0, 42, 28, 1.3, 44, tone=1)
    a.box(8, 0, 24, 10, 1.3, 28, tone=1)
    a.box(42, 0, 24, 44, 1.3, 28, tone=1)
    a.spawn(3, 26, 0, EAST)
    a.spawn(26, 3, 0, NORTH)
    a.spawn(6, 22, 0, EAST)
    a.spawn(49, 26, 1, WEST)
    a.spawn(26, 49, 1, SOUTH)
    a.spawn(46, 30, 1, WEST)
    a.item(4, 26, 26, 1.2)
    a.item(1, 21, 26)
    a.item(3, 31, 26)
    a.item(10, 26, 15)
    a.item(10, 26, 37)
    a.item(13, 15, 26)
    goals(a, 3, 49, 26, ((26, 26),))
    return a


def bastion():
    a = Arena("bastion", "BASTION", (88, 52))
    a.floor(tone=0)
    a.walls(7.0)
    for x, ramp_dir, rx, door in ((10, "+x", 20, "e"), (70, "-x", 62, "w")):
        a.box(x - 2, 0, 16, x + 10, 3.0, 18, tone=2)
        a.box(x - 2, 0, 34, x + 10, 3.0, 36, tone=2)
        a.box(x - 2 if door == "e" else x + 8, 0, 18, x if door == "e" else x + 10, 3.0, 34, tone=2)
        a.box(x, 2.6, 18, x + 8, 3.0, 34, tone=1)   # fort roof
    a.ramp(20, 18, 26, 22, 0, 3.0, "-x", tone=1)
    a.ramp(62, 30, 68, 34, 0, 3.0, "+x", tone=1)
    pillars(a, ((44, 14), (44, 38)), 2.0, 2.4)
    a.box(40, 0, 24, 48, 1.4, 28, tone=2)
    bases(a, 4, 84, (26, 8, 44))
    a.item(2, 14, 26, 3.0)
    a.item(8, 74, 26, 3.0)
    a.item(4, 44, 26, 1.4)
    a.item(1, 30, 8)
    a.item(1, 58, 44)
    a.item(3, 30, 44)
    a.item(3, 58, 8)
    a.item(10, 14, 26)
    a.item(10, 74, 26)
    a.vehicle(0, 28, 40, EAST, 0)
    a.vehicle(0, 60, 12, WEST, 1)
    a.vehicle(3, 6, 44, EAST, 0)
    a.vehicle(3, 82, 8, WEST, 1)
    goals(a, 14, 74, 26, ((44, 26), (44, 8), (44, 44)))
    return a


def underpass():
    a = Arena("underpass", "UNDERPASS", (60, 36))
    a.floor(tone=0)
    a.walls(8.0)
    # A road runs over a tunnel: two ways across, one above and one below.
    a.box(20, 2.6, 0, 40, 3.0, 36, tone=1)          # the road deck
    a.box(20, 0, 0, 40, 2.6, 13, tone=2)
    a.box(20, 0, 23, 40, 2.6, 36, tone=2)
    a.ramp(10, 2, 20, 6, 0, 3.0, "+x", tone=1)
    a.ramp(40, 30, 50, 34, 0, 3.0, "-x", tone=1)
    pillars(a, ((10, 26), (50, 10)), 1.5, 2.4)
    bases(a, 3, 57, (18, 12, 24))
    a.item(4, 30, 18)
    a.item(2, 30, 4, 3.0)
    a.item(1, 30, 32, 3.0)
    a.item(3, 14, 18)
    a.item(3, 46, 18)
    a.item(10, 8, 32)
    a.item(10, 52, 4)
    goals(a, 3, 57, 18, ((30, 18), (30, 4)))
    return a


def summit():
    a = Arena("summit", "SUMMIT", (60, 60))
    a.floor(tone=0)
    a.walls(10.0)
    # A tall central block, climbed by ramps that wrap around its sides.
    a.box(20, 0, 20, 40, 6.0, 40, tone=2)
    a.ramp(20, 14, 34, 20, 0, 2.0, "+x", tone=1)
    a.box(34, 0, 14, 46, 2.0, 20, tone=1)
    a.ramp(40, 20, 46, 32, 2.0, 4.0, "+z", tone=1)
    a.box(40, 0, 32, 46, 4.0, 46, tone=1)
    a.ramp(26, 40, 40, 46, 4.0, 6.0, "-x", tone=1)
    a.box(14, 0, 40, 26, 6.0, 46, tone=1)
    pillars(a, ((8, 8), (52, 52), (8, 52), (52, 8)), 1.5, 4.0)
    a.box(6, 0, 28, 10, 1.3, 32, tone=2)
    a.box(50, 0, 28, 54, 1.3, 32, tone=2)
    bases(a, 3, 57, (30, 14, 46))
    a.item(4, 30, 30, 6.0)
    a.item(2, 20, 43, 6.0)
    a.item(8, 43, 40, 4.0)
    a.item(1, 40, 17, 2.0)
    a.item(3, 12, 30)
    a.item(10, 30, 8)
    a.item(10, 30, 52)
    a.vehicle(3, 8, 20, EAST, 0)
    a.vehicle(3, 52, 40, WEST, 1)
    goals(a, 3, 57, 30, ((30, 30), (43, 40)))
    return a


ARENAS = [foundry, causeway, spires, sump, cloister, gantry, quarry, relay, dynamo, bulkhead,
          ziggurat, spillway, lattice, hangar, terrace, crosswind, bastion, underpass, summit]
