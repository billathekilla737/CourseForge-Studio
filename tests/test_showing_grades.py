"""Exactly which students' grades are made visible, and nobody else's."""
import shutil
import tempfile
import unittest
from pathlib import Path

from courseforge import confirm
from courseforge.canvas import CanvasClient
from tests.test_grade_review import bare_app


class Canvas:
    """Keeps every call that shows a grade, with the ids it was given."""

    def __init__(self, manual):
        self.manual, self.calls = manual, []

    def post_policy(self, course_id, assignment_id=None):
        return {"effective_manual": self.manual}

    def set_assignment_post_policy(self, assignment_id, manual):
        self.calls.append(("hold", str(assignment_id), manual))
        return {}

    def post_grade(self, course_id, assignment_id, user_id, score=None, comment=None,
                   rubric=None):
        if str(user_id) == "8":
            raise RuntimeError("Canvas said no")
        self.calls.append(("grade", str(assignment_id), str(user_id), score))
        return {"score": score, "entered_score": score, "posted_at": None}

    def release_grades(self, assignment_id, only_user_ids=None, hide=False):
        self.calls.append(("show", str(assignment_id), only_user_ids, hide))
        return {"_id": "55"}

    def wait_progress(self, progress_id):
        self.calls.append(("wait", progress_id))
        return {"workflow_state": "completed"}

    def __getattr__(self, name):
        raise RuntimeError(f"{name} is not part of this test")


class ShowingGrades(unittest.TestCase):
    def app(self, manual):
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, True)
        self.canvas = Canvas(manual)
        app = bare_app(tmp, self.canvas)
        app.cfg.base_url = "https://canvas.example"
        app._late_cache = {"1": {"kind": "none"}}
        app.pull = lambda *a: {}
        rows = {uid: {"user_id": uid, "source": "human", "scores": {}, "total": 80}
                for uid in ("7", "8", "9")}
        rows["9"]["needs_human"] = True
        rows["9"]["error"] = "could not be read"
        app.store.save_draft("1", "2", {"rubric": [], "points_possible": 100, "students": rows})
        app.store.save_extracted("1", "2", {
            uid: {"user_id": uid, "name": f"Student {uid}", "status": "submitted"}
            for uid in ("7", "8", "9", "10")})
        return app

    def confirmed(self, call):
        with self.assertRaises(confirm.ConfirmRequired) as asked:
            call(None)
        self.assertEqual([c for c in self.canvas.calls if c[0] != "wait"], [])
        return call(asked.exception.token)

    def test_a_push_shows_only_the_grades_that_landed(self):
        """8's grade was refused by Canvas, 9 is held for review, 10 has none."""
        app = self.app(manual=True)
        self.confirmed(lambda token: app.push("1", "2", dry_run=False, confirm_token=token))
        self.assertEqual(self.canvas.calls, [
            ("hold", "2", False), ("grade", "2", "7", 80), ("show", "2", ["7"], False),
            ("wait", "55")])

    def test_an_assignment_that_was_not_holding_grades_is_left_alone(self):
        app = self.app(manual=False)
        self.confirmed(lambda token: app.push("1", "2", dry_run=False, confirm_token=token))
        self.assertNotIn("hold", [c[0] for c in self.canvas.calls])

    def test_the_show_button_passes_the_ticked_students(self):
        app = self.app(manual=False)
        self.confirmed(lambda token: app.release("1", "2", ["7", "9"], False,
                                                 confirm_token=token))
        self.assertEqual(self.canvas.calls, [("show", "2", ["7", "9"], False), ("wait", "55")])

    def test_grades_are_never_hidden(self):
        app = self.app(manual=False)
        with self.assertRaises(ValueError):
            app.release("1", "2", ["7"], True)
        self.assertEqual(self.canvas.calls, [])


class WhatCanvasIsAsked(unittest.TestCase):
    def setUp(self):
        self.client = CanvasClient("https://canvas.example.edu", "t")
        self.sent = []

    def answer(self, name, **payload):
        def graphql(query, variables):
            self.sent.append((query, variables))
            return {name: payload}
        self.client.graphql = graphql

    def test_the_ids_go_to_canvas_as_given(self):
        self.answer("postAssignmentGrades", progress={"_id": "5"})
        self.assertEqual(self.client.release_grades(2, [7, "8"]), {"_id": "5"})
        query, variables = self.sent[0]
        self.assertIn("postAssignmentGrades(", query)
        self.assertIn("gradedOnly: true", query)
        self.assertEqual(variables, {"aid": "2", "ids": ["7", "8"]})

    def test_the_hold_is_set_on_the_one_assignment(self):
        self.answer("setAssignmentPostPolicy", postPolicy={"postManually": False})
        self.client.set_assignment_post_policy(2, False)
        self.assertEqual(self.sent[0][1], {"aid": "2", "m": False})

    def test_a_refusal_from_canvas_is_an_error(self):
        self.answer("postAssignmentGrades", errors=[{"message": "not allowed"}])
        with self.assertRaises(RuntimeError) as caught:
            self.client.release_grades(2, ["7"])
        self.assertIn("not allowed", str(caught.exception))


if __name__ == "__main__":
    unittest.main()
