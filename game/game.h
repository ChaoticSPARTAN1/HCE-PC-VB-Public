/* Ironlight: shared game state. Simulation is integer-only and deterministic, so
 * two linked machines stay in step by exchanging nothing but their inputs. */
#ifndef GAME_H
#define GAME_H

#include <stdint.h>

#include "platform.h"
#include "vbe.h"
#include "mech.h"

#ifdef HALO_IMPORT
#include "halo_rules.h"
#include "halo_sound_ids.h"
#define MAX_PROJ     48
#define MAX_MAP_PICKUPS 160
#define MAX_PICKUPS  (MAX_MAP_PICKUPS + 12)
#ifndef HALO_MAX_NAV
#define HALO_MAX_NAV 1600
#endif
#define HALO_NAV_STANDARD_SHIFT 11
#define HALO_NAV_WIDE_SHIFT 12
#define HALO_CAMO_TICKS (45 * TICK_HZ)
#define HALO_CAMO_FADE ((3 * TICK_HZ + 1) / 2)
enum { HALO_ITEM_HEALTH = 12, HALO_ITEM_OVERSHIELD, HALO_ITEM_CAMO, HALO_ITEM_COLLECTION = 128 };
#else
#define MAX_PROJ     12
#define MAX_PICKUPS  24
#endif
#ifdef HALO_IMPORT
#define MAX_VEHICLES 48
#define MAX_EFFECTS  16
#else
#define MAX_VEHICLES 4
#define MAX_EFFECTS  8
#endif
#define NO_ACTOR     (-1)

#ifdef HALO_IMPORT
enum { VEHICLE_RESPAWN_OFF, VEHICLE_RESPAWN_30, VEHICLE_RESPAWN_60, VEHICLE_RESPAWN_90,
       VEHICLE_RESPAWN_120, VEHICLE_RESPAWN_180, VEHICLE_RESPAWN_300, VEHICLE_RESPAWN_CHOICES };
enum { VEHICLES_OFF, VEHICLES_ALL_ALLOWED, VEHICLES_SOURCE_DEFAULT };
extern const uint16_t vehicle_respawn_seconds[VEHICLE_RESPAWN_CHOICES];

#define HALO_FIRE_TICKS 6
#define HALO_SHOTGUN_CHAMBER_TICKS 10 /* 12 source frames at 30 Hz */
#define HALO_THROW_TICKS 13
#define HALO_THROW_RELEASE 7
#define HALO_THROW_POSES 6
static inline unsigned halo_throw_pose(unsigned remaining)
{
    static const uint8_t poses[HALO_THROW_TICKS] = {0, 0, 1, 1, 2, 2, 3, 3, 4, 4, 5, 5, 5};

    return poses[HALO_THROW_TICKS - remaining];
}
#define HALO_GUN_FIRE 1
#define HALO_GUN_RECOIL 2
#define HALO_GUN_MELEE 3
#define HALO_GUN_RELOAD 7
#define HALO_GUN_FRAMES 11
#define HALO_PRESENT_CHARGED 1
#define HALO_PRESENT_FIRE 2
#define HALO_PRESENT_RECOIL 3
#define HALO_FRAG_FX 2
#define HALO_PLASMA_FX 3
#define HALO_ROCKET_FX 4
#define HALO_FUEL_FX 5
#define HALO_AR_TRACE_FX 6
#define HALO_SNIPER_TRACE_FX 8
#define HALO_SMOKE_FX 9
#define HALO_TANK_FLASH_FX 10
#define HALO_TANK_COAX_FX 11
#define HALO_TANK_BLAST_FX 12
#define HALO_PR_IMPACT_FX 13
#define HALO_PP_IMPACT_FX 14
#define HALO_CHARGED_IMPACT_FX 15
#define HALO_NEEDLE_IMPACT_FX 16
#define HALO_PELLET_IMPACT_FX 17
#define HALO_PLASMA_STICK_FX 18
#define HALO_NEEDLE_POP_FX 19
#define HALO_NEEDLE_SUPER_FX 20
#define HALO_SHIELD_SPARK_FX 21
#define HALO_BLOOD_SPRAY_FX 22
#define HALO_SCORCH_FX 23
enum { HALO_MAT_UNKNOWN, HALO_MAT_DIRT, HALO_MAT_SAND, HALO_MAT_STONE,
       HALO_MAT_METAL, HALO_MAT_WATER, HALO_MAT_LEAVES, HALO_MAT_COUNT };
enum { HALO_IMPACT_PISTOL = HALO_W_PISTOL, HALO_IMPACT_AR = HALO_W_ASSAULT_RIFLE,
       HALO_IMPACT_SNIPER = HALO_W_SNIPER_RIFLE, HALO_IMPACT_SHOTGUN = HALO_W_SHOTGUN,
       HALO_IMPACT_HOG, HALO_IMPACT_COAX, HALO_IMPACT_PLASMA_RIFLE,
       HALO_IMPACT_PLASMA_PISTOL, HALO_IMPACT_GHOST, HALO_IMPACT_NEEDLE, HALO_IMPACT_TYPES };
extern const uint8_t halo_material_effects[HALO_IMPACT_TYPES][HALO_MAT_COUNT];
extern const uint8_t halo_charged_water_fx;
#endif

/* What an actor wants this tick: the only thing that crosses the link. */
#define CMD_FIRE    0x0001
#define CMD_JUMP    0x0002
#define CMD_RELOAD  0x0004  /* also: take the nearby item, enter or leave a vehicle */
#define CMD_SWAP    0x0008
#define CMD_GRENADE 0x0010
#define CMD_MELEE   0x0020
#define CMD_CROUCH  0x0040
#define CMD_ZOOM    0x0080
#define CMD_GTYPE   0x0100
#define CMD_LIGHT   0x0200
#define CMD_NEXTGUN 0x0400
#define CMD_LINK_PAUSE 0x0800
#define CMD_LINK_QUIT  0x1000
#define CMD_RELOAD_WEAPON 0x2000  /* radial reload, without vehicle or pickup interaction */

typedef struct {
    int8_t   forward, strafe;   /* -1, 0, 1 */
    int8_t   turn, look;        /* -1, 0, 1 */
    uint16_t buttons;
} actor_cmd;

typedef enum { RULE_SLAYER, RULE_ZONE, RULE_BEACON,
#ifdef HALO_IMPORT
               RULE_ODDBALL, RULE_RACE,
#endif
               RULE_COUNT } match_rule;

#ifdef HALO_IMPORT
#define CARRY_ODDBALL 2
#define ODDBALL_START (15 * TICK_HZ)
#define ODDBALL_RETURN (40 * TICK_HZ)
enum { RACE_NORMAL, RACE_ANY_ORDER, RACE_RALLY, RACE_TYPE_COUNT };
enum { SOURCE_XBOX, SOURCE_PC };
#endif

typedef struct {
    uint8_t arena, rule, bots, difficulty;
    uint8_t score_limit, start_weapons, vehicles, sandbox;
    uint8_t humans, team_of[MAX_ACTORS];
    uint8_t aim_assist, sidearm_auto;
    uint8_t flag_at_home;
#ifdef HALO_IMPORT
    uint8_t moving_hill, race_type, source_rules, vehicle_respawn;
    uint8_t free_for_all;
#endif
    uint32_t seed;
} match_setup;

typedef struct {
    fx      x, y, z, vx, vy, vz;
    int32_t yaw16, pitch16;     /* angle units * 16 */
    int16_t shield, health;     /* points * 16 */
    int16_t bonus_shield;
    uint16_t shield_wait, respawn, spawn_guard;
    uint8_t alive, team, on_ground, crouched;
    uint8_t slot, zoom, gren_type, light;
    int8_t  weapon[2];
    uint16_t clip[2], reserve[2];
    uint8_t grenades[2];
    uint16_t cool, reload, melee, swap;
#ifdef HALO_IMPORT
    uint8_t throw_ticks, throw_type, burn_ticks, burn_owner;
    uint16_t camo_ticks, camo_reveal;
    int16_t heat[2];
    uint16_t heat_lock[2];
    uint8_t charge_vent;       /* slot bits for overcharge vents with a delayed cue */
    uint8_t charge_release, fire_fraction, fire_spin;
#else
    int16_t heat;               /* percent * 16 */
    uint16_t heat_lock;
#endif
    uint16_t charge;
    uint8_t reload_shell;
    int8_t  vehicle, seat, carrying;
    int16_t fall_from;          /* highest point of this fall, in 1/16 m */
    uint16_t last_buttons;
    int16_t kills, deaths, score;
    uint8_t hurt_flash, fire_flash, hit_marker, walk_phase;
    /* Bot brain. */
    int8_t  target;
    uint8_t los, react, strafe_dir;
    uint16_t think, stuck;
    int16_t nav_goal, nav_at;
#ifdef HALO_IMPORT
    int16_t nav_from, nav_to;
    uint16_t nav_next;
    uint8_t teleport_lock, teleport_flash, teleport_blocked, telefrag;
    uint8_t ladder;
    uint8_t shotgun_chamber;
    int16_t damage_yaw;
    uint16_t assists, suicides;
    uint16_t damage_from[MAX_ACTORS];
    uint8_t slayer_speed_percent;
    int8_t last_vehicle;
    uint8_t vehicle_exit_protect;
    uint8_t shield_fx_ticks;
    uint8_t shield_fx_kind;
    uint8_t shield_recharge_row;
    uint8_t sniper_bolt;
    uint8_t recoil_ticks;
    uint8_t shell_bump_ticks;
    uint8_t shield_low_cool;
    uint8_t visor_flash_ticks, visor_flash_kind;
    uint8_t shotgun_pump_pending;
    uint8_t fire_buffer, turn_hold;
    uint8_t coyote_ticks, jump_buffer;
#endif
    fx      last_x, last_z;
} actor;

#ifdef HALO_IMPORT
static inline unsigned halo_camo_visibility(const actor *a)
{
    unsigned fade;

    if (!a->camo_ticks) return 256;
    fade = a->camo_ticks < HALO_CAMO_FADE ?
        (HALO_CAMO_FADE - a->camo_ticks) * 256u / HALO_CAMO_FADE : 0;
    return a->camo_reveal > fade ? a->camo_reveal : fade;
}

static inline unsigned halo_camo_coverage(const actor *a)
{
    unsigned visibility = halo_camo_visibility(a);
    return visibility >= 224 ? 4 : 1 + visibility / 80;
}

extern const uint32_t halo_powerup_collections[][2];
#endif

typedef enum { PROJ_NONE, PROJ_ROCKET, PROJ_BOMB, PROJ_SWARM, PROJ_FRAG, PROJ_MINE
#ifdef HALO_IMPORT
    , PROJ_PLASMA, PROJ_PLASMA_PISTOL, PROJ_OVERCHARGE, PROJ_FLAME, PROJ_TURRET,
    PROJ_WARTHOG, PROJ_WARTHOG_TRACE, PROJ_GHOST, PROJ_BANSHEE_FUEL,
    PROJ_TANK_SHELL, PROJ_TANK_COAX, PROJ_TANK_COAX_TRACE, PROJ_HOG_ROCKET
#endif
} proj_kind;

typedef struct {
    fx      x, y, z, vx, vy, vz;
    uint16_t life;
    uint8_t kind, armed;
    int8_t  owner, target;
    int16_t damage;
    fx      splash;
#ifdef HALO_IMPORT
    int8_t attached;
#endif
} projectile;

typedef struct {
    fx      x, y, z;
    uint8_t kind, active;
    uint16_t wait;
#ifdef HALO_IMPORT
    uint16_t clip, reserve;
#endif
} pickup;

enum { SEAT_DRIVER, SEAT_GUNNER, SEAT_PASSENGER, VEHICLE_SEATS };

typedef struct {
    fx      x, y, z, vx, vy, vz, home_x, home_y, home_z;
    int32_t yaw16, home_yaw16;
    int16_t health;
    uint16_t wait, cool;
    uint8_t kind, team, alive, fired;
    int8_t  seat[VEHICLE_SEATS];
#ifdef HALO_IMPORT
    uint8_t recoil_ticks;
    int32_t gun_yaw16, gun_pitch16;
    fx tread_speed, tread_turn;
    uint16_t gun_phase;
    uint8_t gun_spin, tank_fire_held;
#endif
} vehicle;

#ifdef HALO_IMPORT
#define EFFECT_FLAG_PERSIST     1u
#define EFFECT_FLAG_BLOOD       2u
#define EFFECT_FLAG_SHIELD      4u
#define EFFECT_FLAG_SMALL_DECAL 8u
#define EFFECT_FLAG_HIDE_FP     16u

#define MAX_TRACERS 12
enum {
    TRACER_NONE = 0,
    TRACER_BULLET = 1,
    TRACER_SNIPER = 2,
    TRACER_CHAINGUN = 3,
    TRACER_SHARD_BURST = 4,
    TRACER_PLASMA = 5
};
typedef struct {
    fx x0, y0, z0;
    fx x1, y1, z1;
    uint8_t kind, age, max_age, pad;
} halo_tracer;
#endif

typedef struct {
    fx      x, y, z;
    uint8_t kind, age;
#ifdef HALO_IMPORT
    int8_t  owner;
    uint8_t flags;
#endif
} effect;

typedef struct {
    fx      x, y, z, home_x, home_y, home_z;
    int8_t  carrier;
    uint16_t idle;
} beacon;

typedef struct {
    uint32_t magic;
    char     title[24];
    uint32_t bsp_size, solids, grid_w, grid_h, nav, spawns, items, vehicles, beacons, zones;
    uint32_t off_bsp, off_solids, off_grid, off_nav, off_hops, off_spawns, off_items,
             off_vehicles, off_beacons, off_zones;
#ifdef HALO_IMPORT
    uint32_t teleporters, off_teleporters, off_oddball, ladders, off_ladders;
    uint32_t race_checkpoints, off_race_checkpoints, race_vehicles, off_race_vehicles;
    uint32_t source_rules, off_pc_rules;
    uint32_t jumps, off_jumps;
#endif
} arena_head;

typedef struct {
    fx       lo[3], hi[3];
    uint32_t kind;
} solid;

typedef struct { fx x, y, z; uint16_t yaw; uint8_t team, pad; } spawn_point;
typedef struct { fx x, y, z; uint32_t kind; } item_point;
typedef struct { fx x, y, z; uint16_t yaw; uint8_t kind, team; } vehicle_point;
typedef struct { fx x, y, z; uint32_t team; } beacon_point;
typedef struct { fx x, y, z; } nav_point;
#ifdef HALO_IMPORT
typedef struct { fx x, y, z, bottom, top; uint16_t first, count; } zone_point;
typedef struct { nav_point from, to; uint16_t turn, pad; } teleporter;
typedef struct {
    nav_point entry, landing, centre;
    fx nx, nz, half_width, top;
    uint16_t nav_from, nav_to;
} ladder_point;
typedef struct { uint16_t from, to; fx takeoff; } jump_edge;
#else
typedef struct { fx x, y, z; } zone_point;
#endif

typedef struct {
    const arena_head    *head;
    vbe_level            level;
    const solid         *solids;
    const uint16_t      *grid_index;
    const uint16_t      *grid_list;
    const nav_point     *nav;
    const uint8_t       *hops;
    const spawn_point   *spawns;
    const item_point    *items;
    const vehicle_point *vehicle_points;
    const beacon_point  *beacon_points;
    const zone_point    *zones;
#ifdef HALO_IMPORT
    fx death_floor;
    const nav_point *hill_vertices;
    const teleporter *teleporters;
    const nav_point *oddball_spawn;
    const ladder_point *ladders;
    const jump_edge *jumps;
    const nav_point *race_checkpoints;
    const vehicle_point *race_vehicle_points;
#endif
} arena_view;

typedef struct {
    match_setup setup;
    actor       actors[MAX_ACTORS];
    projectile  proj[MAX_PROJ];
    pickup      pickups[MAX_PICKUPS];
    vehicle     vehicles[MAX_VEHICLES];
    effect      effects[MAX_EFFECTS];
#ifdef HALO_IMPORT
    beacon      beacons[3];
    fx          oddball_vy;
    int8_t      oddball_dropper;
    uint8_t     oddball_drop_lock;
#else
    beacon      beacons[2];
#endif
    int16_t     team_score[2];
    uint8_t     pickup_count, vehicle_count;
    uint8_t     over, winner, zone_owner, zone_index;
    uint16_t    zone_timer, zone_move;
    uint32_t    tick, rng;
    uint32_t    shots_fired, shots_hit, sfx_flags;
#ifdef HALO_IMPORT
    uint32_t    player_shots;
    uint8_t     player_projectile, player_plasma_sticks;
    uint8_t     hill_ticks[2];
    uint32_t    race_visited[MAX_ACTORS];
    uint8_t     race_start[MAX_ACTORS], race_inside[MAX_ACTORS], rally_target;
    uint8_t     last_death_victim;
    int8_t      last_death_attacker;
    uint32_t    last_death_tick;
    uint32_t    last_enemy_kill[MAX_ACTORS];
    uint8_t     multi_kills[MAX_ACTORS], killing_spree[MAX_ACTORS];
#endif
} game_state;

extern game_state game;
extern arena_view arena;

static inline int game_allies(const actor *a, const actor *b)
{
#ifdef HALO_IMPORT
    if (game.setup.free_for_all) return a == b;
#endif
    return a->team == b->team;
}

/* Sound events raised by the simulation, played by the audio layer. */
enum {
    SFX_SHOT = 1, SFX_HEAVY = 2, SFX_BOOM = 4, SFX_PICKUP = 8, SFX_HURT = 16,
    SFX_DEATH = 32, SFX_EMPTY = 64, SFX_RELOAD = 128, SFX_MOVE = 256, SFX_SELECT = 512,
    SFX_BACK = 1024, SFX_ERROR = 2048, SFX_ENERGY = 4096,
    SFX_SOURCE_PISTOL = 8192, SFX_SOURCE_RIFLE = 16384, SFX_MELEE = 32768
};

/* fixmath.c */
int32_t  fx_atan2(fx y, fx x);
fx       fx_dist2d(fx dx, fx dz);
fx       fx_dist3d(fx dx, fx dy, fx dz);
uint32_t game_rand(void);

static inline fx fx_ratio(fx num, fx den)
{
    uint32_t n = (uint32_t)num, d = (uint32_t)den;
    fx result;

    if (num <= 0) return 0;
    if (n >= d || d == 0) return FX_ONE;
    if (n < 0x10000u) return (fx)((n << 16) / d);
    if (n < 0x01000000u) {
        uint32_t ds = d >> 8;
        result = ds ? (fx)((n << 8) / ds) : FX_ONE;
    } else {
        uint32_t ds = d >> 16;
        result = ds ? (fx)(n / ds) : FX_ONE;
    }
    return result > FX_ONE ? FX_ONE : result;
}

/* world.c */
int      world_load(int index);
int      world_arena_count(void);
const char *world_arena_title(int index);
#ifdef HALO_IMPORT
int      world_has_vehicles(int index, int rule);
int      world_has_edition_vehicles(int index, int rule, int source_rules);
int      world_has_vehicle_selection(int index, int rule, int source_rules, int selection);
int      world_supports_pc_rules(int index);
int      world_default_source_rules(int index);
void     world_set_source_rules(int index, int source_rules);
int      world_supports_rule(int index, int rule);
unsigned world_vehicle_mode(int rule);
int      world_in_hill(const zone_point *hill, const actor *a);
fx       world_nav_jump(unsigned from, unsigned to);
#endif
fx       world_ground(fx x, fx z, fx feet);
int      world_blocked(fx x, fx y, fx z, fx radius, fx height);
int      world_ray(const fx from[3], const fx to[3], int32_t *t16);
#ifdef HALO_IMPORT
int      world_weapon_ray(const fx from[3], const fx to[3], int32_t *t16);
#endif
void     world_move(fx *x, fx *y, fx *z, fx *vx, fx *vy, fx *vz, fx radius, fx height,
                    uint8_t *on_ground);

#ifdef HALO_IMPORT
void halo_weapon_sound(int weapon, int action);
void halo_weapon_fire(int owner, int weapon);
void halo_fire_sound(int owner, unsigned wave, fx x, fx y, fx z);
void halo_world_sound(unsigned wave, fx x, fx y, fx z, int kind);
void halo_projectile_sound(int type, int material, fx x, fx y, fx z);
void halo_queue_sound(unsigned wave);
void halo_audio_loop_sound(unsigned cue);
void halo_audio_stop_sound(unsigned cue);
void halo_feedback_sound(unsigned wave);
void halo_announce(unsigned wave);
void halo_flame_audio(int owner);
void halo_flame_stop(void);
void halo_engine_update(int active);
enum { HALO_SOUND_FIRE, HALO_SOUND_RELOAD, HALO_SOUND_MELEE, HALO_SOUND_VENT };
enum { HALO_WORLD_IMPACT, HALO_WORLD_FIRE, HALO_WORLD_BLAST };
enum { HALO_SOUND_ARMOR = HALO_MAT_COUNT, HALO_SOUND_SHIELD };
#define HALO_SOUND_TURRET HALO_IMPACT_TYPES
#define HALO_SOUND_CHARGED (HALO_SOUND_TURRET + 1)
extern const vbe_sprite halo_projectile_sprites[];
extern const vbe_sprite halo_turret_sprites[];
extern const vbe_sprite halo_warthog_sprites[];
extern const vbe_sprite halo_ghost_sprites[];
extern const int8_t halo_ghost_anchors[][2];
extern const vbe_sprite halo_banshee_sprites[];
extern const int8_t halo_banshee_anchors[][2];
extern const vbe_sprite halo_scorpion_sprites[];
extern const int8_t halo_scorpion_anchors[][2];
extern const vbe_sprite halo_tank_projectiles[2];
#endif

/* sim.c */
void     sim_start(const match_setup *setup);
void     sim_tick(const actor_cmd *cmds);
void     sim_spawn(int index);
void     sim_damage(int victim, int attacker, int amount, int shield_pct);
void     sim_effect(fx x, fx y, fx z, int kind);
#ifdef HALO_IMPORT
void     sim_effect_owned(int kind, fx x, fx y, fx z, int owner, uint8_t flags);
#endif
void     sim_hitscan(int shooter, const fx from[3], const fx aim[3], const weapon_def *w,
                     int attacker);
void     sim_launch(int owner, int kind, const fx from[3], const fx dir[3], fx speed, int damage,
                    fx splash, int life);

/* bots.c */
void     bot_think(int index, actor_cmd *cmd);
#ifdef HALO_IMPORT
const nav_point *race_target(int index);
#endif

/* vehicle.c */
void     vehicle_setup(void);
void     vehicle_tick(const actor_cmd *cmds);
int      vehicle_try_enter(int index);
void     vehicle_leave(int index);
void     vehicle_damage(int index, int amount, int attacker);
#ifdef HALO_IMPORT
void     vehicle_switch_seat(int index);
void     vehicle_passenger_eye(const actor *a, fx at[3]);
void     vehicle_rider_position(const actor *a, fx at[3]);
void     vehicle_tank_pivot(const vehicle *v, fx at[3]);
fx       vehicle_top_speed(const vehicle *v);
int      vehicle_sight(const actor *a, fx from[3], fx dir[3]);
int      vehicle_has_personal_weapon(const actor *a);
#endif

/* view.c */
void     view_draw(int player, uint32_t *left, uint32_t *right);
#ifdef HALO_IMPORT
void     view_capture_actor_shots(void);
void     view_clear_actor_shots(void);
#endif

/* hud.c */
void     hud_text(uint32_t *fb, int x, int y, const char *text, int shade);
void     hud_number(uint32_t *fb, int x, int y, int value, int shade);
void     hud_rect(uint32_t *fb, int x, int y, int w, int h, int shade);
#ifdef HALO_COOPERATIVE_RENDER
void hud_draw_local_frame(int player, uint32_t *left, uint32_t *right, int depth,
                          int visor_depth, int flash, int scores, int wheel, int wedge);
#endif
void     hud_draw(int player, uint32_t *fb, int weapon_depth, int visor_depth, int charge_flash);
void     hud_wheel(uint32_t *fb, int selected, int sandbox);
void     hud_scores(uint32_t *fb, int player, int depth);
#ifdef HALO_IMPORT
typedef struct {
    fx range;
    uint8_t min_zoom, max_zoom;
} halo_reticle_tuning;
extern const halo_reticle_tuning halo_reticle_tunings[];
extern uint8_t halo_hud_targeted;
extern int16_t halo_vehicle_sight_x, halo_vehicle_sight_y;
const char *hud_player_name(int index);
int hud_player_score(const actor *a);
int hud_player_place(const actor *a);
void hud_tracker_reset(void);
void hud_tracker_tick(int player);
#endif

/* audio.c */
void     audio_init(void);
void     audio_tick(uint32_t events);
void     audio_music(int on);

/* menu.c */
typedef struct {
    uint8_t sensitivity, invert, aim_assist, stereo, quality, sidearm_auto, music;
    char    name[8];
} player_profile;

extern player_profile profile;
#ifdef HALO_IMPORT
enum { HALO_PROFILE_NAME_BYTES = sizeof profile.name };
int      menu_valid_profile_name(const char *name);
const char *link_peer_name(void);
enum { VIDEO_FAST_WORLD = 1, VIDEO_HIDE_RING = 2, VIDEO_DURING_DRAW_SIM = 4 };
enum { MENU_STAY, MENU_RESUME, MENU_LEAVE, MENU_REMATCH };
void     menu_pause_begin(void);
int      menu_pause_tick(uint32_t pressed);
void     menu_pause_draw(uint32_t *fb, int shift);
int      menu_result_tick(uint32_t pressed, int linked, int lost);
void     menu_result_draw(uint32_t *fb, int player, int linked, int lost, int ready, int shift);
void     menu_waypoint(uint32_t *fb, unsigned kind, int x, int y);
void     menu_damage_arrow(uint32_t *fb, unsigned direction, int shift);
#endif

void     menu_init(void);
int      menu_tick(uint32_t pad, match_setup *setup);
void     menu_draw(uint32_t *left, uint32_t *right);
void     menu_results(uint32_t pad);
void     menu_link_status(int status);

/* link.c */
int      link_active(void);
int      link_player(void);
void     link_setup(int host);
int      link_handshake(match_setup *setup);
int      link_exchange(const actor_cmd *mine, actor_cmd *theirs);
void     link_stop(void);

/* art.c, generated */
extern const vbe_sprite art_trooper[];   /* [pose * 5 + view] */
extern const vbe_sprite art_items[];
extern const vbe_sprite art_effects[];
extern const vbe_sprite art_vehicles[];  /* [kind * 5 + view] */
extern const uint8_t    art_font[];      /* 5 columns per glyph, from ' ' */
extern const uint32_t  *const art_guns[];
#ifdef HALO_IMPORT
typedef struct {
    const char *title;
    const uint8_t *card;
    const char *pack;
    int8_t arena;
    uint8_t pc;
} halo_menu_map;

typedef struct {
    uint8_t x, y;
    const uint8_t *bitmap[2];
} halo_main_item;

extern const halo_menu_map halo_menu_maps[];
extern const unsigned halo_menu_map_count;
uint32_t halo_menu_probe(void);
extern const uint8_t *const halo_menu_backgrounds[];
extern const unsigned halo_menu_animation_frames;
extern const uint8_t *const halo_menu_headers[];
extern const uint8_t *const halo_rule_icons[];
extern const halo_main_item halo_main_items[];
extern const uint8_t *const halo_pause_panel;
extern const uint8_t *const halo_carnage_panel;
extern const uint8_t *const halo_credit_name;
extern const uint8_t *const halo_keyboard_panel;
extern const char halo_keyboard_keys[];
extern const uint8_t *const halo_waypoints[];
extern const uint8_t *const halo_damage_arrows[];
extern const uint32_t halo_plate_words[];
extern const uint32_t *const halo_throw_poses[];
extern const vbe_sprite halo_trooper_throw[];
extern const uint32_t *const halo_carried_flags[];
extern const uint32_t *const halo_carried_ball[];
extern const vbe_sprite halo_flag_sprites[];
extern const vbe_sprite halo_ball_sprite;
extern const int halo_ball_melee_damage;
extern const vbe_sprite halo_hill_marker;
extern const uint16_t halo_gun_columns[];
extern const uint32_t halo_gun_pixel_words[];
extern const uint32_t *const halo_ar_digits[2][2][10];
extern const uint32_t *const halo_ar_arrows[2][8];
extern const uint32_t *const halo_pp_charge_poses[2];
extern const uint32_t *const halo_pp_release_poses[4];
extern const uint32_t *const halo_flame_muzzle[4];
extern const uint32_t *const halo_energy_gauges[9][5];
extern const vbe_sprite art_trooper_death[];
typedef struct {
    const vbe_sprite *frames;
    uint8_t count, frame_ticks, size_quarters;
} halo_fx_anim;
extern const halo_fx_anim halo_effects[];
extern const uint8_t halo_shield_noise[64];
typedef struct {
    uint16_t x0, y0, w, h;
    const uint8_t *bits;
} halo_arm_mask;
extern const halo_arm_mask * const halo_fp_arm_masks[WEAPON_COUNT][2];
extern const fx halo_eye_half;
extern uint32_t halo_drawn_poses;
extern halo_tracer halo_tracers[MAX_TRACERS];
extern uint8_t halo_streak_kind;
extern uint8_t halo_streak_ticks;
extern uint8_t halo_target_shield;
extern uint8_t halo_target_health;
extern uint8_t halo_target_over;
void sim_tracer(const fx from[3], const fx to[3], uint8_t kind, uint8_t max_age);
#endif

#endif
