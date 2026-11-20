"""Check the live guest mapping tables, including repeated queries and partial pages."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


class OffsetTableTests(unittest.TestCase):
    @unittest.skipUnless(os.environ.get("PS3RECOMP_DIR"), "set PS3RECOMP_DIR for RSX tests")
    def test_live_mappings(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            subprocess.run([sys.executable, ROOT / "tools/prepare_runtime.py",
                            os.environ["PS3RECOMP_DIR"], work], check=True)
            source = (work / "cellGcmSys.c").read_text()
            first = source.index("static SRWLOCK s_offset_lock")
            last = source.index("/* Find an IO mapping by EA */", first)
            (work / "offset_functions.inc").write_text(source[first:last])
            binary = work / "offsets"
            subprocess.run(["cc", "-std=c17", "-O2", "-pthread", "-I", work,
                            ROOT / "tests/rsx_offsets.c", "-o", binary], check=True)
            subprocess.run([binary], check=True)
