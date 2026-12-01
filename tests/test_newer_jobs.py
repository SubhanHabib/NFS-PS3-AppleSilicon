"""Newer-header EA jobs (Most Wanted 2012, Rivals)."""
from pathlib import Path
import struct
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from lift_overlays import code_start, job_lookup_source, newer_jobs, sized_jobs  # noqa: E402

ILA = [0x42000002 | (n << 7) for n in (1, 2, 3, 4)]


def newer_header(entry, size):
    return struct.pack(">12I", *ILA, entry, size, 0x20, 0x80000000, size + 0x40, 3, 1, 0x55011055)


class NewerJobTests(unittest.TestCase):
    def test_found_after_the_older_jobs_and_start_at_0x30(self):
        elf = bytearray(0x400)
        elf[0x80:0xB0] = newer_header(0x40, 0x100)
        older = struct.pack(">8I", *ILA, 0x40, 0x100, 0, 0x80000080)
        elf[0x200:0x220] = older
        self.assertEqual(newer_jobs(bytes(elf)), [(0x80, None, 0x100, 0x40)])
        self.assertEqual(sized_jobs(bytes(elf), None), [(0x200, None, 0x100, 0x40)])
        self.assertEqual(code_start(bytes(elf), 0x80), 0x30)
        self.assertEqual(code_start(bytes(elf), 0x200), 0x20)

    def test_rejects_other_tags_and_sizes(self):
        elf = bytearray(0x400)
        elf[0x80:0xB0] = newer_header(0x40, 0x100)
        elf[0x80 + 44:0x80 + 48] = struct.pack(">I", 0x55011056)
        elf[0x180:0x1B0] = newer_header(0x20, 0x100)    # entry inside the header
        self.assertEqual(newer_jobs(bytes(elf)), [])

    def test_lookup_checks_from_the_code_start(self):
        args = dict(name="mostwanted_job31", va=0x10000, base=0, size=0x100, origin=None, entry_fn="entry->func",
                    rc_decl="", bucket_ends=[0] * 33, function_indices=[])
        self.assertIn("ctx->ls + load + 0x30, original + 0x30, 128", job_lookup_source(**args, code=0x30))
        self.assertNotIn("0x30", job_lookup_source(**args).replace("0x30,", ""))
        self.assertIn("ctx->ls + load + 0x20, original + 0x20, 128", job_lookup_source(**args))
        self.assertEqual(job_lookup_source(**args).count("& 127u) / 4"), 1)
        self.assertEqual(job_lookup_source(**args, align=16).count("& 15u) / 4"), 1)
        self.assertEqual(job_lookup_source(**args, align=16, hint=False).count("& 15u) / 4"), 1)


if __name__ == "__main__":
    unittest.main()
