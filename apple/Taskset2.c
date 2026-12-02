/* SPURS Taskset2, which only Rivals uses (Most Wanted 2012 imports just
 * cellSpursTaskExitCodeInitialize), and tasksets made from an attribute. The
 * runtime has the original taskset calls, so these map onto them.
 *
 * The runtime's attribute calls dropped the taskset argument, so a taskset
 * made with cellSpursCreateTasksetWithAttribute gave its tasks 0 in r4. Shift
 * packs the event port of its SPU memory manager there (port 16). Its task
 * threw every request for memory to port 0, nothing received them, and the
 * race never started. These calls keep the console attribute layout instead.
 * A CellSpursTaskset2 is the original
 * CellSpursTaskset layout (0x1900 bytes) followed by per-task exit codes,
 * 0x2900 bytes in all, so the original builder fills its first part.
 *
 * What is not covered: task exit codes (the runtime does not record them, so
 * a join reports 0), task names and the exception handler. */
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

extern void ps3_hle_register(uint32_t nid, const char *name, void *handler);
extern uint8_t *vm_base;
extern int32_t cellSpursCreateTaskset(void *spurs, void *taskset, uint64_t args,
                                      const uint8_t *priority, uint32_t maxContention);
extern int32_t cellSpursShutdownTaskset(void *taskset);
extern int32_t cellSpursJoinTaskset(void *taskset);
extern int32_t cellSpursCreateTask(void *taskset, void *taskId, void *elf, void *context,
                                   uint32_t sizeContext, uint32_t lsPattern, uint32_t argument);

#define ERR(code) ((uint64_t)(int64_t)(int32_t)(code))
/* Console values. The runtime's own CELL_SPURS_TASK_ERROR_* use another base. */
#define TASK_ERROR_INVAL 0x80410902u
#define TASK_ERROR_SRCH 0x80410905u
#define TASK_ERROR_BUSY 0x8041090Au
#define TASK_ERROR_ALIGN 0x80410910u
#define TASK_ERROR_NULL_POINTER 0x80410911u

enum {
    TASKSET_FULL_SIZE = 0x1900,
    TASKSET2_SIZE = 0x2900,
    ATTR_SIZE = 0x200,     /* CellSpursTasksetAttribute */
    ATTR_SDK_VERSION = 0x04,
    ATTR_TASKSET_SIZE = 0x20,
    ATTR_CLEAR_LS = 0x24,
    ATTR2_SIZE = 0x80,     /* CellSpursTasksetAttribute2 */
    ATTR2_ARGS = 0x08,     /* be u64 */
    ATTR2_PRIORITY = 0x10, /* u8[8] */
    ATTR2_MAX_CONTENTION = 0x18,
    ATTR2_CLEAR_LS = 0x1C,
    TASKSET_ENABLED = 0x30, /* 128-bit set, task 0 is the top bit */
    TASKSET_CLEAR_LS = 0x70,
    TASKSET_SIZE_FIELD = 0x1890,
};

static uint32_t read32(uint32_t ea)
{
    const uint8_t *p = vm_base + ea;
    return (uint32_t)p[0] << 24 | (uint32_t)p[1] << 16 | (uint32_t)p[2] << 8 | p[3];
}

static uint64_t read64(uint32_t ea) { return (uint64_t)read32(ea) << 32 | read32(ea + 4); }

static void write32(uint32_t ea, uint32_t value)
{
    uint8_t *p = vm_base + ea;
    p[0] = (uint8_t)(value >> 24); p[1] = (uint8_t)(value >> 16);
    p[2] = (uint8_t)(value >> 8); p[3] = (uint8_t)value;
}

static int task_enabled(uint32_t taskset, uint32_t id)
{
    return (vm_base[taskset + TASKSET_ENABLED + id / 8] & (0x80u >> (id % 8))) != 0;
}

static uint64_t attribute2_initialize(uint64_t attr, uint64_t revision)
{
    uint32_t ea = (uint32_t)attr;
    if (!ea) return ERR(TASK_ERROR_NULL_POINTER);
    if (ea & 7) return ERR(TASK_ERROR_ALIGN);
    memset(vm_base + ea, 0, ATTR2_SIZE);
    write32(ea, (uint32_t)revision);
    memset(vm_base + ea + ATTR2_PRIORITY, 1, 8);
    write32(ea + ATTR2_MAX_CONTENTION, 8);
    return 0;
}

static uint64_t create_taskset2(uint64_t spurs, uint64_t taskset, uint64_t attr)
{
    uint32_t ts = (uint32_t)taskset, at = (uint32_t)attr;
    if (!spurs || !ts) return ERR(TASK_ERROR_NULL_POINTER);
    if (ts & 0x7F) return ERR(TASK_ERROR_ALIGN);
    uint64_t args = at ? read64(at + ATTR2_ARGS) : 0;
    uint8_t clear_ls = at ? (uint8_t)(read32(at + ATTR2_CLEAR_LS) != 0) : 0;
    memset(vm_base + ts, 0, TASKSET2_SIZE);
    int32_t rc = cellSpursCreateTaskset((void *)(uintptr_t)spurs, (void *)(uintptr_t)ts, args, NULL, 0);
    if (rc) return ERR(rc);
    write32(ts + TASKSET_SIZE_FIELD, TASKSET2_SIZE);
    vm_base[ts + TASKSET_CLEAR_LS] = clear_ls;
    return 0;
}

/* _cellSpursTasksetAttributeInitialize(attr, revision, sdkVersion, args, priority, maxContention) */
static uint64_t attribute_initialize(uint64_t attr, uint64_t revision, uint64_t sdk_version, uint64_t args,
                                     uint64_t priority, uint64_t max_contention)
{
    static int logs = 4;
    uint32_t ea = (uint32_t)attr, prio = (uint32_t)priority;
    if (!ea || !prio) return ERR(TASK_ERROR_NULL_POINTER);
    if (ea & 7) return ERR(TASK_ERROR_ALIGN);
    for (int i = 0; i < 8; ++i)
        if (vm_base[prio + i] > 15) return ERR(TASK_ERROR_INVAL);
    memset(vm_base + ea, 0, ATTR_SIZE);
    write32(ea, (uint32_t)revision);
    write32(ea + ATTR_SDK_VERSION, (uint32_t)sdk_version);
    write32(ea + ATTR2_ARGS, (uint32_t)(args >> 32));
    write32(ea + ATTR2_ARGS + 4, (uint32_t)args);
    memcpy(vm_base + ea + ATTR2_PRIORITY, vm_base + prio, 8);
    write32(ea + ATTR2_MAX_CONTENTION, (uint32_t)max_contention);
    write32(ea + ATTR_TASKSET_SIZE, TASKSET_FULL_SIZE);
    if (logs > 0 && logs--)
        printf("[Taskset] attribute 0x%08X args=0x%016llX\n", ea, (unsigned long long)args);
    return 0;
}

static uint64_t create_taskset_with_attribute(uint64_t spurs, uint64_t taskset, uint64_t attr)
{
    uint32_t ts = (uint32_t)taskset, at = (uint32_t)attr;
    if (!spurs || !ts || !at) return ERR(TASK_ERROR_NULL_POINTER);
    if ((ts & 0x7F) || (at & 7)) return ERR(TASK_ERROR_ALIGN);
    uint32_t size = read32(at + ATTR_TASKSET_SIZE);
    int32_t rc = cellSpursCreateTaskset((void *)(uintptr_t)spurs, (void *)(uintptr_t)ts, read64(at + ATTR2_ARGS),
                                        NULL, read32(at + ATTR2_MAX_CONTENTION));
    if (rc) return ERR(rc);
    if (size == TASKSET2_SIZE) write32(ts + TASKSET_SIZE_FIELD, TASKSET2_SIZE);
    vm_base[ts + TASKSET_CLEAR_LS] = (uint8_t)(read32(at + ATTR_CLEAR_LS) != 0);
    return 0;
}

static uint64_t destroy_taskset2(uint64_t taskset)
{
    if (!taskset) return ERR(TASK_ERROR_NULL_POINTER);
    void *ts = (void *)(uintptr_t)(uint32_t)taskset;
    int32_t rc = cellSpursShutdownTaskset(ts);
    if (!rc) rc = cellSpursJoinTaskset(ts);
    return ERR(rc);
}

/* The argument is a CellSpursTaskArgument (16 bytes), passed through as the
 * task's r3. Like the console call, the task gets no context save area. */
static uint64_t create_task2(uint64_t taskset, uint64_t id, uint64_t elf, uint64_t argument, uint64_t name)
{
    (void)name;
    if (!taskset || !id || !elf) return ERR(TASK_ERROR_NULL_POINTER);
    return ERR(cellSpursCreateTask((void *)(uintptr_t)(uint32_t)taskset, (void *)(uintptr_t)(uint32_t)id,
                                   (void *)(uintptr_t)(uint32_t)elf, NULL, 0, 0, (uint32_t)argument));
}

static uint64_t try_join_task2(uint64_t taskset, uint64_t id, uint64_t exit_code)
{
    uint32_t ts = (uint32_t)taskset, task = (uint32_t)id;
    if (!ts) return ERR(TASK_ERROR_NULL_POINTER);
    if (task >= 128) return ERR(TASK_ERROR_SRCH);
    if (task_enabled(ts, task)) return ERR(TASK_ERROR_BUSY);
    if ((uint32_t)exit_code) write32((uint32_t)exit_code, 0);
    return 0;
}

/* Waits for the task to exit. A task whose SPU program is missing from the
 * build never runs, so the wait gives up after NFS_JOIN_TASK2_MS (default
 * 2000, 0 waits for ever) and says so once, rather than hanging the title. */
static uint64_t join_task2(uint64_t taskset, uint64_t id, uint64_t exit_code)
{
    static int reported;
    const char *limit_text = getenv("NFS_JOIN_TASK2_MS");
    long limit = limit_text ? strtol(limit_text, NULL, 10) : 2000;
    struct timespec nap = {0, 200000};
    for (long waited_us = 0;; waited_us += 200) {
        uint64_t rc = try_join_task2(taskset, id, exit_code);
        if (rc != ERR(TASK_ERROR_BUSY)) return rc;
        if (limit > 0 && waited_us >= limit * 1000) {
            if (!reported++)
                fprintf(stderr, "[Taskset2] task %u of taskset 0x%08X still running after %ld ms; "
                                "join returns\n", (uint32_t)id, (uint32_t)taskset, limit);
            if ((uint32_t)exit_code) write32((uint32_t)exit_code, 0);
            return 0;
        }
        nanosleep(&nap, NULL);
    }
}

/* No exit-code object is kept; the title only initialises one. */
static uint64_t ok(void) { return 0; }

static const struct { uint32_t nid; const char *name; void *fn; } taskset2[] = {
    {0xC2ACDF43u, "_cellSpursTasksetAttribute2Initialize", attribute2_initialize},
    {0x4A6465E3u, "cellSpursCreateTaskset2", create_taskset2},
    {0x1EBCF459u, "cellSpursDestroyTaskset2", destroy_taskset2},
    {0xE14CA62Du, "cellSpursCreateTask2", create_task2},
    {0xA7A94892u, "cellSpursJoinTask2", join_task2},
    {0x838FA4F0u, "cellSpursTryJoinTask2", try_join_task2},
    {0x34552FA6u, "cellSpursTaskExitCodeInitialize", ok},
    {0x16394A4Eu, "_cellSpursTasksetAttributeInitialize", attribute_initialize},
    {0xC10931CBu, "cellSpursCreateTasksetWithAttribute", create_taskset_with_attribute},
};

__attribute__((constructor)) static void nfs_register_taskset2(void)
{
    for (size_t i = 0; i < sizeof taskset2 / sizeof taskset2[0]; ++i)
        ps3_hle_register(taskset2[i].nid, taskset2[i].name, taskset2[i].fn);
}
