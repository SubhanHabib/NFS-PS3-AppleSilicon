/* NFS_CPU_LOG_SECS=<n> (default 0 = off): every n seconds, print CPU use per
 * thread over the last n seconds (100 = one core) with each thread's QoS, then
 * the whole process split between performance and efficiency cores.
 * Same measurement as the inFAMOUS iOS shell, so the numbers compare. */
#include <mach/mach.h>
#include <mach/mach_time.h>
#include <pthread.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/qos.h>
#include <sys/resource.h>
#include <sys/sysctl.h>
#include <unistd.h>

extern int proc_pid_rusage(int pid, int flavor, rusage_info_t *buffer);

static const char *qos_name(qos_class_t q)
{
    switch (q) {
    case QOS_CLASS_USER_INTERACTIVE: return "UI";
    case QOS_CLASS_USER_INITIATED:   return "IN";
    case QOS_CLASS_DEFAULT:          return "DF";
    case QOS_CLASS_UTILITY:          return "UT";
    case QOS_CLASS_BACKGROUND:       return "BG";
    default:                         return "--";
    }
}

static void log_core_split(unsigned secs)
{
    static struct rusage_info_v6 prev;
    static int have_prev;
    struct rusage_info_v6 r;
    if (proc_pid_rusage(getpid(), RUSAGE_INFO_V6, (rusage_info_t *)&r) != 0) return;
    if (have_prev) {
        mach_timebase_info_data_t tb;
        mach_timebase_info(&tb);
        const double ns = (double)tb.numer / tb.denom;
        const double all = ((r.ri_user_time + r.ri_system_time) - (prev.ri_user_time + prev.ri_system_time)) * ns;
        const double p = ((r.ri_user_ptime + r.ri_system_ptime) - (prev.ri_user_ptime + prev.ri_system_ptime)) * ns;
        const double wall = secs * 1e9;
        fprintf(stderr, "[nfs-cpu] process %.0f%%: P cores %.0f%% / E cores %.0f%% (100 = one core)\n",
                100.0 * all / wall, 100.0 * p / wall, 100.0 * (all - p) / wall);
    }
    /* Memory as iOS/tvOS count it against the app's limit (tvOS: 2 GB per app). */
    fprintf(stderr, "[nfs-cpu] memory %.0f MB, peak %.0f MB\n",
            r.ri_phys_footprint / 1048576.0, r.ri_lifetime_max_phys_footprint / 1048576.0);
    prev = r;
    have_prev = 1;
}

/* Build 12: busy % of every CPU core for the WHOLE device (all apps and system work), so a
 * run shows whether the cores our threads wait for are full. Core order as the kernel numbers
 * them; hw.perflevel0 = performance cores, hw.perflevel1 = efficiency cores. */
static void log_system_cores(void)
{
    static unsigned prev[16][CPU_STATE_MAX];
    static int have_prev;
    natural_t ncpu = 0;
    processor_info_array_t info = NULL;
    mach_msg_type_number_t cnt = 0;
    if (host_processor_info(mach_host_self(), PROCESSOR_CPU_LOAD_INFO, &ncpu, &info, &cnt) != KERN_SUCCESS) return;
    if (ncpu > 16) ncpu = 16;
    char line[512];
    int o = snprintf(line, sizeof line, "[nfs-cpu] device cores busy %% (all apps):");
    for (natural_t c = 0; c < ncpu; c++) {
        const unsigned *t = (const unsigned *)&info[c * CPU_STATE_MAX];
        if (have_prev) {
            const unsigned busy = (t[CPU_STATE_USER] - prev[c][CPU_STATE_USER]) + (t[CPU_STATE_SYSTEM] - prev[c][CPU_STATE_SYSTEM]) +
                                  (t[CPU_STATE_NICE] - prev[c][CPU_STATE_NICE]);
            const unsigned all = busy + (t[CPU_STATE_IDLE] - prev[c][CPU_STATE_IDLE]);
            o += snprintf(line + o, sizeof line - o, " cpu%u %u", (unsigned)c, all ? 100u * busy / all : 0u);
        }
        memcpy(prev[c], t, sizeof prev[c]);
    }
    vm_deallocate(mach_task_self(), (vm_address_t)info, cnt * sizeof(integer_t));
    if (have_prev) {
        int pc = 0, ec = 0; size_t sz = sizeof pc;
        sysctlbyname("hw.perflevel0.logicalcpu", &pc, &sz, NULL, 0);
        sz = sizeof ec;
        sysctlbyname("hw.perflevel1.logicalcpu", &ec, &sz, NULL, 0);
        snprintf(line + o, sizeof line - o, " (%d P cores, %d E cores)", pc, ec);
        fprintf(stderr, "%s\n", line);
    }
    have_prev = 1;
}

typedef struct { int pct; char name[40]; const char *qos; } CpuRow;

static void *cpu_logger(void *raw)
{
    const int secs = (int)(intptr_t)raw;
    enum { MAXT = 512 };
    static uint64_t prev_id[MAXT], prev_us[MAXT], cur_id[MAXT], cur_us[MAXT];
    static CpuRow rows[MAXT];
    int nprev = 0;
    pthread_setname_np("nfs-cpu");
    for (;;) {
        sleep((unsigned)secs);
        thread_act_array_t th;
        mach_msg_type_number_t n = 0;
        if (task_threads(mach_task_self(), &th, &n) != KERN_SUCCESS) continue;
        int nr = 0, ncur = 0, total = 0;
        for (mach_msg_type_number_t i = 0; i < n; i++) {
            thread_basic_info_data_t bi;
            mach_msg_type_number_t c = THREAD_BASIC_INFO_COUNT;
            thread_identifier_info_data_t ii;
            mach_msg_type_number_t c2 = THREAD_IDENTIFIER_INFO_COUNT;
            if (thread_info(th[i], THREAD_BASIC_INFO, (thread_info_t)&bi, &c) == KERN_SUCCESS &&
                thread_info(th[i], THREAD_IDENTIFIER_INFO, (thread_info_t)&ii, &c2) == KERN_SUCCESS &&
                ncur < MAXT) {
                const uint64_t us = (uint64_t)bi.user_time.seconds * 1000000 + bi.user_time.microseconds +
                                    (uint64_t)bi.system_time.seconds * 1000000 + bi.system_time.microseconds;
                uint64_t was = us;
                for (int k = 0; k < nprev; k++) if (prev_id[k] == ii.thread_id) { was = prev_us[k]; break; }
                cur_id[ncur] = ii.thread_id;
                cur_us[ncur] = us;
                ncur++;
                const int pct = (int)((us - was) / (10000ull * (uint64_t)secs));
                total += pct;
                if (pct >= 3) {
                    CpuRow *row = &rows[nr++];
                    row->pct = pct;
                    row->name[0] = 0;
                    row->qos = "--";
                    pthread_t pt = pthread_from_mach_thread_np(th[i]);
                    if (pt) {
                        qos_class_t q;
                        int rel;
                        pthread_getname_np(pt, row->name, sizeof row->name);
                        if (pthread_get_qos_class_np(pt, &q, &rel) == 0) row->qos = qos_name(q);
                    }
                    if (!row->name[0]) snprintf(row->name, sizeof row->name, "tid%llu", (unsigned long long)ii.thread_id);
                }
            }
            mach_port_deallocate(mach_task_self(), th[i]);
        }
        vm_deallocate(mach_task_self(), (vm_address_t)th, n * sizeof(thread_t));
        memcpy(prev_id, cur_id, sizeof(uint64_t) * ncur);
        memcpy(prev_us, cur_us, sizeof(uint64_t) * ncur);
        nprev = ncur;
        for (int a = 1; a < nr; a++)
            for (int b = a; b > 0 && rows[b].pct > rows[b - 1].pct; b--) {
                CpuRow t = rows[b]; rows[b] = rows[b - 1]; rows[b - 1] = t;
            }
        char line[2048];
        int o = snprintf(line, sizeof line, "[nfs-cpu] threads total %d%%, %u threads:", total, (unsigned)n);
        for (int a = 0; a < nr && o < (int)sizeof line - 64; a++)
            o += snprintf(line + o, sizeof line - o, " %s %d (%s)%s", rows[a].name, rows[a].pct, rows[a].qos,
                          a + 1 < nr ? "," : "");
        fprintf(stderr, "%s\n", line);
        log_core_split((unsigned)secs);
        log_system_cores();
    }
    return NULL;
}

void nfs_cpu_log_start(void)
{
    const char *e = getenv("NFS_CPU_LOG_SECS");
    const int secs = (e && *e) ? atoi(e) : 0;
    if (secs < 1) return;
    pthread_t thread;
    pthread_attr_t attr;
    pthread_attr_init(&attr);
    pthread_attr_setdetachstate(&attr, PTHREAD_CREATE_DETACHED);
    pthread_create(&thread, &attr, cpu_logger, (void *)(intptr_t)secs);
    pthread_attr_destroy(&attr);
}
