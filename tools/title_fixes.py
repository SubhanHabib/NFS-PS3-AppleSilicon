"""Small per-title rewrites of lifted PPU code, applied by spin_hints.py on the build copies.

Each fix replaces one exact piece of lifted text. The function names carry the title's prefix
and guest address, so a fix only ever matches the title it was written for.

Shift (BLES00682), shift_func_0034BE88: the driver set-up reads "Disable_Multi-thread_Animations"
from Vehicles/_Data/VehicleGlobals.xml (0 on the disc) and, when it is off, runs the driver's
animation on its own PPU thread ("DriverAnimations"). On the host that thread's pose is wrong, so
the cockpit camera, which follows the driver's head bone, sits at road level with the driver's
arm floating in front of it. Treating the switch as set runs the driver animation in line and the
cockpit view is right. NFS_DRIVER_ANIM_THREAD=1 at run time keeps the game's own value (for
finding the real fault in the threaded path).
"""

FIXES = [
    (b'        ctx->lr = 0x0034BF10; shift_func_004B3758(ctx); DRAIN_TRAMPOLINE(ctx);\n',
     b'        ctx->lr = 0x0034BF10; shift_func_004B3758(ctx); DRAIN_TRAMPOLINE(ctx);\n'
     b'        if (!getenv("NFS_DRIVER_ANIM_THREAD")) ctx->gpr[3] = 1; /* tools/title_fixes.py */\n'),
]

DECL = b'#include <stdlib.h>\n'


def apply(data):
    """Return (new data, number of fixes applied)."""
    count = 0
    for old, new in FIXES:
        if data.count(old) == 1:
            data = data.replace(old, new)
            count += 1
    return data, count
