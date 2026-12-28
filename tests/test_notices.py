"""The licence list says what is really in the download and the install."""
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
NOTICES = (ROOT / "docs" / "THIRD-PARTY-NOTICES.md").read_text(encoding="utf-8")


class NoticesMatch(unittest.TestCase):
    def test_every_locked_library_is_listed_at_its_version(self):
        lock = (ROOT / "requirements.lock").read_text(encoding="utf-8")
        pins = re.findall(r"^([a-z][\w.-]*)==([^\s;\\]+)", lock, re.M)
        self.assertGreater(len(pins), 5)
        section = NOTICES[NOTICES.index("## 2."):NOTICES.index("Optional, installed")]
        self.assertEqual(sorted(re.findall(r"^\| ([a-z][\w-]*) \| ([^ |]+) \|", section, re.M)),
                         sorted(pins))

    def test_every_copied_library_is_listed_with_its_licence_beside_it(self):
        for folder in (ROOT / "courseforge" / "web" / "vendor").iterdir():
            with self.subTest(folder=folder.name):
                self.assertTrue((folder / "LICENSE").is_file())
                version = re.search(r"\d+\.\d+\.\d+",
                                    (folder / "VERSION.txt").read_text(encoding="utf-8")).group()
                self.assertRegex(NOTICES, rf"\| {re.escape(version)} \|[^\n]*"
                                          rf"courseforge/web/vendor/{folder.name}`")


if __name__ == "__main__":
    unittest.main()
