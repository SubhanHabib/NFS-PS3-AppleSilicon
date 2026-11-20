import os
from pathlib import Path
import shlex
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


@unittest.skipUnless(sys.platform == "darwin" and os.environ.get("PS3RECOMP_DIR") and os.environ.get("NFS_RSX_MAC_DEPS"),
                     "requires the Apple SDK and the macOS SDL3 dependency prefix")
class AudioPortTests(unittest.TestCase):
    def test_missing_and_guest_written_blocks(self):
        sdk = Path(os.environ["PS3RECOMP_DIR"])
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            subprocess.run([sys.executable, ROOT / "tools/prepare_runtime.py", sdk, work], check=True)
            deps = Path(os.environ["NFS_RSX_MAC_DEPS"])
            pkg_env = {**os.environ, "PKG_CONFIG_PATH": str(deps / "lib/pkgconfig")}
            flags = shlex.split(subprocess.check_output(
                ["pkg-config", "--libs", "--static", "sdl3"], text=True, env=pkg_env))
            binary = work / "audio-port"
            subprocess.run(["cc", "-std=gnu17", "-O2", "-DPS3RECOMP_AUDIO_USE_SDL3",
                            "-I", work, "-I", sdk / "include", "-I", sdk / "libs/audio",
                            "-I", deps / "include", ROOT / "tests/audio_port.c", *flags, "-Wl,-dead_strip",
                            "-o", binary], check=True)
            env = {k: v for k, v in os.environ.items() if not k.startswith("AUDIO_")}
            subprocess.run([binary], env=env, check=True)
