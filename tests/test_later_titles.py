from pathlib import Path
import hashlib
import json
import re
import struct
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "apple/LaterTitles.c"
SUFFIX = bytes.fromhex("6759659904250490566427499489741A")


def nid(name):
    return struct.unpack("<I", hashlib.sha1(name.encode() + SUFFIX).digest()[:4])[0]


class LaterTitlesTests(unittest.TestCase):
    def rows(self):
        return [(int(v, 16), name, fn) for v, name, fn in
                re.findall(r'\{0x([0-9A-F]{8})u, "([^"]+)", (\w+)\}', SOURCE.read_text())]

    def test_named_nids_match_their_names(self):
        rows = self.rows()
        self.assertGreater(len(rows), 80)
        self.assertEqual(len({v for v, _, _ in rows}), len(rows))
        for value, name, _ in rows:
            if "." not in name:
                self.assertEqual(value, nid(name), name)

    def test_compiles_and_registers_every_entry(self):
        with tempfile.TemporaryDirectory() as tmp:
            harness = Path(tmp) / "harness.c"
            harness.write_text(r'''
#include <stdint.h>
#include <stdio.h>
static unsigned count;
static const void *spurs_seen;
void ps3_hle_register(uint32_t nid, const char *name, void *handler) {
    typedef uint64_t (*fn)(uint64_t, uint64_t, uint64_t, uint64_t, uint64_t, uint64_t, uint64_t, uint64_t);
    printf("%08X %s %016llX\n", nid, name, (unsigned long long)((fn)handler)(0x1000, 0x2000, 0, 0, 0, 0, 0, 0));
    ++count;
}
int32_t cellSpursInitializeWithAttribute(void *spurs, const void *attr) { spurs_seen = attr; return (int32_t)(uintptr_t)spurs == 0x1000 ? 0 : -1; }
int main(void) { return count == 0 || spurs_seen != (const void *)0x2000; }
''')
            binary = Path(tmp) / "harness"
            subprocess.run(["cc", "-std=c11", "-Wall", "-Werror", SOURCE, harness, "-o", binary], check=True)
            out = subprocess.run([binary], check=True, capture_output=True, text=True).stdout.split("\n")
            results = {line.split()[1]: line.split()[2] for line in out if line}
            self.assertEqual(len(results), len(self.rows()))
            self.assertEqual(results["cellSpursInitializeWithAttribute2"], "0000000000000000")
            self.assertEqual(results["sceNpManagerRequestTicket2"], "FFFFFFFF8002AA0C")
            self.assertEqual(results["cellMusicFinalize2"], "0000000000000000")
            self.assertEqual(results["sys_prx_load_module"], "FFFFFFFF8001112E")


if __name__ == "__main__":
    unittest.main()
