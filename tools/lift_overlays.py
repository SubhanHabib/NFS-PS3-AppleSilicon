"""Build native SPU functions for verified flat jobs stored in PPU ELF segments."""
import struct
import subprocess
import sys
import tempfile
from pathlib import Path

# File offset, guest local-store origin (None for relocatable jobs), size, entry offset.
# These are keyed to the ELF hashes in titles.py. Input bytes always come from that ELF.
JOBS = {
    "carbon": [(0xA01A00, 0x80, 0x2BA0, 0x1E60)],
    "prostreet": [(0xC17580, 0x80, 0x2A00, 0x1D00), (0xC10400, None, 0x2780, 0x5F0)],
    "undercover": [(0xD2BA00, 0x80, 0x2780, 0x1C10)],
    # Later engines keep no fixed-address manager in the ELF. Their SPURS jobs
    # are all relocatable, so only the sized descriptors are lifted.
    "hotpursuit": [],
    "mostwanted": [],
    "rivals": [],
}

# Pinned ELF offsets of flat jobs found hot in native race profiles.
CACHED_JOB_OFFSETS = {
    # Build 13: also the next six by iPhone job CPU (job21, job27, job15, job13, job10, job7).
    "prostreet": {0xB6D180, 0xB77400, 0xB51C00, 0xB76200, 0xB8BF00, 0xB8AD00, 0xB86700, 0xB81D00},
    "undercover": {0xBF9D00, 0xBFEA00, 0xC1E300, *(SND_RC := {
        # Build 15: the sound kernel's jobs and the "_job" glue (fixed, 0xD2BA00).
        0xD2BA00, 0xC45700, 0xC47480, 0xC49080, 0xC49980, 0xC4B880, 0xC4ED00, 0xC4F700,
        0xC50200, 0xC50F80, 0xC51E80, 0xC56A00, 0xC57B80, 0xC6A300, 0xC6BB00, 0xD24C00})},
}
# These twins go through nfs_snd_rc_select (apple/NativeSpu.c): default on (Build 15, exact check passed with apple/SpuOpaqueCompare.h), NFS_SND_RC=0 off.
SND_RC_OFFSETS = {"undercover": SND_RC}


def sized_jobs(elf, fixed_offset):
    """Find aligned EA descriptors carrying signatures, entry offset and byte length."""
    found = []
    for offset in range(0, len(elf) - 128, 128):
        header = struct.unpack_from(">8I", elf, offset)
        entry, size = header[4:6]
        # Each signature word is an ILA targeting r2. Bit 24 belongs to its
        # immediate, so both 0x42 and 0x43 are valid first bytes.
        if not all((word & 0xfe00007f) == 0x42000002 for word in header[:4]):
            continue
        if (header[7] == 0x80000080 and 0x20 <= entry < size <= 0x40000
                and entry % 4 == 0 and offset + size <= len(elf) and offset != fixed_offset):
            found.append((offset, None, size, entry))
    return found


NEWER_JOB_MAGIC = 0x55011055


def newer_jobs(elf):
    """Most Wanted (2012) and Rivals also ship jobs with a 48-byte header: the
    signatures, entry offset, code size (before a build-path trailer), then
    0x80000000 and a tag word. Their code starts at 0x30."""
    found = []
    for offset in range(0, len(elf) - 128, 128):
        header = struct.unpack_from(">12I", elf, offset)
        entry, size = header[4:6]
        if not all((word & 0xfe00007f) == 0x42000002 for word in header[:4]):
            continue
        if (header[7] == 0x80000000 and header[11] == NEWER_JOB_MAGIC and 0x30 <= entry < size <= 0x40000
                and entry % 4 == 0 and size % 4 == 0 and offset + size <= len(elf)):
            found.append((offset, None, size, entry))
    return found


def code_start(elf, offset):
    """Where a job's code begins: after the 32-byte header, or the newer 48-byte one."""
    header = struct.unpack_from(">12I", elf, offset)
    return 0x30 if header[7] == 0x80000000 and header[11] == NEWER_JOB_MAGIC else 0x20


def jobs_for(slug, elf):
    if slug not in JOBS:
        return []
    if not JOBS[slug]:
        # Newer jobs go last so the older jobs keep their target names.
        return sized_jobs(elf, None) + newer_jobs(elf)
    fixed = JOBS[slug][0]
    sized = sized_jobs(elf, fixed[0])
    if slug == "undercover":
        return [fixed, *sized]
    # Each retail bank ends at a verified embedded ELF. Carbon also embeds
    # its fixed-address manager between two variable-address job groups.
    begin, end = {"prostreet": (0xb7be80, 0xba8680), "carbon": (0x9da180, 0xa08600)}[slug]
    if elf[end:end+4] != b"\x7fELF":
        raise ValueError(f"Unexpected end of {slug} job bank.")
    offsets = []
    for offset in range(begin, end, 128):
        words = struct.unpack_from(">8I", elf, offset)
        if words[0] == words[3] and words[4:] == (0x20, 0, 0, 0x40):
            offsets.append(offset)
    boundaries = [*offsets, end]
    if begin < fixed[0] < end:
        boundaries.append(fixed[0])
        boundaries.sort()
    jobs = [(a, None, b-a, 0x20) for a, b in zip(boundaries, boundaries[1:]) if a != fixed[0]]
    return [fixed, *jobs, *sized, *JOBS[slug][1:]]


def guest_address(elf, offset, size):
    table = struct.unpack_from(">Q",elf,32)[0]
    stride, count = struct.unpack_from(">HH",elf,54)
    for i in range(count):
        kind, _, file, va, _, n, _, _ = struct.unpack_from(">II6Q",elf,table+i*stride)
        if kind == 1 and file <= offset and offset + size <= file + n:
            return va + offset - file
    raise ValueError("SPU job crosses a PPU load segment.")


def switch_targets(code, base, insns):
    """Recover relative switch tables placed immediately after an indirect branch."""
    targets = set()
    for ins in insns[:-1]:
        if ins.mnemonic != "bi":
            continue
        table = ins.addr + 4
        # EA's packed table starts with the distance to its first case. Check
        # the whole table before using any entry as a native function boundary.
        size = struct.unpack_from(">I", code, table - base)[0]
        if size % 4 or size < 8 or size > 0x400 or table - base + size > len(code):
            continue
        entries = struct.unpack_from(f">{size // 4}i", code, table - base)
        cases = {table + delta for delta in entries}
        if all(case % 4 == 0 and base + 0x20 <= case < base + len(code)
               and not table <= case < table + size for case in cases):
            targets.update(cases)
    return targets


def absolute_switch_targets(code, base, insns):
    """Recognize EA's inline table of linked SPU local-store addresses."""
    if len(code) < 32:
        return set()
    descriptor = struct.unpack_from(">8I", code)
    if descriptor[7] != 0x80000080 or descriptor[4] != 0x30:
        return set()
    preferred_origin = descriptor[7] & 0x3ffff
    branches_into_table = {}
    for index, branch in enumerate(insns):
        if branch.mnemonic != "brz":
            continue
        reg, dest = (part.strip() for part in branch.operands.split(","))
        target = int(dest, 0)
        before = insns[max(0, index - 14):index]
        table_address = preferred_origin + target + 4 - base
        # The compiler can branch over an entire epilogue to the dispatch BI.
        # An ILA naming the following table ties that distant guard to the BI.
        if any(op.mnemonic == "ila" and int(op.operands.split(",")[1], 0) == table_address
               for op in before):
            branches_into_table.setdefault(target, []).append((reg, before))

    targets = set()
    for index, ins in enumerate(insns[:-1]):
        if ins.mnemonic != "bi":
            continue
        local = insns[max(0, index - 12):index]
        guards = []
        for i, guard in enumerate(local):
            if guard.mnemonic == "clgti":
                result = guard.operands.split(",")[0].strip()
                if any(branch.mnemonic in {"brnz", "binz"} and branch.operands.split(",")[0].strip() == result
                       for branch in local[i+1:]):
                    guards.append(guard)
        for reg, before in branches_into_table.get(ins.addr, []):
            guards.extend(op for op in before if op.mnemonic == "clgti" and op.operands.split(",")[0].strip() == reg)
        for guard in guards:
            count = int(guard.operands.split(",")[2], 0) + 1
            if not 2 <= count <= 256:
                continue
            start = ins.addr + 4 - base
            end = start + 4 * count
            if end > len(code):
                continue
            offsets = {addr - preferred_origin for addr in struct.unpack_from(f">{count}I", code, start)}
            if all(off % 4 == 0 and 0x20 <= off < len(code) and not start <= off < end for off in offsets):
                targets.update(base + off for off in offsets)
    return targets


def overlay_candidates(offsets):
    """Group function indices by the low bits retained by a 128-byte aligned load."""
    buckets = [[] for _ in range(32)]
    for i, offset in enumerate(offsets):
        if offset < 0 or offset % 4 or (i and offset <= offsets[i - 1]):
            raise ValueError("Expected strictly increasing, word-aligned SPU function offsets.")
        buckets[(offset % 128) // 4].append(i)
    if not offsets or len(offsets) > 65535:
        raise ValueError("Invalid SPU overlay function count.")
    ends = [0]
    indices = []
    for bucket in buckets:
        indices.extend(bucket)
        ends.append(len(indices))
    return ends, indices


def job_lookup_source(name, va, base, size, origin, entry_fn, rc_decl, bucket_ends, function_indices, hint=True, code=0x20):
    """The host-side lookup appended to a lifted job (tools/job_lookup_hint.py rewrites built work trees).

    The scan tries each function of the pc's bucket in address order (each try checks the job header
    in local store) and takes the first match. Build 16 (hint=True): first try the load address of
    the last match on this SPU (ctx->spu_id & 7), with the same checks; a hit skips the scan.
    nfs_job_hint (apple/NativeSpu.c, NFS_JOB_HINT): 1 on (default), 0 off, 2 check (also scan, count differences).
    hint=False gives the lookup before Build 16, word for word.
    code: where the job's code starts (0x30 for newer_jobs); the 128-byte check starts there."""
    # A fixed image may have an unaligned origin. Relocatable images load at multiples of 128.
    load_residue = (origin or 0) % 128
    base_check = f"if (load != {base}) continue;" if origin is not None else ""
    tables = f"""    static const uint16_t bucket_ends[] = {{{", ".join(map(str, bucket_ends))}}};
    static const uint16_t function_indices[] = {{{", ".join(map(str, function_indices))}}};
"""
    head = f"""
#include "spu_interp.h"
extern unsigned char *vm_base;
"""
    if not hint:
        return head + f"""{rc_decl}spu_lifted_fn {name}_lookup(spu_context *ctx, uint32_t pc) {{
{tables}    if (!vm_base || (pc & 3u) || pc >= SPU_LS_SIZE) return NULL;
    const uint8_t *original = vm_base + 0x{va:x};
    unsigned bucket = ((pc - {load_residue}u) & 127u) / 4;
    for (unsigned i = bucket_ends[bucket]; i < bucket_ends[bucket + 1]; ++i) {{
        const spu_func_entry *entry = &spu_function_table[function_indices[i]];
        uint32_t off = entry->addr - 0x{base:x};
        if (off > pc) break;
        uint32_t load = pc - off;
        {base_check}
        if (load + 0x{size:x} > SPU_LS_SIZE) continue;
        uint32_t end = entry[1].func ? entry[1].addr - 0x{base:x} : 0x{size:x};
        if (end <= off || end > 0x{size:x}) continue;
        if (memcmp(ctx->ls + load + 0x10, original + 0x10, 0x10) ||
            memcmp(ctx->ls + pc, original + off, end - off)) continue;
        if (memcmp(ctx->ls + load + 0x{code:x}, original + 0x{code:x}, 128)) continue;
        g_spu_frag_delta = load - 0x{base:x};
        return {entry_fn};
    }}
    return NULL;
}}
"""
    return head + f"""extern int nfs_job_hint;
extern void nfs_job_hint_check(const char *, uint32_t, spu_lifted_fn, uint32_t, spu_lifted_fn, uint32_t);
{rc_decl}spu_lifted_fn {name}_lookup(spu_context *ctx, uint32_t pc) {{
{tables}    static uint32_t last_load[8];   /* Build 16: the last match's load address + 1, per SPU (spu_id & 7) */
    if (!vm_base || (pc & 3u) || pc >= SPU_LS_SIZE) return NULL;
    const uint8_t *original = vm_base + 0x{va:x};
    unsigned bucket = ((pc - {load_residue}u) & 127u) / 4;
    uint32_t *hint = &last_load[ctx->spu_id & 7u];
    const int mode = nfs_job_hint;
    spu_lifted_fn hit = NULL;   /* the hint's function (entry->func) */
    uint32_t hit_delta = 0;
    const uint32_t h = mode ? __atomic_load_n(hint, __ATOMIC_RELAXED) : 0u;
    if (h && pc >= h - 1u) {{
        const uint32_t load = h - 1u, want = pc - load + 0x{base:x};
        unsigned lo = bucket_ends[bucket], hi = bucket_ends[bucket + 1];
        while (lo < hi) {{
            const unsigned mid = (lo + hi) / 2;
            if (spu_function_table[function_indices[mid]].addr < want) lo = mid + 1; else hi = mid;
        }}
        if (lo < bucket_ends[bucket + 1] && spu_function_table[function_indices[lo]].addr == want) {{
            const spu_func_entry *entry = &spu_function_table[function_indices[lo]];
            const uint32_t off = want - 0x{base:x};
            const uint32_t end = entry[1].func ? entry[1].addr - 0x{base:x} : 0x{size:x};
            if (load + 0x{size:x} <= SPU_LS_SIZE && end > off && end <= 0x{size:x} &&
                !memcmp(ctx->ls + load + 0x10, original + 0x10, 0x10) &&
                !memcmp(ctx->ls + pc, original + off, end - off) &&
                !memcmp(ctx->ls + load + 0x{code:x}, original + 0x{code:x}, 128)) {{
                if (mode == 1) {{
                    g_spu_frag_delta = load - 0x{base:x};
                    return {entry_fn};
                }}
                hit = entry->func;
                hit_delta = load - 0x{base:x};
            }}
        }}
    }}
    for (unsigned i = bucket_ends[bucket]; i < bucket_ends[bucket + 1]; ++i) {{
        const spu_func_entry *entry = &spu_function_table[function_indices[i]];
        uint32_t off = entry->addr - 0x{base:x};
        if (off > pc) break;
        uint32_t load = pc - off;
        {base_check}
        if (load + 0x{size:x} > SPU_LS_SIZE) continue;
        uint32_t end = entry[1].func ? entry[1].addr - 0x{base:x} : 0x{size:x};
        if (end <= off || end > 0x{size:x}) continue;
        if (memcmp(ctx->ls + load + 0x10, original + 0x10, 0x10) ||
            memcmp(ctx->ls + pc, original + off, end - off)) continue;
        if (memcmp(ctx->ls + load + 0x{code:x}, original + 0x{code:x}, 128)) continue;
        if (mode) __atomic_store_n(hint, load + 1u, __ATOMIC_RELAXED);
        if (mode == 2) nfs_job_hint_check("{name}", pc, hit, hit_delta, entry->func, load - 0x{base:x});
        g_spu_frag_delta = load - 0x{base:x};
        return {entry_fn};
    }}
    if (mode == 2 && hit) nfs_job_hint_check("{name}", pc, hit, hit_delta, NULL, 0);
    return NULL;
}}
"""


def cache_flat_jobs(work, sdk, sources):
    """Transform the lifted job bodies before their host-side lookup is appended."""
    from build_spu_workloads import debase_includes

    if not sources:
        return
    with tempfile.TemporaryDirectory(dir=work) as tmp:
        root = Path(tmp)
        for name, source in sources.items():
            directory = root / name
            directory.mkdir()
            (directory / "spu_recomp.c").write_text(source)
        subprocess.run([sys.executable, sdk / "tools/spu_regcache.py", root], check=True)
        for name in sources:
            cached = root / name / "spu_recomp_rc.c"
            debase_includes(str(cached))
            cached.replace(work / "title-spu" / name / cached.name)


def lift_job_manager(work, sdk, slug):
    from build_spu_workloads import debase_includes
    from find_spu_functions import detect_functions
    from spu_disasm import disassemble_spu
    from spu_lifter import SPULifter, compute_bi_r0_jumps, compute_link_returns

    elf = (work/"EBOOT.elf").read_bytes()
    lookups = []
    cached_sources = {}
    for i, (offset, origin, size, entry) in enumerate(jobs_for(slug, elf)):
        # Retain the name of the initial target across incremental builds.
        name = slug+"_job" + (str(i) if i else "")
        dest = work/"title-spu"/name
        dest.mkdir(exist_ok=True)
        code = elf[offset:offset+size]
        base = origin or 0
        first = base + code_start(elf, offset)
        va = guest_address(elf, offset, size)
        detected, _ = detect_functions(code, base_override=base, raw=True, verbose=False)
        insns = disassemble_spu(code,base)
        starts = sorted({first,base+entry,*(a for a,_ in detected if first <= a < base+size)})
        candidates = set(starts) | switch_targets(code, base, insns) | absolute_switch_targets(code, base, insns)
        # Indirect returns from a different overlay resolve through the native
        # registry. Include call continuations and code following tail branches.
        for index, ins in enumerate(insns[:-1]):
            if ins.mnemonic in {"brsl","brasl","bisl","bisled","bi","bra","br"}:
                j = index+1
                while j+1 < len(insns) and insns[j].mnemonic in {"nop","lnop"}:
                    if insns[j].addr >= first:
                        candidates.add(insns[j].addr)
                    j += 1
                if first <= insns[j].addr < base+size:
                    candidates.add(insns[j].addr)
        starts = sorted(candidates)
        bounds = list(zip(starts,starts[1:]+[base+size]))
        lifter = SPULifter(prefix=name+"_")
        lifter.reloc = origin is None
        lifter.bi_r0_jump = compute_bi_r0_jumps(insns,bounds)
        lifter.link_return = compute_link_returns(insns,bounds)
        lifter.func_starts = set(starts)
        for a,b in bounds:
            lifter.lift_function(insns,a,b)
        (dest/"spu_recomp.h").write_text(lifter.emit_header())
        src = lifter.emit_source("spu_recomp.h")
        src = '#include <stdint.h>\nextern _Thread_local uint32_t g_spu_frag_delta;\n' + src
        selected = offset in CACHED_JOB_OFFSETS.get(slug, ())
        if selected:
            cached_sources[name] = src
        sel = "nfs_snd_rc_select" if offset in SND_RC_OFFSETS.get(slug, ()) else "spu_rc_select"
        entry_fn = f"{sel}(entry->func)" if selected else "entry->func"
        rc_decl = f"extern spu_lifted_fn {sel}(spu_lifted_fn);\n" if selected else ""
        bucket_ends, function_indices = overlay_candidates([fn.start_addr - base for fn in lifter.functions])
        src += job_lookup_source(name, va, base, size, origin, entry_fn, rc_decl, bucket_ends, function_indices,
                                 code=first - base)
        (dest/"spu_recomp.c").write_text(src)
        for path in (dest/"spu_recomp.c",dest/"spu_recomp.h"):
            debase_includes(str(path))
        lookups.append(name+"_lookup")

    cache_flat_jobs(work, sdk, cached_sources)
    if not lookups:
        return
    reg = work/"title-spu/spu_workloads.c"
    text = reg.read_text()
    anchor = f"void {slug}_spu_register(void)\n{{"
    if text.count(anchor) != 1:
        raise ValueError("Missing title's SPU register function.")
    helper = ['#include "spu_interp.h"', 'extern void nfs_set_overlay_lookup(spu_lifted_fn (*)(spu_context *,uint32_t));']
    helper += [f'extern spu_lifted_fn {fn}(spu_context *,uint32_t);' for fn in lookups]
    helper += [f'static spu_lifted_fn lookup_jobs(spu_context *ctx, uint32_t pc) {{', '    spu_lifted_fn fn;']
    helper += [f'    if ((fn = {fn}(ctx, pc))) return fn;' for fn in lookups]
    helper += ['    return NULL;', '}']
    reg.write_text(text.replace(anchor,'\n'.join(helper)+'\n'+anchor+'\n    nfs_set_overlay_lookup(lookup_jobs);'))
