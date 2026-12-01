import os
from pathlib import Path
import re
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))


@unittest.skipUnless(os.environ.get("PS3RECOMP_DIR"), "requires the SDK")
class MsgDialogButtonsTest(unittest.TestCase):
    def test_firmware_button_codes(self):
        import prepare_runtime
        with tempfile.TemporaryDirectory() as tmp:
            prep = Path(tmp) / "prep"
            prepare_runtime.prepare(Path(os.environ["PS3RECOMP_DIR"]), prep)
            header = (prep / "cellMsgDialog.h").read_text()
            codes = dict(re.findall(r"#define CELL_MSGDIALOG_BUTTON_(\w+)\s+\(?(-?\d+)\)?", header))
            # Close answers NONE; a title's callback reads -1 as "closed by the program".
            self.assertEqual(codes["NONE"], "-1")
            self.assertEqual(codes["INVALID"], "0")
            self.assertEqual((codes["OK"], codes["NO"], codes["ESCAPE"]), ("1", "2", "3"))
            # The prepared source must pick up this header, not the SDK's.
            self.assertIn('#include "cellMsgDialog.h"', (prep / "cellMsgDialog.c").read_text())

    def test_old_object_gets_rebuilt(self):
        # v59 kept a cellMsgDialog.c.o from before the header was added: the depfile only
        # names the SDK's header. Preparing again must leave the .c newer than the header.
        import prepare_runtime
        with tempfile.TemporaryDirectory() as tmp:
            prep = Path(tmp) / "prep"
            prepare_runtime.prepare(Path(os.environ["PS3RECOMP_DIR"]), prep)
            source, header = prep / "cellMsgDialog.c", prep / "cellMsgDialog.h"
            os.utime(source, (1_000_000, 1_000_000))
            prepare_runtime.prepare(Path(os.environ["PS3RECOMP_DIR"]), prep)
            self.assertGreaterEqual(source.stat().st_mtime, header.stat().st_mtime)


if __name__ == "__main__":
    unittest.main()
