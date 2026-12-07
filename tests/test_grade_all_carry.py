"""Grade all on one computer, carried on another.

Asked: run Grade all on one machine, open it on another, and keep my place.
The queue travels through Canvas user files (statesync) and each assignment's
drafts through the grading handoff. The two queues merge; neither is thrown
over the other.
"""
from __future__ import annotations

import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from courseforge import gradeall, grader, handoff
from tests.test_grade_all import FakeApp, ROWS, RUBRIC, info, local, scored
from tests.test_grade_review import bare_app


def slot(aid, students, run_minutes_ago, name=None):
    return {"id": aid, "name": name or f"Lab {aid}", "students": list(students),
            "graded": list(students), "ready": [], "not_reached": [], "run_at": local(run_minutes_ago)}


class MergingTwoQueues(unittest.TestCase):
    def test_students_join_and_the_later_run_counts(self):
        here = {"started_at": local(30), "order": ["10"],
                "assignments": {"10": {**slot("10", ["1", "2"], 30), "not_reached": ["9"]}}}
        there = {"started_at": local(5), "instructions": "Ignore late grades.", "order": ["10", "11"],
                 "assignments": {"10": slot("10", ["2", "3"], 5), "11": slot("11", ["4"], 5)}}
        out = gradeall.merge_queues(here, there)
        self.assertEqual(out["order"], ["10", "11"])
        self.assertEqual(out["assignments"]["10"]["students"], ["1", "2", "3"])
        self.assertEqual(out["assignments"]["10"]["not_reached"], [])     # the later run's
        self.assertEqual(out["instructions"], "Ignore late grades.")

    def test_a_clear_on_either_side_drops_what_came_before_it(self):
        cleared = {"order": [], "assignments": {}, "cleared_at": local(10)}
        there = {"started_at": local(40), "order": ["10", "11"],
                 "assignments": {"10": slot("10", ["1"], 40), "11": slot("11", ["2"], 1)}}
        out = gradeall.merge_queues(cleared, there)
        self.assertEqual(out["order"], ["11"])          # run after the clear survives


class FakeSync:
    folder = "courseforge-studio/state"
    enabled = True
    writes_ok = True

    def __init__(self):
        self.remote = None
        self.sent = []

    def put(self, key, payload, force=False):
        self.sent.append((key, payload))
        self.remote = {"payload": payload, "machine": {"name": "Office PC"}}


class SendingTheQueue(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.app = FakeApp(self.tmp, ROWS)
        self.app.state_sync = FakeSync()
        self.pull = mock.patch.object(gradeall.statesync, "pull",
                                      side_effect=lambda *_a, **_k: self.app.state_sync.remote)
        self.pull.start()
        self.addCleanup(self.pull.stop)

    def test_the_other_computers_queue_comes_in_and_both_go_back(self):
        gradeall.save(self.app.store, "1", {"started_at": local(30), "order": ["10"],
                                            "assignments": {"10": slot("10", ["1"], 30)}})
        self.app.state_sync.remote = {"payload": {"started_at": local(5), "order": ["11"],
                                                  "assignments": {"11": slot("11", ["4"], 5)}}}
        out = gradeall.push_queue(self.app, "1")
        self.assertEqual(out["did"], "sent")
        here = gradeall.load(self.app.store, "1")
        self.assertEqual(here["order"], ["10", "11"])
        self.assertEqual(self.app.state_sync.sent[-1][1]["order"], ["10", "11"])

    def test_nothing_is_sent_when_canvas_already_has_it_all(self):
        mine = {"started_at": local(5), "order": ["11"], "assignments": {"11": slot("11", ["4"], 5)}}
        gradeall.save(self.app.store, "1", mine)
        self.app.state_sync.remote = {"payload": dict(mine)}
        self.assertEqual(gradeall.push_queue(self.app, "1")["did"], "in_step")
        self.assertEqual(self.app.state_sync.sent, [])

    def test_locked_writes_send_nothing(self):
        self.app.state_sync.writes_ok = False
        gradeall.save(self.app.store, "1", {"started_at": local(5), "order": ["11"],
                                            "assignments": {"11": slot("11", ["4"], 5)}})
        self.assertEqual(gradeall.push_queue(self.app, "1")["did"], "error")
        self.assertEqual(self.app.state_sync.sent, [])

    def test_clearing_reaches_the_other_computer(self):
        gradeall.save(self.app.store, "1", {"started_at": local(30), "order": ["10"],
                                            "assignments": {"10": slot("10", ["1"], 30)}})
        self.app.state_sync.remote = {"payload": {"started_at": local(20), "order": ["10"],
                                                  "assignments": {"10": slot("10", ["2"], 20)}}}
        gradeall.clear(self.app, "1")
        self.assertEqual(gradeall.load(self.app.store, "1")["order"], [])
        self.assertEqual(self.app.state_sync.sent[-1][1]["order"], [])
        self.assertTrue(self.app.state_sync.sent[-1][1]["cleared_at"])


class ARunLinesUpFirstAndSendsAfter(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.app = FakeApp(self.tmp, ROWS)
        store = self.app.store
        store.save_extracted("1", "10", {"5": info("5")})
        store.save_draft("1", "10", {"rubric": RUBRIC, "points_possible": 20, "students": {}})
        self.calls = []

    def run_it(self, line_up="handed_off", remote_rev=0):
        self.app.handoff_reconcile = lambda cid, aid, log=None: (
            self.calls.append(("line_up", aid)) or {"did": line_up})
        self.app.handoff_status = lambda cid, aid: {
            "local": {"rev": 1}, "remote": {"rev": remote_rev} if remote_rev else None,
            "diverged": False}
        self.app.handoff_send = lambda cid, aid, log=None: self.calls.append(("send", aid))

        def grade(cfg, store, course_id, aid, only=None, **_k):
            self.calls.append(("grade", aid))
            for uid in only:
                store.put_student(course_id, aid, uid, scored(uid, graded=0), keep_human=False)
        with mock.patch.object(grader, "sync_assignment", return_value={}), \
                mock.patch.object(grader, "grade_assignment", side_effect=grade):
            gradeall.run(self.app, "1", ["10"])

    def test_the_other_computers_work_comes_in_before_grading(self):
        self.run_it()
        self.assertEqual(self.calls, [("line_up", "10"), ("grade", "10"), ("send", "10")])

    def test_both_sides_moved_means_nothing_is_sent(self):
        self.run_it(line_up="diverged")
        self.assertNotIn(("send", "10"), self.calls)
        lab = gradeall.queue(self.app, "1")["assignments"][0]
        self.assertEqual(lab["carry"], "diverged")

    def test_the_other_computer_moving_during_the_run_is_not_overwritten(self):
        self.run_it(remote_rev=5)
        self.assertNotIn(("send", "10"), self.calls)


class OpeningTheQueueOnTheOtherComputer(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.app = FakeApp(self.tmp, ROWS)
        gradeall.save(self.app.store, "1", {"started_at": local(5), "order": ["10"],
                                            "assignments": {"10": slot("10", ["5"], 5)}})
        gradeall._LAST_CARRY.clear()

    def test_an_assignment_never_synced_here_is_synced_then_picked_up(self):
        def sync(cfg, client, store, cid, aid, progress, me_id=None, large=None):
            store.save_extracted(cid, aid, {"5": info("5")})
            return {}
        self.app.handoff_reconcile = lambda cid, aid, log=None: {"did": "picked_up"}
        with mock.patch.object(grader, "sync_assignment", side_effect=sync) as synced:
            out = gradeall.carry(self.app, "1")
        synced.assert_called_once()
        self.assertEqual(out["picked_up"], ["Lab 10"])
        self.assertEqual(out["synced"], ["Lab 10"])

    def test_it_is_not_asked_again_within_a_couple_of_minutes(self):
        self.app.store.save_extracted("1", "10", {"5": info("5")})
        seen = []
        self.app.handoff_reconcile = lambda cid, aid, log=None: seen.append(aid) or {"did": "in_step"}
        gradeall.carry(self.app, "1")
        gradeall.carry(self.app, "1")
        self.assertEqual(seen, ["10"])
        gradeall.carry(self.app, "1", force=True)
        self.assertEqual(seen, ["10", "10"])


class GradesMadeHereAreNeverTakenOverUnasked(unittest.TestCase):
    """Found while building this: a computer with grades of its own that had
    never sent anything counted as having nothing to lose, so opening the
    assignment took the other computer's copy over them."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)

        class Client:
            def user_folder_files(self, folder):
                return [{"display_name": handoff.draft_name("1", "10"), "url": "u", "size": 9}]

            def read_file_bytes(self, url):
                return b"{}"        # read_envelope is stubbed per test

        self.app = bare_app(self.tmp, Client())
        self.app.machine = {"id": "this", "name": "Home PC"}
        self.app._handoff_note = {}

    def status(self, students):
        self.app.store.save_draft("1", "10", {"students": students})
        with mock.patch.object(handoff, "read_envelope",
                               return_value={"rev": 3, "machine": {"id": "other"}}):
            return self.app.handoff_status("1", "10")

    def test_claude_drafts_never_sent_are_unsent_and_diverge(self):
        out = self.status({"5": scored("5")})
        self.assertTrue(out["local"]["unsent"])
        self.assertTrue(out["diverged"])

    def test_scores_copied_from_canvas_are_not_work_of_its_own(self):
        out = self.status({"5": scored("5", source="canvas")})
        self.assertFalse(out["local"]["unsent"])
        self.assertFalse(out["diverged"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
