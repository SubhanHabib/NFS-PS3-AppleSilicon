/* SPU DMA guard for the PPU stack area: see StackGuard.h. */
#include "StackGuard.h"
#include "spu_context.h"
#include <dlfcn.h>
#include <execinfo.h>
#include <mach/mach.h>
#include <mach/mach_time.h>
#include <pthread.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

int g_nfs_sg_on = 1;
int g_nfs_sg_test;
int g_nfs_llar_acq = 1;
uint8_t g_nfs_sg_bad[(NFS_SG_HI - NFS_SG_LO) >> 15];
__thread nfs_sg_ring g_nfs_sg_ring;

static int s_full = 24;   /* NFS_DMA_GUARD_LOG: events logged in full */
static uint64_t s_t0;
static mach_timebase_info_data_t s_tb;

static double sg_secs(uint64_t dt) { return (double)dt * s_tb.numer / s_tb.denom / 1e9; }
double nfs_sg_uptime(void) { return sg_secs(mach_absolute_time() - s_t0); }

__attribute__((constructor)) static void sg_init(void)
{
    mach_timebase_info(&s_tb);
    s_t0 = mach_absolute_time();
    const char *e = getenv("NFS_DMA_GUARD");
    if (e && *e == '0') g_nfs_sg_on = 0;
    if ((e = getenv("NFS_DMA_GUARD_LOG"))) s_full = atoi(e);
    if ((e = getenv("NFS_DMA_GUARD_TEST")) && atoi(e) > 0) g_nfs_sg_test = atoi(e);
    fprintf(stderr, "[nfs-sg] SPU DMA stack guard %s (NFS_DMA_GUARD)", g_nfs_sg_on ? "on" : "OFF: the old check");
    if (g_nfs_sg_test) fprintf(stderr, ", synthetic test at %d s (NFS_DMA_GUARD_TEST)", g_nfs_sg_test);
    fputc('\n', stderr);
    if ((e = getenv("NFS_LLAR_ACQ")) && *e == '0') g_nfs_llar_acq = 0;
    fprintf(stderr, "[nfs-sg] SPU GETLLAR acquire fence %s (NFS_LLAR_ACQ)\n", g_nfs_llar_acq ? "on" : "OFF");
}

/* ---- (a) the page bits ---- */
static void sg_mark(uint32_t lo, uint32_t hi, int bad)
{
    if (lo < NFS_SG_LO) lo = NFS_SG_LO;
    if (hi > NFS_SG_HI) hi = NFS_SG_HI;
    for (uint32_t a = lo & ~0xFFFu; a < hi; a += 0x1000u) {
        const uint32_t p = (a - NFS_SG_LO) >> 12;
        const uint8_t m = (uint8_t)(1u << (p & 7));
        if (bad) __atomic_fetch_or(&g_nfs_sg_bad[p >> 3], m, __ATOMIC_RELEASE);
        else __atomic_fetch_and(&g_nfs_sg_bad[p >> 3], (uint8_t)~m, __ATOMIC_RELEASE);
    }
}

/* ---- the stack table (one entry per stack, kept after the thread ends) ---- */
#define SG_MAX 1024
typedef struct {
    uint32_t lo, hi, size, guard, tid, ended;
    uint64_t t_made, t_end;
    const uint64_t *gpr, *lr;   /* the owner's live registers while it runs */
    char name[28];
} sg_stack;
static sg_stack s_st[SG_MAX];
static int s_nst;
static pthread_mutex_t s_mu = PTHREAD_MUTEX_INITIALIZER;
static int s_nlog_made, s_nlog_end;

void nfs_sg_create(uint32_t lo, uint32_t size, uint32_t span, uint32_t guard, uint32_t tid, const char *name,
                   const uint64_t *gpr, const uint64_t *lr)
{
    if (g_nfs_sg_on <= 0 || lo < NFS_SG_LO || lo >= NFS_SG_HI) return;
    pthread_mutex_lock(&s_mu);
    int i = 0, again = 0, tid_again = 0;
    for (; i < s_nst; i++) if (s_st[i].lo == lo) { again = 1; break; }
    for (int k = 0; k < s_nst; k++) {
        if (k != i && gpr && s_st[k].gpr == gpr) s_st[k].gpr = s_st[k].lr = NULL;   /* that thread slot is this thread's now */
        if (tid && s_st[k].tid == tid && s_st[k].ended) tid_again = 1;
    }
    if (!again && s_nst == SG_MAX) {
        pthread_mutex_unlock(&s_mu);
        static int warned;
        if (!warned++) fprintf(stderr, "[nfs-sg] stack table full (%d): later stacks have no guard bits\n", SG_MAX);
        return;
    }
    sg_stack *s = &s_st[i];
    s->lo = lo; s->hi = lo + span; s->size = size; s->guard = guard; s->tid = tid; s->ended = 0;
    s->t_made = mach_absolute_time(); s->t_end = 0; s->gpr = gpr; s->lr = lr;
    snprintf(s->name, sizeof s->name, "%s", name ? name : "");
    sg_mark(lo, lo + span, 0);
    if (guard) sg_mark(lo - guard, lo, 1);
    if (!again) __atomic_store_n(&s_nst, i + 1, __ATOMIC_RELEASE);
    const int nl = s_nlog_made++;
    pthread_mutex_unlock(&s_mu);
    if (nl < 256)
        fprintf(stderr, "[nfs-sg] stack %s: tid %u \"%s\" 0x%08x-0x%08x (size 0x%x), guard 0x%08x-0x%08x, at %.1f s%s\n",
                again ? "made again at the same place" : "made", tid, s->name, lo, lo + span, size, lo - guard, lo,
                nfs_sg_uptime(), tid_again ? " (thread id used before)" : "");
}

void nfs_sg_end(uint32_t lo)
{
    if (g_nfs_sg_on <= 0) return;
    pthread_mutex_lock(&s_mu);
    sg_stack *s = NULL;
    for (int i = 0; i < s_nst; i++) if (s_st[i].lo == lo && !s_st[i].ended) { s = &s_st[i]; break; }
    if (s) {
        s->ended = 1; s->t_end = mach_absolute_time(); s->gpr = s->lr = NULL;
        sg_mark(s->lo, s->hi, 1);
    }
    const int nl = s ? s_nlog_end++ : 0;
    pthread_mutex_unlock(&s_mu);
    if (s && nl < 256)
        fprintf(stderr, "[nfs-sg] stack end: tid %u \"%s\" 0x%08x-0x%08x is refused from now (lived %.1f s)\n",
                s->tid, s->name, s->lo, s->hi, sg_secs(s->t_end - s->t_made));
}

int nfs_sg_stack_info(int i, uint32_t *lo, uint32_t *hi, uint32_t *tid, const char **name, double *made_s, int *ended)
{
    if (i < 0 || i >= __atomic_load_n(&s_nst, __ATOMIC_ACQUIRE)) return 0;
    const sg_stack *s = &s_st[i];
    *lo = s->lo; *hi = s->hi; *tid = s->tid; *name = s->name; *made_s = sg_secs(s->t_made - s_t0); *ended = (int)s->ended;
    return 1;
}

/* The stack (or its guard) that holds ea: the newest entry. */
static int sg_owner(uint32_t ea)
{
    const int n = __atomic_load_n(&s_nst, __ATOMIC_ACQUIRE);
    for (int i = n - 1; i >= 0; i--)
        if (ea >= s_st[i].lo - s_st[i].guard && ea < s_st[i].hi) return i;
    return -1;
}
static const char *sg_tid_name(uint32_t tid)
{
    const int n = __atomic_load_n(&s_nst, __ATOMIC_ACQUIRE);
    for (int i = n - 1; i >= 0; i--) if (s_st[i].tid == tid) return s_st[i].name;
    return tid == 1 ? "main" : "?";
}

/* ---- (c) job picks and PPU stwcx. writes to the job queue lines ---- */
typedef struct {
    uint64_t t, n;
    void *fn;
    uint32_t spu, a, q0, q1, idx, w0, w1, resv, valid, r[5];
    uint32_t desc[32];
    nfs_sg_get_rec dget;
} sg_pick;
static __thread sg_pick t_pick;
#define SG_QP 16
static uint32_t s_qpage[SG_QP];   /* 4 KB pages that hold job queue lines (the lock line at a pick) */
static int s_nq;
typedef struct { uint32_t line, lr, tid, pad; uint64_t t; } sg_cas;
static sg_cas s_cas[1024];

static inline uint32_t sg_be32(const uint8_t *p) { return (uint32_t)p[0] << 24 | (uint32_t)p[1] << 16 | (uint32_t)p[2] << 8 | p[3]; }

void nfs_sg_pick(spu_context *ctx, void *fn)
{
    sg_pick *p = &t_pick;
    const uint8_t *ls = ctx->ls;
    p->t = mach_absolute_time(); p->n++; p->fn = fn; p->spu = ctx->spu_id;
    p->a = ctx->gpr[104]._u32[0] & (SPU_LS_SIZE - 8);
    p->q0 = ctx->gpr[102]._u32[0] & (SPU_LS_SIZE - 8);
    p->q1 = ctx->gpr[103]._u32[0] & (SPU_LS_SIZE - 8);
    p->idx = ctx->gpr[120]._u32[0];
    p->valid = p->q1 > p->q0 && p->q1 - p->q0 <= 0x4000 && p->a >= p->q0 && p->a < p->q1;
    p->w0 = sg_be32(ls + p->a); p->w1 = sg_be32(ls + p->a + 4);
    for (int k = 0; k < 5; k++) p->r[k] = ctx->gpr[3 + k]._u32[0];
    for (int k = 0; k < 32; k++) p->desc[k] = sg_be32(ls + 0x3EE80 + 4 * k);
    p->dget = g_nfs_sg_ring.desc;
    p->resv = ctx->resv_ea;
    if (p->resv) {
        const uint32_t pg = p->resv >> 12;
        int n = __atomic_load_n(&s_nq, __ATOMIC_ACQUIRE);
        for (int i = 0; i < n; i++) if (s_qpage[i] == pg) return;
        pthread_mutex_lock(&s_mu);
        n = s_nq;
        int seen = 0;
        for (int i = 0; i < n; i++) seen |= s_qpage[i] == pg;
        if (!seen && n < SG_QP) { s_qpage[n] = pg; __atomic_store_n(&s_nq, n + 1, __ATOMIC_RELEASE); }
        pthread_mutex_unlock(&s_mu);
    }
}

void nfs_sg_cas_note(uint32_t ea, uint32_t lr, uint32_t tid)
{
    const int n = __atomic_load_n(&s_nq, __ATOMIC_ACQUIRE);
    const uint32_t pg = ea >> 12;
    for (int i = 0; i < n; i++)
        if (s_qpage[i] == pg) {
            sg_cas *c = &s_cas[(ea >> 7) & 1023];
            c->line = ea & ~127u; c->lr = lr; c->tid = tid; c->t = mach_absolute_time();
            return;
        }
}

/* ---- (c) the log ---- */
extern uint8_t *vm_base;
/* Read a guest word without faulting (the page may be a guard or gone). */
static int sg_peek32(uint32_t ea, uint32_t *out)
{
    ea &= ~3u;
    if (!vm_base) return 0;
    if (ea >= NFS_SG_LO && ea < NFS_SG_HI && !nfs_sg_range_ok(ea, ea + 3)) return 0;
    uint32_t v = 0;
    vm_size_t got = 0;
    if (vm_read_overwrite(mach_task_self(), (vm_address_t)(vm_base + ea), 4, (vm_address_t)&v, &got) != KERN_SUCCESS || got != 4)
        return 0;
    *out = __builtin_bswap32(v);
    return 1;
}

typedef struct { uint32_t is_get, pc, lr, owner, verdict; int image; uint64_t n; } sg_site;
#define SG_SITES 128
static sg_site s_site[SG_SITES];
static int s_nsite;
static uint64_t s_nev, s_cnt[3];
static int s_nfull_site, s_nref;
static pthread_mutex_t s_logmu = PTHREAD_MUTEX_INITIALIZER;
static char s_buf[16384];

#define SG_P(...) do { if (o < (int)sizeof s_buf - 1) o += snprintf(s_buf + o, sizeof s_buf - o, __VA_ARGS__); } while (0)

static int sg_site_note(uint32_t is_get, int image, uint32_t pc, uint32_t lr, uint32_t owner, uint32_t verdict)
{
    const int n = __atomic_load_n(&s_nsite, __ATOMIC_ACQUIRE);
    for (int i = 0; i < n; i++) {
        sg_site *s = &s_site[i];
        if (s->is_get == is_get && s->image == image && s->pc == pc && s->lr == lr && s->owner == owner && s->verdict == verdict) {
            __atomic_fetch_add(&s->n, 1, __ATOMIC_RELAXED);
            return 0;
        }
    }
    pthread_mutex_lock(&s_logmu);
    int i = 0, m = s_nsite;
    for (; i < m; i++) {
        sg_site *s = &s_site[i];
        if (s->is_get == is_get && s->image == image && s->pc == pc && s->lr == lr && s->owner == owner && s->verdict == verdict) break;
    }
    int fresh = 0;
    if (i == m && m < SG_SITES) {
        s_site[m] = (sg_site){is_get, pc, lr, owner, verdict, image, 1};
        __atomic_store_n(&s_nsite, m + 1, __ATOMIC_RELEASE);
        fresh = 1;
    } else if (i < m) s_site[i].n++;
    pthread_mutex_unlock(&s_logmu);
    return fresh;
}

static const char *sg_sym(void *a, char *tmp, size_t n)
{
    Dl_info d;
    if (a && dladdr(a, &d) && d.dli_sname) {
        snprintf(tmp, n, "%s+%lu", d.dli_sname, (unsigned long)((uintptr_t)a - (uintptr_t)d.dli_saddr));
        return tmp;
    }
    snprintf(tmp, n, "%p", a);
    return tmp;
}

static const char *const sg_vname[3] = {"ok", "REFUSED (guard page)", "REFUSED (thread ended)"};

void nfs_sg_dma(spu_context *spu, uint32_t lsa, uint32_t ea, uint32_t size, uint32_t cmd, int is_get)
{
    if (spu->image_id == NFS_SG_QUIET_IMAGE || size == 0) return;
    uint32_t lo = ea < NFS_SG_LO ? NFS_SG_LO : ea, last = ea + size - 1;
    if (last >= NFS_SG_HI || last < ea) last = NFS_SG_HI - 1;
    uint32_t bad_at = 0, verdict = 0;
    for (uint32_t a = lo & ~0xFFFu; a <= last && a >= (lo & ~0xFFFu); a += 0x1000u) {
        const uint32_t p = (a - NFS_SG_LO) >> 12;
        if ((__atomic_load_n(&g_nfs_sg_bad[p >> 3], __ATOMIC_ACQUIRE) >> (p & 7)) & 1u) { bad_at = a < lo ? lo : a; break; }
    }
    const int ow = sg_owner(bad_at ? bad_at : lo);
    if (bad_at) verdict = (ow >= 0 && s_st[ow].ended && bad_at >= s_st[ow].lo) ? 2 : 1;
    const uint64_t k = __atomic_fetch_add(&s_nev, 1, __ATOMIC_RELAXED) + 1;
    __atomic_fetch_add(&s_cnt[verdict], 1, __ATOMIC_RELAXED);
    const uint32_t pc = spu->pc & SPU_LS_MASK, lr = spu->gpr[0]._u32[0] & SPU_LS_MASK;
    const int fresh = sg_site_note((uint32_t)is_get, spu->image_id, pc, lr, (uint32_t)ow, verdict);
    int full = 0, brief = spu->image_id == NFS_SG_TEST_IMAGE;
    if (!brief) {
        if (verdict) { const int r = __atomic_fetch_add(&s_nref, 1, __ATOMIC_RELAXED); full = r < s_full; brief = !full && r < 200; }
        else if (fresh) { full = __atomic_fetch_add(&s_nfull_site, 1, __ATOMIC_RELAXED) < s_full; brief = !full; }
    }
    if (!full && !brief) {
        if (k % 1000 == 0)
            fprintf(stderr, "[nfs-sdma] %llu SPU DMAs into the stack area: ok %llu, refused at a guard %llu, refused (thread ended) %llu; %d sites\n",
                    (unsigned long long)k, (unsigned long long)s_cnt[0], (unsigned long long)s_cnt[1], (unsigned long long)s_cnt[2],
                    __atomic_load_n(&s_nsite, __ATOMIC_RELAXED));
        return;
    }
    char tmp[160];
    pthread_mutex_lock(&s_logmu);
    int o = 0;
    SG_P("[nfs-sdma] #%llu at %.2f s: %s cmd 0x%x spu %u img %d pc 0x%05x lr 0x%05x lsa 0x%05x ea 0x%08x size 0x%x -> %s",
         (unsigned long long)k, nfs_sg_uptime(), is_get ? "GET" : "PUT", cmd, spu->spu_id, spu->image_id, pc, lr, lsa, ea, size,
         sg_vname[verdict]);
    if (bad_at) SG_P(" at 0x%08x", bad_at);
    if (ow >= 0) {
        const sg_stack *s = &s_st[ow];
        SG_P(" | owner tid %u \"%s\" stack 0x%08x-0x%08x guard from 0x%08x, made %.1f s, %s", s->tid, s->name, s->lo, s->hi,
             s->lo - s->guard, sg_secs(s->t_made - s_t0), s->ended ? "ended" : "live");
        const uint64_t *g = s->gpr, *l = s->lr;
        if (g && !s->ended) {
            const uint32_t sp = (uint32_t)g[1];
            SG_P(", its sp 0x%08x lr 0x%08x, ea %s sp", sp, l ? (uint32_t)*l : 0u, ea < sp ? "below" : "at/above");
        }
    } else SG_P(" | no known stack there");
    if (!brief) {
        void *bt[10];
        const int nb = backtrace(bt, 10);
        SG_P(" | host:");
        for (int i = 1; i < nb && i < 9; i++) SG_P(" %s", sg_sym(bt[i], tmp, sizeof tmp));
        const sg_pick *p = &t_pick;
        if (p->n) {
            SG_P(" | last job pick on this SPU thread %.3f ms ago (#%llu): fn %s, entry LS 0x%05x %08x %08x idx %u%s, r3..r7 %08x %08x %08x %08x %08x",
                 sg_secs(mach_absolute_time() - p->t) * 1e3, (unsigned long long)p->n, sg_sym(p->fn, tmp, sizeof tmp), p->a,
                 p->w0, p->w1, p->idx, p->valid ? "" : " (queue registers not valid)", p->r[0], p->r[1], p->r[2], p->r[3], p->r[4]);
            SG_P(", lock line 0x%08x", p->resv);
            if (p->resv) {
                const sg_cas *c = &s_cas[(p->resv >> 7) & 1023];
                if (c->line == (p->resv & ~127u) && c->t)
                    SG_P(" last PPU stwcx. by tid %u \"%s\" lr 0x%08x %.3f ms %s the pick", c->tid, sg_tid_name(c->tid), c->lr,
                         (c->t > p->t ? sg_secs(c->t - p->t) : sg_secs(p->t - c->t)) * 1e3, c->t > p->t ? "after" : "before");
                else SG_P(" (no PPU stwcx. seen on it)");
            }
            SG_P(", descriptor (LS 0x3EE80, from GET #%u ea 0x%08x size 0x%x):", p->dget.n, p->dget.ea, p->dget.size);
            for (int i = 0; i < 32; i++) SG_P(" %08x", p->desc[i]);
        } else SG_P(" | no job pick on this SPU thread yet");
        const nfs_sg_ring *g = &g_nfs_sg_ring;
        SG_P(" | recent GETs (newest first, #n lsa<-ea size):");
        for (uint32_t i = 0; i < 16 && i < g->n; i++) {
            const nfs_sg_get_rec *q = &g->r[(g->n - 1 - i) & 31u];
            SG_P(" #%u %05x<-%08x %x", q->n, q->lsa, q->ea, q->size);
        }
        /* Local store words that hold an address near this one, and where they came from. */
        const uint8_t *ls = spu->ls;
        unsigned nd = 0, shown = 0;
        SG_P(" | LS words near the EA:");
        for (uint32_t off = 0; off < SPU_LS_SIZE; off += 4) {
            const uint32_t w = sg_be32(ls + off);
            if ((w >> 28) != 0xDu) continue;
            nd++;
            if (w + 0x10000u < ea || w >= ea + size + 0x10000u || shown >= 12) continue;
            shown++;
            SG_P(" [%05x]=%08x", off, w);
            const nfs_sg_get_rec *src = NULL;
            for (uint32_t i = 0; i < 32 && i < g->n; i++) {
                const nfs_sg_get_rec *q = &g->r[(g->n - 1 - i) & 31u];
                if (off >= q->lsa && off - q->lsa < q->size) { src = q; break; }
            }
            if (src) {
                const uint32_t from = src->ea + (off - src->lsa);
                uint32_t now;
                if (sg_peek32(from, &now)) SG_P(" from GET #%u ea 0x%08x, there now %08x%s", src->n, from, now, now == w ? "" : " CHANGED");
                else SG_P(" from GET #%u ea 0x%08x (unreadable now)", src->n, from);
            } else SG_P(" (not from the last 32 GETs)");
        }
        SG_P("; %u LS words in 0xDxxxxxxx in all", nd);
    }
    SG_P("\n");
    fputs(s_buf, stderr);
    pthread_mutex_unlock(&s_logmu);
}
