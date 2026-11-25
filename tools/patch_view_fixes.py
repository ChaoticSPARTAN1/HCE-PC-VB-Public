#!/usr/bin/env python3
"""One-off edits from the first screenshot: gun framing, readable HUD text, and a
self-test that counts only the player's own shots."""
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
    # Models sit around y = 0, and render() puts y = 0 on the bottom edge, so lift them.
    ("""    model = gun_model(index)
    image = render(model, math.radians(-24), 150, 110, 3.3, 2.4, pitch=math.radians(14))
""", """    model = [(x, y + 1.15, z, hx, hy, hz, t) for (x, y, z, hx, hy, hz, t) in gun_model(index)]
    image = render(model, math.radians(-24), 150, 110, 3.3, 2.4, pitch=math.radians(14))
"""),
])

edit("game/hud.c", [
    # A dark plate behind text keeps it readable over any wall.
    ("""void hud_text(uint32_t *fb, int x, int y, const char *text, int shade)
{
    while (*text) {
""", """void hud_text(uint32_t *fb, int x, int y, const char *text, int shade)
{
    const char *end = text;

    while (*end) {
        end++;
    }
    hud_rect(fb, x - 1, y - 1, (int)(end - text) * 6 + 1, 9, 0);
    while (*text) {
"""),
])

edit("game/platform_host.c", [
    ("""    ammo0 = me->clip[me->slot];
    fired0 = (int)game.shots_fired;
    for (i = 0; i < 12; i++) {
        frames(4, PAD_R);
        frames(4, 0);
    }
    sprintf(text, "fired %d shots, magazine %d to %d", (int)game.shots_fired - fired0, ammo0,
            me->clip[me->slot]);
    i = (int)game.shots_fired > fired0 && me->clip[me->slot] < ammo0;
""", """    ammo0 = me->clip[me->slot] + me->reserve[me->slot];
    for (i = 0; i < 8; i++) {
        frames(4, PAD_R);
        frames(4, 0);
    }
    fired0 = ammo0 - (me->clip[me->slot] + me->reserve[me->slot]);
    sprintf(text, "player fired %d of 8 trigger pulls", fired0);
    i = fired0 >= 6 && fired0 <= 8;
"""),
])
print("patched")
