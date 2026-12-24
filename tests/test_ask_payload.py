"""What a question about one student's work sends, and what its prompt says it
sends.

"Ask about this work" was built from the student's text alone. For a student
who had turned in only a video, or only screenshots, the prompt said "(nothing
submitted)" beside a score of 8. No picture was attached and nothing said so.
These read the payload itself on both backends, as test_picture_payload.py
does, with a real Store underneath.

A question never starts a reading of a video, which can take minutes. Every
question asked here checks that.
"""
import copy
import re
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from courseforge import blender, grader, llm, nicknames, videoread
from courseforge.extract import Extracted, Submission
from courseforge.pseudonym import Pseudonymizer
from courseforge.store import Store
from tests.test_blend_report import SETUP_STATS
from tests.test_picture_payload import (REPLY, RUBRIC, StudentWork, ViaTheApi, ViaTheCli,
                                        picture, pictures_in)

NOTHING = "(nothing submitted)"
NOT_ATTACHED = "Turned in, but NOT attached to this question"
SHEET = "the contact sheet"


class AskingSends(StudentWork):
    """One question, asked for real as far as the wire. Run on each backend."""
    lead = ""                               # a sync keeps each student's files in a folder

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = Store(Path(tmp.name) / "data")
        self.students = [{"id": 7, "name": "Pat Doe"}, {"id": 8, "name": "Sam Roe"}]
        self.store.save_students("1", self.students)
        adir = self.store.assignment_dir("1", "2")
        self.assignment = {"name": "Show me", "points_possible": 10}
        self.store.write(adir / "assignment.json", self.assignment)
        self.work_in(adir, adir / "files" / "7 - Doe, Pat")
        self.slow = []
        for name in ("_frames", "_transcribe"):
            patch = mock.patch.object(videoread, name, side_effect=AssertionError("read a video"))
            self.slow.append(patch.start())
            self.addCleanup(patch.stop)
        self.listen("They built three rooms.")

    # -- what they turned in
    def pics(self, count):
        return [Extracted(Path(p).name, kind="image", path=p) for p in self.shots(count)]

    def clip(self, name="clip.mp4", read=True, **reading):
        """A video. Grading has read it unless told otherwise."""
        part = self.video(name, **reading)
        if not read:
            shutil.rmtree(videoread.cache_dir_for(Path(part["path"]), self.adir / "video"))
        return Extracted(name, kind="video", path=part["path"], data=part["data"])

    def turned_in(self, *parts, **changes):
        """The entry a sync writes for these parts, and the Blender pass after it
        for a .blend that has its report."""
        sub = Submission(list(parts))
        read = Submission([p for p in parts if p.kind != "blend"])
        entry = {"user_id": "7", "name": "Pat Doe", "pseudonym": "S-001", "status": "submitted",
                 "filenames": [Path(p.path).name for p in parts if p.path],
                 "parts": [{"label": p.label, "kind": p.kind, "note": p.note, "words": p.words,
                            "text": p.text, "path": p.path, "data": p.data} for p in parts],
                 "body_text": read.text, "text": read.text, "words": read.words,
                 "unreadable": [p.label for p in sub.unreadable],
                 "images": [p.path for p in sub.images], "videos": [p.label for p in sub.videos],
                 "sheets": [], "models": [], "_files_dir": str(self.adir / "files")}
        if any(p.kind == "blend" for p in parts):
            blender.refresh_entry(entry)
        return {**entry, **changes}

    # -- asking
    def ask(self, entry, question="What did they turn in?", history=None, graded=None,
            classmates=()):
        """The result, and the content of the message that went out."""
        uid = entry["user_id"]
        self.store.save_extracted("1", "2", {e["user_id"]: e for e in (entry, *classmates)})
        self.store.save_draft("1", "2", {"rubric": RUBRIC, "students": {
            uid: {"total": 8, "scores": {"c1": 8}, "source": "claude", **(graded or {})}}})
        out = grader.ask_about(self.cfg, self.store, "1", "2", uid, question, history)
        self.assertEqual(out["answer"], "They built three rooms.")
        for reading in self.slow:
            reading.assert_not_called()
        return out, self.contents()[-1]

    def agree(self, out, content):
        """The prompt accounts for every attached picture by the number it goes
        out under, and for no picture that isn't there. Returns the prompt."""
        sent, prompt = pictures_in(content), content[-1]["text"]
        self.assertNotIn(NOTHING, prompt)
        self.assertEqual([content[i - 1].get("text") for i, block in enumerate(content)
                          if block["type"] == "image"],
                         [f"Picture {n}:" for n in range(1, len(sent) + 1)])
        said = {1: SHEET} if "Picture 1 is a contact sheet" in prompt else {}
        for n, name in re.findall(r"^- Picture (\d+): (\S+)", prompt, re.M):
            said[int(n)] = name
        for name, first, last in re.findall(
                r"^- (\S+): .*still frames? on pictures? (\d+)(?: to (\d+))?", prompt, re.M):
            said.update(dict.fromkeys(range(int(first), int(last or first) + 1), name))
        whose = {p.read_bytes(): p.name for p in self.files.glob("*.png")}
        whose.update({data: name for data, (name, _count) in self.frames_on.items()})
        whose.update({p.read_bytes(): SHEET for p in self.files.glob("*.sheet.png")})
        self.assertEqual(said, {n: whose[data] for n, data in enumerate(sent, start=1)})

        self.assertNotIn("rationale", prompt, "advice for grading, not for an answer")
        self.assertEqual(out["images_sent"], len(sent))
        self.assertEqual(out["model"], self.models()[-1])
        self.assertEqual(out["model"], "sonnet" if sent else "opus")
        return prompt

    def not_attached(self, prompt):
        """What the prompt lists as turned in and not attached."""
        if NOT_ATTACHED not in prompt:
            return []
        return prompt.split(NOT_ATTACHED)[1].split("\n\n")[0].splitlines()[1:]

    # -- the two that were said to have turned in nothing
    def test_only_a_video_that_grading_has_read(self):
        out, content = self.ask(self.turned_in(self.clip()))
        prompt = self.agree(out, content)
        self.assertEqual(len(pictures_in(content)), 4)
        self.assertIn("| files: clip.mp4\n", prompt)
        self.assertIn("- clip.mp4: its transcript is in the work below; "
                      "36 still frames on pictures 1 to 4", prompt)
        self.assertIn("[0:01] This is", prompt)
        self.assertEqual(self.not_attached(prompt), [])

    def test_only_screenshots(self):
        out, content = self.ask(self.turned_in(*self.pics(3)))
        prompt = self.agree(out, content)
        self.assertEqual(len(pictures_in(content)), 3)
        self.assertIn("- Picture 2: shot1.png (24 x 16 px PNG", prompt)
        self.assertEqual(self.not_attached(prompt), [])

    # -- videos
    def test_a_video_nobody_has_read(self):
        out, content = self.ask(self.turned_in(self.clip(read=False)), graded={"total": None})
        prompt = self.agree(out, content)
        self.assertEqual(self.not_attached(prompt), [
            "- clip.mp4, a video: grading has not read it on this computer."])
        self.assertNotIn("Transcript of the audio", prompt)

    def test_a_video_changed_since_it_was_read(self):
        clip = self.clip()
        Path(clip.path).write_bytes(b"handed in again, under the same name")
        prompt = self.agree(*self.ask(self.turned_in(clip)))
        self.assertEqual(len(self.not_attached(prompt)), 1)
        self.assertNotIn("talking over", prompt)

    def test_it_says_what_the_grade_was_given(self):
        """Graded for real first, so the record is the one a draft keeps."""
        entry = self.turned_in(*self.pics(2), self.clip("a.mp4"), self.clip("b.mp4", said=False))
        self.listen(REPLY)
        graded = grader.grade_one(self.cfg, self.assignment, RUBRIC, entry, "",
                                  pseud=Pseudonymizer(self.students))
        graded_from = pictures_in(self.contents()[-1])
        self.listen("They built three rooms.")
        out, content = self.ask(entry, graded=graded)
        prompt = self.agree(out, content)
        self.assertEqual(pictures_in(content), graded_from, "the same evidence as the grade")
        self.assertIn("36 still frames on pictures 3 to 6. Claude's grade was given its "
                      "transcript and 36 still frames.", prompt)
        self.assertIn("no speech was heard in it; 36 still frames on pictures 7 to 10. Claude's "
                      "grade was given 36 still frames. No speech was heard in it.", prompt)
        # An instructor who sets the score keeps Claude's grade under theirs.
        out, content = self.ask(entry, graded={"total": 9, "source": "human", "ai": graded})
        self.assertIn("Claude's grade was given its transcript and 36 still frames.",
                      self.agree(out, content))

    def record(self, name="clip.mp4", **changes):
        return {"videos_sent": [{"id": videoread.key(name), "why": "", "lines": 1, "cut": "",
                                 "frames": 36, "of": 36, "pictures": [1, 4], **changes}]}

    def test_graded_on_another_computer(self):
        """The draft travels between an instructor's computers. The readings
        don't."""
        out, content = self.ask(self.turned_in(self.clip(read=False)),
                                graded=self.record(cut="41:10"))
        self.assertEqual(self.not_attached(self.agree(out, content)), [
            "- clip.mp4, a video: grading has not read it on this computer. Claude's grade was "
            "given its transcript as far as 41:10 and 36 still frames."])

    def test_the_grade_had_nothing_of_it_either(self):
        entry = self.turned_in(self.clip(read=False))
        for switched_on, kept, said in (
                (True, "the file has sound but no picture",
                 "grading has not read it on this computer. Claude's grade was given nothing "
                 "of it. The reason kept with that grade: the file has sound but no picture."),
                (False, grader.VIDEO_OFF,
                 "video grading is switched off in config.json. Claude's grade was given "
                 "nothing of it either.")):
            self.cfg.video_grading = switched_on
            out, content = self.ask(entry, graded={
                "total": None, "videos_sent": [{"id": videoread.key("clip.mp4"), "frames": 0,
                                                "why": kept}]})
            self.assertEqual(self.not_attached(self.agree(out, content)),
                             [f"- clip.mp4, a video: {said}"])

    def test_switched_off_nothing_of_a_video_is_sent(self):
        """Even when it was read before it was switched off."""
        self.cfg.video_grading = False
        out, content = self.ask(self.turned_in(self.clip()))
        prompt = self.agree(out, content)
        self.assertEqual(pictures_in(content), [])
        self.assertNotIn("talking over", prompt)
        self.assertEqual(self.not_attached(prompt), [
            "- clip.mp4, a video: video grading is switched off in config.json."])

    def test_a_reading_made_before_needs_no_reader(self):
        self.reader.return_value = False
        out, content = self.ask(self.turned_in(self.clip()))
        self.assertIn("talking over", self.agree(out, content))
        self.assertEqual(len(pictures_in(content)), 4)

    def test_no_reader_and_never_read(self):
        self.reader.return_value = False
        out, content = self.ask(self.turned_in(self.clip(read=False)))
        self.assertEqual(self.not_attached(self.agree(out, content)), [
            "- clip.mp4, a video: the video reader is not installed on this computer."])

    def test_a_fourth_video(self):
        clips = [self.clip(f"clip{n}.mp4") for n in range(1, 5)]
        out, content = self.ask(self.turned_in(*clips))
        prompt = self.agree(out, content)
        self.assertEqual(len(pictures_in(content)), 12)
        self.assertEqual(self.not_attached(prompt), [
            "- clip4.mp4, a video: only a student's first 3 videos are read."])

    def test_a_video_whose_file_is_not_here(self):
        clip = self.clip()
        Path(clip.path).unlink()
        out, content = self.ask(self.turned_in(clip), graded=self.record())
        self.assertEqual(self.not_attached(self.agree(out, content)), [
            "- clip.mp4, a video: its file is not on this computer. Claude's grade was given "
            "its transcript and 36 still frames."])

    def test_a_canvas_recording(self):
        """A sync from before these were understood kept nothing of one, so it
        is found in what Canvas sent."""
        self.store.write(self.adir / "submissions.json", [
            {"user_id": 7, "submission_type": "media_recording", "attempt": 1,
             "submitted_at": "2026-10-02T15:00:00Z"}])
        out, content = self.ask(self.turned_in())
        self.assertEqual(self.not_attached(self.agree(out, content)), [
            "- Canvas media recording: recorded in Canvas, so it stays there and is not "
            "downloaded."])

    def test_two_students_with_the_same_file_name(self):
        pats = self.turned_in(self.clip())
        pats_frames = list(self.frames_on)
        self.work_in(self.adir, self.adir / "files" / "8 - Roe, Sam")
        self.shades = iter(range(9100, 9999, 7))
        sams = {**self.turned_in(self.clip()), "user_id": "8", "name": "Sam Roe",
                "pseudonym": "S-002"}
        sams_frames = list(self.frames_on)
        self.assertFalse(set(pats_frames) & set(sams_frames))
        for entry, frames in ((pats, pats_frames), (sams, sams_frames)):
            self.assertEqual(pictures_in(self.ask(entry)[1]), frames)

    # -- how much goes
    def test_the_most_a_question_can_send_fits_one_message(self):
        clips = [self.clip(f"clip{n}.mp4") for n in range(1, 4)]
        out, content = self.ask(self.turned_in(*self.pics(8), *clips))
        self.agree(out, content)
        self.assertEqual(out["images_sent"], llm.MAX_IMAGES)

    def test_pictures_past_the_limit_are_named(self):
        out, content = self.ask(self.turned_in(*self.pics(10)))
        prompt = self.agree(out, content)
        self.assertEqual(len(pictures_in(content)), 8)
        self.assertEqual(self.not_attached(prompt), ["- 2 pictures: shot8.png, shot9.png"])

    def test_a_scan_does_not_list_every_page(self):
        pages = [Extracted(f"scan.pdf page {n}", kind="image", path=str(self.files / f"p{n}.png"))
                 for n in range(1, 41)]
        out, content = self.ask(self.turned_in(*pages))
        self.assertEqual(self.not_attached(self.agree(out, content)), [
            "- 40 pictures: " + ", ".join(f"scan.pdf page {n}" for n in range(1, 13))
            + " and 28 more"])

    def test_a_picture_that_cannot_be_sent(self):
        shots = self.pics(2)
        broken = self.files / "photo.heic"
        broken.write_bytes(b"not a picture Pillow can open")
        out, content = self.ask(self.turned_in(
            shots[0], Extracted("photo.heic", kind="image", path=str(broken)), shots[1]))
        prompt = self.agree(out, content)
        self.assertEqual(len(pictures_in(content)), 2)
        self.assertEqual(self.not_attached(prompt), ["- 1 picture: photo.heic"])

    def test_a_picture_is_called_what_the_page_calls_it(self):
        path = picture(self.files / "image1.png", 5)
        out, content = self.ask(self.turned_in(
            Extracted("notes.docx", text="See the picture."),
            Extracted("notes.docx — image1.png", kind="image", path=str(path))))
        self.assertIn("- Picture 1: notes.docx — image1.png (24 x 16 px PNG", content[-1]["text"])

    def test_long_writing_and_long_videos_each_keep_their_own_room(self):
        clips = [self.clip(f"clip{n}.mp4", lines=900) for n in range(1, 4)]
        out, content = self.ask(self.turned_in(
            Extracted("essay.docx", text="word " * 15_000), *clips))
        prompt = self.agree(out, content)
        self.assertEqual(prompt.count("[...truncated for length...]"), 1)
        cut = re.search(r"clip3\.mp4: its transcript is in the work below, as far as (\S+);",
                        prompt).group(1)
        self.assertEqual(prompt.count(f"[transcript cut at {cut} for length"), 3)
        out, content = self.ask(self.turned_in(
            Extracted("essay.docx", text="word " * 15_000), self.clip("quiet.mp4", said=False)))
        self.assertIn("## Video: quiet.mp4", self.agree(out, content))

    # -- Blender
    def scene(self, name):
        """A .blend that Blender has read."""
        return Extracted(name, kind="blend", text=blender.scene_report(
            {"stats": copy.deepcopy(SETUP_STATS)}, name))

    def test_only_a_blend(self):
        out, content = self.ask(self.turned_in(self.scene("chair.blend")))
        prompt = self.agree(out, content)
        self.assertIn("--- chair.blend ---\nBlender scene report for chair.blend\n", prompt)
        self.assertIn("words of text: 0 (not counting the scene report)", prompt)

    def test_a_blend_beside_writing_and_a_video(self):
        out, content = self.ask(self.turned_in(
            self.scene("chair.blend"), Extracted("essay.docx", text="My three rooms."),
            self.clip()))
        prompt = self.agree(out, content)
        self.assertIn("words of text: 6 (not counting the scene report or transcripts)", prompt)
        self.assertLess(prompt.index("Blender scene report for"), prompt.index("My three rooms."))
        self.assertLess(prompt.index("My three rooms."), prompt.index("## Video: clip.mp4"))

    def test_reports_come_out_of_the_writings_room_and_not_the_videos(self):
        clips = [self.clip(f"clip{n}.mp4", lines=900) for n in range(1, 4)]
        scenes = [self.scene(f"chair{n}.blend") for n in range(1, 5)]
        self.assertGreater(sum(len(s.text) for s in scenes), 6_000, "enough to push something out")
        out, content = self.ask(self.turned_in(
            Extracted("essay.docx", text="word " * 15_000), *scenes, *clips))
        prompt = self.agree(out, content)
        for scene in scenes:
            self.assertIn(scene.text, prompt)
        self.assertEqual(prompt.count("[...truncated for length...]"), 1)       # the essay
        self.assertEqual(len(re.findall(r"^\[transcript cut at", prompt, re.M)), 3)

    def test_a_contact_sheet_is_described_when_it_goes_and_when_it_does_not(self):
        picture(self.files / "chair.sheet.png", 9)
        report = blender.scene_report({"stats": {"counts": {"objects": 1}}}, "chair.blend")
        for vision, text, count, why in (
                (True, "", 2, ""),
                (False, "", 1, '"blend_vision" is false in config.json'),
                (True, report, 1,
                 "the scene report in the work below was read from the same file")):
            self.cfg.blend_vision = vision
            out, content = self.ask(self.turned_in(
                Extracted("chair.blend", kind="blend", text=text),
                *self.pics(1), sheets=["7 - Doe, Pat/chair.sheet.png"]))
            prompt = self.agree(out, content)
            self.assertEqual(len(pictures_in(content)), count)
            self.assertEqual("PRODUCED BY THIS GRADING TOOL, NOT BY THE STUDENT" in prompt, not why)
            said = "This tool rendered a contact sheet of their 3D model. It is NOT attached: "
            self.assertEqual(f"{said}{why}." in prompt, bool(why))

    def test_only_the_first_of_two_contact_sheets_goes(self):
        for n, name in enumerate(("chair", "table")):
            picture(self.files / f"{name}.sheet.png", n)
        out, content = self.ask(self.turned_in(
            Extracted("chair.blend", kind="blend"), Extracted("table.blend", kind="blend"),
            sheets=["7 - Doe, Pat/chair.sheet.png", "7 - Doe, Pat/table.sheet.png"]))
        self.assertEqual(len(pictures_in(content)), 1)
        self.assertIn("rendered 2 of them. The rest are NOT attached.", content[-1]["text"])

    # -- everything else that is work
    def test_a_document_that_would_not_open(self):
        """An error's own words can hold a path, so they stay here."""
        out, content = self.ask(self.turned_in(
            Extracted("essay.doc", kind="binary", path=str(self.files / "essay.doc"),
                      note="legacy .doc — ask the student to resubmit as .docx or PDF"),
            Extracted("plan.docx", kind="error", path=str(self.files / "plan.docx"),
                      note="FileNotFoundError: '/data/files/7 - Doe, Pat/plan.docx'")))
        prompt = self.agree(out, content)
        self.assertEqual(self.not_attached(prompt), [
            "- essay.doc: not converted to text (legacy .doc — ask the student to resubmit as "
            ".docx or PDF).",
            "- plan.docx: not converted to text."])
        self.assertNotIn("FileNotFoundError", prompt)

    def test_a_file_that_was_not_downloaded(self):
        skipped = ("download failed: big.mp4 (skipped: 220 MB is over the 150 MB limit. Re-sync "
                   "and choose Download all to fetch it)")
        out, content = self.ask(self.turned_in(Extracted(skipped, kind="error")))
        self.assertEqual(self.not_attached(self.agree(out, content)), [f"- {skipped}"])

    def test_work_in_a_comment(self):
        url = "https://drive.example.com/abc"
        link = Extracted(f"Link in a submission comment: {url}", kind="linked",
                         note="it points outside Canvas, so nothing was downloaded. Open it "
                              "and grade what it shows yourself", data={"video": False, "url": url})
        out, content = self.ask(self.turned_in(link, comment_work=[
            {"at": "2026-10-02T15:00:00Z", "text": f"Pat Doe here, my level is at {url}"}]))
        prompt = self.agree(out, content)
        self.assertEqual(self.not_attached(prompt), [
            "- Link in a submission comment: it points outside Canvas, so nothing was downloaded."])
        self.assertIn("my level is at", prompt)
        self.assertNotIn("Doe", prompt)

    def test_a_file_with_no_text_in_it_was_still_turned_in(self):
        self.agree(*self.ask(self.turned_in(
            Extracted("blank.txt", text="", path=str(self.files / "blank.txt")))))

    def test_submitted_with_nothing_kept_of_it(self):
        """A web address turned in: Canvas has it, and the sync keeps none of it."""
        out, content = self.ask(self.turned_in())
        self.assertIn("(They did turn work in. There is no text of it to show here.)",
                      self.agree(out, content))

    def test_nothing_at_all_is_still_nothing(self):
        _out, content = self.ask(self.turned_in(status="unsubmitted"), graded={"total": None})
        prompt = content[-1]["text"]
        self.assertIn(NOTHING, prompt)
        self.assertNotIn("What this student turned in", prompt)
        self.assertEqual(self.models(), ["opus"])

    def test_writing_goes_as_it_did(self):
        out, content = self.ask(self.turned_in(Extracted("essay.docx", text="My three rooms.")))
        prompt = self.agree(out, content)
        self.assertIn("--- essay.docx ---\nMy three rooms.", prompt)
        self.assertNotIn("What this student turned in", prompt)

    def test_words_are_the_ones_they_wrote(self):
        out, content = self.ask(self.turned_in(self.clip(lines=50)))
        self.assertIn("words of text: 0 (not counting transcripts)", self.agree(out, content))

    # -- names
    def test_no_name_goes_out(self):
        """Not one in a file's name, wherever the prompt has it, nor one spoken
        in a video, nor one typed into this question or an earlier one."""
        self.cfg.max_images_per_student = 2
        nicknames.bind(self.store.root)
        self.addCleanup(nicknames.bind, None)
        nicknames.current().write({"7": {"nickname": "Patty", "updated": ""}})
        self.store.save_instructions(
            "1", "2", "Patty may skip room 3. Pat_Doe_essay.docx is a draft.")
        report = blender.scene_report({"stats": {"counts": {"objects": 1}}}, "Pat_Doe_chair.blend")
        shots = [Extracted(name, kind="image", path=str(picture(self.files / name, n)))
                 for n, name in enumerate(("Doe-Pat-0.png", "PatDoe1.png", "pdoe2.png",
                                           "patdoelevel3.png"))]
        entry = self.turned_in(
            Extracted("Canvas text entry", text="Patty Doe. It's all in Pat_Doe_essay.docx, with "
                                                "help from Sam Roe."),
            Extracted("Pat_Doe_essay.docx", text="My three rooms."),
            Extracted("PatDoeDoor.cs", text="class PatDoeDoor { }"),
            Extracted("Pat_Doe_chair.blend", kind="blend", text=report),
            Extracted("Pat_Doe_old.doc", kind="binary", note="legacy .doc"),
            *shots, self.clip("Pat_Doe_level.mp4"), self.clip("Patty_menu.mp4", read=False),
            filenames=["Pat+Doe+essay.docx", "Pat_Doe_chair.blend"])
        _out, content = self.ask(
            entry, "Did Patty use Sam Roe's idea?", graded=self.record("Patty_menu.mp4"),
            history=[{"role": "user", "text": "Is this Patty's own work, or Sam's?"},
                     {"role": "error", "text": "OSError: /data/7 - Doe, Pat/Pat_Doe_level.mp4"},
                     {"role": "claude", "text": "Pat Doe wrote it."}])
        self.assertEqual(len(pictures_in(content)), 2 + 4)
        said = "\n".join([self.systems()[-1], *(b["text"] for b in content if b["type"] == "text")])
        names = r"(?:patdoe|pdoe|(?<![a-z])(?:pat|doe|patty|sam|roe)(?![a-z]))"
        self.assertEqual(re.findall(f".*{names}.*", said, re.I), [])
        for kept in ("- Picture 1: S-001-0.png (", "- Picture 2: S-001 1.png (",
                     "- 2 pictures: S-001 2.png, S-001 level3.png",
                     "--- S001_Door.cs ---\nclass S001_Door { }",
                     "--- S-001 essay.docx ---", "scene report for S-001 chair.blend",
                     "all in S-001 essay.docx", "S-001 level.mp4: its transcript",
                     "S-001 menu.mp4, a video", "S-001 old.doc:", "S-002's idea?"):
            self.assertIn(kept, said)

    def test_a_classmate_who_enrolled_after_the_class_list_was_saved(self):
        """Only the synced work has Kim's name. When the list is read again, Kim
        comes first on it, and Pat's own number would have been Kim's."""
        kim = self.turned_in(user_id="5", name="Kim Loe", pseudonym="U-5")
        sam = self.turned_in(user_id="8", name="Sam Roe", pseudonym="S-002")
        entry = self.turned_in(Extracted("Canvas text entry", text="Kim Loe and Sam Roe helped."))
        for listed in (self.students, [{"id": 5, "name": "Kim Loe"}, *self.students]):
            self.store.save_students("1", listed)
            prompt = self.agree(*self.ask(entry, "Did Kim help Pat?", classmates=[kim, sam]))
            for kept in ("## Student S-001\n", "U-5 and S-002 helped.", "Did U-5 help S-001?"):
                self.assertIn(kept, prompt)

    def test_names_stay_when_tags_are_off(self):
        self.cfg.pseudonymize = False
        out, content = self.ask(self.turned_in(
            Extracted("Pat_Doe_essay.docx", text="My three rooms."), self.clip()))
        self.assertIn("--- Pat_Doe_essay.docx ---", self.agree(out, content))

    # -- the conversation
    def test_an_error_is_not_an_answer(self):
        _out, content = self.ask(self.turned_in(*self.pics(1)), "And now?", history=[
            {"role": "user", "text": "How many rooms?"},
            {"role": "error", "text": "Rate limited by the API"}])
        self.assertNotIn("Rate limited", content[-1]["text"])
        self.assertIn("## Instructor asked\nHow many rooms?", content[-1]["text"])


class AskingThroughTheCli(ViaTheCli, AskingSends, unittest.TestCase):
    pass


class AskingThroughTheApi(ViaTheApi, AskingSends, unittest.TestCase):
    pass


if __name__ == "__main__":
    unittest.main()
