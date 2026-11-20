#import "FrameTiming.h"
#import <QuartzCore/QuartzCore.h>
#include <assert.h>

@interface TestDrawable : NSObject
@property CFTimeInterval sampledTime;
@end

@implementation TestDrawable
- (CFTimeInterval)presentedTime { return self.sampledTime; }
- (void)addPresentedHandler:(MTLDrawablePresentedHandler)callback { callback((id<MTLDrawable>)self); }
@end

int main(void)
{
    @autoreleasepool {
        TestDrawable *drawable = [TestDrawable new];
        for (unsigned buffer = 0; buffer < 3; ++buffer) {
            nfs_frame_begin(buffer, NFS_FRAME_FIFO);
            NfsFrameTicket ticket = nfs_frame_current();
            assert(ticket.sequence == buffer + 1 && ticket.buffer == buffer);
            drawable.sampledTime = buffer == 1 ? 0 : CACurrentMediaTime();
            nfs_frame_track_drawable(ticket, (id<MTLDrawable>)drawable, nil);
            nfs_frame_end();
            assert(!nfs_frame_current().sequence);
        }
    }
    return 0;
}
