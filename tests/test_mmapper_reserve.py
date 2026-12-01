import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]

HARNESS = r"""
#include <cstdint>
#include <cstdio>
#include <pthread.h>
static uint32_t ppu_hle_inject_base = 0x20000000u;
%s
static const uint32_t fixed[][2] = {
    { 0x20000000u, 0x20100000u }, { 0x40000000u, 0x5A000000u }, { 0x60000000u, 0x70000000u } };
int main()
{
    /* Rivals: 1 GB and two 256 MB pools, then a small one */
    const uint32_t req[][2] = { { 0x40000000u, 0x10000000u }, { 0x10000000u, 0x10000000u },
                                { 0x10000000u, 0x100000u }, { 0x200000u, 0x100000u } };
    uint32_t got[4][2];
    for (int i = 0; i < 4; i++) {
        uint32_t va = sc330_reserve(req[i][0], req[i][1]);
        if (!va || va %% req[i][1] || (uint64_t)va + req[i][0] > 0xC0000000u) return 10 + i;
        got[i][0] = va; got[i][1] = va + req[i][0];
        for (const auto& r : fixed) if (va < r[1] && r[0] < got[i][1]) return 20 + i;
        for (int j = 0; j < i; j++) if (va < got[j][1] && got[j][0] < got[i][1]) return 30 + i;
    }
    /* nothing left for another gigabyte */
    if (sc330_reserve(0x40000000u, 0x10000000u)) return 40;
    printf("%%08X %%08X %%08X %%08X\n", got[0][0], got[1][0], got[2][0], got[3][0]);
    return 0;
}
"""


@unittest.skipUnless(sys.platform == "darwin" and os.environ.get("PS3RECOMP_DIR"), "requires the Apple SDK")
class MmapperReserveTests(unittest.TestCase):
    def test_reservations_avoid_runtime_windows(self):
        sdk = Path(os.environ["PS3RECOMP_DIR"])
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            subprocess.run([sys.executable, ROOT / "tools/prepare_runtime.py", sdk, work], check=True,
                           stdout=subprocess.DEVNULL)
            loader = (work / "ppu_loader.cpp").read_text()
            m = re.search(r"static uint32_t s_sc330_next_va.*?\nstatic uint32_t sc330_reserve.*?\n}\n", loader, re.S)
            self.assertIsNotNone(m)
            self.assertIn("sc330_reserve(size, align)", loader)
            src = work / "reserve.cpp"
            src.write_text(HARNESS % m.group(0))
            subprocess.run(["c++", "-std=c++17", "-O1", src, "-o", work / "reserve"], check=True)
            run = subprocess.run([work / "reserve"], capture_output=True, text=True)
            self.assertEqual(run.returncode, 0, run.stderr)
            self.assertEqual(run.stdout.split(), ["70000000", "B0000000", "20100000", "11000000"])


if __name__ == "__main__":
    unittest.main()
