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
class JobBatchTest(unittest.TestCase):
    def test_a_run_of_jobs_shares_the_pool(self):
        # Shift's "Fragment Patcher" chain (maxContention 5, maxGrab 8) gets
        # four jobs at a time, ~3,750 times a second, and the frame waits on
        # them. A run of JOB commands now goes to a pool made once.
        import prepare_runtime
        with tempfile.TemporaryDirectory() as tmp:
            prep = Path(tmp) / "prep"
            prepare_runtime.prepare(Path(os.environ["PS3RECOMP_DIR"]), prep)
            source = (prep / "cellSpurs.c").read_text()
            # The chain keeps its maxContention from both create calls.
            self.assertIn("u16 max_cont;", source)
            self.assertIn("jc_set_max_cont((u32)jc_ea, vm_read32((u32)attr_ea + JCATTR_MAX_CONT));",
                          body(source, "s32 cellSpursCreateJobChainWithAttribute("))
            self.assertIn("jc_set_max_cont((u32)jc_ea, maxContention);",
                          body(source, "s32 cellSpursCreateJobChain("))
            walk = body(source, "static void jc_execute(")
            job = walk[walk.index("/* JOB */"):walk.index("jc_run_one_job((u32)(cmd & ~7ull), jobs++, size_desc);")]
            # Only chains that allow more than one SPU, up to maxGrab jobs.
            self.assertIn("if (max_cont > 1 && max_grab > 1 && jb_helpers()) {", job)
            self.assertIn("if (!c2 || (c2 & 7)) break;", job)
            self.assertIn("jb_go(&r, (int)(m < (u32)max_cont ? m : (u32)max_cont) - 1)", job)
            # One completion per job, in order, with that job's mailbox.
            loop = job[job.index("for (u32 k = 0; k < m; k++)"):]
            self.assertLess(loop.index("g_spurs_job_mbox       = r.mbox[k];"), loop.index("jc_signal_done(jc_ea);"))
            self.assertIn("pc += 8u * m;", job)
            take = body(source, "static void jb_take(")
            self.assertIn("r->mbox[k]  = g_spurs_job_mbox;", take)
            self.assertIn("atomic_fetch_add(&r->next, 1u)", take)
            go = body(source, "static int jb_go(")
            # Busy pool: the caller runs its jobs itself; the run outlives no helper.
            self.assertIn("pthread_mutex_trylock(&jb_busy) != 0) return 0;", go)
            self.assertLess(go.index("jb_cur = NULL;"), go.index("while (atomic_load(&r->refs) > 0)"))
            self.assertLess(go.index("while (atomic_load(&r->refs) > 0)"), go.index("pthread_mutex_unlock(&jb_busy);\n    return 1;"))
            helper = body(source, "static void* jb_helper(")
            self.assertLess(helper.index("atomic_fetch_add(&r->refs, 1);"), helper.index("pthread_mutex_unlock(&jb_lock);"))
            # JOBLIST uses the pool too, else makes its threads as before.
            run = body(source, "static void jl_run(")
            self.assertIn("const int pooled = t > 1 && jb_go(&r, t - 1);", run)
            self.assertIn("if (!pooled) jl_worker(&w);", run)
            self.assertLess(source.index("static int jb_go("), source.index("static void jl_run("))

    def test_cmake_rebuilds_on_the_patch(self):
        self.assertIn("tools/patches/spurs-job-batch.patch", (ROOT / "CMakeLists.txt").read_text())


if __name__ == "__main__":
    unittest.main()
