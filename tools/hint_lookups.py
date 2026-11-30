#!/usr/bin/env python3
"""Copy a title's title-spu/spu_workloads.c and also pass its SPU job lookups to the runtime as a table.

usage: hint_lookups.py IN OUT

The generated lookup_jobs() tries each job's lookup in a fixed order. apple/NativeSpu.c uses the
table to try first the job that matched last time at the same address (nfs_set_overlay_lookups).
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
out_path.parent.mkdir(parents=True, exist_ok=True)
if not out_path.exists() or out_path.read_text() != src:
    out_path.write_text(src)
