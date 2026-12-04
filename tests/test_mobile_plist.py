from pathlib import Path
import plistlib
import unittest

ROOT = Path(__file__).resolve().parents[1]


class MobilePlistTest(unittest.TestCase):
    # Without this key iOS holds every iPhone app at 60 Hz, so the
    # Unlocked frame rate could not go past 60 on a 120 Hz iPhone.
    def test_iphone_can_present_above_60(self):
        text = (ROOT / "apple" / "Mobile.plist.in").read_text()
        plist = plistlib.loads(text.replace("${", "x{").encode())
        self.assertIs(plist.get("CADisableMinimumFrameDurationOnPhone"), True)


if __name__ == "__main__":
    unittest.main()
