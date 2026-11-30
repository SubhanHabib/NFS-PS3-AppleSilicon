#pragma once
/* Build 15: float compares in the lifted SPU code, with operands the compiler cannot see.
 *
 * The SPU thread runs with flush-to-zero (FPCR.FZ, spu_channels.c), so a denormal compares equal to 0.
 * When one operand is a known constant (an rc twin keeps r31 = fsmbi(0) in a local), clang folds
 * "x == 0.0f" into an integer test, (bits & 0x7fffffff) == 0, which ignores FZ: the denormal then
 * compares unequal. The plain path reads the operand from the context and does the real compare.
 * Found by the exact check (NFS_SND_VERIFY, 25 Nov): job20 at 0x308, r29 lane 2. That lane is dead
 * (the branch reads lane 0 only), but the same fold could hit a live lane.
 * The plain code folds too where the 0 goes through ctx->gpr with no store in between (job20 0x128,
 * r54: "gpr[55] = il(0); gpr[54] = fceq(gpr[9], gpr[55])"). On the SPU, denormal == 0 is true.
 * Only equal-compares (fceq, fcmeq) against a known 0 fold this way; greater-than compares do not
 * (checked 25 Nov). -fdenormal-fp-math=preserve-sign does not stop the fold.
 * The empty asm hides each operand's value, so the same SDK compare runs under the thread's FPCR.
 * Same helper, same inputs; only the compile-time knowledge goes. CMakeLists.txt adds this header
 * with -include to the sound jobs' files (plain and rc) and to the other jobs where clang folds
 * (tools/fp_fold_scan.py lists them: 42 places in all 3 games, 25 Nov; 0 with this header). */
#include <string.h>
#include "spu_helpers.h"

#if defined(__aarch64__)
#include <arm_neon.h>
static inline __attribute__((always_inline)) u128 nfs_spu_opaque(u128 v) {
    uint32x4_t w;
    memcpy(&w, &v, 16);
    __asm__("" : "+w"(w));
    memcpy(&v, &w, 16);
    return v;
}
/* A macro does not expand inside its own body, so these call the SDK functions. */
#define spu_fceq(a, b)  spu_fceq(nfs_spu_opaque(a), nfs_spu_opaque(b))
#define spu_fcgt(a, b)  spu_fcgt(nfs_spu_opaque(a), nfs_spu_opaque(b))
#define spu_fcmeq(a, b) spu_fcmeq(nfs_spu_opaque(a), nfs_spu_opaque(b))
#define spu_fcmgt(a, b) spu_fcmgt(nfs_spu_opaque(a), nfs_spu_opaque(b))
#endif
