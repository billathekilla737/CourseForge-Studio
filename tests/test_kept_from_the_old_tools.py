"""Protections the older scripts had, and the Studio has to have too."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from courseforge import config, libs, secrets, server
from courseforge.identity import NameMap
from courseforge.pseudonym import Pseudonymizer

try:
    import pymupdf
except ImportError:
    pymupdf = None

TOKEN = "7~" + "a" * 40
CLASS = [{"id": 1, "name": "Pat Doe", "login_id": "M11112222", "sis_user_id": "100.M11112222"},
         {"id": 2, "name": "Sam Poe", "login_id": "M33334444", "sis_user_id": "100.M33334444"}]


class IdNumbers(unittest.TestCase):
    def setUp(self):
        self.p = Pseudonymizer(CLASS)

    def test_an_id_from_the_class_list_goes_however_it_is_typed(self):
        for typed in ("11112222", "M11112222", "m11112222", "100.M11112222", "33334444"):
            self.assertNotIn(typed[-8:], self.p.scrub_roster(f"Essay\n{typed}\nMy topic is"))
        self.assertNotIn("11112222", self.p.scrub_filename("essay_11112222.docx"))

    def test_a_labelled_number_goes(self):
        for typed in ("Student ID: 12345678", "student id 123456789", "ID# 12345678", "ID 1234567"):
            self.assertNotRegex(self.p.scrub_roster(typed), r"\d{7}")

    def test_numbers_that_are_work_stay(self):
        for typed in ("x = 16777216", "the answer is 12345678", "grid 10000001", "valid 1234567"):
            self.assertEqual(self.p.scrub_roster(typed), typed)


class LongestId(unittest.TestCase):
    def test_the_assistant_and_inbox_swap_the_digits_too(self):
        names = NameMap("1", CLASS)
        self.assertNotIn("33334444", names.mask("it is 33334444 I think").text)


class TokenFiles(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        for name, value in (("HOME", str(self.home)), ("APPDATA", str(self.home / "roam")),
                            ("LOCALAPPDATA", str(self.home / "local")), ("XDG_CONFIG_HOME", str(self.home / "cfg"))):
            p = mock.patch.dict(os.environ, {name: value})
            p.start()
            self.addCleanup(p.stop)
        os.environ.pop("CANVAS_TOKEN", None)
        self.cfg = config.Config()
        self.cfg.base_url = "https://canvas.test"
        p = mock.patch.object(config, "APP_DIR", self.home / "app")
        p.start()
        self.addCleanup(p.stop)

    @unittest.skipIf(secrets.IS_WINDOWS, "Windows encrypts it")
    def test_a_chosen_file_is_private_and_read_back(self):
        self.cfg.token_path = str(self.home / "mine" / "token.txt")
        path = self.cfg.save_token(TOKEN)
        self.assertEqual(path.stat().st_mode & 0o077, 0)
        self.assertEqual(self.cfg.token(), TOKEN)

    @unittest.skipIf(secrets.IS_WINDOWS, "Windows can write one")
    def test_a_name_only_windows_can_encrypt_is_refused(self):
        self.cfg.token_path = str(self.home / "t.enc")
        with self.assertRaises(secrets.TokenError):
            self.cfg.save_token(TOKEN)
        self.assertFalse((self.home / "t.enc").exists())

    def test_signing_out_leaves_no_copy_an_older_app_made(self):
        app = server.App.__new__(server.App)
        app.cfg = self.cfg
        saved = self.cfg.save_token(TOKEN)
        old = self.home / "Documents" / "canvas-work" / "canvas.token"
        old.parent.mkdir(parents=True)
        old.write_text("7~" + "b" * 40)
        out = app.forget_tokens(False)
        self.assertEqual(out["removed"], [str(old)])
        self.assertEqual(self.cfg.token(), TOKEN)
        old.write_text("7~" + "b" * 40)
        app.forget_tokens(True)
        self.assertFalse(saved.exists() or old.exists())
        self.assertFalse(self.cfg.has_token())

    def test_an_address_without_the_s_is_the_same_place(self):
        app = server.App.__new__(server.App)
        app.cfg = self.cfg
        with mock.patch.object(server, "CanvasClient") as client, \
                mock.patch.object(type(self.cfg), "persist"):
            client.return_value.whoami.return_value = {"name": "I", "id": 1}
            out = app.save_token(TOKEN, "http://School.test/login")
        self.assertTrue(out["ok"], out)
        self.assertEqual(client.call_args.args[0], "https://School.test")


class Libraries(unittest.TestCase):
    def test_older_and_missing_ones_are_named_and_newer_ones_are_not(self):
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, libs.LOCK).write_text(
                "aa==2.0.0 \\\n    --hash=sha256:0\nbb==1.0.0 \\\ncc==3.1 \\\n"
                "dd==1 ; sys_platform == 'nowhere-win32' \\\n")
            have = {"aa": "1.9.9", "cc": "3.10.1"}

            def version(name):
                if name not in have:
                    raise libs.metadata.PackageNotFoundError(name)
                return have[name]
            with mock.patch.object(libs.metadata, "version", version), \
                    mock.patch.object(libs.sys, "platform", "linux"):
                rows = libs.behind(Path(tmp))
        self.assertEqual([r["name"] for r in rows], ["aa", "bb"])
        self.assertIn("requirements.lock", libs.sentence(rows))
        self.assertEqual(libs.sentence([]), "")

    def test_the_real_lock_can_be_read(self):
        root = Path(__file__).resolve().parent.parent
        got = libs.pins((root / libs.LOCK).read_text(encoding="utf-8"))
        self.assertIn("pillow", got)
        self.assertIn("pypdf", got)


@unittest.skipUnless(pymupdf, "needs PyMuPDF")
class WordsOutsideThePages(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        doc = pymupdf.open()
        doc.new_page().insert_text((72, 72), "Ask Robin Marlowe about it")
        doc.set_toc([[1, "By Robin Marlowe", 1]])
        doc.set_metadata({"author": "Robin Marlowe", "title": "Syllabus"})
        doc.set_xml_metadata("<x><creator>Robin Marlowe</creator></x>")
        doc.save(self.dir / "in.pdf")

    def test_the_author_and_the_bookmarks_change_with_the_page(self):
        from courseforge.docs import pdf_text
        out = self.dir / "out.pdf"
        res = pdf_text.apply_map(str(self.dir / "in.pdf"),
                                 [{"find": "Robin Marlowe", "replace": "Lee & Co"}], str(out))
        self.assertTrue(res["ok"], res)
        with pymupdf.open(out) as doc:
            self.assertEqual(doc.metadata["author"], "Lee & Co")
            self.assertEqual(doc.metadata["title"], "Syllabus")
            self.assertEqual(doc.get_toc()[0][1], "By Lee & Co")
            self.assertIn("Lee &amp; Co", doc.get_xml_metadata())


if __name__ == "__main__":
    unittest.main()
