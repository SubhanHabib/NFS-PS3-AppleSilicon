"""Lift all executable PT_LOAD segments of an SPU image at their original addresses."""
import json
import re
import shutil
import struct
import subprocess
import sys
import tempfile
from pathlib import Path

from lift_overlays import RELATIVE_SWITCH_TITLES  # these titles also get computed_entries


def register_dma_regions(work, images, registry):
    """Recognize an embedded SPU ELF when a resident job DMA-loads its code."""
    from find_spu_functions import parse_elf
    from lift_overlays import guest_address

    ppu = (work / "EBOOT.elf").read_bytes()
    source = registry.read_text()
    for image in sorted(images.glob("*.elf")):
        blob = image.read_bytes()
        offset = int(image.stem.rsplit("_at_", 1)[1], 16)
        if ppu[offset:offset + len(blob)] != blob:
            raise ValueError(f"Embedded SPU ELF offset changed for {image.name}.")
        anchor = re.search(rf"spu_begin_image\((\d+)\); {re.escape(image.stem)}_spu_recomp_register\(\);", source)
        if not anchor:
            raise ValueError(f"Missing native image ID for {image.name}.")
        calls = []
        for segment in parse_elf(blob)["phs"]:
            length = segment["filesz"]
            if segment["type"] == 1 and segment["flags"] & 1 and length:
                ea = guest_address(ppu, offset + segment["off"], length)
                calls.append(f"    spu_overlay_register_region(0x{ea:x}u, 0x{length:x}u, {anchor[1]});")
        source = source[:anchor.end()] + "\n" + "\n".join(calls) + source[anchor.end():]
    registry.write_text("extern void spu_overlay_register_region(unsigned, unsigned, int);\n" + source)


# Titles whose SPU tasks reach functions only through pointers or computed
# addresses. Older titles keep their lifted code as it was.
INDIRECT_ENTRY_TITLES = {"shift", "mostwanted", "rivals", "hotpursuit", "therun"}
PADDING = {"nop", "lnop"}
EXITS = {"bi", "br", "bra"}


def follows_exit(addr, by_addr):
    """True when the code before addr ends with a return or an unconditional
    branch (allowing nop padding), so nothing falls through into addr."""
    before = addr - 4
    while before in by_addr and by_addr[before].mnemonic in PADDING:
        before -= 4
    return before in by_addr and by_addr[before].mnemonic in EXITS


def indirect_entries(by_addr):
    """Code nothing falls into: the first instruction after an exit.

    Code there starts a function or is a branch target, and branch targets are
    seeded already. The rest is reached through a pointer or a computed
    address. The SDK seeds pointer tables of three or more entries only, but
    Shift's queue task (image 33) calls 0x11370, 0x3258 and 0x3268 through
    single words in its data and 0x18F90 through read-only data in its code.
    Without them the task stopped at 0x11370 and never filled its SPURS queue.
    A seed that is never reached costs only code size."""
    return {a for a, ins in by_addr.items() if ins.mnemonic not in PADDING and follows_exit(a, by_addr)}


def image_computed_entries(data, headers):
    """computed_entries for each executable segment of an SPU image. Image code is linked where
    it runs, so an ila'd address is the target itself. Hot Pursuit's image 1 clears its BSS by
    jumping into an unrolled store run (0x11c) that nothing else reaches."""
    from lift_overlays import computed_entries
    from spu_disasm import disassemble_spu
    targets = set()
    for ph in headers:
        code = data[ph["off"]:ph["off"] + ph["filesz"]]
        targets |= computed_entries(code, ph["vaddr"], disassemble_spu(code, ph["vaddr"]), origin=ph["vaddr"])
    return targets


def lift(work, sdk, slug):
    sys.path.insert(0, str(sdk / "tools"))
    from find_spu_functions import parse_elf, detect_functions
    from spu_disasm import disassemble_spu
    from build_spu_workloads import debase_includes

    images = work / "named-spu"
    images.mkdir(exist_ok=True)
    native = work / "title-spu"
    native.mkdir(exist_ok=True)
    extra = {}   # image -> indirect entries for the SDK's own lift
    for path in sorted((work / "images").glob("*.elf")):
        image = images / (slug + "_" + path.name)
        shutil.copyfile(path, image)
        data = path.read_bytes()
        headers = sorted((ph for ph in parse_elf(data)["phs"] if ph["type"] == 1 and ph["flags"] & 1 and ph["filesz"]), key=lambda ph: ph["vaddr"])
        receive_event = struct.pack(">I", 0x110)
        if len(headers) < 2 and not any(
            any(data[i:i+4] == receive_event for i in range(ph["off"], ph["off"] + ph["filesz"] - 3, 4))
            for ph in headers
        ):
            # build_spu_workloads lifts these whole images. Hand it the
            # functions that only a pointer or computed address reaches.
            if slug in INDIRECT_ENTRY_TITLES:
                targets = indirect_entries({ins.addr: ins for ph in headers
                                            for ins in disassemble_spu(data[ph["off"]:ph["off"] + ph["filesz"]], ph["vaddr"])})
                if slug in RELATIVE_SWITCH_TITLES:
                    targets |= image_computed_entries(data, headers)
                if targets:
                    extra[image.stem] = ",".join(f"0x{a:x}" for a in sorted(targets))
            continue
        begin = headers[0]["vaddr"]
        end = max(ph["vaddr"] + ph["filesz"] for ph in headers)
        if end > 0x40000:
            raise ValueError("SPU executable extends beyond local store.")
        code = bytearray(end - begin)
        limits = []
        for ph in headers:
            start, length = ph["vaddr"], ph["filesz"]
            if limits and start < limits[-1][1]:
                raise ValueError("Overlapping executable segments require overlay-specific lifting.")
            code[start-begin:start-begin+length] = data[ph["off"]:ph["off"]+length]
            limits.append((start,start+length))
        # Preserve original symbols, entry and data segments for function detection.
        # The merged text here exists only for analysis. Register the original ELF fingerprint.
        analysed = bytearray(data)
        ph_table, ph_size, ph_count = struct.unpack_from(">I",data,28)[0], *struct.unpack_from(">HH",data,42)
        for i in range(ph_count):
            off = ph_table + i*ph_size
            if struct.unpack_from(">I",data,off)[0] == 1 and struct.unpack_from(">I",data,off+24)[0] & 1:
                struct.pack_into(">8I",analysed,off,1,len(data),begin,begin,len(code),len(code),5,4)
                break
        bounds, _ = detect_functions(analysed + code, verbose=False)
        listings = {lo: disassemble_spu(code[lo-begin:hi-begin], lo) for lo, hi in limits}
        pointers = set()
        if slug in INDIRECT_ENTRY_TITLES:
            pointers = indirect_entries({ins.addr: ins for listing in listings.values() for ins in listing})
        if slug in RELATIVE_SWITCH_TITLES:
            pointers |= image_computed_entries(data, headers)
        bounded = []
        for lo, hi in limits:
            # Jobs can return to the resident image through a saved guest link
            # even when its original C call frame is no longer active.
            instructions = listings[lo]
            continuations = {ins.addr + 4 for ins in instructions
                             if ins.mnemonic in {"bisl", "bisled", "brsl", "brasl"} and ins.addr + 4 < hi}
            # The LV2 receive_event service resumes the same SPU at stop+4.
            # Split at the stop as well so its published PC is unambiguous.
            for ins in instructions:
                if ins.raw == 0x110:
                    continuations.add(ins.addr)
                    if ins.addr + 4 < hi:
                        continuations.add(ins.addr + 4)
            seeds = sorted({lo, *continuations, *(a for a,b in bounds if lo <= a < hi),
                            *(a for a in pointers if lo <= a < hi)})
            for a,b in zip(seeds, seeds[1:] + [hi]):
                bounded.append(dict(start=a,end=b))
        dest = native / image.stem
        dest.mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(dir=work) as tmp:
            raw = Path(tmp)/"code.bin"; raw.write_bytes(code)
            funcs = Path(tmp)/"ranges.json"; funcs.write_text(json.dumps(bounded))
            subprocess.run([sys.executable, sdk/"tools/spu_lifter.py", raw, "--functions", funcs, "--base", str(begin),
                            "--symbol-prefix",image.stem+"_", "-o",dest],check=True)
        debase_includes(str(dest/"spu_recomp.h"))
        debase_includes(str(dest/"spu_recomp.c"))
    if any(images.glob("*.elf")):
        subprocess.run([sys.executable, "-B", sdk/"tools/build_spu_workloads.py", "--images",images,
                        "--lifted",native, "--out",native/"spu_workloads.c", "--title",slug,
                        "--register-fn",slug+"_spu_register",
                        *(arg for stem in sorted(extra) for arg in ("--extra-funcs", f"{stem}={extra[stem]}"))],
                       check=True)
        register_dma_regions(work, images, native/"spu_workloads.c")
    else:
        (native/"spu_workloads.c").write_text(f"void {slug}_spu_register(void) {{}}\n")
