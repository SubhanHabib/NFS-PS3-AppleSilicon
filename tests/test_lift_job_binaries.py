from pathlib import Path
import os
import struct
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from lift_job_binaries import add_registration, find_job_binaries, fingerprint, lift_job_binaries  # noqa: E402

ILA = [0x42000002 | (n << 7) for n in (1, 2, 3, 4)]
NOP, BI_LR = 0x40200000, 0x35000000
BRSL_PLUS_3 = 0x33000000 | (3 << 7)   # brsl $0, .+12


def words(*values):
    return struct.pack(f">{len(values)}I", *values)


def elf_with(segment, va=0x10000):
    """A big-endian ELF64 with one executable PT_LOAD at file offset 0x80."""
    header = bytearray(0x80)
    header[:4] = b"\x7fELF"
    struct.pack_into(">Q", header, 32, 0x40)
    struct.pack_into(">HH", header, 54, 56, 1)
    struct.pack_into(">II6Q", header, 0x40, 1, 5, 0x80, va + 0x80, va + 0x80, len(segment), len(segment), 0x10000)
    return bytes(header) + segment


def job(code, gap):
    body = words(*ILA, *code)
    return body + bytes(gap - len(body))


def spu_image():
    """An SPU ELF whose code, loaded at 0x80, starts with the job signature."""
    header = bytearray(0x80)
    header[:7] = b"\x7fELF\x01\x02\x01"
    struct.pack_into(">HHIIII", header, 16, 2, 23, 1, 0x80, 0x34, 0)
    struct.pack_into(">HHHHHH", header, 40, 0x34, 32, 1, 0, 0, 0)
    struct.pack_into(">8I", header, 0x34, 1, 0x80, 0x80, 0x80, 0x80, 0x80, 5, 0x80)
    return bytes(header) + job([BI_LR], 0x80)


class FindTests(unittest.TestCase):
    def test_finds_sizes_and_skips_ea_descriptors_and_images(self):
        first = job([NOP, BRSL_PLUS_3, BI_LR, NOP, BI_LR], 0x100)     # 0x24 bytes -> 0x30
        ea = words(*ILA, 0x30, 0x100, 0, 0x80000080) + bytes(0x60)  # EA job: a boundary, not a result
        second = job([BI_LR] * 9, 0x80)                              # 0x34 bytes -> 0x40, ends at the image
        loose = bytes(0x40) + words(*ILA, NOP, NOP, NOP, NOP) + bytes(0x20)  # not 128-aligned
        elf = elf_with(loose + first + ea + second + spu_image())
        self.assertEqual(find_job_binaries(elf), [(0x100, 0x30, 0x10100), (0x280, 0x40, 0x10280)])

    def test_fingerprint_uses_the_runtime_basis(self):
        # The runtime's basis, not FNV's (lift_job_binaries.RUNTIME_FNV_BASIS).
        self.assertEqual(fingerprint(b""), 1469598103934665603)
        self.assertEqual(fingerprint(b"a"), 0x44BD8AD473CD9906)
        self.assertEqual(fingerprint(b"foobar"), 0x88FAD7C0A8FF07F2)


class RegistrationTests(unittest.TestCase):
    GENERATED = ('#include "spu_workload.h"\n\nextern void spu_begin_image(int image_id);\n\n'
                 'void shift_spu_register(void)\n{\n    spu_begin_image(1);\n}\n')

    def compile(self, tmp, path):
        (tmp / "spu_workload.h").write_text(
            "#include <stdint.h>\ntypedef struct spu_context spu_context;\n"
            "typedef void (*spu_lifted_entry_fn)(spu_context*);\n"
            "void spu_workload_register_img(uint64_t, spu_lifted_entry_fn, int, const char*);\n")
        subprocess.run(["cc", "-std=c11", "-Wall", "-Werror", "-c", "-I", tmp, path, "-o", tmp / "out.o"], check=True)

    def test_jobs_register_after_the_images(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            path = tmp / "spu_workloads.c"
            path.write_text(self.GENERATED)
            add_registration(path, "shift", [("shift_jq0", 0x1234, 0x1476C80), ("shift_jq1", 0xABCDEF, 0x1476D00)])
            text = path.read_text()
            self.assertIn("extern void shift_jq1_spu_func_00000000(spu_context*);", text)
            self.assertIn("    spu_begin_image(201); shift_jq1_spu_recomp_register();", text)
            self.assertIn('spu_workload_register_img(0x0000000000ABCDEFULL, shift_jq1_spu_func_00000000, 201, '
                          '"shift_jq1_at_01476D00");', text)
            self.assertLess(text.index("spu_begin_image(200)"), text.index("spu_begin_image(1);"))
            self.compile(tmp, path)

    def test_title_with_no_spu_images(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            path = tmp / "spu_workloads.c"
            path.write_text("void shift_spu_register(void) {}\n")
            add_registration(path, "shift", [("shift_jq0", 1, 0x10000)])
            self.assertIn("spu_begin_image(200); shift_jq0_spu_recomp_register();", path.read_text())
            self.compile(tmp, path)


class PatchTests(unittest.TestCase):
    def test_patches_only_the_job_it_names(self):
        import lift_job_binaries as tool
        code = words(*ILA, 0x4118001C, BI_LR)
        other = words(*ILA, 0x4118001D, BI_LR)
        saved = dict(tool.CODE_PATCHES)
        try:
            tool.CODE_PATCHES[fingerprint(code)] = [(0x10, 0x4118001C, 0x4120001C)]
            self.assertEqual(tool.patched(code), words(*ILA, 0x4120001C, BI_LR))
            self.assertEqual(tool.patched(other), other)
            tool.CODE_PATCHES[fingerprint(other)] = [(0x10, 0x4118001C, 0x4120001C)]
            with self.assertRaises(ValueError):
                tool.patched(other)
        finally:
            tool.CODE_PATCHES.clear()
            tool.CODE_PATCHES.update(saved)

    def test_shift_animation_check_asks_for_the_runtime_window(self):
        import lift_job_binaries as tool
        ((offset, old, new),) = tool.CODE_PATCHES[0xAA52BCB1A905D128]
        # ilhu: opcode 0x082, imm16 at bit 7, rt in the low 7 bits.
        self.assertEqual((old & 0x7F, (old >> 7) & 0xFFFF), (28, 0x3000))
        self.assertEqual((new & 0x7F, (new >> 7) & 0xFFFF), (28, 0x4000))
        self.assertEqual(old & 0xFF800000, 0x41000000)
        self.assertEqual(new & 0xFF800000, 0x41000000)
        self.assertEqual(offset, 0xB030)
        # The window the patched check asks for: every allocation starts with 0x4.
        sdk = os.environ.get("PS3RECOMP_DIR")
        if sdk:
            source = (Path(sdk) / "runtime/syscalls/sys_memory.c").read_text()
            self.assertIn("#define SYS_MEM_ALLOC_BASE  0x40000000u", source)
            self.assertIn("#define SYS_MEM_ALLOC_END   0x50000000u", source)


@unittest.skipUnless(os.environ.get("PS3RECOMP_DIR"), "set PS3RECOMP_DIR to lift")
class LiftTests(unittest.TestCase):
    def test_lifts_each_job_from_local_store_zero(self):
        sdk = Path(os.environ["PS3RECOMP_DIR"])
        sys.path.insert(0, str(sdk / "tools"))
        from lift_job_binaries import function_starts
        body = [NOP, BRSL_PLUS_3, BI_LR, NOP, BI_LR]
        code = words(*ILA, *body) + bytes(12)   # 0x24 bytes, padded to 0x30
        self.assertTrue({0, 0x18} <= set(function_starts(code)))
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            (work / "title-spu").mkdir()
            (work / "title-spu/spu_workloads.c").write_text(RegistrationTests.GENERATED)
            (work / "EBOOT.elf").write_bytes(elf_with(job(body, 0x80) + job([BI_LR], 0x80)))
            self.assertEqual(lift_job_binaries(work, sdk, "rivals"), [])
            jobs = lift_job_binaries(work, sdk, "shift")
            self.assertEqual([name for name, _, _ in jobs], ["shift_jq0", "shift_jq1"])
            self.assertEqual(jobs[0][1], fingerprint(code))
            source = (work / "title-spu/shift_jq0/spu_recomp.c").read_text()
            self.assertIn("shift_jq0_spu_func_00000000", source)
            self.assertIn("shift_jq0_spu_recomp_register", source)
            self.assertIn("shift_jq1_at_00010100", (work / "title-spu/spu_workloads.c").read_text())


if __name__ == "__main__":
    unittest.main()
