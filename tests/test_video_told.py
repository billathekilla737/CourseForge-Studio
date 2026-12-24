"""What the app says about student videos, with and without the video reader.

An install made from the README had no reader. Every video was left to the
instructor with only a line in the job log to say why, while the page said
that video was never sent to Claude at all. So: the page, the large-download
question, doctor and the tools list each say what is true on this computer.
No video library is needed here.
"""
import json
import re
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from courseforge import __main__ as main
from courseforge import extract, grader, llm, tools, videoread
from courseforge.config import Config
from courseforge.hub import routes
from courseforge.server import App
from courseforge.store import Store

REPO = Path(__file__).resolve().parent.parent
GRADE_JS = (REPO / "courseforge" / "web" / "js" / "grade.js").read_text(encoding="utf-8")


def reader(here: bool):
    return mock.patch.object(videoread, "installed", return_value=here)


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.cfg = Config()

    def student(self, count=1):
        parts = []
        for n in range(1, count + 1):
            path = self.root / f"7_clip{n}.mp4"
            path.write_bytes(b"x")
            parts.append({"label": f"clip{n}.mp4", "kind": "video", "path": str(path), "words": 0})
        return {"user_id": "7", "status": "submitted", "parts": parts,
                "videos": [p["label"] for p in parts]}

    def notes(self, count=1, entry=None):
        shown = grader.attach_video_notes(self.cfg, {"7": self.student(count)},
                                          {"students": {"7": entry} if entry else {}})
        return [p["video_note"] for p in shown["7"]["parts"]]


class BeforeAGrade(Base):
    """What the card says is what the grader goes on to do: one function
    (video_plan) answers both."""

    def test_with_the_reader(self):
        with reader(True):
            self.assertEqual(self.notes(), ["Grading reads it as a transcript and still frames."])
            self.assertEqual(grader.video_needs(self.cfg, {"7": self.student()}), [])

    def test_without_it_the_card_says_so_and_offers_it(self):
        with reader(False):
            self.assertEqual(self.notes(), ["Grading leaves this one to you: the video reader is "
                                            "not installed on this computer."])
            self.assertEqual(grader.video_needs(self.cfg, {"7": self.student()}), ["video_reader"])
            self.assertEqual(grader.video_needs(self.cfg, {"7": {"parts": []}}), [])

    def test_switched_off_nobody_is_told_to_install_it(self):
        self.cfg.video_grading = False
        with reader(False):
            self.assertIn("switched off", self.notes()[0])
            self.assertEqual(grader.video_needs(self.cfg, {"7": self.student()}), [])

    def test_past_the_third(self):
        with reader(True):
            self.assertEqual([n.startswith("Grading leaves this one to you") for n in self.notes(4)],
                             [False, False, False, True])


class AfterAGrade(Base):
    def row(self, **changes):
        return {"id": videoread.key("7_clip1.mp4"), "why": "", "lines": 12, "cut": "",
                "frames": 36, "of": 36, "pictures": [1, 4], **changes}

    def said(self, **changes):
        return self.notes(entry={"videos_sent": [self.row(**changes)]})[0]

    def test_it_says_what_was_sent(self):
        for changes, words in (
                ({}, "Graded from its transcript and 36 still frames."),
                ({"frames": 9, "pictures": [20, 20]},
                 "Graded from its transcript and 9 of its 36 still frames."),
                ({"frames": 0, "pictures": []},
                 "Graded from its transcript alone. None of its still frames were sent."),
                ({"lines": 0}, "Graded from 36 still frames. No speech was heard in it."),
                ({"cut": "41:10"}, "Graded from its transcript as far as 41:10 and 36 still frames.")):
            self.assertEqual(self.said(**changes), words + " Watch it to check the score.")

    def test_it_says_why_nothing_was(self):
        self.assertEqual(self.said(why="the file has sound but no picture"),
                         "Not read for this grade: the file has sound but no picture.")

    def test_a_reason_that_no_longer_holds_is_not_repeated(self):
        for why in (grader.VIDEO_NO_READER, grader.VIDEO_OFF):
            with reader(True):
                self.assertEqual(self.said(why=why), "Not read for this grade, but grading "
                                                     "can read it now. Re-grade to send it.")
            with reader(False):
                self.assertEqual(self.said(why=why),
                                 f"Not read for this grade: {grader.VIDEO_NO_READER}.")

    def test_under_a_score_of_your_own(self):
        """Claude's grade is kept beside the instructor's, as "ai"."""
        entry = {"source": "human", "total": 9, "ai": {"total": 7, "videos_sent": [self.row()]}}
        self.assertIn("36 still frames", self.notes(entry=entry)[0])

    def test_a_new_file_is_not_the_one_that_was_graded(self):
        with reader(True):
            self.assertEqual(self.notes(entry={"videos_sent": [self.row(id="another")]}),
                             ["Grading reads it as a transcript and still frames."])

    def test_a_grade_from_before_the_record_says_whether_to_redo_it(self):
        lost, fine = "left out some of this student's still frames", "transcript and still frames"
        for backend, videos, pictures, expected in (
                ("cli", 1, 4, fine), ("cli", 1, 8, fine), ("cli", 2, 8, fine),
                ("cli", 1, 9, lost), ("cli", 3, 8, lost),
                ("api", 1, 4, fine), ("api", 1, 5, lost)):
            entry = {"flags": [grader.VIDEO_FLAG], "images_sent": pictures}
            for here in (True, False):
                with reader(here), mock.patch.object(llm, "_cfg",
                                                     SimpleNamespace(llm_backend=backend)):
                    note = self.notes(videos, entry)[0]
                self.assertIn(expected, note, (backend, videos, pictures))
                self.assertEqual("Re-grade to send them" in note, here and expected is lost)


class ThePage(Base):
    def test_the_assignment_carries_the_notes_and_what_is_needed(self):
        app = App.__new__(App)
        app.store, app.cfg = Store(self.root / "data"), self.cfg
        app.store.write(app.store.assignment_dir("1", "2") / "extracted.json", {"7": self.student()})
        with reader(False), mock.patch.multiple(
                App, _late_policy_for=lambda *a: {}, _reprice_late=lambda self, c, a, d, p: d):
            page = app.workspace("1", "2")
        self.assertEqual(page["needs"], ["video_reader"])
        self.assertIn("not installed", page["extracted"]["7"]["parts"][0]["video_note"])
        stored = app.store.extracted("1", "2")["7"]["parts"][0]
        self.assertNotIn("video_note", stored, "the stored extract is left alone")

    def test_the_card_shows_the_servers_sentence_and_makes_none_of_its_own(self):
        card = GRADE_JS[GRADE_JS.index("function transcriptBlock"):GRADE_JS.index("function studioCard")]
        self.assertIn("${esc(p.video_note)}", card)
        self.assertEqual(card.count("${said}"), 2, "playable here or not")
        code = re.sub(r"/\*.*?\*/|//[^\n]*", "", card, flags=re.S)
        for claim in ("still frames", "raded from", "Claude"):
            self.assertNotIn(claim, code)

    def test_an_unscored_student_says_why_without_opening_the_work(self):
        self.cfg.video_grading = False
        row = {"id": videoread.key("7_clip1.mp4"), "why": grader.VIDEO_OFF}
        shown = grader.attach_video_notes(self.cfg, {"7": self.student(2)},
                                          {"students": {"7": {"videos_sent": [row]}}})
        self.assertEqual([p["video_unread"] for p in shown["7"]["parts"]], [True, False])
        callout = GRADE_JS[GRADE_JS.index("function noScoreNote"):GRADE_JS.index("function aiDeltaNote")]
        self.assertIn("filter(p => p.video_unread).map(p => p.video_note)", callout)

    def test_the_install_card_is_offered_beside_the_video(self):
        self.assertIn("needCards(S.ws.needs, needs, { found: reloadWork })", GRADE_JS)


class TheDownloadQuestion(Base):
    """Asked before a class of recordings comes down, so it is where an
    instructor decides whether the videos are worth fetching."""

    def test_it_says_what_becomes_of_a_video(self):
        for installed, on, sent in ((True, True, True), (False, True, False),
                                    (True, False, False), (False, False, False)):
            self.cfg.video_grading = on
            with reader(installed):
                said = grader.video_handling(self.cfg)
            self.assertEqual("sends Claude a transcript and still frames" in said, sent, said)
            self.assertEqual("Nothing from them is sent to Claude" in said, not sent, said)

    def test_the_dialog_shows_that(self):
        dialog = GRADE_JS[GRADE_JS.index("function askLargeDownload"):GRADE_JS.index("function visionModel")]
        self.assertIn("${esc(info.videos || '')}", dialog)
        self.assertNotIn("sent to Claude", dialog)

    def test_no_file_note_says_video_is_never_sent(self):
        path = self.root / "clip.mp4"
        path.write_bytes(b"x")
        note = extract._extract_file_once(path).note
        self.assertNotIn("never", note)
        self.assertIn("transcript and still frames, unless video_grading is false", note)


class TheReaderIsAnOptionalTool(Base):
    def rows(self):
        return {row["tool"]: row for row in tools.install_plan(self.cfg)["rows"]}

    def test_missing_it_is_offered_by_itself(self):
        with reader(False):
            info = tools.detect(self.cfg)["video_reader"]
            row = self.rows()["video_reader"]
        self.assertFalse(info["ok"])
        self.assertTrue(info["can_install"])
        self.assertEqual(info["install"], "python -m pip install faster-whisper")
        self.assertEqual((row["how"], row["package"]), ("pip", "faster-whisper"))

    def test_here_or_unwanted_it_is_not(self):
        with reader(True):
            self.assertNotIn("video_reader", self.rows())
            self.assertTrue(tools.detect(self.cfg)["video_reader"]["ok"])
        self.cfg.video_grading = False
        with reader(False):
            self.assertNotIn("video_reader", self.rows())

    def test_looking_for_it_does_not_load_it(self):
        """Loading the speech engine takes a while, and /api/health looks."""
        for name in videoread.LIBRARIES:
            (self.root / name).mkdir()
            (self.root / name / "__init__.py").write_text("raise AssertionError('loaded')")
        with mock.patch.object(sys, "path", [str(self.root)]):
            self.assertTrue(videoread.installed())

    def test_every_card_with_an_install_button_has_something_behind_it(self):
        for name, info in tools.detect(self.cfg).items():
            if info["can_install"]:
                self.assertIn(name, routes.INSTALL_ROW)

    def test_the_package_and_the_example_settings_name_it(self):
        self.assertIn(f'video = ["{videoread.PACKAGE}',
                      (REPO / "pyproject.toml").read_text(encoding="utf-8"))
        example = json.loads((REPO / "config.example.json").read_text(encoding="utf-8"))
        self.assertIs(example["video_grading"], Config().video_grading)


class Doctor(Base):
    def lines(self, here=True, **state):
        with reader(here), mock.patch.object(videoread, "check", return_value={
                "ok": True, "detail": "", "model": True, **state}):
            return "\n".join(main._video_lines(self.cfg, tools.detect(self.cfg)["video_reader"]))

    def test_each_state_has_its_own_words(self):
        self.assertIn("speech model: downloaded", self.lines())
        self.assertIn("huggingface.co and hf.co", self.lines(model=False))
        missing = self.lines(here=False)
        self.assertIn("not installed", missing)
        self.assertIn("python -m pip install faster-whisper", missing)
        broken = self.lines(ok=False, detail="ImportError: DLL load failed")
        self.assertIn("does not start", broken)
        self.assertIn("DLL load failed", broken)
        self.cfg.video_grading = False
        self.assertIn("OFF", self.lines(here=False))


if __name__ == "__main__":
    unittest.main()
