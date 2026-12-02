/* SPURS job queues (cellSpursJq), which only Shift uses. On the console a
 * pushed job runs on an SPU under the job queue kernel in libspurs_jq.sprx.
 * Here each job runs to completion inside the push, on the calling thread,
 * through the runtime's job runner (spu_workload_dispatch_job), which lays the
 * job out in local store as the job chain kernel does. A job queue semaphore
 * then only counts finished jobs.
 *
 * Shift pushes a batch of jobs, flushes, then acquires the semaphore once for
 * the whole batch, so running each job at its push keeps that order.
 *
 * Not covered: job tags (PushSync has nothing left to wait for), exclusive
 * jobs, job lists, and jobs that suspend or wait inside the queue. The job
 * binaries come from tools/lift_job_binaries.py. */
#include <pthread.h>
#include <stdint.h>
#include <stdio.h>

extern void ps3_hle_register(uint32_t nid, const char *name, void *handler);
extern uint8_t *vm_base;
extern int spu_workload_dispatch_job(const uint8_t *image, uint32_t image_size,
                                     uint32_t job_ea, uint32_t job_desc_size);
/* apple/SpuPrintf.c: a job that prints (an assert) would otherwise wait forever. */
extern void nfs_spu_printf_install(void);

#define ERR(code) ((uint64_t)(int64_t)(int32_t)(code))
#define JOB_ERROR_NULL_POINTER 0x80410A11u

enum {
    JOB_EA_BINARY = 0x00,   /* be u64, low bits are flags */
    JOB_SIZE_BINARY = 0x08, /* be u16, in 16-byte units */
    /* The semaphore object is opaque to the title. Its first word holds the
     * number of finished jobs not yet acquired. */
    SEM_FINISHED = 0x00,
};

static pthread_mutex_t lock = PTHREAD_MUTEX_INITIALIZER;
static uint32_t next_handle, jobs_run, jobs_missing;

static uint32_t read32(uint32_t ea)
{
    const uint8_t *p = vm_base + ea;
    return (uint32_t)p[0] << 24 | (uint32_t)p[1] << 16 | (uint32_t)p[2] << 8 | p[3];
}

static void write32(uint32_t ea, uint32_t value)
{
    uint8_t *p = vm_base + ea;
    p[0] = (uint8_t)(value >> 24); p[1] = (uint8_t)(value >> 16);
    p[2] = (uint8_t)(value >> 8); p[3] = (uint8_t)value;
}

static uint64_t create(uint64_t revision, uint64_t sdk, uint64_t spurs, uint64_t jq)
{
    (void)revision; (void)sdk;
    if (!(uint32_t)spurs || !(uint32_t)jq) return ERR(JOB_ERROR_NULL_POINTER);
    fprintf(stderr, "[JobQueue] queue 0x%08X: jobs run when pushed\n", (uint32_t)jq);
    nfs_spu_printf_install();
    return 0;
}

static uint64_t open_queue(uint64_t jq, uint64_t handle)
{
    if (!(uint32_t)jq || !(uint32_t)handle) return ERR(JOB_ERROR_NULL_POINTER);
    pthread_mutex_lock(&lock);
    uint32_t value = ++next_handle;
    pthread_mutex_unlock(&lock);
    write32((uint32_t)handle, value);
    return 0;
}

static uint64_t join(uint64_t jq, uint64_t exit_code)
{
    if (!(uint32_t)jq) return ERR(JOB_ERROR_NULL_POINTER);
    if ((uint32_t)exit_code) write32((uint32_t)exit_code, 0);
    return 0;
}

static uint64_t semaphore_initialize(uint64_t sem, uint64_t jq)
{
    if (!(uint32_t)sem || !(uint32_t)jq) return ERR(JOB_ERROR_NULL_POINTER);
    write32((uint32_t)sem + SEM_FINISHED, 0);
    return 0;
}

/* Runs one job and counts it on its semaphore, if it has one. A job whose
 * native code is missing from the build is counted too, so the title does not
 * wait for ever; the runtime logs the miss with the job's fingerprint. */
static uint64_t push(uint64_t jq, uint64_t job, uint64_t size_desc, uint64_t sem)
{
    uint32_t ea = (uint32_t)job;
    if (!(uint32_t)jq || !ea) return ERR(JOB_ERROR_NULL_POINTER);
    uint32_t binary = read32(ea + JOB_EA_BINARY + 4) & ~7u;
    uint32_t size = (read32(ea + JOB_SIZE_BINARY) >> 16) << 4;
    int ran = binary && spu_workload_dispatch_job(vm_base + binary, size, ea, (uint32_t)size_desc);
    pthread_mutex_lock(&lock);
    if (ran) ++jobs_run;
    else if (!jobs_missing++)
        fprintf(stderr, "[JobQueue] job 0x%08X (binary 0x%08X, %u bytes) has no native code\n", ea, binary, size);
    if ((uint32_t)sem)
        write32((uint32_t)sem + SEM_FINISHED, read32((uint32_t)sem + SEM_FINISHED) + 1);
    pthread_mutex_unlock(&lock);
    return 0;
}

/* (jq, handle, job, sizeDesc, semaphore, isBlocking) */
static uint64_t push_body(uint64_t jq, uint64_t handle, uint64_t job, uint64_t size_desc, uint64_t sem)
{
    (void)handle;
    return push(jq, job, size_desc, sem);
}

/* (jq, handle, job, sizeDesc, tag, semaphore, isBlocking) */
static uint64_t push_job_body(uint64_t jq, uint64_t handle, uint64_t job, uint64_t size_desc,
                              uint64_t tag, uint64_t sem)
{
    (void)handle; (void)tag;
    return push(jq, job, size_desc, sem);
}

/* Every job counted on the semaphore has already finished. Asking for more
 * than were pushed would hang on the console; here it is reported once. */
static uint64_t semaphore_acquire(uint64_t sem, uint64_t count)
{
    static int reported;
    uint32_t ea = (uint32_t)sem, want = (uint32_t)count;
    if (!ea) return ERR(JOB_ERROR_NULL_POINTER);
    pthread_mutex_lock(&lock);
    uint32_t have = read32(ea + SEM_FINISHED);
    if (have < want && !reported++)
        fprintf(stderr, "[JobQueue] semaphore 0x%08X: acquired %u, only %u jobs pushed\n", ea, want, have);
    write32(ea + SEM_FINISHED, have < want ? 0 : have - want);
    pthread_mutex_unlock(&lock);
    return 0;
}

static uint64_t ok(void) { return 0; }

static const struct { uint32_t nid; const char *name; void *fn; } job_queue[] = {
    {0xF244E799u, "_cellSpursCreateJobQueue", create},
    {0xFF7A7BD2u, "cellSpursJobQueueOpen", open_queue},
    {0x29C2ACC5u, "cellSpursJobQueueClose", ok},
    {0x8C97A96Cu, "cellSpursShutdownJobQueue", ok},
    {0x8CE4CFFAu, "cellSpursJoinJobQueue", join},
    {0x99316997u, "_cellSpursJobQueuePushBody", push_body},
    {0xC4843B74u, "_cellSpursJobQueuePushJobBody", push_job_body},
    {0x701FD8A9u, "_cellSpursJobQueuePushSync", ok},
    {0xDF0120C2u, "_cellSpursJobQueuePushFlush", ok},
    {0x677027AFu, "cellSpursJobQueueSemaphoreInitialize", semaphore_initialize},
    {0x6C93EA18u, "cellSpursJobQueueSemaphoreAcquire", semaphore_acquire},
    {0x0582338Au, "cellSpursJobQueueAttributeSetDoBusyWaiting", ok},
    {0x0F03F712u, "cellSpursJobQueueAttributeSetSubmitWithEntryLock", ok},
    {0x1686957Eu, "cellSpursJobQueueAttributeSetMaxSizeJobDescriptor", ok},
    {0x5FB9B05Du, "cellSpursJobQueueAttributeSetMaxGrab", ok},
    {0xFF03CC79u, "cellSpursJobQueueAttributeSetIsHaltOnError", ok},
};

__attribute__((constructor)) static void nfs_register_job_queue(void)
{
    for (size_t i = 0; i < sizeof job_queue / sizeof job_queue[0]; ++i)
        ps3_hle_register(job_queue[i].nid, job_queue[i].name, job_queue[i].fn);
}
