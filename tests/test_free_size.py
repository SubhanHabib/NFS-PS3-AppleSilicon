import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

HARNESS = r"""
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <sys/statvfs.h>
typedef int32_t s32; typedef uint32_t u32; typedef uint64_t u64;
#define CELL_OK 0
#define CELL_EFAULT 0x8001002D
#define CELL_FS_MAX_FS_PATH_LENGTH 1024
static char root[512];
static const char* gpath(const char* p) { return p; }
/* The mapped folder does not exist yet (first boot), so the patch must walk up to a parent. */
static int translate_path(const char* p, char* out, size_t n) { snprintf(out, n, "%%s/not/made/yet%%s", root, p); return 0; }
static u64 got_blocks; static u32 got_size;
static void vm_write64(u32 a, u64 v) { (void)a; got_blocks = v; }
static void vm_write32(u32 a, u32 v) { (void)a; got_size = v; }
%s
int main(int argc, char** argv)
{
    snprintf(root, sizeof root, "%%s", argv[1]);
    u32 bs; u64 n;
    if (cellFsGetFreeSize("/dev_hdd0/", &bs, &n) != CELL_OK) return 2;
    struct statvfs v;
    if (statvfs(root, &v) != 0) return 3;
    printf("%%llu %%llu %%u\n", (unsigned long long)got_blocks,
           (unsigned long long)((u64)v.f_bavail * v.f_frsize / 4096), got_size);
    return 0;
}
"""


@unittest.skipUnless(sys.platform == "darwin" and os.environ.get("PS3RECOMP_DIR"), "requires the Apple SDK")
class FreeSizeTest(unittest.TestCase):
    def test_reports_host_free_space(self):
        import prepare_runtime
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            prepare_runtime.prepare(Path(os.environ["PS3RECOMP_DIR"]), tmp / "prep")
            source = (tmp / "prep/cellFs.c").read_text()
            body = re.search(r"s32 cellFsGetFreeSize\(.*?\n}\n", source, re.S).group(0)
            (tmp / "t.c").write_text(HARNESS % body)
            subprocess.run(["xcrun", "clang", "-w", "-o", tmp / "t", tmp / "t.c"], check=True)
            out = subprocess.run([tmp / "t", tmp], check=True, capture_output=True, text=True).stdout
            got, want, size = map(int, out.split()[-3:])
            self.assertEqual(size, 4096)
            self.assertNotEqual(got, 1024 * 1024 * 1024 // 4096, "still the fixed 1 GB")
            self.assertLess(abs(got - want), 64 * 256, "more than 64 MB away from statvfs")


if __name__ == "__main__":
    unittest.main()
