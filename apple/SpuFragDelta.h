#pragma once
/* Build 13: the job offset g_spu_frag_delta without the Darwin thread-local call.
 *
 * Every relocatable lifted SPU function reads g_spu_frag_delta at entry and writes it back before
 * each SPU_XFER. As a _Thread_local on Darwin, each access is a call through the TLV descriptor
 * (_tlv_get_addr), and the call also makes the compiler reload what it kept in registers.
 * Here the value lives in this thread's pthread TSD slot for a key made at startup (NativeSpu.c):
 * the slot address is TPIDRRO_EL0 (the TSD base, low 3 bits masked as in libpthread's
 * _os_tsd_get_base) plus the key, so an access is 3 instructions and no call.
 * Same value, same thread; only the storage moved. The slot starts at 0 in every thread, like the
 * old thread-local. NativeSpu.c checks at startup that the slot is the one pthread_getspecific uses.
 *
 * Lifted sources get this header with -include and NFS_FD_LIFTED (CMakeLists.txt). Their second
 * line, "extern _Thread_local uint32_t g_spu_frag_delta;", then reads
 * "extern uint32_t (*nfs_fd_ptr());", a harmless redeclaration of the inline function below.
 * No other header in those files uses _Thread_local (checked 25 Nov).
 * NFS_FD_TLV=1 at configure time keeps the old thread-local. */
#include <stdint.h>

#if defined(__APPLE__) && defined(__aarch64__) && !defined(NFS_FD_TLV)
#define NFS_FD_FAST 1
extern unsigned long nfs_fd_slot;
static inline __attribute__((always_inline)) uint32_t *nfs_fd_ptr(void) {
    uintptr_t tsd;
    __asm__("mrs %0, TPIDRRO_EL0" : "=r"(tsd));
    return (uint32_t *)((void **)(tsd & ~(uintptr_t)7) + nfs_fd_slot);
}
#if defined(NFS_FD_LIFTED)
#define _Thread_local
#endif
#define g_spu_frag_delta (*nfs_fd_ptr())
#else
extern _Thread_local uint32_t g_spu_frag_delta;
#endif
