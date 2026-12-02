import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

HARNESS = r"""
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#define CELL_SYSUTIL_MAX_CALLBACKS 4
static unsigned long long fake_ms = 1000, poll_no;
static unsigned long long GetTickCount64(void) { return fake_ms; }
static void cellSysutilQueueEvent(int slot, unsigned status, unsigned param)
{
    (void)param;
    if (slot == 0) fprintf(stderr, "%%X %%llu %%llu\n", status, poll_no, fake_ms);
}
%s
/* Two sysutil polls a frame at 30 fps, as Shift does. */
static void frames(int n) { for (int i = 0; i < 2 * n; i++) { poll_no++; if (i & 1) fake_ms += 33; nfs_drawing_poll(); } }
int main(int argc, char** argv)
{
    if (argc > 1) setenv("NFS_DRAWING_EVENTS", "1", 1);
    frames(5);
    nfs_drawing(1); frames(60); nfs_drawing(0);   /* the install dialog */
    frames(3);
    nfs_drawing(1); nfs_drawing(0);               /* "Loading Trophies": up and down between two polls */
    frames(30);
    nfs_drawing(1); frames(10); nfs_drawing(0); nfs_drawing(1); frames(10); nfs_drawing(0);  /* close, reopen at once */
    frames(30);
    for (int i = 0; i < 20; i++) nfs_drawing(i & 1 ? 0 : 1);  /* more changes than the queue holds */
    nfs_drawing(1);
    frames(60);
    return 0;
}
"""


@unittest.skipUnless(sys.platform == "darwin" and os.environ.get("PS3RECOMP_DIR"), "requires the Apple SDK")
class DrawingPaceTest(unittest.TestCase):
    def run_harness(self, enabled):
        import prepare_runtime
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            prepare_runtime.prepare(Path(os.environ["PS3RECOMP_DIR"]), tmp / "prep")
            source = (tmp / "prep/cellMsgDialog.c").read_text()
            self.assertIn("    nfs_drawing_poll();\n", source.split("void cellMsgDialog_tick(void)", 1)[1][:40])
            block = re.search(r"/\* nfs-drawing: begin \*/\n(.*?)/\* nfs-drawing: end \*/", source, re.S).group(1)
            (tmp / "t.c").write_text(HARNESS % block)
            subprocess.run(["xcrun", "clang", "-w", "-o", tmp / "t", tmp / "t.c"], check=True)
            args = [tmp / "t"] + (["on"] if enabled else [])
            err = subprocess.run(args, check=True, capture_output=True, text=True).stderr
            return [tuple(int(x, 16) if i == 0 else int(x) for i, x in enumerate(line.split()))
                    for line in err.splitlines()]

    def test_one_change_per_poll_in_order(self):
        events = self.run_harness(True)
        statuses = [e[0] for e in events]
        # Every change arrives, BEGIN and END alternate, and the "Loading Trophies"
        # pair after the install dialog's END is not lost.
        self.assertEqual(statuses[:8], [0x121, 0x122] * 4)
        self.assertTrue(all(a != b for a, b in zip(statuses, statuses[1:])), statuses)
        self.assertEqual(statuses[-1], 0x121, "ends on the newest state")
        for (_, p0, t0), (_, p1, t1) in zip(events, events[1:]):
            self.assertGreaterEqual(p1 - p0, 2, events)
            self.assertGreaterEqual(t1 - t0, 100, events)

    def test_off_without_env(self):
        self.assertEqual(self.run_harness(False), [])


if __name__ == "__main__":
    unittest.main()
