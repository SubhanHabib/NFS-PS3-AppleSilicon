"""Run the staged GCM host/FIFO scanout routing with a synthetic draw backend."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

from tools.prepare_runtime import prepare


ROOT = Path(__file__).resolve().parents[1]


@unittest.skipUnless(os.environ.get("PS3RECOMP_DIR"), "set PS3RECOMP_DIR for RSX tests")
class ScanoutTests(unittest.TestCase):
    def test_ordered_fallback_and_repaints(self):
        with tempfile.TemporaryDirectory() as tmp:
            stage = Path(tmp)
            prepare(Path(os.environ["PS3RECOMP_DIR"]), stage)
            handler = (stage / "cellGcmSys.c").read_text()
            start = handler.index("void nfs_gcm_present_host(void)")
            end = handler.index("void cellGcm_rsx_process_fifo(void)", start)
            (stage / "scanout.inc").write_text(handler[start:end])
            start = handler.index("static int gcm_flip_note_into_fifo(u32 bufferId)")
            end = handler.index("static s32 gcm_flip_request(", start)
            (stage / "flip_note.inc").write_text(handler[start:end])
            exe = stage / "test-scanout"
            subprocess.run(["cc", "-std=c17", "-Wall", "-Wextra", "-I", ROOT / "apple",
                            "-I", stage, ROOT / "tests/rsx_scanout.c", "-o", exe], check=True)
            subprocess.run([exe], check=True)

    def test_registered_scanout_never_substitutes_scratch_or_another_buffer(self):
        with tempfile.TemporaryDirectory() as tmp:
            stage = Path(tmp)
            prepare(Path(os.environ["PS3RECOMP_DIR"]), stage)
            engine = (stage / "rsx_draw_engine.c").read_text()
            start = engine.index("static u32 eng_present_surface(u32 buffer_id)")
            end = engine.index("static void sink_flip(", start)
            (stage / "present_surface.inc").write_text(engine[start:end])
            exe = stage / "test-present-surface"
            subprocess.run(["cc", "-std=c17", "-Wall", "-Wextra", "-I", stage,
                            ROOT / "tests/rsx_present_surface.c", "-o", exe], check=True)
            subprocess.run([exe], check=True)
