#include "RsxScanout.h"
#include "FrameTiming.h"
#include <assert.h>
#include <stdlib.h>

typedef uint32_t u32;
enum { CELL_GCM_MAX_DISPLAY_BUFFER_NUM = 8 };
static int supersede_on_lock;
static int s_gcm_fifo_lock, engine = 1, frames, boot, shown[16], armed;
static int s_display_buffer_set[8] = {1,1,1};
typedef int SRWLOCK;
#define SRWLOCK_INIT 0
static struct { u32 offset; } s_display_buffers[8] = {{128}, {256}, {384}};
static u32 g_gcm_fifo_flip_off, mapped_base = 0x100000;
static u32 gcm_io2ea(u32 io) { return mapped_base + io; }
static NfsFrameSource last_source;
static NfsScanout s_host_scanout = NFS_SCANOUT_BOOT;
static void AcquireSRWLockExclusive(int *l)
{
    assert(!*l);
    *l = 1;
    if (l == &s_gcm_fifo_lock && supersede_on_lock) {
        nfs_scanout_queued(&s_host_scanout);
        supersede_on_lock = 0;
    }
}
static void ReleaseSRWLockExclusive(int *l) { assert(*l); *l = 0; }
/* gcm-stall-backtrace.patch: lock-owner notes for the stall watchdog */
#define SB_LOCKED()   ((void)0)
#define SB_UNLOCKED() ((void)0)
static int rsx_draw_engine_enabled(void) { return engine; }
static void rsx_draw_engine_present(void) { assert(armed); ++boot; }
static void rsx_draw_engine_present_buffer(unsigned id) { assert(armed); shown[frames++] = id; }
void nfs_frame_begin(unsigned id, NfsFrameSource which) { (void)id; last_source = which; assert(!armed); armed = 1; }
void nfs_frame_end(void) { assert(armed); armed = 0; }

#include "scanout.inc"

#define GCM_RECYCLE_SLACK 4096
#define GCM_FLIP_NOTE 0xFEAE0100u
static const u32 s_gcm_context_ea=8, s_flip_note_ctx=0, s_default_ring_length=0;
static u32 test_cur, test_end, test_guest_writes;
static int gcm_flip_ordered_on(void) { return 1; }
static u32 gcm_ea2io(u32 ea) { return ea - mapped_base; }
static u32 vm_read32(u32 at) { return at == 8 ? 0x100000 : at == 12 ? test_end : test_cur; }
static void vm_write32(u32 at, u32 value) { (void)at; (void)value; ++test_guest_writes; }
static void gcm_advance_after_flip(u32 ctx, u32 cur, u32 end) {
    (void)ctx; (void)cur; (void)end; ++test_guest_writes;
}
#include "flip_note.inc"

int main(void)
{
    nfs_gcm_present_host();
    assert(boot == 1 && frames == 0);
    for (int i = 0; i < 3; ++i) {
        nfs_scanout_queued(&s_host_scanout);
        nfs_gcm_present_host();   /* producer queued only */
        gcm_present_marker(i);    /* only here is the frame complete */
        nfs_gcm_present_host();
        nfs_gcm_present_host();   /* duplicate ticker pass cannot show it twice */
        assert(frames == i + 1 && shown[i] == (int)i && boot == 1);
    }
    nfs_scanout_immediate(&s_host_scanout, 2);
    gcm_present_marker(1);        /* pending immediate survives an older FIFO boundary */
    nfs_gcm_present_host();
    nfs_gcm_present_host();
    assert(frames == 5 && shown[3] == 1 && shown[4] == 2);
    nfs_scanout_immediate(&s_host_scanout, 0);
    nfs_scanout_queued(&s_host_scanout);  /* superseding request */
    nfs_gcm_present_host();
    gcm_present_marker(2);
    assert(frames == 6 && shown[5] == 2);
    gcm_present_marker(7);        /* unregistered */
    gcm_present_marker(8);        /* out of bounds */
    engine = 0;
    gcm_present_marker(1);
    assert(frames == 6);
    atomic_store(&s_host_scanout, NFS_SCANOUT_BOOT);
    nfs_gcm_seen_raw_flip();
    nfs_gcm_present_host();
    assert(boot == 1 && !s_gcm_fifo_lock && !armed);
    nfs_scanout_immediate(&s_host_scanout, 1);
    supersede_on_lock = 1;
    nfs_gcm_present_host(); /* a FIFO submission arrived while the host was waiting for the FIFO lock */
    assert(frames == 6 && !supersede_on_lock);
    /* Failed in-ring writes at two distinct addresses with the same hash
     * retire at the correct GET, even if a called list executes first. */
    unsigned before = frames;
    assert(gcm_defer_scanout(gcm_io2ea(40), 40, 0) == 1);
    assert(gcm_defer_scanout(gcm_io2ea(296), 296, 1) == 1);
    assert(gcm_defer_scanout(gcm_io2ea(40), 40, 2) == 1);
    engine = 1;
    nfs_gcm_present_host();
    gcm_retire_scanouts(552);
    assert((unsigned)frames == before);
    gcm_retire_scanouts(296);
    assert((unsigned)frames == before + 1 && shown[before] == 1 && g_gcm_fifo_flip_off == 256);
    gcm_retire_scanouts(40);
    assert((unsigned)frames == before + 3 && shown[before + 1] == 0 && shown[before + 2] == 2);
    assert(last_source == NFS_FRAME_FIFO_TAIL);
    nfs_gcm_present_host();
    gcm_retire_scanouts(40);  /* a later trip around the ring cannot repeat a retired flip */
    assert((unsigned)frames == before + 3);
    assert(gcm_defer_scanout(gcm_io2ea(45), 45, 1) == 1);
    mapped_base += 4096;
    gcm_retire_scanouts(45);  /* remapped IO now names a different guest address */
    assert((unsigned)frames == before + 3);
    assert(gcm_defer_scanout(gcm_io2ea(1048576), 1048576, 1) == 1);
    assert(gcm_defer_scanout(gcm_io2ea(0), 0, 2) == 1);
    gcm_discard_scanouts(1048576, 2097152); /* explicit unmap, even if subsequently mapped to the same EA */
    gcm_retire_scanouts(1048576);
    gcm_retire_scanouts(0);
    assert((unsigned)frames == before + 4 && shown[before + 3] == 2);

    /* Exercise the actual failed-enqueue branch on the last bytes of
     * mapped guest memory. Neither the wrap reserve nor the write cursor moves. */
    test_cur = 0x100FF4; test_end = 0x101000; mapped_base = 0x100000;
    assert(gcm_flip_note_into_fifo(1) == 1);
    assert(!test_guest_writes);
    nfs_gcm_present_host();
    gcm_retire_scanouts(0xff0);
    assert((unsigned)frames == before + 4);
    gcm_retire_scanouts(0xff4);
    assert((unsigned)frames == before + 5 && shown[before + 4] == 1);
    assert(gcm_defer_scanout(gcm_io2ea(0xff0), 0xff0, 1) == 1);
    gcm_discard_scanouts(0xfe0, 0xff1); /* recovery skipped the frame's closing command */
    gcm_retire_scanouts(0xff0);
    assert((unsigned)frames == before + 5);
    test_cur = 0x100040; test_end = 0x102000;
    assert(gcm_flip_note_into_fifo(0) == 1 && test_guest_writes == 2); /* room for inline word */
    test_cur = 0xfffffffcu;
    assert(gcm_flip_note_into_fifo(0) == 0); /* no wrapping end-range arithmetic */
    return 0;
}
