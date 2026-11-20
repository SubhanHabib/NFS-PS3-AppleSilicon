"""Small compiler regressions using synthetic ELF metadata and branch tables."""
from pathlib import Path
import struct
import sys
from types import SimpleNamespace
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from lift_ppu import executable_end, lr_inline_switch, saved_toc_slot
from lift_overlays import absolute_switch_targets, overlay_candidates, switch_targets


class PpuELFTests(unittest.TestCase):
    def test_data_in_an_executable_segment_is_outside_code_sections(self):
        image = bytearray(256)
        image[:6] = b"\x7fELF\x02\x02"
        struct.pack_into(">Q", image, 40, 64)
        struct.pack_into(">HH", image, 58, 64, 2)
        struct.pack_into(">II4Q", image, 64, 0, 1, 6, 0x1000, 0, 0x60)
        struct.pack_into(">II4Q", image, 128, 0, 1, 2, 0x1060, 0, 0x1000)
        self.assertEqual(executable_end(image), 0x1060)

    def test_relative_switch_with_table_pointer_in_link_register(self):
        code = [("lwz", "r7, -0x18(r2)"), ("mtlr", "r7"), ("cmplwi", "cr2, r8, 2"),
                ("bgt", "cr2, 0x104"), ("rldic", "r9, r8, 2, 30"), ("mflr", "r11"),
                ("lwzx", "r5, r9, r11"), ("extsw", "r5, r5"), ("add", "r4, r11, r5"),
                ("mtctr", "r4"), ("bctr", "")]
        insns = [SimpleNamespace(addr=0x100 + i * 4, mnemonic=m, operands=o)
                 for i, (m, o) in enumerate(code)]
        table = insns[-1].addr + 4
        contents = {0x7e8: table, table: 0xfffffff0, table + 4: 0x30, table + 8: 0x30}
        def targets(toc):
            return lr_inline_switch(insns, contents.get, toc, 0x100, 0x200)
        self.assertEqual(targets([0x600, 0x800]), [table - 16, table + 0x30])
        self.assertIsNone(targets(0x600))
        contents[table + 4] = 4
        self.assertIsNone(targets(0x800))

    def test_import_uses_its_actual_signed_stack_displacement(self):
        image = bytearray(192)
        struct.pack_into(">Q", image, 32, 64)
        struct.pack_into(">HH", image, 54, 56, 1)
        struct.pack_into(">II6Q", image, 64, 1, 5, 128, 0x1000, 0, 64, 64, 16)
        struct.pack_into(">I", image, 144, 0xf841fff0)  # std r2,-16(r1)
        self.assertEqual(saved_toc_slot(image, [{"stub": "0x1000"}]), -16)
        self.assertEqual(saved_toc_slot(image, []), 0)


class SpuSwitchTests(unittest.TestCase):
    def test_indexed_overlay_candidates_preserve_linear_match_order(self):
        offsets = [0x20, 0x24, 0xa0, 0x108, 0x120, 0x124, 0x184]
        ends, indices = overlay_candidates(offsets)
        for origin in (None, 0x80, 0x94):
            for pc in range(0, 0x380, 4):
                bucket = ((pc - (origin or 0)) % 128) // 4
                matching = [i for i in indices[ends[bucket]:ends[bucket + 1]]
                            if offsets[i] <= pc and (origin is None or pc - offsets[i] == origin)]
                linear = [i for i, off in enumerate(offsets) if off <= pc and
                          (pc - off == origin if origin is not None else (pc - off) % 128 == 0)]
                self.assertEqual(matching, linear)

    def test_absolute_switch_with_near_or_distant_bounds_check(self):
        base = 0x200
        origin = 0x80
        table = 0x84
        image = bytearray(256)
        struct.pack_into(">8I", image, 0, 0, 0, 0, 0, 0x30, 0, 0, 0x80000080)
        struct.pack_into(">2I", image, table, origin + 0xa0, origin + 0xc0)

        def op(offset, mnemonic, operands=""):
            return SimpleNamespace(addr=base + offset, mnemonic=mnemonic, operands=operands)

        dispatch = [op(table - 4, "bi", "$7"), op(table, "stop")]
        expected = {base + 0xa0, base + 0xc0}
        for guard in ("brnz", "binz"):
            with self.subTest(guard=guard):
                near = [op(0x70, "clgti", "$3, $2, 1"), op(0x74, guard, "$3, $9")]
                self.assertEqual(absolute_switch_targets(image, base, near + dispatch), expected)

        def distant(table_pointer, reg):
            head = [op(0x28, "clgti", "$3, $2, 1"), op(0x2c, "ila", f"$8, {table_pointer}"),
                    op(0x30, "brz", f"{reg}, {base + table - 4}")]
            return head + [op(offset, "nop") for offset in range(0x34, 0x80, 4)] + dispatch

        self.assertEqual(absolute_switch_targets(image, base, distant(origin + table, "$3")), expected)
        self.assertEqual(absolute_switch_targets(image, base, distant(origin + table + 4, "$3")), set())
        self.assertEqual(absolute_switch_targets(image, base, distant(origin + table, "$4")), set())

    def test_indirect_targets_after_inline_relative_table(self):
        code = bytearray(128)
        struct.pack_into(">3i", code, 64, 12, 32, -32)
        insns = [SimpleNamespace(mnemonic="bi", addr=60), SimpleNamespace(mnemonic="stop", addr=64)]
        self.assertEqual(switch_targets(code, 0, insns), {76, 96, 32})
        struct.pack_into(">i", code, 68, 4)  # Destination inside the table.
        self.assertEqual(switch_targets(code, 0, insns), set())


if __name__ == "__main__":
    unittest.main()
