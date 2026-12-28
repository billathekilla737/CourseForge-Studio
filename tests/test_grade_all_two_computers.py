"""Two computers, one Canvas account, Grade all on both.

The bug test asked for after Grade all learned to keep its place on a second
computer. Two Apps with their own data folders share one Canvas. Everything
between them is the real code: the grading handoff (send, fetch, reconcile,
the background tick), the state sync of the queue, Grade all's run and carry,
the review marks. Only Canvas's storage, the course sync and the model calls
are stand-ins.
"""
from __future__ import annotations

import itertools
import shutil
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from courseforge import confirm, gradeall, grader, handoff, statesync
from courseforge.server import App
from courseforge.store import Store
from tests.test_grade_all import RUBRIC, info, scored

ROWS = [{"id": 10, "name": "Lab 1", "due_at": "2026-11-20T05:59:00Z", "graded": False,
         "waiting": 3, "resubmitted": 0, "submission_types": ["online_upload"],
         "has_rubric": True}]


class FakeCanvas:
    """Canvas user files, and the class's submissions, held in memory."""

    def __init__(self):
        self.files: dict[tuple[str, str], dict] = {}
        self.ids = itertools.count(1)
        self.handed_in = {"10": ["5", "6", "7"]}

    def user_folder_files(self, folder):
        return [dict(f) for (fold, _name), f in self.files.items() if fold == folder]

    def read_file_bytes(self, url):
        for f in self.files.values():
            if f["url"] == url:
                return f["bytes"]
        raise FileNotFoundError(url)

    def upload_user_file(self, name, blob, folder, content_type="application/octet-stream"):
        fid = next(self.ids)
        self.files[(folder, name)] = {"id": fid, "display_name": name, "url": f"mem://{fid}",
                                      "size": len(blob), "bytes": bytes(blob)}
        return {"id": fid}

    def delete_file(self, fid):
        for key, f in list(self.files.items()):
            if f["id"] == fid:
                del self.files[key]

    def user_quota(self):
        return {"quota": 10 ** 9, "quota_used": 0}

    def students(self, course_id):
        return [{"id": int(u), "name": f"Student {u}", "sortable_name": f"{u}, Student"}
                for u in ("5", "6", "7", "8")]

    def __getattr__(self, name):
        # AttributeError, so getattr(client, "...", None) probes fall back the
        # way they do against a real client without that method.
        raise AttributeError(f"{name} is not part of this test")


def computer(root: Path, canvas: FakeCanvas, name: str) -> App:
    app = App.__new__(App)
    app.store = Store(root)
    app.cfg = SimpleNamespace(allow_canvas_writes=True, handoff_folder=handoff.FOLDER,
                              state_to_canvas=True, pseudonymize=True, base_url="https://c",
                              humanize_model="sonnet", blender_path="")
    app.confirm = confirm.ConfirmGate()
    app._client = canvas
    app._me_id = "99"
    app.machine = {"id": name.lower().replace(" ", "-"), "name": name}
    app._handoff_note = {}
    app._handoff_lock = threading.Lock()
    app.state_sync = statesync.StateSyncer(app)
    app.store.save_assignments("1", ROWS)
    app.store.save_students("1", canvas.students("1"))
    return app


class TwoComputers(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.canvas = FakeCanvas()
        self.home = computer(self.tmp / "home", self.canvas, "Home PC")
        self.office = computer(self.tmp / "office", self.canvas, "Office PC")
        gradeall._LAST_CARRY.clear()
        self.graded_by: list[tuple[str, list]] = []
        patches = [
            mock.patch.object(grader, "sync_assignment", side_effect=self.sync),
            mock.patch.object(grader, "grade_assignment", side_effect=self.grade),
            mock.patch.object(gradeall.llm, "run", return_value=SimpleNamespace(
                data={"late": "all", "students": [], "why": "ignore late grades"}, text="")),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    # ------------------------------------------------------------ stand-ins
    def sync(self, cfg, client, store, course_id, aid, progress=None, me_id=None, large=None):
        """What a sync leaves: every hand-in extracted, the draft's frame."""
        store.save_extracted(course_id, aid, {u: info(u) for u in self.canvas.handed_in[aid]})
        draft = store.draft(course_id, aid)
        draft.update({"rubric": RUBRIC, "points_possible": 20, "assignment_name": "Lab 1",
                      "synced_at": "2026-12-07T09:00:00"})
        draft.setdefault("students", {})
        store.save_draft(course_id, aid, draft)
        return draft

    def grade(self, cfg, store, course_id, aid, only=None, **_k):
        self.graded_by.append((str(store.root.name), list(only)))
        for uid in only:
            store.put_student(course_id, aid, uid, scored(uid, total=15, graded=0), keep_human=False)
        return store.draft(course_id, aid)

    # ------------------------------------------------------------- helpers
    def run_on(self, app, text="Ignore late grades."):
        gradeall.run(app, "1", ["10"], None, text)

    def rows(self, app):
        q = gradeall.queue(app, "1")
        return {r["user_id"]: r for a in q["assignments"] for r in a["students"]}

    def carry(self, app, **kw):
        return gradeall.carry(app, "1", force=True, **kw)

    def tick(self, app):
        """The background sender, once."""
        app._handoff_tick()

    # --------------------------------------------------------------- the day
    def test_a_day_on_two_computers(self):
        home, office = self.home, self.office

        # 1. Home grades Lab 1 and approves one student.
        self.run_on(home)
        self.assertEqual(self.graded_by, [("home", ["5", "6", "7"])])
        gradeall.approve(home, "1", [{"assignment_id": "10", "user_ids": ["5"]}])
        self.tick(home)
        self.assertIn(("courseforge-studio/state", "gradeall-1.json"), self.canvas.files)

        # 2. Office: the Grade page sees the queue; opening it brings the work.
        quick = self.carry(office, queue_only=True)
        self.assertEqual(len(quick["queue"]["assignments"]), 1)
        out = self.carry(office)
        self.assertEqual(out["synced"], ["Lab 1"])
        self.assertEqual(out["picked_up"], ["Lab 1"])
        rows = self.rows(office)
        self.assertEqual(sorted(rows), ["5", "6", "7"])
        self.assertEqual(rows["5"]["state"], "approved")
        self.assertEqual(rows["6"]["state"], "review")
        self.assertIn("read by Claude: waived for everyone",
                      office.store.instructions("1", "10"))

        # 3. Office approves another; Home picks it up.
        gradeall.approve(office, "1", [{"assignment_id": "10", "user_ids": ["6"]}])
        self.tick(office)
        back = self.carry(home)
        self.assertEqual(back["picked_up"], ["Lab 1"])
        self.assertEqual(self.rows(home)["6"]["state"], "approved")

        # 4. Both edit student 7 before either has carried: nothing is lost.
        home.edit_student("1", "10", "7", {"comment": "Home's words."})
        office.edit_student("1", "10", "7", {"comment": "Office's words."})
        self.tick(office)
        split = self.carry(home)
        self.assertEqual([d["name"] for d in split["diverged"]], ["Lab 1"])
        self.assertEqual(self.rows(home)["7"]["comment"], "Home's words.")
        env = handoff.read_envelope(self.canvas.files[(handoff.FOLDER, handoff.draft_name("1", "10"))]["bytes"])
        self.assertEqual(env["draft"]["students"]["7"]["comment"], "Office's words.")
        # Home settles it the way the banner does: keep this machine's.
        with self.assertRaises(handoff.NewerElsewhere):
            home.handoff_send("1", "10")
        home.handoff_send("1", "10", keep_mine=True)
        self.assertEqual(self.carry(office)["picked_up"], ["Lab 1"])
        self.assertEqual(self.rows(office)["7"]["comment"], "Home's words.")

        # 5. A new hand-in; Office runs Grade all; only the new one is graded.
        self.canvas.handed_in["10"].append("8")
        self.graded_by.clear()
        self.run_on(office)
        self.assertEqual(self.graded_by, [("office", ["8"])])
        self.carry(home)
        self.assertEqual(sorted(self.rows(home)), ["5", "6", "7", "8"])
        self.assertEqual(self.rows(home)["5"]["state"], "approved")

        # 6. Home clears the queue; Office's empties too; grades stay.
        gradeall.clear(home, "1")
        self.carry(office)
        self.assertEqual(gradeall.queue(office, "1")["assignments"], [])
        self.assertEqual(office.store.draft("1", "10")["students"]["8"]["total"], 15)

    def test_a_run_on_the_second_computer_reviews_what_the_first_graded(self):
        self.run_on(self.home)
        self.graded_by.clear()
        self.run_on(self.office)          # never opened Lab 1 here
        self.assertEqual(self.graded_by, [])
        self.assertEqual(sorted(self.rows(self.office)), ["5", "6", "7"])

    def test_opening_an_assignment_on_a_fresh_computer_picks_it_up(self):
        """Found by this test: a fresh sync leaves an empty draft, and the
        handoff read that as "not synced yet", so the other computer's
        unpushed grading never came in, by Grade all or by opening it."""
        self.run_on(self.home)
        self.sync(None, None, self.office.store, "1", "10")
        out = self.office.handoff_reconcile("1", "10")
        self.assertEqual(out["did"], "picked_up")
        self.assertEqual(len(self.office.store.draft("1", "10")["students"]), 3)

    def test_an_empty_draft_with_nothing_newer_sends_nothing(self):
        self.sync(None, None, self.office.store, "1", "10")
        self.assertEqual(self.office.handoff_reconcile("1", "10")["did"], "nothing")
        self.assertEqual(self.canvas.files, {})

    def test_a_computer_left_open_does_not_send_its_old_draft(self):
        """Office is idle on revision 1 while Home grades on. A pull there
        adopts one of Home's pushed grades; that used to be enough for the
        background sender to put Office's old draft over Home's new one."""
        self.run_on(self.home)
        self.sync(None, None, self.office.store, "1", "10")
        self.office.handoff_reconcile("1", "10")
        self.home.edit_student("1", "10", "7", {"comment": "Home's newer words."})
        self.tick(self.home)
        before = self.canvas.files[(handoff.FOLDER, handoff.draft_name("1", "10"))]["bytes"]
        self.office.store.update_student("1", "10", "6", source="canvas", total=18)
        self.tick(self.office)
        after = self.canvas.files[(handoff.FOLDER, handoff.draft_name("1", "10"))]["bytes"]
        self.assertEqual(before, after)
        self.assertTrue(self.office._handoff_note["1/10"]["newer"])
        # Nothing was graded here, so opening it takes Home's without asking.
        self.assertEqual(self.office.handoff_reconcile("1", "10")["did"], "picked_up")
        self.assertEqual(self.office.store.draft("1", "10")["students"]["7"]["comment"],
                         "Home's newer words.")
        self.assertEqual(self.home.handoff_reconcile("1", "10")["did"], "in_step")

    def test_work_on_both_waits_for_an_answer(self):
        self.run_on(self.home)
        self.sync(None, None, self.office.store, "1", "10")
        self.office.handoff_reconcile("1", "10")
        self.home.edit_student("1", "10", "7", {"comment": "Home."})
        self.tick(self.home)
        self.office.edit_student("1", "10", "7", {"comment": "Office."})
        self.tick(self.office)
        self.assertEqual(self.office.handoff_reconcile("1", "10")["did"], "diverged")
        self.tick(self.office)
        self.assertEqual(self.home.handoff_reconcile("1", "10")["did"], "in_step")
        self.assertEqual(self.home.store.draft("1", "10")["students"]["7"]["comment"], "Home.")

    def test_an_unreadable_canvas_copy_stops_the_send(self):
        self.run_on(self.home)
        self.home.edit_student("1", "10", "7", {"comment": "More."})
        with mock.patch.object(self.canvas, "read_file_bytes", side_effect=OSError("timed out")):
            with self.assertRaises(OSError):
                self.home.handoff_send("1", "10")

    def test_writes_locked_keeps_everything_here(self):
        self.home.cfg.allow_canvas_writes = False
        self.run_on(self.home)
        self.assertEqual(self.canvas.files, {})
        self.assertEqual(sorted(self.rows(self.home)), ["5", "6", "7"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
