import os
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))


@unittest.skipUnless(os.environ.get("PS3RECOMP_DIR"), "requires the SDK")
class FreezeDumpFileTest(unittest.TestCase):
    def test_watchdog_reads_dump_file(self):
        # iOS has no F8 key: the freeze watchdog dumps every PPU thread when FREEZE_DUMP_FILE is non-empty.
        import prepare_runtime
        with tempfile.TemporaryDirectory() as tmp:
            prep = Path(tmp) / "prep"
            prepare_runtime.prepare(Path(os.environ["PS3RECOMP_DIR"]), prep)
            source = (prep / "sys_ppu_thread.c").read_text()
            watch = source[source.index("static void* fz_watch_thread("):]
            watch = watch[:watch.index("\nstatic void fz_start_watch(void)\n{")]
            self.assertIn('getenv("FREEZE_DUMP_FILE")', watch)
            self.assertIn('fz_dump("dump file")', watch)
            # "rd <hexEA> [words]" in the file prints guest words from the watchdog thread instead.
            self.assertIn('sscanf(cmd, "rd %x %d", &ea, &n)', watch)
            self.assertIn('"%s[peek] 0x%08X:"', watch)
            self.assertIn("a > 0xDFFFFFFCu", watch)   # heap objects at 0x40000000 are readable
            # Each thread's guest stack pointer is kept, and the dump walks the back chain from it.
            self.assertIn("s_fz_sp[tid] = (uint32_t)ctx->gpr[1];", source)
            self.assertIn('"[FREEZE]         stack:%s\\n"', source)
            # The primary thread's stack is in main memory, not the stack region.
            self.assertIn("(a) >= 0x00010000u && (a) < 0x1000FFE0u", source)


if __name__ == "__main__":
    unittest.main()
