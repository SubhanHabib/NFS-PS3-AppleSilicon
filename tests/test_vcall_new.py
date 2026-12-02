import os
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))


@unittest.skipUnless(os.environ.get("PS3RECOMP_DIR"), "requires the SDK")
class VcallNewTest(unittest.TestCase):
    def test_indirect_calls_traced_after_arm_path(self):
        # VCALL_NEW=<text>: once a guest path containing <text> is opened, each new
        # (target, caller, thread) indirect call is printed once as a [VNEW] line.
        import prepare_runtime
        with tempfile.TemporaryDirectory() as tmp:
            prep = Path(tmp) / "prep"
            prepare_runtime.prepare(Path(os.environ["PS3RECOMP_DIR"]), prep)
            loader = (prep / "ppu_loader.cpp").read_text()
            entry = loader[loader.index('extern "C" void ps3_indirect_call(ppu_context* ctx)\n{\n'):]
            self.assertTrue(entry.split("\n")[2].strip().startswith("if (__builtin_expect(s_vnew, 0)) vnew_note(ctx"))
            self.assertIn('getenv("VCALL_NEW")', loader)
            self.assertIn('getenv("VCALL_NEW_MAX")', loader)
            fs = (prep / "ppu_fs.cpp").read_text()
            self.assertIn("nfs_vnew_arm(guest);", fs)


if __name__ == "__main__":
    unittest.main()
