from pathlib import Path
import os
import subprocess
import sys
import tempfile
import time
import unittest

from tools.frame_times import summarize


ROOT = Path(__file__).resolve().parents[1]


class FrameTimeTests(unittest.TestCase):
    @unittest.skipUnless(sys.platform == "darwin", "requires Apple frameworks")
    def test_capture_clock_and_batched_writer(self):
        with tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp) / "frame-test"
            csv = Path(tmp) / "capture.csv"
            subprocess.run(["cc", "-fobjc-arc", "-I", ROOT / "apple", ROOT / "tests/frame_timing.m",
                            ROOT / "apple/FrameTiming.m", "-framework", "Metal", "-framework",
                            "Foundation", "-framework", "QuartzCore", "-o", exe], check=True)
            before = time.clock_gettime_ns(time.CLOCK_MONOTONIC)
            subprocess.run([exe], check=True, env={**os.environ, "NFS_FRAME_TIMING": str(csv)})
            after = time.clock_gettime_ns(time.CLOCK_MONOTONIC)
            stats = summarize(csv, before, after)
            self.assertGreaterEqual(stats["clock_anchors"], 2)
            self.assertEqual(stats["flip"]["frames"], 3)
            self.assertEqual(stats["presented"]["frames"], 2)
            self.assertEqual(stats["skipped_drawables_by_guest_flip_time"], 1)

    def test_sources_boundaries_and_percentiles(self):
        with tempfile.TemporaryDirectory() as tmp:
            csv = Path(tmp) / "timing.csv"
            csv.write_text("serial,source,buffer,event,host_ns\n"
                           "1,boot,0,flip,990000000\n1,boot,0,presented,1010000000\n"
                           "2,fifo,0,flip,1000000000\n3,fifo,1,flip,1020000000\n"
                           "4,fifo,2,flip,1050000000\n5,immediate,0,flip,1100000000\n"
                           "6,fifo_tail,0,flip,1127000000\n7,rsx,0,flip,1200000000\n"
                           "2,fifo,0,presented,1010000000\n3,fifo,1,skipped,0\n"
                           "5,immediate,0,presented,1120000000\n4,fifo,2,presented,1040000000\n"
                           "6,fifo_tail,0,presented,1120000000\n4,fifo,2,gpu_done,1030000000\n"
                           "4,fifo,2,gpu_start,1027500000\n"
                           "0,overflow,0,lost,3\n")
            with self.assertRaisesRegex(ValueError, "no POSIX monotonic anchors"):
                summarize(csv, 1000000000, 1200000000)
            stats = summarize(csv, 1000000000, 1200000000, clock="media")
            self.assertEqual(stats["flip"]["frames"], 5)
            self.assertEqual(stats["flip"]["fps"], 25)
            shown = stats["presented"]
            self.assertEqual(shown["frames"], 3)
            self.assertEqual(shown["fps"], 15)
            self.assertEqual(shown["interval_ms"]["p50"], 55)
            self.assertEqual(shown["interval_ms"]["p95"], 77.5)
            self.assertEqual(shown["over_50_ms"], 1)
            self.assertEqual(shown["coincident_drawables"], 1)
            self.assertEqual(stats["gpu_done"]["frames"], 1)
            self.assertEqual(stats["present_command_buffer_gpu_ms"]["p50"], 2.5)
            self.assertEqual(stats["skipped_drawables_by_guest_flip_time"], 1)
            self.assertEqual(stats["overflow_in_file"], 3)
            self.assertAlmostEqual(summarize(csv)["presented"]["fps"], 18.182, places=3)
            with csv.open("a") as out:
                out.write("900000000,clock,80,monotonic_anchor,7200000000\n"
                          "1200000000,clock,100,monotonic_anchor,7500000000\n")
            shifted = summarize(csv, 7300000000, 7500000000)
            self.assertEqual(shifted["present_command_buffer_gpu_ms"], stats["present_command_buffer_gpu_ms"])
            self.assertEqual(shifted["flip"], stats["flip"])
            self.assertEqual(shifted["presented"], shown)
            with self.assertRaises(ValueError):
                summarize(csv, 10, 9)
