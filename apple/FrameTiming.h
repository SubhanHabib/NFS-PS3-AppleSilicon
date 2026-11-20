#ifndef NFS_FRAME_TIMING_H
#define NFS_FRAME_TIMING_H

#include <stdint.h>

typedef enum {
    NFS_FRAME_BOOT, NFS_FRAME_FIFO, NFS_FRAME_IMMEDIATE, NFS_FRAME_RSX, NFS_FRAME_FIFO_TAIL
} NfsFrameSource;

typedef struct {
    uint64_t sequence;
    uint32_t buffer;
    NfsFrameSource source;
} NfsFrameTicket;

void nfs_frame_begin(unsigned buffer, NfsFrameSource source);
void nfs_frame_end(void);
NfsFrameTicket nfs_frame_current(void);

#ifdef __OBJC__
#import <Metal/Metal.h>
void nfs_frame_track_drawable(NfsFrameTicket ticket, id<MTLDrawable> drawable, id<MTLCommandBuffer> command);
#endif
#endif
