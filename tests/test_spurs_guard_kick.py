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
class GuardKickTest(unittest.TestCase):
    def test_notify_that_opens_a_guard_restarts_its_chain(self):
        # Shift's PhysX chain stops at its closed guard while the race loads
        # (the walker gives a guard 20 s). The notify at the race start must
        # walk it again, or its jobs never set the physics thread's event flag.
        import prepare_runtime
        with tempfile.TemporaryDirectory() as tmp:
            prep = Path(tmp) / "prep"
            prepare_runtime.prepare(Path(os.environ["PS3RECOMP_DIR"]), prep)
            source = (prep / "cellSpurs.c").read_text()
            init = body(source, "s32 cellSpursJobGuardInitialize(")
            self.assertIn("s_jobguards[i].jc         = (u32)jc_ea;", init)
            notify = body(source, "s32 cellSpursJobGuardNotify(")
            opened = notify.index("s_jobguards[i].pending >= s_jobguards[i].reset && jc_resume_on()")
            self.assertLess(notify.index("s_jobguards[i].pending++;"), opened)
            self.assertLess(opened, notify.index('jc_start(s_jobguards[i].jc, "JobGuardNotify");'))
            # Declared before use, defined once.
            self.assertLess(source.index("static s32 jc_start(u64 jc_ea, const char* who);"),
                            source.index("s32 cellSpursJobGuardNotify("))
            self.assertEqual(source.count("static s32 jc_start(u64 jc_ea, const char* who)\n{"), 1)
            # A chain given up at a guard resumes there (spurs-jobchain-resume.patch).
            self.assertIn("if (!jg_wait(g_ea)) { JC_STOP_AT(pc); return; }", source)

    def test_cmake_rebuilds_on_the_patch(self):
        self.assertIn("tools/patches/spurs-guard-kick.patch", (ROOT / "CMakeLists.txt").read_text())


if __name__ == "__main__":
    unittest.main()
