/* Exercise the patched mixer with an event-driven producer and no audio device. */
#include "cellAudio.c"
#include <assert.h>

volatile int g_abx;
uint8_t *vm_base;
int g_resv_store_active;
uint32_t g_ww_lo, g_ww_hi;
void ppu_resv_break_store(uint64_t ea) { (void)ea; }
void ps3_ww_report_inline(uint32_t a, uint64_t v, int w) { (void)a; (void)v; (void)w; }
int spu_coh_is_reserved(uint32_t a) { (void)a; return 0; }
void spu_coh_notify_write(uint32_t a) { (void)a; }
void spu_lockline_lock(void) {}
void spu_lockline_unlock(void) {}

/* One fake notify queue (id 1) whose waiting-event count the test sets. */
static int queued_events = -1;
uint32_t sys_event_find_queue_by_key(uint64_t key) { return key ? 1 : 0; }
int sys_event_queue_count_by_id(uint32_t id) { return id == 1 ? queued_events : -1; }

enum { channels = 2, slots = 8, block_floats = channels * CELL_AUDIO_BLOCK_SAMPLES };
static float ring[2][slots][block_floats];

static void start_port(int index)
{
    AudioPortSlot *p = &s_ports[index];
    p->param.nChannel = channels;
    p->param.nBlock = slots;
    p->param.level = 1.0f;
    p->in_use = p->running = 1;
    p->buffer = &ring[index][0][0];
    p->read_idx_addr = 8 * (index + 1);
    audio_block_clear(p->buffer, slots * block_floats);
}

static void check_playback_queue(void)
{
    int primed = 0, authored_silence_reached_output = 0;
    for (unsigned tick = 0; tick < 300; ++tick) {
        /* Six consecutive deadlines without a write, then a later switch to
         * explicit silence. The buffered output should distinguish the two. */
        int missing = tick >= 100 && tick < 106;
        for (unsigned i = 0; i < block_floats; ++i)
            s_mix_buffer[i] = (missing || tick >= 250) ? 0.0f : 0.25f;
        long queued = (s_fifo_w - s_fifo_r) * CELL_AUDIO_BLOCK_SAMPLES;
        audio_queue_stretched_mix(missing, primed, queued,
                                  12 * CELL_AUDIO_BLOCK_SAMPLES, 3 * CELL_AUDIO_BLOCK_SAMPLES);
        if (s_fifo_w - s_fifo_r >= 8) primed = 1;
        if (!primed) continue;
        assert(s_fifo_r != s_fifo_w);
        float *output = s_fifo[s_fifo_r++ % AUDIO_FIFO_BLOCKS];
        if (tick < 250)
            for (unsigned i = 0; i < block_floats; ++i) assert(fabsf(output[i] - 0.25f) < 0.00001f);
        else if (output[0] == 0.0f)
            authored_silence_reached_output = 1;
    }
    assert(s_n_buffered_holes == 6 && authored_silence_reached_output);
}

static void check_device_queue(void)
{
    assert(audio_device_target(48000, 256) == 3072);
    assert(audio_device_target(44100, 2048) == 4459);
    assert(audio_device_target(0, 0) == 3072);
    const SDL_AudioSpec spec = {SDL_AUDIO_F32, 2, 48000};
    s_sdl_audio_dev = SDL_CreateAudioStream(&spec, &spec);
    assert(s_sdl_audio_dev);
    assert(SDL_SetAudioStreamGetCallback(s_sdl_audio_dev, audio_measure_pull, NULL));
    s_device_target_frames = audio_device_target(spec.freq, 256);
    s_fifo_r = s_fifo_w = 0;
    for (unsigned i = 0; i < block_floats; ++i) s_mix_buffer[i] = 0.25f;
    for (int i = 0; i < 16; ++i) audio_fifo_push(s_mix_buffer);
    audio_feed_device(1);
    assert(s_fifo_w - s_fifo_r == 4);
    /* Ten device pulls span 53 ms without a mixer wake. Drain the real SDL
     * stream at that cadence in sample time, without wall-clock jitter. */
    float output[block_floats];
    for (int i = 0; i < 10; ++i) {
        assert(SDL_GetAudioStreamData(s_sdl_audio_dev, output, sizeof(output)) == sizeof(output));
        for (unsigned j = 0; j < block_floats; ++j) assert(output[j] == 0.25f);
    }
    assert(s_device_requested == 2560 && s_device_short == 0);
    SDL_DestroyAudioStream(s_sdl_audio_dev);
    s_sdl_audio_dev = NULL;
}

static void check_device_start(void)
{
    assert(SDL_SetHint(SDL_HINT_AUDIO_DRIVER, "dummy"));
    assert(audio_backend_init() == 0);
    assert(SDL_AudioStreamDevicePaused(s_sdl_audio_dev));
    float block[block_floats] = {0};
    for (unsigned queued = 0; queued < s_device_target_frames; queued += CELL_AUDIO_BLOCK_SAMPLES) {
        assert(SDL_AudioStreamDevicePaused(s_sdl_audio_dev));
        audio_backend_submit(block, CELL_AUDIO_BLOCK_SAMPLES);
    }
    assert(!SDL_AudioStreamDevicePaused(s_sdl_audio_dev));
    audio_backend_shutdown();
    SDL_QuitSubSystem(SDL_INIT_AUDIO);
}

/* The guest sees the read index of the event it is handling, not the live one. */
static void check_synced_index(void)
{
    s_audio_initialized = 1;
    s_notify_queues[0].in_use = 1;
    s_notify_queues[0].key = 0x52;
    s_ports[1].in_use = s_ports[1].running = 0;
    start_port(0);
    s_ports[0].read_index = 16;
    assert(audio_lag_blocks() == 4);
    queued_events = 2;                 /* two events wait, the mixer pushes a third */
    audio_mix_one_block();
    assert(s_ports[0].read_index == 17);
    assert(vm_read64(8) == (17 - 3) % slots);
    queued_events = 1;                 /* the game took one */
    cellAudio_notify_received(0x52);
    assert(vm_read64(8) == (17 - 1) % slots);
    queued_events = 0;
    cellAudio_notify_received(0x52);
    assert(vm_read64(8) == 17 % slots);
    assert(audio_cons_block(&s_ports[0], slots) == (17 - 4) % slots);
    queued_events = 9;                 /* never further behind than lag + 1 */
    cellAudio_notify_received(0x52);
    assert(vm_read64(8) == (17 - 5) % slots);
    cellAudio_notify_received(0x99);   /* other queues leave it alone */
    assert(vm_read64(8) == (17 - 5) % slots);
    s_ports[0].running = 0;
    s_notify_queues[0].in_use = 0;
}

int main(void)
{
    vm_base = calloc(32, 1);
    assert(vm_base);
    mutex_init(&s_audio_mutex);
    start_port(0);
    /* A known, audible first block establishes a recently active producer. */
    const u32 sample = __builtin_bswap32(0x3e800000); /* 0.25f */
    for (unsigned i = 0; i < block_floats; ++i)
        memcpy(&ring[0][0][i], &sample, sizeof(sample));
    assert(!audio_mix_one_block());
    assert(s_mix_buffer[0] == 0.25f && s_mix_buffer[1] == 0.25f);
    for (unsigned i = 1; i <= slots * 2; ++i) {
        assert(audio_mix_one_block());
        assert(vm_read64(8) == (i + 1) % slots);
    }
    /* A guest-authored quiet block has a valid position in the soundtrack. */
    unsigned current = vm_read64(8);
    memset(ring[0][current], 0, sizeof(ring[0][current]));
    assert(!audio_mix_one_block());

    start_port(1);
    memset(ring[1][0], 0, sizeof(ring[1][0]));
    assert(!audio_mix_one_block()); /* One missing port cannot discard the other. */
    assert(vm_read64(16) == 1);
    s_ports[0].running = s_ports[1].running = 0;
    assert(!audio_mix_one_block());
    check_playback_queue();
    check_device_queue();
    check_device_start();
    check_synced_index();
    free(vm_base);
    mutex_destroy(&s_audio_mutex);
    return 0;
}
