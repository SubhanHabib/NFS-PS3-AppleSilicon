from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from lower_vectors import lower  # noqa: E402


class VectorOpsTests(unittest.TestCase):
    def test_lowerings_match_cell_behaviour(self):
        with tempfile.TemporaryDirectory() as tmp:
            binary = Path(tmp) / "vector-ops"
            subprocess.run(["c++", "-std=c++20", "-O2", "-I", ROOT / "apple",
                            ROOT / "tests/vector_ops.cpp", "-o", binary], check=True)
            subprocess.run([binary], check=True)

    def test_placeholders_become_calls(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "ppu_recomp_000.cpp"
            source.write_text("/* TODO: vsrab v9, v27, v12 */;\n"
                              "/* TODO: stvlx v0, r0, r9 */;\n"
                              "/* TODO: stvrxl v6, r3, r9 */;\n"
                              "/* TODO: vmsumuhm v12, v12, v11, v15 */;\n")
            lower(Path(tmp))
            self.assertEqual(source.read_text().splitlines()[2:], [
                "ctx->vr[9] = nfs_vmx::vsrab(ctx->vr[27], ctx->vr[12]);",
                "nfs_vmx::stvlx(ctx->vr[0], vm_base, ctx->gpr[9]);",
                "nfs_vmx::stvrx(ctx->vr[6], vm_base, (ctx->gpr[3] + ctx->gpr[9]));",
                "ctx->vr[12] = nfs_vmx::vmsumuhm(ctx->vr[12], ctx->vr[11], ctx->vr[15]);",
            ])


if __name__ == "__main__":
    unittest.main()
