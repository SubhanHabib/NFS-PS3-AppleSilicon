from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]


def body(source, signature):
    text = source[source.index(signature):]
    return text[:text.index("\n}\n")]


class DrawableSizeTest(unittest.TestCase):
    # The in-game menu covers the game and takes its view out of the window.
    # A setting changed there sized the drawable with no screen, at 1x: 874 x 402
    # on an iPhone 16 Pro, so every game resolution looked the same.
    def setUp(self):
        self.source = (ROOT / "apple" / "Mobile.mm").read_text()

    def test_no_drawable_size_without_a_screen(self):
        layout = body(self.source, "- (void)layoutSubviews {")
        self.assertIn("UIScreen *screen = self.window.windowScene.screen;", layout)
        self.assertLess(layout.index("if (!screen) return;"), layout.index("layer.drawableSize = pixels"))
        self.assertNotIn("contentScaleFactor", layout)

    def test_sized_again_back_in_the_window(self):
        moved = body(self.source, "- (void)didMoveToWindow {")
        self.assertIn("if (self.window) [self setNeedsLayout];", moved)

    def test_the_stats_follow_the_size(self):
        close = body(self.source, "- (void)closeGameMenu {")
        self.assertIn("[host updateStatsDetail];", close)
        layout = body(self.source, "- (void)viewDidLayoutSubviews {")
        self.assertIn("[self updateStatsDetail];", layout)


if __name__ == "__main__":
    unittest.main()
