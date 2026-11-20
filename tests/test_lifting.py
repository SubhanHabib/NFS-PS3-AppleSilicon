"""Small compiler regressions using synthetic ELF metadata and branch tables."""
from pathlib import Path
import struct
import sys
from types import SimpleNamespace
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from lift_ppu import executable_end, saved_toc_slot
from lift_overlays import switch_targets


class PpuELFTests(unittest.TestCase):
    def test_data_in_an_executable_segment_is_outside_code_sections(self):
        image = bytearray(256)
        image[:6] = b"\x7fELF\x02\x02"
        struct.pack_into(">Q", image, 40, 64)
        struct.pack_into(">HH", image, 58, 64, 2)
        struct.pack_into(">II4Q", image, 64, 0, 1, 6, 0x1000, 0, 0x60)
        struct.pack_into(">II4Q", image, 128, 0, 1, 2, 0x1060, 0, 0x1000)
        self.assertEqual(executable_end(image), 0x1060)

    def test_import_uses_its_actual_signed_stack_displacement(self):
        image = bytearray(192)
        struct.pack_into(">Q", image, 32, 64)
        struct.pack_into(">HH", image, 54, 56, 1)
        struct.pack_into(">II6Q", image, 64, 1, 5, 128, 0x1000, 0, 64, 64, 16)
        struct.pack_into(">I", image, 144, 0xf841fff0)  # std r2,-16(r1)
        self.assertEqual(saved_toc_slot(image, [{"stub": "0x1000"}]), -16)
        self.assertEqual(saved_toc_slot(image, []), 0)


class SpuSwitchTests(unittest.TestCase):
    def test_indirect_targets_after_inline_relative_table(self):
        code = bytearray(128)
        struct.pack_into(">3i", code, 64, 12, 32, -32)
        insns = [SimpleNamespace(mnemonic="bi", addr=60), SimpleNamespace(mnemonic="stop", addr=64)]
        self.assertEqual(switch_targets(code, 0, insns), {76, 96, 32})
        struct.pack_into(">i", code, 68, 4)  # Destination inside the table.
        self.assertEqual(switch_targets(code, 0, insns), set())


if __name__ == "__main__":
    unittest.main()
