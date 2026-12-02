/* SPURS queues (CellSpursQueue), the PPU side.
 *
 * Shift's SPU tasks hand results back to the PPU through these queues
 * (direction 1, SPU to PPU). The runtime set them up with the CellSyncLFQueue
 * layout and never implemented the PPU pop, so the pop faked success with an
 * empty element. The race code then read a junk count from it, asked for about
 * 4 GB and quit on the allocation failure.
 *
 * The layout below is the one the SPU push in Shift's task image reads:
 *   +0x00 be32 pop index   (top bit: a pop is waiting)
 *   +0x04 be32 push index  (top bit: a push is being written)
 *   +0x08 be32 element size
 *   +0x0C be32 depth
 *   +0x10 be64 buffer
 *   +0x18 be32 event port the SPU uses to wake a waiting PPU, -1 = none
 *   +0x1C be32 direction (0 SPU to SPU, 1 SPU to PPU, 2 PPU to SPU)
 * Indexes run modulo 2 * depth, and the slot is the index modulo depth. The
 * SPU marks a push in progress by storing the push index inverted, writes the
 * element, then stores the next index. So the committed push index is the
 * stored value, inverted when the top bit is set.
 *
 * A blocking pop here polls instead of setting the waiting bit, so the SPU
 * never needs to send the wake-up event. */
#include <sched.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

extern void ps3_hle_register(uint32_t nid, const char *name, void *handler);
extern uint8_t *vm_base;
extern void spu_lockline_lock_ea(uint32_t ea);
extern void spu_lockline_unlock_ea(uint32_t ea);

#define ERR(code) ((uint64_t)(int64_t)(int32_t)(code))
/* Console values. The runtime's own CELL_SPURS_TASK_ERROR_* use another base. */
#define TASK_ERROR_AGAIN 0x80410901u
#define TASK_ERROR_INVAL 0x80410902u
#define TASK_ERROR_ALIGN 0x80410910u
#define TASK_ERROR_NULL_POINTER 0x80410911u

enum {
    Q_POP = 0x00,
    Q_PUSH = 0x04,
    Q_SIZE = 0x08,
    Q_DEPTH = 0x0C,
    Q_BUFFER = 0x10,
    Q_PORT = 0x18,
    Q_DIRECTION = 0x1C,
    Q_LINE = 0x80,
};

static uint32_t rd32(uint32_t ea)
{
    const uint8_t *p = vm_base + ea;
    return (uint32_t)p[0] << 24 | (uint32_t)p[1] << 16 | (uint32_t)p[2] << 8 | p[3];
}

static void wr32(uint32_t ea, uint32_t v)
{
    uint8_t *p = vm_base + ea;
    p[0] = (uint8_t)(v >> 24); p[1] = (uint8_t)(v >> 16); p[2] = (uint8_t)(v >> 8); p[3] = (uint8_t)v;
}

static uint32_t committed(uint32_t index) { return (index & 0x80000000u) ? ~index : index; }

static int log_left(int *left)
{
    if (*left <= 0) return 0;
    --*left;
    return 1;
}

/* _cellSpursQueueInitialize(spurs, taskset, queue, buffer, size, depth, direction) */
static uint64_t queue_initialize(uint64_t spurs, uint64_t taskset, uint64_t queue, uint64_t buffer,
                                 uint64_t size, uint64_t depth, uint64_t direction)
{
    static int logs = 8;
    (void)spurs;
    uint32_t q = (uint32_t)queue, buf = (uint32_t)buffer;
    if (!q || !buf) return ERR(TASK_ERROR_NULL_POINTER);
    if ((q & 0x7F) || (buf & 0xF)) return ERR(TASK_ERROR_ALIGN);
    if (!(uint32_t)size || !(uint32_t)depth || (uint32_t)direction > 2) return ERR(TASK_ERROR_INVAL);

    memset(vm_base + q, 0, Q_LINE);
    wr32(q + Q_SIZE, (uint32_t)size);
    wr32(q + Q_DEPTH, (uint32_t)depth);
    wr32(q + Q_BUFFER + 4, buf);
    wr32(q + Q_PORT, 0xFFFFFFFFu);
    wr32(q + Q_DIRECTION, (uint32_t)direction);
    memset(vm_base + buf, 0, (size_t)(uint32_t)size * (uint32_t)depth);
    if (log_left(&logs))
        printf("[SpursQueue] init q=0x%08X buf=0x%08X size=%u depth=%u dir=%u taskset=0x%08X\n",
               q, buf, (uint32_t)size, (uint32_t)depth, (uint32_t)direction, (uint32_t)taskset);
    return 0;
}

/* cellSpursQueuePopBody(queue, buffer, isPeek, isBlocking) */
static uint64_t queue_pop(uint64_t queue, uint64_t buffer, uint64_t is_peek, uint64_t is_blocking)
{
    static int logs = 12, wait_logs = 6;
    uint32_t q = (uint32_t)queue, dst = (uint32_t)buffer;
    if (!q || !dst) return ERR(TASK_ERROR_NULL_POINTER);
    if (q & 0x7F) return ERR(TASK_ERROR_ALIGN);
    uint32_t size = rd32(q + Q_SIZE), depth = rd32(q + Q_DEPTH), buf = rd32(q + Q_BUFFER + 4);
    if (!size || !depth || !buf) return ERR(TASK_ERROR_INVAL);

    struct timespec start;
    clock_gettime(CLOCK_MONOTONIC, &start);
    long next_log = 2;
    for (unsigned polls = 0;; ++polls) {
        spu_lockline_lock_ea(q);
        uint32_t pop = committed(rd32(q + Q_POP)), push = committed(rd32(q + Q_PUSH));
        uint32_t ring = 2 * depth;
        uint32_t count = (push + ring - pop % ring) % ring;
        if (count) {
            uint32_t slot = pop % depth;
            memcpy(vm_base + dst, vm_base + buf + slot * size, size);
            if (!(uint32_t)is_peek) wr32(q + Q_POP, (pop + 1) % ring);
            spu_lockline_unlock_ea(q);
            if (log_left(&logs)) {
                printf("[SpursQueue] pop q=0x%08X slot=%u count=%u peek=%u:", q, slot, count, (uint32_t)is_peek);
                for (uint32_t i = 0; i < size && i < 16; i += 4) printf(" %08X", rd32(dst + i));
                printf("\n");
            }
            return 0;
        }
        spu_lockline_unlock_ea(q);
        if (!(uint32_t)is_blocking) return ERR(TASK_ERROR_AGAIN);

        if (polls < 64) {
            sched_yield();
            continue;
        }
        struct timespec nap = {0, 100000}, now;
        nanosleep(&nap, NULL);
        clock_gettime(CLOCK_MONOTONIC, &now);
        if (now.tv_sec - start.tv_sec >= next_log) {
            if (log_left(&wait_logs))
                printf("[SpursQueue] pop waiting %lds q=0x%08X pop=%08X push=%08X\n",
                       next_log, q, rd32(q + Q_POP), rd32(q + Q_PUSH));
            next_log *= 4;
        }
    }
}

static uint64_t queue_size(uint64_t queue, uint64_t out)
{
    uint32_t q = (uint32_t)queue, o = (uint32_t)out;
    if (!q || !o) return ERR(TASK_ERROR_NULL_POINTER);
    if (q & 0x7F) return ERR(TASK_ERROR_ALIGN);
    uint32_t depth = rd32(q + Q_DEPTH);
    if (!depth) return ERR(TASK_ERROR_INVAL);
    uint32_t ring = 2 * depth, pop = committed(rd32(q + Q_POP)), push = committed(rd32(q + Q_PUSH));
    wr32(o, (push + ring - pop % ring) % ring);
    return 0;
}

static uint64_t queue_ok(void) { return 0; }

static const struct {
    uint32_t nid;
    const char *name;
    void *fn;
} spurs_queue[] = {
    {0x082BFB09u, "_cellSpursQueueInitialize", (void *)queue_initialize},
    {0x91066667u, "cellSpursQueuePopBody", (void *)queue_pop},
    {0x54876603u, "cellSpursQueueSize", (void *)queue_size},
    {0x039D70B7u, "cellSpursQueueDetachLv2EventQueue", (void *)queue_ok},
};

/* Registered before the runtime's own table, so these win (first match). */
__attribute__((constructor)) static void nfs_register_spurs_queue(void)
{
    for (size_t i = 0; i < sizeof spurs_queue / sizeof spurs_queue[0]; ++i)
        ps3_hle_register(spurs_queue[i].nid, spurs_queue[i].name, spurs_queue[i].fn);
}
