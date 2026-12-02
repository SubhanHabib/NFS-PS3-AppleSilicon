"""Small compiler regressions using synthetic ELF metadata and branch tables."""
from pathlib import Path
import struct
import sys
from types import SimpleNamespace
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from lift_ppu import executable_end, lr_inline_switch, saved_toc_slot
from lift_overlays import absolute_switch_targets, fmod_plugins, overlay_candidates, switch_targets, unrolled_store_targets, linked_branch_targets
from lift_spu_segments import indirect_entries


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
    def test_sixteen_byte_buckets_for_plugins(self):
        ends, indices = overlay_candidates([0x0, 0x10, 0x14, 0x24, 0x3c], 16)
        self.assertEqual(ends, [0, 2, 4, 4, 5])
        self.assertEqual(indices, [0, 1, 2, 3, 4])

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
        # Rivals job 58: another value in descriptor word 4, same linked origin.
        struct.pack_into(">I", image, 16, 0x100)
        self.assertEqual(absolute_switch_targets(image, base, distant(origin + table, "$3")), expected)

    def test_computed_jump_into_unrolled_stores(self):
        # EA job start-up (Most Wanted job 11): the BSS clear jumps into a run of stqd.
        base = 0x400
        image = bytearray(0x100)
        struct.pack_into(">I", image, 28, 0x80000080)

        def op(offset, mnemonic, operands=""):
            return SimpleNamespace(addr=base + offset, mnemonic=mnemonic, operands=operands)

        def job(end, sub="sf $13, $14, $13", stores=16):
            head = [op(0x78, "andi", "$12, $11, 255"), op(0x7c, "ila", f"$13, {end}"),
                    op(0x80, "roti", "$14, $12, -2"), op(0x84, *sub.split(" ", 1)), op(0x88, "binz", "$12, $13")]
            run = [op(0xd4 - 4 * k, "stqd", f"$2, {16 * k}($8)") for k in range(stores, 0, -1)]
            return head + run + [op(0xd4, "a", "$8, $8, $12"), op(0xd8, "bi", "$0")]

        expected = {base + off for off in range(0x94, 0xd8, 4)}
        self.assertEqual(unrolled_store_targets(image, base, job(0x80 + 0xd4)), expected)
        self.assertEqual(unrolled_store_targets(image, base, job(0x80 + 0xd6)), set())  # not a word
        self.assertEqual(unrolled_store_targets(image, base, job(0x80 + 0xd4, stores=1)), set())
        self.assertEqual(unrolled_store_targets(image, base, job(0x80 + 0xd4, sub="ai $13, $13, 4")), set())

    def test_branch_through_linked_address(self):
        # Rivals job 37: "ila $2, ADDR; bihz $80, $2" and "ila $2, ADDR; bi $2", linked at 0x80.
        base = 0
        image = bytearray(0x4000)
        struct.pack_into(">I", image, 28, 0x80000080)

        def op(offset, mnemonic, operands=""):
            return SimpleNamespace(addr=base + offset, mnemonic=mnemonic, operands=operands)

        insns = [op(0x3228, "ila", "$2, 0x32B0"), op(0x322c, "bi", "$2"),
                 op(0x3248, "xsbh", "$80, $30, $0"), op(0x324c, "lnop"), op(0x3250, "ila", "$2, 0x32D8"),
                 op(0x3254, "bihz", "$80, $2"),
                 op(0x3260, "ila", "$2, 0x3300"), op(0x3264, "ai", "$2, $2, 4"), op(0x3268, "bi", "$2"),
                 op(0x3270, "ila", "$2, 0x32FA"), op(0x3274, "bi", "$2")]
        self.assertEqual(linked_branch_targets(image, base, insns), {0x3230, 0x3258})

    def test_indirect_targets_after_inline_relative_table(self):
        code = bytearray(128)
        struct.pack_into(">3i", code, 64, 12, 32, -32)
        insns = [SimpleNamespace(mnemonic="bi", addr=60), SimpleNamespace(mnemonic="stop", addr=64)]
        self.assertEqual(switch_targets(code, 0, insns), {76, 96, 32})
        struct.pack_into(">i", code, 68, 4)  # Destination inside the table.
        self.assertEqual(switch_targets(code, 0, insns), set())


def spu_plugin_elf(spu_name, entry=0x98, machine=23):
    """A minimal SPU ELF like Shift's FMOD plugins: one code segment at vaddr 0x80 (file 0x100),
    a .note.spu_name and a .shstrtab."""
    elf = bytearray(0x380)
    elf[:7] = b"\x7fELF\x01\x02\x01"
    struct.pack_into(">HHIIII", elf, 16, 2, machine, 1, entry, 52, 0x300)
    struct.pack_into(">HHHHHH", elf, 40, 52, 32, 1, 40, 3, 2)
    struct.pack_into(">8I", elf, 52, 1, 0x100, 0x80, 0x80, 0x80, 0x80, 5, 0x80)
    struct.pack_into(">III", elf, 0x200, 8, 32, 1)
    elf[0x20c:0x214] = b"SPUNAME\0"
    elf[0x214:0x214 + len(spu_name)] = spu_name
    names = b"\0.note.spu_name\0.shstrtab\0"
    elf[0x280:0x280 + len(names)] = names
    struct.pack_into(">10I", elf, 0x328, 1, 7, 0, 0, 0x200, 0x34, 0, 0, 4, 0)
    struct.pack_into(">10I", elf, 0x350, 16, 3, 0, 0, 0x280, len(names), 0, 0, 1, 0)
    return bytes(elf)


class FmodPluginTests(unittest.TestCase):
    def test_codec_and_dsp_plugins_become_relocatable_jobs(self):
        ppu = bytearray(0x100)
        ppu[:7] = b"\x7fELF\x01\x02\x01"
        struct.pack_into(">H", ppu, 18, 21)  # PPU ELF: skipped
        blob = (bytes(ppu) + spu_plugin_elf(b"PS3_codec_mpeg_init") + spu_plugin_elf(b"fmodex_spu") +
                spu_plugin_elf(b"PS3_dsp_echo", entry=0x150) + spu_plugin_elf(b"PS3_dsp_lowpass", entry=0x88) +
                b"\x7fELF\x01\x02\x01\0\0")  # truncated: skipped
        codec, dsp = 0x100, 0x100 + 2 * 0x380
        self.assertEqual(fmod_plugins(blob), [(codec + 0x100, None, 0x80, 0x18, 0x10, 0, 16)])
        blob = blob.replace(spu_plugin_elf(b"PS3_dsp_echo", entry=0x150), spu_plugin_elf(b"PS3_dsp_echo", entry=0xB0))
        self.assertEqual(fmod_plugins(blob), [(codec + 0x100, None, 0x80, 0x18, 0x10, 0, 16),
                                              (dsp + 0x100, None, 0x80, 0x30, 0x10, 0, 16)])



class SpuIndirectEntryTests(unittest.TestCase):
    def test_code_after_an_exit_starts_a_function(self):
        # Shift image 33: stubs at 0x3258, 0x3268, 0x11370 and 0x18F90 are reached only through
        # pointers. 0x11318 is a branch target behind nop padding; 0x3260 and 0x11374 fall through.
        code = {0x3254: "bi", 0x3258: "il", 0x325c: "lnop", 0x3260: "ila", 0x3264: "br", 0x3268: "il",
                0x11310: "br", 0x11314: "lnop", 0x11318: "nop", 0x1131c: "hbr",
                0x11368: "bi", 0x1136c: "lnop", 0x11370: "il", 0x11374: "lnop", 0x11378: "ila",
                0x18f88: "bi", 0x18f8c: "lnop", 0x18f90: "il", 0x18f94: "stqd", 0x18f98: "brz"}
        by_addr = {a: SimpleNamespace(addr=a, mnemonic=m) for a, m in code.items()}
        self.assertEqual(indirect_entries(by_addr), {0x3258, 0x3268, 0x1131c, 0x11370, 0x18f90})

if __name__ == "__main__":
    unittest.main()
