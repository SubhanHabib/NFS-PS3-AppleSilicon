"""Validate the actual MetalFX motion, depth, cut mask and color on an Apple GPU."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


@unittest.skipUnless(sys.platform == "darwin", "requires MetalFX")
class TemporalUpscalerTests(unittest.TestCase):
    def test_moving_scene_and_cut(self):
        with tempfile.TemporaryDirectory() as temp:
            binary = Path(temp) / "test-temporal"
            subprocess.run(["xcrun", "clang", "-fobjc-arc", "-O2", "-I", ROOT / "apple",
                            ROOT / "apple/TemporalUpscaler.m", ROOT / "tests/temporal_upscaler.m",
                            "-framework", "Foundation", "-framework", "Metal", "-framework", "MetalFX",
                            "-o", binary], check=True)
            run = subprocess.run([binary, ROOT / "apple/TemporalMotion.msl"],
                                 env=dict(os.environ, MTL_DEBUG_LAYER="1"))
            if run.returncode == 77:
                self.skipTest("requires macOS 14.4 and a MetalFX temporal capable GPU")
            run.check_returncode()
