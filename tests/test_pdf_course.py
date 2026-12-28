"""PDFs from the repair to Canvas and back, on small files made here.

An in-memory Canvas gives every overwrite a new file id, which is what the real
one does.
"""
import contextlib
import io
import os
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import pikepdf
import pymupdf as fitz
from pikepdf import Array, Dictionary, Name, String

from courseforge import verapdf_setup
from courseforge.canvas import CanvasError
from courseforge.pdf import course_pdfs as core
from courseforge.pdf import fastlane as engine
from courseforge.pdf import routes


class Canvas:
    def __init__(self):
        self.files, self.n, self.sent = {}, 100, []

    def put(self, name, data, folder=7):
        for k, v in list(self.files.items()):
            if v["display_name"] == name and v["folder_id"] == folder:
                del self.files[k]
        self.n += 1
        self.files[self.n] = {"id": self.n, "display_name": name, "folder_id": folder,
                              "size": len(data), "url": "u%d" % self.n, "data": data,
                              "content-type": "application/pdf"}
        return self.files[self.n]

    def course_files(self, _cid):
        return [{k: v for k, v in f.items() if k != "data"} for f in self.files.values()]

    def course_folders(self, _cid):
        return [{"id": 7, "full_name": "course files"}]

    def download_file(self, url, dest, expect_size=None):
        Path(dest).write_bytes(self.files[int(url[1:])]["data"])
        return dest

    def upload_course_file(self, _cid, name, path, folder_id=None, content_type="",
                           on_duplicate="overwrite"):
        self.sent.append(name)
        return self.put(name, Path(path).read_bytes(), folder_id)


class App:
    def __init__(self, root):
        self.root = Path(root)
        self.content = Canvas()
        self.cfg = SimpleNamespace(pdf_jobs=1, describe_model="sonnet", base_url="https://x",
                                   allow_canvas_writes=True, tesseract_path="", verapdf_path="",
                                   java_path="", canvas_hosts=None)
        self.store = SimpleNamespace(courses=lambda: [{"id": "1", "name": "Course"}])

    def course_dir(self, cid):
        path = self.root / str(cid)
        path.mkdir(exist_ok=True)
        return path


class Log(list):
    def __call__(self, message, done=None, total=None):
        self.append(message)

    def item(self, *a, **k):
        pass


def text_pdf(lines, pictures=()):
    doc = fitz.open()
    page = doc.new_page()
    for i, line in enumerate(lines):
        page.insert_text((72, 90 + i * 20), line, fontsize=11, fontname="helv")
    for rect, label in pictures:
        inner = fitz.open()
        p = inner.new_page(width=200, height=120)
        p.insert_text((10, 60), label, fontsize=20)
        page.insert_image(fitz.Rect(rect), pixmap=p.get_pixmap(alpha=False))
    return doc.tobytes()


WORDS = ["Handout for the second week of the class, please read it."]
PICTURE = [((72, 140, 272, 260), "RED")]


def answers(fn):
    """A stand-in for Claude that answers fn(n, png) for every picture."""
    def run(prompt, model="", images=None, **kw):
        run.calls.append({"images": list(images), **kw})
        return SimpleNamespace(cost_usd=0.01, text="", data={
            "alts": [{"n": i, "alt": fn(i, p)} for i, p in enumerate(images, 1)]})
    run.calls = []
    return run


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.app = App(self.dir)
        self.canvas = self.app.content
        quiet = contextlib.redirect_stdout(io.StringIO())
        quiet.__enter__()
        self.addCleanup(quiet.__exit__, None, None, None)
        self.wd = core.workdir(self.app, 1)

    def process(self, data, **kw):
        src, out = self.dir / "in.pdf", self.dir / "out.pdf"
        src.write_bytes(data if isinstance(data, bytes) else self.saved(data))
        out.unlink(missing_ok=True)
        return engine.process_one(str(src), str(out), **kw), out

    @staticmethod
    def saved(pdf):
        buf = io.BytesIO()
        pdf.save(buf)
        return buf.getvalue()

    @staticmethod
    def roles(path):
        with pikepdf.open(path) as pdf:
            return sorted(str(n.S) for n in engine._elements(pdf))


class RoundTrip(Base):
    def state(self):
        return {f["name"]: f["state"] for f in core.state(self.app, 1)["files"]}

    def test_a_refresh_after_an_upload_does_not_offer_our_own_copy_again(self):
        original = text_pdf(WORDS)
        self.canvas.put("a.pdf", original)
        core.fix(self.app, 1)
        core.push(self.app, 1, apply=True)
        core.fix(self.app, 1)                       # lists the new id
        self.assertEqual(self.state(), {"a.pdf": "uploaded"})
        self.assertEqual([p.name for p in core._dirs(self.wd)], ["101"])
        self.assertEqual(core.plan(self.app, 1)["count"], 0)
        core.rollback(self.app, 1, apply=True)
        self.assertEqual([f["data"] for f in self.canvas.files.values()], [original])
        core.fix(self.app, 1)                       # and the put-back original is known too
        self.assertEqual([p.name for p in core._dirs(self.wd)], ["101"])

    def test_the_teachers_newer_file_is_a_new_file(self):
        self.canvas.put("a.pdf", text_pdf(WORDS))
        core.fix(self.app, 1)
        core.push(self.app, 1, apply=True)
        newer = text_pdf(["The new version of the handout, with other dates in it."])
        self.canvas.put("a.pdf", newer)
        core.fix(self.app, 1)
        self.assertEqual((self.wd / "103" / "original.pdf").read_bytes(), newer)
        self.assertEqual(core.rollback_plan(self.app, 1)["count"], 0)

    def test_a_second_upload_sends_only_what_failed(self):
        for name in ("a.pdf", "b.pdf"):
            self.canvas.put(name, text_pdf(WORDS + [name]))
        core.fix(self.app, 1)
        send = self.canvas.upload_course_file

        def flaky(cid, name, path, **kw):
            if name == "b.pdf":
                raise RuntimeError("timeout")
            return send(cid, name, path, **kw)
        self.canvas.upload_course_file = flaky
        core.push(self.app, 1, apply=True)
        self.canvas.upload_course_file = send
        self.canvas.sent.clear()
        core.push(self.app, 1, apply=True)
        self.assertEqual(self.canvas.sent, ["b.pdf"])

    def test_a_refusal_by_canvas_is_asked_for_once_and_explained(self):
        for name in ("a.pdf", "b.pdf", "c.pdf"):
            self.canvas.put(name, text_pdf(WORDS + [name]))
        asked = []

        def slot(*a, **k):
            asked.append(a)
            raise CanvasError(403, "https://x/courses/1/files", '{"status":"unauthorized"}')
        self.canvas.request_upload_slot = slot
        core.fix(self.app, 1)
        with self.assertRaises(core.Refused) as caught:
            core.push(self.app, 1, apply=True)
        self.assertEqual(len(asked), 1)
        self.assertEqual(self.canvas.sent, [])
        self.assertIn("role can't replace files", str(caught.exception))

    def test_stop_during_an_upload_names_what_was_not_sent(self):
        for name in ("a.pdf", "b.pdf", "c.pdf"):
            self.canvas.put(name, text_pdf(WORDS + [name]))
        core.fix(self.app, 1)
        send = self.canvas.upload_course_file

        def stop_after_one(*a, **k):
            core.request_cancel(1)
            return send(*a, **k)
        self.canvas.upload_course_file = stop_after_one
        with mock.patch.object(core, "UPLOAD_PARALLEL", 1):
            out = core.push(self.app, 1, apply=True)
        self.assertEqual(len(out["uploaded"]), 1)
        self.assertEqual(sorted(u["name"] for u in out["uploaded"]) + sorted(out["skipped"]),
                         ["a.pdf", "b.pdf", "c.pdf"])

    def test_the_stop_message_says_what_kind_of_job_it_was(self):
        req = SimpleNamespace(params={"cid": "1"}, app=self.app)
        with mock.patch.dict(routes._RUNNING, {"1": "pdf.push"}):
            self.assertIn("already uploaded stay in Canvas", routes.cancel(req)["message"])
        self.assertIn("nothing was sent", routes.cancel(req)["message"])

    def test_one_job_at_a_time_on_a_course(self):
        with core.alone(1):
            with self.assertRaises(core.Busy):
                core.claim("1")
            core.claim("2")
            core.release("2")
        core.claim("1")
        core.release("1")


class Describing(Base):
    def setUp(self):
        super().setUp()
        self.canvas.put("a.pdf", text_pdf(WORDS, PICTURE))
        core.fix(self.app, 1)

    def words(self, fid="101"):
        return engine._alt_by_ordinal(str(self.wd / fid / "fixed.pdf"))

    def describe(self, fn, log=core.QUIET):
        run = answers(fn)
        with mock.patch.object(core.llm, "run", run):
            return core.describe(self.app, 1, log), run.calls

    def test_what_claude_wrote_can_be_read_and_corrected(self):
        out, calls = self.describe(lambda n, p: "A cat")
        self.assertEqual(out["described"], 1)
        self.assertTrue(calls[0]["numbered"])
        (card,) = core.alt_items(self.app, 1)
        self.assertEqual((card["alt"], card["source"], card["written"]), ("A cat", "claude", True))
        self.assertTrue(core.picture_for(self.app, 1, card["key"]).is_file())
        saved = core.save_alt(self.app, 1, {card["key"]: "Red bars by term"})
        self.assertEqual(saved["saved"], 1)
        self.assertEqual(self.words(), ["Red bars by term"])

    def test_words_the_tool_did_not_write_are_left_alone(self):
        self.describe(lambda n, p: "A cat")
        (card,) = core.alt_items(self.app, 1)
        fixed = self.wd / "101" / "fixed.pdf"
        with pikepdf.open(fixed, allow_overwriting_input=True) as pdf:
            for _o, node, _p in engine.walk_figures(pdf):
                node.Alt = String("The author's own words")
            pdf.save(fixed)
        saved = core.save_alt(self.app, 1, {card["key"]: "Mine"})
        self.assertEqual(self.words(), ["The author's own words"])
        self.assertEqual(saved["written"], 0)

    def test_a_rebuild_puts_the_words_back(self):
        self.describe(lambda n, p: "A cat")
        (card,) = core.alt_items(self.app, 1)
        core.save_alt(self.app, 1, {card["key"]: "Red bars by term"})
        core.fix(self.app, 1, force=True)
        self.assertEqual(self.words(), ["Red bars by term"])
        # the same picture in a new file gets them too, with no call to Claude
        self.canvas.put("b.pdf", text_pdf(WORDS + ["b"], PICTURE))
        core.fix(self.app, 1)
        self.assertEqual(self.words("102"), ["Red bars by term"])

    def test_force_on_one_file_leaves_the_others(self):
        self.canvas.put("b.pdf", text_pdf(WORDS + ["b"]))
        core.fix(self.app, 1)
        before = (self.wd / "102" / "result.json").stat().st_mtime_ns
        core.fix(self.app, 1, force=True, file_ids=["101"])
        self.assertEqual((self.wd / "102" / "result.json").stat().st_mtime_ns, before)

    def test_an_upload_says_how_many_pictures_have_no_description(self):
        plan = core.plan(self.app, 1)
        self.assertEqual((plan["count"], plan["placeholders"]), (1, 1))
        asked = []
        core.push(self.app, 1, apply=True, gate=lambda p, sentence, d: asked.append(sentence))
        self.assertIn("1 picture in them has no real description", asked[0])

    def test_words_added_after_an_upload_still_have_to_go_up(self):
        core.push(self.app, 1, apply=True)
        self.assertEqual(core.state(self.app, 1)["counts"]["uploaded"], 1)
        self.describe(lambda n, p: "Red bars")
        self.assertEqual(core.state(self.app, 1)["files"][0]["state"], "fixed, not uploaded")
        self.assertEqual(core.plan(self.app, 1)["count"], 1)

    def test_an_interrupted_description_run_is_finished_by_the_next_one(self):
        (key,) = core.read_json(self.wd / "alt-todo.json")
        core.merge_alt(self.wd, {key: "Red bars"})
        engine.apply_alt(str(self.wd), str(self.wd / "alt.json"))    # and the app closes here
        self.assertTrue((self.wd / "101" / "fixed.pdf.prealt").is_file())
        self.describe(lambda n, p: "never asked")
        self.assertFalse((self.wd / "101" / "fixed.pdf.prealt").is_file())
        self.assertEqual(self.words(), ["Red bars"])

    def test_stop_keeps_the_answers_it_paid_for_and_starts_no_more(self):
        for k in range(5):
            self.canvas.put("p%d.pdf" % k, text_pdf(WORDS, [
                ((72, 120 + i * 60, 172, 175 + i * 60), "p%dn%d" % (k, i)) for i in range(4)]))
        core.fix(self.app, 1)
        run = answers(lambda n, p: "described")

        def stop_then_answer(*a, **k):
            core.request_cancel(1)
            return run(*a, **k)
        with mock.patch.object(core.llm, "run", stop_then_answer), \
                mock.patch.object(core, "DESCRIBE_PARALLEL", 1), \
                mock.patch.object(core, "DESCRIBE_BATCH", 2):
            out = core.describe(self.app, 1)
        self.assertEqual(len(run.calls), 1)
        self.assertEqual(out["described"], 2)
        self.assertAlmostEqual(out["cost_usd"], 0.01)
        self.assertEqual(sum(1 for i in core.alt_items(self.app, 1) if i["written"]), 2)

    def test_a_verdict_belongs_to_the_file_it_was_given_for(self):
        fixed = self.wd / "101" / "fixed.pdf"
        core.write_json(self.wd / "validation.json", {
            "profile": "PDF/UA-1 (flavour ua1)", "files": 1, "compliant": 1, "noncompliant": 0,
            "per_file": [{"dir": "101", "compliant": True, "failed_rules": [],
                          "sha": engine.file_sha(fixed)}]})
        self.assertEqual(core.state(self.app, 1)["files"][0]["compliance"]["verdict"], "pass")
        self.describe(lambda n, p: "Red bars")
        self.assertEqual(core.state(self.app, 1)["files"][0]["compliance"]["verdict"], "unknown")

    @unittest.skipIf(os.name == "nt", "the stand-in validator is a shell script")
    def test_a_validator_that_crashes_is_not_a_pass(self):
        core.write_json(self.wd / "validation.json", {"files": 1, "compliant": 1, "per_file": []})
        fake = self.dir / "verapdf"
        fake.write_text("#!/bin/sh\necho Exception in thread main\nexit 1\n")
        fake.chmod(0o755)
        ok = {n: {"ok": True, "path": str(fake)} for n in ("verapdf", "java")}
        log = Log()
        with mock.patch.dict(os.environ, {"VERAPDF_BAT": str(fake)}), \
                mock.patch.object(core.tools, "detect", lambda c: ok), \
                mock.patch.object(core.tools, "wire_env", lambda c: None):
            out = core.prove(self.app, 1, log)
        self.assertFalse(out["ran"])
        self.assertNotIn("1 of 1", " ".join(log))

    def test_the_standard_is_named_as_it_was_run(self):
        self.assertEqual(core.standard_of({"profile": "WTPDF-1-0-Accessibility"}), "WTPDF 1.0")
        self.assertEqual(core.standard_of({"profile": "PDF/UA-1 (flavour ua1)"}), "PDF/UA-1")


def tagged(pdf, parts):
    """Give a one-page PDF a producer's tag tree: parts is [(wrap, name)], one
    figure per XObject, drawn 220pt apart. wrap nests the content in a Span."""
    page = pdf.pages[0]
    page.contents_coalesce()
    root = pdf.make_indirect(Dictionary(Type=Name.StructTreeRoot))
    out = [b"/P <</MCID 0>> BDC\n" + page.Contents.read_bytes() + b"\nEMC"]
    kids = Array([pdf.make_indirect(Dictionary(Type=Name.StructElem, S=Name.P, P=root,
                                               Pg=page.obj, K=0))])
    for i, (wrap, name) in enumerate(parts, 1):
        out.append(b"/Figure <</MCID %d>> BDC q 1 0 0 1 72 %d cm %s Do Q EMC"
                   % (i, 700 - i * 200, name.encode()))
        fig = pdf.make_indirect(Dictionary(Type=Name.StructElem, S=Name.Figure, P=root))
        if wrap:
            fig.K = pdf.make_indirect(Dictionary(Type=Name.StructElem, S=Name.Span, P=fig,
                                                 Pg=page.obj, K=i))
        else:
            fig.Pg, fig.K = page.obj, i
        kids.append(fig)
    root.K = kids
    root.ParentTree = Dictionary(Nums=Array())
    pdf.Root.StructTreeRoot = root
    pdf.Root.MarkInfo = Dictionary(Marked=True)
    page.Contents = pdf.make_stream(b"\n".join(out))
    return pdf


def with_forms(colors, text=False):
    pdf = pikepdf.open(io.BytesIO(text_pdf(WORDS)))
    page = pdf.pages[0]
    page.Resources.XObject = Dictionary()
    for i, rgb in enumerate(colors):
        body = b"%s rg 10 10 90 60 re f 0 0 1 rg 60 40 30 50 re f" % rgb
        if text:
            body += b" BT /helv 12 Tf 15 95 Td (Words in a drawing that a reader needs) Tj ET"
        form = pdf.make_stream(body)
        form.Type, form.Subtype = Name.XObject, Name.Form
        form.BBox = Array([0, 0, 200, 120])
        form.Resources = Dictionary(Font=page.Resources.Font)
        page.Resources.XObject["/Fm%d" % i] = form
    return pdf


class Pictures(Base):
    def shown(self, pdf):
        """{colour of the main bar} per figure, from the pictures made for it."""
        sub = self.wd / "101"
        sub.mkdir(exist_ok=True)
        pdf.save(sub / "fixed.pdf")
        rows = engine.figure_inventory(str(sub / "fixed.pdf"), str(sub / "figures"))
        out = []
        for r in rows:
            if not r.get("png"):
                out.append(None)
                continue
            pix = fitz.Pixmap(r["png"])
            out.append({pix.pixel(x, y)[:3] for x in range(0, pix.width, 7)
                        for y in range(0, pix.height, 7)})
        return out

    def test_a_chart_stored_as_a_form_is_pictured_whole(self):
        red, green = self.shown(tagged(with_forms([b"1 0 0", b"0 1 0"]),
                                       [(False, "/Fm0"), (False, "/Fm1")]))
        self.assertIn((255, 0, 0), red)
        self.assertIn((0, 255, 0), green)

    def test_a_figure_that_wraps_its_content_is_still_found(self):
        red, green = self.shown(tagged(with_forms([b"1 0 0", b"0 1 0"]),
                                       [(True, "/Fm0"), (True, "/Fm1")]))
        self.assertIn((255, 0, 0), red)
        self.assertNotIn((0, 255, 0), red)
        self.assertIn((0, 255, 0), green)

    def test_no_picture_rather_than_the_wrong_one(self):
        """Two figures that say nothing about where they are, three pictures on
        the page: counting would hand each figure its neighbour's picture."""
        pdf = pikepdf.open(io.BytesIO(text_pdf(WORDS, [
            ((72, 100 + i * 130, 272, 220 + i * 130), s) for i, s in enumerate("abc")])))
        root = pdf.make_indirect(Dictionary(Type=Name.StructTreeRoot))
        root.K = Array([pdf.make_indirect(Dictionary(
            Type=Name.StructElem, S=Name.Figure, P=root, Pg=pdf.pages[0].obj)) for _ in "ab"])
        pdf.Root.StructTreeRoot = root
        self.assertEqual(self.shown(pdf), [None, None])

    def test_a_rotated_and_cropped_page(self):
        for turn in (0, 90, 180, 270):
            with self.subTest(turn=turn):
                pdf = tagged(with_forms([b"1 0 0"]), [(False, "/Fm0")])
                pdf.pages[0].Rotate = turn
                pdf.pages[0].CropBox = Array([50, 40, 560, 800])
                (seen,) = self.shown(pdf)
                self.assertIn((255, 0, 0), seen)


class Repairing(Base):
    def test_text_inside_a_drawing_is_reachable_and_sent_to_a_person(self):
        pdf = with_forms([b"1 0 0"], text=True)
        pdf.pages[0].Contents = pdf.make_stream(b"q 1 0 0 1 72 400 cm /Fm0 Do Q")
        res, out = self.process(pdf)
        self.assertEqual(res["status"], "review", res)
        self.assertEqual(self.roles(out), ["/Document", "/P"])

    def test_a_chart_drawn_as_a_form_becomes_a_figure(self):
        pdf = with_forms([b"1 0 0"])
        pdf.pages[0].contents_add(b"q 1 0 0 1 72 400 cm /Fm0 Do Q")
        res, out = self.process(pdf)
        self.assertEqual(res["figures"]["total"], 1)
        self.assertEqual(self.roles(out), ["/Document", "/Figure", "/P"])

    def test_a_tag_tree_with_nothing_in_it_is_not_called_fixed(self):
        pdf = pikepdf.open(io.BytesIO(text_pdf(WORDS)))
        root = pdf.make_indirect(Dictionary(Type=Name.StructTreeRoot))
        root.K = pdf.make_indirect(Dictionary(Type=Name.StructElem, S=Name.Document, P=root))
        pdf.Root.StructTreeRoot = root
        pdf.Root.MarkInfo = Dictionary(Marked=True)
        res, _out = self.process(pdf)
        self.assertEqual(res["status"], "review", res)
        self.assertIn("holds none of the text", res["reason"])

    def test_a_language_and_a_title_already_there_are_kept(self):
        pdf = pikepdf.open(io.BytesIO(text_pdf(WORDS)))
        pdf.Root.Lang = String("es-MX")
        with pdf.open_metadata() as meta:
            meta["dc:title"] = "Historia de Mexico: Capitulo 3"
            meta["dc:rights"] = "CC BY & friends"
        res, out = self.process(pdf, fallback_title="ch03 v2 FINAL")
        self.assertEqual(res["status"], "ok", res)
        with pikepdf.open(out) as fixed:
            self.assertEqual(str(fixed.Root.Lang), "es-MX")
            self.assertEqual(str(fixed.docinfo["/Title"]), "Historia de Mexico: Capitulo 3")
            with fixed.open_metadata() as meta:
                self.assertEqual(meta["dc:title"], "Historia de Mexico: Capitulo 3")
                self.assertEqual(meta["dc:rights"], "CC BY & friends")
                self.assertEqual(meta["pdfuaid:part"], "1")

    def test_a_title_no_person_wrote_is_replaced(self):
        for junk in ("Microsoft Word - ch03.docx", "untitled", "Slide 1", "scan0001.pdf", ""):
            pdf = pikepdf.open(io.BytesIO(text_pdf(WORDS)))
            pdf.docinfo["/Title"] = junk
            self.assertEqual(engine._own_title(pdf), "", junk)

    def test_page_numbers_left_by_an_old_tag_tree_are_replaced(self):
        doc = fitz.open()
        for i in range(2):
            doc.new_page().insert_text((72, 90), "Page %d of the handout for the class." % i)
        pdf = pikepdf.open(io.BytesIO(doc.tobytes()))
        pdf.pages[0].StructParents, pdf.pages[1].StructParents = 1, 0
        _res, out = self.process(pdf)
        with pikepdf.open(out) as fixed:
            nums = list(fixed.Root.StructTreeRoot.ParentTree.Nums)
            table = {int(nums[i]): nums[i + 1] for i in range(0, len(nums), 2)}
            for page in fixed.pages:
                self.assertEqual(table[int(page.StructParents)][0].Pg.objgen, page.obj.objgen)

    def test_a_signature_inside_a_field_group_is_seen(self):
        pdf = pikepdf.open(io.BytesIO(text_pdf(WORDS)))
        sig = pdf.make_indirect(Dictionary(T=String("inner"), V=Dictionary(Type=Name.Sig)))
        group = pdf.make_indirect(Dictionary(T=String("g"), FT=Name.Sig, Kids=Array([sig])))
        pdf.Root.AcroForm = Dictionary(Fields=Array([group]))
        res, _out = self.process(pdf)
        self.assertEqual(res["class_before"], "signed")

    def test_a_file_with_copy_limits_is_refused_in_plain_words(self):
        pdf = pikepdf.open(io.BytesIO(text_pdf(WORDS)))
        buf = io.BytesIO()
        pdf.save(buf, encryption=pikepdf.Encryption(owner="secret", user=""))
        res, _out = self.process(buf.getvalue())
        self.assertEqual((res["status"], res["class_before"]), ("fallback", "encrypted"))
        self.assertIn("copy restrictions", res["reason"])

    def test_form_fields_and_highlights(self):
        pdf = pikepdf.open(io.BytesIO(text_pdf(WORDS)))
        page = pdf.pages[0]
        rect = Array([72, 600, 200, 620])
        field = pdf.make_indirect(Dictionary(Type=Name.Annot, Subtype=Name.Widget, FT=Name.Tx,
                                             T=String("n1"), Rect=rect, F=4))
        page.Annots = Array([field, Dictionary(Type=Name.Annot, Subtype=Name.Highlight,
                                               Rect=rect, F=4)])
        pdf.Root.AcroForm = Dictionary(Fields=Array([field]))
        res, out = self.process(pdf)
        self.assertEqual(res["status"], "review", res)
        self.assertIn("1 form field(s) have no label", res["reason"])
        with pikepdf.open(out) as fixed:
            mark = fixed.pages[0].Annots[1]
            self.assertIsNone(mark.get("/Contents"))
            (tag,) = [n for n in engine._elements(fixed) if n.S == Name.Annot]
            self.assertEqual(tag.K.Obj.objgen, mark.objgen)

    def test_symbols_from_a_fonts_own_encoding_stay_what_they_are(self):
        pdf = pikepdf.open(io.BytesIO(text_pdf(WORDS)))
        program = pdf.make_stream(bytes(fitz.Font("symb").buffer))
        program.Subtype = Name.Type1C
        desc = pdf.make_indirect(Dictionary(
            Type=Name.FontDescriptor, FontName=Name("/ABCDEF+Symb"), Flags=4, ItalicAngle=0,
            FontBBox=Array([-200, -300, 1100, 1000]), Ascent=900, Descent=-200, CapHeight=900,
            StemV=80, FontFile3=program))
        font = Dictionary(Type=Name.Font, Subtype=Name.Type1, BaseFont=Name("/ABCDEF+Symb"),
                          FirstChar=97, LastChar=98, Widths=Array([631, 549]), FontDescriptor=desc)
        self.assertEqual({k: chr(v) for k, v in engine._program_encoding(font).items()
                          if k in (97, 98, 0o243)}, {97: "\u03b1", 98: "\u03b2", 0o243: "\u2264"})
        pdf.pages[0].Resources.Font["/SY"] = pdf.make_indirect(font)
        pdf.pages[0].contents_add(b"BT /SY 14 Tf 72 60 Td (ab) Tj ET")
        res, out = self.process(pdf)
        self.assertEqual(res["status"], "ok", res)
        self.assertIn("\u03b1\u03b2", fitz.open(out)[0].get_text())

    def test_headings_and_tables_under_custom_names(self):
        pdf = pikepdf.open(io.BytesIO(text_pdf(WORDS)))
        root = pdf.make_indirect(Dictionary(Type=Name.StructTreeRoot))

        def el(role, *kids):
            node = pdf.make_indirect(Dictionary(Type=Name.StructElem, S=Name(role), P=root))
            if kids:
                node.K = Array(kids)
            return node
        root.K = Array([el("/Chapter"), el("/H3"), el("/Heading 1"), el("/H2"),
                        el("/Grid", el("/Line", el("/Box")))])
        root.RoleMap = Dictionary({"/Chapter": Name.H1, "/Heading 1": Name.P, "/Grid": Name.Table,
                                   "/Line": Name.TR, "/Box": Name.TD})
        pdf.Root.StructTreeRoot = root
        engine.fix_heading_order(pdf, [])
        engine.repair_tables(pdf, [])
        self.assertEqual([str(k.S) for k in root.K],
                         ["/Chapter", "/H2", "/H1", "/H2", "/Table"])
        self.assertEqual(str(root.K[4].K[0].S), "/TR")

    @unittest.skipIf(os.name == "nt", "the stand-in for tesseract is a shell script")
    def test_scanned_words_are_grouped_by_paragraph_and_land_on_the_page(self):
        tess = self.dir / "tess"
        rows = "".join(
            "printf '5\\t1\\t1\\t%d\\t1\\t%d\\t%d\\t%d\\t150\\t40\\t95\\t%s\\n'\n"
            % (par, n, 300 * n, 300 * par, word)
            for par, words in ((1, ["Read", "this", "chapter"]), (2, ["Then", "answer"]))
            for n, word in enumerate(words, 1))
        tess.write_text("#!/bin/sh\nprintf 'h\\n'\n" + rows)
        tess.chmod(0o755)
        scan = fitz.open("pdf", text_pdf(WORDS))[0].get_pixmap(dpi=60, alpha=False)
        for turn in (0, 90):
            with self.subTest(turn=turn), mock.patch.dict(os.environ,
                                                          {"TESSERACT_EXE": str(tess)}):
                doc = fitz.open()
                page = doc.new_page()
                page.insert_image(page.rect, pixmap=scan)
                page.set_rotation(turn)
                res, out = self.process(doc.tobytes())
                self.assertIn(res["status"], ("ok", "review"), res)
                self.assertEqual(self.roles(out).count("/P"), 2)
                page = fitz.open(out)[0]
                at = {w[4]: fitz.Rect(w[:4]) * page.rotation_matrix
                      for w in page.get_text("words")}
                self.assertAlmostEqual(at["chapter"].normalize().x0, 216, delta=2)
                self.assertAlmostEqual(at["Then"].normalize().y0, 144, delta=6)


CRASH = """
import os, signal, sys, multiprocessing
from courseforge.pdf import fastlane as engine
real = engine.process_one
def boom(path, *a, **k):
    if os.sep + "22" + os.sep in path:
        os.kill(os.getpid(), signal.SIGSEGV)
    return real(path, *a, **k)
engine.process_one = boom
multiprocessing.set_start_method("fork")
engine.run_batch(sys.argv[1], int(sys.argv[2]))
print("SURVIVED")
"""


class Workers(Base):
    def files(self, *ids):
        wd = self.dir / "work"
        for fid in ids:
            (wd / fid).mkdir(parents=True)
            (wd / fid / "original.pdf").write_bytes(text_pdf(WORDS + [fid]))
        return wd

    @unittest.skipUnless(hasattr(signal, "SIGSEGV") and os.name == "posix", "needs fork")
    def test_a_file_that_crashes_the_engine_takes_nothing_with_it(self):
        for jobs in (1, 2):
            with self.subTest(jobs=jobs):
                wd = self.files("11", "22", "33")
                cp = subprocess.run([sys.executable, "-c", CRASH, str(wd), str(jobs)],
                                    capture_output=True, text=True, timeout=120,
                                    cwd=Path(__file__).resolve().parent.parent)
                self.assertIn("SURVIVED", cp.stdout, cp.stderr[-800:])
                got = {f: core.read_json(wd / f / "result.json")["status"]
                       for f in ("11", "22", "33")}
                self.assertEqual(got, {"11": "ok", "22": "fallback", "33": "ok"})
                self.assertIn("crashes the PDF engine",
                              core.read_json(wd / "22" / "result.json")["reason"])
                self.dir = self.dir / "again"

    def test_stopping_one_course_leaves_another_running(self):
        a, b = self.dir / "a", self.dir / "b"
        self.addCleanup(engine.clear_cancel)
        engine.cancel_batch(str(a))
        self.assertTrue(engine.batch_cancelled(str(a)))
        self.assertFalse(engine.batch_cancelled(str(b)))
        engine.clear_cancel(str(b))
        self.assertTrue(engine.batch_cancelled(str(a)))


class Installer(unittest.TestCase):
    def test_a_folder_name_with_an_ampersand(self):
        from xml.etree import ElementTree
        tree = ElementTree.fromstring(
            verapdf_setup.auto_xml(Path("/home/R&D <1>")).split("?>", 1)[1])
        self.assertEqual(next(tree.iter("installpath")).text, str(Path("/home/R&D <1>")))

    def test_an_installer_that_never_ends_is_stopped(self):
        killed = threading.Event()

        class Stuck:
            @property
            def stdout(self):
                while not killed.wait(0.01):
                    pass
                return iter(())

            def kill(self):
                killed.set()

            def wait(self):
                return -9
        java = {"java": {"path": sys.executable}}
        t0 = time.monotonic()
        with tempfile.TemporaryDirectory() as td, \
                mock.patch("courseforge.tools.detect", lambda cfg: java), \
                mock.patch.object(verapdf_setup, "_download", lambda d, s: d), \
                mock.patch.object(verapdf_setup, "_unpack", lambda z, d, s: d), \
                mock.patch.object(verapdf_setup, "INSTALL_LIMIT_S", 0.05), \
                mock.patch.object(verapdf_setup.subprocess, "Popen", lambda *a, **k: Stuck()):
            out = verapdf_setup.install(dest=td)
        self.assertLess(time.monotonic() - t0, 10)
        self.assertFalse(out["ok"])
        self.assertIn("still running", out["detail"])


if __name__ == "__main__":
    unittest.main()
