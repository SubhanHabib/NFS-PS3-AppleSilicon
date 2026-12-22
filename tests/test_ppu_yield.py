"""NFS_YIELD_BACKOFF (apple/PpuSpin.c nfs_ppu_yield_hint, tools/patches/ppu-yield-backoff.patch)."""
from pathlib import Path
import os
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "apple/PpuSpin.c"
PATCH = ROOT / "tools/patches/ppu-yield-backoff.patch"

# main <calls> [<gap ms> <calls>]: one thread yields <calls> times in a row, optionally waits
# <gap ms> and yields again; prints how many of the calls slept and how long the calls took in
# all, in microseconds. A yield that takes over 1 ms (a busy Mac) also starts a new wait, so
# the checks below allow fewer sleeps than the exact count, never more.
HARNESS = r'''
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <time.h>
#include <unistd.h>
void nfs_ppu_yield_hint(void);
void nfs_ppu_yield_counts(uint64_t out[2]);
static double now_us(void) {
    struct timespec t; clock_gettime(CLOCK_MONOTONIC, &t);
    return t.tv_sec * 1e6 + t.tv_nsec / 1e3;
}
static double run(int n) {
    const double t0 = now_us();
    for (int i = 0; i < n; ++i) nfs_ppu_yield_hint();
    return now_us() - t0;
}
int main(int argc, char **argv) {
    double us = run(atoi(argv[1]));
    if (argc > 3) { usleep(atoi(argv[2]) * 1000); us += run(atoi(argv[3])); }
    uint64_t c[2]; nfs_ppu_yield_counts(c);
    printf("sleeps %llu took %.0f\n", (unsigned long long)c[1], us);
    return 0;
}
'''


@unittest.skipUnless(sys.platform == "darwin", "needs mach_absolute_time")
class YieldBackoff(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        work = Path(cls.tmp.name)
        (work / "h.c").write_text(HARNESS)
        cls.exe = work / "y"
        subprocess.run(["xcrun", "clang", "-std=gnu17", "-O1", "-o", cls.exe, work / "h.c", SOURCE],
                       check=True)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def run_exe(self, env_value, *args):
        env = {k: v for k, v in os.environ.items()
               if k not in ("NFS_YIELD_BACKOFF", "NFS_PPU_SPIN_LOG", "NFS_SPU_IDLE_LOG")}
        if env_value is not None:
            env["NFS_YIELD_BACKOFF"] = env_value
        r = subprocess.run([self.exe, *map(str, args)], env=env, capture_output=True, text=True,
                           check=True, timeout=60)
        words = r.stdout.split()
        return int(words[1]), int(words[3]), r.stderr

    def test_off_by_default(self):
        sleeps, _, err = self.run_exe(None, 400)
        self.assertNotIn("[ppu-yield]", err)
        self.assertEqual(sleeps, 0)

    def test_zero_is_off(self):
        sleeps, _, err = self.run_exe("0", 400)
        self.assertNotIn("[ppu-yield]", err)
        self.assertEqual(sleeps, 0)

    def test_one_means_defaults(self):
        sleeps, _, err = self.run_exe("1", 70)
        self.assertIn("[ppu-yield] backoff: sleep 20 us after 64 yields", err)
        self.assertTrue(0 < sleeps <= 6, sleeps)

    def test_sleeps_after_the_hot_yields(self):
        # 8 hot yields, then 32 calls that each sleep at least 500 us.
        sleeps, took, err = self.run_exe("8:500", 40)
        self.assertIn("sleep 500 us after 8 yields", err)
        self.assertTrue(0 < sleeps <= 32, sleeps)
        self.assertGreaterEqual(took, sleeps * 500)

    def test_gap_starts_a_new_wait(self):
        # 8 + 8 calls with a 5 ms gap: the second run is a new wait, so nothing sleeps.
        sleeps, _, _ = self.run_exe("8:2000", 8, 5, 8)
        self.assertEqual(sleeps, 0)
        # Without the gap the same 16 calls are one wait: the last 8 sleep.
        sleeps, _, _ = self.run_exe("8:2000", 16)
        self.assertTrue(0 < sleeps <= 8, sleeps)

    def test_patch_calls_the_hint_on_apple_only(self):
        text = PATCH.read_text()
        self.assertIn("+#elif defined(__APPLE__)", text)
        self.assertIn("nfs_ppu_yield_hint();", text)
        self.assertIn("     sched_yield();", text)  # other hosts keep the plain yield


if __name__ == "__main__":
    unittest.main()
