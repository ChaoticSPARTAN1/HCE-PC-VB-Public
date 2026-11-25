#!/usr/bin/env python3
"""One-off edits: the quick wheel follows the owner's own radial design, the sheet
records what the decompile found, and the self-test proves the wheel's rules."""
import os

root = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")


def edit(rel, pairs):
    path = os.path.join(root, *rel.split("/"))
    s = open(path).read()
    for old, new in pairs:
        assert old in s, old[:60]
        s = s.replace(old, new)
    open(path, "w").write(s)


main = os.path.join(root, "game", "main.c")
s = open(main).read()
a = s.index("static uint32_t wheel_action(int choice)")
b = s.index("    if (!wheel_open) {\n        if (pad & PAD_LU) cmd->forward = 1;")
s = s[:a] + """/* Runs a wedge. Returns the command it needs, if any. */
static uint16_t wheel_run(int choice)
{
    switch (choice) {
    case 0: return CMD_ZOOM;
    case 1: return CMD_GTYPE;
    case 2: return CMD_LIGHT;
    case 3: crouch_on ^= 1; return 0;
    case 5: return CMD_RELOAD;
    case 6: return CMD_MELEE;
    case 7:
        if (game.setup.sandbox) {
            return CMD_NEXTGUN;
        }
        mode = MODE_PAUSE;
        return 0;
    default: return 0;   /* 4, the scoreboard, is a peek: releasing it does nothing */
    }
}

static void wheel_reset(void)
{
    wheel_open = 0;
    wheel_moved = 0;
    wheel_swallow = 0;
    wheel_choice = 8;
    scores_held = 0;
    select_held = 0;
}

/* Turns the controller into this tick's command, including the quick wheel. */
void input_command(uint32_t pad, actor_cmd *cmd)
{
    uint32_t pressed = pad & ~pad_last;
    uint32_t released = pad_last & ~pad;
    int sens = profile.sensitivity;
    uint16_t buttons = 0;

    pad_last = pad;
    cmd->forward = cmd->strafe = cmd->turn = cmd->look = 0;
    if (wheel_swallow) {
        /* B or Start already acted: nothing more until Select comes up. */
        if (!(pad & PAD_SELECT)) {
            wheel_reset();
        }
    } else if (pad & PAD_SELECT) {
        int dir = wheel_direction(pad);

        if (select_held < 255) {
            select_held++;
        }
        if (select_held >= WHEEL_OPEN_TICKS) {
            wheel_open = 1;
        }
        if (dir >= 0) {
            wheel_choice = (uint8_t)dir;   /* pointing opens it at once */
            wheel_moved = 1;
            wheel_open = 1;
        }
        scores_held = wheel_open && wheel_choice == 4;
        if (wheel_open && pressed & PAD_START) {
            mode = MODE_PAUSE;
            wheel_swallow = 1;
            pressed &= ~(uint32_t)PAD_START;
        } else if (wheel_open && pressed & PAD_B && wheel_choice < 8) {
            buttons |= wheel_run(wheel_choice);
            wheel_swallow = 1;
        }
    } else if (released & PAD_SELECT) {
        if (!wheel_moved && select_held < WHEEL_TAP_TICKS) {
            buttons |= CMD_SWAP;
        } else if (wheel_choice < 8) {
            buttons |= wheel_run(wheel_choice);
        }
        wheel_reset();
    }
""" + s[b:]
old = """    if ((pad & (PAD_A | PAD_B)) == (PAD_A | PAD_B)) {
        buttons |= CMD_MELEE;
    } else {
        if (pad & PAD_A) buttons |= CMD_JUMP;
        if (pad & PAD_B) buttons |= CMD_RELOAD;
    }
"""
new = """    if ((pad & (PAD_A | PAD_B)) == (PAD_A | PAD_B)) {
        buttons |= CMD_MELEE;
    } else {
        if (pad & PAD_A) buttons |= CMD_JUMP;
        if (pad & PAD_B && !(pad & PAD_SELECT)) buttons |= CMD_RELOAD;
    }
"""
assert old in s
s = s.replace(old, new)
old = """#define WHEEL_HOLD 7   /* ticks Select must be held before the wheel opens */

"""
assert old in s
s = s.replace(old, "")
old = "static uint8_t wheel_open, wheel_choice, select_held;\n"
assert old in s
s = s.replace(old, "static uint8_t wheel_open, wheel_choice, select_held, wheel_moved, wheel_swallow;\n")
open(main, "w").write(s)

edit("tools/gen_mechanics.py", [
    ("""GROUPS = [("movement", MOVEMENT),""", """# The owner's own radial design, read from the GBA project. Its 30 Hz tick counts
# become seconds here, so the wheel feels the same at Ironlight's 25 Hz.
WHEEL_SOURCE = ("radial_input 0x08019658 in halo-ce-gba-quick-battle.elf; constants read "
                "from Thumb compares and src/radial.c")
INTERFACE = [
    ("quick wheel opens after", "WHEEL_OPEN_TICKS", 0.133, "s"),
    ("quick wheel tap limit", "WHEEL_TAP_TICKS", 0.233, "s"),
]

GROUPS = [("interface", INTERFACE), ("movement", MOVEMENT),"""),
    ("""            rows.append({"name": name, "group": group, "value": value, "unit": unit, "source": SOURCE})
""", """            rows.append({"name": name, "group": group, "value": value, "unit": unit,
                         "source": WHEEL_SOURCE if group == "interface" else SOURCE})
"""),
    ("""           "Every value is an original design choice for Ironlight. None was read from the "
           "reference project or from any other game, so nothing here is estimated from a source.", ""]
""", """           "## Where these values come from", "",
           "**Interface values** come from the owner's GBA project, at the addresses below.", "",
           "**Everything else is Ironlight's own design**, not a value recovered from a program. "
           "Those numbers are chosen, not measured, and nothing here should be read as "
           "proof that they match any other game.", "",
           "## What the decompile found", "",
           "| Program | Function | Finding |", "| --- | --- | --- |",
           "| mGBA.exe | `sub_14028a420` | Registers an NVIDIA SHIELD controller. No game rule |",
           "| mGBA.exe | `sub_14000dcc0` | The About dialog. No game rule |",
           "| GBA ELF | `radial_input` 0x08019658 | Quick wheel timings and rules, used here |", "",
           "`mGBA.exe` is the emulator, so it holds no rules for any game. Its strings name it an "
           "open-source Game Boy Advance emulator, and a search for weapon, shield, ammo, grenade "
           "and respawn found only emulator and library text.", "",
           "The GBA game's combat and movement values were deliberately not used. Its source says "
           "they come from Halo's weapon tags and biped data, so copying them would carry that "
           "game's tuning into this one under new names.", "",
           "Decompiler limits: Ghidra would not start, and the built-in decompiler and disassembler "
           "returned nothing usable for this Thumb code, so `radial_input`'s constants were checked "
           "by decoding its compare instructions (`tools/scan_thumb_cmp.py`) against `src/radial.c`.", ""]
"""),
])

edit("game/platform_host.c", [
    ("""    /* Every weapon fires and uses what it should. */
""", """    /* Quick wheel: the rules of the owner's radial design. */
    {
        match_setup s = test_setup(0, RULE_SLAYER);
        const actor *me = &game.actors[0];
        int tap, hold, point, at_once, once;
        int slot, gtype;

        s.bots = 0;
        s.team_of[1] = s.team_of[2] = s.team_of[3] = 2;
        game_begin_match(&s);
        frames(3, 0);
        slot = me->slot;
        frames(2, PAD_SELECT);
        frames(3, 0);
        tap = me->slot != slot;                  /* short tap swaps weapons */
        slot = me->slot;
        frames(12, PAD_SELECT);
        frames(3, 0);
        hold = me->slot == slot;                 /* long hold, no pointing: nothing */
        frames(2, PAD_SELECT | PAD_LL);
        frames(2, 0);
        point = me->melee > 0;                   /* point and release runs the wedge */
        frames(25, 0);
        gtype = me->gren_type;
        frames(2, PAD_SELECT | PAD_LU | PAD_LR);
        frames(2, PAD_SELECT | PAD_LU | PAD_LR | PAD_B);
        at_once = me->gren_type != gtype;        /* B runs it while Select is held */
        gtype = me->gren_type;
        frames(3, PAD_SELECT);
        frames(3, 0);
        once = me->gren_type == gtype;           /* and the release adds nothing */
        sprintf(text, "tap %d, long hold ignored %d, point %d, B at once %d, no repeat %d",
                tap, hold, point, at_once, once);
        ok = tap && hold && point && at_once && once;
        step(f, first, "wheel", ok, text);
        failed |= !ok;
    }

    /* Every weapon fires and uses what it should. */
"""),
])
print("patched")
