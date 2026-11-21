"""Set PS3RECOMP_DIR to the pinned SDK. NFS_RSX_MAC_DEPS enables the native GPU test."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


def patched_file(video, staging, name, patch):
    dest = staging / name
    subprocess.run([
        "patch", "-s", "-o", dest, video / name, ROOT / "tools/patches" / patch,
    ], check=True)
    return dest


@unittest.skipUnless(os.environ.get("PS3RECOMP_DIR"), "set PS3RECOMP_DIR for RSX tests")
class RsxVolumeTests(unittest.TestCase):
    def setUp(self):
        self.sdk = Path(os.environ["PS3RECOMP_DIR"])
        self.video = self.sdk / "libs/video"
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.staging = Path(self.tmp.name)
        self.includes = ["-I", self.sdk / "include", "-I", self.staging,
                         "-I", self.video, "-I", ROOT / "apple"]
        self.fp = patched_file(self.video, self.staging, "rsx_fp_decompiler.c", "rsx-volume-shader.patch")

    def test_volume_layout_and_shader_sampling(self):
        exe = self.staging / "test-volume"
        subprocess.run([
            os.environ.get("CC", "cc"), "-std=c17", *self.includes, ROOT / "tests/rsx_volume.c",
            ROOT / "apple/RsxVolume.c", self.video / "rsx_texture_layout.c", self.fp, "-o", exe,
        ], check=True)
        subprocess.run([exe], check=True)

    @unittest.skipUnless(sys.platform == "darwin", "requires the Apple program memo")
    def test_only_shader_sampled_textures_are_uploaded(self):
        engine = patched_file(self.video, self.staging, "rsx_draw_engine.c", "rsx-sampled-textures.patch")
        exe = self.staging / "test-sampled-textures"
        subprocess.run([
            os.environ.get("CC", "cc"), "-O2", "-Wl,-dead_strip", *self.includes,
            "-I", self.video / "tests", ROOT / "tests/rsx_sampled_textures.c", engine,
            *(self.video / name for name in ("rsx_dispatch.c", "rsx_fp_decompiler.c",
              "rsx_vp_decompiler.c", "rsx_texture_layout.c", "rsx_vertex_fetch.c", "rsx_vertex_compact.c")),
            "-o", exe,
        ], check=True)
        subprocess.run([exe], check=True)

    @unittest.skipUnless(sys.platform == "darwin" and os.environ.get("NFS_RSX_MAC_DEPS"),
                         "set NFS_RSX_MAC_DEPS to the macOS shader dependency prefix")
    def test_native_metal_interpolation(self):
        deps = Path(os.environ["NFS_RSX_MAC_DEPS"])
        patched_file(self.video, self.staging, "rsx_draw_engine.h", "rsx-volume-interface.patch")
        patched_file(self.video, self.staging, "rsx_metal_backend.m", "rsx-volume-metal.patch")
        cc = os.environ.get("CC", "cc")
        cxx = os.environ.get("CXX", "c++")
        subprocess.run([
            cc, "-O2", "-fobjc-arc", *self.includes, "-c", ROOT / "tests/rsx_volume_metal.m",
            ROOT / "apple/RsxVolume.c", self.video / "rsx_texture_layout.c", self.fp,
        ], check=True, cwd=self.staging)
        subprocess.run([
            cxx, "-O2", "-std=c++17", "-DPS3RECOMP_HAVE_MSL_TRANSLATION", *self.includes,
            "-I", deps / "include", "-I", deps / "include/spirv_cross", "-c",
            self.video / "rsx_shader_msl.cpp",
        ], check=True, cwd=self.staging)
        exe = self.staging / "test-metal"
        libraries = ("glslang SPIRV glslang-default-resource-limits spirv-cross-c "
                     "spirv-cross-msl spirv-cross-glsl spirv-cross-core spirv-cross-hlsl "
                     "spirv-cross-reflect spirv-cross-cpp SPIRV-Tools-opt SPIRV-Tools")
        subprocess.run([
            cxx, "-Wl,-dead_strip", *self.staging.glob("*.o"), "-L", deps / "lib",
            *("-l" + lib for lib in libraries.split()),
            "-framework", "Foundation", "-framework", "AppKit", "-framework", "QuartzCore",
            "-framework", "Metal", "-framework", "MetalFX", "-o", exe,
        ], check=True)
        run = subprocess.run([exe])
        if run.returncode == 77:
            self.skipTest("No Metal device available")
        run.check_returncode()
