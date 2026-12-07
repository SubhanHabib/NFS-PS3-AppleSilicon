#!/usr/bin/env python3
"""Build-time rewrites of the lifted PPU chunks: busy-wait hints (apple/PpuSpin.c) and guest setjmp.

usage: spin_hints.py OUTDIR PPU.cpp...

PS3 wait loops pause with long blocks of "or 31,31,31" (db8cyc: hold this hardware thread so the
other thread on the core runs). The lifter emits each as "ctx->gpr[31] = ctx->gpr[31] | ctx->gpr[31];",
a no-op on the host, so the loop spins a whole core. Each block of 8 or more becomes
nfs_ppu_spin_hint(), which backs off (spin, then yield, then short sleeps).
The same copies also get the guest setjmp/longjmp rewrite (tools/guest_sjlj.py, apple/GuestSjlj.cpp)
and the per-title fixes in tools/title_fixes.py.
Files with such a block are copied to OUTDIR with the change; the others are used as they are.
Prints the source list to build (CMake list). The private inputs are only read. A copy is
rewritten only when its text changes, so builds stay incremental.
"""
import re
import sys
from pathlib import Path

import guest_sjlj
import title_fixes

out_dir = Path(sys.argv[1])
HINT = b'ctx->gpr[31] = ctx->gpr[31] | ctx->gpr[31];'
BLOCK = re.compile(rb'^([ \t]*)' + re.escape(HINT) + rb'\n(?:[ \t]*' + re.escape(HINT) + rb'\n){7,}', re.M)
INCLUDE = b'#include "ppu_recomp.h"\n'
SJLJ_HEADER = Path(__file__).resolve().parents[1] / "apple/GuestSjlj.h"

# The guest setjmp/longjmp pair can be defined in one chunk and called from others.
setjmps, longjmps, glue = set(), set(), {}
for name in sys.argv[2:]:
    found = guest_sjlj.find(Path(name).read_bytes())
    setjmps |= found[0]
    longjmps |= found[1]
    glue.update(found[2])
callees = guest_sjlj.setjmp_callees(setjmps, glue)
names = callees | longjmps

result = []
sites = wrapped = 0
for name in sys.argv[2:]:
    path = Path(name)
    data = path.read_bytes()
    new = data
    decl = b''
    if HINT in new and BLOCK.search(new):
        new = BLOCK.sub(lambda m: m.group(1) + b'nfs_ppu_spin_hint(); /* %d x "or 31,31,31" */\n' % m.group(0).count(HINT), new)
        decl += b'extern "C" void nfs_ppu_spin_hint(void);\n'
    new, fixed, fix_decl = title_fixes.apply(new)
    if fixed:
        decl += title_fixes.DECL + fix_decl
    if any(n in new for n in names):
        new, s, w = guest_sjlj.rewrite(new, callees, longjmps)
        sites += s
        wrapped += w
        if s or w:
            decl += b'#include "' + str(SJLJ_HEADER).encode() + b'"\n'
    if new == data:
        result.append(name)
        continue
    # The copy lives elsewhere, so name the title header by its full path.
    header = b'#include "' + str(path.parent / 'ppu_recomp.h').encode() + b'"\n'
    if INCLUDE in new:
        # Some chunks include it twice; every copy must name the title header, not the base game's.
        new = new.replace(INCLUDE, header + decl, 1).replace(INCLUDE, header)
    else:
        new = header + decl + new
    out = out_dir / path.name
    out_dir.mkdir(parents=True, exist_ok=True)
    if not out.exists() or out.read_bytes() != new:
        out.write_bytes(new)
    result.append(str(out))
if setjmps and (not sites or len(longjmps) != wrapped):
    sys.exit(f"guest setjmp/longjmp found ({len(setjmps)}/{len(longjmps)}) but only {sites} calls and {wrapped} wraps rewritten")
sys.stdout.write(';'.join(result))
