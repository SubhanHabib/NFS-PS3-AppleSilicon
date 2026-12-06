/* cellFiber PPU contexts, which only Shift uses. A fiber is a guest call
 * stack that a PPU thread runs with cellFiberPpuContextRun and that hands
 * control on with Switch or back with ReturnToThread. The lifted code cannot
 * swap stacks in the middle of a host call, so each fiber gets its own host
 * thread and exactly one of them runs at a time: a fiber that hands control
 * on blocks inside the call until something resumes it.
 *
 * A fiber shares the identity of the thread that runs it (thread id, TOC and
 * TLS pointer), as on the console, so lwmutex owners see one thread.
 *
 * Shift's fiber entry ends with ReturnToThread(0) before it returns, so an
 * entry that returns is treated the same way and the fiber finishes.
 *
 * Host threads are kept (NFS_FIBER_KEEP=1, set for Shift in GameHost.mm). Shift
 * initializes and runs short fibers all through a race, and each run made a new
 * 64 MB host thread: about 300 a second, most of the "new host threads" its SPU
 * jobs counted (job queue pushes run their jobs on the fiber). A host thread
 * whose fiber finished now waits up to 2 s to run the next fiber that starts.
 *
 * What is not covered: the fiber scheduler (cellFiberPpuSchedulerAttribute and
 * friends; Shift only imports the context calls), context attributes and the
 * stack checks. */
#include <pthread.h>
#include <setjmp.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

#include "ppu_context.h"

extern void ps3_hle_register(uint32_t nid, const char *name, void *handler);
extern void ps3_hle_register_ctx(uint32_t nid, const char *name, void (*fn)(ppu_context *));
extern uint8_t *vm_base;
extern void (*g_ppu_thread_entry_trampoline)(ppu_context *ctx);
extern void ppu_resv_register(ppu_context *ctx);

#define ERR(code) ((uint64_t)(int64_t)(int32_t)(code))
#define FIBER_ERROR_AGAIN 0x80760001u
#define FIBER_ERROR_INVAL 0x80760002u
#define FIBER_ERROR_PERM 0x80760009u
#define FIBER_ERROR_BUSY 0x8076000Au
#define FIBER_ERROR_STAT 0x8076000Fu
#define FIBER_ERROR_ALIGN 0x80760010u
#define FIBER_ERROR_NULL_POINTER 0x80760011u

/* Each slot's context is registered for the reservation set once and never
 * freed, so slots are reused rather than allocated. The runtime has room for
 * 128 contexts and 64 threads. */
#define FIBER_MAX 32
#define FIBER_HOST_STACK (64u * 1024u * 1024u)

enum state { FREE, READY, RUNNING, SUSPENDED, FINISHED };

/* The thread waiting in Run. It lives on that thread's stack until Run returns. */
typedef struct owner {
    pthread_cond_t done_cv;
    int done;
    uint32_t cause, from;
    uint64_t thread_id;
} owner;

typedef struct fiber {
    ppu_context ctx;
    uint32_t ea;
    enum state state;
    int registered, go, kill;
    uint32_t from; /* the fiber that switched to this one, 0 for a thread */
    owner *owner;
    pthread_cond_t wake;
    jmp_buf unwind;
} fiber;

static pthread_mutex_t lock = PTHREAD_MUTEX_INITIALIZER;
static fiber fibers[FIBER_MAX];
static __thread fiber *self;

/* A host thread with no fiber, waiting for one (NFS_FIBER_KEEP). */
typedef struct host {
    pthread_cond_t cv;
    fiber *job;
    struct host *next;
} host;
static host *idle_hosts; /* lock */

static int keep_on(void)
{
    static int on = -1;
    if (on < 0) {
        const char *e = getenv("NFS_FIBER_KEEP");
        on = e && atoi(e) ? 1 : 0;
        if (on) fprintf(stderr, "[Fiber] NFS_FIBER_KEEP: host threads wait for the next fiber\n");
    }
    return on;
}

static void write32(uint32_t ea, uint32_t value)
{
    uint8_t *p = vm_base + ea;
    p[0] = (uint8_t)(value >> 24); p[1] = (uint8_t)(value >> 16);
    p[2] = (uint8_t)(value >> 8); p[3] = (uint8_t)value;
}

static fiber *find(uint32_t ea)
{
    for (int i = 0; i < FIBER_MAX; ++i)
        if (fibers[i].state != FREE && fibers[i].ea == ea) return &fibers[i];
    return NULL;
}

static void finish(fiber *f)
{
    pthread_mutex_lock(&lock);
    if (!f->kill && f->owner) {
        f->owner->cause = 0;
        f->owner->from = f->ea;
        f->owner->done = 1;
        pthread_cond_signal(&f->owner->done_cv);
    }
    f->owner = NULL;
    f->state = FINISHED;
    pthread_cond_broadcast(&f->wake);
    pthread_mutex_unlock(&lock);
}

static void run_fiber(fiber *f)
{
    self = f;
    char name[32];
    snprintf(name, sizeof name, "ppu fiber %08X", f->ea);
#if defined(__APPLE__)
    pthread_setname_np(name);
#endif
    if (!setjmp(f->unwind)) g_ppu_thread_entry_trampoline(&f->ctx);
    finish(f);
    self = NULL;
}

static void *fiber_main(void *arg)
{
    fiber *f = arg;
    host h = {.job = NULL, .next = NULL};
    pthread_cond_init(&h.cv, NULL);
    for (;;) {
        run_fiber(f);
        if (!keep_on()) break;
        pthread_mutex_lock(&lock);
        h.job = NULL;
        h.next = idle_hosts;
        idle_hosts = &h;
        struct timespec ts;
        clock_gettime(CLOCK_REALTIME, &ts);
        ts.tv_sec += 2;
        while (!h.job)
            if (pthread_cond_timedwait(&h.cv, &lock, &ts)) break;
        if (!h.job) { /* 2 s with no fiber to run: leave the list and exit */
            for (host **p = &idle_hosts; *p; p = &(*p)->next)
                if (*p == &h) { *p = h.next; break; }
            pthread_mutex_unlock(&lock);
            break;
        }
        f = h.job; /* resume() took h off the list */
        pthread_mutex_unlock(&lock);
    }
    pthread_cond_destroy(&h.cv);
    return NULL;
}

/* Gives the baton to f. Called with the lock held. */
static int resume(fiber *f, owner *o, uint32_t from)
{
    f->owner = o;
    f->from = from;
    f->ctx.thread_id = o->thread_id;
    if (f->state == READY && keep_on() && idle_hosts) {
        host *h = idle_hosts;
        idle_hosts = h->next;
        f->state = RUNNING;
        h->job = f;
        pthread_cond_signal(&h->cv);
        return 1;
    }
    if (f->state == READY) {
        pthread_attr_t attr;
        pthread_t thread;
        pthread_attr_init(&attr);
        pthread_attr_setstacksize(&attr, FIBER_HOST_STACK);
        pthread_attr_setdetachstate(&attr, PTHREAD_CREATE_DETACHED);
        f->state = RUNNING;
        int rc = pthread_create(&thread, &attr, fiber_main, f);
        pthread_attr_destroy(&attr);
        if (rc) {
            fprintf(stderr, "[Fiber] no host thread for fiber 0x%08X (%d)\n", f->ea, rc);
            f->state = READY;
            f->owner = NULL;
            return 0;
        }
        return 1;
    }
    f->state = RUNNING;
    f->go = 1;
    pthread_cond_signal(&f->wake);
    return 1;
}

/* Blocks the calling fiber until it is resumed. Called with the lock held;
 * returns with it held. A fiber finalized while it waits unwinds to its
 * thread's start instead of returning. */
static void suspend(fiber *f)
{
    f->state = SUSPENDED;
    while (!f->go && !f->kill) pthread_cond_wait(&f->wake, &lock);
    if (f->kill) {
        pthread_mutex_unlock(&lock);
        longjmp(f->unwind, 1);
    }
    f->go = 0;
}

/* r3 context, r4 entry, r5 argument, r6 stack, r7 stack size, r8 attribute */
static void context_initialize(ppu_context *ctx)
{
    static int reported;
    uint32_t ea = (uint32_t)ctx->gpr[3], entry = (uint32_t)ctx->gpr[4];
    uint32_t stack = (uint32_t)ctx->gpr[6], size = (uint32_t)ctx->gpr[7];
    if (!ea || !entry || !stack) { ctx->gpr[3] = ERR(FIBER_ERROR_NULL_POINTER); return; }
    if ((ea | stack) & 15) { ctx->gpr[3] = ERR(FIBER_ERROR_ALIGN); return; }
    pthread_mutex_lock(&lock);
    fiber *f = find(ea);
    if (f && f->state != READY && f->state != FINISHED) {
        pthread_mutex_unlock(&lock);
        ctx->gpr[3] = ERR(FIBER_ERROR_STAT);
        return;
    }
    for (int i = 0; !f && i < FIBER_MAX; ++i)
        if (fibers[i].state == FREE) f = &fibers[i];
    if (!f) {
        pthread_mutex_unlock(&lock);
        fprintf(stderr, "[Fiber] all %d fibers in use\n", FIBER_MAX);
        ctx->gpr[3] = ERR(FIBER_ERROR_AGAIN);
        return;
    }
    ppu_context_init(&f->ctx);
    f->ctx.cia = entry;
    f->ctx.gpr[2] = ctx->gpr[2];
    f->ctx.gpr[3] = ctx->gpr[5];
    f->ctx.gpr[13] = ctx->gpr[13];
    f->ctx.thread_id = ctx->thread_id;
    ppu_set_stack(&f->ctx, stack, size);
    if (!f->registered) {
        pthread_cond_init(&f->wake, NULL);
        ppu_resv_register(&f->ctx);
        f->registered = 1;
    }
    f->ea = ea;
    f->state = READY;
    f->go = f->kill = 0;
    f->owner = NULL;
    pthread_mutex_unlock(&lock);
    if (reported++ < 8)
        fprintf(stderr, "[Fiber] fiber 0x%08X: entry 0x%08X, stack 0x%08X + 0x%X\n", ea, entry, stack, size);
    ctx->gpr[3] = 0;
}

/* r3 context. Waits for a fiber that is still suspended to be unwound. */
static void context_finalize(ppu_context *ctx)
{
    uint32_t ea = (uint32_t)ctx->gpr[3];
    if (!ea) { ctx->gpr[3] = ERR(FIBER_ERROR_NULL_POINTER); return; }
    pthread_mutex_lock(&lock);
    fiber *f = find(ea);
    uint64_t rc = 0;
    if (!f) rc = ERR(FIBER_ERROR_INVAL);
    else if (f->state == RUNNING) rc = ERR(FIBER_ERROR_BUSY);
    else {
        if (f->state == SUSPENDED) {
            f->kill = 1;
            pthread_cond_broadcast(&f->wake);
            while (f->state != FINISHED) pthread_cond_wait(&f->wake, &lock);
        }
        f->state = FREE;
    }
    pthread_mutex_unlock(&lock);
    ctx->gpr[3] = rc;
}

/* r3 context, r4 cause out (s32), r5 fiber-from out (EA), r6 option */
static void context_run(ppu_context *ctx)
{
    uint32_t ea = (uint32_t)ctx->gpr[3];
    uint32_t cause_out = (uint32_t)ctx->gpr[4], from_out = (uint32_t)ctx->gpr[5];
    if (!ea) { ctx->gpr[3] = ERR(FIBER_ERROR_NULL_POINTER); return; }
    if (self) { ctx->gpr[3] = ERR(FIBER_ERROR_PERM); return; }
    owner o = {.thread_id = ctx->thread_id};
    pthread_cond_init(&o.done_cv, NULL);
    pthread_mutex_lock(&lock);
    fiber *f = find(ea);
    uint64_t rc = 0;
    if (!f) rc = ERR(FIBER_ERROR_INVAL);
    else if (f->state == FINISHED) rc = ERR(FIBER_ERROR_STAT);
    else if (f->state == RUNNING) rc = ERR(FIBER_ERROR_BUSY);
    else if (!resume(f, &o, 0)) rc = ERR(FIBER_ERROR_AGAIN);
    else
        while (!o.done) pthread_cond_wait(&o.done_cv, &lock);
    pthread_mutex_unlock(&lock);
    pthread_cond_destroy(&o.done_cv);
    if (!rc) {
        if (cause_out) write32(cause_out, o.cause);
        if (from_out) write32(from_out, o.from);
    }
    ctx->gpr[3] = rc;
}

/* r3 target, r4 fiber-from out (EA), r5 option */
static void context_switch(ppu_context *ctx)
{
    uint32_t ea = (uint32_t)ctx->gpr[3], from_out = (uint32_t)ctx->gpr[4];
    fiber *me = self;
    if (!ea) { ctx->gpr[3] = ERR(FIBER_ERROR_NULL_POINTER); return; }
    if (!me) { ctx->gpr[3] = ERR(FIBER_ERROR_PERM); return; }
    pthread_mutex_lock(&lock);
    fiber *f = find(ea);
    uint64_t rc = 0;
    if (!f) rc = ERR(FIBER_ERROR_INVAL);
    else if (f->state == FINISHED) rc = ERR(FIBER_ERROR_STAT);
    else if (f == me || f->state == RUNNING) rc = ERR(FIBER_ERROR_BUSY);
    else {
        owner *o = me->owner;
        me->owner = NULL;
        if (resume(f, o, me->ea)) suspend(me);
        else { me->owner = o; rc = ERR(FIBER_ERROR_AGAIN); }
    }
    uint32_t from = me->from;
    pthread_mutex_unlock(&lock);
    if (!rc && from_out) write32(from_out, from);
    ctx->gpr[3] = rc;
}

/* r3 cause */
static void context_return_to_thread(ppu_context *ctx)
{
    fiber *me = self;
    if (!me) { ctx->gpr[3] = ERR(FIBER_ERROR_PERM); return; }
    pthread_mutex_lock(&lock);
    owner *o = me->owner;
    me->owner = NULL;
    if (o) {
        o->cause = (uint32_t)ctx->gpr[3];
        o->from = me->ea;
        o->done = 1;
        pthread_cond_signal(&o->done_cv);
    }
    suspend(me);
    pthread_mutex_unlock(&lock);
    ctx->gpr[3] = 0;
}

static void context_self(ppu_context *ctx)
{
    ctx->gpr[3] = self ? self->ea : 0;
}

/* Sets up the library on the console; nothing to do here. */
static uint64_t ppu_initialize(void) { return 0; }

static const struct { uint32_t nid; const char *name; void (*fn)(ppu_context *); } calls[] = {
    {0x72086315u, "cellFiberPpuContextInitialize", context_initialize},
    {0xB3A48079u, "cellFiberPpuContextFinalize", context_finalize},
    {0xABA1C563u, "cellFiberPpuContextRun", context_run},
    {0xD0066B17u, "cellFiberPpuContextSwitch", context_switch},
    {0x34A81091u, "cellFiberPpuContextSelf", context_self},
    {0x01036193u, "cellFiberPpuContextReturnToThread", context_return_to_thread},
};

__attribute__((constructor)) static void nfs_register_fiber(void)
{
    for (size_t i = 0; i < sizeof calls / sizeof calls[0]; ++i)
        ps3_hle_register_ctx(calls[i].nid, calls[i].name, calls[i].fn);
    ps3_hle_register(0x55870804u, "_cellFiberPpuInitialize", ppu_initialize);
}
