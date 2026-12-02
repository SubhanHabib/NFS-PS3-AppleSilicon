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
class SurfaceRecycleTest(unittest.TestCase):
    def test_a_full_table_recycles_an_idle_target(self):
        # Shift fills 64 colour targets in its menus. Every draw into a target
        # made after that was dropped, so the race's post-effect read a target
        # nothing had drawn: the garbled, still race picture.
        import prepare_runtime
        with tempfile.TemporaryDirectory() as tmp:
            prep = Path(tmp) / "prep"
            prepare_runtime.prepare(Path(os.environ["PS3RECOMP_DIR"]), prep)
            source = (prep / "rsx_draw_engine.c").read_text()
            self.assertIn("#define ENG_MAX_SURFACES   128", source)
            get = body(source, "static u32 eng_surface_get(")
            # A hit and a new target both count as a use.
            self.assertIn("g.surfaces[i].used = g.frames;\n                return i;", get)
            self.assertIn("s->used = g.frames;", get)
            full = get.index("if (g.n_surfaces >= ENG_MAX_SURFACES) {")
            self.assertLess(full, get.index("slot = eng_surface_idle();"))
            # A failed create on a recycled slot must not hand back the old target.
            self.assertIn("return (!recycled && slot < g.n_surfaces", get)
            idle = body(source, "static u32 eng_surface_idle(void)")
            self.assertIn("i == g.last_present_surface", idle)
            self.assertIn("g.display_buffers[d].valid", idle)
            self.assertIn("age < ENG_SURFACE_IDLE", idle)
            self.assertLess(source.index("static u32 eng_surface_idle(void)"),
                            source.index("static u32 eng_surface_get("))
            # Sampling a target keeps it.
            bind = body(source, "static u32 sink_bind_textures(")
            self.assertIn("g.surfaces[sampled].used = g.frames;", bind)

    def test_cmake_rebuilds_on_the_patch(self):
        self.assertIn("tools/patches/rsx-surface-recycle.patch", (ROOT / "CMakeLists.txt").read_text())


if __name__ == "__main__":
    unittest.main()
