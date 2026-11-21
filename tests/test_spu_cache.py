"""Exercise register spilling across a channel access with a synthetic SPU job."""
import os
import platform
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]


class CachedSpuTests(unittest.TestCase):
    @unittest.skipUnless(platform.machine() == "arm64" and sys.platform == "darwin"
                         and os.environ.get("PS3RECOMP_DIR"), "set PS3RECOMP_DIR on Apple Silicon")
    def test_float_comparison_preserves_both_extended_exponent_modes(self):
        sdk = Path(os.environ["PS3RECOMP_DIR"])
        with tempfile.TemporaryDirectory() as temp:
            binary = Path(temp) / "compare"
            subprocess.run([os.environ.get("CC", "cc"), "-O2", "-fno-strict-aliasing",
                            "-DSPU_U128_VECARGS", "-DSPU_HELPERS_V130_NO_REDIRECT",
                            "-I", sdk / "runtime/spu", "-I", sdk / "include", "-I", ROOT / "apple",
                            ROOT / "tests/spu_float_compare.c", "-o", binary], check=True)
            subprocess.run([binary], check=True)

    @unittest.skipUnless(os.environ.get("PS3RECOMP_DIR"), "set PS3RECOMP_DIR for SPU tests")
    def test_registers_visible_across_channel_calls(self):
        sdk = Path(os.environ["PS3RECOMP_DIR"])
        with tempfile.TemporaryDirectory() as temp:
            work = Path(temp)
            image = work / "resident"
            image.mkdir()
            (image / "spu_recomp.h").write_text(
                '#include "spu_context.h"\n'
                'void example_spu_func_00000100(spu_context *);\n'
                'u128 test_read_channel(spu_context *, uint32_t);\n')
            (image / "spu_recomp.c").write_text(
                '#include "spu_recomp.h"\n'
                '#include "spu_helpers.h"\n'
                'void example_spu_func_00000100(spu_context* ctx) {\n'
                '    ctx->gpr[6] = spu_ai(ctx->gpr[6], 7);\n'
                '    ctx->gpr[8] = test_read_channel(ctx, SPU_RdSigNotify1);\n'
                '    ctx->gpr[7] = spu_a(ctx->gpr[6], ctx->gpr[8]);\n'
                '    ctx->gpr[9] = spu_fcgt(ctx->gpr[10], ctx->gpr[11]);\n'
                '}\n')
            subprocess.run([sys.executable, sdk / "tools/spu_regcache.py", work], check=True)
            binary = work / "cache-test"
            subprocess.run([os.environ.get("CC", "cc"), "-O2", "-DSPU_U128_VECARGS",
                            "-DSPU_HELPERS_V130_NO_REDIRECT",
                            "-fno-strict-aliasing", "-I", sdk / "runtime/spu",
                            "-I", sdk / "include", "-I", image,
                            image / "spu_recomp.c", image / "spu_recomp_rc.c",
                            ROOT / "tests/spu_cached_calls.c", "-o", binary], check=True)
            subprocess.run([binary], check=True)

    @unittest.skipUnless(os.environ.get("PS3RECOMP_DIR"), "set PS3RECOMP_DIR for SPU tests")
    def test_flat_job_keeps_relocated_calls_in_its_own_copy(self):
        sdk = Path(os.environ["PS3RECOMP_DIR"])
        with patch.object(sys, "path", [str(ROOT / "tools"), str(sdk / "tools"), *sys.path]):
            from lift_overlays import cache_flat_jobs

            with tempfile.TemporaryDirectory() as temp:
                work = Path(temp)
                image = work / "title-spu/example"
                image.mkdir(parents=True)
                header = '#include "spu_context.h"\n'
                for pc in ("00000080", "00000100"):
                    header += f'void example_spu_func_{pc}(spu_context*);\n'
                (image / "spu_recomp.h").write_text(header)
                body = (
                    '#include "spu_recomp.h"\n#include "spu_helpers.h"\n'
                    'extern _Thread_local uint32_t example_delta;\n'
                    'void example_spu_func_00000080(spu_context* ctx) {\n'
                    '    ctx->gpr[7] = spu_ai(ctx->gpr[6], 8);\n'
                    '    ctx->pc = 0x100 + example_delta;\n'
                    '    example_spu_func_00000100(ctx);\n}\n'
                    'void example_spu_func_00000100(spu_context* ctx) {\n'
                    '    ctx->gpr[8] = spu_ai(ctx->gpr[7], 3);\n}\n')
                (image / "spu_recomp.c").write_text(body)
                cache_flat_jobs(work, sdk, {"example": body})
                cached = image / "spu_recomp_rc.c"
                self.assertIn("example_rc_spu_func_00000100(ctx);", cached.read_text())
                binary = work / "flat-test"
                subprocess.run([os.environ.get("CC", "cc"), "-O2", "-DSPU_U128_VECARGS",
                                "-DSPU_HELPERS_V130_NO_REDIRECT", "-fno-strict-aliasing",
                                "-I", sdk / "runtime/spu", "-I", sdk / "include",
                                "-I", image, image / "spu_recomp.c", cached,
                                ROOT / "tests/spu_cached_overlay.c", "-o", binary], check=True)
                subprocess.run([binary], check=True)
