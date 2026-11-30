#!/usr/bin/env python3
"""Turn the guest's busy-wait hint blocks into one host call (apple/PpuSpin.c).

usage: spin_hints.py OUTDIR PPU.cpp...

PS3 wait loops pause with long blocks of "or 31,31,31" (db8cyc: hold this hardware thread so the
other thread on the core runs). The lifter emits each as "ctx->gpr[31] = ctx->gpr[31] | ctx->gpr[31];",
a no-op on the host, so the loop spins a whole core. Each block of 8 or more becomes
nfs_ppu_spin_hint(), which backs off (spin, then yield, then short sleeps).
Files with such a block are copied to OUTDIR with the change; the others are used as they are.
Prints the source list to build (CMake list). The private inputs are only read. A copy is
rewritten only when its text changes, so builds stay incremental.
"""
import re
import sys
from pathlib import Path

out_dir = Path(sys.argv[1])
HINT = b'ctx->gpr[31] = ctx->gpr[31] | ctx->gpr[31];'
BLOCK = re.compile(rb'^([ \t]*)' + re.escape(HINT) + rb'\n(?:[ \t]*' + re.escape(HINT) + rb'\n){7,}', re.M)
INCLUDE = b'#include "ppu_recomp.h"\n'
result = []
for name in sys.argv[2:]:
    path = Path(name)
    data = path.read_bytes()
    if HINT not in data or not BLOCK.search(data):
        result.append(name)
        continue
    new = BLOCK.sub(lambda m: m.group(1) + b'nfs_ppu_spin_hint(); /* %d x "or 31,31,31" */\n' % m.group(0).count(HINT), data)
    # The copy lives elsewhere, so name the title header by its full path.
    header = b'#include "' + str(path.parent / 'ppu_recomp.h').encode() + b'"\n'
    decl = b'extern "C" void nfs_ppu_spin_hint(void);\n'
    if INCLUDE in new:
        new = new.replace(INCLUDE, header + decl, 1)
    else:
        new = header + decl + new
    out = out_dir / path.name
    out_dir.mkdir(parents=True, exist_ok=True)
    if not out.exists() or out.read_bytes() != new:
        out.write_bytes(new)
    result.append(str(out))
sys.stdout.write(';'.join(result))
