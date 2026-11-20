"""Exercise the FIFO parser and DMA implementation against synthetic guest memory."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


class RsxTransferTests(unittest.TestCase):
    @unittest.skipUnless(os.environ.get("PS3RECOMP_DIR"), "set PS3RECOMP_DIR for RSX tests")
    def test_memory_to_memory_fifo(self):
        sdk = Path(os.environ["PS3RECOMP_DIR"])
        with tempfile.TemporaryDirectory() as temp:
            output = Path(temp)
            source = subprocess.check_output([
                "patch", "-s", "-o", "-", sdk / "libs/video/cellGcmSys.c",
                ROOT / "tools/patches/gcm-memory-transfer.patch",
            ], text=True)
            start = source.index("static u32 s_object[8];")
            stop = source.index("\n}", source.index("static int gcm_m2mf_packet(", start)) + 2
            (output / "transfer_packet.inc").write_text(source[start:stop])
            exe = output / "test-transfer"
            subprocess.run([
                os.environ.get("CC", "cc"), "-std=c17", "-Wall", "-Wextra",
                "-I", ROOT / "apple", "-I", output, ROOT / "tests/rsx_transfer.c", "-o", exe,
            ], check=True)
            subprocess.run([exe], check=True)
