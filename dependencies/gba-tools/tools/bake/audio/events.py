"""Event -> owned source tag contract for the GBA sound set.

Each row: event name, cache, tag path, permutation, loudness class, cap seconds,
note, and an optional extra dict:
    {'alias': '<event>'}  the weapon tag references the very same snd! as that
                          event; no second WAV is written, the manifest points
                          at the existing file.
    {'loop': dict(offset=s, seconds=s, crossfade=s)}  a seamless loop cut from
                          the source (no trim/fades); loop points are the whole file.
Tag choices were resolved from the owned caches by walking the weapon /
projectile / equipment / globals / looping-sound / fp-animation tags; the
manifest 'note' says how. Missing events are listed with the reason.

Caches: 'beavercreek' and 'ui' are the owned Xbox caches; 'dangercanyon' is the
user's Invader-normalized v5 copy of that PC map (sources.PC_V5_MAPS), which
carries the fuel rod gun tags with their sample data internal (the retail v7
PC maps keep samples in sounds.map). 'pc:dangercanyon' reads the actual retail
PC flamethrower sounds, whose firing loop differs from the unused Xbox stub.
"""
BC, UI, DC = 'beavercreek', 'ui', 'dangercanyon'

# class -> (target peak dBFS, default cap seconds, cap fade seconds, tail trim dB below peak)
# Caps are below the contract maxima (fire 0.8 / explosion 1.6 / announcer 2.0 /
# reload 1.5) so the whole set fits the 560 KB budget at 13379 Hz (~42.8 s of audio).
CLASSES = {
    'fire': (-1.0, 0.65, 0.10, -50.0),
    'explosion': (-1.0, 0.95, 0.30, -45.0),
    'impact': (-4.0, 0.40, 0.08, -45.0),
    'foley': (-3.0, 0.50, 0.10, -45.0),
    'reload': (-3.0, 0.75, 0.12, -45.0),
    'feedback': (-2.0, 0.60, 0.15, -45.0),
    'ui': (-6.0, 0.60, 0.10, -45.0),
    'announcer': (-2.0, 1.60, 0.12, -34.0),
    'menu': (None, 0.50, 0.05, -45.0),        # gain tied to the title music (see bake_audio)
    'ambient': (-3.0, 7.00, 0.10, -45.0),     # full-length chained permutations; the lsnd track gain is applied by the runtime (ambient.json)
}

W = 'sound\\sfx\\weapons\\'
I = 'sound\\sfx\\impulse\\'
U = 'sound\\sfx\\ui\\'
A = 'sound\\dialog\\multiplayer1\\'

EVENTS = [
    # name, cache, tag, permutation, class, cap override (None = class default), note[, extra]
    ('fire_pistol', BC, W + 'pistol\\fire', 0, 'fire', 0.7, 'weap pistol trigger 0 firing effect'),
    ('fire_assault_rifle', BC, W + 'assault rifle\\fire', 0, 'fire', 0.6, 'weap assault rifle trigger 0 firing effect'),
    ('fire_sniper_rifle', BC, W + 'sniper rifle\\fire', 0, 'fire', 0.8, 'weap sniper rifle trigger 0 firing effect'),
    ('fire_rocket_launcher', BC, W + 'rocket launcher\\fire', 0, 'fire', 0.7, 'weap rocket launcher trigger 0 firing effect'),
    ('fire_needler', BC, W + 'needler\\fire', 0, 'fire', 0.6, 'weap needler trigger 0 firing effect'),
    ('fire_plasma_rifle', BC, W + 'plasma rifle\\fire', 0, 'fire', 0.6, 'weap plasma rifle trigger 0 firing effect'),
    ('fire_shotgun', BC, W + 'shotgun\\fire', 0, 'fire', 0.7, 'weap shotgun trigger 0 firing effect (1.65 s source, cut)'),
    ('fire_plasma_pistol', BC, W + 'plasma rifle\\fire', 0, 'fire', None,
     'weap plasma pistol trigger 0 firing effect is the plasma rifle fire tag itself', {'alias': 'fire_plasma_rifle'}),
    ('fire_plasma_pistol_overcharge', BC, W + 'plasma rifle\\chargefire', 0, 'fire', 0.7, 'weap plasma pistol trigger 1 (overcharge) firing effect'),
    ('fire_fuel_rod', DC, W + 'fuel rod gun\\fire', 0, 'fire', 0.7,
     'weap weapons\\plasma_cannon\\plasma_cannon (the fuel rod gun) trigger 0 firing effect; from the v5-normalized PC dangercanyon.map (1.6 s source, cut)'),

    ('reload_pistol', BC, W + 'weapon_anims\\pistol_reload', 0, 'reload', None, 'fp animation graph reload sound'),
    ('reload_assault_rifle', BC, W + 'weapon_anims\\ar_reload', 0, 'reload', None, 'fp animation graph reload sound (3.07 s source, cut)'),
    ('reload_sniper_rifle', BC, W + 'weapon_anims\\sniper_reload_full', 0, 'reload', None, 'fp animation graph reload-full sound (2.1 s source, cut)'),
    ('reload_rocket_launcher', BC, W + 'weapon_anims\\rocket_reload_f', 0, 'reload', None, 'fp animation graph reload-full sound (3.36 s source, cut)'),
    ('reload_needler', BC, W + 'weapon_anims\\needle_reload', 0, 'reload', None, 'fp animation graph reload sound (2.32 s source, cut)'),
    ('reload_shotgun', BC, W + 'weapon_anims\\shotgun_reload2_1', 0, 'reload', 0.5, 'fp animation graph "reload-empty" slots 7/8: one shell inserted (0.46 s, complete)'),
    ('pump_shotgun', BC, W + 'weapon_anims\\shotgun_reload4', 0, 'foley', 0.7, 'fp animation graph "exit-empty" slot 24: pump after reloading (1.44 s source, cut); "exit-full" is shotgun_reload3'),
    ('reload_flamethrower', 'pc:dangercanyon', W + 'weapon_anims\\flamethrower_reload', 0, 'reload', None, 'PC fp animation graph reload-empty slots 7/8'),

    ('empty', BC, W + 'pistol\\dryfire', 0, 'foley', 0.3, 'weap pistol trigger 0 empty effect'),
    ('overheat', BC, W + 'plasma rifle\\overheat', 0, 'foley', 0.6, 'weap plasma rifle overheated / trigger-while-overheated vent'),
    ('overheat_plasma_pistol', BC, W + 'weapon_anims\\plaspistol_overheat', 0, 'foley', 0.7,
     'fp animation graph "o-h-s-enter" slot 27 (overheat animation sound, 1.22 s source, cut); the pistol\'s misfire/empty vent is the shared plasma rifle\\overheat tag = event "overheat"'),
    ('overheat_fuel_rod', DC, W + 'plasma_cannon\\overheat', 0, 'foley', 0.6,
     'weap weapons\\plasma_cannon\\plasma_cannon trigger 0 empty effect (overheated vent, 0.95 s, 3 permutations); the fp "overheating" slot 21 sound is weapon_anims\\plasma_cannon_overheat (2.5 s, not baked); from the v5-normalized PC dangercanyon.map'),
    ('melee', BC, W + 'weapon_anims\\ar_melee', 0, 'foley', 0.5, 'fp animation graph melee swing (assault rifle graph)'),
    ('melee_hit', BC, I + 'melee\\melee_armor', 0, 'impact', 0.4, 'globals material cyborg_armor melee hit sound'),

    ('plasma_pistol_charge', BC, W + 'plasma rifle\\charge', 0, 'foley', None,
     'weap plasma pistol attachment lsnd plasma rifle\\charging: loop track = plasma rifle\\charge (2.6 s hum; start track plasma rifle\\startcharge not baked). Seamless 0.7 s loop cut from 0.6 s in, 40 ms crossfade; loop the whole file',
     {'loop': dict(offset=0.6, seconds=0.7, crossfade=0.04)}),
    ('flame_start', 'pc:dangercanyon', W + 'flamethrower\\light', 0, 'foley', 0.6, 'PC weap flamethrower attachment lsnd flamethrower\\light_ft start track (pilot ignition)'),
    ('flame_loop', 'pc:dangercanyon', W + 'flamethrower\\fire', 0, 'fire', None,
     'PC weap flamethrower attachment lsnd flamethrower\\fire_ft loop track (9.98 s source), complete native loop; no invented start/end cue',
     {'native_loop': True}),

    ('frag_throw', BC, W + 'frag grenade\\throwgren', 0, 'foley', 0.4, 'globals grenade 0 throwing effect'),
    ('frag_bounce', BC, W + 'frag grenade\\bouncedirt', 0, 'impact', 0.4, 'proj frag grenade material response 0 (dirt) default effect'),
    ('explode_frag', BC, W + 'frag grenade\\expl', 0, 'explosion', None, 'proj frag grenade detonation effect'),
    ('plasma_stick', BC, I + 'impacts\\dirthits', 1, 'impact', 0.35, 'proj plasma grenade "detonation started" effect resolves to impacts\\dirthits (permutation 1 to differ from impact_ground)'),
    ('explode_plasma', BC, W + 'plasma grenade\\plasmagrenexpl', 0, 'explosion', None, 'proj plasma grenade detonation effect'),
    ('explode_rocket', BC, W + 'frag grenade\\expl', 2, 'explosion', None, 'proj rocket detonation effect is the frag explosion tag; permutation 2 so it differs from explode_frag'),
    ('explode_fuel_rod', DC, W + 'plasma_cannon\\plasma_cannon_explosion', 0, 'explosion', None,
     'proj weapons\\plasma_cannon\\plasma_cannon detonation effect (same permutations as sound\\sfx\\weapons\\fuel rod gun\\explosion); from the v5-normalized PC dangercanyon.map (2.96 s source, cut)'),

    ('impact_ground', BC, I + 'impacts\\dirthits', 0, 'impact', None, 'proj pistol/AR bullet material response 0 (dirt) default effect'),
    ('impact_metal', BC, I + 'impacts\\metalhit', 0, 'impact', None, 'proj pistol/AR bullet material response 5 (metal) default effect'),
    ('impact_plasma', BC, W + 'plasma rifle\\plasmahit', 0, 'impact', None, 'proj plasma rifle bolt material responses default effect'),
    ('impact_needle', BC, W + 'needler\\granite', 0, 'impact', None, 'proj needle material responses default effect'),
    ('supercombine', BC, I + 'impacts\\needler_super_expl', 0, 'explosion', 0.9, 'proj needle super detonation effect'),

    ('shield_hit', BC, U + 'shield_hit', 0, 'feedback', 0.5, 'first-person shield hit cue'),
    ('shield_down', BC, U + 'shield_depleted', 0, 'feedback', 0.9, 'first-person shield depleted cue (2.3 s source, cut)'),
    ('shield_recharge', BC, U + 'shield_charge', 0, 'feedback', 0.6, 'first-person shield recharge cue (4.0 s source, start only)'),
    ('shield_low', BC, U + 'shield_low', 0, 'feedback', None,
     'lsnd sound\\sfx\\ui\\shield_low loop track (3.62 s steady warning hum, source peak -14.5 dBFS). One autocorrelation period (0.5043 s) cut from 0.6 s in, 30 ms crossfade; loop the whole file',
     {'loop': dict(offset=0.6, seconds=0.5043, crossfade=0.03)}),
    ('hit_flesh', BC, I + 'impacts\\fleshhit', 0, 'impact', 0.3, 'proj bullet material response 11 (flesh) default effect'),
    ('death', BC, 'sound\\dialog\\chief\\deathquiet', 3, 'feedback', 0.9, 'player death grunt; permutation 3 (1.2 s) - permutations 0-2 are sub-0.5 s gasps'),

    ('pickup_weapon', BC, W + 'weapon_pickup_ammo\\ar_ammo', 0, 'ui', None, 'weap assault rifle "pickup sound" field (CE has no separate weapon-pickup cue)'),
    ('pickup_ammo', BC, W + 'weapon_pickup_ammo\\pistol_ammo', 0, 'ui', None, 'eqip pistol ammo "pickup sound"'),
    ('pickup_grenade', BC, W + 'weapon_pickup_ammo\\grenade_ammo', 0, 'ui', None, 'eqip frag grenade "pickup sound"'),
    ('pickup_health', BC, U + 'pickup_health', 0, 'ui', None, 'eqip health pack "pickup sound"'),
    ('pickup_overshield', BC, U + 'pickup_dbl_shield', 0, 'ui', None, 'eqip over shield "pickup sound"'),
    ('pickup_camo', BC, U + 'pickup_invis', 0, 'ui', None, 'eqip active camouflage "pickup sound"'),
    ('pickup_shotgun', BC, W + 'weapon_pickup_ammo\\shotgun_ammo', 0, 'ui', None, 'weap shotgun "pickup sound" field'),
    ('pickup_fuel_rod', BC, W + 'weapon_pickup_ammo\\needle_ammo', 0, 'ui', None,
     'PC weap weapons\\plasma_cannon\\plasma_cannon (the fuel rod gun) "pickup sound" field is the needler ammo tag; baked from the Xbox copy of that tag'),
    ('weapon_ready', BC, W + 'assault rifle\\weapon ready', 0, 'foley', 0.4, 'generic weapon ready sound'),
    ('land', BC, I + 'footsteps\\cyborg\\dirt\\jump', 0, 'impact', 0.35, 'cyborg footstep "jump" (landing) on dirt'),
    ('respawn_tick', BC, U + 'countdown_for_respawn', 0, 'ui', None, 'globals multiplayer sound 29 "countdown for respawn"'),

    ('menu_move', UI, U + 'cursor', 0, 'menu', None, 'engine default UI cursor-move sound (no widget overrides it)'),
    ('menu_select', UI, U + 'forward', 0, 'menu', None, 'engine default UI accept sound; also the A/start sound on ui\\shell\\error modal widgets'),
    ('menu_back', UI, U + 'back', 0, 'menu', None, 'engine default UI back sound; also the B/back sound on ui\\shell\\error confirm widgets'),
    ('menu_error', UI, U + 'flag_failure', 0, 'menu', 0.4, 'engine UI error/unavailable sound: present in ui.map yet referenced by no tag there (loaded by path, like cursor)'),

] + [
    # Ambience the way CE plays it: every permutation of the lsnd loop track at full
    # length, natural start/end kept, played back to back in shuffle-no-repeat order.
    # A 20 ms equal-power head (sin) / tail (cos) ramp is baked in so any end joins
    # any start without a click; ambient.json groups them per sound.
    ('ambient_stream_%d' % p, BC, 'sound\\sfx\\ambience\\a30\\a30stream', p, 'ambient', None,
     'permutation %d of the loop track of lsnd sound\\sfx\\ambience\\multiplayer\\stream (track gain 0.3), attached to ssce sound\\sfx\\ambience\\multiplayer\\stream placed 8 times by the scenario (creek water); full length, 20 ms chain ramps' % p,
     {'chain': dict(blend=0.02, sound='stream')}) for p in range(3)
] + [
    ('ambient_forest_%d' % p, BC, 'sound\\sfx\\ambience\\exteriors\\loops\\forestday', p, 'ambient', None,
     'permutation %d of the loop track of lsnd sound\\sfx\\ambience\\a30\\forest_day (track gain 0.4), the BSP background sound of all 29 clusters (birds/insects); 44.1 kHz stereo source, full length, 20 ms chain ramps' % p,
     {'chain': dict(blend=0.02, sound='forest')}) for p in range(4)
] + [

    ('ann_slayer', BC, A + 'slayer', 0, 'announcer', None, 'globals multiplayer sound 21'),
    ('ann_game_over', BC, A + 'game_over', 0, 'announcer', None, 'globals multiplayer sound 1'),
    ('ann_double_kill', BC, A + 'double_kill', 0, 'announcer', None, 'globals multiplayer sound 14'),
    ('ann_triple_kill', BC, A + 'triple_kill', 0, 'announcer', None, 'globals multiplayer sound 15'),
    ('ann_killtacular', BC, A + 'killtacular', 0, 'announcer', None, 'globals multiplayer sound 16'),
    ('ann_killing_spree', BC, A + 'killing_spree', 0, 'announcer', None, 'globals multiplayer sound 18'),
    ('ann_running_riot', BC, A + 'running_riot', 0, 'announcer', None, 'globals multiplayer sound 17'),
    ('ann_one_minute', BC, A + 'one_minute_to_win', 0, 'announcer', None, 'globals multiplayer sound 2'),
    ('ann_30_seconds', BC, A + '30_seconds_to_win', 0, 'announcer', None, 'globals multiplayer sound 3'),
]

MISSING = {
    'reload_plasma_rifle': 'N/A: the plasma rifle has no magazine or reload in CE (heat weapon); use overheat',
    'reload_fuel_rod': 'N/A: the fuel rod gun is a heat weapon with no magazine (weap weapons\\plasma_cannon\\plasma_cannon has no reloading/chambering effect and no fp reload slot sound in the v5 PC maps; the Xbox gravity rifle stub has none either); use overheat_fuel_rod',
    'flame_end': 'the flamethrower jet lsnd (sound\\sfx\\weapons\\flamethrower\\fire_ft) has no end track in any cache; the PC-only sound\\sfx\\weapons\\flamethrower\\burnout (available in the v5 dangercanyon.map, 7 permutations) is the flame projectile burning out on the ground, not the jet stopping, so it is not substituted',
    'pickup_plasma_pistol': 'weap weapons\\plasma pistol\\plasma pistol has an empty "pickup sound" field in both Xbox and PC caches (CE plays no cue)',
    'pickup_flamethrower': 'weap weapons\\flamethrower\\flamethrower and eqip powerups\\flamethrower ammo both have empty "pickup sound" fields',
}

# Reference for the menu class: the title music the menu plays under, at full scale.
TITLE_MUSIC = [(UI, 'sound\\music\\title1\\in', 0), (UI, 'sound\\music\\title1\\loops', 0)]
TITLE_TARGET_DBFS = -1.0
