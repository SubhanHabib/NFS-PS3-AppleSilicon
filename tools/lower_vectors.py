"""Complete VMX and time-base instruction lowerings in private ps3recomp output."""
from pathlib import Path
import re

PATTERN = re.compile(r"/\* TODO: (vslh|vrlh|vpkswss|vmx_x384) v(\d+), v(\d+), v(\d+) \*/;")
TIMEBASE = re.compile(r"/\* mfspr r(\d+), (TBL|TBU): unsupported SPR -- no-op \*/;")


def lower_timebase(source):
    def replace(match):
        register, spr = match.groups()
        value = "ppu_timebase_now()" if spr == "TBL" else "(ppu_timebase_now() >> 32)"
        return f"ctx->gpr[{register}] = {value};"

    return TIMEBASE.sub(replace, source)


def lower(directory):
    def replace(match):
        op, dest, left, right = match.groups()
        if op == "vmx_x384":
            op = "vaddcuw"
        sat = ", ctx->vscr" if op == "vpkswss" else ""
        return f"ctx->vr[{dest}] = nfs_vmx::{op}(ctx->vr[{left}], ctx->vr[{right}]{sat});"
    for path in directory.glob("*.cpp"):
        original = path.read_text()
        source, count = PATTERN.subn(replace, original)
        if count:
            source = '#include "ppu_recomp.h"\n#include "VectorOps.h"\n' + source
        source = lower_timebase(source)
        if source != original:
            path.write_text(source)


if __name__ == "__main__":
    import sys
    lower(Path(sys.argv[1]))
