import os
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))


@unittest.skipUnless(os.environ.get("PS3RECOMP_DIR"), "requires the SDK")
class ChainDoneTaskQueueTest(unittest.TestCase):
    def test_chain_done_skips_task_queues(self):
        # Shift's slab memory manager thread quits on an event with code 0, and
        # the job-chain "work done" broadcast is one. Its queue is attached on a
        # dynamic port, for the SPU task's requests only.
        import prepare_runtime
        with tempfile.TemporaryDirectory() as tmp:
            prep = Path(tmp) / "prep"
            prepare_runtime.prepare(Path(os.environ["PS3RECOMP_DIR"]), prep)
            source = (prep / "cellSpurs.c").read_text()
            attach = source[source.index("s32 cellSpursAttachLv2EventQueue("):]
            attach = attach[:attach.index("\n}\n")]
            marked = attach.index("s_spurs_task_queue[s_spurs_task_queue_n] = queue;")
            self.assertLess(marked, attach.index("s_spurs_event_queue[s_spurs_event_queue_n++] = queue;"))
            self.assertIn("if (isDynamic && queue", attach)
            done = source[source.index("static void jc_signal_done("):]
            done = done[:done.index("\n}\n")]
            loop = done[done.index("for (int i = 0; i < s_spurs_event_queue_n; i++) {"):]
            self.assertLess(loop.index("if (spurs_is_task_queue(s_spurs_event_queue[i])) continue;"),
                            loop.index("sys_event_queue_push_by_id("))

    def test_cmake_rebuilds_on_the_patch(self):
        self.assertIn("tools/patches/spurs-chain-done-task-queues.patch", (ROOT / "CMakeLists.txt").read_text())


if __name__ == "__main__":
    unittest.main()
