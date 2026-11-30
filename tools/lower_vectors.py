"""Complete VMX and time-base instruction lowerings in private ps3recomp output."""
from pathlib import Path
import re

PATTERN = re.compile(r"/\* TODO: (vslb|vsrb|vsrab|vrlb|vslh|vsrh|vsrah|vrlh|vpkswss|vmx_x384) v(\d+), v(\d+), v(\d+) \*/;")
# Cell unaligned stores. The ...l forms only add a cache hint.
STORE = re.compile(r"/\* TODO: (stvlx|stvrx)l? v(\d+), r(\d+), r(\d+) \*/;")
# Four-operand forms: vD, vA, vB, vC.
MULTIPLY_SUM = re.compile(r"/\* TODO: (vmsumuhm) v(\d+), v(\d+), v(\d+), v(\d+) \*/;")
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
    def store(match):
        op, value, base, index = match.groups()
        # In indexed addressing an rA of 0 means the value 0, not r0.
        ea = f"ctx->gpr[{index}]" if base == "0" else f"(ctx->gpr[{base}] + ctx->gpr[{index}])"
        return f"nfs_vmx::{op}(ctx->vr[{value}], vm_base, {ea});"
    for path in directory.glob("*.cpp"):
        original = path.read_text()
        source, count = PATTERN.subn(replace, original)
        source, stores = STORE.subn(store, source)
        source, sums = MULTIPLY_SUM.subn(
            lambda m: f"ctx->vr[{m[2]}] = nfs_vmx::{m[1]}(ctx->vr[{m[3]}], ctx->vr[{m[4]}], ctx->vr[{m[5]}]);", source)
        if count or stores or sums:
            source = '#include "ppu_recomp.h"\n#include "VectorOps.h"\n' + source
        source = lower_timebase(source)
        if source != original:
            path.write_text(source)


if __name__ == "__main__":
    import sys
    lower(Path(sys.argv[1]))
