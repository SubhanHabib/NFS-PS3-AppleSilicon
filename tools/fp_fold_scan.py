#!/usr/bin/env python3
"""Find float equal-compares that clang turned into bit tests in the lifted SPU code (Build 15).

The SPU thread runs with flush-to-zero, so a denormal compares equal to 0. When clang knows one operand of
spu_fceq / spu_fcmeq is 0, it can rewrite the compare as (bits & 0x7fffffff) == 0, which ignores
flush-to-zero (-fdenormal-fp-math does not stop it). apple/SpuOpaqueCompare.h hides the operands; CMakeLists.txt
lists the jobs that need it.

This compiles every lifted SPU file of a configured build to LLVM IR with its own flags, twice: as built, and
with apple/SpuOpaqueCompare.h taken out. It counts the folded compares in each function.
"as built" should be 0 everywhere. A file with folds "without" needs the header (or already has it).

usage: fp_fold_scan.py BUILD_DIR [PARALLEL]   (BUILD_DIR: a configured build, for example build12/app-macosx)
"""
import concurrent.futures as cf
import json
import os
import re
import shlex
import subprocess
import sys

HDR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'apple', 'SpuOpaqueCompare.h')
fn_re = re.compile(r'^define .*@(\w+)\(')
and_re = re.compile(r'^\s*(%[\w.]+) = and (<\d+ x i32>|i32) (%[\w.]+), '
                    r'(splat \(i32 2147483647\)|<(?:i32 2147483647(?:, )?)+>|2147483647)$')
icmp_re = re.compile(r'^\s*%[\w.]+ = icmp (eq|ne) (<\d+ x i32>|i32) (%[\w.]+), (zeroinitializer|0)$')


def ir_args(entry, without_header):
    a = shlex.split(entry['command'])
    out, i = [], 0
    while i < len(a):
        x = a[i]
        if x == '-MD':
            i += 1
        elif x in ('-MT', '-MF', '-o', '-c'):
            i += 2
        elif x == '-include' and without_header and a[i + 1] == HDR:
            i += 2
        else:
            out.append(x)
            i += 1
    return out + ['-S', '-emit-llvm', '-o', '-', '-c', entry['file']]


def folds(entry, without_header):
    p = subprocess.run(ir_args(entry, without_header), cwd=entry['directory'], capture_output=True, text=True)
    if p.returncode:
        raise RuntimeError(entry['file'] + ': ' + p.stderr[-400:])
    fn, masked, hits = None, set(), {}
    for line in p.stdout.splitlines():
        m = fn_re.match(line)
        if m:
            fn, masked = m.group(1), set()
            continue
        m = and_re.match(line)
        if m:
            masked.add(m.group(1))
            continue
        m = icmp_re.match(line)
        if m and m.group(3) in masked:
            hits[fn] = hits.get(fn, 0) + 1
    return hits


def main():
    build = sys.argv[1]
    par = int(sys.argv[2]) if len(sys.argv) > 2 else os.cpu_count() // 2
    cdb = json.loads(subprocess.run(['ninja', '-C', build, '-t', 'compdb'], capture_output=True, text=True,
                                    check=True).stdout)
    files = [e for e in cdb if '/title-spu/' in e['file'] and e['file'].endswith('.c')]
    with cf.ThreadPoolExecutor(par) as ex:
        res = list(ex.map(lambda e: (e, folds(e, False), folds(e, True)), files))
    built_total = without_total = 0
    need = set()
    for e, built, without in sorted(res, key=lambda r: r[0]['file']):
        name = e['file'].split('/title-spu/')[1]
        b, w = sum(built.values()), sum(without.values())
        built_total += b
        without_total += w
        if w:
            need.add(name.split('/')[0])
        if b or w:
            print(f'{name}: as built {b}, without the header {w}  ({" ".join(sorted(without))})')
    print(f'files {len(files)}; folded compares as built {built_total}, without the header {without_total}')
    print('jobs that need the header:', ' '.join(sorted(need)) or 'none')
    return 1 if built_total else 0


if __name__ == '__main__':
    sys.exit(main())
