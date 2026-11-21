"""Exercise same-backing swizzle reuse with actual Metal sampling on a host Mac."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


@unittest.skipUnless(sys.platform == "darwin" and os.getenv("PS3RECOMP_DIR"), "requires Metal and the pinned SDK")
class SurfaceViewTests(unittest.TestCase):
    def test_pool_ownership_and_swizzled_color(self):
        sdk = Path(os.environ["PS3RECOMP_DIR"])
        video = sdk / "libs/video"
        with tempfile.TemporaryDirectory() as tmp:
            stage = Path(tmp)
            subprocess.run(["patch", "-s", "-o", stage / "rsx_metal_backend.m",
                            video / "rsx_metal_backend.m", ROOT / "tools/patches/metal-surface-views.patch"],
                           check=True)
            subprocess.run(["patch", "-s", stage / "rsx_metal_backend.m",
                            ROOT / "tools/patches/metal-stencil-view.patch"], check=True)
            exe = stage / "test-views"
            subprocess.run([
                "cc", "-O2", "-fobjc-arc", "-Wl,-dead_strip", "-I", stage, "-I", video,
                "-I", sdk / "include", ROOT / "tests/metal_surface_views.m", video / "rsx_texture_layout.c",
                "-framework", "Foundation", "-framework", "AppKit", "-framework", "QuartzCore",
                "-framework", "Metal", "-framework", "MetalFX", "-o", exe,
            ], check=True)
            run = subprocess.run([exe])
            if run.returncode == 77:
                self.skipTest("No Metal device available")
            run.check_returncode()
