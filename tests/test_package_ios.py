from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from build_app import package_ios  # noqa: E402


class PackageTests(unittest.TestCase):
    def bundle(self, tmp):
        app = tmp / "NFSPS3.app"
        (app / "extra").mkdir(parents=True)
        (app / "_CodeSignature").mkdir()
        (tmp / "main.c").write_text("int main(void) { return 0; }\n")
        subprocess.run(["cc", tmp / "main.c", "-o", app / "NFSPS3"], check=True)
        for name in ("Info.plist", "Assets.car", "THIRD_PARTY_NOTICES.txt", "extra/file.bin",
                     "_CodeSignature/CodeResources", "embedded.mobileprovision"):
            (app / name).write_text(name)
        return app

    def test_resources_are_packaged(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            package_ios(self.bundle(tmp), tmp)
            names = set(zipfile.ZipFile(tmp / "NFS-PS3-Recomps-development-unsigned.ipa").namelist())
            for name in ("NFSPS3", "Info.plist", "Assets.car", "THIRD_PARTY_NOTICES.txt", "extra/file.bin"):
                self.assertIn("Payload/NFSPS3.app/" + name, names)
            self.assertFalse(any("_CodeSignature" in n or "embedded.mobileprovision" in n for n in names))

    def test_missing_resources_stop_the_package(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            app = self.bundle(tmp)
            (app / "THIRD_PARTY_NOTICES.txt").unlink()
            with self.assertRaisesRegex(ValueError, "THIRD_PARTY_NOTICES.txt"):
                package_ios(app, tmp)


if __name__ == "__main__":
    unittest.main()
