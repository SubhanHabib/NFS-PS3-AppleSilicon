/* Guest busy-wait hint (Build 12).
 * PS3 wait loops pause with long blocks of "or 31,31,31" (db8cyc: hold this hardware thread so
 * the other thread on the same core runs). ProStreet's main PPU thread waits this way for SPU jobs
 * (SPURS job wait); Carbon has one such loop too. On the host the block was a no-op, so the wait
 * kept a whole core busy while the SPU job workers it waits for needed CPU.
 * tools/spin_hints.py replaces each block with nfs_ppu_spin_hint(). Backoff per thread: the first
 * polls of a wait stay hot, then the thread gives its core away (sched_yield), then it sleeps a
 * little on each poll. A poll more than 1 ms after the last one starts a new wait.
 * NFS_PPU_SPIN=off: old behaviour (no pause at all).
 * NFS_PPU_SPIN_US=<n>: sleep per poll in microseconds (default 20).
 * NFS_PPU_SPIN_LOG=<secs> (or NFS_SPU_IDLE_LOG): print the counts every secs seconds. */
#include <mach/mach_time.h>
#include <pthread.h>
#include <sched.h>
#include <stdatomic.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

enum { HOT_POLLS = 8, YIELD_POLLS = 32 };

static pthread_once_t s_once = PTHREAD_ONCE_INIT;
static int s_on = 1;
static unsigned s_sleep_us = 20;
static uint64_t s_gap_ticks;           /* a new wait starts after this long without a poll */
static uint64_t s_log_ticks;           /* 0 = no log */
static double s_ticks_to_ms;
static _Atomic uint64_t s_waits, s_polls, s_yields, s_sleeps, s_slept_ticks, s_last_log;
static _Thread_local uint64_t t_last;
static _Thread_local uint32_t t_streak;

static void spin_init(void)
{
    const char *e = getenv("NFS_PPU_SPIN");
    if (e && (!strcmp(e, "off") || !strcmp(e, "0"))) s_on = 0;
    e = getenv("NFS_PPU_SPIN_US");
    if (e && *e) s_sleep_us = (unsigned)atoi(e);
    mach_timebase_info_data_t tb;
    mach_timebase_info(&tb);
    s_gap_ticks = 1000000ull * tb.denom / tb.numer;                       /* 1 ms */
    s_ticks_to_ms = (double)tb.numer / tb.denom / 1e6;
    e = getenv("NFS_PPU_SPIN_LOG");
    if (!e || !*e) e = getenv("NFS_SPU_IDLE_LOG");
    const int secs = (e && *e) ? atoi(e) : 0;
    if (secs > 0) s_log_ticks = (uint64_t)secs * 1000000000ull * tb.denom / tb.numer;
    atomic_store(&s_last_log, mach_absolute_time());
    fprintf(stderr, "[ppu-spin] guest wait hint: %s, sleep %u us after %d polls\n",
            s_on ? "backoff" : "off (spin)", s_sleep_us, YIELD_POLLS);
}

static void spin_log(uint64_t now)
{
    uint64_t last = atomic_load(&s_last_log);
    if (now - last < s_log_ticks || !atomic_compare_exchange_strong(&s_last_log, &last, now)) return;
    const double ms = (double)(now - last) * s_ticks_to_ms;
    const uint64_t w = atomic_exchange(&s_waits, 0), p = atomic_exchange(&s_polls, 0);
    const uint64_t y = atomic_exchange(&s_yields, 0), s = atomic_exchange(&s_sleeps, 0);
    const double slept = (double)atomic_exchange(&s_slept_ticks, 0) * s_ticks_to_ms;
    fprintf(stderr, "[ppu-spin] %.0f s: waits %llu, polls %llu, yields %llu, sleeps %llu, slept %.0f ms (%.0f%% of one core)\n",
            ms / 1000.0, (unsigned long long)w, (unsigned long long)p, (unsigned long long)y,
            (unsigned long long)s, slept, ms > 0 ? 100.0 * slept / ms : 0.0);
}

void nfs_ppu_spin_hint(void)
{
    pthread_once(&s_once, spin_init);
    if (!s_on) return;
    const uint64_t now = mach_absolute_time();
    if (now - t_last > s_gap_ticks) {
        t_streak = 0;
        atomic_fetch_add_explicit(&s_waits, 1, memory_order_relaxed);
    }
    const uint32_t n = t_streak < UINT32_MAX ? ++t_streak : t_streak;
    atomic_fetch_add_explicit(&s_polls, 1, memory_order_relaxed);
    if (n <= HOT_POLLS) {
#if defined(__aarch64__)
        __asm__ volatile("yield");
#endif
    } else if (n <= YIELD_POLLS) {
        atomic_fetch_add_explicit(&s_yields, 1, memory_order_relaxed);
        sched_yield();
    } else {
        atomic_fetch_add_explicit(&s_sleeps, 1, memory_order_relaxed);
        const struct timespec ts = { 0, (long)s_sleep_us * 1000 };
        nanosleep(&ts, NULL);
        atomic_fetch_add_explicit(&s_slept_ticks, mach_absolute_time() - now, memory_order_relaxed);
    }
    t_last = mach_absolute_time();
    if (s_log_ticks) spin_log(t_last);
}
