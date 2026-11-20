#ifndef NFS_RSX_SCANOUT_H
#define NFS_RSX_SCANOUT_H

#include <stdatomic.h>

enum { NFS_SCANOUT_BOOT = -2, NFS_SCANOUT_NONE = -1 };
typedef _Atomic int NfsScanout;

/* The host may show boot output until the first flip. A queued request
 * supersedes any outstanding immediate request. The FIFO presents its buffer
 * directly when the command executes. */
static inline void nfs_scanout_queued(NfsScanout *slot)
{
    atomic_store(slot, NFS_SCANOUT_NONE);
}

static inline void nfs_scanout_immediate(NfsScanout *slot, unsigned id)
{
    atomic_store(slot, (int)id);
}

/* A raw FIFO flip may arrive before an exported flip call. Preserve a newer
 * immediate request which the producer has already published ahead of it. */
static inline void nfs_scanout_seen_marker(NfsScanout *slot)
{
    int boot = NFS_SCANOUT_BOOT;
    atomic_compare_exchange_strong(slot, &boot, NFS_SCANOUT_NONE);
}

static inline int nfs_scanout_take(NfsScanout *slot)
{
    int value = atomic_load(slot);
    while (value >= 0 && !atomic_compare_exchange_weak(slot, &value, NFS_SCANOUT_NONE)) {}
    return value;
}

#endif
