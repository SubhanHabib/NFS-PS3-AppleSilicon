#include "spu_interp.h"
#include "StackGuard.h"
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>

// ABI for the native SPU helpers in the SDK. Unregistered instruction streams stop
// the guest and report their address to the launcher.
int g_spu_xfloat = 1;
uint32_t g_spu_xflim[8] = {0xff7fffff, 0xff7fffff, 0xff7fffff, 0xff7fffff,
                            0x7f7fffff, 0x7f7fffff, 0x7f7fffff, 0x7f7fffff};
uint32_t g_spu_interp_last_pc;
uint64_t g_spu_interp_steps;
volatile long g_spu_plug_rejoins;
void spu_trace_call(uint32_t from, uint32_t to) {}
void spu_trace_dump(uint32_t pc) {}
void spu_interp_set_pending_event(uint32_t a, uint32_t b, uint32_t c) {}
void spu_interp_clear_pending_event(void) {}
extern void nfs_guest_failure(const char *reason);

#include <TargetConditionals.h>
#include <fcntl.h>
#include <limits.h>
#include <string.h>
#include <unistd.h>
/* NFS_SPU_DIAGNOSTICS=<dir> (or 1: the app's tmp folder): save the local store of an SPU that
   reaches code with no native function, and log where it went with the words around the address. */
static void capture_missing_job(spu_context *ctx, uint32_t pc) {
    const char *dir = getenv("NFS_SPU_DIAGNOSTICS");
    if (!dir || !*dir || pc > SPU_LS_SIZE-32) return;
    if (!strcmp(dir, "1")) dir = getenv("TMPDIR");
    if (!dir || !*dir) return;
    {
        const uint32_t from = (pc & ~0x7Fu) >= 0x80 ? (pc & ~0x7Fu) - 0x80 : 0;
        fprintf(stderr, "[nfs-spu-miss] image %d pc 0x%05x lr 0x%05x, words from 0x%05x:", ctx->image_id, pc,
                ctx->gpr[0]._u32[0], from);
        for (uint32_t a = from; a < from + 0x140 && a + 4 <= SPU_LS_SIZE; a += 4) {
            if (!((a - from) & 31)) fprintf(stderr, "\n  %05x:", a);
            fprintf(stderr, " %02x%02x%02x%02x", ctx->ls[a], ctx->ls[a+1], ctx->ls[a+2], ctx->ls[a+3]);
        }
        fprintf(stderr, "\n");
    }
    uint32_t hash = 2166136261u;
    for (unsigned i=0; i<32; ++i) hash = (hash ^ ctx->ls[pc+i])*16777619u;
    char path[PATH_MAX];
    snprintf(path,sizeof(path),"%s/ls-%d-%05x-%08x.bin",dir,ctx->image_id,pc,hash);
    int fd = open(path,O_WRONLY|O_CREAT|O_EXCL,0600);
    if (fd < 0) return;
    size_t offset = 0;
    while (offset < SPU_LS_SIZE) {
        ssize_t n = write(fd,ctx->ls+offset,SPU_LS_SIZE-offset);
        if (n<=0) break;
        offset += (size_t)n;
    }
    close(fd);
    if (offset != SPU_LS_SIZE) unlink(path);
    else fprintf(stderr, "[nfs-spu-miss] local store saved: %s\n", path);
}

uint32_t spu_interp_run_until(spu_context *ctx, uint32_t pc, uint32_t stop) {
    if (stop && pc == stop) return pc;
    capture_missing_job(ctx, pc);
    ctx->pc = pc;
    ctx->status = SPU_STATUS_STOPPED_BY_HALT;
    char message[144];
    snprintf(message, sizeof(message), "Missing native SPU code in image %d at 0x%05x.", ctx->image_id, pc);
    nfs_guest_failure(message);
    return 0;
}
uint32_t spu_interp_run(spu_context *ctx, uint32_t pc) {
    return spu_interp_run_until(ctx, pc, 0);
}
static spu_lifted_fn (*lookup_overlay)(spu_context *, uint32_t);
void nfs_set_overlay_lookup(spu_lifted_fn (*fn)(spu_context *, uint32_t)) { lookup_overlay = fn; }
/* Job timing (NFS_JOB_LOG=1, printed with the NFS_SPU_IDLE_LOG lines) and per-job QoS (NFS_JOB_QOS="name,name=ui|in|df|ut").
   Each lifted SPU job ("prostreet_job10", ...) is entered through this lookup. A job run lasts
   from its first lookup until the worker enters another job or goes idle (nfs_job_idle).
   The log says, per job, how often it ran and its wall and CPU time per run: wall far above
   CPU means the worker thread was waiting for a core. */
#include <dlfcn.h>
#include <pthread.h>
#include <string.h>
#include <time.h>
#include <sys/qos.h>
#define NFS_JOB_MAX 96
#define NFS_JOB_FN 2048
static int nfs_job_on = -1, nfs_job_qos;
static int nfs_snd_on = -1;   /* Undercover sound kernel switches (below): 1 = log, 2 = QoS while it runs, 4 = keep a worker for it */
static int nfs_snd_res = -1;  /* NFS_SND_RES=<n>: the worker on SPU thread n (id & 7) takes only the sound kernel's kind of queue entry */
static qos_class_t nfs_snd_qos;
static _Thread_local int nfs_snd_in, nfs_snd_slot = -1;
static uint8_t nfs_snd_busy[8];
static void nfs_snd_end(int idle);
static void nfs_snd_log(int secs);
static char nfs_job_qos_names[512];
static void *nfs_job_fn_key[NFS_JOB_FN];
static int nfs_job_fn_id[NFS_JOB_FN];
static char nfs_job_name[NFS_JOB_MAX][40];
static int nfs_job_boost[NFS_JOB_MAX], nfs_job_glue[NFS_JOB_MAX], nfs_job_count;
static uint64_t nfs_job_st[NFS_JOB_MAX][5];   /* runs, wall ns, wall max ns, cpu ns, boosted runs */
static uint32_t nfs_job_on_spu[NFS_JOB_MAX][8];   /* runs per SPU thread (id & 7) */
static pthread_mutex_t nfs_job_mu = PTHREAD_MUTEX_INITIALIZER;
static _Thread_local int nfs_job_cur = -1, nfs_job_last = -1, nfs_job_boosted, nfs_job_spu;
static _Thread_local uint64_t nfs_job_t0, nfs_job_c0;
static _Thread_local qos_class_t nfs_job_prev_qos;
static _Thread_local int nfs_job_prev_rel;
/* Build 12 test: NFS_JOB_LIMIT="name,name=N" lets at most N runs of the named (big) jobs go at once.
   A worker that enters one more waits (up to NFS_JOB_LIMIT_US, default 5000 us, then it goes anyway).
   Idea: on the phone 5 workers share 4 efficiency cores, so the big jobs take turns on the cores
   (wall about 1.8x CPU) and a sound job waits for the slowest of them. With fewer at once, each
   runs at full speed and a worker comes free sooner. */
static int nfs_job_lim[NFS_JOB_MAX], nfs_lim_max, nfs_lim_cur, nfs_lim_waiters;
static uint64_t nfs_lim_timeout_ns = 5000000;
static char nfs_lim_names[512];
static uint64_t nfs_lim_st[4];   /* entries, waits, wait ns, timeouts */
static pthread_mutex_t nfs_lim_mu = PTHREAD_MUTEX_INITIALIZER;
static pthread_cond_t nfs_lim_cv = PTHREAD_COND_INITIALIZER;
static _Thread_local int nfs_job_limited;
static void nfs_lim_acquire(void) {
    __atomic_fetch_add(&nfs_lim_st[0], 1, __ATOMIC_RELAXED);
    nfs_job_limited = 1;
    int c = __atomic_load_n(&nfs_lim_cur, __ATOMIC_SEQ_CST);
    while (c < nfs_lim_max)
        if (__atomic_compare_exchange_n(&nfs_lim_cur, &c, c + 1, 0, __ATOMIC_SEQ_CST, __ATOMIC_SEQ_CST)) return;
    const uint64_t t0 = clock_gettime_nsec_np(CLOCK_UPTIME_RAW), dl = t0 + nfs_lim_timeout_ns;
    uint64_t now = t0;
    int timed_out = 0;
    pthread_mutex_lock(&nfs_lim_mu);
    __atomic_fetch_add(&nfs_lim_waiters, 1, __ATOMIC_SEQ_CST);
    for (;;) {
        c = __atomic_load_n(&nfs_lim_cur, __ATOMIC_SEQ_CST);
        if (c < nfs_lim_max) {
            if (__atomic_compare_exchange_n(&nfs_lim_cur, &c, c + 1, 0, __ATOMIC_SEQ_CST, __ATOMIC_SEQ_CST)) break;
            continue;
        }
        now = clock_gettime_nsec_np(CLOCK_UPTIME_RAW);
        if (now >= dl) { __atomic_fetch_add(&nfs_lim_cur, 1, __ATOMIC_SEQ_CST); timed_out = 1; break; }
        uint64_t left = dl - now; if (left > 500000) left = 500000;
        struct timespec ts = { 0, (long)left };
        pthread_cond_timedwait_relative_np(&nfs_lim_cv, &nfs_lim_mu, &ts);
    }
    __atomic_fetch_sub(&nfs_lim_waiters, 1, __ATOMIC_SEQ_CST);
    pthread_mutex_unlock(&nfs_lim_mu);
    now = clock_gettime_nsec_np(CLOCK_UPTIME_RAW);
    __atomic_fetch_add(&nfs_lim_st[1], 1, __ATOMIC_RELAXED);
    __atomic_fetch_add(&nfs_lim_st[2], now - t0, __ATOMIC_RELAXED);
    if (timed_out) __atomic_fetch_add(&nfs_lim_st[3], 1, __ATOMIC_RELAXED);
}
static void nfs_lim_release(void) {
    nfs_job_limited = 0;
    __atomic_fetch_sub(&nfs_lim_cur, 1, __ATOMIC_SEQ_CST);
    if (__atomic_load_n(&nfs_lim_waiters, __ATOMIC_SEQ_CST)) {
        pthread_mutex_lock(&nfs_lim_mu);
        pthread_cond_signal(&nfs_lim_cv);
        pthread_mutex_unlock(&nfs_lim_mu);
    }
}
static void nfs_job_init(void) {
    const char *l = getenv("NFS_JOB_LOG"), *q = getenv("NFS_JOB_QOS"), *aw = getenv("AUDIO_WAIT");
    int on = (l && atoi(l) > 0) ? 1 : 0;
    if (aw && *aw == '1') on |= 4;   /* which job each thread runs, for the [audio-wait] log (no clocks) */
    const char *lim = getenv("NFS_JOB_LIMIT");
    if (lim && *lim) {
        const char *eq = strrchr(lim, '=');
        int n = eq ? atoi(eq + 1) : 0;
        if (eq && n > 0 && n < 64) {
            snprintf(nfs_lim_names, sizeof nfs_lim_names, ",%.*s,", (int)(eq - lim), lim);
            const char *us = getenv("NFS_JOB_LIMIT_US");
            if (us && atoi(us) > 0) nfs_lim_timeout_ns = (uint64_t)atoi(us) * 1000;
            nfs_lim_max = n;
            on |= 8;
            fprintf(stderr, "[nfs-jobs] at most %d runs at once of jobs %s, wait up to %llu us (NFS_JOB_LIMIT)\n",
                    n, nfs_lim_names, (unsigned long long)(nfs_lim_timeout_ns / 1000));
        }
    }
    if (q && *q) {
        const char *eq = strrchr(q, '=');
        if (eq) {
            snprintf(nfs_job_qos_names, sizeof nfs_job_qos_names, ",%.*s,", (int)(eq - q), q);
            const char *v = eq + 1;
            nfs_job_qos = !strcmp(v, "ui") ? QOS_CLASS_USER_INTERACTIVE : !strcmp(v, "in") ? QOS_CLASS_USER_INITIATED :
                          !strcmp(v, "df") ? QOS_CLASS_DEFAULT : !strcmp(v, "ut") ? QOS_CLASS_UTILITY : 0;
            if (nfs_job_qos) on |= 2;
            fprintf(stderr, "[nfs-jobs] job QoS %s for jobs %s (NFS_JOB_QOS)\n", v, nfs_job_qos_names);
        }
    }
    { int so = 0; const char *sl = getenv("NFS_SND_LOG"), *sq = getenv("NFS_SND_QOS"), *sr = getenv("NFS_SND_RES");
      if (sl && *sl == '1') so |= 1;
      if (sr && *sr >= '0' && *sr <= '7' && !sr[1]) { nfs_snd_res = *sr - '0'; so |= 4; }
      if (!sq || !*sq) sq = "ui";   /* Build 16: on by default; NFS_SND_QOS=0 turns it off */
      {
          qos_class_t c = !strcmp(sq, "ui") ? QOS_CLASS_USER_INTERACTIVE : !strcmp(sq, "in") ? QOS_CLASS_USER_INITIATED : QOS_CLASS_UNSPECIFIED;
          if (c != QOS_CLASS_UNSPECIFIED) { nfs_snd_qos = c; so |= 2; }
      }
      if (so) fprintf(stderr, "[nfs-snd] Undercover sound kernel:%s%s%s%s\n", so & 1 ? " log (NFS_SND_LOG)" : "",
                      so & 2 ? (so & 1 ? ", QoS while it runs: " : " QoS while it runs: ") : (so & 1 ? ", QoS off" : " QoS off"), so & 2 ? sq : "",
                      so & 4 ? (nfs_snd_res == 0 ? ", worker 0 kept for it (NFS_SND_RES)" : ", a worker kept for it (NFS_SND_RES)") : "");
      __atomic_store_n(&nfs_snd_on, so, __ATOMIC_RELEASE); }
    const char *jq = getenv("NFS_JQ_PROBE");
    if (jq && *jq == '1') {
        on |= 16;
        fprintf(stderr, "[nfs-jq] Undercover job queue probe on (NFS_JQ_PROBE=1)\n");
    }
    __atomic_store_n(&nfs_job_on, on, __ATOMIC_RELEASE);
}
/* Job id for a lifted function: its symbol name up to "_spu_func" (found once per function). */
static int nfs_job_id(void *fn) {
    unsigned h = (unsigned)(((uintptr_t)fn >> 2) * 2654435761u) % NFS_JOB_FN;
    for (unsigned i = 0; i < NFS_JOB_FN; i++, h = (h + 1) % NFS_JOB_FN) {
        void *k = __atomic_load_n(&nfs_job_fn_key[h], __ATOMIC_ACQUIRE);
        if (k == fn) { int id; while ((id = __atomic_load_n(&nfs_job_fn_id[h], __ATOMIC_ACQUIRE)) == 0) {} return id - 1; }
        if (k) continue;
        void *z = NULL;
        if (!__atomic_compare_exchange_n(&nfs_job_fn_key[h], &z, fn, 0, __ATOMIC_ACQ_REL, __ATOMIC_ACQUIRE)) {
            if (z != fn) continue;
            int id; while ((id = __atomic_load_n(&nfs_job_fn_id[h], __ATOMIC_ACQUIRE)) == 0) {} return id - 1;
        }
        char nm[40] = "?";
        Dl_info di;
        if (dladdr(fn, &di) && di.dli_sname) {
            const char *n = di.dli_sname; if (*n == '_') n++;
            const char *e = strstr(n, "_spu_func"); size_t len = e ? (size_t)(e - n) : strlen(n);
            if (len > sizeof nm - 1) len = sizeof nm - 1;
            memcpy(nm, n, len); nm[len] = 0;
        }
        pthread_mutex_lock(&nfs_job_mu);
        int id = 0;
        while (id < nfs_job_count && strcmp(nfs_job_name[id], nm)) id++;
        if (id == nfs_job_count && nfs_job_count < NFS_JOB_MAX) {
            memcpy(nfs_job_name[id], nm, sizeof nm);
            char key[44]; snprintf(key, sizeof key, ",%s,", nm);
            nfs_job_boost[id] = nfs_job_qos && strstr(nfs_job_qos_names, key) != NULL;
            nfs_job_lim[id] = nfs_lim_max && strstr(nfs_lim_names, key) != NULL;
            /* "<title>_job" (no number) is entered between and inside the other jobs, tens of
               thousands of times a second: it does not start a new run of its own. */
            size_t L = strlen(nm);
            nfs_job_glue[id] = L > 4 && !strcmp(nm + L - 4, "_job");
            nfs_job_count++;
        }
        if (id >= NFS_JOB_MAX) id = NFS_JOB_MAX - 1;
        pthread_mutex_unlock(&nfs_job_mu);
        __atomic_store_n(&nfs_job_fn_id[h], id + 1, __ATOMIC_RELEASE);
        return id;
    }
    return NFS_JOB_MAX - 1;
}
static void nfs_job_close(uint64_t now) {
    int j = nfs_job_cur;
    if (j < 0) return;
    nfs_job_cur = -1;
    if (nfs_job_on & 1) {
        uint64_t w = now - nfs_job_t0, c = clock_gettime_nsec_np(CLOCK_THREAD_CPUTIME_ID) - nfs_job_c0;
        __atomic_fetch_add(&nfs_job_st[j][0], 1, __ATOMIC_RELAXED);
        __atomic_fetch_add(&nfs_job_st[j][1], w, __ATOMIC_RELAXED);
        uint64_t m = __atomic_load_n(&nfs_job_st[j][2], __ATOMIC_RELAXED);
        while (w > m && !__atomic_compare_exchange_n(&nfs_job_st[j][2], &m, w, 1, __ATOMIC_RELAXED, __ATOMIC_RELAXED)) {}
        __atomic_fetch_add(&nfs_job_st[j][3], c, __ATOMIC_RELAXED);
        if (nfs_job_boosted) __atomic_fetch_add(&nfs_job_st[j][4], 1, __ATOMIC_RELAXED);
        __atomic_fetch_add(&nfs_job_on_spu[j][nfs_job_spu & 7], 1, __ATOMIC_RELAXED);
    }
    if (nfs_job_boosted) { pthread_set_qos_class_self_np(nfs_job_prev_qos, nfs_job_prev_rel); nfs_job_boosted = 0; }
    if (nfs_job_limited) nfs_lim_release();
}
/* The worker went idle (called from the SPU idle-wait detector). */
/* Build 15: the register-cached (rc) twins of Undercover's sound jobs (and its "_job" glue) are served
   through this, not spu_rc_select directly, so they can be switched on and off alone.
   Default ON (Build 15). The exact check (NFS_SND_VERIFY, Mac, 25 Nov) first found a register lane that
   differed: clang folded a float equal-compare against a known 0 into a bit test that ignores flush-to-zero,
   in the rc twins and, in places, the plain code too. apple/SpuOpaqueCompare.h fixes both paths; after it
   the check gives rc identical to plain in every block. NFS_SND_RC=0 turns them off. */
/* NFS_SND_VERIFY (exact check of these twins, below spu_plug_lookup): 1 while it is on. Mac only: on iOS
   NFS_VFY_ON is 0 and the checks compile away (here and in spu_channels.c, tools/prepare_runtime.py). */
int g_nfs_chv_any;
#if TARGET_OS_OSX
#define NFS_VFY_ON __builtin_expect(g_nfs_chv_any, 0)
#else
#define NFS_VFY_ON 0
#endif
/* 0 = as NFS_SND_RC / SPU_REGCACHE say, 1 plain, 2 rc: this thread's sound job lookups, and (SDK patch in
   tools/prepare_runtime.py) every other rc choice too: spu_rc_active, spu_lookup, the indirect branch. */
_Thread_local int g_nfs_rc_force;
#define t_vfy_force g_nfs_rc_force
/* 1 on the check's helper threads: they take the same non-local exits as the game thread (SDK patch). */
_Thread_local int g_nfs_chv_helper;
static _Thread_local unsigned t_vfy_rc_used;   /* rc twins served on this thread while t_vfy_force = 2 */
spu_lifted_fn nfs_snd_rc_select(spu_lifted_fn f) {
    static int on = -1;
    if (__builtin_expect(on < 0, 0)) {
        const char *e = getenv("NFS_SND_RC"); int v = (e && *e == '0') ? 0 : 1;
        if (__atomic_exchange_n(&on, v, __ATOMIC_ACQ_REL) < 0)
            fprintf(stderr, "[nfs-snd] rc twins of the sound jobs: %s (default on; NFS_SND_RC=0 off)\n", v ? "ON" : "off");
    }
    extern spu_lifted_fn spu_rc_select(spu_lifted_fn);
    if (NFS_VFY_ON && t_vfy_force) {
        if (t_vfy_force == 1) return f;
        spu_lifted_fn r = spu_rc_select(f);
        if (r != f) t_vfy_rc_used++;
        return r;
    }
    return on ? spu_rc_select(f) : f;
}
void nfs_job_idle(void) {
    if (nfs_job_cur >= 0) nfs_job_close(clock_gettime_nsec_np(CLOCK_UPTIME_RAW));
    if (nfs_snd_in) nfs_snd_end(1);
    if (nfs_snd_slot >= 0) nfs_snd_busy[nfs_snd_slot] = 0;
}
static void nfs_job_enter(void *fn, uint32_t spu) {
    int on = __atomic_load_n(&nfs_job_on, __ATOMIC_ACQUIRE);
    if (on < 0) { nfs_job_init(); on = nfs_job_on; }
    if (!on) return;
    int j = nfs_job_id(fn);
    if (j == nfs_job_cur || (nfs_job_glue[j] && nfs_job_cur >= 0)) return;
    uint64_t now = clock_gettime_nsec_np(CLOCK_UPTIME_RAW);
    nfs_job_close(now);
    nfs_job_cur = j; nfs_job_last = j; nfs_job_t0 = now; nfs_job_spu = (int)spu;
    if (on & 1) nfs_job_c0 = clock_gettime_nsec_np(CLOCK_THREAD_CPUTIME_ID);
    if (nfs_job_boost[j]) {
        if (pthread_get_qos_class_np(pthread_self(), &nfs_job_prev_qos, &nfs_job_prev_rel) == 0 &&
            pthread_set_qos_class_self_np((qos_class_t)nfs_job_qos, 0) == 0) nfs_job_boosted = 1;
    }
    if (nfs_job_lim[j]) nfs_lim_acquire();
}
/* NFS_JQ_PROBE=1 (study only, Mac): Undercover's EA::Jobs SPU worker (image spu_0002, main loop 0x3F410)
   copies the 8-byte queue entries to LS (r102..r103), takes the ready one with the lowest
   (entry | own-SPU mask) value, claims it (r104 = its LS copy, r120 = its index) and calls the job
   through 0x3FF30 (link 0x3FF34). At that call we read the claimed entry, how many other entries were
   ready and how many of those had a lower key (bits 22..0 of word 0, then word 1), and the job
   descriptor (LS 0x3EE80). Per job every 10 s, and the last picks to NFS_JQ_DIR/jq-N.txt. */
#define NFS_JQ_RING 4096
typedef struct { uint64_t t; uint32_t w0, w1; uint16_t job, idx, depth, lower; uint8_t spu, pad[3]; } nfs_jq_rec;
static nfs_jq_rec nfs_jq_ring[NFS_JQ_RING];
static uint64_t nfs_jq_pos, nfs_jq_dumps;
static uint64_t nfs_jq_st[NFS_JOB_MAX][7];   /* picks, ready sum, ready max, lower-key sum, picks with lower>0 */
static uint32_t nfs_jq_k[NFS_JOB_MAX][4];    /* key0 min/max, word1 min/max (min stored as ~) */
static int nfs_jq_seen[NFS_JOB_MAX];
static inline uint32_t nfs_be32(const uint8_t *p) { return (uint32_t)p[0] << 24 | (uint32_t)p[1] << 16 | (uint32_t)p[2] << 8 | p[3]; }
static void nfs_jq_umax(uint32_t *m, uint32_t v) { uint32_t o = __atomic_load_n(m, __ATOMIC_RELAXED); while (v > o && !__atomic_compare_exchange_n(m, &o, v, 1, __ATOMIC_RELAXED, __ATOMIC_RELAXED)) {} }
/* The job's entry point is often the shared "_job" glue, which then calls the job's own code: the
   JM registers are saved at the call (link 0x3FF34) and the pick is counted for the next real job. */
static _Thread_local struct { int on; uint32_t a, q0, q1, idx, r[5], glue; } nfs_jq_pend;
static _Thread_local int nfs_job_last_jq = -1;
static void nfs_jq_commit(spu_context *ctx, int j);
static void nfs_jq_probe(spu_context *ctx, void *fn) {
    const uint32_t a = ctx->gpr[104]._u32[0] & (SPU_LS_SIZE - 8), q0 = ctx->gpr[102]._u32[0] & (SPU_LS_SIZE - 8),
                   q1 = ctx->gpr[103]._u32[0] & (SPU_LS_SIZE - 8);
    if (q1 <= q0 || q1 - q0 > 0x4000 || a < q0 || a >= q1) return;
    nfs_jq_pend.a = a; nfs_jq_pend.q0 = q0; nfs_jq_pend.q1 = q1; nfs_jq_pend.idx = ctx->gpr[120]._u32[0];
    for (int k = 0; k < 5; k++) nfs_jq_pend.r[k] = ctx->gpr[3 + k]._u32[0];
    int j = nfs_job_id(fn);
    nfs_jq_pend.glue = nfs_job_glue[j];
    nfs_jq_pend.on = 1;
    if (!nfs_job_glue[j]) nfs_jq_commit(ctx, j);
}
static void nfs_jq_commit(spu_context *ctx, int j) {
    nfs_jq_pend.on = 0;
    const uint8_t *ls = ctx->ls;
    const uint32_t a = nfs_jq_pend.a, q0 = nfs_jq_pend.q0, q1 = nfs_jq_pend.q1;
    const uint32_t w0 = nfs_be32(ls + a), w1 = nfs_be32(ls + a + 4);
    const uint64_t key = (uint64_t)(w0 & 0x7FFFFF) << 32 | w1;
    unsigned depth = 0, lower = 0;
    for (uint32_t p = q0; p < q1; p += 8) {
        if (p == a) continue;
        const uint32_t e0 = nfs_be32(ls + p);
        if (e0 >> 29) continue;               /* state != 0: taken, done or empty */
        depth++;
        if (((uint64_t)(e0 & 0x7FFFFF) << 32 | nfs_be32(ls + p + 4)) < key) lower++;
    }
    __atomic_fetch_add(&nfs_jq_st[j][0], 1, __ATOMIC_RELAXED);
    __atomic_fetch_add(&nfs_jq_st[j][1], depth, __ATOMIC_RELAXED);
    { uint64_t m = __atomic_load_n(&nfs_jq_st[j][2], __ATOMIC_RELAXED);
      while (depth > m && !__atomic_compare_exchange_n(&nfs_jq_st[j][2], &m, depth, 1, __ATOMIC_RELAXED, __ATOMIC_RELAXED)) {} }
    __atomic_fetch_add(&nfs_jq_st[j][3], lower, __ATOMIC_RELAXED);
    if (lower) __atomic_fetch_add(&nfs_jq_st[j][4], 1, __ATOMIC_RELAXED);
    nfs_jq_umax(&nfs_jq_k[j][0], ~(w0 & 0x7FFFFF)); nfs_jq_umax(&nfs_jq_k[j][1], w0 & 0x7FFFFF);
    nfs_jq_umax(&nfs_jq_k[j][2], ~w1); nfs_jq_umax(&nfs_jq_k[j][3], w1);
    const uint64_t pos = __atomic_fetch_add(&nfs_jq_pos, 1, __ATOMIC_RELAXED);
    nfs_jq_rec *r = &nfs_jq_ring[pos & (NFS_JQ_RING - 1)];
    r->t = clock_gettime_nsec_np(CLOCK_UPTIME_RAW); r->w0 = w0; r->w1 = w1; r->job = (uint16_t)j;
    r->idx = (uint16_t)nfs_jq_pend.idx; r->depth = (uint16_t)depth; r->lower = (uint16_t)lower; r->spu = (uint8_t)ctx->spu_id;
    if (__atomic_fetch_add(&nfs_jq_seen[j], 1, __ATOMIC_RELAXED) < 2) {
        char line[600]; int o = snprintf(line, sizeof line, "[nfs-jq] first picks of %s%s: spu %u idx %u entry %08x %08x, queue %u entries (%u ready), r3..r7 %08x %08x %08x %08x %08x, desc",
                                         nfs_job_name[j], nfs_jq_pend.glue ? " (via glue)" : "", ctx->spu_id, nfs_jq_pend.idx, w0, w1, (q1 - q0) / 8, depth,
                                         nfs_jq_pend.r[0], nfs_jq_pend.r[1], nfs_jq_pend.r[2], nfs_jq_pend.r[3], nfs_jq_pend.r[4]);
        for (int k = 0; k < 32 && o < (int)sizeof line - 12; k++) o += snprintf(line + o, sizeof line - o, " %08x", nfs_be32(ls + 0x3EE80 + 4 * k));
        fprintf(stderr, "%s\n", line);
    }
    /* Every 997th pick: the whole LS queue copy (index:state:field:key0:word1), skipping repeated entries. */
    if (pos % 997 == 500) {
        static char big[16384]; static int busy;
        if (__atomic_exchange_n(&busy, 1, __ATOMIC_ACQUIRE)) return;
        uint32_t m = nfs_be32(ls + 0x3FFF0);
        int o = snprintf(big, sizeof big, "[nfs-jq] queue at pick %llu (%s, spu %u, LS 0x3FFF0 %08x %08x %08x %08x, r119 %08x %08x %08x %08x):", (unsigned long long)pos,
                         nfs_job_name[j], ctx->spu_id, m, nfs_be32(ls + 0x3FFF4), nfs_be32(ls + 0x3FFF8), nfs_be32(ls + 0x3FFFC),
                         ctx->gpr[119]._u32[0], ctx->gpr[119]._u32[1], ctx->gpr[119]._u32[2], ctx->gpr[119]._u32[3]);
        uint32_t p0 = 0, p1 = 0; int rep = 0;
        for (uint32_t p = q0; p < q1 && o < (int)sizeof big - 64; p += 8) {
            const uint32_t e0 = nfs_be32(ls + p), e1 = nfs_be32(ls + p + 4);
            if (p != q0 && e0 == p0 && e1 == p1) { rep++; continue; }
            if (rep) { o += snprintf(big + o, sizeof big - o, " x%d", rep + 1); rep = 0; }
            o += snprintf(big + o, sizeof big - o, " %u:%u:%02x:%x:%x%s", (p - q0) / 8, e0 >> 29, (e0 >> 23) & 0x3F, e0 & 0x7FFFFF, e1, p == a ? "*" : "");
            p0 = e0; p1 = e1;
        }
        if (rep) o += snprintf(big + o, sizeof big - o, " x%d", rep + 1);
        fprintf(stderr, "%s\n", big);
        __atomic_store_n(&busy, 0, __ATOMIC_RELEASE);
    }
}
static void nfs_jq_log(int secs) {
    int n = __atomic_load_n(&nfs_job_count, __ATOMIC_ACQUIRE);
    char line[3072]; int o = snprintf(line, sizeof line, "[nfs-jq] per %ds (job picks, ready others avg/max, lower-key others avg, picks with a lower-key other, key0 min-max, word1 min-max):", secs);
    for (int i = 0; i < n && o < (int)sizeof line - 160; i++) {
        uint64_t v[5]; for (int k = 0; k < 5; k++) v[k] = __atomic_exchange_n(&nfs_jq_st[i][k], 0, __ATOMIC_ACQ_REL);
        uint32_t k0 = ~__atomic_exchange_n(&nfs_jq_k[i][0], 0, __ATOMIC_ACQ_REL), k1 = __atomic_exchange_n(&nfs_jq_k[i][1], 0, __ATOMIC_ACQ_REL),
                 m0 = ~__atomic_exchange_n(&nfs_jq_k[i][2], 0, __ATOMIC_ACQ_REL), m1 = __atomic_exchange_n(&nfs_jq_k[i][3], 0, __ATOMIC_ACQ_REL);
        if (!v[0]) continue;
        o += snprintf(line + o, sizeof line - o, " %s %llu, %.1f/%llu, %.2f, %llu, %x-%x, %x-%x;", nfs_job_name[i], (unsigned long long)v[0],
                      (double)v[1] / v[0], (unsigned long long)v[2], (double)v[3] / v[0], (unsigned long long)v[4], k0, k1, m0, m1);
    }
    fprintf(stderr, "%s\n", line);
    const char *dir = getenv("NFS_JQ_DIR");
    if (!dir || !*dir) return;
    char path[1024]; snprintf(path, sizeof path, "%s/jq-%llu.txt", dir, (unsigned long long)++nfs_jq_dumps);
    FILE *f = fopen(path, "w"); if (!f) return;
    const uint64_t end = __atomic_load_n(&nfs_jq_pos, __ATOMIC_ACQUIRE), cnt = end < 1500 ? end : 1500;
    fprintf(f, "# t_us spu idx job entry0 entry1 ready_others lower_key_others\n");
    for (uint64_t p = end - cnt; p < end; p++) {
        const nfs_jq_rec *r = &nfs_jq_ring[p & (NFS_JQ_RING - 1)];
        fprintf(f, "%llu %u %u %s %08x %08x %u %u\n", (unsigned long long)(r->t / 1000), r->spu, r->idx,
                r->job < NFS_JOB_MAX ? nfs_job_name[r->job] : "?", r->w0, r->w1, r->depth, r->lower);
    }
    fclose(f);
}
/* The job this SPU thread is running (or ran last), for the audio waker log in sys_event.c. */
const char *nfs_job_self(void) {
    int j = nfs_job_cur >= 0 ? nfs_job_cur : nfs_job_last;
    return j >= 0 ? nfs_job_name[j] : NULL;
}
/* Every <secs> s (from the SPU idle log): per job, runs and wall / CPU ms per run. */
void nfs_job_log(int secs) {
    { int on = __atomic_load_n(&nfs_job_on, __ATOMIC_ACQUIRE);
      if (on > 0 && (on & 16)) nfs_jq_log(secs);
      if (nfs_snd_on > 0 && (nfs_snd_on & 1)) nfs_snd_log(secs);
      if (on > 0 && (on & 8)) {
          uint64_t v[4]; for (int k = 0; k < 4; k++) v[k] = __atomic_exchange_n(&nfs_lim_st[k], 0, __ATOMIC_ACQ_REL);
          fprintf(stderr, "[nfs-jobs] limit per %ds: %llu big job runs, %llu waited (%.2f ms avg), %llu went after %llu us\n", secs,
                  (unsigned long long)v[0], (unsigned long long)v[1], v[1] ? v[2] / 1e6 / v[1] : 0.0,
                  (unsigned long long)v[3], (unsigned long long)(nfs_lim_timeout_ns / 1000));
      }
      if (on < 0 || !(on & 1)) return; }
    int n = __atomic_load_n(&nfs_job_count, __ATOMIC_ACQUIRE);
    uint64_t v[NFS_JOB_MAX][5]; uint32_t sp[NFS_JOB_MAX][8]; int ord[NFS_JOB_MAX];
    for (int i = 0; i < n; i++) {
        for (int k = 0; k < 5; k++) v[i][k] = __atomic_exchange_n(&nfs_job_st[i][k], 0, __ATOMIC_ACQ_REL);
        for (int k = 0; k < 8; k++) sp[i][k] = __atomic_exchange_n(&nfs_job_on_spu[i][k], 0, __ATOMIC_ACQ_REL);
        ord[i] = i;
    }
    for (int i = 1; i < n; i++) { int t = ord[i], k = i; while (k > 0 && v[ord[k - 1]][1] < v[t][1]) { ord[k] = ord[k - 1]; k--; } ord[k] = t; }
    char line[3072]; int o = snprintf(line, sizeof line, "[nfs-jobs] per %ds (name runs, wall avg/max ms, cpu avg ms, runs on SPU thread 0..7[, boosted]):", secs);
    for (int r = 0; r < n && r < 24 && o < (int)sizeof line - 200; r++) {
        int i = ord[r]; if (!v[i][0]) break;
        o += snprintf(line + o, sizeof line - o, " %s %llu, %.3f/%.1f, %.3f, %u/%u/%u/%u/%u/%u/%u/%u%s;", nfs_job_name[i], (unsigned long long)v[i][0],
                      v[i][1] / 1e6 / v[i][0], v[i][2] / 1e6, v[i][3] / 1e6 / v[i][0],
                      sp[i][0], sp[i][1], sp[i][2], sp[i][3], sp[i][4], sp[i][5], sp[i][6], sp[i][7], v[i][4] ? ", b" : "");
    }
    fprintf(stderr, "%s\n", line);
}
/* 1 once this SPU thread has run a real job (a lifted overlay that is not the "_job" glue).
   The SPU idle code lets only such threads hold the polling role: ProStreet's 6th Job Manager
   worker (group 0x1005) never gets a job, so as the poller it never woke a parked worker. */
static _Thread_local int nfs_job_ran;
int nfs_spu_ran_job(void) { return nfs_job_ran; }
static void nfs_job_note_ran(void *fn, uint32_t spu) {
    if (__atomic_load_n(&nfs_job_on, __ATOMIC_ACQUIRE) < 0) nfs_job_init();
    int j = nfs_job_id(fn);
    if (nfs_job_glue[j]) return;
    nfs_job_ran = 1;
    fprintf(stderr, "[nfs-jobs] spu thread %u ran its first job (%s): it may poll for work\n", (unsigned)spu, nfs_job_name[j]);
}
/* Build 12: lookup_jobs tries each job's table in a fixed order, so a function of the 29th job
   pays 28 misses (memcmp checks) on every lookup. The build also passes the same lookups as a
   table (tools/hint_lookups.py). We try first the job that matched last time at this address;
   if it does not match, the others in the original order. NFS_LOOKUP_HINT=0: the plain chain.
   NFS_LOOKUP_CHECK=1: also run the chain and count the answers that differ (the chain's answer is used). */
typedef spu_lifted_fn (*nfs_lookup_fn)(spu_context *, uint32_t);
#include "SpuFragDelta.h"   /* g_spu_frag_delta (Build 13: a TSD slot, no thread-local call) */
static nfs_lookup_fn const *nfs_lk_tab;
static int nfs_lk_n, nfs_lk_mode = -1;
static uint8_t nfs_lk_hint[SPU_LS_SIZE / 4];
static uint64_t nfs_lk_calls, nfs_lk_diff;
void nfs_set_overlay_lookups(nfs_lookup_fn const *tab, int n) {
    nfs_lk_tab = tab;
    nfs_lk_n = n < 255 ? n : 0;
}
static spu_lifted_fn nfs_lookup_hinted(spu_context *ctx, uint32_t pc) {
    uint8_t *slot = &nfs_lk_hint[(pc >> 2) & (SPU_LS_SIZE / 4 - 1)];
    int h = (int)__atomic_load_n(slot, __ATOMIC_RELAXED) - 1;
    spu_lifted_fn fn;
    if (h >= 0 && h < nfs_lk_n && (fn = nfs_lk_tab[h](ctx, pc))) return fn;
    for (int i = 0; i < nfs_lk_n; ++i) {
        if (i == h) continue;
        if ((fn = nfs_lk_tab[i](ctx, pc))) {
            __atomic_store_n(slot, (uint8_t)(i + 1), __ATOMIC_RELAXED);
            return fn;
        }
    }
    return NULL;
}
/* Build 16: inside one job's lookup (tools/lift_overlays.py job_lookup_source), try first the load
   address of the last match on this SPU, with the same checks, before the scan of the pc's bucket.
   NFS_JOB_HINT=1: on. NFS_JOB_HINT=2: check (also scan; the scan's answer is used; count the hint hits
   and the answers that differ). Default 0 = scan only, as before (parked 25 Nov 17:45Z: the gain is about
   2 % and too small to measure on the chase; Mac check: 0 differences in 141.6M lookups). */
int nfs_job_hint = 0;
static uint64_t nfs_jh_calls, nfs_jh_hits, nfs_jh_diff;
void nfs_job_hint_check(const char *job, uint32_t pc, spu_lifted_fn a, uint32_t da, spu_lifted_fn b, uint32_t db) {
    uint64_t n = b ? __atomic_add_fetch(&nfs_jh_calls, 1, __ATOMIC_RELAXED) : __atomic_load_n(&nfs_jh_calls, __ATOMIC_RELAXED);
    if (a && b) __atomic_add_fetch(&nfs_jh_hits, 1, __ATOMIC_RELAXED);
    if (a && (a != b || da != db)) {
        uint64_t d = __atomic_add_fetch(&nfs_jh_diff, 1, __ATOMIC_RELAXED);
        if (d <= 20)
            fprintf(stderr, "[nfs] SPU job lookup hint differs in %s at 0x%05x: hint %p (+0x%x), scan %p (+0x%x)\n", job, pc,
                    (void *)a, da, (void *)b, db);
    }
    if (b && (n & ((1u << 20) - 1)) == 0)
        fprintf(stderr, "[nfs] SPU job lookup hint check: %llu lookups, %llu hint hits, %llu differ\n", (unsigned long long)n,
                (unsigned long long)__atomic_load_n(&nfs_jh_hits, __ATOMIC_RELAXED), (unsigned long long)__atomic_load_n(&nfs_jh_diff, __ATOMIC_RELAXED));
}
static spu_lifted_fn nfs_lookup(spu_context *ctx, uint32_t pc) {
    if (__builtin_expect(nfs_lk_mode < 0, 0)) {
        const char *h = getenv("NFS_LOOKUP_HINT"), *c = getenv("NFS_LOOKUP_CHECK"), *j = getenv("NFS_JOB_HINT");
        int m = (c && *c == '1') ? 2 : (h && *h == '0') ? 0 : 1;
        fprintf(stderr, "[nfs] SPU job lookup: %s, %d job tables\n",
                m == 2 ? "last match first, checked against the fixed order (NFS_LOOKUP_CHECK)" :
                m == 1 ? "last match first (NFS_LOOKUP_HINT=0: fixed order)" : "fixed order (NFS_LOOKUP_HINT=0)", nfs_lk_n);
        nfs_job_hint = (j && *j == '1') ? 1 : (j && *j == '2') ? 2 : 0;
        fprintf(stderr, "[nfs] SPU job lookup inside a job: %s\n",
                nfs_job_hint == 2 ? "last load first, checked against the scan (NFS_JOB_HINT=2)" :
                nfs_job_hint == 1 ? "last load first (NFS_JOB_HINT=1)" : "scan only (default; NFS_JOB_HINT=1: last load first)");
        nfs_lk_mode = m;
    }
    if (!lookup_overlay) return NULL;
    if (nfs_lk_mode == 0 || !nfs_lk_tab || !nfs_lk_n) return lookup_overlay(ctx, pc);
    if (nfs_lk_mode == 1) return nfs_lookup_hinted(ctx, pc);
    spu_lifted_fn a = nfs_lookup_hinted(ctx, pc);
    uint32_t da = g_spu_frag_delta;
    spu_lifted_fn b = lookup_overlay(ctx, pc);
    uint64_t n = __atomic_add_fetch(&nfs_lk_calls, 1, __ATOMIC_RELAXED), d = nfs_lk_diff;
    if (a != b || (b && da != g_spu_frag_delta)) {
        d = __atomic_add_fetch(&nfs_lk_diff, 1, __ATOMIC_RELAXED);
        if (d <= 20) {
            Dl_info ia = {0}, ib = {0};
            dladdr((void *)a, &ia); dladdr((void *)b, &ib);
            fprintf(stderr, "[nfs] SPU job lookup differs at 0x%05x: last match %s (+0x%x), fixed order %s (+0x%x)\n", pc,
                    ia.dli_sname ? ia.dli_sname : "none", da, ib.dli_sname ? ib.dli_sname : "none", g_spu_frag_delta);
        }
    }
    if ((n & ((1u << 20) - 1)) == 0)
        fprintf(stderr, "[nfs] SPU job lookup check: %llu lookups, %llu differ\n", (unsigned long long)n, (unsigned long long)d);
    return b;
}
/* Build 15: Undercover's sound kernel (study log and test switch).
   The EA::Jobs worker (image spu_0002) calls each job it picks through 0x3FF30 (link 0x3FF34), with r3..r6
   from the job's descriptor. The sound kernel's descriptor has r4 = 0x0144AE80 (its code) and r5 = 0x20.
   It has the top queue priority (entry 0x20000000: field 0, key 0), is picked once per sound block
   (187.5 a second) and runs about 700 small sound jobs; the last one (job31) sends the "block done"
   event that wakes the sound thread.
   NFS_SND_QOS=ui|in: the worker that picked the kernel runs at that QoS until it picks its next job or goes idle.
   Build 16: ui by default (NFS_SND_QOS=0 off). On the iPad the kernel's CPU time per block rose from about 1.2 ms
   to 3.4-4.1 ms in busy chase moments (a slower core); at ui it stays lower, and the late sound holes went away.
   It acts only on the worker that picked this kernel (r4 = 0x0144AE80, r5 = 0x20), so other games are untouched.
   NFS_SND_RES=<n> (Build 16 test): keep the worker on SPU thread n free for the kernel. Each worker has a
   "kinds" byte b (its init byte 1, kept in LS 0x3FFF1). Each queue entry has a 6-bit field F (word 0 bits 28..23).
   A worker may take an entry only if ~F & b != 0 (main loop 0x3F488). Among the ready entries it takes the lowest
   (entry | r119), where r119 = (~b & 0x3F) << 23 in words 0 and 2 (set once at start), so entries it may not take
   sort last. In the chase: worker 0 has b = 0x01, workers 1..4 b = 0x3F. The kernel's entry has F = 0; the long
   jobs have F = 0x3D (job1_rc, job2_rc, job3, job10, job11: worker 0 never takes them) or 0x3E (job7_rc, job12).
   Once Undercover's kernel has been picked (so other games are never touched), at each pick of worker n we set its
   b to (b & 0x3C), or 0x04 if that is 0, and r119 to match (again if the game resets them). It then skips both
   long kinds and still takes F = 0 entries. Byte 1 of LS 0x3FFF0 is read only by the main loop (jobs read bytes 0
   and words 1..2 there), so only the scheduling changes: no job code, and the game supports any kinds byte.
   NFS_SND_LOG then also prints each worker's b and r119 mask once and the kernel picks per worker.
   NFS_SND_LOG=1 (printed with NFS_SPU_IDLE_LOG): per 10 s, kernel picks and the gaps between them, the time
   from the sound thread's wait (AUDIO_WAIT=1) to the pick, pick to job31 (wall and thread CPU), and how many
   other workers were in a job at the pick. */
static _Thread_local int nfs_snd_boosted, nfs_snd_prev_rel, nfs_snd_j31seen;
static _Thread_local qos_class_t nfs_snd_prev_qos;
static _Thread_local uint64_t nfs_snd_t0, nfs_snd_c0;
static uint64_t nfs_snd_last_pick, nfs_snd_wait_t0;
static uint8_t nfs_snd_is31[NFS_JOB_MAX];   /* 0 not known, 1 job31, 2 other */
enum { SS_PICKS, SS_GAP_NS, SS_GAP_MAX, SS_GAP6, SS_WAIT_N, SS_WAIT_NS, SS_WAIT_MAX, SS_WAIT2, SS_PRE,
       SS_RUN_N, SS_RUN_NS, SS_RUN_MAX, SS_RUN_CPU, SS_RUN3, SS_RUN5, SS_BUSY, SS_ALLBUSY, SS_IDLE_END, SS_NO31,
       SS_BOOST, SS_SCOPE_NS, SS_N };
static uint64_t nfs_snd_st[SS_N];
static uint64_t nfs_snd_wpick[8];   /* kernel picks per worker (SPU thread id & 7) */
static uint8_t nfs_snd_mask_seen[8];
static int nfs_snd_uc, nfs_snd_kept;   /* Undercover's sound kernel seen at a pick; times the reserve set a worker's kinds */
#define NFS_SND_KINDS 0x3FFF1u   /* LS byte: the worker's kinds byte b (see NFS_SND_RES) */
/* The worker's queue mask (see NFS_SND_RES): r119 words 0 and 2 = m << 23, words 1 and 3 = 0. -1 if r119 is not that. */
static int nfs_snd_mask(const spu_context *ctx) {
    const u128 *r = &ctx->gpr[119];
    const uint32_t w = r->_u32[0];
    if ((w & ~0x1F800000u) || r->_u32[1] || r->_u32[2] != w || r->_u32[3]) return -1;
    return (int)(w >> 23);
}
static void nfs_snd_max(uint64_t *m, uint64_t v) { uint64_t o = __atomic_load_n(m, __ATOMIC_RELAXED); while (v > o && !__atomic_compare_exchange_n(m, &o, v, 1, __ATOMIC_RELAXED, __ATOMIC_RELAXED)) {} }
#define SS_ADD(k, v) __atomic_fetch_add(&nfs_snd_st[k], (uint64_t)(v), __ATOMIC_RELAXED)
/* The sound thread starts waiting for a block (sys_cond_wait, AUDIO_WAIT=1 hook in sys_event.c). */
void nfs_snd_wait_begin(void) {
    if (nfs_snd_on > 0 && (nfs_snd_on & 1)) __atomic_store_n(&nfs_snd_wait_t0, clock_gettime_nsec_np(CLOCK_UPTIME_RAW), __ATOMIC_RELEASE);
}
static void nfs_snd_end(int idle) {
    nfs_snd_in = 0;
    if (nfs_snd_boosted) { pthread_set_qos_class_self_np(nfs_snd_prev_qos, nfs_snd_prev_rel); nfs_snd_boosted = 0; }
    if (nfs_snd_on & 1) {
        SS_ADD(SS_SCOPE_NS, clock_gettime_nsec_np(CLOCK_UPTIME_RAW) - nfs_snd_t0);
        if (idle) SS_ADD(SS_IDLE_END, 1);
        if (!nfs_snd_j31seen) SS_ADD(SS_NO31, 1);
    }
}
static void nfs_snd_step(spu_context *ctx, void *fn) {
    const int on = nfs_snd_on;
    if (ctx->gpr[0]._u32[0] == 0x3FF34u) {   /* this worker picked a job */
        if (nfs_snd_in) nfs_snd_end(0);
        nfs_snd_slot = (int)(ctx->spu_id & 7);
        nfs_snd_busy[nfs_snd_slot] = 1;
        const int kern = ctx->gpr[4]._u32[0] == 0x0144AE80u && ctx->gpr[5]._u32[0] == 0x20u;
        if (__builtin_expect(kern && !nfs_snd_uc, 0)) {   /* Undercover's kernel: the reserve only acts after this */
            nfs_snd_uc = 1;
            if (on & 2) fprintf(stderr, "[nfs-snd] sound kernel picked (spu %u): its worker runs at QoS %s while it runs\n", ctx->spu_id,
                                nfs_snd_qos == QOS_CLASS_USER_INTERACTIVE ? "ui" : "in");
        }
        if (__builtin_expect(!nfs_snd_mask_seen[nfs_snd_slot] || ((on & 4) && nfs_snd_slot == nfs_snd_res && nfs_snd_uc), 0)) {
            const int m = nfs_snd_mask(ctx);
            uint8_t *kb = ctx->ls + NFS_SND_KINDS;
            const uint8_t b = *kb;
            if (!nfs_snd_mask_seen[nfs_snd_slot]) {
                nfs_snd_mask_seen[nfs_snd_slot] = 1;
                if (m >= 0 && (on & 5)) fprintf(stderr, "[nfs-snd] worker %d (spu %u) kinds %02x, order mask %02x\n", nfs_snd_slot, ctx->spu_id, b, m);
            }
            if (m >= 0 && (on & 4) && nfs_snd_slot == nfs_snd_res && nfs_snd_uc) {
                uint8_t nb = b & 0x3C; if (!nb) nb = 0x04;
                const int nm = ~nb & 0x3F;
                if (b != nb || m != nm) {
                    *kb = nb; ctx->gpr[119]._u32[0] = ctx->gpr[119]._u32[2] = (uint32_t)nm << 23;
                    const int k = nfs_snd_kept++;
                    if (k < 4) fprintf(stderr, "[nfs-snd] worker %d (spu %u) kinds %02x, order mask %02x; kept for the sound kernel%s: now kinds %02x, mask %02x\n",
                                       nfs_snd_slot, ctx->spu_id, b, m, k ? " again" : "", nb, nm);
                }
            }
        }
        if (!kern) return;
        if (on & 1) __atomic_fetch_add(&nfs_snd_wpick[nfs_snd_slot], 1, __ATOMIC_RELAXED);
        if (!(on & 3)) return;
        nfs_snd_in = 1;
        if (on & 2) {
            if (pthread_get_qos_class_np(pthread_self(), &nfs_snd_prev_qos, &nfs_snd_prev_rel) == 0 &&
                pthread_set_qos_class_self_np(nfs_snd_qos, 0) == 0) nfs_snd_boosted = 1;
        }
        if (!(on & 1)) return;
        const uint64_t now = clock_gettime_nsec_np(CLOCK_UPTIME_RAW);
        nfs_snd_t0 = now; nfs_snd_c0 = clock_gettime_nsec_np(CLOCK_THREAD_CPUTIME_ID); nfs_snd_j31seen = 0;
        if (nfs_snd_boosted) SS_ADD(SS_BOOST, 1);
        SS_ADD(SS_PICKS, 1);
        const uint64_t last = __atomic_exchange_n(&nfs_snd_last_pick, now, __ATOMIC_ACQ_REL);
        if (last && now > last) {
            const uint64_t g = now - last;
            SS_ADD(SS_GAP_NS, g); nfs_snd_max(&nfs_snd_st[SS_GAP_MAX], g);
            if (g > 6000000) SS_ADD(SS_GAP6, 1);
        }
        const uint64_t w0 = __atomic_load_n(&nfs_snd_wait_t0, __ATOMIC_ACQUIRE);
        if (w0 && w0 > last && w0 <= now && now - w0 < 100000000) {
            const uint64_t w = now - w0;
            SS_ADD(SS_WAIT_N, 1); SS_ADD(SS_WAIT_NS, w); nfs_snd_max(&nfs_snd_st[SS_WAIT_MAX], w);
            if (w > 2000000) SS_ADD(SS_WAIT2, 1);
        } else if (w0) SS_ADD(SS_PRE, 1);
        int busy = 0;
        for (int k = 0; k < 8; k++) if (k != nfs_snd_slot) busy += __atomic_load_n(&nfs_snd_busy[k], __ATOMIC_RELAXED);
        SS_ADD(SS_BUSY, busy);
        if (busy >= 4) SS_ADD(SS_ALLBUSY, 1);
        return;
    }
    /* a sound job inside the kernel: is it job31 (the one that sends "block done")? */
    if (!(on & 1) || nfs_snd_j31seen) return;
    const int j = nfs_job_id(fn);
    if (!nfs_snd_is31[j]) nfs_snd_is31[j] = (strcmp(nfs_job_name[j], "undercover_job31") && strcmp(nfs_job_name[j], "undercover_job31_rc")) ? 2 : 1;
    if (nfs_snd_is31[j] != 1) return;
    nfs_snd_j31seen = 1;
    const uint64_t w = clock_gettime_nsec_np(CLOCK_UPTIME_RAW) - nfs_snd_t0, c = clock_gettime_nsec_np(CLOCK_THREAD_CPUTIME_ID) - nfs_snd_c0;
    SS_ADD(SS_RUN_N, 1); SS_ADD(SS_RUN_NS, w); SS_ADD(SS_RUN_CPU, c); nfs_snd_max(&nfs_snd_st[SS_RUN_MAX], w);
    if (w > 3000000) SS_ADD(SS_RUN3, 1);
    if (w > 5000000) SS_ADD(SS_RUN5, 1);
}
static void nfs_snd_log(int secs) {
    uint64_t v[SS_N];
    for (int k = 0; k < SS_N; k++) v[k] = __atomic_exchange_n(&nfs_snd_st[k], 0, __ATOMIC_ACQ_REL);
    if (!v[SS_PICKS]) return;
    const double p = (double)v[SS_PICKS];
    fprintf(stderr, "[nfs-snd] per %ds: kernel picks %llu (gap avg %.2f max %.1f ms, over 6 ms %llu); sound thread wait to pick: %llu, avg %.2f max %.1f ms,"
            " over 2 ms %llu, picked before the wait %llu; pick to job31: %llu, wall avg %.2f max %.1f ms, cpu avg %.2f ms, over 3 ms %llu, over 5 ms %llu;"
            " other workers in a job at the pick avg %.2f, 4+ busy %llu; kernel run (pick to next pick or idle) avg %.2f ms, ended by idle %llu, no job31 %llu; boosted %llu\n",
            secs, (unsigned long long)v[SS_PICKS], v[SS_PICKS] > 1 ? v[SS_GAP_NS] / 1e6 / (p - 1) : 0.0, v[SS_GAP_MAX] / 1e6, (unsigned long long)v[SS_GAP6],
            (unsigned long long)v[SS_WAIT_N], v[SS_WAIT_N] ? v[SS_WAIT_NS] / 1e6 / v[SS_WAIT_N] : 0.0, v[SS_WAIT_MAX] / 1e6,
            (unsigned long long)v[SS_WAIT2], (unsigned long long)v[SS_PRE],
            (unsigned long long)v[SS_RUN_N], v[SS_RUN_N] ? v[SS_RUN_NS] / 1e6 / v[SS_RUN_N] : 0.0, v[SS_RUN_MAX] / 1e6,
            v[SS_RUN_N] ? v[SS_RUN_CPU] / 1e6 / v[SS_RUN_N] : 0.0, (unsigned long long)v[SS_RUN3], (unsigned long long)v[SS_RUN5],
            v[SS_BUSY] / p, (unsigned long long)v[SS_ALLBUSY], v[SS_SCOPE_NS] / 1e6 / p,
            (unsigned long long)v[SS_IDLE_END], (unsigned long long)v[SS_NO31], (unsigned long long)v[SS_BOOST]);
    uint64_t w[8]; for (int k = 0; k < 8; k++) w[k] = __atomic_exchange_n(&nfs_snd_wpick[k], 0, __ATOMIC_ACQ_REL);
    fprintf(stderr, "[nfs-snd] kernel picks per worker (SPU thread 0..7) per %ds: %llu/%llu/%llu/%llu/%llu/%llu/%llu/%llu\n", secs,
            (unsigned long long)w[0], (unsigned long long)w[1], (unsigned long long)w[2], (unsigned long long)w[3],
            (unsigned long long)w[4], (unsigned long long)w[5], (unsigned long long)w[6], (unsigned long long)w[7]);
}
static spu_lifted_fn nfs_plug_lookup_body(spu_context *ctx, uint32_t pc) {
    spu_lifted_fn fn = nfs_lookup(ctx, pc);
    if (fn) {
        /* NFS_DMA_GUARD (c): the job manager's pick, for the log of a later DMA into a stack (StackGuard.c). */
        if (__builtin_expect(ctx->gpr[0]._u32[0] == 0x3FF34u, 0) && g_nfs_sg_on > 0) nfs_sg_pick(ctx, (void *)fn);
        if (nfs_job_on) {
            const int prev = nfs_job_cur;
            nfs_job_enter((void *)fn, ctx->spu_id);
            if (__builtin_expect(nfs_job_on > 0 && (nfs_job_on & 16), 0)) {
                if (ctx->gpr[0]._u32[0] == 0x3FF34u) nfs_jq_probe(ctx, (void *)fn);
                else if (nfs_jq_pend.on) { int j = nfs_job_id((void *)fn); if (!nfs_job_glue[j]) nfs_jq_commit(ctx, j); }
                else {   /* a job entered some other way: who called it (first 4 per job, then every 20000th) */
                    static int seen[NFS_JOB_MAX]; static uint64_t other;
                    int j = nfs_job_id((void *)fn);
                    uint64_t n = __atomic_fetch_add(&other, 1, __ATOMIC_RELAXED);
                    if (!nfs_job_glue[j] && j != nfs_job_last_jq && (__atomic_fetch_add(&seen[j], 1, __ATOMIC_RELAXED) < 4 || n % 20000 == 0)) {
                        int c = prev;
                        fprintf(stderr, "[nfs-jq] %s entered at 0x%05x, r0 0x%05x, sp 0x%05x, image %d, thread running %s, spu %u\n", nfs_job_name[j], pc,
                                ctx->gpr[0]._u32[0], ctx->gpr[1]._u32[0], (int)ctx->image_id, c >= 0 ? nfs_job_name[c] : "-", ctx->spu_id);
                    }
                    nfs_job_last_jq = j;
                }
            }
        }
        if (__builtin_expect(nfs_snd_on > 0, 0) && (nfs_snd_in || ctx->gpr[0]._u32[0] == 0x3FF34u)) nfs_snd_step(ctx, (void *)fn);
        if (__builtin_expect(!nfs_job_ran, 0)) nfs_job_note_ran((void *)fn, ctx->spu_id);
    }
    return fn;
}

/* Build 15: exact check of the rc twins of Undercover's sound jobs (NFS_SND_VERIFY=<n>, a Mac test switch).
   Every n-th pick of the sound kernel (one sound block, about 700 small jobs; see nfs_snd_step) runs three times
   at once, from the same start:
   - the game's own SPU thread runs it on the normal (plain) path: the reference, and the only one with effects;
   - helper "rc" runs it on the rc path, helper "plain" on the plain path again (this checks the check),
     each on its own copy of the SPU state taken at the pick (128 registers, the 256 KB local store, the rest).
   The helpers do no channel work. At each channel call of the block (DMA command, channel read and count,
   channel write, stop) each helper must arrive with the same call and value, the same 128 registers, the same
   DMA setup (local address, main address, size, tag, mask) and job image; at a DMA command, at a stop and at the
   end also the same 256 KB local store, byte for byte. Then the game thread makes the real call and hands each
   helper its result, its channel state and, after a DMA command, its local store: so the DMA-in data and every
   other input reach both paths exactly as recorded on the game thread, and every output is compared byte for byte
   (DMA out = local store + address + size; channel writes; the final registers and local store).
   The first difference ends that helper's run and prints one "[nfs-vfy] DIFFERENT" line (what, where).
   Every 10 s: "[nfs-vfy]" blocks checked, rc path identical X of Y, plain path (self-check) identical X of Y.
   Unset: nothing runs; the channel calls cost one load of g_nfs_chv_any. */
#include <sched.h>
#include <unistd.h>
#include <setjmp.h>
#include <stddef.h>
extern spu_lifted_fn spu_rc_select(spu_lifted_fn);
enum { VK_WRCH = 1, VK_RDCH, VK_RCHCNT, VK_STOP, VK_LEAVE };
enum { VH_IDLE, VH_RUN, VH_DONE, VH_ABORTED };
/* Job entries (spu_plug_lookup) of a checked block: the last 8, with the 128 registers at entry, on the game
   thread and on each helper. A register-only difference then also says at which job entry it first shows. */
#define NFS_VFY_NLK 8
typedef struct { uint32_t pc, calls; spu_lifted_fn fn; u128 gpr[128]; } nfs_vfy_lk;
typedef struct nfs_vfy_h {
    int path;                         /* 1 plain, 2 rc */
    spu_context *sc;                  /* this helper's copy of the SPU */
    jmp_buf jb;
    int state;                        /* VH_*: RUN set by the game thread at the start, DONE / ABORTED by the helper */
    uint32_t start_gen, op_seq, ack_seq;
    int abort;
    spu_lifted_fn fn;
    uint32_t delta, ret;
    int op_kind;                      /* the helper's call, posted with op_seq */
    uint32_t op_ch;
    void *op_ra;                      /* its call site (lifted function) */
    u128 op_val;
    u128 res;                         /* the real call's result, posted with ack_seq */
    unsigned rc_used, glue_rc;
    uint64_t fpcr;                    /* the game thread's float mode (SPU threads round toward zero, flush denormals) */
    int ok, lost;                     /* game thread side, per block */
    int regdiff;                      /* registers differed at a call (outputs still compared) */
    uint32_t nops;
    uint32_t nlk;                     /* job entries so far (helper side) */
    nfs_vfy_lk lk[NFS_VFY_NLK];
} nfs_vfy_h;
static nfs_vfy_h nfs_vfy_hs[2];
static int nfs_vfy_every, nfs_vfy_stop, nfs_vfy_busy, nfs_vfy_inblock;
static uint64_t nfs_vfy_busy_ns, nfs_vfy_next_log, nfs_vfy_t_start;
/* NFS_VFY_JOBS: which job calls of the Job Manager (link 0x3FF34) are checked. "snd" (the default) = the sound
   kernel, "rc" = every job whose code has rc twins, or job names ("undercover_job2,prostreet_job15").
   Index 0 = the sound kernel, j + 1 = job j (nfs_job_id). Each is picked every n-th call on its own count. */
static char nfs_vfy_jobs[512] = ",snd,";
static int nfs_vfy_snd = 1, nfs_vfy_sel;
static uint8_t nfs_vfy_jsel[NFS_JOB_MAX];        /* 0 not decided yet, 1 checked, 2 not */
static uint64_t nfs_vfy_jpicks[NFS_JOB_MAX + 1];
static uint64_t nfs_vfy_jst[NFS_JOB_MAX + 1][7]; /* blocks, rc identical, rc registers only, plain identical, left early, top rc, ended at a stop/halt */
static _Thread_local int t_vfy_jx;               /* the pick's index, game thread */
/* NFS_VFY_LINKS: the job calls to check, by their link (r0 at the job's entry; hex, comma list). Default 3ff34
   (Undercover's job kernel). ProStreet (NFS_JQ_PROBE=1 shows them): 3ff4c,1d40,4a0,cd8. */
static uint32_t nfs_vfy_links[8] = {0x3FF34u};
static int nfs_vfy_nlinks = 1;
static inline int nfs_vfy_is_link(uint32_t lr) {
    for (int i = 0; i < nfs_vfy_nlinks; i++) if (lr == nfs_vfy_links[i]) return 1;
    return 0;
}
static int nfs_vfy_jx;                           /* the checked block's index */
static _Thread_local int t_vfy_role;  /* 0 none, 1 game thread in a checked block, 2 helper */
static _Thread_local int t_vfy_orig;  /* game thread inside the real channel call */
static _Thread_local int t_vfy_left;  /* game thread: this block's check was ended early (stop, halt) */
static _Thread_local nfs_vfy_h *t_vfy_h;
static _Thread_local spu_context *t_vfy_ctx;
static _Thread_local spu_lifted_fn t_vfy_fn;
static _Thread_local spu_context *t_vfy_pctx;
static _Thread_local uint32_t t_vfy_pc, t_vfy_delta;
typedef struct { uint64_t blocks, left, stopped, skipped, same[3], diff[3], regonly[3], lost[3], ops, dmas, puts, put_bytes, rc_used, rc_blocks, rc_zero, ns, ns_max; } nfs_vfy_stats;
static nfs_vfy_stats nfs_vfy_st, nfs_vfy_tot;
static uint64_t nfs_vfy_blk;          /* number of the block being checked */
static uint32_t nfs_vfy_bops, nfs_vfy_bdmas, nfs_vfy_bputs, nfs_vfy_bput_bytes;
static int nfs_vfy_ndiff;
static uint32_t nfs_vfy_nglk;         /* job entries so far (game side) */
static nfs_vfy_lk nfs_vfy_glk[NFS_VFY_NLK];
static void nfs_vfy_lk_rec(nfs_vfy_lk *ring, uint32_t *n, const spu_context *ctx, uint32_t pc, uint32_t calls, spu_lifted_fn fn) {
    nfs_vfy_lk *e = &ring[*n % NFS_VFY_NLK];
    e->pc = pc & SPU_LS_MASK; e->calls = calls; e->fn = fn;
    memcpy(e->gpr, ctx->gpr, sizeof e->gpr);
    (*n)++;
}
static void *nfs_vfy_ra;            /* the game's call site of the current call */
static const char *const nfs_vfy_kname[] = {"-", "write", "read", "count", "stop", "leave"};

static inline void nfs_vfy_pause(unsigned *spin) {
    const unsigned s = ++*spin;
    if (s < 4000) {
#if defined(__aarch64__)
        __asm__ __volatile__("yield");
#endif
    } else if (s < 40000) sched_yield();
    else usleep(50);
}
__attribute__((constructor)) static void nfs_vfy_init(void) {
    const char *e = getenv("NFS_SND_VERIFY");
    if (!e || atoi(e) <= 0) return;
#if !TARGET_OS_OSX
    fprintf(stderr, "[nfs-vfy] NFS_SND_VERIFY is a Mac test switch: ignored here\n");
    return;
#endif
    nfs_vfy_every = atoi(e);
    nfs_vfy_hs[0].path = 1;
    nfs_vfy_hs[1].path = 2;
    const char *j = getenv("NFS_VFY_JOBS");
    if (j && *j) snprintf(nfs_vfy_jobs, sizeof nfs_vfy_jobs, ",%s,", j);
    nfs_vfy_snd = strstr(nfs_vfy_jobs, ",snd,") != NULL;
    nfs_vfy_sel = strcmp(nfs_vfy_jobs, ",snd,") != 0;
    const char *lk = getenv("NFS_VFY_LINKS");
    if (lk && *lk) {
        nfs_vfy_nlinks = 0;
        for (const char *s = lk; *s && nfs_vfy_nlinks < 8; ) {
            char *end;
            const unsigned long v = strtoul(s, &end, 16);
            if (end == s) break;
            nfs_vfy_links[nfs_vfy_nlinks++] = (uint32_t)v & SPU_LS_MASK;
            s = *end == ',' ? end + 1 : end;
        }
        fprintf(stderr, "[nfs-vfy] job calls checked by link (NFS_VFY_LINKS): %d links\n", nfs_vfy_nlinks);
    }
    g_nfs_chv_any = 1;
    fprintf(stderr, "[nfs-vfy] exact check of rc twins (jobs: %s): every %d-th call of each runs on the plain path (game), "
                    "the rc path and the plain path again (helpers), compared byte for byte (NFS_SND_VERIFY, NFS_VFY_JOBS)\n",
            nfs_vfy_jobs, nfs_vfy_every);
}
/* Helper thread: wait for a block, run it on its copy, report DONE (or ABORTED when told to stop). */
static void *nfs_vfy_main(void *arg) {
    nfs_vfy_h *h = arg;
    t_vfy_role = 2; t_vfy_force = h->path; t_vfy_h = h; g_nfs_chv_helper = 1;
    uint32_t gen = 0;
    for (;;) {
        unsigned spin = 0;
        while (__atomic_load_n(&h->start_gen, __ATOMIC_ACQUIRE) == gen) { if (++spin < 200) sched_yield(); else usleep(200); }
        gen = __atomic_load_n(&h->start_gen, __ATOMIC_ACQUIRE);
        g_spu_frag_delta = h->delta;
        g_spu_trampoline_fn = 0;
#if defined(__aarch64__)
        __asm__ __volatile__("msr fpcr, %0" :: "r"(h->fpcr));
#endif
        t_vfy_rc_used = h->glue_rc;
        int st;
        if (setjmp(h->jb) == 0) {
            h->fn(h->sc);
            if (g_spu_trampoline_fn || ((h->sc->pc ^ h->ret) & SPU_LS_MASK)) spu_drain_call(h->sc, h->ret);
            st = VH_DONE;
        } else st = VH_ABORTED;
        g_spu_trampoline_fn = 0;
        h->rc_used = t_vfy_rc_used;
        __atomic_store_n(&h->state, st, __ATOMIC_RELEASE);
    }
    return NULL;
}
/* Helper side of a channel call: post it, wait for the game thread's result (or the order to stop). */
static u128 nfs_vfy_helper_op(int kind, uint32_t ch, u128 v, void *ra) {
    nfs_vfy_h *h = t_vfy_h;
    h->op_kind = kind; h->op_ch = ch; h->op_val = v; h->op_ra = ra;
    const uint32_t s = h->op_seq + 1;
    __atomic_store_n(&h->op_seq, s, __ATOMIC_RELEASE);
    unsigned spin = 0;
    while (__atomic_load_n(&h->ack_seq, __ATOMIC_ACQUIRE) != s) {
        if (__atomic_load_n(&h->abort, __ATOMIC_ACQUIRE)) longjmp(h->jb, 1);
        nfs_vfy_pause(&spin);
    }
    return h->res;
}
/* 1 + a reason when the helper's copy differs from the game thread's SPU. */
/* 2 + a reason when the helper's outputs or position differ (DMA setup, job image, end state, local store);
   1 + a reason (all differing registers) when only registers differ; 0 = the same. */
static int nfs_vfy_differs(const spu_context *a, const spu_context *b, int ls, int end, char *why, size_t n) {
    if (a->mfc_lsa != b->mfc_lsa || a->mfc_eah != b->mfc_eah || a->mfc_eal != b->mfc_eal || a->mfc_size != b->mfc_size ||
        a->mfc_tag != b->mfc_tag || a->mfc_tag_mask != b->mfc_tag_mask) {
        snprintf(why, n, "DMA setup: lsa %x ea %x:%x size %x tag %u mask %x here, lsa %x ea %x:%x size %x tag %u mask %x in the game",
                 b->mfc_lsa, b->mfc_eah, b->mfc_eal, b->mfc_size, b->mfc_tag, b->mfc_tag_mask,
                 a->mfc_lsa, a->mfc_eah, a->mfc_eal, a->mfc_size, a->mfc_tag, a->mfc_tag_mask);
        return 2;
    }
    if (a->image_id != b->image_id) { snprintf(why, n, "job image %d here, %d in the game", b->image_id, a->image_id); return 2; }
    if (end && (((a->pc ^ b->pc) & SPU_LS_MASK) || a->status != b->status || a->stop_code != b->stop_code || a->host_depth != b->host_depth)) {
        snprintf(why, n, "end state: pc %05x status %x stop %x depth %u here, pc %05x status %x stop %x depth %u in the game",
                 b->pc & SPU_LS_MASK, b->status, b->stop_code, b->host_depth, a->pc & SPU_LS_MASK, a->status, a->stop_code, a->host_depth);
        return 2;
    }
    if (ls && memcmp(a->ls, b->ls, SPU_LS_SIZE)) {
        uint32_t first = ~0u, nb = 0;
        for (uint32_t i = 0; i < SPU_LS_SIZE; i++)
            if (a->ls[i] != b->ls[i]) { if (first == ~0u) first = i; nb++; }
        snprintf(why, n, "local store: %u bytes differ, the first at 0x%05x (%02x here, %02x in the game)", nb, first, b->ls[first], a->ls[first]);
        return 2;
    }
    size_t k = 0;
    int nr = 0;
    for (int r = 0; r < 128; r++)
        if (memcmp(&a->gpr[r], &b->gpr[r], sizeof a->gpr[r])) {
            if (nr++ < 4 && k < n)
                k += snprintf(why + k, n - k, "%sr%d: %08x %08x %08x %08x here, %08x %08x %08x %08x in the game", nr > 1 ? "; " : "registers ", r,
                              b->gpr[r]._u32[0], b->gpr[r]._u32[1], b->gpr[r]._u32[2], b->gpr[r]._u32[3],
                              a->gpr[r]._u32[0], a->gpr[r]._u32[1], a->gpr[r]._u32[2], a->gpr[r]._u32[3]);
        }
    if (nr > 4 && k < n) snprintf(why + k, n - k, " (%d registers in all)", nr);
    return nr ? 1 : 0;
}
static const char *nfs_vfy_where(void *ra, char *buf, size_t n) {
    Dl_info di = {0};
    if (!ra) return "-";
    if (dladdr(ra, &di) && di.dli_sname) snprintf(buf, n, "%s+0x%lx", di.dli_sname, (unsigned long)((char *)ra - (char *)di.dli_saddr));
    else snprintf(buf, n, "%p", ra);
    return buf;
}
static void nfs_vfy_note(nfs_vfy_h *h, const char *what, const char *why, int kind, uint32_t ch) {
    char g[160], p[160];
    if (nfs_vfy_ndiff++ < 60)
        fprintf(stderr, "[nfs-vfy] %s: block %llu, %s path, at channel call %u (%s ch %u; game at %s, this path at %s): %s\n", what,
                (unsigned long long)nfs_vfy_blk, h->path == 2 ? "rc" : "plain", h->nops + 1, nfs_vfy_kname[kind], ch,
                nfs_vfy_where(kind == VK_LEAVE ? NULL : nfs_vfy_ra, g, sizeof g),
                nfs_vfy_where(kind == VK_LEAVE ? NULL : h->op_ra, p, sizeof p), why);
}
static void nfs_vfy_fail(nfs_vfy_h *h, const char *why, int kind, uint32_t ch) {
    h->ok = 0;
    __atomic_store_n(&h->abort, 1, __ATOMIC_RELEASE);
    nfs_vfy_note(h, "DIFFERENT", why, kind, ch);
}
/* Only registers differ: the block counts as different, but the path keeps going, so the check still shows
   whether its outputs (channel calls and values, DMA, local store) differ too. */
static void nfs_vfy_regs(nfs_vfy_h *h, const char *why, int kind, uint32_t ch, const spu_context *ga, const spu_context *pa) {
    if (!h->regdiff) {
        nfs_vfy_note(h, "DIFFERENT (registers only; this path goes on, outputs still checked)", why, kind, ch);
        /* NFS_VFY_SHOW=2,7,30 (Mac debug): also print these registers on both sides, same or not */
        const char *show = getenv("NFS_VFY_SHOW");
        if (show && nfs_vfy_ndiff <= 60) {
            for (const char *q = show; *q; ) {
                char *e; const long r = strtol(q, &e, 10);
                if (e == q) { q++; continue; }
                if (r >= 0 && r < 128)
                    fprintf(stderr, "[nfs-vfy]   show r%ld: %08x %08x %08x %08x here, %08x %08x %08x %08x in the game%s\n", r,
                            pa->gpr[r]._u32[0], pa->gpr[r]._u32[1], pa->gpr[r]._u32[2], pa->gpr[r]._u32[3],
                            ga->gpr[r]._u32[0], ga->gpr[r]._u32[1], ga->gpr[r]._u32[2], ga->gpr[r]._u32[3],
                            memcmp(&pa->gpr[r], &ga->gpr[r], 16) ? " (differs)" : "");
                q = e;
            }
        }
        /* the job entries since the block start, newest last (both sides made the same calls up to here) */
        if (nfs_vfy_ndiff <= 60) {
            const uint32_t ng = nfs_vfy_nglk, nh = h->nlk;
            fprintf(stderr, "[nfs-vfy]   job entries in this block: game %u, this path %u\n", ng, nh);
            const uint32_t n = ng < nh ? ng : nh;
            for (uint32_t i = n > NFS_VFY_NLK ? n - NFS_VFY_NLK : 0; i < n; i++) {
                const nfs_vfy_lk *g = &nfs_vfy_glk[i % NFS_VFY_NLK], *e = &h->lk[i % NFS_VFY_NLK];
                char wg[160], we[160], d[300];
                size_t k = 0; int nr = 0;
                d[0] = 0;
                for (int r = 0; r < 128; r++)
                    if (memcmp(&g->gpr[r], &e->gpr[r], 16)) {
                        if (nr++ < 3 && k < sizeof d)
                            k += snprintf(d + k, sizeof d - k, " r%d %08x %08x %08x %08x here / %08x %08x %08x %08x game;", r,
                                          e->gpr[r]._u32[0], e->gpr[r]._u32[1], e->gpr[r]._u32[2], e->gpr[r]._u32[3],
                                          g->gpr[r]._u32[0], g->gpr[r]._u32[1], g->gpr[r]._u32[2], g->gpr[r]._u32[3]);
                    }
                fprintf(stderr, "[nfs-vfy]   entry %u: pc %05x after call %u: game %s, this path %s%s: %s%s\n", i + 1, g->pc, g->calls,
                        nfs_vfy_where((void *)g->fn, wg, sizeof wg), nfs_vfy_where((void *)e->fn, we, sizeof we),
                        (g->pc != e->pc || g->calls != e->calls) ? " (NOT the same entry)" : "",
                        nr ? "registers differ:" : "registers identical", d);
            }
        }
    }
    h->regdiff = 1;
}
/* 1 = the helper posted call number `want`; 0 = it ended first or did not arrive in 5 s (h->lost). */
static int nfs_vfy_wait(nfs_vfy_h *h, uint32_t want) {
    uint64_t t0 = 0;
    unsigned spin = 0;
    for (;;) {
        if (__atomic_load_n(&h->op_seq, __ATOMIC_ACQUIRE) == want) return 1;
        if (__atomic_load_n(&h->state, __ATOMIC_ACQUIRE) != VH_RUN) return __atomic_load_n(&h->op_seq, __ATOMIC_ACQUIRE) == want;
        if ((spin & 1023) == 1023) {
            const uint64_t now = clock_gettime_nsec_np(CLOCK_UPTIME_RAW);
            if (!t0) t0 = now;
            else if (now - t0 > 5000000000ull) { h->lost = 1; return 0; }
        }
        nfs_vfy_pause(&spin);
    }
}
/* Game thread, before its real channel call: every helper still in step must be at the same call, in the same state. */
static void nfs_vfy_pre(spu_context *ctx, int kind, uint32_t ch, u128 v) {
    const int dma = kind == VK_WRCH && ch == MFC_Cmd;
    nfs_vfy_bops++;
    if (dma) {
        nfs_vfy_bdmas++;
        const uint32_t cmd = v._u32[0] & 0xFF;
        if (cmd < 0x40 && (cmd & 0x20)) { nfs_vfy_bputs++; nfs_vfy_bput_bytes += ctx->mfc_size; }
    }
    for (int i = 0; i < 2; i++) {
        nfs_vfy_h *h = &nfs_vfy_hs[i];
        if (!h->ok) continue;
        char why[200];
        if (!nfs_vfy_wait(h, h->nops + 1))
            nfs_vfy_fail(h, h->lost ? "this path did not reach the call within 5 s" : "this path ended before the call", kind, ch);
        else if (h->op_kind != kind || h->op_ch != ch) {
            snprintf(why, sizeof why, "this path made a different call (%s ch %u)", nfs_vfy_kname[h->op_kind], h->op_ch);
            nfs_vfy_fail(h, why, kind, ch);
        } else if (memcmp(&h->op_val, &v, sizeof v)) {
            snprintf(why, sizeof why, "value %08x %08x %08x %08x here, %08x %08x %08x %08x in the game",
                     h->op_val._u32[0], h->op_val._u32[1], h->op_val._u32[2], h->op_val._u32[3], v._u32[0], v._u32[1], v._u32[2], v._u32[3]);
            nfs_vfy_fail(h, why, kind, ch);
        } else {
            const int d = nfs_vfy_differs(ctx, h->sc, dma || kind >= VK_STOP, 0, why, sizeof why);
            if (d == 2) nfs_vfy_fail(h, why, kind, ch);
            else if (d == 1) nfs_vfy_regs(h, why, kind, ch, ctx, h->sc);
        }
    }
}
/* Game thread, after the real call: hand each helper the result and the channel state (and the local store after a DMA). */
static void nfs_vfy_post(spu_context *ctx, int kind, uint32_t ch, u128 res) {
    for (int i = 0; i < 2; i++) {
        nfs_vfy_h *h = &nfs_vfy_hs[i];
        if (!h->ok) continue;
        spu_context *sc = h->sc;
        if (kind == VK_WRCH && ch == MFC_Cmd) memcpy(sc->ls, ctx->ls, SPU_LS_SIZE);
        memcpy(&sc->decrementer, &ctx->decrementer, offsetof(spu_context, policy_mode) - offsetof(spu_context, decrementer));
        sc->image_id = ctx->image_id;
        sc->resident_ovl = ctx->resident_ovl;
        memcpy(sc->resident_code, ctx->resident_code, sizeof sc->resident_code);
        sc->resident_task = ctx->resident_task;
        sc->int_enable = ctx->int_enable;
        memcpy(&sc->list_stall_mask, &ctx->list_stall_mask, offsetof(spu_context, irq_saved) - offsetof(spu_context, list_stall_mask));
        h->res = res;
        h->nops++;
        __atomic_store_n(&h->ack_seq, h->nops, __ATOMIC_RELEASE);
    }
}
static void nfs_vfy_release(void) {
    t_vfy_role = 0; t_vfy_force = 0; t_vfy_orig = 0; t_vfy_ctx = NULL;
    __atomic_store_n(&nfs_vfy_inblock, 0, __ATOMIC_RELEASE);
    __atomic_store_n(&nfs_vfy_busy, 0, __ATOMIC_RELEASE);
}
/* Count one compared block for both paths (overall and per job). */
static void nfs_vfy_tally(void) {
    for (int i = 0; i < 2; i++) {
        const nfs_vfy_h *h = &nfs_vfy_hs[i];
        const int p = h->path;
        if (h->ok && !h->regdiff) { nfs_vfy_st.same[p]++; nfs_vfy_tot.same[p]++; }
        else { nfs_vfy_st.diff[p]++; nfs_vfy_tot.diff[p]++; }
        if (h->ok && h->regdiff) { nfs_vfy_st.regonly[p]++; nfs_vfy_tot.regonly[p]++; }
        if (h->lost) { nfs_vfy_st.lost[p]++; nfs_vfy_tot.lost[p]++; }
    }
    /* per job: blocks, rc identical, rc registers only, plain identical, (left early), the job's top function had an rc twin */
    uint64_t *js = nfs_vfy_jst[nfs_vfy_jx];
    const nfs_vfy_h *pl = &nfs_vfy_hs[0], *rc = &nfs_vfy_hs[1];
    js[0]++;
    if (rc->ok && !rc->regdiff) js[1]++;
    if (rc->ok && rc->regdiff) js[2]++;
    if (pl->ok && !pl->regdiff) js[3]++;
    if (rc->glue_rc) js[5]++;
}
static void nfs_vfy_log(void) {
    const uint64_t now = clock_gettime_nsec_np(CLOCK_UPTIME_RAW);
    if (!nfs_vfy_next_log) { nfs_vfy_next_log = now + 10000000000ull; nfs_vfy_t_start = now; return; }
    if (now < nfs_vfy_next_log) return;
    nfs_vfy_next_log = now + 10000000000ull;
    nfs_vfy_stats *s = &nfs_vfy_st, *t = &nfs_vfy_tot;
    const double b = s->blocks ? (double)s->blocks : 1.0;
    fprintf(stderr, "[nfs-vfy] per 10s: blocks checked %llu (left early %llu, skipped %llu); rc path identical %llu of %llu; plain path (self-check) "
                    "identical %llu of %llu; per block %.0f channel calls, %.0f DMA commands (%.0f out, %.1f KB out), %.0f rc twin entries; "
                    "check avg %.1f ms, max %.1f ms | since start (%.0f s): blocks %llu, rc identical %llu of %llu, plain identical %llu of %llu, "
                    "registers only (outputs identical): rc %llu, plain %llu; ended at a stop/halt (compared there) %llu; left early %llu, lost %llu, rc blocks with 0 rc twin entries %llu\n",
            (unsigned long long)s->blocks, (unsigned long long)s->left, (unsigned long long)s->skipped,
            (unsigned long long)s->same[2], (unsigned long long)(s->same[2] + s->diff[2]),
            (unsigned long long)s->same[1], (unsigned long long)(s->same[1] + s->diff[1]),
            s->ops / b, s->dmas / b, s->puts / b, s->put_bytes / b / 1024.0, s->rc_blocks ? (double)s->rc_used / s->rc_blocks : 0.0,
            s->ns / b / 1e6, s->ns_max / 1e6, (now - nfs_vfy_t_start) / 1e9,
            (unsigned long long)t->blocks, (unsigned long long)t->same[2], (unsigned long long)(t->same[2] + t->diff[2]),
            (unsigned long long)t->same[1], (unsigned long long)(t->same[1] + t->diff[1]),
            (unsigned long long)t->regonly[2], (unsigned long long)t->regonly[1], (unsigned long long)t->stopped,
            (unsigned long long)t->left, (unsigned long long)(t->lost[1] + t->lost[2]), (unsigned long long)t->rc_zero);
    memset(s, 0, sizeof *s);
    if (!nfs_vfy_sel) return;
    for (int i = 0; i <= NFS_JOB_MAX; i++) {
        const uint64_t *js = nfs_vfy_jst[i];
        if (!js[0] && !js[4]) continue;
        fprintf(stderr, "[nfs-vfy] per job since start: %s: blocks %llu, rc identical %llu of %llu (registers only %llu), plain identical %llu of %llu, "
                        "ended at a stop/halt %llu, left early %llu, top function rc twin %llu\n", i ? nfs_job_name[i - 1] : "sound kernel",
                (unsigned long long)js[0], (unsigned long long)js[1], (unsigned long long)js[0], (unsigned long long)js[2],
                (unsigned long long)js[3], (unsigned long long)js[0], (unsigned long long)js[6], (unsigned long long)js[4], (unsigned long long)js[5]);
    }
}
static void nfs_vfy_block(spu_context *ctx);
/* A pick of a checked job (role 0; jx 0 = the sound kernel, j + 1 = job j): every n-th one becomes a checked block. */
static spu_lifted_fn nfs_vfy_pick(spu_context *ctx, uint32_t pc, int jx) {
    const uint64_t n = __atomic_fetch_add(&nfs_vfy_jpicks[jx], 1, __ATOMIC_RELAXED);
    if (n % (uint64_t)nfs_vfy_every || nfs_vfy_stop || ctx->irq_frame) return nfs_plug_lookup_body(ctx, pc);
    if (__atomic_exchange_n(&nfs_vfy_busy, 1, __ATOMIC_ACQUIRE)) {
        /* a pick prepared but never run (its trampoline was not called) keeps the flag: take it back after 3 s */
        const uint64_t now = clock_gettime_nsec_np(CLOCK_UPTIME_RAW);
        if (__atomic_load_n(&nfs_vfy_inblock, __ATOMIC_ACQUIRE) || now - __atomic_load_n(&nfs_vfy_busy_ns, __ATOMIC_ACQUIRE) < 3000000000ull)
            return nfs_plug_lookup_body(ctx, pc);
        fprintf(stderr, "[nfs-vfy] a prepared pick was never run: taking the check back\n");
    }
    __atomic_store_n(&nfs_vfy_busy_ns, clock_gettime_nsec_np(CLOCK_UPTIME_RAW), __ATOMIC_RELEASE);
    t_vfy_force = 1;
    spu_lifted_fn fn = nfs_plug_lookup_body(ctx, pc);
    t_vfy_force = 0;
    if (!fn) { __atomic_store_n(&nfs_vfy_busy, 0, __ATOMIC_RELEASE); return fn; }
    t_vfy_fn = fn; t_vfy_pctx = ctx; t_vfy_pc = pc & SPU_LS_MASK; t_vfy_delta = g_spu_frag_delta; t_vfy_jx = jx;
    return nfs_vfy_block;
}
/* A Job Manager job call (link 0x3FF34) that is not the sound kernel: its job index + 1 when NFS_VFY_JOBS picks it, else -1. */
static int nfs_vfy_job_pick(spu_context *ctx, uint32_t pc) {
    t_vfy_force = 1;
    spu_lifted_fn f = nfs_lookup(ctx, pc);   /* the original code; the real lookup follows */
    t_vfy_force = 0;
    if (!f) return -1;
    if (__atomic_load_n(&nfs_job_on, __ATOMIC_ACQUIRE) < 0) nfs_job_init();
    const int j = nfs_job_id((void *)f);
    uint8_t s = __atomic_load_n(&nfs_vfy_jsel[j], __ATOMIC_RELAXED);
    if (!s) {
        char key[44];
        snprintf(key, sizeof key, ",%s,", nfs_job_name[j]);
        const int rc = spu_rc_select(f) != f;
        s = !nfs_job_glue[j] && (strstr(nfs_vfy_jobs, key) || (rc && strstr(nfs_vfy_jobs, ",rc,"))) ? 1 : 2;
        __atomic_store_n(&nfs_vfy_jsel[j], s, __ATOMIC_RELAXED);
        fprintf(stderr, "[nfs-vfy] job %s (entry 0x%05x, %s): %s\n", nfs_job_name[j], pc & SPU_LS_MASK,
                rc ? "has rc twins" : "no rc twin", s == 1 ? "checked" : "not checked");
    }
    return s == 1 ? j + 1 : -1;
}
static void nfs_vfy_block(spu_context *ctx) {
    spu_lifted_fn fn = t_vfy_fn;
    t_vfy_fn = NULL;
    if (!fn || t_vfy_pctx != ctx || t_vfy_pc != (ctx->pc & SPU_LS_MASK)) {   /* not the pick prepared on this thread */
        if (fn) __atomic_store_n(&nfs_vfy_busy, 0, __ATOMIC_RELEASE);
        fn = nfs_lookup(ctx, ctx->pc);
        if (fn) fn(ctx); else spu_interp_run(ctx, ctx->pc);
        return;
    }
    __atomic_store_n(&nfs_vfy_inblock, 1, __ATOMIC_RELEASE);
    const uint32_t ret = ctx->gpr[0]._u32[0] & SPU_LS_MASK;
    const uint64_t t0 = clock_gettime_nsec_np(CLOCK_UPTIME_RAW);
    int ready = !nfs_vfy_stop && !g_spu_trampoline_fn && !ctx->irq_frame;
    for (int i = 0; i < 2 && ready; i++) {
        nfs_vfy_h *h = &nfs_vfy_hs[i];
        if (!h->sc) {
            void *p = NULL;
            pthread_attr_t a;
            pthread_t th;
            if (posix_memalign(&p, 128, sizeof(spu_context))) { nfs_vfy_stop = 1; ready = 0; break; }
            memset(p, 0, sizeof(spu_context));
            h->sc = p;
            pthread_attr_init(&a);
            pthread_attr_setstacksize(&a, 64u << 20);
            pthread_attr_setdetachstate(&a, PTHREAD_CREATE_DETACHED);
            if (pthread_create(&th, &a, nfs_vfy_main, h)) { nfs_vfy_stop = 1; ready = 0; }
            pthread_attr_destroy(&a);
            continue;
        }
        unsigned spin = 0;   /* a helper told to stop last time may still be on its way out */
        const uint64_t w0 = clock_gettime_nsec_np(CLOCK_UPTIME_RAW);
        while (__atomic_load_n(&h->state, __ATOMIC_ACQUIRE) == VH_RUN) {
            if (clock_gettime_nsec_np(CLOCK_UPTIME_RAW) - w0 > 2000000000ull) {
                fprintf(stderr, "[nfs-vfy] the %s helper is stuck (no channel call for 2 s): check stopped\n", h->path == 2 ? "rc" : "plain");
                nfs_vfy_stop = 1; ready = 0;
                break;
            }
            nfs_vfy_pause(&spin);
        }
    }
    if (!ready) {
        nfs_vfy_st.skipped++; nfs_vfy_tot.skipped++;
        nfs_vfy_release();
        fn(ctx);
        return;
    }
    nfs_vfy_blk = nfs_vfy_tot.blocks + nfs_vfy_tot.left + 1;
    nfs_vfy_jx = t_vfy_jx;
    uint64_t fpcr = 0;
#if defined(__aarch64__)
    __asm__ __volatile__("mrs %0, fpcr" : "=r"(fpcr));
#endif
    nfs_vfy_bops = nfs_vfy_bdmas = nfs_vfy_bputs = nfs_vfy_bput_bytes = 0;
    for (int i = 0; i < 2; i++) {
        nfs_vfy_h *h = &nfs_vfy_hs[i];
        spu_context *sc = h->sc;
        memcpy(sc, ctx, sizeof *sc);
        sc->ls = sc->ls_store;
        if (ctx->ls != ctx->ls_store) memcpy(sc->ls_store, ctx->ls, SPU_LS_SIZE);
        sc->irq_frame = NULL;
        h->fn = h->path == 2 ? spu_rc_select(fn) : fn;
        h->glue_rc = h->fn != fn;
        h->delta = t_vfy_delta; h->ret = ret; h->fpcr = fpcr;
        h->ok = 1; h->lost = 0; h->regdiff = 0; h->nops = 0; h->rc_used = 0;
        h->op_seq = 0; h->ack_seq = 0; h->abort = 0; h->nlk = 0;
        __atomic_store_n(&h->state, VH_RUN, __ATOMIC_RELAXED);
        __atomic_fetch_add(&h->start_gen, 1, __ATOMIC_RELEASE);
    }
    nfs_vfy_nglk = 0;
    t_vfy_ctx = ctx; t_vfy_role = 1; t_vfy_force = 1; t_vfy_orig = 0; t_vfy_left = 0;
    fn(ctx);
    if (t_vfy_left) { t_vfy_left = 0; return; }   /* the check of this block already ended (nfs_vfy_abandon) */
    if (g_spu_trampoline_fn || ((ctx->pc ^ ret) & SPU_LS_MASK)) spu_drain_call(ctx, ret);
    if (t_vfy_left) { t_vfy_left = 0; return; }
    /* the end: each helper still in step must end too, with no call left over, in the same state */
    for (int i = 0; i < 2; i++) {
        nfs_vfy_h *h = &nfs_vfy_hs[i];
        const int p = h->path;
        if (h->ok) {
            uint64_t w0 = 0;
            unsigned spin = 0;
            char why[200];
            for (;;) {
                if (__atomic_load_n(&h->state, __ATOMIC_ACQUIRE) != VH_RUN) break;
                if (__atomic_load_n(&h->op_seq, __ATOMIC_ACQUIRE) != h->nops) {
                    snprintf(why, sizeof why, "this path made one more call (%s ch %u) after the game's block ended",
                             nfs_vfy_kname[h->op_kind], h->op_ch);
                    nfs_vfy_fail(h, why, VK_LEAVE, 0);
                    break;
                }
                if ((spin & 1023) == 1023) {
                    const uint64_t now = clock_gettime_nsec_np(CLOCK_UPTIME_RAW);
                    if (!w0) w0 = now;
                    else if (now - w0 > 5000000000ull) { h->lost = 1; nfs_vfy_fail(h, "this path did not end within 5 s", VK_LEAVE, 0); break; }
                }
                nfs_vfy_pause(&spin);
            }
            if (h->ok && __atomic_load_n(&h->state, __ATOMIC_ACQUIRE) == VH_DONE) {
                const int d = nfs_vfy_differs(ctx, h->sc, 1, 1, why, sizeof why);
                if (d == 2) nfs_vfy_fail(h, why, VK_LEAVE, 0);
                else if (d == 1) nfs_vfy_regs(h, why, VK_LEAVE, 0, ctx, h->sc);
            } else if (h->ok) nfs_vfy_fail(h, "this path stopped", VK_LEAVE, 0);
        }
        if (p == 2 && __atomic_load_n(&h->state, __ATOMIC_ACQUIRE) == VH_DONE) {
            nfs_vfy_st.rc_used += h->rc_used; nfs_vfy_st.rc_blocks++;
            nfs_vfy_tot.rc_used += h->rc_used; nfs_vfy_tot.rc_blocks++;
            if (!h->rc_used) nfs_vfy_tot.rc_zero++;
        }
    }
    nfs_vfy_tally();
    const uint64_t dt = clock_gettime_nsec_np(CLOCK_UPTIME_RAW) - t0;
    nfs_vfy_stats *ss[2] = {&nfs_vfy_st, &nfs_vfy_tot};
    for (int k = 0; k < 2; k++) {
        nfs_vfy_stats *s = ss[k];
        s->blocks++; s->ops += nfs_vfy_bops; s->dmas += nfs_vfy_bdmas; s->puts += nfs_vfy_bputs; s->put_bytes += nfs_vfy_bput_bytes;
        s->ns += dt;
        if (dt > s->ns_max) s->ns_max = dt;
    }
    nfs_vfy_release();
    nfs_vfy_log();
}
/* The game thread leaves the block early: end the check of this block. how 1 = a stop, 2 = a halt (spu_halt_jump):
   nfs_vfy_pre already compared both paths there (every register and the local store), so the block counts, up to
   that point (job7 ends each run with a stop). how 0 = not compared there: not counted. */
static void nfs_vfy_abandon(int how) {
    if (how) {
        nfs_vfy_tally();
        nfs_vfy_jst[nfs_vfy_jx][6]++;
        nfs_vfy_stats *ss[2] = {&nfs_vfy_st, &nfs_vfy_tot};
        for (int k = 0; k < 2; k++) {
            ss[k]->blocks++; ss[k]->stopped++;
            ss[k]->ops += nfs_vfy_bops; ss[k]->dmas += nfs_vfy_bdmas; ss[k]->puts += nfs_vfy_bputs; ss[k]->put_bytes += nfs_vfy_bput_bytes;
        }
        if (nfs_vfy_tot.stopped <= 3)
            fprintf(stderr, "[nfs-vfy] block %llu ended at a %s (compared there: registers and local store)\n",
                    (unsigned long long)nfs_vfy_blk, how == 1 ? "stop" : "halt");
    } else {
        nfs_vfy_st.left++; nfs_vfy_tot.left++;
        nfs_vfy_jst[nfs_vfy_jx][4]++;
        if (nfs_vfy_tot.left <= 5) fprintf(stderr, "[nfs-vfy] block %llu left early (inside a channel call): not counted\n", (unsigned long long)nfs_vfy_blk);
    }
    for (int i = 0; i < 2; i++)
        if (nfs_vfy_hs[i].ok) { nfs_vfy_hs[i].ok = 0; __atomic_store_n(&nfs_vfy_hs[i].abort, 1, __ATOMIC_RELEASE); }
    t_vfy_left = 1;
    nfs_vfy_release();
    nfs_vfy_log();
}
void nfs_chv_wrch(spu_context *ctx, uint32_t ch, u128 v, void (*orig)(spu_context *, uint32_t, u128)) {
    const int r = t_vfy_role;
    if (r == 2) { nfs_vfy_helper_op(VK_WRCH, ch, v, __builtin_return_address(1)); return; }
    if (r == 1 && !t_vfy_orig && ctx == t_vfy_ctx) {
        nfs_vfy_ra = __builtin_return_address(1);
        nfs_vfy_pre(ctx, VK_WRCH, ch, v);
        t_vfy_orig = 1; orig(ctx, ch, v); t_vfy_orig = 0;
        u128 z; memset(&z, 0, sizeof z);
        nfs_vfy_post(ctx, VK_WRCH, ch, z);
        return;
    }
    orig(ctx, ch, v);
}
u128 nfs_chv_rdch(spu_context *ctx, uint32_t ch, void *ra, u128 (*orig)(spu_context *, uint32_t, void *)) {
    const int r = t_vfy_role;
    u128 z; memset(&z, 0, sizeof z);
    if (r == 2) return nfs_vfy_helper_op(VK_RDCH, ch, z, ra);
    if (r == 1 && !t_vfy_orig && ctx == t_vfy_ctx) {
        nfs_vfy_ra = ra;
        nfs_vfy_pre(ctx, VK_RDCH, ch, z);
        t_vfy_orig = 1; u128 v = orig(ctx, ch, ra); t_vfy_orig = 0;
        nfs_vfy_post(ctx, VK_RDCH, ch, v);
        return v;
    }
    return orig(ctx, ch, ra);
}
uint32_t nfs_chv_rchcnt(spu_context *ctx, uint32_t ch, uint32_t (*orig)(spu_context *, uint32_t)) {
    const int r = t_vfy_role;
    u128 z; memset(&z, 0, sizeof z);
    if (r == 2) return nfs_vfy_helper_op(VK_RCHCNT, ch, z, __builtin_return_address(1))._u32[0];
    if (r == 1 && !t_vfy_orig && ctx == t_vfy_ctx) {
        nfs_vfy_ra = __builtin_return_address(1);
        nfs_vfy_pre(ctx, VK_RCHCNT, ch, z);
        t_vfy_orig = 1; const uint32_t c = orig(ctx, ch); t_vfy_orig = 0;
        z._u32[0] = c;
        nfs_vfy_post(ctx, VK_RCHCNT, ch, z);
        return c;
    }
    return orig(ctx, ch);
}
void nfs_chv_stop(spu_context *ctx) {
    const int r = t_vfy_role;
    u128 z; memset(&z, 0, sizeof z);
    z._u32[0] = ctx->stop_code; z._u32[1] = ctx->status;
    if (r == 2) { nfs_vfy_helper_op(VK_STOP, ctx->stop_code, z, NULL); longjmp(t_vfy_h->jb, 1); }
    if (r == 1 && !t_vfy_orig && ctx == t_vfy_ctx) { nfs_vfy_ra = NULL; nfs_vfy_pre(ctx, VK_STOP, ctx->stop_code, z); nfs_vfy_abandon(1); }
}
void nfs_chv_leave(int code) {
    u128 z; memset(&z, 0, sizeof z);
    if (t_vfy_role == 2) { nfs_vfy_helper_op(VK_LEAVE, (uint32_t)code, z, NULL); longjmp(t_vfy_h->jb, 1); }
    if (t_vfy_role == 1) {
        if (!t_vfy_orig && t_vfy_ctx) { nfs_vfy_ra = NULL; nfs_vfy_pre(t_vfy_ctx, VK_LEAVE, (uint32_t)code, z); nfs_vfy_abandon(2); }
        else nfs_vfy_abandon(0);
    }
}
spu_lifted_fn spu_plug_lookup(spu_context *ctx, uint32_t pc) {
    if (NFS_VFY_ON) {
        const int r = t_vfy_role;
        if (r == 2) {
            spu_lifted_fn f = nfs_lookup(ctx, pc);
            nfs_vfy_h *h = t_vfy_h;
            nfs_vfy_lk_rec(h->lk, &h->nlk, ctx, pc, __atomic_load_n(&h->op_seq, __ATOMIC_RELAXED), f);
            return f;
        }
        if (r == 1 && ctx == t_vfy_ctx && !t_vfy_orig) {
            spu_lifted_fn f = nfs_plug_lookup_body(ctx, pc);
            nfs_vfy_lk_rec(nfs_vfy_glk, &nfs_vfy_nglk, ctx, pc, nfs_vfy_bops, f);
            return f;
        }
        if (r == 0 && nfs_vfy_is_link(ctx->gpr[0]._u32[0])) {
            if (ctx->gpr[0]._u32[0] == 0x3FF34u && ctx->gpr[4]._u32[0] == 0x0144AE80u && ctx->gpr[5]._u32[0] == 0x20u) {
                if (nfs_vfy_snd) return nfs_vfy_pick(ctx, pc, 0);
            } else if (nfs_vfy_sel) {
                const int jx = nfs_vfy_job_pick(ctx, pc);
                if (jx > 0) return nfs_vfy_pick(ctx, pc, jx);
            }
        }
    }
    return nfs_plug_lookup_body(ctx, pc);
}

/* Rivals: the SPU job kernel's start-up code (LS 0x80..0x228) sits where it later loads its jobs (LS 0x80).
   A job's computed jump into its own code (turboScatter's store run: bi to 0x218) found the kernel's function
   at that address first and restarted the kernel, which then sent its "ready" event to port 0 and the PPU
   waited forever. tools/hint_lookups.py registers this guard at those addresses before the kernel's own
   entries (the registry serves the first entry), with the kernel's functions: it runs the job whose code is
   loaded there (spu_plug_lookup compares the bytes) and else the kernel's function. One guarded image. */
#define NFS_GUARD_MAX 64
extern void spu_register_function(uint32_t addr, spu_lifted_fn fn);
extern spu_lifted_fn spu_rc_select(spu_lifted_fn);
static uint32_t nfs_guard_addr[NFS_GUARD_MAX];
static spu_lifted_fn nfs_guard_fn[NFS_GUARD_MAX];
static int nfs_guard_n;
static void nfs_image_guard(spu_context *ctx) {
    const uint32_t pc = ctx->pc & 0x3fffc;
    spu_lifted_fn fn = spu_plug_lookup(ctx, pc);
    if (!fn) {
        for (int i = 0; i < nfs_guard_n; i++)
            if (nfs_guard_addr[i] == pc) { fn = spu_rc_select(nfs_guard_fn[i]); break; }
        if (!fn) { spu_interp_run(ctx, pc); return; }
    }
    __attribute__((musttail)) return fn(ctx);
}
void nfs_guard_image_fns(const uint32_t *addr, spu_lifted_fn const *fn, int n) {
    for (int i = 0; i < n && nfs_guard_n < NFS_GUARD_MAX; i++) {
        nfs_guard_addr[nfs_guard_n] = addr[i];
        nfs_guard_fn[nfs_guard_n++] = fn[i];
        spu_register_function(addr[i], nfs_image_guard);
    }
    fprintf(stderr, "[nfs] SPU job area guard on %d image functions (a loaded job wins there)\n", nfs_guard_n);
}

void spu_dispatch(spu_context *ctx, uint32_t target) {
    target &= 0x3fffc;
    spu_lifted_fn fn = spu_lifted_lookup(ctx, target);
    if (!fn) fn = spu_plug_lookup(ctx, target);
    else if (__builtin_expect(ctx->gpr[0]._u32[0] == 0x3FF34u, 0) && g_nfs_sg_on > 0) {
        nfs_sg_pick(ctx, (void *)fn);   /* NFS_DMA_GUARD (c), a job in a title image */
        if (nfs_job_on > 0 && (nfs_job_on & 16)) nfs_jq_probe(ctx, (void *)fn);
    }
    /* The JM's job call can also land in a title image found by spu_lifted_lookup (Undercover's sound
       job kernel, image spu_0001): probe it here too (NFS_JQ_PROBE). */
    else if (__builtin_expect(nfs_job_on > 0 && (nfs_job_on & 16), 0) && ctx->gpr[0]._u32[0] == 0x3FF34u) nfs_jq_probe(ctx, (void *)fn);
    if (fn) {
        ctx->pc = target;
        fn(ctx);
    } else {
        spu_interp_run(ctx, target);
    }
}

#if defined(NFS_FD_FAST)
/* Build 13: the job offset lives in a pthread TSD slot (SpuFragDelta.h). The key is made before
   main, so before any SPU thread runs. Check once that the slot is the one pthread_getspecific
   uses; stop loudly if not (a wrong slot would overwrite other thread data). */
unsigned long nfs_fd_slot;
__attribute__((constructor)) static void nfs_fd_init(void) {
    pthread_key_t k;
    if (pthread_key_create(&k, NULL)) {
        fprintf(stderr, "[nfs] no pthread key for the SPU job offset\n");
        abort();
    }
    nfs_fd_slot = k;
    pthread_setspecific(k, (void *)0x5a5a5a5a5aul);
    int ok = *(void *volatile *)(void *)nfs_fd_ptr() == (void *)0x5a5a5a5a5aul;
    pthread_setspecific(k, NULL);
    ok = ok && *nfs_fd_ptr() == 0;
    if (!ok) {
        fprintf(stderr, "[nfs] SPU job offset slot check failed (key %lu)\n", nfs_fd_slot);
        abort();
    }
    fprintf(stderr, "[nfs] Build 13: SPU job offset in TSD slot %lu (no thread-local call)\n", nfs_fd_slot);
}
#else
_Thread_local uint32_t g_spu_frag_delta;
#endif

/* Build 18: the SPU hot block (trampoline fn + irq_live_n) in two consecutive pthread TSD slots
   (port-runtime/spu_context.h, written by tools/prepare_runtime.py). The keys are made before main, so before
   any SPU thread runs, and nfs_hot_slot never changes after that. NFS_HOT_TSD=0 keeps the old __thread block.
   If no two keys next to each other come back, or the slots are not the ones pthread_getspecific uses, it also
   keeps the __thread block and says so. */
_Static_assert(sizeof(spu_hot_tls) == 2 * sizeof(void *) && offsetof(spu_hot_tls, irq_live_n) == sizeof(void *),
               "the hot block fills two TSD slots");
unsigned long nfs_hot_slot;
__attribute__((constructor)) static void nfs_hot_init(void) {
#if defined(__aarch64__)
    const char *e = getenv("NFS_HOT_TSD");
    if (e && strcmp(e, "0") == 0) {
        fprintf(stderr, "[nfs] Build 18: SPU hot block thread-local (NFS_HOT_TSD=0)\n");
        return;
    }
    pthread_key_t prev, cur;
    unsigned long k = 0;
    if (pthread_key_create(&prev, NULL) == 0) {
        for (int i = 0; i < 8 && pthread_key_create(&cur, NULL) == 0; i++) {
            if (cur == prev + 1) { k = prev; break; }
            prev = cur;
        }
    }
    if (!k) {
        fprintf(stderr, "[nfs] Build 18: no two TSD keys next to each other; SPU hot block stays thread-local\n");
        return;
    }
    void *const m0 = (void *)0x5a5a5a5a5aul, *const m1 = (void *)0xa5a5a5a5a5ul;
    nfs_hot_slot = k;
    pthread_setspecific((pthread_key_t)k, m0);
    pthread_setspecific((pthread_key_t)(k + 1), m1);
    void *volatile *p = (void *volatile *)(void *)nfs_hot_ptr();
    int ok = p[0] == m0 && p[1] == m1;
    pthread_setspecific((pthread_key_t)k, NULL);
    pthread_setspecific((pthread_key_t)(k + 1), NULL);
    ok = ok && p[0] == NULL && p[1] == NULL && nfs_hot_ptr()->tramp == NULL && nfs_hot_ptr()->irq_live_n == 0;
    if (!ok) {
        nfs_hot_slot = 0;
        fprintf(stderr, "[nfs] Build 18: SPU hot block slot check failed (keys %lu-%lu); it stays thread-local\n", k, k + 1);
        return;
    }
    fprintf(stderr, "[nfs] Build 18: SPU hot block in TSD slots %lu-%lu (no thread-local call; NFS_HOT_TSD=0 turns it off)\n",
            k, k + 1);
#endif
}
