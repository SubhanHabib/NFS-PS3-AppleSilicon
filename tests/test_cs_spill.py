"""A spill after an addic redefinition is not a callee-save restore.

Needs PS3RECOMP_DIR pointing at the SDK (tools/ppu_lifter.py, tools/ppu_disasm.py).
Rivals func_00A08150: `addic r29,r1,0x488` ... `std r29,0x6A8(r1)`, call,
`ld r29,0x6A8(r1)`. The SDK took the spill for the prologue save and lifted the
reload as r29's value at function entry.
"""
import os
from pathlib import Path
import sys
import types
import unittest

ROOT = Path(__file__).resolve().parents[1]
SDK = Path(os.environ.get("PS3RECOMP_DIR", ROOT / "ps3recomp"))
sys.path.insert(0, str(ROOT / "tools"))
from lift_ppu import count_every_definition  # noqa: E402

BASE = 0x10000


def w_addic(rt, ra, s): return (12 << 26) | (rt << 21) | (ra << 16) | (s & 0xFFFF)
def w_std(rs, ra, d):   return (62 << 26) | (rs << 21) | (ra << 16) | (d & 0xFFFC)
def w_ld(rt, ra, d):    return (58 << 26) | (rt << 21) | (ra << 16) | (d & 0xFFFC)
def w_mr(ra, rs):       return (31 << 26) | (rs << 21) | (ra << 16) | (rs << 11) | (444 << 1)
def w_blr():            return (19 << 26) | (20 << 21) | (16 << 1)


@unittest.skipUnless((SDK / "tools" / "ppu_lifter.py").exists(), "PS3RECOMP_DIR not set")
class CalleeSaveSpillTests(unittest.TestCase):
    def lift(self, patch):
        sys.path.insert(0, str(SDK / "tools"))
        import ppu_disasm
        source = (SDK / "tools" / "ppu_lifter.py").read_text()
        module = types.ModuleType("ppu_lifter_case")
        module.__file__ = str(SDK / "tools" / "ppu_lifter.py")
        exec(compile(count_every_definition(source) if patch else source, module.__file__, "exec"), module.__dict__)
        words = [w_addic(29, 1, 0x488), w_std(29, 1, 0x6A8), w_mr(29, 3), w_ld(29, 1, 0x6A8), w_blr()]
        insns = [ppu_disasm.decode(w, BASE + 4 * i) for i, w in enumerate(words)]
        func = module.PPULifter().lift_function(insns, BASE, BASE + 4 * len(words))
        return "\n".join(func.body_lines)

    def test_sdk_rewrites_the_reload(self):
        self.assertIn("ctx->gpr[29] = _cs_29;", self.lift(False))

    def test_reload_after_addic_redefinition_stays_a_load(self):
        body = self.lift(True)
        self.assertNotIn("_cs_29", body)
        self.assertIn("ctx->gpr[29] = vm_read64(ctx->gpr[1] + 0x6A8);", body)


if __name__ == "__main__":
    unittest.main()
