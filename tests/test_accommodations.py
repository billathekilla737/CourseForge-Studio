"""Standing accommodations roster: parse, drop-row count, merge by user_id."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest import mock

from courseforge import accommodations
from courseforge.accommodations import (
    MAX_ROSTER, Roster, Student, merge_students, parse_student,
)


class RosterLoadSave(unittest.TestCase):
    def setUp(self):
        self.path = Path(tempfile.mkdtemp()) / "accommodations.json"
        self.roster = Roster(self.path)

    def test_round_trip(self):
        s = parse_student({"user_id": "11", "name": "Ada", "kind": "percent",
                           "percent": 50})
        self.roster.save([s])
        got = self.roster.load()
        self.assertEqual(len(got), 1)
        self.assertEqual(got[0].user_id, "11")
        self.assertEqual(got[0].percent, 50)

    def test_dropped_rows_are_counted(self):
        self.path.write_text(
            '{"students": [{"user_id": "11", "name": "Ada", "kind": "percent", "percent": 50},'
            ' {"user_id": "nope", "name": "Bad"}]}',
            encoding="utf-8")
        students, dropped = self.roster.load_report()
        self.assertEqual(len(students), 1)
        self.assertEqual(dropped, 1)

    def test_past_the_ceiling_is_refused(self):
        crowd = [parse_student({"user_id": str(i), "name": str(i),
                                "kind": "percent", "percent": 50})
                 for i in range(1, MAX_ROSTER + 2)]
        with self.assertRaises(ValueError):
            self.roster.save(crowd)


class RosterMerge(unittest.TestCase):
    def test_union_by_user_id(self):
        a = [parse_student({"user_id": "1", "name": "Ada", "percent": 50,
                            "updated": "2026-01-01T00:00:00"})]
        b = [parse_student({"user_id": "2", "name": "Bea", "percent": 100,
                            "updated": "2026-01-02T00:00:00"})]
        out, conflicts = merge_students(a, b)
        self.assertEqual({s.user_id for s in out}, {"1", "2"})
        self.assertEqual(conflicts, [])

    def test_newer_updated_wins_and_flags_a_disagreement(self):
        a = [parse_student({"user_id": "1", "name": "Ada", "percent": 50,
                            "updated": "2026-01-01T00:00:00"})]
        b = [parse_student({"user_id": "1", "name": "Ada", "percent": 100,
                            "updated": "2026-06-01T00:00:00"})]
        out, conflicts = merge_students(a, b)
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0].percent, 100)
        self.assertEqual(len(conflicts), 1)
        self.assertEqual(conflicts[0]["kept"]["percent"], 100)


class AllClear(unittest.TestCase):
    """"Every accommodation is already set" is said only when it is known."""

    def setUp(self):
        from courseforge.canvas import CanvasError
        from courseforge.server import App
        from courseforge.store import Store

        class Canvas:
            down = {"8"}

            def students(self, cid):
                return [{"id": 1, "name": "Ann Able"}, {"id": 2, "name": "Late Add"}]

            def quizzes(self, cid):
                if str(cid) in self.down:
                    raise CanvasError(500, "/quizzes", "boom")
                return [{"id": 50, "title": "Test 1", "time_limit": 60}]

            def quiz_submissions(self, cid, qid):
                return []

        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.app = App.__new__(App)
        self.app.store = Store(Path(tmp.name))
        self.app._client = self.canvas = Canvas()
        self.app.confirm = mock.Mock()
        self.app.courses = lambda refresh=False: [
            {"id": 7, "term_label": "F"}, {"id": 8, "term_label": "F"}]
        self.app._cached_course_label = lambda cid: {"7": "Games", "8": "Art"}[str(cid)]
        self.app.roster = mock.Mock(load=lambda: [accommodations.parse_student(
            {"user_id": "2", "name": "Late Add", "percent": 50, "kind": "percent"})])
        # The class list saved before Late Add enrolled.
        self.app.store.save_students("7", [{"id": 1, "name": "Ann Able"}])

    def test_a_student_who_enrolled_later_is_planned(self):
        plan = self.app.accommodation_plan("course", course_id="7")
        self.assertEqual([r["user_id"] for r in plan["rows"]], ["2"])
        # Synced work is numbered by the saved list, so that stays.
        self.assertEqual(len(self.app.store.students("7")), 1)

    def test_a_course_canvas_would_not_answer_for_is_named(self):
        plan = self.app.accommodation_plan("all", term="F")
        self.assertEqual([u["course_label"] for u in plan["unread"]], ["Art"])
        self.assertIn("did not answer for Art", plan["summary"])
        self.canvas.students = lambda cid: [{"id": 1, "name": "Ann Able"}]
        plan = self.app.accommodation_plan("all", term="F")
        self.assertEqual(plan["rows"], [])
        self.assertNotIn("every accommodation is already set", plan["summary"])
        self.assertIn("did not answer for Art", plan["summary"])

    def test_one_unreadable_course_is_an_error_not_an_all_clear(self):
        with self.assertRaises(RuntimeError):
            self.app.accommodation_plan("course", course_id="8")

    def test_nobody_enrolled_does_not_say_already_set(self):
        self.canvas.students = lambda cid: [{"id": 1, "name": "Ann Able"}]
        plan = self.app.accommodation_plan("course", course_id="7")
        self.assertNotIn("already set", plan["summary"])


if __name__ == "__main__":
    unittest.main()
