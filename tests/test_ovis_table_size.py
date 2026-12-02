import os
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))


@unittest.skipUnless(os.environ.get("PS3RECOMP_DIR"), "requires the SDK")
class OvisTableSizeTest(unittest.TestCase):
    def test_table_size_is_zero_not_an_error(self):
        # Shift allocates (size + 0x84) for each SPU image unless the size is 0; an error code ran its heap out.
        import prepare_runtime
        with tempfile.TemporaryDirectory() as tmp:
            prep = Path(tmp) / "prep"
            prepare_runtime.prepare(Path(os.environ["PS3RECOMP_DIR"]), prep)
            source = (prep / "cellOvis.c").read_text()
            body = source[source.index("s32 cellOvisGetOverlayTableSize("):]
            body = body[:body.index("\n}\n")]
            self.assertIn("return 0;", body)
            self.assertNotIn("CELL_OVIS_ERROR", body)
            self.assertNotIn("vm_write32", body)

    def test_cmake_builds_the_prepared_copy(self):
        cmake = (ROOT / "CMakeLists.txt").read_text()
        self.assertIn("libs/misc/cellOvis.c", cmake)
        self.assertIn("tools/patches/ovis-table-size.patch", cmake)


if __name__ == "__main__":
    unittest.main()
