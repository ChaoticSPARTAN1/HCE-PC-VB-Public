/* The frame loop, shared by the ROM and the PC test build. */
#include "game.h"

#ifdef __v810__
static const char rom_info[32] __attribute__((section(".rominfo"), used)) =
#ifdef HALO_IMPORT
    "HALO VB BATTLE CREEK\0\0\0\0\0" "00" "HVB1" "\x01";
#else
    "IRONLIGHT           \0\0\0\0\0" "00" "IRLT" "\x01";
#endif
#endif

enum { MODE_MENU, MODE_MATCH, MODE_PAUSE, MODE_OVER };
enum { CLOCK_HZ = 10000, TICK_INTERVAL = CLOCK_HZ / TICK_HZ, MAX_TICK_DEBT = CLOCK_HZ };

#ifdef HALO_IMPORT
/* Under the 16-bit input-clock half range; at most 62 fixed ticks. */
enum { LOCAL_CATCHUP_LIMIT = 5 * CLOCK_HZ / 2, LOCAL_CLOCK_STALL = 3 * CLOCK_HZ };
#endif

static uint8_t mode;
#ifdef HALO_COOPERATIVE_RENDER
static uint8_t pause_trigger_released;
#endif
static uint8_t wheel_open, wheel_choice, select_held, wheel_moved, wheel_swallow;
static uint8_t wheel_dpad_latch, melee_lock, b_swallow, b_defer;
#ifndef HALO_IMPORT
static uint16_t over_wait;
#endif
static uint16_t held_buttons;
static uint8_t crouch_on, scores_held;
static uint32_t pad_last;
static uint32_t last_tick_time;
static uint32_t tick_debt;
static uint8_t link_waiting, link_pending, link_lost, link_rendered_valid;
static uint32_t link_rendered_tick;
static actor_cmd link_cmd;
#ifdef HALO_IMPORT
static int charge_flash_pending;
static int flash_weapon_pending = -1;
static int recoil_weapon_pending = -1;
static uint8_t pause_action;
static uint8_t result_ready, result_leave;

static void stop_match_audio_loops(void)
{
    halo_flame_stop();
    halo_engine_update(0);
    halo_audio_stop_sound(HALO_WAVE_PLASMA_PISTOL_CHARGE_START);
    halo_audio_stop_sound(HALO_WAVE_PLASMA_PISTOL_CHARGE);
}
#endif

static void wheel_reset(void);

static void enter_pause(void)
{
    mode = MODE_PAUSE;
    wheel_reset();
    b_defer = 0;
#ifdef HALO_COOPERATIVE_RENDER
    if (!link_active())
        pause_trigger_released = (game.actors[0].last_buttons & CMD_FIRE) && !(pad_last & PAD_R);
#endif
#ifdef HALO_IMPORT
    stop_match_audio_loops();
    menu_pause_begin();
    pause_action = MENU_STAY;
#endif
}

/* Reads the wheel's direction from the left pad, clockwise from up. */
static int wheel_direction(uint32_t pad)
{
    int up = (pad & PAD_LU) != 0, down = (pad & PAD_LD) != 0;
    int left = (pad & PAD_LL) != 0, right = (pad & PAD_LR) != 0;

    if (up && right) return 1;
    if (down && right) return 3;
    if (down && left) return 5;
    if (up && left) return 7;
    if (up) return 0;
    if (right) return 2;
    if (down) return 4;
    if (left) return 6;
    return -1;
}

/* Runs a wedge. Returns the command it needs, if any. */
static uint16_t wheel_run(int choice)
{
    switch (choice) {
    case 0: return CMD_ZOOM;
    case 1: return CMD_GTYPE;
    case 2: return CMD_LIGHT;
    case 3: crouch_on ^= 1; return 0;
    case 5: return CMD_RELOAD_WEAPON;
    case 6: return CMD_MELEE;
    case 7:
        if (game.setup.sandbox) {
            return CMD_NEXTGUN;
        }
        if (link_active()) return CMD_LINK_PAUSE;
        enter_pause();
        return 0;
    default: return 0;   /* 4, the scoreboard, is a peek: releasing it does nothing */
    }
}

static void wheel_reset(void)
{
    wheel_open = 0;
    wheel_moved = 0;
    wheel_swallow = 0;
    wheel_dpad_latch = 0;
    wheel_choice = 8;
    scores_held = 0;
    select_held = 0;
}

/* Turns the controller into this tick's command, including the quick wheel. */
void input_command(uint32_t pad, actor_cmd *cmd)
{
    uint32_t pressed = pad & ~pad_last;
    uint32_t released = pad_last & ~pad;
    uint32_t dpad_mask = PAD_LU | PAD_LD | PAD_LL | PAD_LR;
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

        if (pressed & PAD_SELECT) {
            /* Ignore pre-held movement D-pad on tap so Select still swaps weapons/seats. */
            wheel_dpad_latch = ((pad & ~pressed) & dpad_mask) != 0;
        }
        if (wheel_dpad_latch && ((pressed & dpad_mask) || !(pad & dpad_mask))) {
            wheel_dpad_latch = 0;
        }
        if (select_held < 255) {
            select_held++;
        }
        if (select_held >= WHEEL_OPEN_TICKS) {
            wheel_open = 1;
        }
        if (select_held >= WHEEL_TAP_TICKS) {
            wheel_dpad_latch = 0;
        }
        if (dir >= 0 && !wheel_dpad_latch) {
            wheel_choice = (uint8_t)dir;   /* pointing opens it at once */
            wheel_moved = 1;
            wheel_open = 1;
        }
        scores_held = wheel_open && wheel_choice == 4;
        if (wheel_open && pressed & PAD_START) {
            if (link_active()) buttons |= CMD_LINK_PAUSE;
            else enter_pause();
            wheel_swallow = 1;
            pressed &= ~(uint32_t)PAD_START;
        } else if (wheel_open && pressed & PAD_B && wheel_choice < 8) {
            buttons |= wheel_run(wheel_choice);
            wheel_swallow = 1;
            b_swallow = 1;
            b_defer = 0;
        }
    } else if (released & PAD_SELECT) {
        if (!wheel_moved && select_held < WHEEL_TAP_TICKS) {
            buttons |= CMD_SWAP;
        } else if (wheel_choice < 8) {
            buttons |= wheel_run(wheel_choice);
        }
        wheel_reset();
    }
    if (!wheel_open) {
        if (pad & PAD_LU) cmd->forward = 1;
        if (pad & PAD_LD) cmd->forward = -1;
        if (pad & PAD_LR) cmd->strafe = 1;
        if (pad & PAD_LL) cmd->strafe = -1;
    }
    if (pad & PAD_RR) cmd->turn = (int8_t)sens;
    if (pad & PAD_RL) cmd->turn = (int8_t)-sens;
    if (pad & PAD_RU) cmd->look = (int8_t)(profile.invert ? -sens : sens);
    if (pad & PAD_RD) cmd->look = (int8_t)(profile.invert ? sens : -sens);
    if (pad & PAD_R) buttons |= CMD_FIRE;
    if (pad & PAD_L) buttons |= CMD_GRENADE;
    if (b_swallow && !(pad & PAD_B)) {
        b_swallow = 0;
    }
    if ((pad & (PAD_A | PAD_B)) == (PAD_A | PAD_B)) {
        buttons |= CMD_MELEE;
        melee_lock = 1;
        b_defer = 0;
    } else if (melee_lock) {
        /* Suppress single-button edges until both A and B release after melee chord. */
        if (!(pad & (PAD_A | PAD_B))) {
            melee_lock = 0;
        }
    } else {
        if (pad & PAD_A) {
            buttons |= CMD_JUMP;
            b_defer = 0;
        }
        if (!b_swallow && !(pad & PAD_SELECT)) {
            if (b_defer) {
                /* Previous tick saw solo B; A did not join -> emit Reload/Interact now. */
                buttons |= CMD_RELOAD;
                b_defer = 0;
            } else if (pressed & PAD_B) {
                /* 1-tick chord grace window so B-before-A melee never triggers Reload/Exit. */
                b_defer = 1;
            } else if (pad & PAD_B) {
                buttons |= CMD_RELOAD;
            }
        } else {
            b_defer = 0;
        }
    }
    if (crouch_on) {
        const actor *me = &game.actors[link_player()];

        if ((buttons & CMD_JUMP) || !me->alive || me->vehicle >= 0) {
            crouch_on = 0;
        } else {
            buttons |= CMD_CROUCH;
        }
    }
    if (pressed & PAD_START) {
        if (link_active()) buttons |= CMD_LINK_PAUSE;
        else enter_pause();
    }
    cmd->buttons = buttons;
    held_buttons = buttons;
}

#ifdef HALO_IMPORT
/* An unknown/discarded prefix must not synthesize a press or a charged release.
 * Existing committed reloads, cooldowns, projectiles and throws remain intact. */
static void local_input_rebase(uint32_t pad, unsigned history_flags)
{
    actor *me = &game.actors[0];
    uint16_t buttons = 0;

    pad_last = pad;
    melee_lock = b_swallow = b_defer = 0;
    if (history_flags & 2u) {
        wheel_reset();
        wheel_swallow = (pad & PAD_SELECT) != 0;
    }
    if (pad & PAD_R) buttons |= CMD_FIRE;
    if (pad & PAD_L) buttons |= CMD_GRENADE;
    if ((pad & (PAD_A | PAD_B)) == (PAD_A | PAD_B)) buttons |= CMD_MELEE;
    else {
        if (pad & PAD_A) buttons |= CMD_JUMP;
        if (pad & PAD_B && !(pad & PAD_SELECT)) buttons |= CMD_RELOAD;
    }
    if (crouch_on) buttons |= CMD_CROUCH;
    me->last_buttons = held_buttons = buttons;
    if (history_flags & 1u) me->charge = me->charge_release = 0;
}
#endif

#ifdef HALO_COOPERATIVE_RENDER
static int run_match_tick(const actor_cmd *cmds)
{
    uint32_t shots = game.player_shots;

    sim_tick(cmds);
    view_capture_actor_shots();
    hud_tracker_tick(link_player());
    halo_engine_update(!game.over);
    if (game.player_shots != shots) {
        const actor *me = &game.actors[link_player()];

        if (game.player_projectile == PROJ_OVERCHARGE) charge_flash_pending = 1;
        else if (me->vehicle < 0 || vehicle_has_personal_weapon(me))
            flash_weapon_pending = me->weapon[me->slot];
    }
    audio_tick(game.sfx_flags);
    game.sfx_flags = 0;
    if (!game.over) return 1;
    mode = MODE_OVER;
    stop_match_audio_loops();
    halo_announce(HALO_WAVE_GAME_OVER);
    tick_debt = 0;
    return 0;
}

static uint8_t coop_frame_pending;
volatile uint32_t coop_presented_tick, coop_render_tick_count, coop_last_tick_delay;
volatile uint32_t coop_render_start_tick, coop_audio_schedule_clock, coop_max_tick_delay;
volatile uint32_t coop_skip; /* Test control for a same-source no-pump comparison. */

static void local_render_checkpoint(void)
{
    actor_cmd cmds[MAX_ACTORS] = {{0}};
    extern volatile uint32_t halo_audio_events;
    uint32_t now, elapsed, due, pad, audio;

    if (mode != MODE_MATCH) return;
    now = plat_ticks();
    elapsed = (now - last_tick_time) & 0xffffu;
    if (elapsed + tick_debt < TICK_INTERVAL ||
        elapsed + tick_debt > LOCAL_CATCHUP_LIMIT || plat_pad_history_lost()) return;
    pad = plat_pad();
    if (plat_pad_history_lost()) return;
    tick_debt += elapsed - TICK_INTERVAL;
    last_tick_time = now;
    due = now - tick_debt;
    input_command(plat_pad_tick(due, pad), &cmds[0]);
    if (mode != MODE_MATCH) {
        tick_debt = 0;
        return;
    }
    coop_last_tick_delay = (plat_ticks() - due) & 0xffffu;
    if (coop_last_tick_delay > coop_max_tick_delay) coop_max_tick_delay = coop_last_tick_delay;
    ++coop_render_tick_count;
    audio = halo_audio_events;
    run_match_tick(cmds);
    if (halo_audio_events != audio) coop_audio_schedule_clock = plat_ticks();
}
#endif

static void draw_match(void)
{
    uint32_t *left = plat_left();
    uint32_t *right = plat_right();
    int player = link_player();
    int depth = profile.stereo ? 2 : 0;
#ifdef HALO_IMPORT
    int visor_depth = profile.stereo ? 5 : 0;
    const actor *me = &game.actors[player];
    int weapon = me->weapon[me->slot];
    int charge_flash = 0;

    if (charge_flash_pending) charge_flash = HALO_PRESENT_CHARGED;
    else if (weapon >= 0 && flash_weapon_pending == weapon) charge_flash = HALO_PRESENT_FIRE;
    else if (weapon >= 0 && recoil_weapon_pending == weapon) charge_flash = HALO_PRESENT_RECOIL;
    recoil_weapon_pending = charge_flash == HALO_PRESENT_FIRE ? weapon : -1;
    charge_flash_pending = 0;
    flash_weapon_pending = -1;
#else
    int visor_depth = depth;
    int charge_flash = 0;
#endif

    plat_wait_clear();
#ifdef HALO_COOPERATIVE_RENDER
    if (mode == MODE_MATCH && !link_active() && (profile.quality & VIDEO_DURING_DRAW_SIM)) {
        coop_render_start_tick = game.tick;
        coop_frame_pending = 1;
        if (!coop_skip) vbe_set_render_checkpoint(local_render_checkpoint);
        hud_draw_local_frame(player, left, right, depth, visor_depth, charge_flash,
                             scores_held, wheel_open, wheel_choice);
        vbe_set_render_checkpoint(0);
        return;
    }
#endif
    if (!profile.stereo) {
        view_draw(player, left, 0);
        hud_draw(player, left, 0, 0, charge_flash);
#ifdef HALO_IMPORT
        if (scores_held && mode == MODE_MATCH) {
            hud_scores(left, player, 0);
        } else
#endif
        if (wheel_open) {
            hud_wheel(left, wheel_choice, game.setup.sandbox);
        }
#ifndef HALO_IMPORT
        if (scores_held || mode == MODE_OVER) {
            hud_scores(left, player, 0);
        }
#endif
        if (mode == MODE_PAUSE) {
#ifdef HALO_IMPORT
            menu_pause_draw(left, 0);
#else
            hud_text(left, 174, 92, "PAUSED", 3);
#endif
        }
#ifndef HALO_IMPORT
        if (mode == MODE_OVER) {
            const char *text = link_lost ? "LINK LOST" :
                game.winner == game.actors[player].team ? "YOU WIN" : "YOU LOSE";
            hud_text(left, 171, 40, text, 3);
            if (link_lost) hud_text(left, 144, 55, "B BACK TO LOBBY", 2);
        }
#endif
        plat_copy_fb(right, left);
        return;
    }
    view_draw(player, left, right);
    hud_draw(player, left, depth, visor_depth, charge_flash);
    hud_draw(player, right, -depth, -visor_depth, charge_flash);
#ifdef HALO_IMPORT
    if (scores_held && mode == MODE_MATCH) {
        hud_scores(left, player, visor_depth);
        hud_scores(right, player, -visor_depth);
    } else
#endif
    if (wheel_open) {
        hud_wheel(left, wheel_choice, game.setup.sandbox);
        hud_wheel(right, wheel_choice, game.setup.sandbox);
    }
#ifndef HALO_IMPORT
    if (scores_held || mode == MODE_OVER) {
        hud_scores(left, player, 0);
        hud_scores(right, player, 0);
    }
#endif
    if (mode == MODE_PAUSE) {
#ifdef HALO_IMPORT
        menu_pause_draw(left, profile.stereo ? 3 : 0);
        menu_pause_draw(right, profile.stereo ? -3 : 0);
#else
        hud_text(left, 174, 92, "PAUSED", 3);
        hud_text(right, 174, 92, "PAUSED", 3);
#endif
    }
#ifndef HALO_IMPORT
    if (mode == MODE_OVER) {
        const char *text = link_lost ? "LINK LOST" :
            game.winner == game.actors[player].team ? "YOU WIN" : "YOU LOSE";

        hud_text(left, 171, 40, text, 3);
        hud_text(right, 171, 40, text, 3);
        if (link_lost) {
            hud_text(left, 144, 55, "B BACK TO LOBBY", 2);
            hud_text(right, 144, 55, "B BACK TO LOBBY", 2);
        }
    }
#endif
}

static void present_frame(uint32_t start, uint32_t render_start)
{
    uint32_t end, total, render, bucket;

#ifdef HALO_PIPELINED_FLIP
    extern volatile uint32_t halo_flip_metadata_ticks;
    uint32_t metadata_start = plat_ticks();
    plat_flip_begin();
#else
    plat_flip();
    end = plat_ticks();
    status_block.frames++;
#endif
    status_block.sim_ticks = (render_start - start) & 0xFFFFu;
    status_block.mode = mode;
    status_block.arena = game.setup.arena;
#ifdef HALO_IMPORT
    extern volatile uint32_t halo_audio_events, halo_last_wave;
    status_block.extra[6] = halo_audio_events;
    status_block.extra[7] = halo_last_wave;
    if (mode == MODE_MENU) {
        status_block.extra[12] = halo_menu_probe();
    }
    if (mode == MODE_MATCH) {
        int local = link_player();
        const actor *player = &game.actors[local];
        uint32_t teams = 0;
        uint32_t projectiles = 0, grenade_fx = 0;
        int i;

        for (i = 0; i < MAX_ACTORS; ++i) {
            if (game.actors[i].team < 2) teams += 1u << (game.actors[i].team * 8);
        }
        status_block.extra[0] = teams;

        status_block.extra[1] = (uint32_t)player->x;
        status_block.extra[2] = (uint32_t)player->y;
        status_block.extra[3] = (uint32_t)player->z;
        status_block.extra[4] = player->clip[player->slot] |
            ((uint32_t)(uint8_t)player->weapon[player->slot] << 16) |
            ((uint32_t)(player->alive != 0) << 31);
        status_block.extra[5] = game.tick;
        status_block.extra[8] = (uint32_t)player->yaw16;
        status_block.extra[9] = (uint32_t)player->pitch16;
        status_block.extra[10] = halo_drawn_poses;
        for (i = 0; i < MAX_PROJ; ++i) {
            const projectile *p = &game.proj[i];

            if (p->owner == local && p->kind == PROJ_FRAG) ++projectiles;
        }
        for (i = 0; i < MAX_EFFECTS; ++i) {
            const effect *e = &game.effects[i];

            if (e->age && e->kind == HALO_FRAG_FX) {
                grenade_fx |= 1u << ((e->age - 1) / halo_effects[HALO_FRAG_FX].frame_ticks);
            }
        }
        status_block.extra[11] = player->grenades[0] | (projectiles << 8);
        status_block.extra[12] = grenade_fx;
        status_block.extra[13] = player->reserve[player->slot] | ((uint32_t)player->heat[player->slot] << 16);
        status_block.extra[14] = player->charge | ((uint32_t)player->heat_lock[player->slot] << 16);
        status_block.extra[15] = game.player_shots;
        status_block.extra[16] = game.player_projectile | ((uint32_t)player->gren_type << 8) |
                                 ((uint32_t)player->grenades[1] << 16);
        status_block.extra[17] = player->zoom | ((uint32_t)game.player_plasma_sticks << 8);
        status_block.extra[18] = local | ((uint32_t)link_active() << 8);
    }
#endif
#ifdef HALO_PIPELINED_FLIP
    halo_flip_metadata_ticks = (plat_ticks() - metadata_start) & 0xffffu;
    plat_flip_finish();
    end = plat_ticks();
#endif
    total = (end - start) & 0xFFFFu;
    render = (end - render_start) & 0xFFFFu;
#ifdef HALO_COOPERATIVE_RENDER
    if (coop_frame_pending) {
        coop_presented_tick = coop_render_start_tick;
        coop_frame_pending = 0;
    }
#endif
    bucket = total / 100;
    status_block.last_ticks = total;
    status_block.render_ticks = render;
#ifdef HALO_PIPELINED_FLIP
    status_block.frames++;
#endif
    if (status_block.frames > 8 && total > status_block.worst_ticks) {
        status_block.worst_ticks = total;
    }
    status_block.hist[bucket > 15 ? 15 : bucket]++;
}

static void start_match(const match_setup *setup, uint32_t pad)
{
    sim_start(setup);
#ifdef HALO_IMPORT
    hud_tracker_reset();
    view_clear_actor_shots();
#endif
    mode = MODE_MATCH;
    pad_last = pad;
    link_pending = link_lost = link_rendered_valid = 0;
    melee_lock = b_swallow = b_defer = 0;
    wheel_reset();
    crouch_on = 0;
    audio_music(0);
#ifdef HALO_IMPORT
    charge_flash_pending = 0;
    flash_weapon_pending = -1;
    recoil_weapon_pending = -1;
    pause_action = MENU_STAY;
    result_ready = result_leave = 0;
    if (setup->rule == RULE_SLAYER && !setup->sandbox) {
#ifdef HALO_WAVE_SLAYER
        halo_announce(setup->free_for_all ? HALO_WAVE_SLAYER : HALO_WAVE_TEAM_SLAYER);
#else
        halo_announce(HALO_WAVE_TEAM_SLAYER);
#endif
        audio_tick(0);
    }
    if (setup->rule == RULE_BEACON || setup->rule == RULE_ZONE) {
        halo_queue_sound(setup->rule == RULE_BEACON ? HALO_WAVE_CTF_START : HALO_WAVE_KING_START);
        audio_tick(0);
    }
#ifdef HALO_WAVE_RACE_START
    if (setup->rule == RULE_RACE) {
        halo_queue_sound(HALO_WAVE_RACE_START);
        audio_tick(0);
    }
#endif
#endif
    last_tick_time = plat_ticks();
    tick_debt = 0;
}

static void return_to_menu(uint32_t pad)
{
    link_stop();
    mode = MODE_MENU;
    menu_results(pad);
    if (link_lost) menu_link_status(-1);
    audio_music(profile.music);
}

static int linked_commands(uint32_t pad, actor_cmd cmds[MAX_ACTORS])
{
    int local = link_player(), result;

    if (!link_pending) {
        if (mode == MODE_PAUSE) {
#ifdef HALO_IMPORT
            link_cmd = (actor_cmd){0};
            if (pause_action == MENU_RESUME) link_cmd.buttons = CMD_LINK_PAUSE;
            if (pause_action == MENU_LEAVE) link_cmd.buttons = CMD_LINK_QUIT;
            pause_action = MENU_STAY;
#else
            uint32_t pressed = pad & ~pad_last;
            link_cmd = (actor_cmd){0};
            pad_last = pad;
            if (pressed & (PAD_START | PAD_A)) link_cmd.buttons = CMD_LINK_PAUSE;
            if (pressed & PAD_B) link_cmd.buttons = CMD_LINK_QUIT;
#endif
        } else {
            input_command(pad, &link_cmd);
        }
        link_pending = 1;
    }
    result = link_exchange(&link_cmd, &cmds[local ^ 1]);
    if (result == 1) {
        cmds[local] = link_cmd;
        link_pending = 0;
    }
    return result;
}

#ifdef HALO_IMPORT
static void linked_results(unsigned action, uint32_t pad, uint32_t now)
{
    actor_cmd peer;
    int result;

    if (action == MENU_REMATCH) result_ready |= 1;
    if (action == MENU_LEAVE) result_leave = 1;
    if (((now - last_tick_time) & 0xFFFFu) < TICK_INTERVAL) return;
    if (!link_pending) {
        link_cmd = (actor_cmd){0};
        if (result_ready & 1) link_cmd.buttons = CMD_LINK_PAUSE;
        if (result_leave) link_cmd.buttons = CMD_LINK_QUIT;
        link_pending = 1;
    }
    result = link_exchange(&link_cmd, &peer);
    if (result == 0) return;
    link_pending = 0;
    last_tick_time = now;
    if (result < 0) {
        link_stop();
        link_lost = 1;
        if (result_leave) return_to_menu(pad);
        return;
    }
    if ((link_cmd.buttons | peer.buttons) & CMD_LINK_QUIT) {
        return_to_menu(pad);
        return;
    }
    if (peer.buttons & CMD_LINK_PAUSE) result_ready |= 2;
    if ((link_cmd.buttons & peer.buttons) & CMD_LINK_PAUSE) {
        match_setup rematch = game.setup;

        /* Each console has the same completed simulation and RNG. */
        rematch.seed = game.rng;
        start_match(&rematch, pad);
    }
}
#endif

#ifdef HALO_COOPERATIVE_RENDER
static int buffer_local_pause(void)
{
    return mode == MODE_PAUSE && !link_active();
}

static void observe_paused_pad(uint32_t pad)
{
    if (pad_last & ~pad & PAD_R) pause_trigger_released = 1;
    pad_last = pad;
}

static int local_pause_input(uint32_t *pad)
{
#ifdef __v810__
    uint32_t event;
    int action = MENU_STAY;

    if (plat_pad_history_lost()) {
        pause_trigger_released = 1;
        *pad = pad_last = plat_pad_resync();
        return MENU_STAY;
    }
    while (action == MENU_STAY && plat_pad_next(&event)) {
        uint32_t pressed = event & ~pad_last;

        observe_paused_pad(event);
        if (pressed) action = menu_pause_tick(pressed);
    }
    return action;
#else
    uint32_t pressed = *pad & ~pad_last;
    observe_paused_pad(*pad);
    return menu_pause_tick(pressed);
#endif
}
#endif

/* Runs one displayed frame. Returns 0 once a test wants to stop. */
void game_frame(void)
{
    uint32_t start = plat_ticks();
#ifdef HALO_IMPORT
    plat_pad_history_mode(!link_active());
#endif
#ifdef HALO_COOPERATIVE_RENDER
    plat_pad_buffer_enable(mode == MODE_MATCH || buffer_local_pause());
#else
    plat_pad_buffer_enable(mode == MODE_MATCH);
#endif
    uint32_t pad = plat_pad();
    uint32_t now = start;
    uint32_t held_pad = pad & pad_last;
    uint32_t render_start;
    static match_setup setup;
    actor_cmd cmds[MAX_ACTORS];
    int i;
    if (mode == MODE_MENU) {
        int result = menu_tick(pad, &setup);

        game.tick++;
        audio_tick(game.sfx_flags);
        game.sfx_flags = 0;
        if (result < 0) {
            link_waiting = 0;
            link_stop();
        } else if (result >= 2) {
            link_setup(result == 2);
            link_waiting = 1;
        } else if (result == 1 && world_load(setup.arena) == 0) {
            start_match(&setup, pad);
        }
        if (link_waiting) {
            int connected = link_handshake(&setup);
            if (connected) {
                link_waiting = 0;
                if (connected > 0 && world_load(setup.arena) == 0) {
                    menu_link_status(0);
                    start_match(&setup, pad);
                } else {
                    link_stop();
                    menu_link_status(-1);
                }
            }
        }
        render_start = plat_ticks();
        plat_wait_clear();
        menu_draw(plat_left(), plat_right());
        present_frame(start, render_start);
        return;
    }
#ifdef HALO_IMPORT
    if (mode == MODE_OVER) {
        int linked = link_active();
        int action = menu_result_tick(pad & ~pad_last, linked, link_lost);

        pad_last = pad;
        audio_tick(0);
        if (linked) {
            linked_results((unsigned)action, pad, now);
            if (mode != MODE_OVER) return;
            linked = link_active();
        } else if (action == MENU_LEAVE) {
            return_to_menu(pad);
            return;
        } else if (action == MENU_REMATCH) {
            match_setup rematch = game.setup;

            rematch.seed = plat_ticks() * 2654435761u + 12345u;
            start_match(&rematch, pad);
            return;
        }
        render_start = plat_ticks();
        plat_wait_clear();
        menu_result_draw(plat_left(), link_player(), linked, link_lost, result_ready, profile.stereo ? 3 : 0);
        menu_result_draw(plat_right(), link_player(), linked, link_lost, result_ready, profile.stereo ? -3 : 0);
        present_frame(start, render_start);
        return;
    }
    if (mode == MODE_PAUSE) {
        int action;
#ifdef HALO_COOPERATIVE_RENDER
        if (buffer_local_pause()) {
            action = local_pause_input(&pad);
#ifndef __v810__
            pad_last = pad;
#endif
        } else
#endif
        {
            action = menu_pause_tick(pad & ~pad_last);
            pad_last = pad;
        }
        if (action != MENU_STAY) pause_action = (uint8_t)action;
        audio_tick(game.sfx_flags);
        game.sfx_flags = 0;
        if (!link_active() && pause_action == MENU_LEAVE) {
            return_to_menu(pad);
            return;
        }
        if (!link_active() && pause_action == MENU_RESUME) {
#ifdef HALO_COOPERATIVE_RENDER
#ifdef __v810__
            uint32_t event;
            while (plat_pad_next(&event)) observe_paused_pad(event);
            if (plat_pad_history_lost()) pause_trigger_released = 1;
#endif
            pad = plat_pad_resync();
            observe_paused_pad(pad);
            /* Preserve already-committed visual release and held charge. */
            if (pause_trigger_released) game.actors[0].charge = 0;
            local_input_rebase(pad, 2);
            now = plat_ticks();
#endif
            mode = MODE_MATCH;
            pause_action = MENU_STAY;
            last_tick_time = now;
            tick_debt = 0;
        }
    }
#else
    if (mode == MODE_OVER && link_lost) {
        if ((pad & PAD_B) && !(pad_last & PAD_B)) {
            return_to_menu(pad);
            return;
        }
        pad_last = pad;
    }
#endif
    /* Preserve ordinary local render debt without an unbounded catch-up loop.
     * Link retains its original one-second budget and controller replay. */
    uint32_t elapsed = (now - last_tick_time) & 0xFFFFu;
    uint32_t limit = MAX_TICK_DEBT;
#ifdef HALO_IMPORT
    int local = mode == MODE_MATCH && !link_active();
    int unknown_history = 0;

    if (local && elapsed <= LOCAL_CLOCK_STALL) limit = LOCAL_CATCHUP_LIMIT;
#endif
    tick_debt += elapsed;
    last_tick_time = now;
#ifdef HALO_IMPORT
    if (local && (elapsed > LOCAL_CLOCK_STALL || plat_pad_history_lost())) {
        /* Missing transitions cannot safely be replayed as a retroactive hold.
         * Advance timers with neutral commands, then adopt current held input. */
        pad = plat_pad_resync();
        unknown_history = 1;
        local_input_rebase(0, 3);
    } else if (link_active() && plat_pad_history_lost()) {
        pad = plat_pad_resync();
    }
#endif
    if (tick_debt > limit) {
        tick_debt = limit;
#ifdef HALO_IMPORT
        if (local && !unknown_history) {
            uint32_t baseline = plat_pad_trim(now, tick_debt);

            local_input_rebase(baseline & 0xffffu, baseline >> 16);
        }
#endif
    }
    while (tick_debt >= TICK_INTERVAL) {
        tick_debt -= TICK_INTERVAL;
        for (i = 0; i < MAX_ACTORS; i++) cmds[i] = (actor_cmd){0};
        if (link_active() && (mode == MODE_MATCH || mode == MODE_PAUSE)) {
            uint32_t tick_pad = mode == MODE_MATCH && !link_pending ?
                plat_pad_tick(now - tick_debt, pad) : pad;
            int result = linked_commands(tick_pad, cmds);
            if (result < 0) {
                link_stop();
                link_lost = 1;
                mode = MODE_OVER;
                pad_last = pad;
#ifdef HALO_IMPORT
                stop_match_audio_loops();
#else
                over_wait = 100;
#endif
                tick_debt = 0;
            }
            /* A pending command has not advanced the shared simulation. */
            if (result == 0) tick_debt += TICK_INTERVAL;
            if (result != 1) break;
            if ((cmds[0].buttons | cmds[1].buttons) & CMD_LINK_QUIT) {
                return_to_menu(pad);
                return;
            }
            if ((cmds[0].buttons | cmds[1].buttons) & CMD_LINK_PAUSE) {
                if (mode == MODE_MATCH) enter_pause();
                else {
                    mode = MODE_MATCH;
#ifdef HALO_IMPORT
                    pause_action = MENU_STAY;
#endif
                }
                tick_debt = 0;
                continue;
            }
            if (mode == MODE_PAUSE) continue;
        } else if (mode == MODE_MATCH) {
            /* A new press arrived after the last sample. Do not apply it
             * to earlier ticks, where a single tap could become a hold. */
            uint32_t fallback = tick_debt >= TICK_INTERVAL ? held_pad : pad;

#ifdef HALO_IMPORT
            if (unknown_history) {
                if (tick_debt < TICK_INTERVAL) {
                    local_input_rebase(pad, 3);
                    input_command(pad, &cmds[0]);
                } else input_command(0, &cmds[0]);
            } else
#endif
            input_command(plat_pad_tick(now - tick_debt, fallback), &cmds[0]);
            if (mode == MODE_PAUSE) {
                tick_debt = 0;
                continue;
            }
        }
#ifdef HALO_COOPERATIVE_RENDER
        if (mode == MODE_MATCH && !run_match_tick(cmds)) return;
#else
        if (mode == MODE_MATCH) {
#ifdef HALO_IMPORT
            uint32_t shots = game.player_shots;
#endif
            sim_tick(cmds);
#ifdef HALO_IMPORT
            view_capture_actor_shots();
            hud_tracker_tick(link_player());
            halo_engine_update(!game.over);
#endif
#ifdef HALO_IMPORT
            if (game.player_shots != shots) {
                const actor *me = &game.actors[link_player()];

                if (game.player_projectile == PROJ_OVERCHARGE) charge_flash_pending = 1;
                else if (me->vehicle < 0 || vehicle_has_personal_weapon(me)) flash_weapon_pending = me->weapon[me->slot];
            }
#endif
            audio_tick(game.sfx_flags);
            game.sfx_flags = 0;
            if (game.over) {
                mode = MODE_OVER;
#ifdef HALO_IMPORT
                halo_flame_stop();
                halo_audio_stop_sound(HALO_WAVE_PLASMA_PISTOL_CHARGE_START);
                halo_audio_stop_sound(HALO_WAVE_PLASMA_PISTOL_CHARGE);
                halo_announce(HALO_WAVE_GAME_OVER);
                tick_debt = 0;
                return;
#else
                over_wait = 150;
#endif
            }
#ifndef HALO_IMPORT
        } else if (mode == MODE_PAUSE) {
            uint32_t pressed = pad & ~pad_last;

            pad_last = pad;
            if (pressed & (PAD_START | PAD_A)) {
                mode = MODE_MATCH;
                tick_debt = 0;
            } else if (pressed & PAD_B) {
                return_to_menu(pad);
                return;
            }
        } else if (over_wait == 0 || --over_wait == 0) {
            return_to_menu(pad);
            return;
#endif
        }
#endif
    }
#ifdef HALO_IMPORT
    if (mode == MODE_OVER) return;
    if (link_active() && mode == MODE_MATCH && link_pending &&
        link_rendered_valid && link_rendered_tick == game.tick) {
        /* Waiting on slower peer: skip re-rendering identical tick so we catch peer immediately. */
        return;
    }
#endif
    render_start = plat_ticks();
#ifdef HALO_COOPERATIVE_RENDER
    plat_pad_buffer_enable(mode == MODE_MATCH || buffer_local_pause());
#else
    plat_pad_buffer_enable(mode == MODE_MATCH);
#endif
    draw_match();
#ifdef HALO_COOPERATIVE_RENDER
    if (mode == MODE_OVER) {
        coop_frame_pending = 0;
        return;
    }
#endif
    present_frame(start, render_start);
    link_rendered_tick = game.tick;
    link_rendered_valid = 1;
}

void game_init(void)
{
    plat_init();
#ifdef HALO_IMPORT
    vbe_set_shield_noise(halo_shield_noise);
#endif
    audio_init();
    menu_init();
    audio_music(profile.music);
    mode = MODE_MENU;
    wheel_choice = 8;
}

/* For the PC test build: jump straight into a match. */
void game_begin_match(const match_setup *setup)
{
    world_load(setup->arena);
    start_match(setup, 0);
}

int game_mode(void)
{
    return mode;
}

#ifdef __v810__
int main(void)
{
    game_init();
    for (;;) {
        game_frame();
    }
}
#endif
