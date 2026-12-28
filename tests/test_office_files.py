"""Word, PowerPoint and PDF files: what is found, what is written, and what is
never sent. The files are made here with python-docx, python-pptx and PyMuPDF;
Canvas and Claude are stand-ins."""
import io
import json
import shutil
import tempfile
import unittest
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from docx import Document
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from PIL import Image
from pptx import Presentation

from courseforge.docs import describe, docx, gateway, office_text, pdf_text, pptx

WORD = gateway.KINDS["docx"]


class Refused(Exception):
    status = 403


class Canvas:
    def __init__(self):
        self.files, self.n, self.fails = {}, 100, ""

    def put(self, name, data, folder=1):
        for i, f in list(self.files.items()):
            if (f["display_name"], f["folder_id"]) == (name, folder):
                del self.files[i]
        self.n += 1
        self.files[self.n] = {"id": self.n, "display_name": name, "folder_id": folder,
                              "size": len(data), "url": str(self.n), "data": data}
        return self.files[self.n]

    def course_files(self, cid):
        return [dict(f) for f in self.files.values()]

    def course_folders(self, cid):
        return []

    def download_file(self, url, dest, size=None):
        Path(dest).write_bytes(self.files[int(url)]["data"])

    def upload_course_file(self, cid, name, path, folder_id=None, **_kw):
        if self.fails == "refused":
            raise Refused("Canvas HTTP 403")
        f = self.put(name, Path(path).read_bytes(), folder_id)
        if self.fails == "after":
            raise Refused("Canvas HTTP 403")
        return f


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.png = self.tmp / "a.png"
        Image.new("RGB", (40, 30), "red").save(self.png)
        self.canvas = Canvas()
        self.app = SimpleNamespace(
            content=self.canvas, cfg=SimpleNamespace(describe_model="sonnet"),
            store=SimpleNamespace(root=self.tmp, courses=lambda: []), course_dir=self.course_dir)

    def course_dir(self, cid):
        path = self.tmp / str(cid)
        path.mkdir(exist_ok=True)
        return path

    def word(self, *steps):
        doc = Document()
        for step in steps:
            step(doc)
        out = io.BytesIO()
        doc.save(out)
        return out.getvalue()

    def picture(self, doc):
        doc.add_picture(str(self.png))

    def table(self, doc):
        doc.add_table(2, 2)

    def chart(self, doc):
        """A drawing with no picture in it, as a chart or a shape is."""
        self.picture(doc)
        blip = doc.element.body.find(".//" + qn("a:blip"))
        blip.getparent().remove(blip)

    def file(self, name, data):
        path = self.tmp / name
        path.write_bytes(data)
        return str(path)

    def fixed(self, module, path, fixes):
        out = str(Path(path).with_name("out-" + Path(path).name))
        module.apply(path, fixes, out)
        return out, module.verify(path, out, fixes)


class WordFiles(Base):
    def test_a_decorative_picture_is_marked_and_passes(self):
        path = self.file("d.docx", self.word(self.picture))
        out, res = self.fixed(docx, path, {"alts": {"img0": ""}})
        self.assertTrue(res["ok"], res["problems"])
        self.assertEqual(res["remaining"], [])
        self.assertIn(b"decorative", zipfile.ZipFile(out).read("word/document.xml"))
        _again, res = self.fixed(docx, out, {"alts": {"img0": "A red box"}})
        self.assertTrue(res["ok"], res["problems"])

    def test_a_problem_nobody_asked_about_is_reported_and_does_not_block(self):
        path = self.file("n.docx", self.word(
            self.picture, *[lambda d: d.add_paragraph("Plain text here. " * 10)] * 5))
        _out, res = self.fixed(docx, path, {"alts": {"img0": "A red box"}})
        self.assertTrue(res["ok"], res["problems"])
        self.assertEqual([r["type"] for r in res["remaining"]], ["no real headings"])

    def test_a_heading_style_the_file_never_had_is_made(self):
        doc = Document()
        doc.add_paragraph("Week 1")
        for style in list(doc.styles.element.findall(qn("w:style"))):
            if style.get(qn("w:styleId"), "").lower().startswith("heading"):
                doc.styles.element.remove(style)
        doc.save(self.tmp / "h.docx")
        out, res = self.fixed(docx, str(self.tmp / "h.docx"), {"headings": {"0": 3}})
        self.assertTrue(res["ok"], res["problems"])
        self.assertEqual(Document(out).paragraphs[0].style.name, "Heading 3")

    def test_the_header_mark_goes_where_the_format_wants_it(self):
        doc = Document()
        doc.add_table(2, 2).rows[0]._tr.insert(0, OxmlElement("w:tblPrEx"))
        doc.save(self.tmp / "t.docx")
        out, res = self.fixed(docx, str(self.tmp / "t.docx"), {})
        self.assertTrue(res["ok"])
        row = Document(out).tables[0].rows[0]._tr
        self.assertEqual([el.tag for el in row][:2], [qn("w:tblPrEx"), qn("w:trPr")])


class PowerPointFiles(Base):
    def deck(self, linked=False):
        deck = Presentation()
        slide = deck.slides.add_slide(deck.slide_layouts[8])
        slide.shapes.title.text = "T"
        slot = next(p for p in slide.placeholders if "PICTURE" in str(p.placeholder_format.type))
        slot.insert_picture(str(self.png))
        if linked:
            pic = slide.shapes.add_picture(str(self.png), 0, 0)
            blip = pic._element.find(".//" + qn("a:blip"))
            blip.set(qn("r:link"), blip.attrib.pop(qn("r:embed")))
        deck.save(self.tmp / "p.pptx")
        return str(self.tmp / "p.pptx")

    def test_a_picture_in_a_picture_box_is_checked(self):
        path = self.deck()
        rep = pptx.scan_report(path, str(self.tmp / "w"))
        self.assertEqual(len(rep["images"]), 1)
        self.assertTrue(rep["images"][0]["needs_alt"])
        _out, res = self.fixed(pptx, path, {"alts": {rep["images"][0]["key"]: "A red box"}})
        self.assertTrue(res["ok"], res["problems"])

    def test_a_linked_picture_does_not_stop_the_deck(self):
        rep = pptx.scan_report(self.deck(linked=True), str(self.tmp / "w"))
        self.assertEqual([bool(im["path"]) for im in rep["images"]], [True, False])

    def test_a_decorative_mark_set_to_no_can_be_turned_on(self):
        path = self.deck()
        deck = Presentation(path)
        pic = next(pptx.iter_pictures(deck.slides[0].shapes))
        pptx.set_decorative(pic)
        pptx.set_alt(pic, "words")
        self.assertFalse(pptx.is_decorative(pic))
        pptx.set_decorative(pic)
        self.assertTrue(pptx.is_decorative(pic))


class Describing(Base):
    def fetch(self, **files):
        for name, data in files.items():
            self.canvas.put(name + ".docx", data)
        gateway.fetch(self.app, "1", WORD)
        return {i.meta["display_name"][:-5]: i for i in gateway.items(self.app, "1", WORD)}

    def run_with(self, answer):
        calls = []

        def fake(prompt, **kw):
            calls.append(kw.get("images"))
            return SimpleNamespace(data=answer(len(calls)), text="", cost_usd=0)
        with mock.patch.object(describe.llm, "run", fake):
            return calls, describe.describe(self.app, "1", WORD)

    def test_a_chart_is_left_for_a_person_and_the_next_file_still_runs(self):
        items = self.fetch(A=self.word(self.chart), B=self.word(self.picture))
        calls, out = self.run_with(lambda n: {"alts": [{"n": 1, "alt": "A red box"}]})
        self.assertEqual(len(calls), 1, "a picture nobody could see was sent")
        self.assertEqual((out["described"], out["no_picture"], out["errors"]), (1, 1, []))
        a = gateway.items(self.app, "1", WORD, [items["A"].id])[0]
        self.assertNotIn("img0", a.fixes["alts"])

    def test_no_answer_is_not_the_answer_decorative(self):
        items = self.fetch(A=self.word(self.picture))
        _calls, out = self.run_with(lambda n: {"alts": [{"n": 1, "alt": None}]})
        self.assertEqual(out["described"], 0)
        self.assertEqual(len(out["errors"]), 1)
        self.assertEqual(gateway.items(self.app, "1", WORD, [items["A"].id])[0].fixes["alts"], {})

    def test_what_somebody_typed_meanwhile_is_kept(self):
        items = self.fetch(A=self.word(self.picture), B=self.word(self.picture, self.table))

        def answer(n):
            if n == 1:
                gateway.save_fixes(self.app, "1", WORD, items["B"].id,
                                   {"alts": {"img0": "MINE"}, "table_headers": False})
            return {"alts": [{"n": 1, "alt": "model"}]}
        self.run_with(answer)
        fixes = gateway.items(self.app, "1", WORD, [items["B"].id])[0].fixes
        self.assertEqual(fixes["alts"], {"img0": "MINE"})
        self.assertFalse(fixes["table_headers"])

    def test_a_save_from_an_old_page_does_not_drop_a_new_description(self):
        items = self.fetch(A=self.word(self.picture))
        self.run_with(lambda n: {"alts": [{"n": 1, "alt": "model"}]})
        saved = gateway.save_fixes(self.app, "1", WORD, items["A"].id, {"alts": {}})
        self.assertEqual(saved["fixes"]["alts"], {"img0": "model"})
        saved = gateway.save_fixes(self.app, "1", WORD, items["A"].id, {"alts": {"img0": None}})
        self.assertEqual(saved["fixes"]["alts"], {})


class Uploading(Base):
    def ready(self, n=1):
        for i in range(n):
            self.canvas.put("S%d.docx" % i, self.word(self.table))
        gateway.fetch(self.app, "1", WORD)

    def test_an_upload_that_landed_in_spite_of_the_error_can_be_undone(self):
        self.ready()
        before = next(iter(self.canvas.files.values()))["data"]
        self.canvas.fails = "after"
        out = gateway.push(self.app, "1", WORD, apply=True)
        self.assertEqual((len(out["uploaded"]), out["failed"]), (1, []))
        self.canvas.fails = ""
        self.assertEqual(len(gateway.restore(self.app, "1", WORD)["restored"]), 1)
        self.assertEqual(next(iter(self.canvas.files.values()))["data"], before)

    def test_a_refusal_stops_the_run_and_says_why(self):
        self.ready(3)
        self.canvas.fails = "refused"
        out = gateway.push(self.app, "1", WORD, apply=True)
        self.assertEqual(out["uploaded"], [])
        self.assertEqual(len(out["failed"]), 3)
        self.assertIn("cannot replace files", out["failed"][1]["error"])

    def test_one_job_at_a_time_on_the_same_files(self):
        self.ready()
        with gateway.alone("1", WORD):
            with self.assertRaises(gateway.Busy):
                gateway.push(self.app, "1", WORD)
        gateway.push(self.app, "1", WORD)


class OfficeWords(Base):
    def swap(self, path, *pairs, **more):
        out = str(self.tmp / ("out" + Path(path).suffix))
        return out, office_text.apply_map(
            path, [{"find": a, "replace": b, **more} for a, b in pairs], out)

    def test_markup_is_not_words(self):
        doc = Document()
        para = doc.add_paragraph("Instructor: Mark. Marking is weekly.")
        for tag in ("w:bookmarkStart", "w:bookmarkEnd"):
            el = OxmlElement(tag)
            el.set(qn("w:id"), "0")
            para._p.append(el)
        doc.core_properties.author = "Mark"
        doc.save(self.tmp / "m.docx")
        out, res = self.swap(str(self.tmp / "m.docx"), ("Mark", "Jane"))
        self.assertTrue(res["ok"], res["problems"])
        self.assertEqual(Document(out).paragraphs[0].text, "Instructor: Jane. Marking is weekly.")
        self.assertEqual(Document(out).core_properties.author, "Jane")
        self.assertIn(b"<w:bookmarkStart", zipfile.ZipFile(out).read("word/document.xml"))

    def test_a_name_split_across_runs_is_found(self):
        doc = Document()
        para = doc.add_paragraph("By ")
        para.add_run("Jane Sm").bold = True
        para.add_run("ith & co")
        doc.save(self.tmp / "s.docx")
        out, res = self.swap(str(self.tmp / "s.docx"), ("Jane Smith & co", "John <Doe>"))
        self.assertTrue(res["ok"], res["problems"])
        self.assertEqual(Document(out).paragraphs[0].text, "By John <Doe>")
        self.assertTrue(Document(out).paragraphs[0].runs[1].bold)

    def test_a_new_name_that_holds_the_old_one_is_not_a_leftover(self):
        doc = Document()
        doc.add_paragraph("Use canvas, John")
        doc.save(self.tmp / "c.docx")
        out, res = self.swap(str(self.tmp / "c.docx"), ("canvas", "Canvas"), ("John", "John Doe"))
        self.assertTrue(res["ok"], res["problems"])
        self.assertEqual(Document(out).paragraphs[0].text, "Use Canvas, John Doe")

    def test_words_that_were_never_there_hold_the_file_back(self):
        kind = gateway.KINDS["office-text"]
        self.canvas.put("S.docx", self.word(lambda d: d.add_paragraph("Hello")))
        gateway.fetch(self.app, "1", kind, pattern="Hello")
        item = gateway.items(self.app, "1", kind)[0]
        gateway.save_fixes(self.app, "1", kind, item.id,
                           {"map": [{"find": "Jane", "replace": "John"}]})
        plan = gateway.push(self.app, "1", kind)
        self.assertEqual(plan["count"], 0)
        self.assertIn("never found", plan["blocked"][0]["problems"][0])

    def test_a_changed_tag_fails_the_check(self):
        path = self.file("a.docx", self.word(self.table))
        out, _res = self.swap(path, ("zzz", "y"))
        with zipfile.ZipFile(path) as src, zipfile.ZipFile(out, "w") as dst:
            for item in src.infolist():
                dst.writestr(item, src.read(item.filename).replace(b"w:tblGrid", b"w:tblGrip"))
        res = office_text.verify_file(out, [], original=path)
        self.assertIn("markup changed", json.dumps(res["problems"]))


class PdfWords(Base):
    def test_whole_words_the_link_and_the_background(self):
        import pymupdf
        doc = pymupdf.open()
        page = doc.new_page()
        page.draw_rect((60, 80, 300, 110), fill=(0, 0, .4))
        page.insert_text((72, 100), "Instructor Ann Lee", color=(1, 1, 1), fontsize=12)
        page.insert_text((72, 200), "Email: ann@x.edu")
        page.insert_link({"kind": pymupdf.LINK_URI, "from": pymupdf.Rect(110, 188, 170, 204),
                          "uri": "mailto:ann@x.edu"})
        page.insert_text((72, 300), "Planning notes")
        doc.save(self.tmp / "p.pdf")
        out = str(self.tmp / "p2.pdf")
        res = pdf_text.apply_map(str(self.tmp / "p.pdf"), [{"find": "ann", "replace": "Bob"}], out)
        self.assertTrue(res["ok"], res["problems"])
        with pymupdf.open(out) as done:
            page = done[0]
            text = page.get_text()
            self.assertIn("Planning notes", text)
            self.assertNotIn("Ann", text)
            self.assertEqual([ln["uri"] for ln in page.get_links()], ["mailto:Bob@x.edu"])
            pix = page.get_pixmap(clip=(130, 88, 160, 104))
            self.assertLess(pix.color_topusage()[1][0], 40, "a white patch on the navy bar")


if __name__ == "__main__":
    unittest.main()
