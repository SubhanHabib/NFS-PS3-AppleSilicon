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

Most Wanted 2012 (BLES01660), mostwanted_func_000700D0: the skinning job set-up reads three bone
blocks (0x60 bytes each, at r5 + 0x4A0) and uses each one whose enable byte (+0x54) is set. Some
blocks are enabled while their 4x4 matrix holds NaN or huge values, and the stretched polygons
cover the screen with dark streaks. Blocks whose matrix has a NaN or a value beyond 1e5 are turned
off. NFS_BONE_CLAMP=0 at run time keeps the game's data.
"""

FIXES = [
    (b'        ctx->lr = 0x0034BF10; shift_func_004B3758(ctx); DRAIN_TRAMPOLINE(ctx);\n',
     b'        ctx->lr = 0x0034BF10; shift_func_004B3758(ctx); DRAIN_TRAMPOLINE(ctx);\n'
     b'        if (!getenv("NFS_DRIVER_ANIM_THREAD")) ctx->gpr[3] = 1; /* tools/title_fixes.py */\n'),
    (b'void mostwanted_func_000700D0(ppu_context* ctx) {\n',
     b'void mostwanted_func_000700D0(ppu_context* ctx) {\n'
     b'        { static int on = -1; /* tools/title_fixes.py: NFS_BONE_CLAMP */\n'
     b'          if (on < 0) { const char* e = getenv("NFS_BONE_CLAMP"); on = !e || *e != \'0\'; }\n'
     b'          for (uint32_t b = 0, q = (uint32_t)ctx->gpr[5] + 0x4A0; on && b < 3; b++, q += 0x60) {\n'
     b'              if (!vm_read8(q + 0x54)) continue;\n'
     b'              int junk = 0;\n'
     b'              for (uint32_t i = 0; i < 0x40; i += 4) {\n'
     b'                  uint32_t u = vm_read32(q + i); float f; __builtin_memcpy(&f, &u, 4);\n'
     b'                  if (f != f || f > 1e5f || f < -1e5f) junk = 1;\n'
     b'              }\n'
     b'              if (junk) vm_write8(q + 0x54, 0);\n'
     b'          } }\n'),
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
