#include "spu_interp.h"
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
#if TARGET_OS_SIMULATOR
#include <fcntl.h>
#include <limits.h>
#include <unistd.h>
static void capture_missing_job(spu_context *ctx, uint32_t pc) {
    const char *dir = getenv("NFS_SPU_DIAGNOSTICS");
    if (!dir || !*dir || pc > SPU_LS_SIZE-32) return;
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
}
#endif

uint32_t spu_interp_run_until(spu_context *ctx, uint32_t pc, uint32_t stop) {
    if (stop && pc == stop) return pc;
#if TARGET_OS_SIMULATOR
    capture_missing_job(ctx, pc);
#endif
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
spu_lifted_fn spu_plug_lookup(spu_context *ctx, uint32_t pc) {
    return lookup_overlay ? lookup_overlay(ctx, pc) : NULL;
}

void spu_dispatch(spu_context *ctx, uint32_t target) {
    target &= 0x3fffc;
    spu_lifted_fn fn = spu_lifted_lookup(ctx, target);
    if (!fn) fn = spu_plug_lookup(ctx, target);
    if (fn) {
        ctx->pc = target;
        fn(ctx);
    } else {
        spu_interp_run(ctx, target);
    }
}

_Thread_local uint32_t g_spu_frag_delta;
