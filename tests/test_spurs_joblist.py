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
class JobListTest(unittest.TestCase):
    def test_the_walker_runs_every_job_in_a_list(self):
        # Shift's rigid-body chains are GUARD, JOB, SYNC, JOBLIST, SYNC, ...
        # The walker stepped over the JOBLIST, so the jobs in it never ran.
        import prepare_runtime
        with tempfile.TemporaryDirectory() as tmp:
            prep = Path(tmp) / "prep"
            prepare_runtime.prepare(Path(os.environ["PS3RECOMP_DIR"]), prep)
            source = (prep / "cellSpurs.c").read_text()
            walk = body(source, "static void jc_execute(")
            joblist = walk[walk.index("if (op == 6) {"):walk.index("if (op == 7) {")]
            # CellSpursJobList: numJobs, sizeOfJob, then the 64-bit EA.
            self.assertIn("u32 n      = vm_read32(jl), stride = vm_read32(jl + 4);", joblist)
            self.assertIn("u32 base   = (u32)vm_read64(jl + 8);", joblist)
            self.assertIn("jl_run(jc_ea, base, stride, n);", joblist)
            self.assertIn("jobs += (int)n;", joblist)
            self.assertIn("idle = 0;", joblist)
            # The list's jobs are independent: several host threads take them
            # from one counter, and the walker waits for all before the SYNC.
            run = body(source, "static void jl_run(")
            self.assertLess(run.index("pthread_create(&th[started], &a, jl_worker, &w)"), run.index("jl_worker(&w);"))
            self.assertLess(run.index("jl_worker(&w);"), run.index("pthread_join(th[i], NULL);"))
            worker = body(source, "static void* jl_worker(")
            self.assertIn("atomic_fetch_add(&w->next, 1u)", worker)
            self.assertIn("jc_run_one_job(w->base + k * w->stride, (int)k, w->stride);", worker)
            self.assertLess(source.index("static void jl_run("), source.index("static void jc_execute("))
            self.assertIn("pc += 8; continue;", joblist)
            self.assertNotIn("nested arrays TODO", walk)
            # Handled before the op 7 commands and the fall-through.
            self.assertLess(walk.index("if (op == 6) {"), walk.index("/* GUARD */"))

    def test_cmake_rebuilds_on_the_patch(self):
        self.assertIn("tools/patches/spurs-joblist.patch", (ROOT / "CMakeLists.txt").read_text())


if __name__ == "__main__":
    unittest.main()
