import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]


@unittest.skipUnless(sys.platform == "darwin", "requires Apple frameworks")
class ShaderCacheTests(unittest.TestCase):
    def test_warm_hit_and_corrupt_entry_recovery(self):
        with tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp) / "cache-test"
            subprocess.run(["cc", "-fobjc-arc", "-I", ROOT / "apple", ROOT / "tests/shader_cache.m",
                            "-framework", "Foundation", "-o", exe], check=True)
            subprocess.run([exe], env={**os.environ, "NFS_METAL_SHADER_DIRECTORY": tmp,
                                       "NFS_SHADER_CACHE": "1"}, check=True)
