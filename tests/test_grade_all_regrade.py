"""Regrade graded in Grade all.

Grade all grades only work still waiting. Ticked, Regrade graded grades
everyone who turned work in, grades already on Canvas and drafts here
included, and the plan offers the assignments that are already graded so
they can be picked too. Missing work is still left alone either way.
"""
from __future__ import annotations

import shutil
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from courseforge import gradeall, grader, gradestatus
from courseforge.gradeall import routes
from tests.test_grade_all import RUBRIC, ROWS, FakeApp, info, scored, utc

POSTED = utc(600)


def graded_on_canvas(uid):
    return info(uid, status="graded", submitted=900, canvas_score=18,
                canvas_posted_at=POSTED, canvas_grade_matches=True, canvas_graded_at=POSTED)


class ThePlanOffersGradedWork(unittest.TestCase):
    rows = [
        {"id": 13, "name": "Lab 3", "due_at": None, "graded": True, "waiting": 0,
         "resubmitted": 0, "turned_in": 4, "submission_types": ["online_upload"]},
        # Nothing turned in: nothing to regrade.
        {"id": 14, "name": "Lab 4", "due_at": None, "graded": False, "waiting": 0,
         "resubmitted": 0, "turned_in": 0, "submission_types": ["online_upload"]},
        # Graded, count unknown, but Canvas says work came in.
        {"id": 15, "name": "Lab 5", "due_at": None, "graded": True, "waiting": 0,
         "resubmitted": 0, "has_submissions": True, "submission_types": ["online_upload"]},
        # A publisher tool's score comes from the tool: never regraded here.
        {"id": 16, "name": "XL3G Grader", "due_at": None, "graded": True, "waiting": 0,
         "resubmitted": 0, "turned_in": 9, "submission_types": ["external_tool"]},
        {"id": 10, "name": "Lab 2", "due_at": "2026-11-20T05:59:00Z", "graded": False,
         "waiting": 3, "resubmitted": 1, "turned_in": 12, "submission_types": ["online_upload"]},
    ]

    def test_graded_assignments_with_work_are_offered_apart(self):
        out = gradeall.plan_rows(self.rows)
        self.assertEqual([a["id"] for a in out["assignments"]], ["10"])
        self.assertEqual(sorted(a["id"] for a in out["done"]), ["13", "15"])

    def test_counts_say_how_many_turned_work_in(self):
        out = gradeall.plan_rows(self.rows)
        done = {a["id"]: a for a in out["done"]}
        self.assertEqual(done["13"]["turned_in"], 4)
        self.assertIsNone(done["15"]["turned_in"])
        self.assertEqual(out["assignments"][0]["turned_in"], 12)

    def test_the_old_rows_still_plan_the_same(self):
        out = gradeall.plan_rows(ROWS)
        self.assertEqual([a["id"] for a in out["assignments"]], ["11", "10"])
        self.assertEqual(out["done"], [])


class TheRunRegrades(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        rows = ROWS + [{"id": 13, "name": "Lab 3", "due_at": None, "graded": True,
                        "waiting": 0, "resubmitted": 0, "turned_in": 2,
                        "submission_types": ["online_upload"]}]
        self.app = FakeApp(self.tmp, rows)
        store = self.app.store
        # Lab 1: new work, a draft here for the work turned in, a grade on
        # Canvas, and nothing turned in.
        store.save_extracted("1", "11", {
            "1": info("1"), "2": info("2"), "4": graded_on_canvas("4"),
            "3": info("3", status="unsubmitted", submitted=None)})
        store.save_draft("1", "11", {"rubric": RUBRIC, "points_possible": 20,
                                     "students": {"2": scored("2", graded=10)}})
        # Lab 3: everyone finished on Canvas.
        store.save_extracted("1", "13", {"7": graded_on_canvas("7"), "8": graded_on_canvas("8")})
        store.save_draft("1", "13", {"rubric": RUBRIC, "points_possible": 20, "students": {}})
        self.graded = []

    def fake_grade(self, cfg, store, course_id, assignment_id, only=None, progress=None,
                   late_policy=None, addressed=None):
        self.graded.append((assignment_id, list(only), addressed))
        for uid in only:
            store.put_student(course_id, assignment_id, uid, scored(uid, graded=0), keep_human=False)
        return store.draft(course_id, assignment_id)

    def run_it(self, ids, **kw):
        with mock.patch.object(grader, "sync_assignment", return_value={}), \
                mock.patch.object(grader, "grade_assignment", side_effect=self.fake_grade):
            return gradeall.run(self.app, "1", ids, **kw)

    def test_left_off_only_the_waiting_are_graded(self):
        self.run_it(["11"])
        self.assertEqual(self.graded, [("11", ["1"], False)])

    def test_ticked_everyone_who_turned_work_in_is_graded(self):
        out = self.run_it(["11"], regrade=True)
        # The draft here (2) and the grade on Canvas (4) are graded again;
        # the student with nothing turned in (3) still gets no zero.
        self.assertEqual(self.graded, [("11", ["1", "2", "4"], False)])
        self.assertEqual(out["graded"], 3)
        self.assertEqual(out["ready"], 0)

    def test_a_finished_assignment_can_be_regraded(self):
        self.run_it(["13"], regrade=True)
        self.assertEqual(self.graded, [("13", ["7", "8"], False)])

    def test_a_finished_assignment_without_the_box_grades_nobody(self):
        self.run_it(["13"])
        self.assertEqual(self.graded, [])

    def test_the_run_remembers_it_was_a_regrade(self):
        self.run_it(["11"], regrade=True)
        self.assertTrue(gradeall.load(self.app.store, "1").get("regrade"))


class TheRouteCarriesIt(unittest.TestCase):
    def call(self, body):
        seen = {}

        def fake_run(app, cid, ids, log=None, instructions=None, regrade=False):
            seen.update(ids=ids, regrade=regrade)
            return {}

        req = SimpleNamespace(app=object(), params={"cid": "1"}, body=body,
                              job=lambda name, fn, cancellable=False: fn(lambda *a, **k: None))
        with mock.patch.object(gradeall, "run", side_effect=fake_run):
            routes.run(req)
        return seen

    def test_ticked(self):
        self.assertEqual(self.call({"assignment_ids": ["11"], "regrade": True}),
                         {"ids": ["11"], "regrade": True})

    def test_left_off(self):
        self.assertEqual(self.call({"assignment_ids": ["11"]})["regrade"], False)


class TheStatusCountsHandIns(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def read(self, path, default=None):
        import json
        try:
            return json.loads(Path(path).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return default

    def test_from_the_last_sync(self):
        cdir = self.tmp / "course"
        adir = cdir / "11"
        adir.mkdir(parents=True)
        import json
        (adir / "extracted.json").write_text(json.dumps({
            "1": info("1"), "2": graded_on_canvas("2"),
            "3": info("3", status="unsubmitted", submitted=None)}), encoding="utf-8")
        state = gradestatus.state_for(cdir, {"id": 11}, {"assignments": {}}, self.read)
        self.assertEqual(state["turned_in"], 2)

    def test_from_the_light_check(self):
        row = {"id": 11, "needs_grading": 0}
        cache = {"assignments": {"11": {"graded": True, "waiting": 0, "turned_in": 5,
                                        "print": gradestatus.fingerprint(row),
                                        "checked_ts": 9e12, "checked_at": "now"}}}
        state = gradestatus.state_for(self.tmp, row, cache, self.read)
        self.assertEqual(state["turned_in"], 5)


if __name__ == "__main__":
    unittest.main()
