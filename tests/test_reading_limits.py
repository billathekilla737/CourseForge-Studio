"""Whatever extraction leaves behind has to be said, to Claude and to the instructor."""
from __future__ import annotations

import io
import shutil
import tempfile
import unittest
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from PIL import Image

from courseforge import claude_cli, extract, grader, overlap
from tests.test_unreadable_documents import ASSIGNMENT, RUBRIC, Bare, entry

W = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'


def png(size=(64, 64), colour=(9, 99, 200)):
    buf = io.BytesIO()
    Image.effect_noise(size, 60).convert("RGB").save(buf, "PNG") if size[0] > 64 else \
        Image.new("RGB", size, colour).save(buf, "PNG")
    return buf.getvalue()


class Files(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def zip(self, name, members):
        path = self.tmp / name
        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
            for member, data in members.items():
                zf.writestr(member, data)
        return path


class Excel(Files):
    def book(self, sheet, shared="", extra=None, name="book.xlsx"):
        return self.zip(name, {"xl/sharedStrings.xml": f"<sst>{shared}</sst>",
                               "xl/worksheets/sheet1.xml": f"<sheetData>{sheet}</sheetData>",
                               **(extra or {})})

    def test_a_blank_cell_with_a_border_does_not_eat_the_next_one(self):
        path = self.book('<row r="1"><c r="A1" s="4"/><c r="B1" t="s"><v>0</v></c>'
                         '<c r="C1" t="s"><v>1</v></c></row>',
                         '<si><t>Total revenue</t></si>'
                         '<si><r><t>Net </t></r><r><t>income</t></r></si>')
        self.assertEqual(extract.xlsx_to_text(path), "Sheet 1\n | Total revenue | Net income")

    def test_formulas_come_with_their_values(self):
        path = self.book('<row><c r="A1"><f>SUM(B1:B3)</f><v>12</v></c>'
                         '<c r="C1"><f t="shared" si="0"/><v>4</v></c></row>')
        self.assertIn("12 (=SUM(B1:B3)) |  | 4 (=same formula, filled)", extract.xlsx_to_text(path))

    def test_tabs_keep_their_own_names_when_moved(self):
        path = self.book("<row><c><v>1</v></c></row>", extra={
            "xl/worksheets/sheet2.xml": "<sheetData><row><c><v>2</v></c></row></sheetData>",
            "xl/workbook.xml": '<sheets><sheet name="Second" r:id="r2"/><sheet name="First" r:id="r1"/></sheets>',
            "xl/_rels/workbook.xml.rels": '<Relationship Id="r1" Target="worksheets/sheet1.xml"/>'
                                          '<Relationship Target="/xl/worksheets/sheet2.xml" Id="r2"/>'})
        self.assertEqual(extract.xlsx_to_text(path), "Second\n2\n\nFirst\n1")

    def test_rows_past_the_limit_are_named(self):
        path = self.book("".join(f"<row><c><v>{n}</v></c></row>" for n in range(300)))
        parts = extract.unpack_file(path)
        self.assertTrue(parts[-1].data["left_out"])
        self.assertIn("50 more row(s)", parts[-1].label)


class Word(Files):
    def doc(self, body, **extra):
        return self.zip("report.docx", {"word/document.xml": f"<w:document {W}>{body}</w:document>", **extra})

    def test_tabs_breaks_and_footnotes(self):
        path = self.doc(
            '<w:p><w:pPr><w:tabs><w:tab w:val="left" w:pos="1"/></w:tabs></w:pPr>'
            '<w:r><w:t>for i in x:</w:t><w:br/><w:tab/><w:t>print(i)</w:t></w:r></w:p>'
            '<w:p><w:r><w:t>Cited</w:t><w:footnoteReference w:id="2"/></w:r></w:p>',
            **{"word/footnotes.xml":
               '<w:footnote w:type="separator" w:id="0"><w:p><w:r><w:t>x</w:t></w:r></w:p></w:footnote>'
               '<w:footnote w:id="2"><w:p><w:r><w:t>Doe 1999, p. 4</w:t></w:r></w:p></w:footnote>'})
        self.assertEqual(extract.docx_to_text(path),
                         "for i in x:\n\tprint(i)\nCited[note 2]\n\nFootnotes:\n[note 2] Doe 1999, p. 4")

    def test_a_document_that_expands_without_end_is_refused(self):
        path = self.doc("x")
        with mock.patch.object(extract, "MAX_MEMBER_BYTES", 10):
            part = extract.extract_file(path)
        self.assertEqual(part.kind, "error")
        self.assertIn("limit", part.note)

    def test_one_damaged_picture_costs_only_itself(self):
        path = self.doc("<w:p><w:t>Hello</w:t></w:p>", **{
            "word/media/image1.png": png((200, 200)), "word/media/image2.png": png((200, 201))})
        raw = bytearray(path.read_bytes())
        at = raw.index(b"\x89PNG") if b"\x89PNG" in raw else raw.index(b"word/media/image1.png") + 60
        raw[at + 40:at + 60] = b"\0" * 20
        path.write_bytes(raw)
        sub = extract.extract_submission("", [path])
        self.assertEqual(len(sub.images), 1)
        self.assertIn("image1.png", sub.left_out[0].label)

    def test_small_pixel_art_is_kept_and_every_picture_is_counted(self):
        path = self.doc("<w:p><w:t>Hello</w:t></w:p>", **{
            f"word/media/image{n}.png": png((32, 32), (n, n, n)) for n in range(13)})
        self.assertEqual(len(extract.extract_submission("", [path]).images), 13)

    def test_a_word_and_an_excel_file_of_one_name_keep_their_own_pictures(self):
        one = self.doc("<w:p><w:t>a</w:t></w:p>", **{"word/media/image1.png": png(colour=(1, 1, 1))})
        two = self.zip("report.xlsx", {"xl/media/image1.png": png(colour=(2, 2, 2))})
        a, b = (extract.embedded_images(p)[0][0] for p in (one, two))
        self.assertNotEqual(a.read_bytes(), b.read_bytes())


class Zips(Files):
    def out(self, members, **kw):
        missed = []
        got = extract.expand_archive(self.zip("work.zip", members), self.tmp / "out",
                                     left_out=missed, **kw)
        return got, missed

    def test_an_obj_model_and_a_folder_called_build_are_work(self):
        got, _ = self.out({"build/chair.obj": "v 1 2 3", "library/notes.txt": "hi"})
        self.assertEqual({rel for _, rel in got}, {"build/chair.obj", "library/notes.txt"})
        self.assertEqual(extract.extract_file(got[0][0], "chair.obj").kind, "binary")

    def test_a_unity_projects_cruft_still_goes(self):
        got, missed = self.out({"ProjectSettings/x.txt": "a", "Library/cache.txt": "b",
                                "Assets/Mover.cs": "c"})
        self.assertNotIn("Library/cache.txt", {rel for _, rel in got})
        self.assertEqual(missed, [])

    def test_names_that_flatten_alike_stay_two_files(self):
        got, _ = self.out({"图.txt": "one", "表.txt": "two", "a b.txt": "three", "a_b.txt": "four"})
        self.assertEqual(sorted(p.read_text() for p, _ in got), ["four", "one", "three", "two"])

    def test_what_the_limit_keeps_out_is_named(self):
        got, missed = self.out({f"{n}.txt": "x" for n in range(10)}, max_files=4)
        self.assertEqual(len(got), 4)
        self.assertIn("6 more file(s)", missed[0])

    def test_blenders_backup_is_not_a_second_scene(self):
        got, _ = self.out({"scene.blend": "a", "scene.blend1": "b"})
        self.assertEqual([rel for _, rel in got], ["scene.blend"])


class TextAndPictures(Files):
    def test_utf16_text(self):
        path = self.tmp / "out.txt"
        path.write_text("Hello wörld", encoding="utf-16")
        self.assertEqual(extract.extract_file(path).text, "Hello wörld")

    def test_a_tall_screenshot_goes_in_pieces(self):
        path = self.tmp / "page.png"
        Image.new("RGB", (1200, 12000), (200, 10, 10)).save(path)
        parts = extract.unpack_file(path)
        self.assertGreater(len(parts), 3)
        for part in parts:
            with Image.open(part.path) as im:
                self.assertLess(max(im.size), 8000)
        self.assertFalse(claude_cli._goes_as_it_is(path))

    def test_half_a_picture_is_not_sendable(self):
        path = self.tmp / "half.png"
        whole = png((300, 300))
        path.write_bytes(whole[:len(whole) // 2])
        self.assertEqual(grader.llm.sendable([path]), [])


class TheGradeIsHeld(unittest.TestCase):
    def grade(self, e):
        asked = {}

        def fake(prompt, **kw):
            asked["prompt"] = prompt
            data = {"criteria": [{"id": "c1", "points": 9, "rationale": "ok"}], "comment": "x",
                    "flags": [], "confidence": "high", "needs_human": False}
            return SimpleNamespace(data=data, text="{}", repaired=False, parse_error="",
                                   cost_usd=0.0, duration_ms=1)
        with mock.patch.object(grader.llm, "run", side_effect=fake), \
                mock.patch.object(grader.humanize, "enabled", return_value=False):
            return grader.grade_one(Bare(), ASSIGNMENT, RUBRIC, e, ""), asked["prompt"]

    def test_long_work_says_it_was_cut(self):
        out, prompt = self.grade(entry("word " * 15000 + "CONCLUSION", [], []))
        self.assertNotIn("CONCLUSION", prompt)
        self.assertIn("Do not take points off for a missing", prompt)
        self.assertTrue(out["needs_human"])
        self.assertIn("the end of the writing", out["needs_human_reason"])

    def test_work_that_fits_is_not_held(self):
        out, prompt = self.grade(entry("word " * 500, [], []))
        self.assertFalse(out["needs_human"])
        self.assertNotIn("cut short", prompt)

    def test_a_part_left_out_holds_it(self):
        part = {"label": "In work.zip: 30 more file(s)", "kind": "binary", "note": "",
                "data": {"left_out": True}}
        e = entry("word " * 500, [part], [])
        e["unreadable"] = [part["label"]]
        out, prompt = self.grade(e)
        self.assertTrue(out["needs_human"])
        self.assertIn("30 more file(s)", out["needs_human_reason"])
        self.assertIn("30 more file(s)", prompt)

    def test_a_file_claude_cannot_open_is_mentioned(self):
        e = entry("word " * 500, [], [])
        e["unreadable"] = ["chair.obj"]
        self.assertIn("not read by Claude: chair.obj", self.grade(e)[0]["flags"])


CODE = """def total(items):
    running = 0
    for item in items:
        if item > 10:
            running = running + item * 2
        else:
            running = running + item
    return running

def show(values):
    answer = total(values)
    print("the answer is", answer)
    return answer
"""


class Copying(Files):
    def test_renamed_variables_through_the_real_extractor(self):
        other = CODE
        for old, new in (("running", "acc"), ("items", "xs"), ("item", "x"), ("values", "data"),
                         ("answer", "res"), ("total", "summed"), ("show", "report")):
            other = other.replace(old, new)
        entries = {}
        for uid, code in (("1", CODE), ("2", other)):
            path = self.tmp / f"{uid}.py"
            path.write_text(code)
            part = extract.extract_file(path)
            entries[uid] = {"parts": [{"label": f"{uid}.py", "kind": "text", "path": str(path),
                                       "text": part.text}]}
        toks = {u: overlap.code_tokens_of(e, {".py"}) for u, e in entries.items()}
        texts = {u: overlap.student_prose(e) for u, e in entries.items()}
        tok, start, end = toks["1"][0]
        self.assertEqual(texts["1"][start:end], "def")
        self.assertTrue(overlap.compare_code(toks, texts)["pairs"][0]["containment"] > 0.9)

    def test_four_copies_in_a_class_of_ten_are_all_found(self):
        def paper(seed):
            return " ".join(f"w{(seed * 7919 + n * n * (seed + 3)) % 9973}" for n in range(200))
        texts = {str(n): paper(0 if n < 4 else n) for n in range(10)}
        pairs = {(p["a"], p["b"]) for p in overlap.compare(texts)["pairs"] if p["notable"]}
        self.assertEqual(len(pairs), 6)

    def test_a_template_everyone_filled_in_is_still_not_copying(self):
        form = " ".join(f"line{n}" for n in range(200))
        texts = {str(n): form + f" mine{n}" * 3 for n in range(10)}
        self.assertFalse([p for p in overlap.compare(texts)["pairs"] if p["notable"]])


if __name__ == "__main__":
    unittest.main()
