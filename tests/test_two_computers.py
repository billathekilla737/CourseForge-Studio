"""Two computers, one Canvas account: what each sees of the other's work."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from courseforge import nicknames, statesync, watchnotes
from courseforge.studentsarea import assemble
from tests.test_statesync import FakeClient, _app


class Pair(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.home, self.office = self.machine("home"), self.machine("office")
        self.canvas = self.home.client
        self.office.client = self.canvas

    def machine(self, name):
        app = _app(self.tmp / name)
        app.store = type("Store", (), {"root": self.tmp / name})()
        return app


class RowsFromBothComputers(Pair):
    def test_nicknames_added_on_each_side_all_survive(self):
        nicknames.save(self.home, "1", "Al")
        nicknames.reconcile(self.office)
        nicknames.save(self.home, "2", "Bo")
        # The office saw Canvas once already; it has to look again.
        nicknames.save(self.office, "3", "Cy")
        want = {"1": "Al", "2": "Bo", "3": "Cy"}
        for app in (self.office, self.home):
            rows = nicknames.reconcile(app)
            self.assertEqual({k: v["nickname"] for k, v in rows.items()}, want)

    def test_watch_notes_added_on_each_side_all_survive(self):
        watchnotes.add(self.home, "1", "first")
        watchnotes.reconcile(self.office)
        watchnotes.add(self.home, "1", "second")
        watchnotes.add(self.office, "1", "third")
        for app in (self.office, self.home):
            texts = {n["text"] for n in watchnotes.reconcile(app).values()}
            self.assertEqual(texts, {"first", "second", "third"})

    def test_a_row_saved_with_canvas_away_is_kept_and_sent_later(self):
        real = self.canvas.read_user_named

        def away(*a, **kw):
            raise OSError("no network")
        self.canvas.read_user_named = away
        out = nicknames.save(self.home, "1", "Al")
        self.assertEqual(out["sync"]["did"], "error")
        self.canvas.read_user_named = real
        nicknames.reconcile(self.home)
        self.assertEqual(nicknames.reconcile(self.office)["1"]["nickname"], "Al")


class WhoMoved(unittest.TestCase):
    ME = {"id": "aa", "name": "home"}

    def env(self, payload, rev):
        return {"rev": rev, "payload": payload, "machine": {"id": "bb"}}

    def test_a_new_timestamp_is_not_an_edit(self):
        old = {"updated": "monday", "students": [{"user_id": "1", "extra": 50}]}
        new = {"updated": "friday", "students": [{"user_id": "1", "extra": 50}]}
        out = statesync.reconcile(new, self.env(old, 4), {}, self.ME)
        self.assertEqual(out["action"], "keep")

    def test_work_never_sent_is_not_replaced(self):
        out = statesync.reconcile({"files": {"a.md": "mine"}},
                                  self.env({"files": {"a.md": "theirs"}}, 3), {}, self.ME)
        self.assertEqual(out["action"], "diverged")

    def test_an_untouched_copy_takes_the_newer_one(self):
        old = {"notes": "one"}
        side = statesync._agreed(3, old, None)
        out = statesync.reconcile(old, self.env({"notes": "two"}, 4), side, self.ME)
        self.assertEqual(out["action"], "pull")


class StudentNotes(Pair):
    KEY = "students/7.json"

    def note(self, app, text, **kw):
        return app.state_sync.put(self.KEY, {"user_id": "7", "notes": text}, **kw)

    def test_a_refused_save_does_not_become_the_saved_copy(self):
        self.note(self.home, "from home")
        with self.assertRaises(statesync.Conflict) as clash:
            self.note(self.office, "from the office")
        self.assertEqual(clash.exception.remote["payload"]["notes"], "from home")
        again = self.office.state_sync.get(self.KEY)["payload"]
        self.assertEqual(again["notes"], "from home")

    def test_writes_off_keeps_the_note_here_and_sends_nothing(self):
        self.home.cfg.allow_canvas_writes = False
        for force in (False, True):
            self.assertEqual(self.note(self.home, "mine", force=force)["did"], "local")
        self.assertEqual(self.canvas.files, {})

    def test_the_history_never_replaces_the_other_computers_notes(self):
        key = assemble._key("7")
        ev = lambda n: {"at": f"2026-09-0{n}", "kind": "record", "summary": str(n)}  # noqa: E731
        self.home.state_sync.put(key, {"user_id": "7", "notes": "from home", "history": [ev(1)]})
        out = assemble.remember(self.office, "7", "", [ev(2)])
        self.assertTrue(out["synced"])
        saved = statesync.pull(self.canvas, key)["payload"]
        self.assertEqual(saved["notes"], "from home")
        self.assertEqual([e["summary"] for e in saved["history"]], ["2", "1"])


if __name__ == "__main__":
    unittest.main()
