"""Work turned in through the comment box on a submission.

Asked for December 2026: "Some students are submitting their links in the
comment box of Canvas. I am not a fan of this but I didn't say they couldn't
so have the grader look at those. If it sees those use them for grading but
ask them to submit a document or in the submission box next time."

Canvas does not count a comment as a hand-in, so such a student read as
missing. Now a student's own comment with a link or an attached file is a
hand-in: Canvas files in it are downloaded and read, links elsewhere are
listed (never fetched), and the comment to the student asks for the
submission box next time.
"""
import json
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from courseforge import gradeall, grader, gradestatus, gradesync
from courseforge.claude_cli import ClaudeResult
from courseforge.config import Config
from courseforge.store import Store

HOST = "https://canvas.example.edu"
DUE = "2026-12-01T05:59:00Z"


def comment(uid, text, at="2026-11-30T20:00:00Z", files=None):
    return {"author_id": int(uid), "comment": text, "created_at": at,
            "attachments": files or []}


def row(uid, comments, submitted=None, state="unsubmitted", score=None, graded_at=None):
    return {"user_id": int(uid), "workflow_state": state, "submitted_at": submitted,
            "attempt": 1 if submitted else None, "body": "", "attachments": [],
            "submission_comments": comments, "cached_due_date": DUE,
            "score": score, "entered_score": score, "graded_at": graded_at,
            "grade_matches_current_submission": True}


class WhatCountsAsWork(unittest.TestCase):
    def test_a_link_or_a_file_in_the_students_own_comment(self):
        sub = row(7, [comment(7, "here it is https://drive.google.com/file/d/AbC123/view."),
                      comment(7, "sorry it is late"),
                      comment(99, "please resubmit https://example.edu/rules")])
        work = gradesync.comment_work(sub)
        self.assertEqual([w["links"] for w in work], [["https://drive.google.com/file/d/AbC123/view"]])
        self.assertEqual(gradesync.work_status(sub), "submitted")

    def test_words_alone_are_not_a_hand_in(self):
        self.assertEqual(gradesync.work_status(row(7, [comment(7, "I will submit tonight")])),
                         "unsubmitted")

    def test_a_missing_zero_posted_before_the_comment_is_not_its_grade(self):
        sub = row(7, [comment(7, "https://x.example/p", at="2026-12-02T10:00:00Z")],
                  state="graded", score=0, graded_at="2026-12-01T06:00:00Z")
        infos = gradestatus.light_infos([sub], {"submission_types": ["online_upload"]})
        info = infos["7"]
        self.assertEqual(info["status"], "graded")
        self.assertTrue(gradesync.is_resubmission(info))
        self.assertEqual(info["submitted_at"], "2026-12-02T10:00:00Z")

    def test_grade_alls_quick_check_counts_them_waiting(self):
        sub = row(7, [comment(7, "https://x.example/p")])
        infos = gradestatus.light_infos([sub], {"submission_types": ["online_upload"]})
        self.assertEqual(len(gradesync.open_submissions(infos)), 1)


class FakeClient:
    def __init__(self, rows):
        self.rows, self.fetched = rows, []

    def assignment(self, cid, aid):
        return {"id": aid, "name": "Low-Poly Prop", "points_possible": 20, "due_at": DUE,
                "submission_types": ["online_upload"]}

    def submissions(self, cid, aid, history=False):
        return self.rows

    def download(self, url, dest, max_bytes=None):
        self.fetched.append(url)
        Path(dest).parent.mkdir(parents=True, exist_ok=True)
        Path(dest).write_text("My lantern: 412 triangles, 16 colour palette.", encoding="utf-8")
        return dest


class TheSyncReadsIt(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.store = Store(self.tmp)
        self.store.save_students(1, [{"id": 7, "name": "Robin Marlowe"}, {"id": 8, "name": "Ben Carter"}])
        self.cfg = Config()
        self.cfg.base_url = HOST
        self.client = FakeClient([
            row(7, [comment(7, f"my files: {HOST}/courses/1/files/55/download?verifier=v "
                               "and https://drive.google.com/file/d/AbC123/view",
                            at="2026-12-02T05:59:00Z",
                            files=[{"id": 900, "display_name": "notes.txt",
                                    "url": f"{HOST}/files/900/download?verifier=w", "size": 40}])]),
            row(8, [], submitted="2026-11-30T12:00:00Z", state="submitted"),
        ])
        with mock.patch.object(grader.browse, "refresh_quietly"):
            grader.sync_assignment(self.cfg, self.client, self.store, 1, 2)
        self.entry = self.store.extracted(1, 2)["7"]

    def test_the_student_is_turned_in_not_missing(self):
        self.assertEqual(self.entry["status"], "submitted")
        self.assertTrue(self.entry["by_comment"])

    def test_canvas_files_in_the_comment_are_downloaded_and_read(self):
        self.assertEqual(len(self.client.fetched), 2)
        self.assertTrue(all(u.startswith(HOST) for u in self.client.fetched))
        self.assertIn("412 triangles", self.entry["text"])

    def test_an_outside_link_is_listed_never_fetched(self):
        linked = [p for p in self.entry["parts"] if p.get("kind") == "linked"]
        self.assertEqual([p["data"]["url"] for p in linked],
                         ["https://drive.google.com/file/d/AbC123/view"])
        self.assertFalse(any("drive.google" in u for u in self.client.fetched))

    def test_lateness_is_judged_by_when_the_comment_came(self):
        self.assertEqual(self.entry["submitted_at"], "2026-12-02T05:59:00Z")
        self.assertTrue(self.entry["late"])
        self.assertEqual(self.entry["seconds_late"], 24 * 3600)


class TheGraderUsesItAndAsksForTheBox(unittest.TestCase):
    ENTRY = {"user_id": "7", "name": "Robin Marlowe", "status": "submitted",
             "text": "My lantern: 412 triangles.", "comment_work": [
                 {"at": "2026-12-02T05:59:00Z", "text": "Robin here, files: https://drive.google.com/x",
                  "links": ["https://drive.google.com/x"]}],
             "parts": [], "images": []}

    def test_the_prompt_says_to_grade_it_without_deducting_for_where(self):
        from courseforge.pseudonym import Pseudonymizer
        pseud = Pseudonymizer([{"id": 7, "name": "Robin Marlowe"}])
        prompt = grader.build_prompt({"name": "Prop", "points_possible": 20}, [], self.ENTRY, "",
                                     "S-001", pseud=pseud)
        self.assertIn("## Work the student put in a submission comment", prompt)
        self.assertIn("do not take points off for where it was put", prompt)
        self.assertNotIn("Robin", prompt)

    def test_the_comment_asks_for_the_submission_box_and_is_ticked_to_send(self):
        cfg = Config()
        cfg.humanize = False
        data = {"criteria": [{"id": "c1", "points": 18, "rationale": "Clean silhouette."}],
                "comment": "The silhouette reads well. Tighten the UV seams.",
                "flags": [], "confidence": "high", "needs_human": False,
                "needs_human_reason": ""}
        reply = ClaudeResult(text=json.dumps(data), data=data, cost_usd=0.01, duration_ms=1,
                             session_id="", repaired=False, parse_error="")
        rubric = [{"id": "c1", "label": "Form", "points": 20, "ratings": [], "detail": ""}]
        with mock.patch.object(grader.llm, "run", return_value=reply):
            out = grader.grade_one(cfg, {"name": "Prop", "points_possible": 20}, rubric,
                                   dict(self.ENTRY), "")
        self.assertTrue(out["comment"].endswith(grader.COMMENT_SUBMISSION_NOTE))
        self.assertTrue(out["post_comment"])
        self.assertIn(grader.COMMENT_WORK_FLAG, out["flags"])

    def test_full_marks_with_no_comment_still_gets_the_reminder(self):
        # Found with the real model: 40 of 40 came back with an empty comment,
        # and the reminder had nothing to attach to.
        cfg = Config()
        cfg.humanize = False
        data = {"criteria": [{"id": "c1", "points": 20, "rationale": "Top tier."}],
                "comment": "", "flags": [], "confidence": "high", "needs_human": False,
                "needs_human_reason": ""}
        reply = ClaudeResult(text=json.dumps(data), data=data, cost_usd=0.01, duration_ms=1,
                             session_id="", repaired=False, parse_error="")
        rubric = [{"id": "c1", "label": "Form", "points": 20, "ratings": [], "detail": ""}]
        with mock.patch.object(grader.llm, "run", return_value=reply):
            out = grader.grade_one(cfg, {"name": "Prop", "points_possible": 20}, rubric,
                                   dict(self.ENTRY), "")
        self.assertEqual(out["comment"], grader.COMMENT_SUBMISSION_NOTE)
        self.assertTrue(out["post_comment"])

    def test_only_an_outside_link_is_left_to_you_with_the_link_intact(self):
        entry = {**self.ENTRY, "text": "", "parts": [
            {"label": "Link in a submission comment: https://drive.google.com/AbC", "kind": "linked",
             "data": {"video": False, "url": "https://drive.google.com/AbC"}}]}
        out = grader.grade_one(Config(), {"name": "Prop"}, [], entry, "")
        self.assertEqual(out["source"], "auto-skip")
        self.assertIn("https://drive.google.com/AbC", out["unscored_reason"])
        # Ready for a hand grade: the reminder is already the comment.
        self.assertEqual(out["comment"], grader.COMMENT_SUBMISSION_NOTE)
        self.assertTrue(out["post_comment"])


class TheQueueShowsIt(unittest.TestCase):
    def test_a_row_says_so_and_carries_the_links(self):
        draft = {"rubric": [], "points_possible": 20}
        info = {"comment_work": [{"links": ["https://drive.google.com/x"]}]}
        r = gradeall.row_for("7", {"source": "claude", "total": 18, "scores": {}}, info, draft)
        self.assertTrue(r["by_comment"])
        self.assertEqual(r["comment_links"], ["https://drive.google.com/x"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
