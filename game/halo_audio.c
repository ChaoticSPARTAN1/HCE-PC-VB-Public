/* Source recordings cooked as 4-bit PCM for the VSU. */
#include "game.h"

extern const uint8_t halo_combat_pcm[];
extern const uint32_t halo_effect_pcm[][2];
extern const int8_t halo_weapon_waves[][4];
extern const uint32_t halo_engine_pcm[][4];
static int pending_cue = -1;
static int pending_priority;
static int pending_feedback = -1;
static uint8_t announcements[4];
static unsigned announcement_head, announcement_count;
static int announcement_playing;
static int active_reload;
static uint8_t weapon_sequence[4], sequence_head, sequence_count, sequence_playing;
static uint8_t deferred_reload;
static int music_on;
static uint32_t flame_at;
static int flame_active, flame_seen;
static uint8_t engine_slot; /* Current vehicle index plus one, or zero. */

static void queue(unsigned cue, int priority)
{
    if (priority >= pending_priority) {
        pending_cue = (int)cue;
        pending_priority = priority;
    }
}

/* Catch-up ticks can schedule vent before the audio IRQ plays the release. */
static void queue_weapon_sequence(unsigned cue)
{
    if (sequence_count == sizeof weapon_sequence) return;
    weapon_sequence[(sequence_head + sequence_count) % sizeof weapon_sequence] = (uint8_t)cue;
    ++sequence_count;
}

void halo_queue_sound(unsigned cue)
{
    if (cue == HALO_WAVE_FIRE_PLASMA_PISTOL_OVERCHARGE) queue_weapon_sequence(cue);
    else queue(cue, 1);
}

void halo_feedback_sound(unsigned cue)
{
    pending_feedback = (int)cue;
}

void halo_announce(unsigned cue)
{
    if (announcement_count == sizeof announcements) return;
    announcements[(announcement_head + announcement_count) % sizeof announcements] = (uint8_t)cue;
    ++announcement_count;
}

void halo_weapon_sound(int weapon, int action)
{
    int cue = halo_weapon_waves[weapon][action];

    if (cue < 0) return;
    if (action == HALO_SOUND_VENT) queue_weapon_sequence((unsigned)cue);
    else queue((unsigned)cue, action == HALO_SOUND_RELOAD ? 3 : 2);
}

void halo_flame_audio(void)
{
    const uint32_t *sample = halo_effect_pcm[HALO_WAVE_FLAME_LOOP];

    if (!flame_active) {
        queue(HALO_WAVE_FLAME_START, 2);
        /* A brief ignition followed by the source stream recording. */
        plat_flame_loop(halo_combat_pcm + sample[0], sample[1], 5000 / 8);
        flame_active = 1;
    }
    flame_seen = 1;
    flame_at = game.tick;
}

void halo_flame_stop(void)
{
    if (!flame_active) return;
    flame_active = flame_seen = 0;
    plat_flame_loop(0, 0, 0);
}

void halo_engine_update(int active)
{
    const actor *me = &game.actors[link_player()];
    unsigned slot = 0, pitch = 0;
    const uint32_t *loop = 0;

    if (active && me->alive && (unsigned)me->vehicle < game.vehicle_count) {
        const vehicle *v = &game.vehicles[me->vehicle];

        loop = halo_engine_pcm[v->kind];
        if (v->alive && loop[1]) {
            fx top = vehicles[v->kind].top;
            fx speed = fx_dist2d(v->vx, v->vz);
            unsigned fraction = top <= 0 || speed >= top ? 256 : (unsigned)(speed * 256 / top);
            pitch = loop[2] + ((loop[3] - loop[2]) * fraction >> 8);
            slot = (unsigned)me->vehicle + 1;
        }
    }
    if (slot != engine_slot) {
        if (slot) plat_engine_loop(halo_combat_pcm + loop[0], loop[1], pitch);
        else plat_engine_loop(0, 0, 0);
        engine_slot = (uint8_t)slot;
    } else if (slot) {
        plat_engine_pitch(pitch);
    }
}

volatile uint32_t halo_audio_events;
volatile uint32_t halo_last_wave;
volatile uint32_t halo_feedback_events;
volatile uint32_t halo_last_feedback_wave;

void audio_init(void)
{
    static const uint8_t dc[32] = {
        63,63,63,63,63,63,63,63,63,63,63,63,63,63,63,63,
        63,63,63,63,63,63,63,63,63,63,63,63,63,63,63,63
    };
    unsigned base;

    plat_vsu_write(0x580, 1);
    plat_wave_write(4, dc);
    for (base = 0x400; base <= 0x4c0; base += 0x40) {
        plat_vsu_write(base + 4, 0x88);
        plat_vsu_write(base + 8, 0xff);
        plat_vsu_write(base + 12, 7);
        plat_vsu_write(base + 16, 0xf0);
        plat_vsu_write(base + 20, 0);
        plat_vsu_write(base + 24, 4);
        plat_vsu_write(base, 0x80);
    }
}

void audio_music(int on)
{
    halo_flame_stop();
    halo_engine_update(0);
    pending_feedback = -1;
    announcement_head = announcement_count = 0;
    announcement_playing = 0;
    sequence_head = sequence_count = sequence_playing = 0;
    deferred_reload = 0;
    plat_feedback_play(0, 0);
    if (on == music_on) return;
    music_on = on;
    plat_music_timer(on);
    if (!on) plat_vsu_write(0x444, 0x88);
}

void audio_tick(uint32_t events)
{
    int cue = pending_cue;
    int priority = pending_priority;
    const uint32_t *sample;

    pending_cue = -1;
    pending_priority = 0;
    if (flame_active && !flame_seen && game.tick - flame_at >= 6) halo_flame_stop();
    flame_seen = 0;
    if (!announcement_playing || !plat_feedback_busy()) {
        announcement_playing = announcement_count != 0;
        if (announcement_playing) {
            pending_feedback = announcements[announcement_head];
            announcement_head = (announcement_head + 1) % sizeof announcements;
            --announcement_count;
        }
    } else {
        pending_feedback = -1;
    }
    if (pending_feedback >= 0) {
        sample = halo_effect_pcm[pending_feedback];
        plat_feedback_play(halo_combat_pcm + sample[0], sample[1]);
        halo_last_feedback_wave = (unsigned)pending_feedback;
        ++halo_feedback_events;
        pending_feedback = -1;
    }
    int effect_busy = plat_audio_busy();
    if (!effect_busy) active_reload = sequence_playing = 0;
    if (priority == 3 && (sequence_playing || sequence_count)) {
        /* Keep the latest reload until the protected release and vent finish. */
        deferred_reload = (uint8_t)(cue + 1);
        cue = -1;
        priority = 0;
    }
    if (sequence_playing) return;
    if (sequence_count && !active_reload) {
        cue = weapon_sequence[sequence_head];
        sequence_head = (sequence_head + 1) % sizeof weapon_sequence;
        --sequence_count;
        priority = 2;
        sequence_playing = 1;
    } else if (deferred_reload && !active_reload) {
        if (priority != 3) cue = deferred_reload - 1;
        priority = 3;
        deferred_reload = 0;
    }
    if (cue < 0 && events & (SFX_SELECT | SFX_MOVE | SFX_BACK | SFX_ERROR)) {
        cue = events & SFX_ERROR ? 7 : events & SFX_SELECT ? 3 : events & SFX_BACK ? 6 : 5;
        priority = 2;
    } else if (cue < 0 && events & SFX_EMPTY) {
        cue = HALO_WAVE_EMPTY;
        priority = 2;
    }
    if (cue < 0 || (active_reload && priority < 2) ||
        (active_reload && cue == HALO_WAVE_EMPTY)) return;
    sample = halo_effect_pcm[cue];
    plat_audio_play(halo_combat_pcm + sample[0], sample[1], (unsigned)cue);
    active_reload = priority == 3;
    halo_last_wave = (unsigned)cue;
    ++halo_audio_events;
}
