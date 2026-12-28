"""Which PDFs need work, told apart by real files."""
import tempfile
import unittest
from pathlib import Path

try:
    import pymupdf
    import pypdf
except ImportError:
    pymupdf = pypdf = None


@unittest.skipUnless(pymupdf and pypdf, "the pdf extra is not installed")
class Triage(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)

    def make(self, name, words=True, picture=False, tagged=False, password=None):
        doc = pymupdf.open()
        page = doc.new_page()
        if words:
            page.insert_text((72, 72), "Enough plain words on this page to count as text.")
        if picture:
            pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 40, 40), False)
            pix.clear_with(120)
            page.insert_image(page.rect, pixmap=pix)
        if tagged:
            doc.xref_set_key(doc.pdf_catalog(), "MarkInfo", "<</Marked true>>")
        path = self.dir / name
        how = {"encryption": pymupdf.PDF_ENCRYPT_AES_256, "user_pw": password,
               "owner_pw": "owner"} if password is not None else {}
        doc.save(path, **how)
        doc.close()
        return path

    def test_each_kind_is_told_apart_and_the_worst_is_first(self):
        from courseforge.docs import pdf_triage
        bad = self.dir / "broken.pdf"
        bad.write_bytes(b"not a pdf")
        rows = pdf_triage.triage_many([
            self.make("tagged.pdf", tagged=True), self.make("plain.pdf"),
            self.make("scan.pdf", words=False, picture=True),
            self.make("blank.pdf", words=False), bad,
            self.make("locked.pdf", password="secret")])
        self.assertEqual({r["file"]: r["cls"] for r in rows}, {
            "tagged.pdf": "tagged", "plain.pdf": "text-untagged", "scan.pdf": "scanned-image",
            "blank.pdf": "empty/odd", "broken.pdf": "empty/odd", "locked.pdf": "encrypted"})
        self.assertEqual(rows[0]["file"], "scan.pdf")
        self.assertEqual(rows[-1]["file"], "tagged.pdf")


    def test_a_pdf_that_only_restricts_printing_is_read(self):
        """It opens for anyone, so a student who sends one has sent readable work."""
        from courseforge.docs import pdf_triage
        from courseforge.extract import extract_file, pdf_to_text
        path = self.make("restricted.pdf", password="")
        self.assertEqual(pdf_triage.triage_one(str(path))["cls"], "text-untagged")
        self.assertIn("Enough plain words", pdf_to_text(path))
        self.assertIn("Enough plain words", extract_file(path).text)

    def test_a_locked_pdf_says_it_is_locked(self):
        from courseforge.extract import extract_file
        got = extract_file(self.make("locked.pdf", password="secret"))
        self.assertFalse(got.text)
        self.assertIn("password", got.note)


if __name__ == "__main__":
    unittest.main()
