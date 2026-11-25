/* Source recordings cooked as 4-bit PCM for the VSU. */
#include "game.h"

extern const uint8_t halo_combat_pcm[];
extern const uint32_t halo_effect_pcm[][2];
extern const int8_t halo_weapon_waves[][4];
extern const uint32_t halo_engine_pcm[][4];
extern const uint16_t halo_world_ranges[][2];
extern const int8_t halo_impact_waves[][HALO_MAT_COUNT + 2];
static int pending_cue = -1;
static int pending_priority;
static int pending_feedback = -1;
static uint8_t announcements[4];
static unsigned announcement_head, announcement_count;
static int announcement_playing;
static int last_announced_cue = -1;
static uint32_t last_announced_tick;
static int active_reload;
static uint8_t weapon_sequence[4], sequence_head, sequence_count, sequence_playing;
static uint8_t deferred_reload;
static int music_on;
static uint32_t flame_at;
static unsigned flame_active, flame_pending_gain;
static uint8_t engine_slot; /* Current vehicle index plus one, or zero. */

typedef struct {
    uint32_t tick;
    uint8_t cue, gain, weight;
} world_sound;

/* Keep one recent shot and one recent impact. Pellets can share a single report. */
static world_sound world_pending[2];
static int world_last = HALO_WORLD_IMPACT;
enum { WORLD_QUEUE_TICKS = 3 };
volatile uint32_t halo_world_audio_events, halo_last_world_wave;
volatile uint32_t halo_audio_events;
volatile uint32_t halo_last_wave;
volatile uint32_t halo_feedback_events;
volatile uint32_t halo_last_feedback_wave;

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
    else if (cue == HALO_WAVE_PUMP_SHOTGUN) queue(cue, 2);
    else queue(cue, 1);
}

void halo_audio_loop_sound(unsigned cue)
{
    const uint32_t *sample = halo_effect_pcm[cue];

    if (plat_audio_looping(cue)) return;
    if (pending_cue == (int)HALO_WAVE_PLASMA_PISTOL_CHARGE_START ||
        pending_cue == (int)cue) {
        pending_cue = -1;
        pending_priority = 0;
    }
    active_reload = 0;
    plat_audio_loop(halo_combat_pcm + sample[0], sample[1], cue);
    halo_last_wave = cue;
    ++halo_audio_events;
}

void halo_audio_stop_sound(unsigned cue)
{
    if (pending_cue == (int)cue) {
        pending_cue = -1;
        pending_priority = 0;
    }
    plat_audio_stop_wave(cue);
}

void halo_feedback_sound(unsigned cue)
{
    pending_feedback = (int)cue;
}

void halo_announce(unsigned cue)
{
    if (announcement_count == sizeof announcements) return;
    if (announcement_count > 0) {
        unsigned last_idx = (announcement_head + announcement_count - 1u) % sizeof announcements;
        if (announcements[last_idx] == (uint8_t)cue) return;
    }
    if (last_announced_cue == (int)cue && (game.tick - last_announced_tick) <= 10u) return;
    if (announcement_playing && halo_last_feedback_wave == cue &&
        (game.tick - last_announced_tick) <= 10u) return;
    announcements[(announcement_head + announcement_count) % sizeof announcements] = (uint8_t)cue;
    ++announcement_count;
    last_announced_cue = (int)cue;
    last_announced_tick = game.tick;
}

void halo_weapon_sound(int weapon, int action)
{
    int cue = halo_weapon_waves[weapon][action];

    if (cue < 0) return;
    if (action == HALO_SOUND_VENT) queue_weapon_sequence((unsigned)cue);
    else queue((unsigned)cue, action == HALO_SOUND_RELOAD ? 3 : 2);
}

static unsigned world_gain(unsigned cue, fx x, fx y, fx z)
{
    const actor *listener = &game.actors[link_player()];
    const uint16_t *range = halo_world_ranges[cue];
    unsigned distance = (unsigned)fx_dist3d(x - listener->x, y - listener->y, z - listener->z) >> 12;
    unsigned volume;

    if (distance >= range[1]) return 0;
    if (distance <= range[0]) return 12;
    volume = (range[1] - distance) * 64 / (range[1] - range[0]);
    return volume > 4 ? (volume * 12 + 32) >> 6 : 0;
}

void halo_world_sound(unsigned cue, fx x, fx y, fx z, int kind)
{
    unsigned gain = world_gain(cue, x, y, z);
    unsigned weight = gain + (kind == HALO_WORLD_BLAST ? 16 : 0);
    world_sound *slot = &world_pending[kind == HALO_WORLD_FIRE];

    if (!gain) return;
    if (game.tick - slot->tick <= WORLD_QUEUE_TICKS && slot->weight >= weight) return;
    *slot = (world_sound){game.tick, (uint8_t)cue, (uint8_t)gain, (uint8_t)weight};
}

void halo_fire_sound(int owner, unsigned cue, fx x, fx y, fx z)
{
    if (owner == link_player()) queue(cue, 2);
    else halo_world_sound(cue, x, y, z, HALO_WORLD_FIRE);
}

void halo_weapon_fire(int owner, int weapon)
{
    const actor *source = &game.actors[owner];
    int cue = halo_weapon_waves[weapon][HALO_SOUND_FIRE];

    if (weapon == HALO_W_FLAMETHROWER) halo_flame_audio(owner);
    else if (cue >= 0) halo_fire_sound(owner, (unsigned)cue, source->x, source->y, source->z);
}

void halo_projectile_sound(int type, int material, fx x, fx y, fx z)
{
    int cue = halo_impact_waves[type][material];

    if (cue >= 0) halo_world_sound((unsigned)cue, x, y, z, HALO_WORLD_IMPACT);
}

static void world_audio_tick(void)
{
    world_sound *slot;
    const uint32_t *sample;
    int next;

    for (int i = 0; i < 2; ++i)
        if (game.tick - world_pending[i].tick > WORLD_QUEUE_TICKS) world_pending[i].weight = 0;
    if (!world_pending[0].weight && !world_pending[1].weight) return;
    /* Give the attack at least 80 ms on the actual DAC clock, including catch-up ticks. */
    if (plat_world_elapsed() < 400) return;
    next = world_pending[HALO_WORLD_FIRE].weight &&
           (!world_pending[HALO_WORLD_IMPACT].weight || world_last == HALO_WORLD_IMPACT);
    world_last = next;
    slot = &world_pending[next];
    sample = halo_effect_pcm[slot->cue];
    plat_world_play(halo_combat_pcm + sample[0], sample[1], slot->gain);
    halo_last_world_wave = slot->cue;
    ++halo_world_audio_events;
    slot->weight = 0;
}

void halo_flame_audio(int owner)
{
    const actor *source = &game.actors[owner];
    unsigned gain = owner == link_player() ? 16 : world_gain(HALO_WAVE_FLAME_LOOP, source->x, source->y, source->z);

    if (gain > flame_pending_gain) flame_pending_gain = gain;
}

static void flame_audio_tick(void)
{
    unsigned gain = flame_pending_gain;

    flame_pending_gain = 0;
    if (gain) {
        plat_flame_gain(gain);
        if (!flame_active || (gain == 16 && flame_active != 16)) {
            const uint32_t *sample = halo_effect_pcm[HALO_WAVE_FLAME_LOOP];
            if (gain == 16) queue(HALO_WAVE_FLAME_START, 2);
            /* Preserve the local ignition lead-in. A remote stream uses its source loop. */
            plat_flame_loop(halo_combat_pcm + sample[0], sample[1], gain == 16 ? 5000 / 8 : 0);
        }
        flame_active = gain;
        flame_at = game.tick;
    } else if (flame_active && game.tick - flame_at >= 6) {
        halo_flame_stop();
    }
}

void halo_flame_stop(void)
{
    flame_pending_gain = 0;
    if (!flame_active) return;
    flame_active = 0;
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
            fx top = vehicle_top_speed(v);
            fx speed = v->kind == HALO_V_BANSHEE ? fx_dist3d(v->vx, v->vy, v->vz)
                                                 : fx_dist2d(v->vx, v->vz);
            unsigned fraction = top <= 0 ? 0u : speed >= top ? 256u : ((unsigned)speed * 256u) / (unsigned)top;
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

void audio_init(void)
{
    static const uint8_t dc[32] = {
        63,63,63,63,63,63,63,63,63,63,63,63,63,63,63,63,
        63,63,63,63,63,63,63,63,63,63,63,63,63,63,63,63
    };
    unsigned base;

    plat_vsu_write(0x580, 1);
    plat_wave_write(4, dc);
    plat_vsu_write(0x51c, 0); /* Channel 5 uses the same fixed wave as other PCM voices. */
    for (base = 0x400; base <= 0x500; base += 0x40) {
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
    halo_audio_stop_sound(HALO_WAVE_PLASMA_PISTOL_CHARGE_START);
    halo_audio_stop_sound(HALO_WAVE_PLASMA_PISTOL_CHARGE);
    pending_feedback = -1;
    world_pending[0].weight = world_pending[1].weight = 0;
    world_last = HALO_WORLD_IMPACT;
    plat_world_play(0, 0, 0);
    announcement_head = announcement_count = 0;
    announcement_playing = 0;
    last_announced_cue = -1;
    last_announced_tick = 0;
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
    flame_audio_tick();
    world_audio_tick();
    int cue = pending_cue;
    int priority = pending_priority;
    const uint32_t *sample;

    pending_cue = -1;
    pending_priority = 0;
    if (!announcement_playing || !plat_feedback_busy()) {
        announcement_playing = announcement_count != 0;
        if (announcement_playing) {
            pending_feedback = announcements[announcement_head];
            announcement_head = (announcement_head + 1) % sizeof announcements;
            --announcement_count;
            last_announced_cue = pending_feedback;
            last_announced_tick = game.tick;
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
        (active_reload && cue == HALO_WAVE_EMPTY) ||
        (priority < 2 && plat_audio_looping(HALO_WAVE_PLASMA_PISTOL_CHARGE))) return;
    sample = halo_effect_pcm[cue];
    plat_audio_play(halo_combat_pcm + sample[0], sample[1], (unsigned)cue);
    active_reload = priority == 3;
    halo_last_wave = (unsigned)cue;
    ++halo_audio_events;
}
