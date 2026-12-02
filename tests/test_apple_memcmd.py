import os
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))


@unittest.skipUnless(os.environ.get("PS3RECOMP_DIR"), "requires the SDK")
class AppleMemcmdTest(unittest.TestCase):
    def test_apple_builds_get_a_memory_reader(self):
        # MEMCMD=<path> on Apple: "rd <hexEA> [words]" prints big-endian guest words.
        import prepare_runtime
        with tempfile.TemporaryDirectory() as tmp:
            prep = Path(tmp) / "prep"
            prepare_runtime.prepare(Path(os.environ["PS3RECOMP_DIR"]), prep)
            pad = (prep / "cellPad.c").read_text()
            self.assertNotIn("static void pad_memcmd_poll(void) {}", pad)
            self.assertIn("nfs memory reader on", pad)
            self.assertIn('strcmp(cmd, "rd")', pad)
            self.assertIn("i < sizeof(info->info) / sizeof(info->info[0]); i++)", pad)
            self.assertIn("u32 info[32];", (prep / "cellPad.h").read_text())


if __name__ == "__main__":
    unittest.main()
