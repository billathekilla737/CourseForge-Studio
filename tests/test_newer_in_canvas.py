"""What is in Canvas now wins over what this computer fetched earlier.

Restyles, sweeps, fixed Office files and fixed PDFs are all made from a copy
fetched some time ago. If the live one has changed since, sending ours would
undo somebody's work, so it is left alone and the row says why.
"""
import io
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from courseforge import filecheck  # noqa: E402
from courseforge.a11y import bold_structure, bordered_boxes, push, restyle, sweep_undo  # noqa: E402
from test_a11y import A11yBase, FakeClient  # noqa: E402

try:
    import docx
except ImportError:
    docx = None
try:
    from courseforge.docs import gateway
    from courseforge.pdf import course_pdfs, fastlane
    import pikepdf
    import pymupdf
except ImportError:
    course_pdfs = None

WEB = Path(__file__).resolve().parents[1] / "courseforge" / "web" / "js"
ALL = {"promote_labels": True, "unbold_sentences": True, "convert_code_runs": True}


class Bold(unittest.TestCase):
    """The match used to run from one bold lead-in to a later bold paragraph."""

    def test_nothing_between_two_bold_paragraphs_is_touched(self):
        between = ('<p><strong>Note:</strong> read this &amp; that.</p><h2>Links</h2>'
                   '<p><a href="https://x.test/1">one</a><img src="/files/9" alt="map"></p>'
                   '<iframe src="https://x.test/v"></iframe><p>Then <strong>stop here.</strong></p>')
        self.assertEqual(bold_structure.hits(between), [])
        self.assertEqual(bold_structure.remedy(between, ALL), (between, []))

    def test_two_bold_runs_in_one_paragraph_are_left_alone(self):
        body = "<h2>A</h2><p><strong>First point, which is long enough</strong> and <strong>the second one</strong></p>"
        self.assertEqual(bold_structure.remedy(body, ALL)[0], body)

    def test_a_label_or_code_line_holding_a_link_keeps_it(self):
        body = ('<h2>A</h2><p><strong><a href="https://x.test">Instructions:</a></strong></p>'
                '<p><strong>call run(); <img src="/files/1" alt="x"></strong></p>')
        self.assertEqual(bold_structure.remedy(body, ALL)[0], body)

    def test_an_entity_or_a_semicolon_does_not_make_code(self):
        for text in ("Read chapters 2 &amp; 3 before you come to class on Monday.",
                     "Read chapter 2; then answer the questions at the end of it.",
                     "Please return the public library book by the end of the week."):
            self.assertEqual(bold_structure.classify(text), "sentence", text)
        for text in ("int x = 5;", "{ return name; }", "public class Main", "return x + 1"):
            self.assertEqual(bold_structure.classify(text), "code", text)

    def test_the_gate_sees_more_than_words(self):
        gate = bold_structure.gate_problem
        self.assertIn("link", gate('<p><a href="/a">x</a></p>', "<p>x</p>"))
        self.assertIn("picture", gate('<p>x<img src="/a"></p>', "<p>x</p>"))
        self.assertIn("balance", gate("<p><strong>x</strong></p>", "<p>x</strong></p>"))
        self.assertIn("text", gate("<p>x</p>", "<p>y</p>"))
        self.assertEqual(gate("<p><strong>x</strong></p>", "<p>x</p>"), "")


class Sweeps(unittest.TestCase):
    BOLD = "<p><strong>Read the whole of chapter two before you come to class.</strong></p>"
    BOX = '<p>Pick <span style="border: 1px solid #d7dce3">one</span>.</p>'

    def setUp(self):
        self.wd = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.wd, True)

    def test_both_sweeps_can_be_put_back(self):
        client = FakeClient([{"kind": "page", "id": "p", "title": "P", "body": self.BOLD},
                             {"kind": "page", "id": "q", "title": "Q", "body": self.BOLD},
                             {"kind": "quiz", "id": 9, "title": "Quiz", "body": "<p>x</p>"}])
        client.questions["9"] = [{"id": 41, "question_name": "Q1", "question_text": self.BOX}]
        bold = sweep_undo.Keeper(self.wd, "bold-structure")
        plan = bold_structure.scan_course(client, "1", {"unbold_sentences": True})
        out = bold_structure.apply_plan(client, "1", plan, keeper=bold)
        self.assertEqual((out["written_count"], out["kept"]), (2, bold.stamp))
        boxes = sweep_undo.Keeper(self.wd, "bordered-boxes")
        bordered_boxes.apply_plan(client, "1", bordered_boxes.scan_course(client, "1"), keeper=boxes)
        self.assertEqual(client.questions["9"][0]["question_text"], "<p>Pick one.</p>")

        client._find("page", "q")["body"] = "<p>Rewritten since.</p>"
        result = sweep_undo.undo(client, "1", sweep_undo.load(self.wd, bold.stamp))
        self.assertEqual((result["written_count"], len(result["skipped"])), (1, 1))
        self.assertEqual(client._find("page", "p")["body"], self.BOLD)
        self.assertEqual(client._find("page", "q")["body"], "<p>Rewritten since.</p>")
        sweep_undo.undo(client, "1", sweep_undo.load(self.wd, boxes.stamp))
        self.assertEqual(client.questions["9"][0]["question_text"], self.BOX)

    def test_a_name_from_the_page_cannot_reach_another_file(self):
        (self.wd / "manifest.json").write_text("{}", encoding="utf-8")
        for name in ("../manifest", "", None, "bold-structure"):
            self.assertIsNone(sweep_undo.load(self.wd, name))


class Restyle(A11yBase):
    def test_a_mended_link_is_not_put_back(self):
        page = self.client._find("page", "start-here")
        page["body"] += '<p>See <a href="https://old.test/broken">the guide</a>.</p>'
        self.fetch_restyle_verify("clean")
        page["body"] = page["body"].replace("https://old.test/broken", "https://new.test/ok")
        mended = page["body"]
        result = push.push(self.client, self.cid, self.wd)
        self.assertIn("page_start-here", {r["key"] for r in result["skipped"]})
        self.assertEqual(page["body"], mended)

    def test_our_own_push_is_not_somebody_elses_edit(self):
        self.fetch_restyle_verify("clean")
        first = push.push(self.client, self.cid, self.wd)["written_count"]
        restyle.transform(self.wd, "hybrid")
        restyle.verify(self.wd)
        self.assertEqual(push.push(self.client, self.cid, self.wd)["written_count"], first)


class Canvas:
    """Files by name and folder. An overwrite gets a new id, as it does live."""

    def __init__(self):
        self.files, self.n = {}, 100

    def put(self, name, data, folder=7):
        for fid, f in list(self.files.items()):
            if (f["display_name"], f["folder_id"]) == (name, folder):
                del self.files[fid]
        self.n += 1
        self.files[self.n] = {"id": self.n, "display_name": name, "folder_id": folder,
                              "size": len(data), "url": str(self.n), "data": data}
        return self.files[self.n]

    def holds(self, name):
        return next((f["data"] for f in self.files.values() if f["display_name"] == name), None)

    def course_files(self, cid):
        return [{k: v for k, v in f.items() if k != "data"} for f in self.files.values()]

    def course_folders(self, cid):
        return []

    def download_file(self, url, dest, expect_size=None):
        Path(dest).write_bytes(self.files[int(url)]["data"])
        return dest

    def upload_course_file(self, cid, name, path, folder_id=None, content_type="", on_duplicate=""):
        return self.put(name, Path(path).read_bytes(), folder_id)


class Listing(unittest.TestCase):
    def test_standing(self):
        meta = {"id": 1, "display_name": "A.pdf", "folder_id": 7, "size": 10}
        push_rec = {"new_id": 2, "size": 12}
        for live, want in ((meta, filecheck.UNCHANGED), ({**meta, "size": 11}, filecheck.CHANGED),
                           ({**meta, "folder_id": 8}, filecheck.CHANGED),
                           ({**meta, "id": 3, "size": 10}, filecheck.CHANGED),
                           ({**meta, "id": 2, "size": 12}, filecheck.OURS),
                           ({**meta, "id": 3, "size": 12}, filecheck.CHANGED),
                           ({**meta, "id": 9, "display_name": "B.pdf"}, filecheck.GONE)):
            self.assertEqual(filecheck.Listing([live]).standing(meta, push_rec), want, live)


class Files(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root, True)
        self.canvas = Canvas()
        self.app = SimpleNamespace(
            content=self.canvas, store=SimpleNamespace(root=self.root, courses=lambda: []),
            cfg=SimpleNamespace(describe_model="sonnet", base_url="", pdf_jobs=1),
            course_dir=self.course_dir)

    def course_dir(self, cid):
        path = self.root / str(cid)
        path.mkdir(exist_ok=True)
        return path


@unittest.skipUnless(docx and course_pdfs, "needs the document packages")
class Office(Files):
    def word(self, text):
        d = docx.Document()
        d.add_paragraph(text)
        d.add_table(2, 2)
        out = io.BytesIO()
        d.save(out)
        return out.getvalue()

    def setUp(self):
        super().setUp()
        self.kind = gateway.KINDS["docx"]
        self.old = self.word("Old policy")
        self.canvas.put("Syllabus.docx", self.old)
        gateway.fetch(self.app, "1", self.kind)

    def push(self):
        return gateway.push(self.app, "1", self.kind, apply=True)

    def test_a_replaced_file_is_left_alone(self):
        new = self.word("New policy, rewritten")
        self.canvas.put("Syllabus.docx", new)
        for refresh in (False, True):
            if refresh:
                gateway.list_files(self.app, "1", self.kind)
            out = self.push()
            self.assertEqual(out["uploaded"], [])
            self.assertIn("changed in Canvas", out["blocked"][0]["problems"][0])
            self.assertEqual(self.canvas.holds("Syllabus.docx"), new)

    def test_a_deleted_file_stays_deleted(self):
        self.canvas.files.clear()
        self.assertEqual(self.push()["uploaded"], [])
        self.assertEqual(self.canvas.files, {})

    def test_the_way_back_is_for_our_own_upload_only(self):
        self.assertEqual(len(self.push()["uploaded"]), 1)
        self.assertNotEqual(self.canvas.holds("Syllabus.docx"), self.old)
        self.assertEqual(len(gateway.restore(self.app, "1", self.kind)["restored"]), 1)
        self.assertEqual(self.canvas.holds("Syllabus.docx"), self.old)
        self.assertEqual(len(self.push()["uploaded"]), 1)          # and forward again
        new = self.word("Newer still")
        self.canvas.put("Syllabus.docx", new)
        self.assertEqual(gateway.restore(self.app, "1", self.kind)["restored"], [])
        self.assertEqual(self.canvas.holds("Syllabus.docx"), new)


@unittest.skipUnless(course_pdfs, "needs the PDF packages")
class Pdfs(Files):
    """No engine here: a fixed copy is written by hand."""

    def fetch_and_fix(self):
        course_pdfs.fetch(self.app, "1")
        for sub in course_pdfs._dirs(course_pdfs.workdir(self.app, "1")):
            if not (sub / "fixed.pdf").exists():
                (sub / "fixed.pdf").write_bytes((sub / "original.pdf").read_bytes() + b" fixed")
                course_pdfs.write_json(sub / "result.json", {"status": "ok", "actions": []})

    def push(self):
        return course_pdfs.push(self.app, "1", apply=True)

    def setUp(self):
        super().setUp()
        self.canvas.put("Syllabus.pdf", b"old")
        self.canvas.put("Key.pdf", b"answers")
        self.fetch_and_fix()
        self.assertEqual(len(self.push()["uploaded"]), 2)

    def test_a_second_upload_sends_only_what_is_new(self):
        self.canvas.put("Syllabus.pdf", b"new version")
        self.canvas.files = {k: f for k, f in self.canvas.files.items()
                             if f["display_name"] != "Key.pdf"}
        self.fetch_and_fix()
        out = self.push()
        self.assertEqual([u["name"] for u in out["uploaded"]], ["Syllabus.pdf"])
        self.assertEqual(self.canvas.holds("Syllabus.pdf"), b"new version fixed")
        self.assertIsNone(self.canvas.holds("Key.pdf"))

    def test_our_own_output_is_not_a_new_original(self):
        self.fetch_and_fix()                                   # backs up what we uploaded
        self.assertEqual(self.push()["uploaded"], [])
        out = course_pdfs.rollback(self.app, "1", apply=True)
        self.assertEqual(len(out["restored"]), 2)
        self.assertEqual(self.canvas.holds("Syllabus.pdf"), b"old")

    def test_a_reworked_copy_goes_up_again(self):
        sub = next(s for s in course_pdfs._dirs(course_pdfs.workdir(self.app, "1"))
                   if (s / "original.pdf").read_bytes() == b"old")
        (sub / "fixed.pdf").write_bytes(b"old fixet")          # same size, other bytes
        self.assertEqual([u["name"] for u in self.push()["uploaded"]], ["Syllabus.pdf"])

    def test_roll_back_leaves_a_newer_file(self):
        self.canvas.put("Syllabus.pdf", b"new version")
        out = course_pdfs.rollback(self.app, "1", apply=True)
        self.assertEqual([r["name"] for r in out["restored"]], ["Key.pdf"])
        self.assertEqual([r["name"] for r in out["held"]], ["Syllabus.pdf"])
        self.assertEqual(self.canvas.holds("Syllabus.pdf"), b"new version")

    def test_an_unreadable_file_list_stops_the_upload(self):
        def down(cid):
            raise RuntimeError("Canvas is down")
        self.canvas.course_files = down
        with self.assertRaises(RuntimeError):
            self.push()


@unittest.skipUnless(course_pdfs, "needs the PDF packages")
class MinusSigns(unittest.TestCase):
    """TeX's symbol font keeps its minus sign at code 0."""

    def equation(self, path, glyph="/minus"):
        d = pymupdf.open()
        p = d.new_page()
        p.insert_text((72, 80), "Solve the equation and show all of your work.", fontname="helv")
        pdf = pikepdf.open(io.BytesIO(d.tobytes()))
        N, D, A = pikepdf.Name, pikepdf.Dictionary, pikepdf.Array
        prog = pdf.make_stream(bytes(pymupdf.Font("symb").buffer))
        prog.Subtype = N("/Type1C")
        fd = pdf.make_indirect(D(Type=N.FontDescriptor, FontName=N("/ABCDEF+CMSY10"), Flags=4,
                                 FontBBox=A([-200, -300, 1100, 1000]), ItalicAngle=0, Ascent=900,
                                 Descent=-200, CapHeight=900, StemV=80, FontFile3=prog))
        font = pdf.make_indirect(D(
            Type=N.Font, Subtype=N.Type1, BaseFont=N("/ABCDEF+CMSY10"), FirstChar=0, LastChar=1,
            Widths=A([549, 549]), FontDescriptor=fd,
            Encoding=D(Type=N.Encoding, Differences=A([0, N(glyph), N("/multiply")]))))
        page = pdf.pages[0]
        helv = next(iter(page.Resources.Font.keys()))
        page.Resources.Font["/SY"] = font
        page.contents_add(("BT %s 14 Tf 72 600 Td (x ) Tj /SY 14 Tf <00> Tj %s 14 Tf ( 5 = 12) Tj ET"
                           % (helv, helv)).encode())
        pdf.save(path)
        return font

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def test_the_minus_survives_the_fix(self):
        src, out = str(self.tmp / "a.pdf"), str(self.tmp / "b.pdf")
        self.equation(src)
        self.assertIn(fastlane.process_one(src, out, title="T")["status"], ("ok", "review"))
        with pymupdf.open(out) as d:
            self.assertRegex(d[0].get_text(), "[\u2212-]")

    def test_a_blank_filler_is_still_stripped(self):
        src = str(self.tmp / "a.pdf")
        self.equation(src, glyph="/.notdef")
        with pikepdf.open(src) as pdf:
            self.assertEqual(fastlane.strip_notdef_glyphs(pdf, []), 1)

    def test_what_code_0_is(self):
        N, D, A = pikepdf.Name, pikepdf.Dictionary, pikepdf.Array
        pdf = pikepdf.new()

        def type1(program):
            return D(Subtype=N.Type1, FontDescriptor=D(Flags=4, FontFile=pdf.make_stream(program)))
        blank = fastlane._code0_is_notdef
        self.assertTrue(blank(D(Subtype=N.TrueType, Encoding=N.WinAnsiEncoding)))
        self.assertTrue(blank(D(Subtype=N.Type0, Encoding=N("/Identity-H"), DescendantFonts=A([D()]))))
        self.assertFalse(blank(D(Subtype=N.Type0, Encoding=N("/90ms-RKSJ-H"), DescendantFonts=A([D()]))))
        self.assertFalse(blank(type1(b"/Encoding 256 array\ndup 0 /minus put\ncurrentfile eexec")))
        self.assertTrue(blank(type1(b"/Encoding 256 array\ndup 65 /A put\ncurrentfile eexec")))
        self.assertFalse(blank(type1(b"nothing readable")))
        self.assertFalse(blank(D(Subtype=N.Type3, Encoding=D(Differences=A([0, N("/a")])))))

    def test_verify_fails_when_a_sign_goes_missing(self):
        paths = []
        for text in ("x - 5 = 12 and the angle is 30 degrees", "x   5 = 12 and the angle is 30 degrees"):
            d = pymupdf.open()
            d.new_page().insert_text((72, 90), text)
            paths.append(str(self.tmp / ("%d.pdf" % len(paths))))
            d.save(paths[-1])
        bad = fastlane.verify_pair(*paths)
        self.assertFalse(bad["text_ok"])
        self.assertTrue(any("lost 1 character(s): -" in x for x in bad["detail"]), bad["detail"])
        self.assertTrue(fastlane.verify_pair(paths[0], paths[0])["text_ok"])


PLACE = r"""
const assert = require('assert');
const el = v => ({ value: v || '', isConnected: true, disabled: false, classList: { add() {} } });
const nodes = { '#bdHtml': el('old') }; const $ = s => nodes[s] || (nodes[s] = el());
let calls = [], fail = false, guard = null, status = '';
const api = async (path, o) => { calls.push([path, o && o.body]);
  if (fail) throw new Error('offline'); return { draft: { ...record, html: o.body.html, findings: next } }; };
let next = {};
const buildBase = () => '/build/1', buildClamp = s => s, buildReview = () => {}, announce = () => {},
  setStatus = m => { status = m; }, banner = () => {}, esc = s => s, firstLine = s => s,
  guardUnsaved = f => { guard = f; };
const runJobConfirmed = (t, start) => start('tok');
let record = { id: 'd1', title: 'T', findings: {} };
const courseId = '1', draftId = 'd1', body = {}, style = {}, quiz = null;
const paths = () => calls.map(c => c[0].split('/').pop());
"""

PLACE_CASES = r"""
(async () => {
  const area = $('#bdHtml'), place = $('#bdPlace');
  assert.strictEqual(guard(), false);
  await place.onclick();
  assert.deepStrictEqual(paths(), ['place']);          // nothing typed, nothing to save

  calls = []; area.value = 'typed';
  assert.strictEqual(guard(), true);
  await place.onclick();
  assert.deepStrictEqual(paths(), ['drafts', 'place']);
  assert.deepStrictEqual(calls[0][1], { id: 'd1', html: 'typed' });
  assert.strictEqual(guard(), false);

  calls = []; area.value = 'more'; fail = true;        // the save fails: nothing is placed
  await place.onclick();
  assert.deepStrictEqual(paths(), ['drafts']);
  assert.strictEqual(guard(), true);
  assert.strictEqual(place.disabled, false);
  assert.ok(/nothing was placed/.test(status));

  calls = []; fail = false; next = { style: { failed: ['two h2 headings'] } };
  await place.onclick();                               // the saved text fails the checks
  assert.deepStrictEqual(paths(), ['drafts']);
})().catch(e => { console.error(e); process.exit(1); });
"""


class Place(unittest.TestCase):
    @unittest.skipUnless(shutil.which("node"), "node is not installed")
    def test_place_sends_what_is_on_the_screen(self):
        src = (WEB / "content.js").read_text(encoding="utf-8")
        part = src[src.index("    const area = $('#bdHtml');"):src.index("    $('#bdDelete').onclick")]
        done = subprocess.run(["node", "-e", PLACE + part + PLACE_CASES],
                              capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, 0, done.stderr[-2000:])


if __name__ == "__main__":
    unittest.main()
