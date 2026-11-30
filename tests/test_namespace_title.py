from pathlib import Path
import gzip
import os
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from namespace_title import namespace  # noqa: E402

CODE = '#include "VectorOps.h"\nvoid func_0001A2B3(void) {}\nconst func_entry function_table[] = {};\n'


class NamespaceTests(unittest.TestCase):
    def work(self, tmp):
        (tmp / "ppu").mkdir()
        (tmp / "ppu/ppu_recomp.h").write_text("void func_0001A2B3(void);\n")
        (tmp / "ppu/ppu_recomp_000.cpp").write_text(CODE)
        (tmp / "ppu/ppu_recomp_001.cpp.gz").write_bytes(gzip.compress(CODE.replace("0001A2B3", "0001A2B4").encode()))
        (tmp / "ppu/notes.txt").write_text("not code")
        return tmp

    def test_plain_and_gzipped_sources_are_namespaced(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = self.work(Path(tmp))
            namespace(work, "shift")
            out = work / "title-ppu"
            self.assertEqual(sorted(p.name for p in out.iterdir()),
                             ["ppu_recomp.h", "ppu_recomp_000.cpp", "ppu_recomp_001.cpp"])
            second = (out / "ppu_recomp_001.cpp").read_text()
            self.assertIn("void shift_func_0001A2B4(void)", second)
            self.assertIn("shift_function_table[]", second)
            self.assertIn('#include "ppu_recomp.h"\n#include "VectorOps.h"', second)
            self.assertIn("shift_func_0001A2B3", (out / "ppu_recomp.h").read_text())

    def test_gzipping_after_use_keeps_the_output(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = self.work(Path(tmp))
            namespace(work, "shift")
            out = work / "title-ppu/ppu_recomp_000.cpp"
            before = out.stat().st_mtime_ns
            source = work / "ppu/ppu_recomp_000.cpp"
            packed = work / "ppu/ppu_recomp_000.cpp.gz"
            packed.write_bytes(gzip.compress(source.read_bytes()))
            stat = source.stat()
            os.utime(packed, ns=(stat.st_atime_ns, stat.st_mtime_ns))
            source.unlink()
            namespace(work, "shift")
            self.assertTrue(out.exists())
            self.assertEqual(out.stat().st_mtime_ns, before)

    def test_stale_output_is_removed(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = self.work(Path(tmp))
            namespace(work, "shift")
            (work / "ppu/ppu_recomp_001.cpp.gz").unlink()
            namespace(work, "shift")
            self.assertFalse((work / "title-ppu/ppu_recomp_001.cpp").exists())

    def test_plain_and_gzipped_copies_together_are_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = self.work(Path(tmp))
            (work / "ppu/ppu_recomp_001.cpp").write_text(CODE)
            with self.assertRaisesRegex(ValueError, "ppu_recomp_001.cpp"):
                namespace(work, "shift")


if __name__ == "__main__":
    unittest.main()
