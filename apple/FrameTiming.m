#import "FrameTiming.h"
#import <Foundation/Foundation.h>
#import <QuartzCore/QuartzCore.h>
#include <os/lock.h>
#include <pthread.h>
#include <stdatomic.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/resource.h>
#include <time.h>

typedef enum { NFS_REACHED, NFS_PRESENTED, NFS_SKIPPED, NFS_GPU_DONE, NFS_GPU_CALLBACK,
               NFS_GPU_START } NfsFrameStage;
typedef struct {
    NfsFrameTicket ticket;
    uint64_t host_ns;
    NfsFrameStage stage;
} NfsFrameEvent;

/* A serial writer drains the in-memory events twice a second. It also
 * drains on normal exit. A forced process kill can lose the most recent
 * half second. The renderer and drawable callbacks never wait on file I/O. */
enum { NFS_EVENT_CAPACITY = 4096 };
static NfsFrameEvent events[NFS_EVENT_CAPACITY];
static size_t event_count;
static uint64_t lost;
static os_unfair_lock event_lock = OS_UNFAIR_LOCK_INIT;
static FILE *csv;
static dispatch_queue_t writer;
static dispatch_source_t timer;
static pthread_once_t initialization = PTHREAD_ONCE_INIT;
static _Atomic uint64_t sequence;
static _Thread_local NfsFrameTicket current;

/* Metal drawable, GPU and CACurrentMediaTime stamps share the media clock.
 * Capture the externally observable POSIX monotonic clock on either side of
 * a media read. The bracket width bounds uncertainty in its midpoint. */
static void write_clock_anchor(void)
{
    uint64_t before = clock_gettime_nsec_np(CLOCK_MONOTONIC);
    uint64_t media = (uint64_t)(CACurrentMediaTime() * 1e9);
    uint64_t after = clock_gettime_nsec_np(CLOCK_MONOTONIC);
    fprintf(csv, "%llu,clock,%llu,monotonic_anchor,%llu\n", (unsigned long long)media,
            (unsigned long long)(after - before),
            (unsigned long long)(before + (after - before) / 2));
}

static void report_device_state(void)
{
    static uint64_t last_ns, last_cpu_us;
    static NSInteger previous_thermal = -1, previous_power = -1;
    NSProcessInfo *process = NSProcessInfo.processInfo;
    NSInteger thermal = process.thermalState;
    BOOL low_power = process.lowPowerModeEnabled;
    uint64_t now = clock_gettime_nsec_np(CLOCK_MONOTONIC);
    if (thermal == previous_thermal && low_power == previous_power && now - last_ns < 5000000000ull)
        return;
    struct rusage usage;
    if (getrusage(RUSAGE_SELF, &usage)) return;
    uint64_t cpu_us = ((uint64_t)usage.ru_utime.tv_sec + usage.ru_stime.tv_sec) * 1000000
        + usage.ru_utime.tv_usec + usage.ru_stime.tv_usec;
    double cores = last_ns && now > last_ns ? 1000.0 * (cpu_us - last_cpu_us) / (now - last_ns) : 0;
    fprintf(stderr, "[NFS device] monotonic_ns=%llu thermal=%ld low_power=%d process_cpu_cores=%.2f\n",
            (unsigned long long)now, (long)thermal, (int)low_power, cores);
    last_ns = now;
    last_cpu_us = cpu_us;
    previous_thermal = thermal;
    previous_power = low_power;
}

static void flush_events(void)
{
    static NfsFrameEvent batch[NFS_EVENT_CAPACITY]; /* accessed only on writer */
    os_unfair_lock_lock(&event_lock);
    size_t count = event_count;
    memcpy(batch, events, count * sizeof batch[0]);
    uint64_t dropped = lost;
    event_count = 0;
    lost = 0;
    os_unfair_lock_unlock(&event_lock);
    const char *source[] = {"boot", "fifo", "immediate", "rsx", "fifo_tail"};
    const char *stage[] = {"flip", "presented", "skipped", "gpu_done", "gpu_callback", "gpu_start"};
    for (size_t i = 0; i < count; ++i) {
        const NfsFrameEvent *e = &batch[i];
        fprintf(csv, "%llu,%s,%u,%s,%llu\n", (unsigned long long)e->ticket.sequence,
                source[e->ticket.source], e->ticket.buffer, stage[e->stage],
                (unsigned long long)e->host_ns);
    }
    if (dropped) fprintf(csv, "0,overflow,0,lost,%llu\n", (unsigned long long)dropped);
    write_clock_anchor();
    report_device_state();
    fflush(csv);
}

static void flush_at_exit(void)
{
    dispatch_sync(writer, ^{ flush_events(); });
}

static void configure(void)
{
    const char *path = getenv("NFS_FRAME_TIMING");
    if (!path || !path[0] || !strcmp(path, "0")) return;
    NSString *output;
    if (!strcmp(path, "1")) {
        NSURL *documents = [[NSFileManager defaultManager] URLsForDirectory:NSDocumentDirectory
            inDomains:NSUserDomainMask].firstObject;
        NSString *name = [NSString stringWithFormat:@"NFS-frame-times-%lld.csv",
                           (long long)([[NSDate date] timeIntervalSince1970] * 1000)];
        output = [[documents URLByAppendingPathComponent:name] path];
    } else {
        output = [[NSFileManager defaultManager] stringWithFileSystemRepresentation:path length:strlen(path)];
    }
    if (!output.length) return;
    csv = fopen(output.fileSystemRepresentation, "wx");
    if (!csv) { perror("[NFS frame timing] open"); return; }
    fprintf(csv, "serial,source,buffer,event,host_ns\n");
    write_clock_anchor();
    fflush(csv);
    fprintf(stderr, "[NFS frame timing] %s\n", output.fileSystemRepresentation);
    writer = dispatch_queue_create("org.nfsrecomp.frame-timing", DISPATCH_QUEUE_SERIAL);
    timer = dispatch_source_create(DISPATCH_SOURCE_TYPE_TIMER, 0, 0, writer);
    dispatch_source_set_timer(timer, dispatch_time(DISPATCH_TIME_NOW, NSEC_PER_SEC / 2),
                              NSEC_PER_SEC / 2, NSEC_PER_SEC / 10);
    dispatch_source_set_event_handler(timer, ^{ flush_events(); });
    dispatch_resume(timer);
    atexit(flush_at_exit);
}

static void append(NfsFrameTicket ticket, NfsFrameStage stage, uint64_t host_ns)
{
    os_unfair_lock_lock(&event_lock);
    if (event_count < NFS_EVENT_CAPACITY)
        events[event_count++] = (NfsFrameEvent){ticket, host_ns, stage};
    else
        ++lost;
    os_unfair_lock_unlock(&event_lock);
}

void nfs_frame_begin(unsigned buffer, NfsFrameSource source)
{
    pthread_once(&initialization, configure);
    if (!csv) return;
    current = (NfsFrameTicket){atomic_fetch_add(&sequence, 1) + 1, buffer, source};
    append(current, NFS_REACHED, (uint64_t)(CACurrentMediaTime() * 1e9));
}

void nfs_frame_end(void) { current = (NfsFrameTicket){0}; }
NfsFrameTicket nfs_frame_current(void) { return current; }

void nfs_frame_track_drawable(NfsFrameTicket ticket, id<MTLDrawable> drawable, id<MTLCommandBuffer> command)
{
    if (!ticket.sequence) return;
    /* Simulator Metal exposes the GPU completion timestamp but omits the
     * drawable presentation API. The two event names stay distinct in CSV. */
    [command addCompletedHandler:^(id<MTLCommandBuffer> completed) {
        uint64_t start = (uint64_t)(completed.GPUStartTime * 1e9);
        uint64_t end = (uint64_t)(completed.GPUEndTime * 1e9);
        if (completed.status == MTLCommandBufferStatusCompleted) {
            if (start && end >= start) append(ticket, NFS_GPU_START, start);
            if (end) append(ticket, NFS_GPU_DONE, end);
            else append(ticket, NFS_GPU_CALLBACK, (uint64_t)(CACurrentMediaTime() * 1e9));
        }
    }];
#if !TARGET_OS_SIMULATOR
    [drawable addPresentedHandler:^(id<MTLDrawable> shown) {
        CFTimeInterval t = shown.presentedTime;
        append(ticket, t > 0 ? NFS_PRESENTED : NFS_SKIPPED, (uint64_t)(t * 1e9));
    }];
#endif
}
