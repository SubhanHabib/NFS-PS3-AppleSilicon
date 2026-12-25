"""Lift PPU code with the caller's actual ELFv1 table-of-contents save slot."""
import argparse
import json
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile


def saved_toc_slot(image, imports):
    table = struct.unpack_from(">Q", image, 32)[0]
    stride, count = struct.unpack_from(">HH", image, 54)
    segments = []
    for index in range(count):
        kind, flags, offset, address, _, size, _, _ = struct.unpack_from(">II6Q", image, table + stride * index)
        if kind == 1 and flags & 1:
            segments.append((address, address + size, offset))
    slots = set()
    for entry in imports:
        stub = int(str(entry["stub"]), 0)
        for low, high, offset in segments:
            if low <= stub and stub + 32 <= high:
                words = struct.unpack_from(">8I", image, offset + stub - low)
                # std r2,DS(r1) saves the caller's TOC before binding an import.
                saves = [word & 0xfffc for word in words if word & 0xffff0003 == 0xf8410000]
                if len(saves) != 1:
                    raise ValueError(f"Unrecognized TOC save in import stub at {stub:#x}.")
                slot = saves[0]
                slots.add(slot if slot < 0x8000 else slot - 0x10000)
                break
        else:
            raise ValueError(f"Import outside executable segments at {stub:#x}.")
    if not imports:
        return 0
    if len(slots) != 1:
        raise ValueError("Import stubs require different TOC save slots.")
    return slots.pop()


def executable_end(image):
    # Executable PT_LOADs on PS3 also contain rodata, packed assets and SPU programs.
    if image[:6] != b"\x7fELF\x02\x02":
        raise ValueError("Expected a big-endian 64-bit PPU ELF.")
    table = struct.unpack_from(">Q", image, 40)[0]
    stride, count = struct.unpack_from(">HH", image, 58)
    if not table or not count:
        return None
    if stride < 64 or table + stride * count > len(image):
        raise ValueError("Invalid PPU ELF section table.")
    ends = []
    for i in range(count):
        _, kind, flags, address, _, size = struct.unpack_from(">II4Q", image, table + i * stride)
        if kind == 1 and flags & 4 and size:
            ends.append(address + size)
    return max(ends, default=None)


def lr_inline_switch(instructions, read_u32, toc, low, high):
    """Recognize a bounds-checked table whose base was saved in the link register."""
    if len(instructions) < 10:
        return None
    cmp, guard, shift, mflr, load, extend, add, mtctr, jump = instructions[-9:]
    if [op.mnemonic for op in (cmp, guard, shift, mflr, load, extend, add, mtctr, jump)] != [
            "cmplwi", "bgt", "rldic", "mflr", "lwzx", "extsw", "add", "mtctr", "bctr"]:
        return None
    def regs(op):
        return [operand.strip() for operand in op.operands.split(",")]
    cmp_args, guard_args = regs(cmp), regs(guard)
    if len(cmp_args) == 2:
        cmp_args.insert(0, "cr0")
    if len(guard_args) == 1:
        guard_args.insert(0, "cr0")
    cc, index, limit = cmp_args
    scaled, source, amount, mask = regs(shift)
    value, left, right = regs(load)
    base = mflr.operands.strip()
    dest, a, b = regs(add)
    if (guard_args[0] != cc or source != index or (int(amount, 0), int(mask, 0)) != (2, 30)
            or {left, right} != {scaled, base} or regs(extend) != [value, value]
            or {a, b} != {base, value} or mtctr.operands.strip() != dest):
        return None
    table = jump.addr + 4
    count = int(limit, 0) + 1
    if not 2 <= count <= 256 or table + count * 4 > high or not toc:
        return None
    # The incoming LR belongs to the caller. A local TOC load followed by
    # mtlr must explicitly establish the address of this inline table.
    possible = toc if isinstance(toc, (list, tuple)) else [toc]
    register = None
    for op in reversed(instructions[:-9]):
        if op.mnemonic in {"bl", "blrl", "bctrl", "blr", "bctr"}:
            return None
        if register is None:
            if op.mnemonic == "mtlr":
                register = op.operands.strip()
            continue
        args = regs(op)
        if not args or args[0] != register or op.mnemonic.startswith(("st", "cmp")):
            continue
        if op.mnemonic != "lwz" or not args[1].endswith("(r2)"):
            return None
        offset = int(args[1][:-4], 0)
        if not any(read_u32(t + offset) == table for t in possible):
            return None
        cases = set()
        for i in range(count):
            value = read_u32(table + i * 4)
            if value is None:
                return None
            address = (table + value) & 0xffffffff
            if address & 3 or not low <= address < high or table <= address < table + count * 4:
                return None
            cases.add(address)
        return sorted(cases)
    return None


_READS_ONLY = ("st", "cmp", "b", "lf", "mt", "tw", "td", "dcb", "icb", "sync", "isync", "eieio")


def _defines(op, reg):
    """True when op writes GPR reg (stores, compares, branches and FPR loads only read it)."""
    args = [operand.strip() for operand in op.operands.split(",")]
    return bool(args) and args[0] == reg and not op.mnemonic.startswith(_READS_ONLY)


def _imm(text):
    try:
        return int(text, 0)
    except ValueError:
        return None


def inline_table_switch(instructions, read_u32, toc, low, high):
    """Recognize a relative switch table placed right after its bctr.

    SN emits `rldic rS,rX,2,30` (or rlwinm/rldicr), `lwzx rV,rB,rS`,
    `extsw rV,rV`, `add rD,rV,rB`, `mtctr rD`, `bctr`, and puts the table
    of offsets from rB right after the bctr. rB is built with `lis/addi`
    (often hoisted above a loop or the prologue), or loaded through r2 or
    a GOT register (`lwz r30,d(r2)` ... `lwz r11,d2(r30)`). The SDK only
    resolves bases loaded straight from the TOC, so the rest lifted as
    unresolved indirect calls. The base must resolve to the address right
    after the bctr, which is what makes the long backward scans safe.
    """
    jump = instructions[-1]
    if jump.mnemonic != "bctr" or len(instructions) < 8:
        return None
    tocs = [t for t in (toc if isinstance(toc, (list, tuple)) else [toc]) if t]
    def regs(op):
        return [operand.strip() for operand in op.operands.split(",")]
    def nearest(index, reg):
        for k in range(index - 1, -1, -1):
            if _defines(instructions[k], reg):
                return k, instructions[k]
        return None, None
    def resolve(index, reg, depth=0):
        """Possible 32-bit values of reg just before instructions[index]."""
        if reg == "r2":
            return set(tocs)
        if depth > 4:
            return set()
        k, op = nearest(index, reg)
        # A callee-saved restore from the frame belongs to an epilogue on
        # another path; the value the body uses was set further back.
        while op is not None and op.mnemonic in ("lwz", "ld") and regs(op)[-1].replace(" ", "").endswith("(r1)"):
            k, op = nearest(k, reg)
        if op is None:
            return set()
        args, m = regs(op), op.mnemonic
        if m in ("lis", "li") and len(args) == 2 and _imm(args[1]) is not None:
            value = _imm(args[1])
            return {((value & 0xffff) << 16 if m == "lis" else value) & 0xffffffff}
        if m in ("addi", "addis", "ori") and len(args) == 3 and _imm(args[2]) is not None:
            value = _imm(args[2])
            if m == "addis":
                value <<= 16
            if m != "ori" and args[1] == "r0":
                return {value & 0xffffffff}
            return {((v | value) if m == "ori" else (v + value)) & 0xffffffff
                    for v in resolve(k, args[1], depth + 1)}
        if m == "or" and len(args) == 3 and args[1] == args[2]:
            return resolve(k, args[1], depth + 1)
        if m == "rldicl" and len(args) == 4 and [_imm(x) for x in args[2:]] == [0, 32]:
            return resolve(k, args[1], depth + 1)
        if m in ("lwz", "ld") and len(args) == 2 and "(" in args[1]:
            disp = _imm(args[1].split("(")[0].strip())
            inner = args[1].split("(")[1].rstrip(")").strip()
            if disp is None or inner == "r1":
                return set()
            out = set()
            for v in resolve(k, inner, depth + 1):
                ea = (v + disp) & 0xffffffff
                if m == "ld":
                    if read_u32(ea) != 0:
                        continue
                    ea += 4
                word = read_u32(ea)
                if word is not None:
                    out.add(word)
            return out
        return set()
    table = jump.addr + 4
    k = len(instructions) - 2
    if instructions[k].mnemonic != "mtctr":
        return None
    k_add, add = nearest(k, instructions[k].operands.strip())
    if add is None or add.mnemonic != "add" or len(regs(add)) != 3:
        return None
    _, a, b = regs(add)
    for value, base in ((a, b), (b, a)):
        k_ext, ext = nearest(k_add, value)
        if ext is None or ext.mnemonic != "extsw":
            continue
        k_load, load = nearest(k_ext, regs(ext)[1])
        if load is None or load.mnemonic != "lwzx" or len(regs(load)) != 3:
            continue
        _, left, right = regs(load)
        if base not in (left, right):
            continue
        k_shift, shift = nearest(k_load, right if left == base else left)
        if shift is None:
            continue
        sargs = regs(shift)
        nums = [_imm(x) for x in sargs[2:]]
        mask_count = None
        if shift.mnemonic == "rldic" and len(nums) == 2 and nums[0] == 2 and nums[1] is not None and 30 <= nums[1] <= 60:
            mask_count = 1 << (62 - nums[1]) if nums[1] > 30 else None
        elif shift.mnemonic == "rldicr" and nums == [2, 61]:
            pass
        elif shift.mnemonic == "rlwinm" and len(nums) == 3 and nums[0] == 2 and nums[2] == 29 and nums[1] is not None:
            mask_count = 1 << (30 - nums[1]) if nums[1] > 0 else None
        else:
            continue
        if table not in resolve(k_load, base):
            continue
        # The raw index, through any zero-extension, carries the `cmplwi` bound.
        index, k_index = sargs[1], k_shift
        chain = {index}
        for _ in range(3):
            k_index, src = nearest(k_index, index)
            if src is None or src.mnemonic != "rldicl" or [_imm(x) for x in regs(src)[2:]] != [0, 32]:
                break
            index = regs(src)[1]
            chain.add(index)
        limit = None
        for op in reversed(instructions[:k_load]):
            if op.mnemonic == "cmplwi":
                cargs = regs(op)
                if cargs and cargs[0].startswith("cr"):
                    cargs = cargs[1:]
                if len(cargs) == 2 and cargs[0] in chain and _imm(cargs[1]) is not None:
                    limit = _imm(cargs[1])
                    break
        counts = [c for c in (None if limit is None else limit + 1, mask_count) if c]
        count = min(counts) if counts else 1024
        if count > 1024:
            count = 1024
        cases = []
        for i in range(count):
            cursor = table + i * 4
            ahead = [c for c in cases if c > table]
            if ahead and cursor >= min(ahead):
                break                       # the cases start where the table ends
            word = read_u32(cursor)
            if word is None:
                break
            offset = word - (1 << 32) if word & 0x80000000 else word
            address = (table + offset) & 0xffffffff
            if address & 3 or not low <= address < high or table <= address <= cursor:
                break
            cases.append(address)
        # A table ends at its first bad entry; the base check above already
        # proved this is the table, and a stale compare can over-count it.
        if len(cases) < 2:
            return None
        return sorted(set(cases))
    return None


def lower_override(mnemonic, operands):
    """C for one instruction where NFS replaces the SDK lowering, else None.

    ppu_scalar fixes scalar ops (FP single loads and stores, byte-reversed
    stores, ops the SDK leaves out). vmx_lanes fixes vector ops that read
    ctx->vr, which holds big-endian lanes, through host-order pointers
    (Rivals' collision tree walk among them).
    """
    import ppu_scalar
    import vmx_lanes
    text = ppu_scalar.lower(mnemonic, operands)
    return vmx_lanes.lower(mnemonic, operands) if text is None else text


_FIRST_DEF_SCAN = """        for _i, _l in enumerate(func.body_lines):
            _dm = re.match(r'\\s*ctx->gpr\\[(\\d+)\\] = ', _l)
            if _dm:
                _r = int(_dm.group(1))
                if _r not in _first_def:
                    _first_def[_r] = _i
"""


def count_every_definition(source):
    """Make the SDK's callee-save pairing see every redefinition of a register.

    The SDK pairs a single `std rN,X(r1)` with `ld rN,X(r1)` as a callee-save
    save/restore only if the store comes before rN is first redefined. Its
    first-definition scan only sees lines that START with `ctx->gpr[N] = `, so
    a redefinition inside a `{ ... ctx->gpr[N] = _r; ... }` block (addic,
    subfic) is missed. A spill of a live value then passes as the save, and
    the reload becomes rN's value at function entry. Rivals func_00A08150
    (`addic r29,r1,0x488`) spills its sorted-list end pointer r29 to 0x6A8
    around a call; the reload came back as the caller's r29, so the insertion
    sort ran through a garbage pointer (a binary search over 0xE8086382..,
    16-bit writes to NULL+0x6E and NULL+0x204) once the car drove.
    """
    if source.count(_FIRST_DEF_SCAN) != 1:
        raise ValueError("The SDK PPU callee-save pairing changed. Verify its first-definition scan.")
    return source.replace(_FIRST_DEF_SCAN, """        for _i, _l in enumerate(func.body_lines):
            for _r in (int(_x) for _x in re.findall(r'ctx->gpr\\[(\\d+)\\] = (?!=)', _l)):
                if _r not in _first_def:
                    _first_def[_r] = _i
""")


def lift(work, sdk, elf, jobs):
    imports = work / "imports.json"
    image = elf.read_bytes()
    slot = saved_toc_slot(image, json.loads(imports.read_text()))
    end = executable_end(image)
    bounds = json.loads((work / "functions.json").read_text())
    limit = ["--code-end", hex(end)] if end and any(int(row["end"], 0) > end for row in bounds) else []
    sdk_tools = sdk / "tools"
    source = (sdk_tools / "ppu_lifter.py").read_text()
    # A single observed OPD does not rule out linker glue which switches TOCs.
    # Preserve the actual DS displacement on each restore, including non-ABI loads.
    select = "lifter.toc_base = toc_candidates[0]"
    dispatch = 'f"    ps3_hle_call(0x{nid:08X}u, ctx); return;  /* import stub */"'
    # Linkers bias the TOC pointer by 0x8000. The entries it addresses can
    # still be in the load segment when the pointer itself lies beyond its end.
    toc_window = "v0 <= t < v1 and (t & 3) == 0"
    if any(source.count(anchor) != 1 for anchor in (select, dispatch, toc_window)):
        raise ValueError("The SDK PPU lifter changed. Verify its import and TOC lowering.")
    anchor = '        _dbg(all_insns[i].addr, "bctr found")'
    if source.count(anchor) != 1:
        raise ValueError("The SDK PPU jump-table discovery changed.")
    # Tables the SDK misses are filled in after its own pass, so every table
    # it already decodes keeps its case list.
    passes = "\n# ---------------------------------------------------------------------------\n# Parallel lifting"
    if source.count(passes) != 1:
        raise ValueError("The SDK PPU lifter layout changed.")
    source = source.replace(passes, """

_sdk_discover_jump_tables = discover_jump_tables


def discover_jump_tables(all_insns, read_u32, toc, text_lo, text_hi, func_starts=None):
    from lift_ppu import inline_table_switch
    tables = _sdk_discover_jump_tables(all_insns, read_u32, toc, text_lo, text_hi, func_starts=func_starts)
    for i, insn in enumerate(all_insns):
        if insn.mnemonic == "bctr" and insn.addr not in tables:
            cases = inline_table_switch(all_insns[max(0, i - 1024):i + 1], read_u32, toc, text_lo, text_hi)
            if cases:
                tables[insn.addr] = cases
    return tables


# NFS lowerings replace the SDK's for some ops: see lower_override.
_sdk_translate_op = PPULifter._translate_op


def _translate_op_nfs(self, insn, func):
    from lift_ppu import lower_override
    text = lower_override(insn.mnemonic, _parse_operands(insn.operands))
    return _sdk_translate_op(self, insn, func) if text is None else text


PPULifter._translate_op = _translate_op_nfs
""" + passes)
    source = count_every_definition(source)
    source = source.replace(anchor, """        from lift_ppu import lr_inline_switch
        anchored = lr_inline_switch(all_insns[max(0, i-64):i+1], read_u32, toc, text_lo, text_hi)
        if anchored:
            tables[all_insns[i].addr] = anchored
            continue
""" + anchor)
    source = source.replace(toc_window, "v0 <= t < v1 + 0x8000 and (t & 3) == 0")
    source = source.replace(select, "lifter.toc_base = 0")
    source = source.replace(dispatch, f'f"    vm_write64(ctx->gpr[1] + ({slot}), ctx->gpr[2]); " ' + dispatch)
    with tempfile.TemporaryDirectory(dir=work) as tmp:
        path = Path(tmp) / "ppu_lifter.py"
        path.write_text(source)
        env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1", PYTHONPATH=os.pathsep.join([str(Path(__file__).resolve().parent), str(sdk_tools)]))
        subprocess.run([sys.executable, path, elf, "--functions", work / "functions.json",
                        "--hle-stubs", imports, "--jobs", str(jobs), *limit, "-o", Path(tmp) / "ppu"],
                       check=True, cwd=work, env=env)
        emitted = Path(tmp) / "ppu"
        target = work / "ppu"
        target.mkdir(exist_ok=True)
        names = {file.name for file in emitted.iterdir()}
        for file in emitted.iterdir():
            destination = target / file.name
            if not destination.exists() or file.read_bytes() != destination.read_bytes():
                os.replace(file, destination)
        # Only remove generated siblings once every chunk has been written.
        for file in target.glob("ppu_recomp_*.cpp"):
            if file.name not in names:
                file.unlink()
        # Every chunk is now plain; gzipped copies kept to save disk (namespace_title.py) are stale.
        for file in target.glob("*.gz"):
            file.unlink()



if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("work", type=Path)
    parser.add_argument("sdk", type=Path)
    parser.add_argument("elf", type=Path)
    parser.add_argument("--jobs", type=int, default=3)
    args = parser.parse_args()
    lift(args.work.resolve(), args.sdk.resolve(), args.elf.resolve(), args.jobs)
