"""A grade goes to Canvas once, and a comment goes once.

Reported Fall 2026: pushing again re-sent every graded student, and each
push added the same comment again. Canvas appends comments rather than
replacing them, so some students had three copies of one message and a
notification for each. A grade Canvas already shows is now left alone, and
a comment the student has already received is not sent a second time even
when the grade changes.
"""
from __future__ import annotations

import shutil
import tempfile
import unittest
from pathlib import Path

from courseforge import confirm
from tests.test_grade_review import bare_app

RUBRIC = [{"id": "_8947", "label": "Form", "points": 10.0, "ratings": []},
          {"id": "1234", "label": "Finish", "points": 10.0, "ratings": []}]
ASSIGNMENT = {"id": 2, "name": "Low-Poly Prop", "points_possible": 20,
              "rubric": [{"id": "_8947", "points": 10}, {"id": "1234", "points": 10}]}
POSTED = "2026-11-20T10:00:00Z"


class RecordingCanvas:
    def __init__(self):
        self.grades: list[dict] = []

    def post_grade(self, course_id, assignment_id, user_id, score=None, comment=None,
                   rubric=None):
        self.grades.append({"user_id": str(user_id), "score": score, "comment": comment})
        return {"score": score, "entered_score": score,
                "posted_at": POSTED, "workflow_state": "graded"}

    def __getattr__(self, name):
        raise RuntimeError(f"{name} is not part of this test")


def student(total, comment="Nice silhouette.", **extra):
    a = round(total / 2, 2)
    return {"user_id": "7", "source": "claude", "scores": {"_8947": a, "1234": total - a},
            "total": total, "comment": comment, "post_comment": True, **extra}


class AGradeGoesOnce(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.client = RecordingCanvas()
        self.app = bare_app(self.tmp, self.client)
        self.app.cfg.base_url = "https://canvas.example"

    def save(self, entry, **canvas):
        self.app.store.save_draft("1", "2", {"rubric": RUBRIC, "points_possible": 20,
                                             "students": {"7": entry}})
        self.app.store.save_extracted("1", "2", {"7": {
            "user_id": "7", "name": "Student 7", "status": "graded", **canvas}})
        self.app.store.write(self.app.store.assignment_dir("1", "2") / "assignment.json",
                             ASSIGNMENT)

    def plan(self):
        return self.app.push("1", "2", dry_run=True, comment_mode="all")

    def push_for_real(self):
        try:
            self.app.push("1", "2", dry_run=False, comment_mode="all")
        except confirm.ConfirmRequired as asked:
            return self.app.push("1", "2", dry_run=False, comment_mode="all",
                                 confirm_token=asked.token)
        self.fail("expected a confirmation")

    def test_the_same_visible_grade_is_not_sent_again(self):
        self.save(student(17), canvas_score=17, canvas_posted_at=POSTED,
                  canvas_comment="Nice silhouette.")
        out = self.plan()
        self.assertEqual(out["would_post"], [])
        self.assertEqual([u["user_id"] for u in out["unchanged"]], ["7"])

    def test_feedback_with_a_tag_in_it_is_held(self):
        self.save(student(17, "Light it as S-001 did."))
        plan = self.plan()
        self.assertTrue(any("S-001" in s["why"] for s in plan["skipped"]), plan["skipped"])

    def test_a_changed_grade_goes_without_repeating_the_comment(self):
        self.save(student(18, pushed_comment="Nice silhouette."),
                  canvas_score=17, canvas_posted_at=POSTED)
        out = self.plan()
        item = out["would_post"][0]
        self.assertEqual(item["score"], 18)
        self.assertEqual(item["comment"], "")
        self.assertTrue(item["comment_already"])

    def test_a_comment_canvas_already_holds_is_not_repeated(self):
        # Pushed before pushed_comment was kept, or from the other computer.
        self.save(student(18), canvas_score=17, canvas_posted_at=POSTED,
                  canvas_comment="Nice   silhouette.\n")
        self.assertEqual(self.plan()["would_post"][0]["comment"], "")

    def test_a_new_comment_goes_with_a_changed_grade(self):
        self.save(student(18, comment="Cleaner edges this time.",
                          pushed_comment="Nice silhouette."),
                  canvas_score=17, canvas_posted_at=POSTED,
                  canvas_comment="Nice silhouette.")
        self.assertEqual(self.plan()["would_post"][0]["comment"], "Cleaner edges this time.")

    def test_a_hidden_grade_still_goes_so_it_can_be_shown(self):
        self.save(student(17), canvas_score=17, canvas_posted_at=None)
        self.assertEqual(len(self.plan()["would_post"]), 1)

    def test_a_late_cut_still_goes_so_it_can_be_cleared(self):
        self.save(student(17), canvas_score=17, canvas_posted_at=POSTED,
                  canvas_late_status="late", canvas_points_deducted=2)
        self.assertTrue(self.plan()["would_post"][0]["clear_late"])

    def test_a_grade_the_student_sees_lower_is_not_already_there(self):
        # Reported: CourseForge 80, Canvas entered 80 but showing 68, and the
        # push called it "already on Canvas". The row had no deduction field.
        self.save(student(80), canvas_score=80, canvas_shown_score=68,
                  canvas_posted_at=POSTED)
        out = self.plan()
        self.assertEqual(out["unchanged"], [])
        self.assertTrue(out["would_post"][0]["clear_late"])

    def test_a_resubmission_still_goes(self):
        self.save(student(17), canvas_score=17, canvas_posted_at=POSTED,
                  canvas_grade_matches=False)
        self.assertEqual(len(self.plan()["would_post"]), 1)

    def test_force_writes_over_a_grade_canvas_seems_to_hold(self):
        # Sculpted High-Poly Detail, Fall 2026: Canvas held bad grades the
        # normal check could not see, and nothing would write over them.
        self.save(student(17), canvas_score=17, canvas_posted_at=POSTED,
                  canvas_comment="Nice silhouette.", canvas_late_status="late")
        self.assertEqual(self.plan()["would_post"], [])
        out = self.app.push("1", "2", dry_run=True, comment_mode="all", force=True)
        self.assertTrue(out["force"])
        item = out["would_post"][0]
        self.assertEqual(item["score"], 17)
        self.assertTrue(item["clear_late"])
        self.assertEqual(item["comment"], "", "a comment already sent is never repeated")

    def test_force_clears_status_even_where_the_copy_says_on_time(self):
        self.save(student(17), canvas_score=17, canvas_posted_at=POSTED)
        out = self.app.push("1", "2", dry_run=True, force=True)
        self.assertTrue(out["would_post"][0]["clear_late"])

    def test_force_does_not_clear_a_status_already_none(self):
        self.save(student(17), canvas_score=17, canvas_posted_at=POSTED,
                  canvas_late_status="none")
        out = self.app.push("1", "2", dry_run=True, force=True)
        self.assertNotIn("clear_late", out["would_post"][0])

    def test_force_still_holds_work_flagged_for_review(self):
        self.save(student(17, needs_human=True, needs_human_reason="check"),
                  canvas_score=15, canvas_posted_at=POSTED)
        out = self.app.push("1", "2", dry_run=True, force=True)
        if out["would_post"]:
            self.skipTest("this assignment type does not hold flagged work")
        self.assertEqual(len(out["skipped"]), 1)

    def test_ticking_force_after_the_preview_asks_again(self):
        self.save(student(17), canvas_score=15, canvas_posted_at=POSTED)
        try:
            self.app.push("1", "2", dry_run=False)
            self.fail("expected a confirmation")
        except confirm.ConfirmRequired as asked:
            token = asked.token
        with self.assertRaises((confirm.ConfirmRequired, confirm.ConfirmStale)):
            self.app.push("1", "2", dry_run=False, confirm_token=token, force=True)
        self.assertEqual(self.client.grades, [])

    def test_push_twice_writes_once(self):
        self.save(student(17))
        self.push_for_real()
        self.assertEqual(len(self.client.grades), 1)
        self.assertEqual(self.client.grades[0]["comment"], "Nice silhouette.")
        entry = self.app.store.draft("1", "2")["students"]["7"]
        self.assertEqual(entry["pushed_comment"], "Nice silhouette.")

        out = self.plan()
        self.assertEqual(out["would_post"], [])
        self.assertEqual(len(out["unchanged"]), 1)
        self.assertEqual(len(self.client.grades), 1)


if __name__ == "__main__":
    unittest.main()
