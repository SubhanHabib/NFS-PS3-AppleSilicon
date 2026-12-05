#!/usr/bin/env python3
"""Copy a title's title-spu/spu_workloads.c and also pass its SPU job lookups to the runtime as a table.

usage: hint_lookups.py IN OUT

The generated lookup_jobs() tries each job's lookup in a fixed order. apple/NativeSpu.c uses the
table to try first the job that matched last time at the same address (nfs_set_overlay_lookups).
For the titles in GUARDED it also registers a guard (nfs_guard_image_fns) before each SPU image's own
functions that lie where that title's jobs are loaded: Rivals' job kernel keeps its start-up code at
LS 0x80..0x228 and later loads every job at LS 0x80, so a job's computed jump to 0x218 ran the kernel's
start-up code. The guard runs the loaded job there, else the image's function.
The private input is only read. OUT is rewritten only when its text changes, so builds stay incremental.
"""
import re
import sys
from pathlib import Path

src_path, out_path = Path(sys.argv[1]), Path(sys.argv[2])
src = src_path.read_text()
names = re.findall(r'^    if \(\(fn = ([A-Za-z0-9_]+)\(ctx, pc\)\)\) return fn;$', src, re.M)
call = '    nfs_set_overlay_lookup(lookup_jobs);'
head = 'static spu_lifted_fn lookup_jobs('
if names and src.count(call) == 1 and src.count(head) == 1:
    table = ('extern void nfs_set_overlay_lookups(spu_lifted_fn (*const *)(spu_context *, uint32_t), int);\n'
             'static spu_lifted_fn (*const nfs_lookup_tab[])(spu_context *, uint32_t) = {\n'
             + ''.join(f'    {n},\n' for n in names) + '};\n')
    src = src.replace(head, table + head, 1)
    src = src.replace(call, call + f'\n    nfs_set_overlay_lookups(nfs_lookup_tab, {len(names)});', 1)
# slug: LS range a job can occupy
GUARDED = {'rivals': (0x80, 0x3E000)}
title = re.search(r'^void ([A-Za-z0-9_]+)_spu_register\(void\)$', src, re.M)
if names and title and title.group(1) in GUARDED:
    lo, hi = GUARDED[title.group(1)]
    pat = re.compile(r'^    spu_begin_image\((\d+)\); ([A-Za-z0-9_]+)_spu_recomp_register\(\);$', re.M)
    decls = ['extern void nfs_guard_image_fns(const uint32_t *, spu_lifted_fn const *, int);']
    for m in list(pat.finditer(src)):
        image, prefix = m.group(1), m.group(2)
        table = (src_path.parent / prefix / 'spu_recomp.c').read_text()
        fns = [(int(a, 16), n) for a, n in re.findall(r'\{ 0x([0-9A-Fa-f]+)u, ([A-Za-z0-9_]+), "', table)]
        fns = sorted((a, n) for a, n in fns if lo <= a < hi)
        if not fns:
            continue
        decls += [f'extern void {n}(spu_context *);' for _, n in fns]
        decls.append(f'static const uint32_t nfs_guard_addr_{image}[] = {{' + ', '.join(f'0x{a:x}u' for a, _ in fns) + '};')
        decls.append(f'static spu_lifted_fn const nfs_guard_fn_{image}[] = {{' + ', '.join(n for _, n in fns) + '};')
        src = src.replace(m.group(0), f'    spu_begin_image({image}); nfs_guard_image_fns(nfs_guard_addr_{image}, '
                          f'nfs_guard_fn_{image}, {len(fns)}); {prefix}_spu_recomp_register();', 1)
    if len(decls) > 1:
        src = src.replace(head, '\n'.join(decls) + '\n' + head, 1)
out_path.parent.mkdir(parents=True, exist_ok=True)
if not out_path.exists() or out_path.read_text() != src:
    out_path.write_text(src)
