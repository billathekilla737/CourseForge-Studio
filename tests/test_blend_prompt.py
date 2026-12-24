"""The scene report has to be in what Claude is sent, not only on the page.

Found December 2026: after a sync and a Blender pass the report was on the page
and in the stored text, and no prompt had it. Grading said "You have the file.
Never say you could not open a .blend" over a work section that read "(nothing
submitted)". The sync keeps what it read as body_text, that is what gets sent,
and Blender runs after the sync.

Everything here goes through the real sync, the real Blender pass (with Blender
itself faked) and the real prompts, and reads the work section Claude gets.
"""
import copy
import io
import json
import re
import shutil
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from courseforge import blender, grader
from courseforge.claude_cli import ClaudeResult
from courseforge.config import Config
from courseforge.store import Store
from tests.test_blend_report import SETUP_STATS
from tests.test_unreadable_documents import minimal_docx

HOST = "https://canvas.example.edu"
ROSTER = [{"id": 7, "name": "Pat Doe"}, {"id": 8, "name": "Sam Roe"}]
RUBRIC = [{"id": "c1", "label": "Model", "points": 10, "detail": "", "ratings": []}]
BLEND = b"BLENDER-v402" + b"\0" * 64
# Underscores and digits don't hide a name from this one. "path" and "does" are not names.
NAMED = re.compile(r"(?<![a-z])(?:pat|doe|sam|roe)(?![a-z])", re.IGNORECASE)

POSTS = {"view": [
    {"user_id": 8, "created_at": "2026-12-01T00:00:00Z", "message": "<p>Sam Roe here. I made a barrel.</p>",
     "replies": [{"user_id": 7, "created_at": "2026-12-01T02:00:00Z",
                  "message": "<p>Good hoops, Sam Roe.</p>"}]},
    {"user_id": 7, "created_at": "2026-12-01T01:00:00Z", "message": "<p>My crate has a loose lid.</p>",
     "replies": []}]}

ESSAY = {"id": 9, "position": 1, "question_type": "essay_question", "question_name": "Explain",
         "question_text": "<p>Why bevel an edge?</p>", "points_possible": 10}


def zipped(members):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, data in members.items():
            zf.writestr(name, data)
    return buf.getvalue()


class FakeCanvas:
    def __init__(self):
        self.about = {"submission_types": ["online_upload"]}
        self.rows, self.files, self.posts = [], {}, None

    def assignment(self, cid, aid):
        return {"id": aid, "name": "Low-Poly Prop", "points_possible": 10, **self.about}

    def submissions(self, cid, aid, history=False):
        return self.rows

    def discussion_view(self, cid, topic_id):
        return self.posts

    def quiz_questions(self, cid, quiz_id):
        return [ESSAY]

    def quiz_submissions(self, cid, quiz_id):
        return [{"id": 70 + r["user_id"], "user_id": r["user_id"], "score": 0,
                 "workflow_state": "pending_review", "attempt": 1} for r in self.rows]

    def attached(self, files):
        first = 100 + len(self.files)
        self.files.update(files)
        return [{"id": first + i, "filename": n, "display_name": n, "size": len(data),
                 "url": f"{HOST}/files/{first + i}/download?name={n}"}
                for i, (n, data) in enumerate(files.items())]

    def download(self, url, dest, max_bytes=None):
        Path(dest).parent.mkdir(parents=True, exist_ok=True)
        Path(dest).write_bytes(self.files[url.rpartition("name=")[2]])
        return dest


def work_section(prompt):
    """What the prompt gives as the student's work. A quiz has "## " lines of its own."""
    return re.split(r"\n## (?:Work the student put|The \.blend file|About the attached|Reply format|"
                    r"The instructor's question)", prompt.split("## The student's work\n", 1)[1])[0].strip()


class Fixture(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.store = Store(self.tmp / "data")
        self.store.save_students(1, ROSTER)
        self.cfg = Config()
        self.cfg.base_url = HOST
        self.cfg.humanize = False
        self.canvas = FakeCanvas()
        self.result = {"ok": True, "stats": copy.deepcopy(SETUP_STATS)}
        self.opened = []            # each .blend Blender was started for
        for patch in (mock.patch.object(grader.browse, "refresh_quietly"),
                      mock.patch.object(blender, "find_blender", return_value="blender"),
                      mock.patch.object(blender, "extract", side_effect=self.fake_blender)):
            patch.start()
            self.addCleanup(patch.stop)

    def fake_blender(self, path, out_dir, *args, **kw):
        self.opened.append(Path(path).name)
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / "stats.json").write_text(json.dumps(self.result), encoding="utf-8")
        return copy.deepcopy(self.result)

    def turn_in(self, files, body="", uid=7, **row):
        self.canvas.rows.append({
            "user_id": uid, "workflow_state": "submitted", "attempt": 1, "body": body,
            "submitted_at": "2026-12-01T00:00:00Z", "attachments": self.canvas.attached(files), **row})

    def sync(self):
        grader.sync_assignment(self.cfg, self.canvas, self.store, 1, 2)
        return self.store.extracted(1, 2)

    def sync_and_run_blender(self):
        self.sync()
        blender.process_assignment(self.cfg, self.store, 1, 2)
        return self.store.extracted(1, 2)

    def prompts(self, uid="7"):
        """What grading this student sends, and what a question about them sends."""
        sent = []

        def fake_run(prompt, **kw):
            sent.append(prompt)
            return ClaudeResult(text="{}", data={
                "criteria": [{"id": i, "points": 8, "rationale": "Fine."} for i in ("c1", "q9")],
                "comment": "", "flags": [], "confidence": "high", "needs_human": False,
                "needs_human_reason": ""})

        synced = self.store.extracted(1, 2)
        with mock.patch.object(grader.llm, "run", side_effect=fake_run):
            grader.grade_one(self.cfg, self.store.assignment(1, 2), RUBRIC, synced[uid], "",
                             pseud=grader._class_pseud(self.cfg, self.store, 1, synced))
            grader.ask_about(self.cfg, self.store, 1, 2, uid, "Is it enough?")
        self.assertEqual(len(sent), 2, "one of the prompts was never sent")
        return sent

    def works_with_report(self, name="crate.blend"):
        """The work section of each prompt, once the whole report is seen to be in both."""
        graded, asked = self.prompts()
        self.assertIn("You have the file", graded)
        works = [work_section(graded), work_section(asked)]
        for work in works:
            self.assertIn(f"--- {name} ---\nBlender scene report for {name}\n", work)
            self.assertIn("Final Tris (Statistics overlay count): 224.", work)
            self.assertIn("stack: Mirror MIRROR(clipping on, axis X)", work)       # its last line
            self.assertEqual(work.count("Blender scene report for"), 1)
        return works


class BothPromptsCarryTheReport(Fixture):
    def test_a_blend_alone(self):
        self.turn_in({"crate.blend": BLEND})
        self.sync_and_run_blender()
        for work in self.works_with_report():
            self.assertNotIn("(nothing submitted)", work)

    def test_a_blend_with_a_written_part(self):
        self.turn_in({"notes.docx": minimal_docx(), "crate.blend": BLEND}, body="<p>I beveled the lid.</p>")
        self.sync_and_run_blender()
        for work in self.works_with_report():
            self.assertIn("--- Canvas text entry ---\nI beveled the lid.", work)
            self.assertIn("--- notes.docx ---\nword0 word1", work)

    def test_the_reports_words_are_not_the_students(self):
        """Four words and a heading went out as "word count: 580", to be held
        against a rubric that asks for a paragraph."""
        self.turn_in({"crate.blend": BLEND}, body="<p>I beveled the lid.</p>")
        self.sync_and_run_blender()
        graded, asked = self.prompts()
        self.assertIn("word count: 9 (not counting the scene report)", graded)
        self.assertIn("words of text: 9 (not counting the scene report)", asked)

    def test_a_blend_inside_a_zip(self):
        self.turn_in({"project.zip": zipped({"readme.txt": "Look at the lid.", "scenes/crate.blend": BLEND})})
        self.sync_and_run_blender()
        self.assertEqual(self.opened, ["zipproject_scenes_crate.blend"])
        for work in self.works_with_report("project/scenes/crate.blend"):
            self.assertIn("--- project/readme.txt ---\nLook at the lid.", work)
            self.assertNotIn("zipproject", work)

    def test_a_graded_discussion_with_a_blend(self):
        self.canvas.about = {"submission_types": ["discussion_topic"], "discussion_topic": {"id": 5}}
        self.canvas.posts = POSTS
        self.turn_in({"crate.blend": BLEND})
        entry = self.sync_and_run_blender()["7"]
        for work in self.works_with_report():
            self.assertIn("My crate has a loose lid.", work)
            self.assertIn("--- REPLY to S-002 (4 words) ---", work)
            self.assertIn("Good hoops, S-002.", work)
            self.assertEqual(work.count("ORIGINAL POST"), 1)
            self.assertNotRegex(work, NAMED)
        # The stored text keeps classmates' names for the page; the copy that is sent never had them.
        self.assertIn("Good hoops, Sam Roe.", entry["text"])
        self.assertNotIn("Good hoops", entry["body_text"])

    def test_two_blends_keep_their_order(self):
        self.turn_in({"crate_blockout.blend": BLEND, "crate_final.blend": BLEND})
        self.sync_and_run_blender()
        for prompt in self.prompts():
            self.assertEqual(re.findall(r"^Blender scene report for (.+)$", work_section(prompt), re.M),
                             ["crate_blockout.blend", "crate_final.blend"])

    def test_a_long_write_up_is_cut_before_the_report_is(self):
        # A Unity scene in the same zip is easily past the limit by itself.
        self.turn_in({"project.zip": zipped({"level.unity": "m_LocalPosition: 0\n" * 5000,
                                             "crate.blend": BLEND})})
        self.sync_and_run_blender()
        for work in self.works_with_report("project/crate.blend"):
            self.assertIn("m_LocalPosition", work)
            self.assertIn("[...truncated for length...]", work)

    def test_a_blend_blender_could_not_read_says_so(self):
        self.result = {"ok": False, "stats": {}, "errors": ["stats: unknown block type"]}
        self.turn_in({"crate.blend": BLEND})
        self.sync_and_run_blender()
        graded, asked = self.prompts()
        self.assertNotIn("You have the file", graded)
        for prompt in (graded, asked):
            self.assertIn("Blender could not read crate.blend. stats: unknown block type", work_section(prompt))


class EntriesAlreadyOnDisk(Fixture):
    def test_a_second_sync_keeps_the_report_without_running_blender_again(self):
        self.turn_in({"crate.blend": BLEND}, body="<p>I beveled the lid.</p>")
        self.sync_and_run_blender()
        self.sync()
        self.assertEqual(self.opened, ["crate.blend"])
        for work in self.works_with_report():
            self.assertIn("I beveled the lid.", work)

    def test_a_pass_from_before_the_fix_needs_no_new_sync(self):
        # What those entries look like: the report in the part and in text, and
        # body_text still as the sync left it.
        self.turn_in({"crate.blend": BLEND}, body="<p>I beveled the lid.</p>")
        entry = self.sync_and_run_blender()["7"]
        typed, report = "--- Canvas text entry ---\nI beveled the lid.", entry["parts"][1]["text"]
        self.assertTrue(report.startswith("Blender scene report for crate.blend"))
        entry.update(body_text=typed, text=f"{typed}\n\n--- crate.blend ---\n{report}")
        self.store.save_extracted(1, 2, {"7": entry})
        for work in self.works_with_report():
            self.assertIn(typed, work)

    def test_one_from_before_body_text_has_the_report_once(self):
        self.turn_in({"crate.blend": BLEND}, body="<p>I beveled the lid.</p>")
        entry = self.sync_and_run_blender()["7"]
        del entry["body_text"]
        blender.refresh_entry(entry)
        self.store.save_extracted(1, 2, {"7": entry})
        for work in self.works_with_report():
            self.assertIn("I beveled the lid.", work)


class TheBlenderPassLeavesTheRestAlone(Fixture):
    """The pass works out every student's text again, not only those with a .blend."""

    def quiz(self):
        """Pat Doe attached a scene to a comment on the quiz. Sam Roe only took it."""
        self.canvas.about = {"submission_types": ["online_quiz"], "quiz_id": 3}
        for uid, said, scene in ((7, "Edges catch the light.", {"crate.blend": BLEND}),
                                 (8, "A sharp edge looks fake.", {})):
            comments = [{"author_id": uid, "comment": "my scene", "created_at": "2026-12-01T01:00:00Z",
                         "attachments": self.canvas.attached(scene)}] if scene else []
            self.turn_in({}, uid=uid, body=f"<ul><li>user: {uid}, quiz: 3, score: 0.0</li></ul>",
                         submission_type="online_quiz", workflow_state="pending_review",
                         submission_comments=comments, submission_history=[
                             {"attempt": 1, "submission_data": [{"question_id": 9, "text": said}]}])

    def test_a_quiz_keeps_its_written_answers_beside_the_report(self):
        self.quiz()
        entry = self.sync_and_run_blender()["7"]
        self.assertIn("Edges catch the light.", entry["text"])
        for work in self.works_with_report("crate.blend (attached to a comment)"):
            self.assertIn("Prompt:\nWhy bevel an edge?\n\nStudent answer:\nEdges catch the light.", work)

    def test_a_quiz_taker_with_no_blend_is_still_graded_on_their_answers(self):
        self.quiz()
        before = self.sync()["8"]
        blender.process_assignment(self.cfg, self.store, 1, 2)
        self.assertEqual(self.store.extracted(1, 2)["8"], before)
        for prompt in self.prompts("8"):
            self.assertIn("A sharp edge looks fake.", work_section(prompt))
            self.assertNotIn("Blender scene report", prompt)

    def test_a_classmate_who_only_posted_is_unchanged(self):
        self.canvas.about = {"submission_types": ["discussion_topic"], "discussion_topic": {"id": 5}}
        self.canvas.posts = POSTS
        self.turn_in({"crate.blend": BLEND})
        self.turn_in({}, uid=8, body="<p>See my post.</p>")
        before = self.sync()["8"]
        blender.process_assignment(self.cfg, self.store, 1, 2)
        self.assertEqual(self.store.extracted(1, 2)["8"], before)


class AReportDoesNotCarryTheStudentsName(Fixture):
    """Nothing in a report used to be sent, so no name in one was ever at risk."""

    def assertUnnamed(self, prompts):
        for prompt in prompts:
            self.assertEqual([line for line in prompt.splitlines() if NAMED.search(line)], [])

    def test_in_the_name_of_the_blend(self):
        self.turn_in({"Pat_Doe_crate.blend": BLEND})
        self.sync_and_run_blender()
        self.works_with_report("S-001 crate.blend")
        self.assertUnnamed(self.prompts())

    def test_in_a_zip_whose_name_is_cut_short_on_disk(self):
        # A file out of a zip is saved under the first 20 letters of the zip's
        # name. Here those end in "Pat_Do", and nobody is called Do.
        self.turn_in({"Final_Project_Pat_Doe.zip": zipped({"crate.blend": BLEND})})
        self.sync_and_run_blender()
        self.assertEqual(self.opened, ["zipFinal_Project_Pat_Do_crate.blend"])
        prompts = self.prompts()
        self.assertUnnamed(prompts)
        for prompt in prompts:
            self.assertRegex(prompt, r"Blender scene report for Final.Project S-001/crate\.blend\n")
            self.assertNotIn("Do_crate", prompt)

    def test_in_what_the_scene_calls_its_textures_and_objects(self):
        stats = self.result["stats"]
        stats["images"][0]["name"] = "Pat_Doe_base.png"
        stats["objects"][0]["name"] = "Crate_Pat_Doe"
        self.result["notes"] = ["external reference blocked: wood.png -> //..\\Pat_Doe\\wood_01.png"]
        self.turn_in({"crate.blend": BLEND})
        self.sync_and_run_blender()
        self.assertUnnamed(self.prompts())
        for work in self.works_with_report():
            self.assertIn("  - S-001 base.png: 1024x1024, power of two", work)
            self.assertIn("  - Crate S-001 [MESH]; 114 faces", work)
            # What isn't a name reads as Blender has it.
            self.assertIn("image crate_normal.png (Non-Color) -> Normal via NORMAL_MAP", work)

    def test_the_page_and_the_disk_keep_the_name(self):
        self.turn_in({"Pat_Doe_crate.blend": BLEND})
        part = self.sync_and_run_blender()["7"]["parts"][0]
        self.prompts()
        self.assertEqual(self.store.extracted(1, 2)["7"]["parts"][0], part)
        self.assertEqual(part["label"], "Pat_Doe_crate.blend")
        self.assertIn("Blender scene report for Pat_Doe_crate.blend", part["text"])

    def test_pseudonymize_off_sends_names_as_they_are(self):
        self.cfg.pseudonymize = False
        self.turn_in({"Pat_Doe_crate.blend": BLEND})
        self.sync_and_run_blender()
        self.works_with_report("Pat_Doe_crate.blend")


if __name__ == "__main__":
    unittest.main()
