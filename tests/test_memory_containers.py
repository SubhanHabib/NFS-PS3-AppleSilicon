import os
from pathlib import Path
import re
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))


@unittest.skipUnless(os.environ.get("PS3RECOMP_DIR"), "requires the SDK")
class MemoryContainersTest(unittest.TestCase):
    def test_container_syscall_numbers(self):
        # Shift creates its race-load container with syscall 324, other titles use 341.
        # An unregistered number returns CELL_OK without a cid, so both must be real.
        import prepare_runtime
        with tempfile.TemporaryDirectory() as tmp:
            prep = Path(tmp) / "prep"
            prepare_runtime.prepare(Path(os.environ["PS3RECOMP_DIR"]), prep)
            source = (prep / "sys_memory.c").read_text()
            init = source[source.index("void sys_memory_init("):]
            regs = dict(re.findall(r"lv2_syscall_register\(tbl,\s*(\w+),\s*(\w+)\)", init))
            for create in ("SYS_MEMORY_CONTAINER_CREATE", "341"):
                self.assertEqual(regs.get(create), "sys_memory_container_create")
            for destroy in ("SYS_MEMORY_CONTAINER_DESTROY", "342"):
                self.assertEqual(regs.get(destroy), "sys_memory_container_destroy")
            self.assertEqual(regs.get("SYS_MEMORY_ALLOCATE_FROM_CONTAINER"), "allocate_from_container")

    def test_failed_allocation_is_logged(self):
        # A refused allocation used to be silent; the title then wrote through address 0.
        import prepare_runtime
        with tempfile.TemporaryDirectory() as tmp:
            prep = Path(tmp) / "prep"
            prepare_runtime.prepare(Path(os.environ["PS3RECOMP_DIR"]), prep)
            source = (prep / "sys_memory.c").read_text()
            self.assertIn('log_alloc_failure("allocate_from_container"', source)
            self.assertIn('log_alloc_failure("allocate"', source)


if __name__ == "__main__":
    unittest.main()
