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
    "therun": [],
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

# Source fixes for single lifted jobs, keyed by the job's EBOOT offset: (old line, new lines).
# Rivals' MeshScatteringJob (0x1725C00) sometimes DMAs in a mesh object whose array count is
# garbage (~0x30000000, with a null pointer). It then sizes a GET by that count and loops 16 KB
# DMAs round local store, wiping its own stack, and the worker dies. A count whose array cannot
# fit in local store is treated as empty, and the object is logged.
_RV_SCATTER_COUNT = "        ctx->gpr[6] = spu_rotqby(ctx->gpr[42], ctx->gpr[43]);\n        ctx->gpr[41] = spu_clgti(ctx->gpr[6], 1);\n"
JOB_SOURCE_FIXES = {
    "rivals": {0x1725C00: [(_RV_SCATTER_COUNT, _RV_SCATTER_COUNT.replace(
        "        ctx->gpr[41]",
        """        if (ctx->gpr[6]._u32[0] > 0x10000u) {   /* JOB_SOURCE_FIXES: no room for this array */
            static int _n = 0;
            if (_n++ < 4) {
                const uint32_t o = ctx->gpr[44]._u32[0] & 0x3FFF0u;
                fprintf(stderr, "[nfs] MeshScatteringJob: object at LS 0x%05X has count 0x%08X; skipped\\n     ",
                        ctx->gpr[44]._u32[0] & 0x3FFFFu, ctx->gpr[6]._u32[0]);
                for (uint32_t k = 0; k < 208; k += 4)
                    fprintf(stderr, " %02X%02X%02X%02X%s", ctx->ls[(o+k)&0x3FFFFu], ctx->ls[(o+k+1)&0x3FFFFu],
                            ctx->ls[(o+k+2)&0x3FFFFu], ctx->ls[(o+k+3)&0x3FFFFu], (k % 64) == 60 ? "\\n     " : "");
                fprintf(stderr, "\\n");
            }
            ctx->gpr[6]._u32[0] = 0;
        }
        ctx->gpr[41]""", 1)),
        # Skipping the bad object only moves the failure: the job then halts on the next one, so its
        # input list itself is wrong (root cause still open). Until that is found, main (job offset
        # 0x2D58) returns at once and nothing is scattered (no grass or rocks). NFS_MESH_SCATTER=1 runs it.
        ("        ctx->gpr[0] = spu_link((0x2D68u + _rd)); { int32_t _si = (int32_t)ctx->image_id; ctx->host_depth++; g_spu_frag_delta = _rd; rivals_job51_spu_func_000025E0(ctx);",
         "        { static int _on = -1; if (_on < 0) { const char* e = getenv(\"NFS_MESH_SCATTER\"); _on = e && *e == '1'; }\n"
         "          if (!_on) { ctx->pc = (0x2D68u + _rd); g_spu_frag_delta = _rd; SPU_XFER(ctx, rivals_job51_spu_func_00002D68); } }   /* JOB_SOURCE_FIXES */\n"
         "        ctx->gpr[0] = spu_link((0x2D68u + _rd)); { int32_t _si = (int32_t)ctx->image_id; ctx->host_depth++; g_spu_frag_delta = _rd; rivals_job51_spu_func_000025E0(ctx);")]},
}

# Titles whose FMOD mixer (an SPU thread) copies codec and DSP plugins into its own local store at run time
# and calls them there. Shift's mixer puts PS3_codec_mpeg_init at LS 0x21C00, not at its link address 0x80.
FMOD_PLUGIN_TITLES = {"shift"}
SPU_MACHINE = 23

# Header-less SPU code blobs that a job DMAs into its local store and calls through a function pointer,
# listed in the EBOOT by a table of (guest address, size) pairs: (table offset, count).
# Rivals' LightTileJob loads one of eight light kernels at LS 0x1AF00 and calls it (bisl at LS 0x67C4).
CODE_TABLES = {"rivals": [(0x1876180, 8)]}

# Titles whose job manager also loads jobs on 16-byte boundaries: it takes space for a second job from a
# 16-byte bump allocator (Rivals job 0 at LS 0x2B0). Rivals loaded "dctcodec_deltatrajectorynode"
# (0x175CA00) at LS 0x3F70, after job 0, and the 128-byte buckets missed its entry at 0x3FC0.
SMALL_ALIGN_TITLES = {"rivals": 16}


def code_tables(elf, slug):
    """The blobs of CODE_TABLES as relocatable jobs: code at 0, checked from 0, loaded on any 16-byte boundary."""
    found = []
    for table, count in CODE_TABLES.get(slug, ()):
        for k in range(count):
            va, size = struct.unpack_from(">II", elf, table + 8 * k)
            offset = file_offset(elf, va, size)
            if not size or size % 4 or offset % 16:
                raise ValueError(f"Unexpected code blob 0x{va:x} in table 0x{table:x}.")
            found.append((offset, None, size, 0, 0, 0, 16))
    return found


def file_offset(elf, va, size):
    table = struct.unpack_from(">Q",elf,32)[0]
    stride, count = struct.unpack_from(">HH",elf,54)
    for i in range(count):
        kind, _, file, base, _, n, _, _ = struct.unpack_from(">II6Q",elf,table+i*stride)
        if kind == 1 and base <= va and va + size <= base + n:
            return file + va - base
    raise ValueError("SPU code blob outside the PPU load segments.")


def fmod_plugins(elf):
    """The FMOD codec and DSP plugin ELFs embedded in a PPU ELF, as relocatable jobs.

    Each is (offset, None, size, entry, first, check, align): its first executable load segment, the
    entry offset in it, where its code starts (after the 16-byte .SpuGUID), where the lookup's 128-byte
    check starts (0: the GUID, which differs for every plugin, while the CRT code after it may not) and
    the load alignment: the mixer DMAs a plugin to any 16-byte boundary (Shift: 0x30FB0)."""
    found = []
    at = elf.find(b"\x7fELF\x01\x02\x01")
    while at >= 0:
        try:
            plugin = fmod_plugin(elf, at)
        except (struct.error, ValueError):
            plugin = None
        if plugin:
            found.append(plugin)
        at = elf.find(b"\x7fELF\x01\x02\x01", at + 1)
    return found


def fmod_plugin(elf, at):
    if struct.unpack_from(">H", elf, at + 18)[0] != SPU_MACHINE:
        return None
    entry, phoff, shoff = struct.unpack_from(">III", elf, at + 24)
    phsize, phnum, shsize, shnum, shstr = struct.unpack_from(">HHHHH", elf, at + 42)
    if not shoff or shstr >= shnum:
        return None
    names = struct.unpack_from(">10I", elf, at + shoff + shstr * shsize)[4]
    spu_name = b""
    for i in range(shnum):
        name, _, _, _, off, size = struct.unpack_from(">6I", elf, at + shoff + i * shsize)
        end = elf.index(b"\0", at + names + name)
        if elf[at + names + name:end] == b".note.spu_name":
            namesz, descsz = struct.unpack_from(">II", elf, at + off)
            desc = at + off + 12 + ((namesz + 3) & ~3)
            spu_name = elf[desc:desc + descsz].split(b"\0")[0]
    if not (spu_name.startswith(b"PS3_codec_") or spu_name.startswith(b"PS3_dsp_")):
        return None
    for i in range(phnum):
        kind, off, vaddr, _, filesz, _, flags, _ = struct.unpack_from(">8I", elf, at + phoff + i * phsize)
        if kind == 1 and flags & 1 and filesz:
            if not (vaddr + 0x10 <= entry < vaddr + filesz) or filesz % 4 or filesz < 0x80:
                raise ValueError(f"Unexpected FMOD plugin layout at 0x{at:x}.")
            return (at + off, None, filesz, entry - vaddr, 0x10, 0, 16)
    return None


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


def absolute_switch_targets(code, base, insns, window=12, need_ila=False):
    """Recognize EA's inline table of linked SPU local-store addresses.

    window is how far before the BI the clgti guard may sit. Most Wanted job 14 saves 20
    registers between its guard and the BI (26 instructions, its ila 40), so RELATIVE_SWITCH_TITLES use 48
    with need_ila, which also asks for an ila naming the table."""
    if len(code) < 32:
        return set()
    descriptor = struct.unpack_from(">8I", code)
    # Word 4 differs between jobs (0x30 in most Most Wanted jobs, 0x100 in Rivals job 58), so only
    # the linked origin is checked. The table itself is validated below.
    if descriptor[7] != 0x80000080:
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
        local = insns[max(0, index - window):index]
        if need_ila and not any(op.mnemonic == "ila" and int(op.operands.split(",")[1], 0) == preferred_origin + ins.addr + 4 - base
                                for op in local):
            continue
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


# Titles whose jobs use guarded_relative_switch_targets. Older titles keep their verified lifts.
RELATIVE_SWITCH_TITLES = {"hotpursuit", "mostwanted", "rivals", "therun"}
# Titles whose relocatable jobs hand out pointers to their own functions (relocated_pointer_targets).
POINTER_ENTRY_TITLES = {"therun"}


def guarded_relative_switch_targets(code, base, insns, origin=None):
    """Cases of a bounded switch whose table of offsets follows the BI, and the code after that table.

    Hot Pursuit's jobs load the table's linked address with ila, add the job's load delta, read entry i,
    add the table's address to it and branch: "clgti rG, rI, N; ...; binz rG, $0; bi rT". The N+1 words
    after the BI are signed offsets from the table's start, so a case can lie before or after the switch.
    The code right after the table is often a case of another switch, and no other branch names it."""
    if origin is None:
        origin = struct.unpack_from(">I", code, 28)[0] & 0x3ffff if len(code) >= 32 else 0
    targets = set()
    for index, ins in enumerate(insns[:-1]):
        if ins.mnemonic != "bi":
            continue
        table = ins.addr + 4
        local = insns[max(0, index - 24):index]
        # The table's own linked address must be loaded nearby: only then are the entries relative to it.
        if not any(op.mnemonic == "ila" and int(op.operands.split(",")[1], 0) - table in {0, 0x80, origin}
                   for op in local):
            continue
        for i, guard in enumerate(local):
            if guard.mnemonic != "clgti":
                continue
            result = guard.operands.split(",")[0].strip()
            if not any(op.mnemonic in {"binz", "brnz"} and op.operands.split(",")[0].strip() == result
                       for op in local[i+1:]):
                continue
            count = int(guard.operands.split(",")[2], 0) + 1
            end = table + 4 * count
            if not 2 <= count <= 256 or end - base > len(code):
                continue
            cases = {table + delta for delta in struct.unpack_from(f">{count}i", code, table - base)}
            if all(case % 4 == 0 and base + 0x20 <= case < base + len(code) and not table <= case < end
                   for case in cases):
                targets.update(cases)
                if end < base + len(code):
                    targets.add(end)
                break
    return targets


INDIRECT_BRANCHES = {"bi", "biz", "binz", "bihz", "bihnz", "bisl", "bisled"}


def linked_branch_targets(code, base, insns, origin=None):
    """Targets of indirect branches through a register loaded with ila (a linked address).

    EA jobs branch with "ila $2, ADDR; bi $2" or the conditional "ila $2, ADDR; bihz $80, $2",
    often to the next instruction. ADDR is linked at the job's preferred origin."""
    if len(code) < 32:
        return set()
    preferred_origin = struct.unpack_from(">I", code, 28)[0] & 0x3ffff if origin is None else origin
    targets = set()
    for index, ins in enumerate(insns):
        if ins.mnemonic not in INDIRECT_BRANCHES:
            continue
        reg = ins.operands.split(",")[-1].strip()
        for prev in reversed(insns[max(0, index - 8):index]):
            parts = [p.strip() for p in prev.operands.split(",")]
            if parts[0] != reg or prev.mnemonic.startswith(("st", "h", "wrch", "br", "bi", "nop", "lnop")):
                continue
            if prev.mnemonic == "ila":
                target = base + int(parts[1], 0) - preferred_origin
                if target % 4 == 0 and base + 0x20 <= target < base + len(code):
                    targets.add(target)
            break
    return targets


def selected_linked_branch_targets(code, base, insns, origin=None):
    """Targets of indirect branches whose register comes from selb over ila'd linked addresses.

    Later EA jobs pick a branch target with "ila $9, ADDR; ...; selb $10, $0, $9, $10; hbr; ...;
    bi $27" (after a register move such as "shlqbyi $27, $10, 0"): the return address or a linked
    address, often the next instruction. The ila can sit 40+ instructions before the bi, so
    linked_branch_targets misses it."""
    if len(code) < 32:
        return set()
    preferred_origin = struct.unpack_from(">I", code, 28)[0] & 0x3ffff if origin is None else origin
    targets = set()
    for index, ins in enumerate(insns):
        if ins.mnemonic not in INDIRECT_BRANCHES:
            continue
        window = insns[max(0, index - 64):index]
        regs = {ins.operands.split(",")[-1].strip()}
        for prev in reversed(window):
            parts = [p.strip() for p in prev.operands.split(",")]
            if not parts or parts[0] not in regs or prev.mnemonic.startswith(("st", "h", "wrch", "br", "bi", "nop", "lnop")):
                continue
            regs.discard(parts[0])
            if prev.mnemonic == "selb":
                regs.update(parts[1:3])
            elif prev.mnemonic in {"shlqbyi", "rotqbyi", "ori", "ai"} and int(parts[2], 0) == 0:
                regs.add(parts[1])
            elif prev.mnemonic == "ila":
                target = base + int(parts[1], 0) - preferred_origin
                if target % 4 == 0 and base + 0x20 <= target < base + len(code):
                    targets.add(target)
            if not regs:
                break
    return targets


def unrolled_store_targets(code, base, insns, origin=None):
    """Entries of computed jumps into an unrolled store run (Duff's device).

    EA's job start-up clears its BSS with "ila rN, END; sf rN, rCount, rN; bi rN" (binz with a
    count guard): END is the linked address just after a run of stqd, and the jump lands on any
    store of the run. Every one of those stores needs a native entry."""
    if len(code) < 32:
        return set()
    preferred_origin = struct.unpack_from(">I", code, 28)[0] & 0x3ffff if origin is None else origin
    by_addr = {ins.addr: ins for ins in insns}
    targets = set()
    for index, ins in enumerate(insns):
        if ins.mnemonic not in {"bi", "biz", "binz"}:
            continue
        reg = ins.operands.split(",")[-1].strip()
        for prev in reversed(insns[max(0, index - 8):index]):
            parts = [p.strip() for p in prev.operands.split(",")]
            if parts[0] != reg:
                continue
            if prev.mnemonic == "sf" and parts[2] == reg:
                continue  # rN = rN - rCount: the jump goes back from END
            if prev.mnemonic == "ila":
                end = base + int(parts[1], 0) - preferred_origin
                run = []
                while (end - 4 * (len(run) + 1)) in by_addr and by_addr[end - 4 * (len(run) + 1)].mnemonic == "stqd":
                    run.append(end - 4 * (len(run) + 1))
                if end % 4 == 0 and base + 0x20 <= end <= base + len(code) and len(run) >= 2:
                    targets.add(end)
                    targets.update(run)
            break
    return targets


def relocated_pointer_targets(code, base, insns):
    """Local functions whose run-time address a relocatable job computes and hands out as a pointer.

    The Run's jobs find their load delta with "ila $K, LINK; brsl $B, NEXT; sf $D, $K, $B", then make
    pointers with "ila $V, ADDR; ...; a $P, $V, $D". Its job 0x1565F80 passes its function at +0x30
    (ADDR 0xB0) that way and the job manager calls it ("Missing native SPU code in image 1 at 0x04630")."""
    by_addr = {ins.addr: ins for ins in insns}
    deltas = {}
    for ins in insns:
        if ins.mnemonic != "brsl":
            continue
        parts = [p.strip() for p in ins.operands.split(",")]
        if int(parts[1], 0) != ins.addr + 4:
            continue
        link_ins = by_addr.get(ins.addr - 4)
        if not link_ins or link_ins.mnemonic != "ila":
            continue
        link_reg, link = [p.strip() for p in link_ins.operands.split(",")]
        for later in insns[insns.index(ins) + 1:insns.index(ins) + 16]:
            ops = [p.strip() for p in later.operands.split(",")]
            if later.mnemonic == "sf" and ops[1:] == [link_reg, parts[0]]:
                deltas[ops[0]] = ins.addr + 4 - int(link, 0)
                break
    if not deltas:
        return set()
    targets = set()
    for index, ins in enumerate(insns):
        if ins.mnemonic != "a":
            continue
        ops = [p.strip() for p in ins.operands.split(",")]
        for delta_reg, value_reg in ((ops[2], ops[1]), (ops[1], ops[2])):
            if delta_reg not in deltas:
                continue
            for prev in reversed(insns[max(0, index - 32):index]):
                written = prev.operands.split(",")[0].strip()
                if written != value_reg or prev.mnemonic.startswith(("st", "h", "wrch", "br", "bi", "nop", "lnop")):
                    continue
                if prev.mnemonic == "ila":
                    target = base + int(prev.operands.split(",")[1], 0) + deltas[delta_reg]
                    if target % 4 == 0 and base + 0x20 <= target < base + len(code):
                        targets.add(target)
                break
    return targets


def computed_entries(code, base, insns, origin=None):
    """Entries only a computed branch reaches: relative switch cases, ila'd branch targets
    (direct or through selb) and unrolled store runs. origin is the linked address of code[0]
    (the job header's word 7 unless given); pass base for code linked where it runs."""
    return (guarded_relative_switch_targets(code, base, insns, origin) | linked_branch_targets(code, base, insns, origin)
            | selected_linked_branch_targets(code, base, insns, origin) | unrolled_store_targets(code, base, insns, origin))


def overlay_candidates(offsets, align=128):
    """Group function indices by the low bits retained by an aligned load (128 bytes unless given)."""
    buckets = [[] for _ in range(align // 4)]
    for i, offset in enumerate(offsets):
        if offset < 0 or offset % 4 or (i and offset <= offsets[i - 1]):
            raise ValueError("Expected strictly increasing, word-aligned SPU function offsets.")
        buckets[(offset % align) // 4].append(i)
    if not offsets or len(offsets) > 65535:
        raise ValueError("Invalid SPU overlay function count.")
    ends = [0]
    indices = []
    for bucket in buckets:
        indices.extend(bucket)
        ends.append(len(indices))
    return ends, indices


def job_lookup_source(name, va, base, size, origin, entry_fn, rc_decl, bucket_ends, function_indices, hint=True, code=0x20,
                      align=128):
    """The host-side lookup appended to a lifted job (tools/job_lookup_hint.py rewrites built work trees).

    The scan tries each function of the pc's bucket in address order (each try checks the job header
    in local store) and takes the first match. Build 16 (hint=True): first try the load address of
    the last match on this SPU (ctx->spu_id & 7), with the same checks; a hit skips the scan.
    nfs_job_hint (apple/NativeSpu.c, NFS_JOB_HINT): 1 on (default), 0 off, 2 check (also scan, count differences).
    hint=False gives the lookup before Build 16, word for word.
    code: where the job's code starts (0x30 for newer_jobs); the 128-byte check starts there.
    align: the load alignment the buckets assume (overlay_candidates); 16 for FMOD plugins."""
    # A fixed image may have an unaligned origin. Relocatable images load at multiples of 128.
    load_residue = (origin or 0) % align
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
    unsigned bucket = ((pc - {load_residue}u) & {align - 1}u) / 4;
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
    unsigned bucket = ((pc - {load_residue}u) & {align - 1}u) / 4;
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
    jobs = jobs_for(slug, elf)
    plugins = fmod_plugins(elf) if slug in FMOD_PLUGIN_TITLES else []
    blobs = code_tables(elf, slug)
    for i, job in enumerate(jobs + plugins + blobs):
        offset, origin, size, entry = job[:4]
        # Retain the name of the initial target across incremental builds.
        if i < len(jobs):
            name = slug+"_job" + (str(i) if i else "")
        elif i < len(jobs) + len(plugins):
            name = f"{slug}_fmod{i - len(jobs)}"
        else:
            name = f"{slug}_code{i - len(jobs) - len(plugins)}"
        dest = work/"title-spu"/name
        dest.mkdir(exist_ok=True)
        code = elf[offset:offset+size]
        base = origin or 0
        first = base + (job[4] if len(job) > 4 else code_start(elf, offset))
        check = job[5] if len(job) > 5 else first - base
        if slug in RELATIVE_SWITCH_TITLES and len(job) <= 5 and any(
                code[a:a + 16] == bytes(16) for a in range(check & ~15, min(check + 128, entry), 16)):
            # The job manager job (Rivals: job 0) keeps a table of service pointers between its header
            # and its entry, zero in the ELF and filled in at run time. Checking those bytes made the
            # lookup miss once the table was filled (Rivals: "Missing native SPU code at 0x2b0",
            # reached through the table). Check from the entry instead.
            check = entry & ~15
        align = job[6] if len(job) > 6 else SMALL_ALIGN_TITLES.get(slug, 128)
        va = guest_address(elf, offset, size)
        detected, _ = detect_functions(code, base_override=base, raw=True, verbose=False)
        insns = disassemble_spu(code,base)
        starts = sorted({first,base+entry,*(a for a,_ in detected if first <= a < base+size)})
        candidates = (set(starts) | switch_targets(code, base, insns) | absolute_switch_targets(code, base, insns)
                      | {a for a in unrolled_store_targets(code, base, insns) | linked_branch_targets(code, base, insns)
                         if first <= a < base + size})
        if slug in RELATIVE_SWITCH_TITLES:
            candidates |= {a for a in guarded_relative_switch_targets(code, base, insns)
                           | absolute_switch_targets(code, base, insns, window=48, need_ila=True)
                           | selected_linked_branch_targets(code, base, insns) if first <= a < base + size}
        if slug in POINTER_ENTRY_TITLES:
            candidates |= {a for a in relocated_pointer_targets(code, base, insns) if first <= a < base + size}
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
        for old, new in JOB_SOURCE_FIXES.get(slug, {}).get(offset, ()):
            if src.count(old) != 1:
                raise SystemExit(f"{name}: source fix does not match exactly once ({src.count(old)})")
            src = '#include <stdio.h>\n#include <stdlib.h>\n' + src.replace(old, new)
        selected = offset in CACHED_JOB_OFFSETS.get(slug, ())
        if selected:
            cached_sources[name] = src
        sel = "nfs_snd_rc_select" if offset in SND_RC_OFFSETS.get(slug, ()) else "spu_rc_select"
        entry_fn = f"{sel}(entry->func)" if selected else "entry->func"
        rc_decl = f"extern spu_lifted_fn {sel}(spu_lifted_fn);\n" if selected else ""
        bucket_ends, function_indices = overlay_candidates([fn.start_addr - base for fn in lifter.functions], align)
        src += job_lookup_source(name, va, base, size, origin, entry_fn, rc_decl, bucket_ends, function_indices,
                                 code=check, align=align)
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
