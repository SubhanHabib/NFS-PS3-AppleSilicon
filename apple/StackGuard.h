/* SPU DMA guard for the PPU stack area (NFS_DMA_GUARD, on by default; StackGuard.c).
 *
 * Guest PPU thread stacks live in 0xD0000000-0xE0000000. vm_stack_allocate is a bump allocator: it puts one
 * no-access guard page (16 KB on Apple) under each stack and never frees or reuses a stack. The SPU DMA check
 * (mfc_ea_range_committed) looked only at the start of each 64 KB page, so a DMA that ran from a stack into a
 * guard in the middle of a 64 KB page passed, and the copy hit the guard (iPhone, Build 16, Undercover job1,
 * 26 Nov: SIGBUS). And a guard that starts a 64 KB page was made read-write by the demand commit.
 *
 * (a) One bit per 4 KB of the stack area, set for each guard page and for the stack of a thread that has
 *     ended. An SPU DMA or lock-line access that touches a set bit is refused whole (the "[spu-dma] SKIP" line).
 * (b) Inside the stack area there is no page query and no demand commit: the area is read-write from boot,
 *     so a stack made late needs nothing, and the old demand commit only ever removed guards.
 * (c) Every SPU DMA into the stack area is logged ("[nfs-sdma]"; the first NFS_DMA_GUARD_LOG, default 24, in
 *     full): the SPU job and its host call chain, the job manager's last pick on that SPU (queue entry,
 *     r3..r7, the descriptor words and the GET that brought them), the recent GETs, which local store words
 *     hold a stack address and where they came from, the PPU thread that owns the stack, and the last PPU
 *     thread that wrote the job queue line with stwcx.
 * NFS_DMA_GUARD=0: the old check, no bits and no log (for comparison).
 * NFS_DMA_GUARD_TEST=<s>: run the synthetic test <s> seconds after start (Mac test).
 *
 * NFS_LLAR_ACQ (default on; 0 = off): an acquire fence right after an SPU GETLLAR reads the lock line, on the
 * re-poll fast path and on the full path (spu_channels.c, via prepare_runtime.py). The PPU publishes a job with
 * descriptor stores, lwsync (a fence), then the queue-line stwcx. The SPU read the line and then the descriptor with
 * plain copies, so on ARM the descriptor loads could be served before the line loads: a new queue entry with an old
 * descriptor (a stale EA). The fence orders them, as the one atomic 128-byte read does on the Cell. */
#pragma once
#include <stdint.h>

#define NFS_SG_LO 0xD0000000u
#define NFS_SG_HI 0xE0000000u
#define NFS_SG_TEST_IMAGE (-7)   /* image id of the synthetic test's SPU context */
#define NFS_SG_QUIET_IMAGE (-8)  /* same, without a log line per DMA */

#ifdef __cplusplus
extern "C" {
#endif

extern int g_nfs_sg_on;     /* 1 = on (default), 0 = NFS_DMA_GUARD=0 */
extern int g_nfs_sg_test;   /* NFS_DMA_GUARD_TEST seconds, 0 = no test */
extern int g_nfs_llar_acq;  /* 1 = acquire fence after each SPU GETLLAR (default), 0 = NFS_LLAR_ACQ=0 */
extern uint8_t g_nfs_sg_bad[(NFS_SG_HI - NFS_SG_LO) >> 15];   /* one bit per 4 KB page: 1 = refuse */

/* [e, last] inside the stack area: 1 if no 4 KB page of it is refused. */
static inline int nfs_sg_range_ok(uint32_t e, uint32_t last)
{
    for (uint32_t p = (e - NFS_SG_LO) >> 12, q = (last - NFS_SG_LO) >> 12; p <= q; p++)
        if ((__atomic_load_n(&g_nfs_sg_bad[p >> 3], __ATOMIC_ACQUIRE) >> (p & 7)) & 1u) return 0;
    return 1;
}

/* sys_ppu_thread.c: a stack was made ([lo, lo + size), allocator extent lo + span, guard bytes under lo),
 * and a thread has ended (its stack is refused from then on). gpr / lr: the thread's live registers. */
void nfs_sg_create(uint32_t lo, uint32_t size, uint32_t span, uint32_t guard, uint32_t tid, const char *name,
                   const uint64_t *gpr, const uint64_t *lr);
void nfs_sg_end(uint32_t lo);

/* The last GETs of one SPU thread (kept by nfs_spu_dma.h). desc: the last GET into LS 0x3EE80-0x3EF7F,
   where Undercover's job manager keeps the job descriptor. */
typedef struct { uint32_t lsa, ea, size, n; } nfs_sg_get_rec;
typedef struct { nfs_sg_get_rec r[32]; uint32_t n; nfs_sg_get_rec desc; } nfs_sg_ring;
extern __thread nfs_sg_ring g_nfs_sg_ring;   /* this SPU thread's (StackGuard.c) */
static inline void nfs_sg_note_get(uint32_t lsa, uint32_t ea, uint32_t size)
{
    nfs_sg_ring *g = &g_nfs_sg_ring;
    nfs_sg_get_rec *q = &g->r[g->n & 31u];
    q->lsa = lsa; q->ea = ea; q->size = size; q->n = ++g->n;
    if (lsa - 0x3EE80u < 0x100u) g->desc = *q;
}

struct spu_context;
/* nfs_spu_dma.h: an SPU DMA touches the stack area (called before the check). */
void nfs_sg_dma(struct spu_context *spu, uint32_t lsa, uint32_t ea, uint32_t size, uint32_t cmd, int is_get);
/* NativeSpu.c: Undercover's job manager calls a job (link 0x3FF34). */
void nfs_sg_pick(struct spu_context *ctx, void *fn);
/* ppu_loader.cpp (via dep_note): a PPU stwcx. succeeded. */
void nfs_sg_cas_note(uint32_t ea, uint32_t lr, uint32_t tid);

/* Synthetic test helpers. */
int nfs_sg_stack_info(int i, uint32_t *lo, uint32_t *hi, uint32_t *tid, const char **name, double *made_s,
                      int *ended);
double nfs_sg_uptime(void);
uint32_t nfs_sg_test_stack(uint32_t size, const char *name);   /* sys_ppu_thread.c */
uint32_t nfs_sg_test_next(void);                               /* sys_ppu_thread.c */
uint32_t nfs_sg_page(void);                                    /* sys_ppu_thread.c */

#ifdef __cplusplus
}
#endif
