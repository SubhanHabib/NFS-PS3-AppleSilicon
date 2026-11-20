import os
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


class PpuMemoryTests(unittest.TestCase):
    @unittest.skipUnless(os.environ.get("PS3RECOMP_DIR"), "set PS3RECOMP_DIR for PPU tests")
    def test_direct_and_runtime_access(self):
        sdk = Path(os.environ["PS3RECOMP_DIR"])
        with tempfile.TemporaryDirectory() as tmp:
            binary = Path(tmp) / "ppu-memory"
            subprocess.run(["c++", "-std=c++20", "-O2", "-I", ROOT / "apple",
                            "-I", sdk / "runtime/ppu", ROOT / "tests/ppu_memory.cpp",
                            "-o", binary], check=True)
            subprocess.run([binary], check=True)
