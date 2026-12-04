"""One "reviewed" mark, whatever held the student.

Marking a student reviewed clears an overlap flag too, un-marking puts it
back, and the roster's selection and right-click menu offer that one action.
"""
import shutil
import tempfile
import unittest
from pathlib import Path

from courseforge import grader
from tests.test_watch_notes import ESSAY, OTHER, THIRD, bare_app

GRADE_JS = (Path(__file__).resolve().parents[1] / "courseforge" / "web" / "js"
            / "grade.js").read_text(encoding="utf-8")


class MarkingReviewedClearsOverlap(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.app = bare_app(self.tmp)
        store = self.store = self.app.store
        store.write(store.assignment_dir("1", "2") / "assignment.json",
                    {"name": "9-1", "description": "Write about history."})
        rest = {str(uid): {"user_id": str(uid), "name": f"Student {uid}",
                           "text": " ".join(f"w{uid}x{j}" for j in range(40))}
                for uid in range(20, 24)}
        store.save_extracted("1", "2", {
            "7": {"user_id": "7", "name": "John Johnson", "text": ESSAY},
            "8": {"user_id": "8", "name": "Jane Doe", "text": ESSAY},
            "9": {"user_id": "9", "name": "Sam Lee", "text": OTHER},
            "10": {"user_id": "10", "name": "Ada Ray", "text": THIRD},
            **rest,
        })
        grader.overlap_flags(store, "1", "2")
        draft = store.draft("1", "2")
        draft.update({"rubric": [], "points_possible": 10, "students": {
            uid: {"user_id": uid, "source": "claude", "scores": {}, "total": 8}
            for uid in ("7", "8", "9")}})
        store.save_draft("1", "2", draft)

    def held(self):
        return {r["user_id"] for r in self.app.push("1", "2", dry_run=True)["skipped"]}

    def test_reviewed_lets_an_overlap_student_push(self):
        self.assertEqual(self.held(), {"7", "8"})
        out = self.app.mark_reviewed("1", "2", ["7", "8", "9"])
        self.assertEqual(sorted(out["overlap_cleared"]), ["7", "8"])
        self.assertEqual(self.held(), set())

    def test_unmarking_puts_the_overlap_flag_back(self):
        self.app.mark_reviewed("1", "2", ["7", "8"])
        self.app.mark_reviewed("1", "2", ["7"], reviewed=False)
        draft = self.store.draft("1", "2")
        self.assertTrue(grader.overlap_held(draft, "7"))
        self.assertFalse(grader.overlap_held(draft, "8"))

    def test_no_flag_means_nothing_written(self):
        draft = self.store.draft("1", "2")
        draft.pop("overlap_flags")
        self.store.save_draft("1", "2", draft)
        out = self.app.mark_reviewed("1", "2", ["9"])
        self.assertEqual(out["overlap_cleared"], [])
        self.assertNotIn("overlap_flags", self.store.draft("1", "2"))


class ThePageHasOneMark(unittest.TestCase):
    def test_no_separate_overlap_checked_action(self):
        self.assertNotIn("overlapOk", GRADE_JS)
        self.assertNotIn("Mark overlap checked", GRADE_JS)
        self.assertNotIn("doOverlapChecked", GRADE_JS)

    def test_overlap_box_buttons_mark_reviewed(self):
        self.assertIn("ovOk.onclick = () => doMarkReviewed(true,", GRADE_JS)
        self.assertIn("ovUndo.onclick = () => doMarkReviewed(false,", GRADE_JS)

    def test_reviewed_means_no_overlap_hold_left(self):
        self.assertIn("&& ids.every(uid => !overlapHeld(uid).length);", GRADE_JS)

    def test_ctrl_click_keeps_the_open_student(self):
        self.assertIn("if (!S.picked.size && list[S.sel]) S.picked.add(", GRADE_JS)


if __name__ == "__main__":
    unittest.main(verbosity=2)
