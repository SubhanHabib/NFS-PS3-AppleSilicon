/* Guest setjmp/longjmp for lifted PPU code (tools/guest_sjlj.py).
 *
 * A lifted guest function is a host function. The guest longjmp restores r1, r14-r31, LR, CR and
 * the FPRs/VRs from the jmp_buf, but then returns to its own host caller. The code that threw keeps
 * running with the restored registers (Lua: luaD_precall continues after a failed assert with the
 * pcall's stack pointer, and luaD_poscall nil-fills a garbage range).
 *
 * Each guest setjmp call site also takes a host _setjmp in the frame of its lifted caller. The
 * records form a per-thread stack. The guest longjmp wrapper finds the newest record for the same
 * jmp_buf and r1 whose host frame is still live, and _longjmps to it. The indirect-call depth
 * counters of the frames it skips are put back.
 *
 * NFS_SJLJ_LOG=1 logs every jump; the first few and every miss are always logged.
 */
#include "GuestSjlj.h"

#include <stdio.h>
#include <stdlib.h>

extern "C" uint64_t ppu_icall_state_get(void);
extern "C" void ppu_icall_state_set(uint64_t state);

namespace {

struct Record {
    uint32_t buf, r1;
    uintptr_t frame;
    uint64_t icall;
    jmp_buf host;
};

constexpr int kRecords = 64;
thread_local Record t_records[kRecords];
thread_local int t_count;
thread_local jmp_buf t_unused;
int s_log = -1;
int s_logged;

bool log_on()
{
    if (s_log < 0) {
        const char* e = getenv("NFS_SJLJ_LOG");
        s_log = e && *e == '1';
    }
    return s_log;
}

}  // namespace

extern "C" jmp_buf* nfs_guest_setjmp(uint32_t buf, uint32_t r1, void* frame)
{
    const uintptr_t fp = (uintptr_t)frame;
    // Records made from this frame or deeper ones are dead: those frames have returned, or this
    // frame sets the same buffer again. A second buffer in this same guest frame stays.
    while (t_count > 0) {
        const Record& top = t_records[t_count - 1];
        if (top.frame > fp || (top.frame == fp && top.r1 == r1 && top.buf != buf))
            break;
        t_count--;
    }
    if (t_count == kRecords) {
        static int warned;
        if (!warned++)
            fprintf(stderr, "[sjlj] more than %d live guest setjmps; buf %08X will not be resumable\n", kRecords, buf);
        return &t_unused;
    }
    Record& r = t_records[t_count++];
    r.buf = buf;
    r.r1 = r1;
    r.frame = fp;
    r.icall = ppu_icall_state_get();
    return &r.host;
}

extern "C" void nfs_guest_longjmp(uint32_t buf, uint32_t r1, void* frame)
{
    const uintptr_t fp = (uintptr_t)frame;
    for (int k = t_count - 1; k >= 0; k--) {
        Record& r = t_records[k];
        if (r.buf != buf || r.r1 != r1 || r.frame <= fp)
            continue;
        if (log_on() || s_logged < 4) {
            s_logged++;
            fprintf(stderr, "[sjlj] guest longjmp buf %08X r1 %08X -> setjmp record %d of %d\n", buf, r1, k + 1, t_count);
        }
        t_count = k + 1;
        ppu_icall_state_set(r.icall);
        _longjmp(r.host, 1);
    }
    fprintf(stderr, "[sjlj] guest longjmp buf %08X r1 %08X: no live setjmp (%d records); returning\n", buf, r1, t_count);
}
