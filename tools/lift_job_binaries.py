"""Lift the SPURS job binaries a title keeps whole in its PPU executable.

Shift pushes its jobs through job queues (apple/JobQueue.c). Each job binary
sits 128-byte aligned in the executable segment and starts with four ILA r2
words, like the EA descriptors in lift_overlays.py but without their header.
The runtime copies a pushed binary to local store 0 and runs it from there
(spu_workload_dispatch_job), keyed by an FNV-1a-64 fingerprint of its bytes.

The game gives each job's size in its descriptor. A binary's size here is its
bytes up to the next binary or embedded SPU ELF, without trailing zeros, in
16-byte steps. That matched all five sizes Shift stores next to their binaries
(Shift has 19 binaries and 42 SPU ELFs). A wrong size shows as
"[spurs-job] dispatch MISS ... size=..." in the log.

Most Wanted's 39 binaries are found the same way, but 15 carry a trailer (a
build path) after the code, so their stored sizes would be needed first.
"""
import json
import struct
import subprocess
import sys
import tempfile
from pathlib import Path

JOB_BINARY_TITLES = {"shift"}
# SPU images take ids from 1 and the taskset policy 100.
FIRST_IMAGE_ID = 200
LOCAL_STORE = 0x40000


def executable_segments(elf):
    """Yield (file offset, size, address) of each executable PT_LOAD segment."""
    table = struct.unpack_from(">Q", elf, 32)[0]
    stride, count = struct.unpack_from(">HH", elf, 54)
    for i in range(count):
        kind, flags, offset, va, _, size, _, _ = struct.unpack_from(">II6Q", elf, table + i * stride)
        if kind == 1 and flags & 1 and size:
            yield offset, size, va


def signature(elf, offset):
    """0 for no job, 1 for a job binary, 2 for an EA job descriptor."""
    words = struct.unpack_from(">8I", elf, offset)
    # Bit 24 belongs to the ILA immediate, as in lift_overlays.sized_jobs.
    if not all((w & 0xfe00007f) == 0x42000002 for w in words[:4]):
        return 0
    # EA jobs carry a header ending in 0x80000080. lift_overlays lifts those.
    return 2 if words[7] == 0x80000080 else 1


def spu_images(elf, start, end):
    """Yield (start, end) of each SPU ELF embedded between two file offsets.

    Their code starts with the same four ILA words, but it loads at its own
    address and runs as an SPU image, which lift_spu_segments handles."""
    p = elf.find(b"\x7fELF\x01\x02", start, end)
    while p >= 0:
        if p % 16 == 0 and struct.unpack_from(">H", elf, p + 18)[0] == 23:   # EM_SPU
            phoff, shoff = struct.unpack_from(">II", elf, p + 28)
            phsize, phnum, shsize, shnum = struct.unpack_from(">HHHH", elf, p + 42)
            # Each program header's p_offset + p_filesz.
            extent = max([shoff + shsize * shnum] + [
                sum(struct.unpack_from(">I8xI", elf, p + phoff + i * phsize + 4)) for i in range(phnum)])
            yield p, p + extent
        p = elf.find(b"\x7fELF\x01\x02", p + 4, end)


def find_job_binaries(elf):
    """Return (file offset, size, guest address) of every job binary."""
    found = []
    for offset, size, va in executable_segments(elf):
        images = list(spu_images(elf, offset, offset + size))
        first = offset + (-va % 128)
        hits = [(o, kind) for o in range(first, offset + size - 31, 128)
                if not any(a <= o < b for a, b in images) and (kind := signature(elf, o))]
        # A binary ends at the next binary, EA descriptor or SPU image.
        edges = sorted({o for o, _ in hits} | {a for a, _ in images} | {offset + size})
        for o, kind in hits:
            end = next(e for e in edges if e > o)
            length = (len(elf[o:end].rstrip(b"\0")) + 15) // 16 * 16
            if kind == 1 and length < LOCAL_STORE:
                found.append((o, length, va + o - offset))
    return found


# The runtime's offset basis (spu_workload_fingerprint, and the SDK's build_spu_workloads.py)
# is 1469598103934665603, one digit short of FNV's 14695981039346656037. Jobs only
# match with the runtime's value: Build 24 registered Shift's with FNV's and every push missed.
RUNTIME_FNV_BASIS = 1469598103934665603


def fingerprint(data):
    """FNV-1a-64 with the runtime's offset basis, as spu_workload_fingerprint."""
    h = RUNTIME_FNV_BASIS
    for byte in data:
        h = ((h ^ byte) * 0x100000001B3) & 0xFFFFFFFFFFFFFFFF
    return h


def function_starts(code):
    from find_spu_functions import detect_functions
    from spu_disasm import disassemble_spu
    from lift_overlays import switch_targets

    detected, _ = detect_functions(code, base_override=0, raw=True, verbose=False)
    insns = disassemble_spu(code, 0)
    starts = {0, *(a for a, _ in detected if 0 <= a < len(code))} | switch_targets(code, 0, insns)
    # Each call's return address is a place native code can come back to.
    starts |= {ins.addr + 4 for ins in insns
               if ins.mnemonic in {"brsl", "brasl", "bisl", "bisled"} and ins.addr + 4 < len(code)}
    return sorted(starts)


def registration(slug, jobs):
    """Lines declaring and registering each lifted job, for spu_workloads.c."""
    externs, calls = [], []
    for k, (name, fp, va) in enumerate(jobs):
        image = FIRST_IMAGE_ID + k
        externs += [f"extern void {name}_spu_func_00000000(spu_context*);",
                    f"extern void {name}_spu_recomp_register(void);"]
        calls += [f"    spu_begin_image({image}); {name}_spu_recomp_register();",
                  f'    spu_workload_register_img(0x{fp:016X}ULL, {name}_spu_func_00000000, {image}, "{name}_at_{va:08X}");']
    return externs, calls


def add_registration(path, slug, jobs):
    text = path.read_text()
    empty = f"void {slug}_spu_register(void) {{}}\n"
    if text == empty:
        text = (f'#include "spu_workload.h"\n\nextern void spu_begin_image(int image_id);\n\n'
                f"void {slug}_spu_register(void)\n{{\n}}\n")
    anchor = f"void {slug}_spu_register(void)\n{{"
    if text.count(anchor) != 1:
        raise ValueError("Missing title's SPU register function.")
    externs, calls = registration(slug, jobs)
    text = text.replace(anchor, "\n".join(["/* SPURS job binaries (tools/lift_job_binaries.py) */", *externs, "", anchor, *calls]))
    path.write_text(text)


def lift_job_binaries(work, sdk, slug):
    """Lift each job binary into title-spu/<slug>_jq<k> and register it."""
    if slug not in JOB_BINARY_TITLES:
        return []
    from build_spu_workloads import debase_includes

    elf = (work / "EBOOT.elf").read_bytes()
    jobs = []
    for k, (offset, size, va) in enumerate(find_job_binaries(elf)):
        # Names avoid "_job", which tools/job_lookup_hint.py reserves for EA jobs.
        name = f"{slug}_jq{k}"
        code = elf[offset:offset + size]
        starts = function_starts(code)
        dest = work / "title-spu" / name
        dest.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=work) as tmp:
            raw = Path(tmp) / "code.bin"
            raw.write_bytes(code)
            funcs = Path(tmp) / "ranges.json"
            funcs.write_text(json.dumps([dict(start=a, end=b) for a, b in zip(starts, starts[1:] + [size])]))
            subprocess.run([sys.executable, sdk / "tools/spu_lifter.py", raw, "--functions", funcs, "--base", "0",
                            "--symbol-prefix", name + "_", "-o", dest], check=True, stdout=subprocess.DEVNULL)
        for path in (dest / "spu_recomp.h", dest / "spu_recomp.c"):
            debase_includes(str(path))
        jobs.append((name, fingerprint(code), va))
    if jobs:
        add_registration(work / "title-spu/spu_workloads.c", slug, jobs)
    return jobs


if __name__ == "__main__":
    elf = Path(sys.argv[1]).read_bytes()
    for offset, size, va in find_job_binaries(elf):
        print(f"0x{offset:08X} 0x{va:08X} 0x{size:05X} {fingerprint(elf[offset:offset + size]):016X}")
