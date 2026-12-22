import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


@unittest.skipUnless(sys.platform == "darwin" and os.environ.get("PS3RECOMP_DIR"), "requires the Apple SDK")
class SaveDataRoundTripTest(unittest.TestCase):
    def test_shift_save_list_and_load(self):
        # Shift's own call order: space probe, save, list probe, AutoLoad2, FixedLoad2.
        sdk = Path(os.environ["PS3RECOMP_DIR"])
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            subprocess.run([sys.executable, ROOT / "tools/prepare_runtime.py", sdk, work / "prep"],
                           check=True, capture_output=True)
            binary = work / "savedata-roundtrip"
            subprocess.run(["xcrun", "clang", "-std=gnu17", "-O1", "-w",
                            "-I", work / "prep", "-I", sdk / "include", "-I", sdk / "libs/system",
                            "-I", sdk / "libs", ROOT / "tests/savedata_roundtrip.c", "-o", binary], check=True)
            run = subprocess.run([binary, work / "hdd"], capture_output=True, text=True)
            fails = [line for line in run.stdout.splitlines() if line.startswith("FAIL")]
            self.assertEqual(run.returncode, 0, "\n".join(fails) or run.stdout[-2000:] + run.stderr[-2000:])


if __name__ == "__main__":
    unittest.main()
