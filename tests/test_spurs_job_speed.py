import os
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))


def body(source, signature):
    text = source[source.index(signature):]
    return text[:text.index("\n}\n")]


@unittest.skipUnless(os.environ.get("PS3RECOMP_DIR"), "requires the SDK")
class JobSpeedTest(unittest.TestCase):
    # Shift's race runs one 40 KB job ~10,000 times a second. Each run hashed
    # the whole binary and moved ~1 MB through three local-store copies.
    def setUp(self):
        import prepare_runtime
        self.tmp = tempfile.TemporaryDirectory()
        prep = Path(self.tmp.name) / "prep"
        prepare_runtime.prepare(Path(os.environ["PS3RECOMP_DIR"]), prep)
        self.workload = (prep / "spu_workload.c").read_text()
        self.job = (prep / "spurs_job.c").read_text()

    def tearDown(self):
        self.tmp.cleanup()

    def test_a_known_binary_is_not_hashed_again(self):
        dispatch = body(self.workload, "int spu_workload_dispatch_job(")
        self.assertIn("uint64_t fp = job_fingerprint(image, image_size);", dispatch)
        cache = body(self.workload, "static uint64_t job_fingerprint(")
        # A hit needs the same address, size and bytes.
        self.assertIn("s_job_fp[i].image == image && s_job_fp[i].size == size &&", cache)
        self.assertIn("memcmp(s_job_fp[i].copy, image, size) == 0", cache)
        # Published only after the entry is written.
        self.assertLess(cache.index("s_job_fp[m].copy  = copy;"),
                        cache.index("atomic_store_explicit(&s_job_fp_n, m + 1, memory_order_release);"))

    def test_the_job_is_staged_in_the_context(self):
        run = body(self.job, "int spu_run_spurs_job(")
        self.assertNotIn("calloc(", run)
        self.assertNotIn("free(ls)", run)
        self.assertNotIn("memcpy(ctx.ls, ls, SPU_LS_SIZE);", run)
        self.assertLess(run.index("spu_context_init(&ctx, 0);"), run.index("uint8_t* ls = ctx.ls;"))
        self.assertLess(run.index("uint8_t* ls = ctx.ls;"), run.index("memcpy(ls, vm_base + ea_bin, size_bin);"))
        self.assertEqual(run.count("spu_context ctx;"), 1)
        # The kept copy is made only once a title polls a chain's store.
        self.assertIn("if (s_job_ls_wanted) {\n        memcpy(s_job_ls, ctx.ls, SPU_LS_SIZE);", run)
        poll = body(self.job, "const uint8_t* spurs_job_ls_for_handle(")
        self.assertLess(poll.index("handle != g_spurs_job_ls_handle"), poll.index("s_job_ls_wanted = 1;"))

    def test_cmake_builds_the_patched_files(self):
        cmake = (ROOT / "CMakeLists.txt").read_text()
        self.assertIn("tools/patches/spu-job-fingerprint-cache.patch", cmake)
        self.assertIn("tools/patches/spurs-job-staging.patch", cmake)
        self.assertIn("runtime/spu/spurs_job.c", cmake)


if __name__ == "__main__":
    unittest.main()
