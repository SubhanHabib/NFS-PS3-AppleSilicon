/* Guest setjmp/longjmp in lifted PPU code (tools/guest_sjlj.py rewrites the calls). */
#pragma once
#include <setjmp.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif
/* Record a guest setjmp (jmp_buf pointer as passed in r3, r1 at the call) made from the host frame
 * `frame`. Returns the host jmp_buf to set there. */
jmp_buf* nfs_guest_setjmp(uint32_t buf, uint32_t r1, void* frame);
/* After the guest longjmp body restored r1: resume the matching live setjmp. Returns if none is. */
void nfs_guest_longjmp(uint32_t buf, uint32_t r1, void* frame);
#ifdef __cplusplus
}
#endif

/* The host setjmp has to run in the frame of the lifted caller, so this stays a macro. On the
 * second return the guest longjmp has already restored the registers and set r3. */
#define NFS_GUEST_SETJMP(ctx, fn)                                                                   \
    do {                                                                                            \
        if (_setjmp(*nfs_guest_setjmp((uint32_t)(ctx)->gpr[3], (uint32_t)(ctx)->gpr[1],             \
                                      __builtin_frame_address(0))) == 0)                            \
            fn(ctx);                                                                                \
    } while (0)
