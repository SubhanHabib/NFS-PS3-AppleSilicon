"""Lift all executable PT_LOAD segments of an SPU image at their original addresses."""
import json
import re
import shutil
import struct
import subprocess
import sys
import tempfile
from pathlib import Path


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


def lift(work, sdk, slug):
    sys.path.insert(0, str(sdk / "tools"))
    from find_spu_functions import parse_elf, detect_functions
    from spu_disasm import disassemble_spu
    from build_spu_workloads import debase_includes

    images = work / "named-spu"
    images.mkdir(exist_ok=True)
    native = work / "title-spu"
    native.mkdir(exist_ok=True)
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
        bounded = []
        for lo, hi in limits:
            # Jobs can return to the resident image through a saved guest link
            # even when its original C call frame is no longer active.
            instructions = disassemble_spu(code[lo-begin:hi-begin], lo)
            continuations = {ins.addr + 4 for ins in instructions
                             if ins.mnemonic in {"bisl", "bisled", "brsl", "brasl"} and ins.addr + 4 < hi}
            # The LV2 receive_event service resumes the same SPU at stop+4.
            # Split at the stop as well so its published PC is unambiguous.
            for ins in instructions:
                if ins.raw == 0x110:
                    continuations.add(ins.addr)
                    if ins.addr + 4 < hi:
                        continuations.add(ins.addr + 4)
            seeds = sorted({lo, *continuations, *(a for a,b in bounds if lo <= a < hi)})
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
                        "--register-fn",slug+"_spu_register"],check=True)
        register_dma_regions(work, images, native/"spu_workloads.c")
    else:
        (native/"spu_workloads.c").write_text(f"void {slug}_spu_register(void) {{}}\n")
