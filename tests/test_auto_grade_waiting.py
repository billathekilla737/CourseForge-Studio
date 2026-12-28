"""Auto-grade on an assignment grades the students still waiting, not the class.

It used to send no list, so every student with a submission was graded again,
including everyone whose grade was already pushed to Canvas. That cost a model
call each and replaced grades the instructor had signed off while they were
only going back for resubmissions. Now the button grades the students Grade all
would (no finished grade on Canvas, a new attempt since the grade, no draft
here for the attempt Canvas holds), and Regrade graded brings back the rest.
"""
from __future__ import annotations

import http.client
import json
import shutil
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from courseforge import server
from courseforge.store import Store

KEY = "k" * 32
POSTED = "2026-12-01T15:00:00Z"


def turned_in(uid, **canvas):
    row = {"user_id": uid, "name": f"Student {uid}", "status": "submitted",
           "submitted_at": "2026-11-20T15:00:00Z", "canvas_score": None,
           "canvas_posted_at": None}
    row.update(canvas)
    return row


class _App:
    grade_waiting = server.App.grade_waiting

    def __init__(self, root: Path):
        self.cfg = SimpleNamespace(port=0, data_dir=str(root), data=Path(root),
                                   base_url="https://x.instructure.com")
        self.studio_key = KEY
        self.store = Store(root)
        self.jobs = server.Jobs()
        self.area_status = {}

    def health(self):
        return {"app": "CourseForge Studio"}

    def course_late_policy(self, course_id):
        return None

    sync_newer = server.App.sync_newer


class AutoGradeTakesTheWaiting(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.app = _App(self.tmp)
        self.httpd = server.ThreadedServer(("127.0.0.1", 0), server.make_handler(self.app))
        self.port = self.httpd.server_address[1]
        self.app.cfg.port = self.port
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.addCleanup(self.httpd.server_close)
        self.addCleanup(self.httpd.shutdown)
        self.calls = []

        def fake_grade(cfg, store, cid, aid, only=None, progress=None,
                       late_policy=None, addressed=None):
            self.calls.append({"only": only, "addressed": addressed})
            return {}

        patch = mock.patch.object(server.grader, "grade_assignment", fake_grade)
        patch.start()
        self.addCleanup(patch.stop)

    def seed(self, extracted, students=None):
        self.app.store.save_extracted("1", "2", extracted)
        self.app.store.save_draft("1", "2", {"rubric": [], "points_possible": 20,
                                             "students": students or {}})

    def class_of_four(self):
        self.seed({
            # Graded, pushed and visible on Canvas: done.
            "11": turned_in("11", canvas_score=18, canvas_posted_at=POSTED,
                            canvas_grade_matches=True, canvas_graded_at=POSTED),
            # Turned in, never graded.
            "12": turned_in("12"),
            # Graded, then handed in again.
            "13": turned_in("13", submitted_at="2026-12-03T15:00:00Z", canvas_score=10,
                            canvas_posted_at=POSTED, canvas_grade_matches=False,
                            canvas_graded_at=POSTED),
            # Nothing turned in: no zero is drafted for missing work.
            "14": {"user_id": "14", "name": "Student 14", "status": "unsubmitted",
                   "canvas_score": None},
        })

    def post(self, body):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        conn.request("POST", "/api/a/1/2/grade", body=json.dumps(body).encode(),
                     headers={"Content-Type": "application/json", "X-Studio-Key": KEY,
                              "Origin": f"http://127.0.0.1:{self.port}"})
        resp = conn.getresponse()
        status, raw = resp.status, resp.read()
        conn.close()
        return status, json.loads(raw or b"{}")

    def graded(self, body):
        status, out = self.post(body)
        self.assertEqual(status, 200, out)
        deadline = time.time() + 5
        while not self.calls and time.time() < deadline:
            time.sleep(0.02)
        self.assertEqual(len(self.calls), 1, "the grading job never ran")
        return self.calls[0]

    def test_auto_grade_leaves_a_grade_on_canvas_alone(self):
        self.class_of_four()
        call = self.graded({"only": None})
        self.assertEqual(call["only"], ["12", "13"])
        # Nobody picked these by hand: a "this student" note is not about them.
        self.assertIs(call["addressed"], False)

    def test_regrade_graded_grades_the_whole_class(self):
        self.class_of_four()
        call = self.graded({"only": None, "regrade": True})
        self.assertIsNone(call["only"])
        self.assertIsNone(call["addressed"])

    def test_students_picked_by_hand_are_graded_whatever_canvas_holds(self):
        self.class_of_four()
        call = self.graded({"only": ["11"]})
        self.assertEqual(call["only"], ["11"])
        self.assertIsNone(call["addressed"])

    def test_a_draft_for_the_work_turned_in_is_not_graded_again(self):
        self.seed({"12": turned_in("12")},
                  {"12": {"user_id": "12", "source": "claude", "total": 15,
                          "scores": {}, "graded_at": "2026-11-21T09:00:00"}})
        status, out = self.post({"only": None})
        self.assertEqual(status, 400)
        self.assertIn("Nobody is waiting", out.get("error", ""))
        self.assertEqual(self.calls, [])

    def test_nothing_waiting_starts_nothing(self):
        self.seed({"11": turned_in("11", canvas_score=18, canvas_posted_at=POSTED,
                                   canvas_grade_matches=True, canvas_graded_at=POSTED)})
        status, out = self.post({})
        self.assertEqual(status, 400)
        self.assertIn("Regrade graded", out.get("error", ""))
        self.assertEqual(self.calls, [])

    def test_the_page_is_told_who_is_waiting(self):
        self.class_of_four()
        self.assertEqual(self.app.grade_waiting("1", "2"), ["12", "13"])


if __name__ == "__main__":
    unittest.main()
