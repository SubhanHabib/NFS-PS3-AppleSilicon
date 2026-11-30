#ifndef NFS_FRAME_PACE_H
#define NFS_FRAME_PACE_H

/* Even frame pacing.
 *
 * ProStreet's vblank handler acts on every second vblank, so the PS3 version
 * is built around 30 frames a second. Left free, the port flips whenever a
 * frame is ready (55 fps on an M4 iPad), and on a 120 Hz screen the frames
 * then stay up for 2, 3 or 4 refreshes in turn.
 *
 * With a rate set, two things happen:
 * - the guest's flip request waits for the next slot, so every game frame
 *   starts one period after the last (the game measures its own time step);
 * - the Metal present asks for a fixed spacing (presentDrawable:atTime:),
 *   snapped between two display refreshes.
 *
 * Rate 0 leaves both alone. NFS_FRAME_RATE sets the start value. */
#ifdef __cplusplus
extern "C" {
#endif
void nfs_frame_pace_set_rate(int fps);
int nfs_frame_pace_rate(void);
void nfs_frame_pace_set_display_hz(int hz);
/* On the guest thread, after a flip request has been queued. */
void nfs_frame_pace_guest_flip(void);
#ifdef __cplusplus
}
#endif

#ifdef __OBJC__
#import <Metal/Metal.h>
void nfs_frame_pace_present(id<MTLCommandBuffer> command, id<MTLDrawable> drawable);
#endif
#endif
