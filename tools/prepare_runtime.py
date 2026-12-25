"""Prepare local changes against the pinned SDK in the platform build directory."""
import shutil
import subprocess
import tempfile
import sys
from pathlib import Path


def replace_one(source, anchor, replacement):
    if source.count(anchor) != 1:
        raise ValueError(f"SDK sources differ at {anchor!r}")
    return source.replace(anchor, replacement)


def prepare(sdk, out):
    out.mkdir(exist_ok=True)
    args_patch = Path(__file__).parent / "patches/ppu-process-args.patch"
    loader = subprocess.check_output(["patch", "-s", "-o", "-", sdk / "runtime/ppu/ppu_loader.cpp", args_patch], text=True)
    anchor = '#include "ppu_recomp.h"'
    loader = replace_one(loader, anchor, anchor + """
extern const func_entry *nfs_selected_table;
extern uint64_t nfs_selected_count;
#define function_table nfs_selected_table
#define function_table_count nfs_selected_count
""")
    # AUDIO_WAIT=1 (sys_event.c): time every lv2 call the audio receiver makes.
    anchor = 'extern "C" void lv2_syscall(ppu_context* ctx)\n{'
    loader = replace_one(loader, anchor, """#if defined(__APPLE__)
extern "C" int nfs_audio_wait_on(void);
extern "C" int nfs_audio_receiver_self(void);
extern "C" void nfs_audio_wait_enter(uint32_t num, uint32_t obj);
extern "C" void nfs_audio_wait_other(uint32_t num, uint32_t obj);
extern "C" int nfs_audio_waker_self(void);
extern "C" void nfs_audio_waker_note(uint32_t num, uint32_t obj, uint64_t t0, uint64_t t1);
extern "C" void nfs_audio_wait_note(uint32_t num, uint32_t obj, uint32_t lr, int64_t rc,
                                    uint64_t t0, uint64_t t1, uint64_t c0, uint64_t c1);
struct NfsAudioWait {
    ppu_context* c; uint32_t num, obj; uint64_t t0, c0; int on;
    explicit NfsAudioWait(ppu_context* ctx) : c(ctx), num((uint32_t)ctx->gpr[11]), obj((uint32_t)ctx->gpr[3]), t0(0), c0(0), on(0) {
        static int s_on = -1;
        if (s_on < 0) s_on = nfs_audio_wait_on();
        if (!s_on) return;
        on = nfs_audio_receiver_self() ? 1 : 2;
        if (on == 1) { t0 = clock_gettime_nsec_np(CLOCK_UPTIME_RAW); c0 = clock_gettime_nsec_np(CLOCK_THREAD_CPUTIME_ID); nfs_audio_wait_enter(num, obj); }
        else {
            if (num - 108u <= 2u) nfs_audio_wait_other(num, obj);   /* a cond signal: does it wake the sound thread? */
            if (nfs_audio_waker_self()) { on = 3; t0 = clock_gettime_nsec_np(CLOCK_UPTIME_RAW); }   /* the thread that wakes it */
        }
    }
    ~NfsAudioWait() {
        if (on == 3) { nfs_audio_waker_note(num, obj, t0, clock_gettime_nsec_np(CLOCK_UPTIME_RAW)); return; }
        if (!on || (on == 2 && !nfs_audio_receiver_self())) return;
        const uint64_t t1 = clock_gettime_nsec_np(CLOCK_UPTIME_RAW), c1 = clock_gettime_nsec_np(CLOCK_THREAD_CPUTIME_ID);
        nfs_audio_wait_note(num, obj, (uint32_t)c->lr, (int64_t)(int32_t)c->gpr[3], on == 1 ? t0 : 0, t1, c0, c1);
    }
};
/* NFS_MAIN_SC=1: wall time of each lv2 call the main PPU thread (tid 1) makes, by call number
 * and the lifted function that made it, every 10 s as [main-sc]. Shows what a frame waits on. */
static void nfs_main_sc_note(uint32_t num, void* ra, uint64_t ns, uint64_t now)
{
    enum { N = 256 };
    static struct { uint32_t num; void* ra; uint64_t n, ns; } t[N];
    static uint64_t t0;
    if (!t0) t0 = now;
    unsigned h = (unsigned)((((uintptr_t)ra >> 2) * 2654435761u) ^ num) & (N - 1);
    for (int k = 0; k < N; k++, h = (h + 1) & (N - 1))
        if ((t[h].ra == ra && t[h].num == num) || !t[h].ra) { t[h].ra = ra; t[h].num = num; t[h].n++; t[h].ns += ns; break; }
    if (now - t0 < 10000000000ull) return;
    const double win = (double)(now - t0) / 1e9;
    uint64_t all = 0;
    for (int i = 0; i < N; i++) all += t[i].ns;
    fprintf(stderr, "[main-sc] %.1f s: %.1f%% of the main thread's wall time in lv2 calls\\n", win, 100.0 * (double)all / 1e9 / win);
    for (int shown = 0; shown < 12; shown++) {
        int b = -1;
        for (int i = 0; i < N; i++) if (t[i].n && (b < 0 || t[i].ns > t[b].ns)) b = i;
        if (b < 0) break;
        fprintf(stderr, "[main-sc]   sys %3u from func_%08X: %7.0f/s, avg %7.1f us, %5.1f%% of wall\\n", t[b].num,
                ppu_prof_resolve_host(t[b].ra), (double)t[b].n / win, (double)t[b].ns / 1e3 / (double)t[b].n,
                100.0 * (double)t[b].ns / 1e9 / win);
        t[b].n = 0;
    }
    memset(t, 0, sizeof t);
    t0 = now;
}
struct NfsMainSc {
    uint32_t num; void* ra; uint64_t t0;
    NfsMainSc(ppu_context* ctx, void* r) : num((uint32_t)ctx->gpr[11]), ra(r), t0(0) {
        static int on = -1;
        if (on < 0) { const char* e = getenv("NFS_MAIN_SC"); on = e && *e == '1'; }
        if (on && ctx->thread_id == 1) t0 = clock_gettime_nsec_np(CLOCK_UPTIME_RAW);
    }
    ~NfsMainSc() {
        if (!t0) return;
        const uint64_t t1 = clock_gettime_nsec_np(CLOCK_UPTIME_RAW);
        nfs_main_sc_note(num, ra, t1 - t0, t1);
    }
};
#endif
/* GCM_PUMP_USLEEP=1: deliver pending vblank/flip handlers when a guest thread polls with
 * sys_timer_usleep. They are otherwise delivered only at HLE import calls. Most Wanted (2012)
 * waits for a frame in a raw usleep loop while the RSX waits for a label its vblank handler
 * writes, so nothing ever ran the handler. Callbacks run on their own context and stack. */
extern "C" __attribute__((weak)) void ppu_gcm_pump(void);
static inline void nfs_usleep_gcm_pump(void)
{
    static int on = -1;
    if (on < 0) { const char* e = getenv("GCM_PUMP_USLEEP"); on = e && *e == '1'; }
    if (on && ppu_gcm_pump) ppu_gcm_pump();
}
""" + anchor + """
#if defined(__APPLE__)
    NfsAudioWait _nfs_aw{ ctx };
    NfsMainSc _nfs_ms{ ctx, __builtin_return_address(0) };
#endif
    if ((uint32_t)ctx->gpr[11] == 141) nfs_usleep_gcm_pump();""")
    # sys_mmapper_allocate_address bumped from 0x11000000 with nothing in its way. Rivals
    # reserves 1 GB at 256 MB alignment and got 0x20000000-0x60000000, over the HLE inject
    # window, sys_memory, the HLE heap and the audio ports, so its pool shared pages with them.
    # The old bump stays wherever it lands clear; otherwise the first clear gap is used.
    anchor = "static uint32_t s_sc337_map_next = 0;\n"
    loader = replace_one(loader, anchor, anchor + """static uint32_t s_sc330_used[32][2];
static int s_sc330_nused = 0;
static bool sc330_clear(uint64_t a, uint64_t e)
{
    const uint64_t inj = ppu_hle_inject_base;
    const uint64_t fixed[][2] = {
        { inj, inj + 0x100000u },          /* HLE inject window (GCM labels, stubs) */
        { 0x40000000u, 0x5A000000u },      /* sys_memory, HLE heap, audio ports */
        { 0x60000000u, 0x70000000u } };    /* sys_vm */
    if (a < 0x11000000u || e > 0xC0000000u) return false;
    for (const auto& r : fixed) if (a < r[1] && r[0] < e) return false;
    for (int i = 0; i < s_sc330_nused; i++)
        if (a < s_sc330_used[i][1] && s_sc330_used[i][0] < e) return false;
    return true;
}
static uint32_t sc330_reserve(uint32_t size, uint32_t align)
{
    static pthread_mutex_t m = PTHREAD_MUTEX_INITIALIZER;
    pthread_mutex_lock(&m);
    const uint64_t len = ((uint64_t)size + 0xFFFFFu) & ~0xFFFFFull;
    const uint64_t a0 = ((uint64_t)s_sc330_next_va + align - 1) & ~(uint64_t)(align - 1);
    uint64_t va = 0;
    for (uint64_t a = a0; !va && a + len <= 0xC0000000u; a += align) if (sc330_clear(a, a + len)) va = a;
    for (uint64_t a = 0x11000000u; !va && a < a0; a += align) {
        a = (a + align - 1) & ~(uint64_t)(align - 1);
        if (sc330_clear(a, a + len)) va = a;
    }
    if (va && s_sc330_nused < 32) {
        s_sc330_used[s_sc330_nused][0] = (uint32_t)va;
        s_sc330_used[s_sc330_nused][1] = (uint32_t)(va + len);
        s_sc330_nused++;
        if (va + len > s_sc330_next_va) s_sc330_next_va = (uint32_t)(va + len);
    }
    pthread_mutex_unlock(&m);
    fprintf(stderr, "[mmapper] allocate_address(size=0x%X align=0x%X) -> 0x%08X\\n", size, align, (uint32_t)va);
    return (uint32_t)va;
}
""")
    anchor = """        if (align < 0x100000u) align = 0x100000u;   /* 1 MB min */
        s_sc330_next_va = (s_sc330_next_va + align - 1) & ~(align - 1);
        uint32_t va = s_sc330_next_va;
        s_sc330_next_va += (size + 0xFFFFFu) & ~0xFFFFFu;
        if (out) vm_write32(out, va);
"""
    loader = replace_one(loader, anchor, """        if (align < 0x100000u) align = 0x100000u;   /* 1 MB min */
        uint32_t va = sc330_reserve(size, align);
        if (!va) { ctx->gpr[3] = (uint64_t)(int64_t)(int32_t)0x80010004u; return; }   /* ENOMEM */
        if (out) vm_write32(out, va);
""")
    anchor = '    add("loader.sc330_va", &s_sc330_next_va, sizeof s_sc330_next_va);\n'
    loader = replace_one(loader, anchor, anchor
                         + '    add("loader.sc330_used", s_sc330_used, sizeof s_sc330_used);\n'
                         + '    add("loader.sc330_n", &s_sc330_nused, sizeof s_sc330_nused);\n')
    # Guest longjmp (apple/GuestSjlj.cpp) skips host frames, so it puts back their indirect-call depth.
    anchor = 'extern "C" void ppu_ss_icall_reset(void) { s_icall_depth = 0; g_vcall_sp = 0; }\n'
    loader = replace_one(loader, anchor, anchor + """extern "C" uint64_t ppu_icall_state_get(void) { return ((uint64_t)(uint32_t)s_icall_depth << 32) | (uint32_t)g_vcall_sp; }
extern "C" void ppu_icall_state_set(uint64_t state) { s_icall_depth = (int)(state >> 32); g_vcall_sp = (int)(uint32_t)state; }
""")
    # VCALL_NEW=<path text>: once the title touches a file whose guest path contains the text, log
    # each new (thread, target, caller) indirect call once. Shows the last virtual calls a load
    # makes before it parks (Shift's TEST LAP). The caller is ctx->lr, the nearest direct call.
    anchor = 'extern "C" void ps3_indirect_call(ppu_context* ctx)\n{\n'
    loader = replace_one(loader, anchor, """#include <mutex>
#include <time.h>
static volatile int s_vnew = 0;
extern "C" void nfs_vnew_arm(const char* guest)
{
    static const char* want = (const char*)-1;
    if (s_vnew || !guest) return;
    if (want == (const char*)-1) want = getenv("VCALL_NEW");
    if (want && *want && strstr(guest, want)) {
        s_vnew = 1;
        fprintf(stderr, "[VNEW] armed by '%s'\\n", guest);
    }
}
static void vnew_note(ppu_context* ctx, uint32_t target)
{
    enum { N = 1 << 17 };
    static std::mutex m;
    static uint64_t* keys; static uint8_t* tids; static int lines, max = -1; static uint64_t t0;
    const uint64_t key = ((uint64_t)target << 32) | (uint32_t)ctx->lr;
    const uint8_t tid = (uint8_t)ctx->thread_id;
#if defined(__APPLE__)
    const uint64_t now = clock_gettime_nsec_np(CLOCK_UPTIME_RAW) / 1000000u;
#else
    const uint64_t now = 0;
#endif
    std::lock_guard<std::mutex> g(m);
    if (max < 0) {
        const char* e = getenv("VCALL_NEW_MAX");
        max = e ? atoi(e) : 20000;
        keys = (uint64_t*)calloc(N, sizeof *keys); tids = (uint8_t*)calloc(N, 1); t0 = now;
    }
    if (!keys || !tids || lines >= max) return;
    uint32_t h = (uint32_t)((key * 0x9E3779B97F4A7C15ull) >> 40) ^ tid;
    for (int i = 0; i < N; i++, h++) {
        h &= N - 1;
        if (keys[h] == key && tids[h] == tid) return;
        if (!keys[h]) { keys[h] = key; tids[h] = tid; break; }
    }
    lines++;
    fprintf(stderr, "[VNEW] +%llu ms tid %u call %08X near %08X this %08X\\n", (unsigned long long)(now - t0),
            (unsigned)ctx->thread_id, target, (uint32_t)ctx->lr, (uint32_t)ctx->gpr[3]);
}
""" + anchor + "    if (__builtin_expect(s_vnew, 0)) vnew_note(ctx, (uint32_t)ctx->ctr);\n")
    # tvOS has no sbrk: treat the program break as 0 there (no chunk is skipped by the trap).
    anchor = "uintptr_t brk_now = (uintptr_t)sbrk(0);"
    loader = replace_one(loader, anchor, """#if defined(__ENVIRONMENT_TV_OS_VERSION_MIN_REQUIRED__)
    uintptr_t brk_now = 0;
#else
    """ + anchor + """
#endif""")
    # The guest stack dump reads up to 2.8 KB above sp. With the stack guard, the page above a thread's
    # stack can be the next stack's uncommitted guard, and the dump itself crashed Carbon on its first
    # null call (5 Dec). Check each page it reads first.
    anchor = 'extern "C" void ppu_dump_guest_stack(ppu_context* ctx, const char* tag)\n{'
    start = loader.index(anchor)
    end = loader.index("\n}\n", start)
    body = loader[start:end].replace("vm_oob(", "gstack_oob(")
    loader = loader[:start] + """#if defined(__APPLE__)
#include <mach/mach.h>
#endif
static int gstack_oob(uint32_t a, uint32_t n)
{
    if (vm_oob(a, n)) return 1;
#if defined(__APPLE__)
    static __thread uint32_t ok_page = 0xFFFFFFFFu;
    for (uint32_t p = a & ~0xFFFu, last = (a + n - 1) & ~0xFFFu; ; p += 0x1000u) {
        if (p != ok_page) {
            uint8_t b; vm_size_t got = 0;
            if (vm_read_overwrite(mach_task_self(), (vm_address_t)(vm_base + p), 1, (vm_address_t)&b, &got) != KERN_SUCCESS || got != 1)
                return 1;
            ok_page = p;
        }
        if (p == last) break;
    }
#endif
    return 0;
}
""" + body + loader[end:]
    loader_path = out / "ppu_loader.cpp"
    if not loader_path.exists() or loader_path.read_text() != loader:
        loader_path.write_text(loader)
    for name, relative, *patches in [
        ("cellAudio.c", "libs/audio/cellAudio.c", "audio-port-clock.patch", "audio-producer-stats.patch", "audio-event-index.patch"),
        ("sys_event.c", "runtime/syscalls/sys_event.c", "audio-receiver-qos.patch", "audio-receiver-stats.patch", "audio-event-index-receive.patch",
         "audio-receiver-wait.patch"),
        ("cellSaveData.c", "libs/system/cellSaveData.c", "savedata-stat-end.patch"),
        ("nfs_spu_dma.h", "runtime/spu/spu_dma.h", "spu-dma-poll.patch", "spu-dma-stack-guard.patch"),
        ("cellGame.c", "libs/system/cellGame.c", "hdd-game-data.patch", "game-long-paths.patch"),
        ("cellNetCtl.c", "libs/network/cellNetCtl.c", "netctl-log-level.patch", "netctl-netstart-offline.patch"),
        ("cellOvis.c", "libs/misc/cellOvis.c", "ovis-table-size.patch"),
        ("main.cpp", "templates/project/main.cpp", "runner-fifo-wakeup.patch", "runner-background-park.patch"),
        ("sys_memory.c", "runtime/syscalls/sys_memory.c", "memory-containers.patch", "memory-alloc-log.patch",
         "memory-container-legacy-numbers.patch"),
        ("lv2_register.c", "runtime/syscalls/lv2_register.c", "spu-group-members.patch", "spu-thread-qos.patch",
         "spu-thread-image-match.patch", "spu-event-ports.patch"),
        ("sys_ppu_thread.c", "runtime/syscalls/sys_ppu_thread.c", "ppu-thread-qos.patch", "ppu-stack-guard.patch",
         "freeze-dump-file.patch", "ppu-yield-backoff.patch"),
        ("rsx_draw_engine.h", "libs/video/rsx_draw_engine.h", "rsx-volume-interface.patch", "rsx-fp16-reinterp-interface.patch", "rsx-wb-async-interface.patch", "rsx-rtcube-interface.patch"),
        ("rsx_draw_engine.c", "libs/video/rsx_draw_engine.c", "rsx-volume-engine.patch", "rsx-scanout-timing.patch", "rsx-sampled-textures.patch", "rsx-live-render-scale.patch", "rsx-rscale-zfix.patch", "rsx-fp-gamma.patch", "rsx-surface-recycle.patch", "rsx-main-target-writeback.patch", "rsx-trace-arm.patch", "rsx-draw-debug.patch", "rsx-shadow-units.patch", "rsx-fp16-reinterp.patch", "rsx-main-rt-writeback-wide.patch", "rsx-main-rt-writeback-all.patch", "rsx-wb-async.patch", "rsx-tex-xf-units.patch", "rsx-dbt-free-unit.patch", "rsx-wb-full.patch", "rsx-rtcube.patch", "rsx-point-size.patch", "rsx-wb-every.patch"),
        ("rsx_fp_decompiler.c", "libs/video/rsx_fp_decompiler.c", "rsx-volume-shader.patch", "rsx-fp-pack-ops.patch", "rsx-fp-precision.patch"),
        ("rsx_metal_backend.m", "libs/video/rsx_metal_backend.m", "rsx-volume-metal.patch", "metal-ordered-scanout.patch", "metal-surface-views.patch", "metal-stencil-view.patch", "metal-temporal.patch", "metal-shader-cache.patch", "metal-live-upscaler.patch", "metal-frame-pace.patch", "metal-present-diag.patch", "metal-gpu-errors.patch", "metal-cube-square.patch", "metal-fp16-reinterp.patch", "metal-wb-async.patch", "metal-vp-invariant.patch", "metal-rtcube.patch"),
        ("rsx_dispatch.c", "libs/video/rsx_dispatch.c", "rsx-multisample-surface.patch"),
        ("rsx_texture_layout.c", "libs/video/rsx_texture_layout.c", "rsx-y16x16-float-remap.patch"),
        ("cellGcmSys.c", "libs/video/cellGcmSys.c", "gcm-flip-ring.patch", "gcm-explicit-address.patch",
         "gcm-default-fragments.patch", "gcm-memory-transfer.patch", "gcm-ordered-scanout.patch", "gcm-live-offset-tables.patch", "gcm-deferred-scanout.patch", "gcm-flip-pace.patch",
         "gcm-fence-backlog.patch", "gcm-io-remap.patch", "gcm-local-before-init.patch", "gcm-flip-watch.patch",
         "gcm-stall-backtrace.patch", "gcm-call-guard.patch", "gcm-inline-width.patch",
         "gcm-vblank-hold.patch", "gcm-ea-io-alias.patch", "gcm-itx-watch.patch", "gcm-guest-poke.patch", "gcm-rt-writeback-hooks.patch",
         "gcm-copy-source.patch", "gcm-wb-async.patch"),
        ("ppu_sysprx.cpp", "runtime/ppu/ppu_sysprx.cpp", "gcm-reserve-callback.patch", "mmapper-map-memory.patch",
         "lwcond-guest-timeout.patch"),
        ("cellVdec.c", "libs/codec/cellVdec.c", "vdec-native-mpeg.patch"),
        ("cellSpurs.c", "libs/spurs/cellSpurs.c", "spurs-task-claim.patch", "spurs-jobchain-resume.patch",
         "spurs-chain-done-task-queues.patch", "spurs-guard-kick.patch", "spurs-joblist.patch",
         "spurs-job-batch.patch", "spurs-task-add-lock.patch", "spurs-jc-keep.patch",
         "spurs-job-pools.patch", "spurs-chain-stats.patch", "spurs-job-async.patch"),
        ("spu_workload.c", "runtime/spu/spu_workload.c", "spu-task-claim.patch", "spu-job-fingerprint-cache.patch",
         "spu-task-mfc-release.patch", "spu-taskset-lock.patch", "spu-task-quiet.patch"),
        ("spurs_job.c", "runtime/spu/spurs_job.c", "spurs-job-staging.patch", "spurs-job-mfc-release.patch",
         "spurs-job-stats.patch"),
        ("cellMsgDialog.c", "libs/system/cellMsgDialog.c", "msgdialog-drawing-events.patch", "msgdialog-drawing-pace.patch"),
        ("ppu_hle.cpp", "runtime/ppu/ppu_hle.cpp", "hle-trace-filter.patch", "hle-bt-nid.patch"),
        # Unchanged; built from here so it finds the spu_context.h below (Build 18).
        ("spu_drain.c", "runtime/spu/spu_drain.c"),
    ]:
        with tempfile.TemporaryDirectory(dir=out) as stage:
            source = Path(stage) / name
            shutil.copyfile(sdk / relative, source)
            for patch in patches:
                patch_path = Path(__file__).parent / "patches" / patch
                subprocess.run(["patch", "-s", source, patch_path], check=True)
            patched = source.read_bytes()
        dest = out / name
        if not dest.exists() or dest.read_bytes() != patched:
            dest.write_bytes(patched)
    # CellPadCapabilityInfo has 32 words. CellPadData's 64-word limit
    # describes another structure and would overwrite the caller's frame.
    # The SDK's MEMCMD memory tool is Windows only. On Apple builds, MEMCMD=<path> gets a small
    # reader instead: the file holds one command, "rd <hexEA> [words]" (default 16, max 256),
    # and the big-endian words are printed as "[memcmd] 0xEA: w0 w1 ..." to the console and to
    # <path>.out. It runs in cellPadGetData(port 0) at most every 100 ms, like the Windows tool.
    apple_memcmd = r'''#else
static void pad_memcmd_poll(void)
{
    static int on = -1; static char path[512]; static unsigned long long next = 0; static FILE* out = NULL;
    if (on < 0) { const char* e = getenv("MEMCMD"); on = (e && *e) ? 1 : 0;
                  if (on) { snprintf(path, sizeof path, "%s", e); char op[520]; snprintf(op, sizeof op, "%s.out", e);
                            out = fopen(op, "ab"); printf("[memcmd] nfs memory reader on (%s)\n", path); fflush(stdout); } }
    if (!on) return;
    const unsigned long long now = GetTickCount64();
    if (now < next) return;
    next = now + 100;
    FILE* f = fopen(path, "rb");
    if (!f) return;
    char buf[256]; char* got = fgets(buf, sizeof buf, f);
    fclose(f);
    if (!got || !buf[0] || buf[0] == '\n' || buf[0] == '\r') return;
    { FILE* w = fopen(path, "wb"); if (w) fclose(w); }
    char cmd[16] = ""; unsigned ea = 0; int n = 16;
    if (sscanf(buf, "%15s %x %d", cmd, &ea, &n) < 2 || strcmp(cmd, "rd")) {
        printf("[memcmd] unknown command (use: rd <hexEA> [words])\n"); fflush(stdout); return; }
    if (n < 1) n = 1;
    if (n > 256) n = 256;
    ea &= ~3u;
    for (int i = 0; i < n; i += 8) {
        char line[160]; int k = snprintf(line, sizeof line, "[memcmd] 0x%08X:", ea + 4u * (unsigned)i);
        for (int j = i; j < n && j < i + 8; j++) k += snprintf(line + k, sizeof line - (size_t)k, " %08X", vm_read32(ea + 4u * (unsigned)j));
        puts(line); if (out) { fputs(line, out); fputc('\n', out); }
    }
    fflush(stdout); if (out) fflush(out);
}
'''
    cellpad_h = replace_one((sdk / "libs/input/cellPad.h").read_text(), "u32 info[CELL_PAD_MAX_CODES];", "u32 info[32];")
    cellpad_c = replace_one((sdk / "libs/input/cellPad.c").read_text(),
                            "i < CELL_PAD_MAX_CODES; i++)\n        vm_write32(info_ea",
                            "i < sizeof(info->info) / sizeof(info->info[0]); i++)\n        vm_write32(info_ea")
    cellpad_c = replace_one(cellpad_c, "#else\nstatic void pad_memcmd_poll(void) {}\n", apple_memcmd)
    for name, text in [("cellPad.h", cellpad_h), ("cellPad.c", cellpad_c)]:
        dest = out / name
        if not dest.exists() or dest.read_text() != text:
            dest.write_text(text)
    # The firmware's message-dialog button codes are NONE = -1 and INVALID = 0; the SDK has them
    # the other way round. cellMsgDialogClose answers BUTTON_NONE, and a title's callback reads 0
    # as an answer it did not get (Shift's dialog callback ignores -1 and records 0 as "not OK").
    # cellMsgDialog.c includes "cellMsgDialog.h" with quotes, so this copy beside it wins.
    text = replace_one((sdk / "libs/system/cellMsgDialog.h").read_text(),
                       "#define CELL_MSGDIALOG_BUTTON_NONE     0\n#define CELL_MSGDIALOG_BUTTON_INVALID  (-1)\n",
                       "#define CELL_MSGDIALOG_BUTTON_NONE     (-1)\n#define CELL_MSGDIALOG_BUTTON_INVALID  0\n")
    dest = out / "cellMsgDialog.h"
    if not dest.exists() or dest.read_text() != text:
        dest.write_text(text)
    # A build made before this header existed has a depfile that names only the SDK's copy, so
    # CMake would keep the old object. Keep the .c at least as new as the header so it rebuilds.
    source = out / "cellMsgDialog.c"
    if source.stat().st_mtime < dest.stat().st_mtime:
        source.touch()
    for relative, signature, change in [
        ("runtime/ppu/ppu_fs.cpp", "static void host_path(char* out, size_t cap, const char* guest)",
         "if (nfs_writable_path(guest, out, cap)) return;"),
        ("runtime/syscalls/sys_fs.c", "void sys_fs_translate_path(const char* ps3_path, char* host_path, int host_path_size)",
         "if (nfs_writable_path(ps3_path, host_path, host_path_size)) return;"),
        ("libs/filesystem/cellFs.c", "static int translate_path(const char* ps3_path, char* host_buf, size_t buf_size)",
         "if (nfs_writable_path(ps3_path, host_buf, buf_size)) return 0;"),
        ("runtime/spu/spu_channels.c", "static int spu_smc_microstep(spu_context* ctx)", None),
    ]:
        src = sdk / relative
        text = src.read_text()
        if change:
            anchor = signature + "\n{"
            text = replace_one(text, anchor, '#include "WritableMounts.h"\n' + anchor + "\n    " + change)
            if relative.endswith("ppu_fs.cpp"):
                # VCALL_NEW (ppu_loader.cpp) arms on the first guest path that names its text.
                text = replace_one(text, anchor + "\n    " + change, 'extern "C" void nfs_vnew_arm(const char* guest);\n'
                                   + anchor + "\n    nfs_vnew_arm(guest);\n    " + change)
                # Disc names dumped with a stray trailing dot (apple/WritableMounts.h).
                anchor = "    ps3_vfs_ps3game_fallback(out, cap);\n}"
                text = replace_one(text, anchor, anchor.replace("\n}", "\n    nfs_stray_dot(out, cap);\n}"))
            if relative.endswith("cellFs.c"):
                # cellFsGetFreeSize reported a fixed 1 GB off Windows. Shift's first-boot HDD install
                # wants about 1044 MB, so it said "20 MB more free space is needed" and never installed.
                # Report the host volume's real free space (statvfs on the folder, or its nearest parent).
                text = replace_one(text, "#include <sys/stat.h>\n", "#include <sys/stat.h>\n#ifndef _WIN32\n#include <sys/statvfs.h>\n#endif\n")
                anchor = "                free_blocks = (u64)(free_bytes.QuadPart / 4096);\n            }\n        }\n    }\n#endif\n"
                text = replace_one(text, anchor, anchor.replace("#endif\n", """#else
    {
        char host_path[CELL_FS_MAX_FS_PATH_LENGTH];
        struct statvfs vfs;
        if (translate_path(gpath(path), host_path, sizeof(host_path)) == 0) {
            int ok = statvfs(host_path, &vfs) == 0;
            char *slash;
            while (!ok && (slash = strrchr(host_path, '/')) && slash != host_path) {
                *slash = 0;
                ok = statvfs(host_path, &vfs) == 0;
            }
            if (ok) free_blocks = (u64)vfs.f_bavail * vfs.f_frsize / 4096;
        }
        printf("[cellFs] GetFreeSize: %llu MB free\\n", (unsigned long long)(free_blocks / 256));
    }
#endif
"""))
        else:
            text = replace_one(text, '#include "spu_dma.h"', '#include "nfs_spu_dma.h"')
            # NFS_DMA_GUARD (apple/StackGuard.c): note the PPU stwcx./stdcx. that write a job queue line,
            # to name the PPU thread that queued a job that DMAs into a stack.
            anchor = "void dep_note(uint32_t ea, uint32_t oldv, uint32_t newv, uint32_t kind, uint32_t pc, uint32_t who)\n{"
            text = replace_one(text, anchor, anchor + """
    if (kind == 4u && g_nfs_sg_on > 0) nfs_sg_cas_note(ea, pc, who);""")
            # Jobs and tasks run on a stack-local spu_context and never gave their MFC slot back, so the
            # 256 slots were all taken within seconds. After that every context shared the fallback
            # engine, and each channel op scanned the table and took the claim lock (Shift's race: a
            # quarter of a core blocked on that lock). spurs_job.c releases its context's slot
            # (spurs-job-mfc-release.patch); a task thread or a sync dispatch, which does not see the
            # context, releases every slot held by a context below a frame of its own stack.
            anchor = "        s_mfc_slots[i].ctx = NULL;\n        break;\n    }\n    ReleaseSRWLockExclusive(&s_mfc_claim_lock);\n}\n"
            text = replace_one(text, anchor, anchor + """
#if defined(__APPLE__)
#include <pthread.h>
/* Release the slots of every context on this thread's stack below `top` (a
 * frame of the caller's, called once the jobs it ran have returned). A `top`
 * that is not on the thread's own pthread stack releases nothing. */
void spu_mfc_release_stack_below(const void* top)
{
    pthread_t self = pthread_self();
    uintptr_t hi = (uintptr_t)pthread_get_stackaddr_np(self);
    uintptr_t lo = hi - (uintptr_t)pthread_get_stacksize_np(self);
    uintptr_t t = (uintptr_t)top;
    if (t <= lo || t > hi) return;
    AcquireSRWLockExclusive(&s_mfc_claim_lock);
    for (int i = 0; i < SPU_MAX_CONTEXTS; i++) {
        uintptr_t c = (uintptr_t)s_mfc_slots[i].ctx;
        if (c >= lo && c < t) s_mfc_slots[i].ctx = NULL;
    }
    ReleaseSRWLockExclusive(&s_mfc_claim_lock);
}
#else
void spu_mfc_release_stack_below(const void* top) { (void)top; }
#endif
""")
            # NFS_LLAR_ACQ (default on; apple/StackGuard.h): an acquire fence right after GETLLAR reads the lock line,
            # on the re-poll fast path (after the compare) and on the full path (after the copy), so the SPU's next
            # reads (the job descriptor) cannot be served before the line it just read.
            fence = "if (g_nfs_llar_acq) __atomic_thread_fence(__ATOMIC_ACQUIRE);   /* NFS_LLAR_ACQ */"
            anchor = "memcmp(mem, ctx->resv_line, MFC_ATOMIC_LINE) == 0) {\n              yz_lockstep_tick(ctx);"
            text = replace_one(text, anchor, anchor.replace("{\n", "{\n              " + fence + "\n"))
            anchor = "memcpy(ls, mem, MFC_ATOMIC_LINE);              /* line -> local store */"
            text = replace_one(text, anchor, anchor + "\n        " + fence)
            # A CRT exit builds its `stop` on the stack, in high local store. A branch into the first
            # 0x200 bytes lands on data (Rivals' job kernel keeps its 128-byte parameter block at LS 0),
            # so it is a bad branch, not an exit: name where it came from before the thread ends.
            anchor = "            if ((w >> 21) == 0u) {                 /* stop / stopd */\n"
            text = replace_one(text, anchor, anchor + """                if (p0 < 0x200u) {
                    static int _nb = 0;
                    if (_nb++ < 4) {
                        extern unsigned spu_recent_pcs(uint32_t*, unsigned);
                        uint32_t rp[32]; unsigned rn = spu_recent_pcs(rp, 32);
                        fprintf(stderr, "[spu] img=%d low-LS branch to 0x%05X (word 0x%08X) lr=0x%05X r10=0x%05X r3=0x%08X\\n      recent:",
                                ctx->image_id, p0, w, ctx->gpr[0]._u32[0] & SPU_LS_MASK, ctx->gpr[10]._u32[0] & SPU_LS_MASK,
                                ctx->gpr[3]._u32[0]);
                        for (unsigned q = 0; q < rn; q++) fprintf(stderr, " 0x%05X", rp[q]);
                        fprintf(stderr, "\\n      gpr:");
                        for (int r = 1; r < 16; r++) fprintf(stderr, " r%d=%08X", r, ctx->gpr[r]._u32[0]);
                        for (int r = 16; r < 128; r++)
                            if (ctx->gpr[r]._u32[0]) fprintf(stderr, " r%d=%08X", r, ctx->gpr[r]._u32[0]);
                        fprintf(stderr, "\\n      resident_ovl=%d", (int)ctx->resident_ovl);
                        { static const uint32_t at[] = { 0x00000u, 0x00080u, 0x3EF80u, 0x3EF90u, 0x3EFD0u };
                          for (unsigned k = 0; k < sizeof at / sizeof at[0]; k++) {
                              fprintf(stderr, "\\n      LS[0x%05X]:", at[k]);
                              for (uint32_t o = 0; o < 32; o += 4)
                                  fprintf(stderr, " %02X%02X%02X%02X", ctx->ls[at[k]+o], ctx->ls[at[k]+o+1],
                                          ctx->ls[at[k]+o+2], ctx->ls[at[k]+o+3]);
                          } }
                        fprintf(stderr, "\\n");
                        { const char* d = getenv("SPU_LOWBR_DUMP");   /* <dir>: write the whole LS */
                          if (d) { char pth[1024]; snprintf(pth, sizeof pth, "%s/lowbr-ls-%d.bin", d, _nb);
                                   FILE* f = fopen(pth, "wb");
                                   if (f) { fwrite(ctx->ls, 1, SPU_LS_SIZE, f); fclose(f);
                                            fprintf(stderr, "      LS written to %s\\n", pth); } } }
                        fflush(stderr);
                    }
                }
""")
            # The guest observes elapsed decrementer ticks. Darwin's continuous
            # raw clock advances through sleep and avoids a wall-clock conversion
            # on each SPU channel poll. SDK checkpoint timestamps use POSIX time.
            text = replace_one(text, """    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
#if defined(__APPLE__)
    { extern volatile int64_t g_ss_clock_off_ns;   /* sys_timer.c: save states (dec_base_ns is saved) */
      return (uint64_t)ts.tv_sec * 1000000000ull + (uint64_t)ts.tv_nsec + (uint64_t)g_ss_clock_off_ns; }
#else""", """#if defined(__APPLE__)
    extern volatile int64_t g_ss_clock_off_ns;
    extern int g_ss_on;
    if (g_ss_on) return clock_gettime_nsec_np(CLOCK_MONOTONIC) + (uint64_t)g_ss_clock_off_ns;
    return clock_gettime_nsec_np(CLOCK_MONOTONIC_RAW);
#else
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);""")
            # NFS_SPU_IDLE=<yield after>:<sleep after>:<sleep us>[:<work reads>[:<spinners>]]
            # (unset = off).
            # ProStreet's six Job Manager workers wait for queue work in a
            # decrementer delay loop (rdch $ch8 again and again for up to 127
            # ticks, then poll the queue). On hardware that spin is free; here
            # it kept six host cores busy and starved the render threads.
            # Three decrementer reads in a row from the same rdch, each within
            # NFS_SPU_IDLE_SITE ns (default 2000) of the last, with no other
            # channel read between them, mean "just waiting". (The jobs read
            # the decrementer too, to time themselves; those reads are not
            # waits, and parking there made the race sound late.) After <yield after> such waits
            # with no work in between, yield; after <sleep after> (0 = never),
            # sleep <sleep us> microseconds. More than <work reads> other channel
            # reads between two waits (default 24), or 1 ms, count as work and
            # reset the count.
            # <spinners> above 0: past <sleep after>, at most that many idle
            # workers keep polling (and yield); the others park for up to
            # <sleep us>. A polling worker that claims a job (it reads the
            # atomic status) or starts other work wakes one parked worker,
            # which takes over the polling.
            text = replace_one(text, """    uint64_t t0 = spu_lp_begin();
    u128 r = spu_rdch_impl(ctx, channel);
    spu_lp_end(t0, LP_RDCH);
    return r;""", """    uint64_t t0 = spu_lp_begin();
    if (channel == SPU_RdDec) nfs_spu_dec_wait(ctx, __builtin_return_address(0));
    else {
        nfs_dec_run = 0;
        if (__builtin_expect(nfs_dec_spin, 0) && (channel == MFC_RdAtomicStat || ++nfs_dec_other > (uint32_t)nfs_dec_work))
            nfs_spu_dec_busy();
        else if (!nfs_dec_spin) nfs_dec_other++;
    }
    u128 r = spu_rdch_impl(ctx, channel);
    spu_lp_end(t0, LP_RDCH);
    return r;""")
            text = replace_one(text, "static u128 spu_rdch_impl(spu_context* ctx, uint32_t channel);\n", """static u128 spu_rdch_impl(spu_context* ctx, uint32_t channel);
#include <sched.h>
#include <time.h>
#include <pthread.h>
static SPU_THREAD_LOCAL uint32_t nfs_dec_run, nfs_dec_other, nfs_dec_level, nfs_dec_spin;
static SPU_THREAD_LOCAL uint64_t nfs_dec_last_ns;
/* NFS_SPU_IDLE_LOG=<seconds>: per SPU thread group, how often the idle waits yield and park.
   NFS_SPU_IDLE_SKIP=<group id>[,<group id>...] (hex): these groups only yield, never park. */
static SPU_THREAD_LOCAL int nfs_dec_slot = -1, nfs_dec_noprk;
static int nfs_dec_nslots, nfs_dec_log_s = -1;
static uint32_t nfs_dec_grp[16];
static uint64_t nfs_dec_st[16][6];   /* waits, yields, parks, park us, work resets, claims */
static uint64_t nfs_dec_next_log;
#define NFS_DEC_ST(i, v) do { if (nfs_dec_log_s > 0 && nfs_dec_slot >= 0) __atomic_fetch_add(&nfs_dec_st[nfs_dec_slot][i], (v), __ATOMIC_RELAXED); } while (0)
static int nfs_dec_on = -1, nfs_dec_yield_after, nfs_dec_sleep_after, nfs_dec_sleep_us, nfs_dec_work = 24, nfs_dec_spinners;
static int nfs_dec_nspin, nfs_dec_nparked;
/* NFS_SPU_POLL=any: any idle worker may take the polling role (the rule before Build 12).
   Default: only a worker that has run a job (nfs_spu_ran_job in apple/NativeSpu.c). */
static int nfs_dec_poll_any;
static inline int nfs_dec_may_poll(void)
{
    extern int nfs_spu_ran_job(void);
    return nfs_dec_poll_any || nfs_spu_ran_job();
}
static pthread_mutex_t nfs_dec_mu = PTHREAD_MUTEX_INITIALIZER;
static pthread_cond_t nfs_dec_cv = PTHREAD_COND_INITIALIZER;
/* This polling worker found work: give up the polling role and wake a parked worker to take it. */
static void nfs_spu_dec_busy(void)
{
    nfs_dec_spin = 0;
    NFS_DEC_ST(5, 1);
    nfs_dec_other = (uint32_t)nfs_dec_work + 1;   /* the next wait starts a new idle stretch */
    __atomic_fetch_sub(&nfs_dec_nspin, 1, __ATOMIC_ACQ_REL);
    if (__atomic_load_n(&nfs_dec_nparked, __ATOMIC_ACQUIRE) > 0) {
        pthread_mutex_lock(&nfs_dec_mu);
        pthread_cond_signal(&nfs_dec_cv);
        pthread_mutex_unlock(&nfs_dec_mu);
    }
}
/* Park sites for NFS_SPU_IDLE_LOG: where (host return address) the parked waits came from. */
static void *nfs_dec_site_ra[16];
static uint64_t nfs_dec_site_n[16];
static void nfs_dec_note_site(void *ra)
{
    for (int i = 0; i < 16; i++) {
        void *cur = __atomic_load_n(&nfs_dec_site_ra[i], __ATOMIC_ACQUIRE);
        if (!cur) { void *z = NULL; if (!__atomic_compare_exchange_n(&nfs_dec_site_ra[i], &z, ra, 0, __ATOMIC_ACQ_REL, __ATOMIC_ACQUIRE)) cur = z; else cur = ra; }
        if (cur == ra) { __atomic_fetch_add(&nfs_dec_site_n[i], 1, __ATOMIC_RELAXED); return; }
    }
}
static SPU_THREAD_LOCAL void *nfs_dec_ra;
static SPU_THREAD_LOCAL uint64_t nfs_dec_rt;
static int nfs_dec_site_gap_ns = -1;
static void nfs_spu_dec_wait(spu_context* ctx, void *ra)
{
    if (__builtin_expect(nfs_dec_on < 0, 0)) {
        const char *e = getenv("NFS_SPU_IDLE");
        nfs_dec_on = e && sscanf(e, "%d:%d:%d:%d:%d", &nfs_dec_yield_after, &nfs_dec_sleep_after, &nfs_dec_sleep_us, &nfs_dec_work,
                                 &nfs_dec_spinners) >= 3 &&
                     nfs_dec_yield_after > 0 && nfs_dec_sleep_after >= 0 && nfs_dec_sleep_us >= 0 && nfs_dec_work >= 0 &&
                     nfs_dec_spinners >= 0;
        if (nfs_dec_on)
            fprintf(stderr, "[nfs] SPU idle waits: yield after %d, sleep %d us after %d, work above %d reads, %d polling (NFS_SPU_IDLE)\\n",
                    nfs_dec_yield_after, nfs_dec_sleep_us, nfs_dec_sleep_after, nfs_dec_work, nfs_dec_spinners);
        { const char *pa = getenv("NFS_SPU_POLL"); nfs_dec_poll_any = pa && !strcmp(pa, "any"); }
        if (nfs_dec_on && nfs_dec_spinners)
            fprintf(stderr, "[nfs] SPU idle waits: the polling role goes to %s (NFS_SPU_POLL)\\n",
                    nfs_dec_poll_any ? "any idle worker" : "workers that have run a job");
    }
    if (!nfs_dec_on) return;
    /* A wait is three reads from one place in the SPU code (the same rdch), each within
       NFS_SPU_IDLE_SITE ns of the last (default 2000; 0 = any three reads in a row, the rule before Build 10).
       ProStreet's jobs read the clock to time themselves, between short bits of work; counting
       those as waits parked workers in the middle of jobs and made the race sound late. */
    if (__builtin_expect(nfs_dec_site_gap_ns < 0, 0)) { const char *g = getenv("NFS_SPU_IDLE_SITE"); nfs_dec_site_gap_ns = g ? atoi(g) : 2000;
        if (nfs_dec_site_gap_ns > 0) fprintf(stderr, "[nfs] SPU idle waits: same rdch, reads within %d ns (NFS_SPU_IDLE_SITE)\\n", nfs_dec_site_gap_ns); }
    if (nfs_dec_site_gap_ns > 0) {
        const uint64_t t = clock_gettime_nsec_np(CLOCK_MONOTONIC_RAW);
        if (ra != nfs_dec_ra || t - nfs_dec_rt > (uint64_t)nfs_dec_site_gap_ns) { nfs_dec_ra = ra; nfs_dec_run = 1; }
        nfs_dec_rt = t;
    }
    if (++nfs_dec_run != 3) return;
    { extern void nfs_job_idle(void); nfs_job_idle(); }   /* job timing: this worker's job run ended */
    const uint64_t now = clock_gettime_nsec_np(CLOCK_MONOTONIC_RAW);
    if (__builtin_expect(nfs_dec_slot < 0, 0)) {
        if (nfs_dec_log_s < 0) { const char *l = getenv("NFS_SPU_IDLE_LOG"); nfs_dec_log_s = l ? atoi(l) : 0; }
        nfs_dec_slot = __atomic_fetch_add(&nfs_dec_nslots, 1, __ATOMIC_ACQ_REL) & 15;
        nfs_dec_grp[nfs_dec_slot] = ctx->spu_group_id;
        const char *k = getenv("NFS_SPU_IDLE_SKIP");
        for (const char *q = k; q && *q; ) {
            char *end; unsigned long g = strtoul(q, &end, 16);
            if (end == q) break;
            if (g == ctx->spu_group_id) nfs_dec_noprk = 1;
            q = *end ? end + 1 : end;
        }
        fprintf(stderr, "[nfs] SPU idle slot %d = group 0x%x spu %u%s\\n", nfs_dec_slot, ctx->spu_group_id, ctx->spu_id,
                nfs_dec_noprk ? " (yield only, NFS_SPU_IDLE_SKIP)" : "");
    }
    NFS_DEC_ST(0, 1);
    if (nfs_dec_log_s > 0) {
        uint64_t due = __atomic_load_n(&nfs_dec_next_log, __ATOMIC_RELAXED);
        if (!due) __atomic_compare_exchange_n(&nfs_dec_next_log, &due, now + (uint64_t)nfs_dec_log_s * 1000000000ull, 0, __ATOMIC_ACQ_REL, __ATOMIC_RELAXED);
        else if (now >= due && __atomic_compare_exchange_n(&nfs_dec_next_log, &due, now + (uint64_t)nfs_dec_log_s * 1000000000ull, 0, __ATOMIC_ACQ_REL, __ATOMIC_RELAXED)) {
            char line[1024]; int n = snprintf(line, sizeof line, "[nfs-idle] per %ds (waits/yields/parks/park ms/work/claims):", nfs_dec_log_s);
            int ns = __atomic_load_n(&nfs_dec_nslots, __ATOMIC_ACQUIRE); if (ns > 16) ns = 16;
            for (int i = 0; i < ns && n < (int)sizeof line - 96; i++) {
                uint64_t v[6]; for (int j = 0; j < 6; j++) v[j] = __atomic_exchange_n(&nfs_dec_st[i][j], 0, __ATOMIC_ACQ_REL);
                n += snprintf(line + n, sizeof line - n, " g%x %llu/%llu/%llu/%llu/%llu/%llu", nfs_dec_grp[i], (unsigned long long)v[0],
                              (unsigned long long)v[1], (unsigned long long)v[2], (unsigned long long)(v[3] / 1000), (unsigned long long)v[4],
                              (unsigned long long)v[5]);
            }
            fprintf(stderr, "%s\\n", line);
            { extern const struct mach_header *_dyld_get_image_header(uint32_t);
              const uintptr_t base = (uintptr_t)_dyld_get_image_header(0);
              n = snprintf(line, sizeof line, "[nfs-idle] park sites (offset in the app binary: parks):");
              for (int i = 0; i < 16 && n < (int)sizeof line - 48; i++) {
                  void *r = __atomic_load_n(&nfs_dec_site_ra[i], __ATOMIC_ACQUIRE); if (!r) break;
                  n += snprintf(line + n, sizeof line - n, " 0x%lx:%llu", (unsigned long)((uintptr_t)r - base),
                                (unsigned long long)__atomic_exchange_n(&nfs_dec_site_n[i], 0, __ATOMIC_ACQ_REL));
              }
              fprintf(stderr, "%s\\n", line); }
            { extern void nfs_job_log(int); nfs_job_log(nfs_dec_log_s); }
        }
    }
    /* Real work in between: many other channel reads, or a long gap. */
    if (nfs_dec_other > (uint32_t)nfs_dec_work || now - nfs_dec_last_ns > 1000000ull) {
        if (nfs_dec_level) NFS_DEC_ST(4, 1);
        nfs_dec_level = 0;
        if (nfs_dec_spin) { nfs_dec_spin = 0; __atomic_fetch_sub(&nfs_dec_nspin, 1, __ATOMIC_ACQ_REL); }
    }
    nfs_dec_other = 0;
    if (nfs_dec_level < 0xFFFFu) nfs_dec_level++;
    if (nfs_dec_sleep_after && nfs_dec_sleep_us && nfs_dec_level >= (uint32_t)nfs_dec_sleep_after && !nfs_dec_noprk) {
        if (!nfs_dec_spinners) {
            struct timespec ts = { 0, (long)nfs_dec_sleep_us * 1000L };
            NFS_DEC_ST(2, 1);
            if (nfs_dec_log_s > 0) nfs_dec_note_site(ra);
            nanosleep(&ts, NULL);
            NFS_DEC_ST(3, clock_gettime_nsec_np(CLOCK_MONOTONIC_RAW) - now);
        } else if (nfs_dec_spin) {
            NFS_DEC_ST(1, 1);
            sched_yield();
        } else if (nfs_dec_may_poll() && __atomic_add_fetch(&nfs_dec_nspin, 1, __ATOMIC_ACQ_REL) <= nfs_dec_spinners) {
            nfs_dec_spin = 1;
            NFS_DEC_ST(1, 1);
            sched_yield();
        } else {
            if (nfs_dec_may_poll()) __atomic_fetch_sub(&nfs_dec_nspin, 1, __ATOMIC_ACQ_REL);
            struct timespec rel = { nfs_dec_sleep_us / 1000000, (long)(nfs_dec_sleep_us % 1000000) * 1000L };
            pthread_mutex_lock(&nfs_dec_mu);
            __atomic_fetch_add(&nfs_dec_nparked, 1, __ATOMIC_ACQ_REL);
            NFS_DEC_ST(2, 1);
            if (nfs_dec_log_s > 0) nfs_dec_note_site(ra);
            pthread_cond_timedwait_relative_np(&nfs_dec_cv, &nfs_dec_mu, &rel);
            __atomic_fetch_sub(&nfs_dec_nparked, 1, __ATOMIC_ACQ_REL);
            pthread_mutex_unlock(&nfs_dec_mu);
            NFS_DEC_ST(3, clock_gettime_nsec_np(CLOCK_MONOTONIC_RAW) - now);
        }
    } else if (nfs_dec_level >= (uint32_t)nfs_dec_yield_after) {
        NFS_DEC_ST(1, 1);
        sched_yield();
    }
    nfs_dec_last_ns = clock_gettime_nsec_np(CLOCK_MONOTONIC_RAW);
}
""")
            # Build 15 exact check of the sound jobs' rc twins (NFS_SND_VERIFY, apple/NativeSpu.c).
            # spu_wrch / spu_rdch / spu_rchcnt first ask nfs_chv_* when g_nfs_chv_any is set (only with
            # NFS_SND_VERIFY); spu_stop and the non-local exits (spu_halt_jump) tell it too.
            # Off: one load of g_nfs_chv_any per call; the old bodies are inlined as before.
            # Mac only (TARGET_OS_OSX): on iOS NFS_CHV_ANY is 0, so the hooks compile away.
            # spu_rdch's idle detector gets the lifted call site as a parameter, so it sees the same address.
            text = replace_one(text, '#include "nfs_spu_dma.h"', """#include "nfs_spu_dma.h"
#include <TargetConditionals.h>
extern int g_nfs_chv_any;
#if TARGET_OS_OSX
#define NFS_CHV_ANY __builtin_expect(g_nfs_chv_any, 0)
#else
#define NFS_CHV_ANY 0
#endif
void nfs_chv_wrch(spu_context*, uint32_t, u128, void (*)(spu_context*, uint32_t, u128));
u128 nfs_chv_rdch(spu_context*, uint32_t, void*, u128 (*)(spu_context*, uint32_t, void*));
uint32_t nfs_chv_rchcnt(spu_context*, uint32_t, uint32_t (*)(spu_context*, uint32_t));
void nfs_chv_stop(spu_context*);
void nfs_chv_leave(int);
/* Build 15 exact check of any job's rc twins (NFS_VFY_JOBS): 1 = this thread gets the original lifted code,
   2 = the rc twins, 0 = as SPU_REGCACHE says. Set only by the check (apple/NativeSpu.c); Mac only. */
extern _Thread_local int g_nfs_rc_force;
/* 1 on the check's helper threads. They run outside spu_run_with_halt (no halt frame), so the non-local
   returns that need one (restart dispatch, stack reset, taskset resume) would be skipped there while the game
   thread takes them. With this they take the same exit, and the check compares both paths at that point. */
extern _Thread_local int g_nfs_chv_helper;
#define NFS_CHV_HELPER (NFS_CHV_ANY && g_nfs_chv_helper)""")
            text = replace_one(text, "int spu_rc_active(void)\n{\n", """int spu_rc_active(void)
{
    if (NFS_CHV_ANY && g_nfs_rc_force) return g_nfs_rc_force == 2;
""")
            rc_now = "(s_rc_state == 2 && s_rc_mode == 1) ? 1 : spu_rc_active()"
            if text.count(rc_now) != 3:
                raise ValueError(f"SDK sources differ at {rc_now!r}")
            text = text.replace(rc_now, "(!NFS_CHV_ANY || !g_nfs_rc_force) && s_rc_state == 2 && s_rc_mode == 1 ? 1 : spu_rc_active()")
            text = replace_one(text, "    g_spu_trampoline_fn = 0;\n    if (s_spu_halt_armed) spu_halt_jump(2);\n",
                               "    g_spu_trampoline_fn = 0;\n    if (s_spu_halt_armed || NFS_CHV_HELPER) spu_halt_jump(2);\n")
            text = replace_one(text, "if (!ctx->host_depth || !s_spu_halt_armed || ctx->policy_mode) return;",
                               "if (!ctx->host_depth || !(s_spu_halt_armed || NFS_CHV_HELPER) || ctx->policy_mode) return;")
            text = replace_one(text, "            s_spu_halt_armed && !ctx->policy_mode) {",
                               "            (s_spu_halt_armed || NFS_CHV_HELPER) && !ctx->policy_mode) {")
            text = replace_one(text, "static void spu_halt_jump(int code)\n{\n", """static void spu_halt_jump(int code)
{
    if (NFS_CHV_ANY) nfs_chv_leave(code);
""")
            text = replace_one(text, "void spu_stop(spu_context* ctx)\n{\n", """void spu_stop(spu_context* ctx)
{
    if (NFS_CHV_ANY) nfs_chv_stop(ctx);
""")
            text = replace_one(text, "void spu_wrch(spu_context* ctx, uint32_t channel, u128 value)\n{\n", """static inline __attribute__((always_inline)) void nfs_wrch_body(spu_context* ctx, uint32_t channel, u128 value);
static void nfs_wrch_orig(spu_context* ctx, uint32_t channel, u128 value) { nfs_wrch_body(ctx, channel, value); }
void spu_wrch(spu_context* ctx, uint32_t channel, u128 value)
{
    if (NFS_CHV_ANY) { nfs_chv_wrch(ctx, channel, value, nfs_wrch_orig); return; }
    nfs_wrch_body(ctx, channel, value);
}
static inline __attribute__((always_inline)) void nfs_wrch_body(spu_context* ctx, uint32_t channel, u128 value)
{
""")
            text = replace_one(text, "u128 spu_rdch(spu_context* ctx, uint32_t channel)\n{\n", """static inline __attribute__((always_inline)) u128 nfs_rdch_body(spu_context* ctx, uint32_t channel, void* nfs_ra);
static u128 nfs_rdch_orig(spu_context* ctx, uint32_t channel, void* nfs_ra) { return nfs_rdch_body(ctx, channel, nfs_ra); }
u128 spu_rdch(spu_context* ctx, uint32_t channel)
{
    if (NFS_CHV_ANY) return nfs_chv_rdch(ctx, channel, __builtin_return_address(0), nfs_rdch_orig);
    return nfs_rdch_body(ctx, channel, __builtin_return_address(0));
}
static inline __attribute__((always_inline)) u128 nfs_rdch_body(spu_context* ctx, uint32_t channel, void* nfs_ra)
{
""")
            text = replace_one(text, "nfs_spu_dec_wait(ctx, __builtin_return_address(0));", "nfs_spu_dec_wait(ctx, nfs_ra);")
            text = replace_one(text, "uint32_t spu_rchcnt(spu_context* ctx, uint32_t channel)\n{\n", """static inline __attribute__((always_inline)) uint32_t nfs_rchcnt_body(spu_context* ctx, uint32_t channel);
static uint32_t nfs_rchcnt_orig(spu_context* ctx, uint32_t channel) { return nfs_rchcnt_body(ctx, channel); }
uint32_t spu_rchcnt(spu_context* ctx, uint32_t channel)
{
    if (NFS_CHV_ANY) return nfs_chv_rchcnt(ctx, channel, nfs_rchcnt_orig);
    return nfs_rchcnt_body(ctx, channel);
}
static inline __attribute__((always_inline)) uint32_t nfs_rchcnt_body(spu_context* ctx, uint32_t channel)
{
""")
            # stop+4 is a lifted entry. Let the indirect dispatcher resolve its
            # currently resident image, including images uploaded by another SPU job.
            start_recv = text.index("                uint32_t next = cont;")
            end_recv = text.index("                g_spu_trampoline_fn = spu_indirect_branch;", start_recv)
            text = text[:start_recv] + "                ctx->pc = cont;\n" + text[end_recv:]
            # The reference fork also has a small instruction executor for
            # self-modifying SPU overlays. Treat misses just like the full fallback.
            anchor = "    if (!fn && !ctx->policy_mode && ctx->pc >= SPU_JM2_KERNEL_BASE) {"
            text = replace_one(text, anchor, """
    if (!fn) {
        extern spu_fn spu_plug_lookup(spu_context *ctx, uint32_t pc);
        fn = spu_plug_lookup(ctx, ctx->pc);
    }
""" + anchor)
            start_fallback = text.index("        /* SPU_INTERP_UNLIFTED=1:")
            end_fallback = text.index("        spu_halt(ctx);",start_fallback)
            text = text[:start_fallback] + "        spu_interp_run(ctx, ctx->pc);\n" + text[end_fallback:]
            start = text.index(signature)
            end = text.index("\n}\n", start) + len("\n}")
            text = replace_one(text, text[start:end], signature + "\n{\n    spu_interp_run(ctx, ctx->pc);\n    return 1;\n}")
        dest = out / src.name
        if not dest.exists() or dest.read_text() != text:
            dest.write_text(text)
    # Build 18: the SPU hot block (trampoline fn + irq_live_n) in two pthread TSD slots instead of a Darwin __thread,
    # the same trick as Build 13's job offset (apple/SpuFragDelta.h). The port's runtime files in this directory
    # (spu_drain.c, nfs_spu_dma.h) find this copy first; lifted SPU code and NativeSpu.c get it with -include
    # (CMakeLists.txt), and its include guard turns the SDK's own spu_context.h into a no-op there.
    # The __thread block is renamed nfs_hot_tlv, so a file that still uses the SDK header's g_spu_hot_tls
    # fails to link instead of using other storage. NFS_HOT_TSD=0 keeps the __thread block (apple/NativeSpu.c).
    header = (sdk / "runtime/spu/spu_context.h").read_text()
    header = replace_one(header, '#include "../../include/ps3emu/ps3types.h"',
                         f'#include "{(sdk / "include/ps3emu/ps3types.h").resolve()}"')
    header = replace_one(header, """extern __thread spu_hot_tls g_spu_hot_tls;
#  define SPU_HOT_TLS 1
#  define SPU_HOT_TLS_DEFINE __thread spu_hot_tls g_spu_hot_tls
""", """/* NFS Build 18 (tools/prepare_runtime.py): the block lives in two consecutive pthread TSD slots made before
 * main (apple/NativeSpu.c): tramp in slot k, irq_live_n in slot k+1. An access is TPIDRRO_EL0 (the TSD base,
 * low 3 bits masked) plus the key: no _tlv_get_addr call. Both slots start at 0 in every thread, like the
 * __thread block. Same values, same thread; only the storage moved. With NFS_HOT_TSD=0, or if the startup
 * check fails, nfs_hot_slot stays 0 and every access uses the old __thread block (nfs_hot_tlv). */
extern __thread spu_hot_tls nfs_hot_tlv;
extern unsigned long nfs_hot_slot;
static inline __attribute__((always_inline)) spu_hot_tls *nfs_hot_ptr(void)
{
#  if defined(__aarch64__)
    const unsigned long k = nfs_hot_slot;
    if (__builtin_expect(k != 0, 1)) {
        uintptr_t tsd;
        __asm__("mrs %0, TPIDRRO_EL0" : "=r"(tsd));
        return (spu_hot_tls *)((void **)(tsd & ~(uintptr_t)7) + k);
    }
#  endif
    return &nfs_hot_tlv;
}
#  define g_spu_hot_tls (*nfs_hot_ptr())
#  define SPU_HOT_TLS 1
#  define SPU_HOT_TLS_DEFINE __thread spu_hot_tls nfs_hot_tlv
""")
    dest = out / "spu_context.h"
    if not dest.exists() or dest.read_text() != header:
        dest.write_text(header)
        # The files here that include it by name (spu_channels.c through nfs_spu_dma.h) may still have a
        # dependency list that names the SDK header, so ninja would not rebuild them. Touch them.
        for other in sorted(out.iterdir()):
            if other.suffix in (".c", ".h") and other.name != dest.name:
                text = other.read_text(errors="ignore")
                if '"spu_context.h"' in text or '"nfs_spu_dma.h"' in text:
                    other.touch()


if __name__ == "__main__":
    prepare(Path(sys.argv[1]), Path(sys.argv[2]))
