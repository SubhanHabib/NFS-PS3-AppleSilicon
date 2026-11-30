#import "FramePace.h"
#import <QuartzCore/QuartzCore.h>
#include <TargetConditionals.h>
#include <sched.h>
#include <stdatomic.h>
#include <stdio.h>
#include <stdlib.h>
#include <time.h>

static _Atomic int rate = -1;          /* -1: not read from the environment yet */
static _Atomic int display_hz = 60;
static _Atomic unsigned generation;    /* bumped on each rate change */
static _Atomic double vsync_ref;       /* a past refresh instant, media clock */

/* Performance stats overlay (RecompGamepadCore, linked on iPhone and iPad only). */
#if TARGET_OS_IPHONE
extern void RGPPerfCountWhenShown(id<MTLDrawable> drawable);
extern void RGPPerfGameFrame(bool drawn);
#else
static void RGPPerfGameFrame(bool drawn) { (void)drawn; }
static void RGPPerfCountWhenShown(id<MTLDrawable> drawable) { (void)drawable; }
#endif

static int start_rate(void)
{
    const char *e = getenv("NFS_FRAME_RATE");
    if (e && *e) return atoi(e) > 0 ? atoi(e) : 0;
    /* Build 20: unlocked everywhere by default (was 30 on iPhone and iPad). */
    return 0;
}

int nfs_frame_pace_rate(void)
{
    int r = atomic_load_explicit(&rate, memory_order_acquire);
    if (r < 0) {
        int expected = -1;
        r = start_rate();
        if (atomic_compare_exchange_strong(&rate, &expected, r))
            fprintf(stderr, "[nfs] frame pacing %d fps%s (NFS_FRAME_RATE)\n", r, r ? "" : " = off");
        else
            r = atomic_load(&rate);
    }
    return r;
}

void nfs_frame_pace_set_rate(int fps)
{
    if (fps < 0) fps = 0;
    atomic_store_explicit(&rate, fps, memory_order_release);
    atomic_fetch_add(&generation, 1);
    fprintf(stderr, "[nfs] frame pacing %d fps%s\n", fps, fps ? "" : " = off");
}

void nfs_frame_pace_set_display_hz(int hz)
{
    if (hz >= 24) atomic_store(&display_hz, hz);
}

/* ---- guest side ----------------------------------------------------------
 * Called on the guest thread that requested the flip. A late frame does not
 * make the next ones hurry: past a small tolerance the slots restart from
 * now, so the step the game measures stays one period. */
static int verbose = -1;

void nfs_frame_pace_guest_flip(void)
{
    static unsigned seen_gen;
    static double next;
    static unsigned frames, waited, resyncs;
    static double window;
    const int r = nfs_frame_pace_rate();
    const unsigned gen = atomic_load(&generation);
    RGPPerfGameFrame(true);
    if (gen != seen_gen) { seen_gen = gen; next = 0; }
    if (!r) return;
    const double period = 1.0 / r, now = CACurrentMediaTime();
    if (next == 0 || now > next + 0.002) {
        if (next) resyncs++;
        next = now;
    } else if (now < next) {
        const double rem = next - now;
        if (rem > 0.0015) {
            const double s = rem - 0.0015;
            struct timespec ts = { (time_t)s, (long)((s - (time_t)s) * 1e9) };
            nanosleep(&ts, NULL);
        }
        while (CACurrentMediaTime() < next) sched_yield();
        waited++;
    }
    next += period;
    frames++;
    if (verbose < 0) verbose = getenv("NFS_FRAME_TIMING") || getenv("NFS_PACE_LOG");
    if (!window) window = now;
    if (verbose && now - window >= 5.0) {
        fprintf(stderr, "[pace] guest %.1f fps (lock %d), %u of %u frames waited, %u restarts\n",
                frames / (now - window), r, waited, frames, resyncs);
        window = now; frames = waited = resyncs = 0;
    }
}

/* ---- display side --------------------------------------------------------
 * Called on the thread that commits the presenting command buffer. Each frame
 * is due one period after the last, and never sooner than `lead` from now (the
 * GPU still has the frame to draw). The due time is moved to just before the
 * middle of a refresh interval, so small timing noise cannot push a frame
 * onto the next refresh. */
void nfs_frame_pace_present(id<MTLCommandBuffer> command, id<MTLDrawable> drawable)
{
    static unsigned seen_gen;
    static double last_due, lead = -1;
    static unsigned shown, late;
    static double window;
    const int r = nfs_frame_pace_rate();
    const unsigned gen = atomic_load(&generation);
    if (gen != seen_gen) { seen_gen = gen; last_due = 0; }
    RGPPerfCountWhenShown(drawable);
    if (!r) { [command presentDrawable:drawable]; return; }
    if (lead < 0) {
        const char *e = getenv("NFS_PRESENT_LEAD_MS");
        lead = (e && *e ? atof(e) : 20.0) / 1000.0;
    }
    const double period = 1.0 / r, now = CACurrentMediaTime();
    double due = last_due ? last_due + period : 0;
    if (!last_due || due < now + lead) {
        if (last_due) late++;
        due = now + lead;
        /* Snap a fresh start to the refresh grid, between two refreshes. */
        const double tick = 1.0 / atomic_load(&display_hz), ref = atomic_load(&vsync_ref);
        if (ref > 0) {
            const double k = __builtin_ceil((due - ref) / tick);
            due = ref + k * tick - tick * 0.5;
            if (due < now + lead) due += tick;
        }
    }
    last_due = due;
#if !TARGET_OS_SIMULATOR   /* the simulator SDK has no presented-time callback */
    [drawable addPresentedHandler:^(id<MTLDrawable> d) {
        const CFTimeInterval t = d.presentedTime;
        if (t > 0) atomic_store(&vsync_ref, t);
    }];
#endif
    [command presentDrawable:drawable atTime:due];
    shown++;
    if (verbose < 0) verbose = getenv("NFS_FRAME_TIMING") || getenv("NFS_PACE_LOG");
    if (!window) window = now;
    if (verbose && now - window >= 5.0) {
        fprintf(stderr, "[pace] display %u frames, %u restarted (late), lead %.0f ms\n", shown, late, lead * 1000);
        window = now; shown = late = 0;
    }
}
