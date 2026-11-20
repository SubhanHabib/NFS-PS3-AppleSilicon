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
    source = source.replace(toc_window, "v0 <= t < v1 + 0x8000 and (t & 3) == 0")
    source = source.replace(select, "lifter.toc_base = 0")
    source = source.replace(dispatch, f'f"    vm_write64(ctx->gpr[1] + ({slot}), ctx->gpr[2]); " ' + dispatch)
    with tempfile.TemporaryDirectory(dir=work) as tmp:
        path = Path(tmp) / "ppu_lifter.py"
        path.write_text(source)
        env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1", PYTHONPATH=str(sdk_tools))
        subprocess.run([sys.executable, path, elf, "--functions", work / "functions.json",
                        "--hle-stubs", imports, "--jobs", str(jobs), *limit, "-o", Path(tmp) / "ppu"],
                       check=True, cwd=work, env=env)
        emitted = Path(tmp) / "ppu"
        target = work / "ppu"
        target.mkdir(exist_ok=True)
        names = {file.name for file in emitted.iterdir()}
        for file in emitted.iterdir():
            os.replace(file, target / file.name)
        # Only remove generated siblings once every chunk has been written.
        for file in target.glob("ppu_recomp_*.cpp"):
            if file.name not in names:
                file.unlink()



if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("work", type=Path)
    parser.add_argument("sdk", type=Path)
    parser.add_argument("elf", type=Path)
    parser.add_argument("--jobs", type=int, default=3)
    args = parser.parse_args()
    lift(args.work.resolve(), args.sdk.resolve(), args.elf.resolve(), args.jobs)
