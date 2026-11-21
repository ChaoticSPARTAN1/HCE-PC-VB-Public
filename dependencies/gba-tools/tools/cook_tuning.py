"""Cook assets-local/baked/weapons/tuning.json (per-weapon values read from the
owned tags by the baker) into build/gen/tuning_data.h: integer constants the
deterministic sim uses directly. All conversions to fixed point happen here,
so every console runs the same integers.

Without the bake the header still builds, with the values that were
hand-tuned before (TUNING_BAKED 0).
"""
import json
import sys
from pathlib import Path

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / 'assets-local' / 'baked' / 'weapons' / 'tuning.json'
OUT = ROOT / 'build' / 'gen' / 'tuning_data.h'

# game.c W_* order
WEAPONS = ['pistol', 'assault_rifle', 'sniper_rifle', 'rocket_launcher', 'needler', 'plasma_rifle',
           'shotgun', 'plasma_pistol', 'fuel_rod', 'flamethrower']
CAMO_REGROW_MIN = 0.02     # per tick; a 0 tag field (never regrow) would leave the shooter visible for good


def q8(v):
    return max(0, min(255, int(round(v * 256))))


# Hand-tuned values (game.c before the tag cook): used per field when the bake
# lacks one, and for the whole table without tuning.json.
#             damage smul hmul rate mag reload resmax resstart spread heat
DEFAULTS = {
    'pistol':          (34, 4, 4,  6,   12, 36, 120,  48,  250,  0),
    'assault_rifle':   ( 9, 4, 4,  2,   60, 45, 600, 180, 1100,  0),
    'sniper_rifle':    (110, 4, 4, 15,   4, 54,  24,   8,    0,  0),
    'rocket_launcher': ( 0, 4, 4, 24,    2, 60,   8,   2,  150,  0),
    'needler':         ( 0, 4, 4,  3,   20, 45,  80,  40,  700,  0),
    'plasma_rifle':    ( 0, 4, 4,  3, 1000,  0,  -1,   0,  600,  6),
    'shotgun':         (14, 4, 4, 20,   12, 15,  60,  12, 1400,  0),
    'plasma_pistol':   ( 9, 6, 3,  5, 1000,  0,  -1,   0,  300, 12),
    'fuel_rod':        ( 0, 4, 4, 22,    5, 60,  25,  10,  150, 20),
    'flamethrower':    ( 4, 4, 4,  2,  100, 70, 300, 100,  700,  0),
}
FIELDS = ['DAMAGE', 'SMUL', 'HMUL', 'RATE', 'MAG', 'RELOAD', 'RESMAX', 'RESSTART', 'SPREAD', 'HEAT']
DEF_SPEED = {'rocket_launcher': 2000, 'needler': 500, 'plasma_rifle': 2200, 'plasma_pistol': 2000, 'fuel_rod': 1500}
HP_SCALE = 100.0 / 75.0    # CE multiplayer: 75 shield + 75 body points; the sim uses 100 + 100
ENERGY = ('plasma_rifle', 'plasma_pistol')           # battery weapons: magazine fields stay the sim's (tenths of a percent)
KEEP_RATE = ('plasma_pistol', 'flamethrower')         # rate 0 in the tag (trigger-limited) / particle stream: keep the sim's
KEEP_AMMO = ()                                        # (the flamethrower's magazine is in the owned PC tag: 100 loaded, 300 initial, 600 max)
NO_AMMO = ('fuel_rod',)                               # owned PC plasma_cannon: empty magazine, trigger rounds per shot 0 = unlimited, heat-limited
SPLASH = ('rocket_launcher', 'fuel_rod', 'flamethrower')   # area damage: handled by the splash constants / burn model


def binang(deg):
    return int(round(deg * 65536 / 360.0))


def mean_upper(d):
    u = d.get('damage_upper_bound') or [0, 0]
    return (u[0] + u[1]) / 2.0 if isinstance(u, list) else float(u)


def mods(d):
    """cyborg energy shield / cyborg armor modifiers (players are cyborgs); 0 = unmodified."""
    m = d.get('material_modifiers') or {}
    return m.get('cyborg energy shield', 1.0) or 1.0, m.get('cyborg armor', 1.0) or 1.0


def fit(vs_shield, vs_flesh):
    """Integers (damage, smul, hmul): damage*smul/4 ~ vs_shield, damage*hmul/4 ~ vs_flesh (sim points).
    The weaker side keeps the plain multiplier 4, so leftover damage past the shield stays exact."""
    d = max(1, int(round(min(vs_shield, vs_flesh))))
    return d, max(1, min(255, int(round(vs_shield * 4 / d)))), max(1, min(255, int(round(vs_flesh * 4 / d))))


def steps(acc_ticks, dec_ticks):
    return (min(255, round(256 / acc_ticks)) if acc_ticks else 255, min(255, round(256 / dec_ticks)) if dec_ticks else 255)


def weapon_table(data, lines, notes):
    wts = (data or {}).get('weapons', {})
    keys = (data or {}).get('key_numbers', {})
    rows, rate_q4, spin, err, err_step, speed, melee = [], [], [], [], [], [], []
    for name in WEAPONS:
        w, k = wts.get(name), keys.get(name, {})
        row = list(DEFAULTS[name])
        rq, sp, er, es, v, ml = None, (0, 0), (row[8], row[8]), (0, 0), DEF_SPEED.get(name, 0), 70
        if w:
            t = (w.get('triggers') or [{}])[0]
            pr = t.get('projectile') or {}
            imp = pr.get('attached_detonation_damage') if name == 'needler' else pr.get('impact_damage')
            if imp and mean_upper(imp) > 0 and name not in SPLASH:
                ms, mf = mods(imp)
                d = mean_upper(imp) * HP_SCALE
                row[0], row[1], row[2] = fit(d * ms, d * mf)
            rps = t.get('rounds_per_second') or [0, 0]
            if name not in KEEP_RATE and rps[0] > 0:
                slow, fast = 30.0 / rps[0], 30.0 / max(rps[1], rps[0])
                rq = (int(round(slow * 16)), int(round(fast * 16)))
                row[3] = max(1, int(fast))
                if rq[0] != rq[1]:
                    sp = steps(t.get('acceleration_ticks') or 0, t.get('deceleration_ticks') or 0)
            if name != 'flamethrower':
                ea = t.get('error_angle_deg') or [0, 0]
                emin = max(ea[0], t.get('minimum_error_deg') or 0)
                er = (binang(emin), binang(max(ea[1], emin)))
                if er[0] != er[1]:
                    es = steps(t.get('error_acceleration_ticks') or 0, t.get('error_deceleration_ticks') or 0)
                row[8] = er[1]
            mg = (w.get('magazines') or [{}])[0]
            if name in NO_AMMO and not t.get('rounds_per_shot') and not mg.get('rounds_loaded_maximum'):
                row[4], row[6], row[7] = 1000, -1, 0         # shown and simulated like a battery that never drains
            if name not in ENERGY and name not in KEEP_AMMO and mg.get('rounds_loaded_maximum'):
                row[4] = mg['rounds_loaded_maximum']
                rl = mg.get('reload_ticks') or 0
                if not rl and k.get('reload_clip_ticks'):
                    rl = [x for x in k['reload_clip_ticks'] if x][-1]
                if rl:
                    row[5] = min(255, rl)
                row[6] = mg.get('rounds_reserved_maximum', row[6])
                row[7] = max(0, mg.get('rounds_total_initial', row[7] + row[4]) - row[4])
            hp = t.get('heat_generated_per_round') or 0
            if hp and name in ('plasma_rifle', 'plasma_pistol', 'fuel_rod'):
                row[9] = max(1, int(round(hp * 100)))
            iv = pr.get('initial_velocity') or 0                 # world units per tick (30 Hz), as stored in the tag
            if name in DEF_SPEED and iv > 0:
                v = int(round(iv * 4096))
            md = (w.get('melee') or {}).get('damage') or {}
            if md:
                ms, mf = mods(md)
                ml = int(round(mean_upper(md) * HP_SCALE * (ms + mf) / 2))
            notes.append('%s dmg %d x%d/4 shield x%d/4 flesh, rate_q4 %s, err %s, speed %d, melee %d' % (name, row[0], row[1], row[2], rq, er, v, ml))
        if rq is None:
            rq = (row[3] * 16, row[3] * 16)
        rows.append(row); rate_q4.append(rq); spin.append(sp); err.append(er); err_step.append(es); speed.append(v); melee.append(ml)
    lines.append('// WeaponDef fields per weapon (game.c W_* order): sim points (100 shield + 100 body = CE 75 + 75),')
    lines.append('// multipliers in quarters (smul vs shields, hmul vs body), ticks at 30 Hz, angles binary (65536 = 360 deg).')
    for i, row in enumerate(rows):
        lines += ['#define TW_%s_%d %d' % (f, i, v) for f, v in zip(FIELDS, row)]
    lines.append('// Ticks per round, Q4: [slow, fast]; spin-up / spin-down steps between them (Q8 per tick, 255 = instant).')
    lines.append('static const unsigned short tune_rate_q4[10][2] = { %s };' % ', '.join('{ %d, %d }' % r for r in rate_q4))
    lines.append('static const unsigned char tune_spin_step[10][2] = { %s };' % ', '.join('{ %d, %d }' % r for r in spin))
    lines.append('// Firing error (half-cone, binary angle): [min, max]; bloom steps [up while firing, down] (Q8 per tick).')
    lines.append('static const unsigned short tune_err[10][2] = { %s };' % ', '.join('{ %d, %d }' % r for r in err))
    lines.append('static const unsigned char tune_err_step[10][2] = { %s };' % ', '.join('{ %d, %d }' % r for r in err_step))
    lines.append('// Projectile launch speed, Q12 units per tick (0: hitscan or not a cooked projectile).')
    lines.append('static const short tune_proj_speed[10] = { %s };' % ', '.join(map(str, speed)))
    lines += ['#define TW_SPEED_%d %d' % (i, v) for i, v in enumerate(speed)]
    lines.append('// Melee from the front, sim points with the material modifiers folded in (CE: 50-60 x1.4 vs cyborgs).')
    lines.append('static const short tune_melee[10] = { %s };' % ', '.join(map(str, melee)))
    # needler and rocket projectile constants
    nd = ((wts.get('needler') or {}).get('triggers') or [{}])[0].get('projectile') or {}
    sup = nd.get('super_detonation_damage') or {}
    fuse = (nd.get('timer_ticks') or [12])[0] or 12
    turn = binang(nd.get('guided_angular_velocity_deg_per_tick') or 0)
    cnt = (data or {}).get('super_detonation_projectile_count', 6) + 1
    s_hi = mean_upper(sup) * HP_SCALE if sup else 160
    s_lo = (sup.get('damage_lower_bound') or 0) * HP_SCALE if sup else 0
    s_r = sup.get('radius') or [0, 200 / 256.0]
    lines.append('#define TUNE_NEEDLE_FUSE %d      // ticks embedded before a needle detonates (tag timer, starts at rest)' % fuse)
    lines.append('#define TUNE_NEEDLE_TURN %d     // homing: binary angle per tick (tag guided angular velocity)' % turn)
    lines.append('#define TUNE_SUPER_COUNT %d      // the Nth embedded needle sets off the supercombine (engine count 6 + 1)' % cnt)
    lines.append('#define TUNE_SUPER_HI %d\n#define TUNE_SUPER_LO %d\n#define TUNE_SUPER_CORE8 %d\n#define TUNE_SUPER_RADIUS8 %d' %
                 (round(s_hi), round(s_lo), round(s_r[0] * 256), round(s_r[1] * 256)))
    rk = ((wts.get('rocket_launcher') or {}).get('triggers') or [{}])[0].get('projectile') or {}
    ri = rk.get('impact_damage') or {}
    if ri.get('radius'):
        lines.append('#define TUNE_ROCKET_HI %d\n#define TUNE_ROCKET_LO %d\n#define TUNE_ROCKET_CORE8 %d\n#define TUNE_ROCKET_RADIUS8 %d' %
                     (round(mean_upper(ri) * HP_SCALE), round((ri.get('damage_lower_bound') or 0) * HP_SCALE),
                      round(ri['radius'][0] * 256), round(ri['radius'][1] * 256)))
    else:
        lines.append('#define TUNE_ROCKET_HI 250\n#define TUNE_ROCKET_LO 0\n#define TUNE_ROCKET_CORE8 0\n#define TUNE_ROCKET_RADIUS8 560')


def main():
    lines = ['#pragma once', '// Generated by tools/cook_tuning.py from weapons/tuning.json. Do not edit.']
    data = json.loads(SRC.read_text()) if SRC.is_file() else None
    wts = (data or {}).get('weapons', {})
    ding, regrow, hit = [], [], []
    for name in WEAPONS:
        w = wts.get(name, {})
        # Active camo (CE weapon fields): firing takes "ding" off the camo
        # strength, which regrows by "regrowth rate" per tick; a hit by this
        # weapon's projectile takes its damage's "active camo damage".
        ding.append(q8(w.get('active_camo_ding', 0.5)))
        regrow.append(max(q8(CAMO_REGROW_MIN), q8(w.get('active_camo_regrowth_rate', 0.0))))
        dmg = 0.5
        for t in w.get('triggers', [])[:1]:
            imp = ((t.get('projectile') or {}).get('impact_damage') or {})
            if isinstance(imp.get('active_camo_damage'), (int, float)):
                dmg = imp['active_camo_damage']
        hit.append(q8(max(0.25, dmg)))
    lines.append('#define TUNING_BAKED %d' % (1 if data else 0))
    lines.append('// Active camo strength is Q8 (256 = full camo).')
    lines.append('static const unsigned char tune_camo_ding[10] = { %s };' % ', '.join(map(str, ding)))
    lines.append('static const unsigned char tune_camo_regrow[10] = { %s };   // per tick' % ', '.join(map(str, regrow)))
    lines.append('static const unsigned char tune_camo_hit[10] = { %s };     // when hit by this weapon (at least 0.25)' % ', '.join(map(str, hit)))
    notes = []
    weapon_table(data, lines, notes)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text('\n'.join(lines) + '\n')
    print('tuning:', 'baked' if data else 'defaults', 'camo ding', ding, 'regrow', regrow, 'hit', hit)
    for n in notes:
        print('  ' + n)


if __name__ == '__main__':
    main()
