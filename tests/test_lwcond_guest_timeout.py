import os
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))


@unittest.skipUnless(os.environ.get("PS3RECOMP_DIR"), "requires the SDK")
class LwcondGuestTimeoutTest(unittest.TestCase):
    def test_poll_wait_reports_guest_timeout(self):
        # Shift's 1 ms timed wait passes exactly the 1 ms poll cap and loops until ETIMEDOUT.
        import prepare_runtime
        with tempfile.TemporaryDirectory() as tmp:
            prep = Path(tmp) / "prep"
            prepare_runtime.prepare(Path(os.environ["PS3RECOMP_DIR"]), prep)
            source = (prep / "ppu_sysprx.cpp").read_text()
            wait = source[source.index("static void sys_lwcond_wait(ppu_context* ctx)"):]
            wait = wait[:wait.index("\nstatic void sys_ppu_thread_get_id(")]
            poll = wait[wait.index("} else if (!strict) {"):wait.index("if (lws) s_lws_strict++;")]
            self.assertIn("timeout_us && (long long)timeout_us <= cap_us;", poll)
            self.assertIn("else if (guest_cap) { rc_ret = (int)0x8001000Bu;", poll)
            self.assertIn("ctx->gpr[3] = (uint64_t)(int64_t)(int32_t)rc_ret;", wait)


if __name__ == "__main__":
    unittest.main()
