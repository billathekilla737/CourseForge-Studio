"""The parts under everything else: saved files, jobs, the local server, updates.

Each of these once lost work or said the wrong thing when a file was locked, an
update stopped halfway, or a request came from somewhere else.
"""
import http.client
import importlib
import json
import shutil
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from courseforge import config, handoff, inbox, ledger, server, store, update
from courseforge.canvas import CanvasError


class Tmp(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)


class SavedFiles(Tmp):
    def setUp(self):
        super().setUp()
        self.store = store.Store(self.tmp)
        self.store.save_draft("1", "2", {"rubric": [1], "students": {
            str(n): {"total": n} for n in range(30)}})
        self.path = self.store.assignment_dir("1", "2") / "draft.json"

    def locked(self, times):
        real, left = Path.read_text, [times]

        def read(path, *a, **k):
            if path == self.path and left[0]:
                left[0] -= 1
                raise PermissionError("in use")
            return real(path, *a, **k)
        return mock.patch.object(Path, "read_text", read)

    def test_a_brief_lock_costs_nothing(self):
        with self.locked(2):
            self.store.update_student("1", "2", "3", human_ok=True)
        self.assertEqual(len(self.store.draft("1", "2")["students"]), 30)

    def test_a_lasting_lock_changes_nothing(self):
        with self.locked(-1), mock.patch.object(store, "_WAITS", (0,)):
            with self.assertRaises(store.Unreadable):
                self.store.update_student("1", "2", "3", human_ok=True)
        self.assertEqual(len(self.store.draft("1", "2")["students"]), 30)

    def test_a_damaged_file_falls_back_to_the_copy_beside_it(self):
        self.store.update_student("1", "2", "3", human_ok=True)
        self.path.write_text('{"students": {', encoding="utf-8")
        self.assertEqual(len(self.store.draft("1", "2")["students"]), 30)
        self.path.with_suffix(".json.bak").unlink()
        with self.assertRaises(store.Unreadable):
            self.store.draft("1", "2")

    def test_no_file_is_still_empty(self):
        self.assertEqual(self.store.draft("1", "77"), {})


class RunningJobs(Tmp):
    def finish(self, jobs, fn, **kw):
        jid = jobs.start("x", fn, **kw)
        for _ in range(200):
            if jobs.get(jid)["state"] != "running":
                return jobs.get(jid)
            time.sleep(0.01)
        self.fail("the job never ended")

    def test_a_refusal_written_here_is_shown_and_a_failure_is_logged(self):
        jobs = server.Jobs(self.tmp)

        def refuse(_log):
            server._within(5, canvas)

        def canvas():
            raise CanvasError(401, "The token has expired.", "")
        self.assertIn("The token has expired.", self.finish(jobs, refuse)["error"])

        def library(_log):
            json.loads("{")
        self.assertEqual(self.finish(jobs, library)["error"], "JSONDecodeError")
        self.assertIn("JSONDecodeError", (self.tmp / "server-error.log").read_text())

    def test_two_starts_with_one_key_make_one_job(self):
        jobs, go = server.Jobs(), threading.Event()
        ids = []
        threads = [threading.Thread(target=lambda: ids.append(
            jobs.start("sync", lambda _l: go.wait(5), key="k"))) for _ in range(20)]
        [t.start() for t in threads]
        [t.join() for t in threads]
        go.set()
        self.assertEqual(len(set(ids)), 1)

    def test_closing_asks_about_writes_and_not_about_reads(self):
        jobs, go = server.Jobs(), threading.Event()
        for kind in ("push", "a11y.push", "sync", "inbox.list"):
            jobs.start(kind, lambda _l: go.wait(5))
        self.assertEqual(jobs.active(), ["a11y push", "push"])
        go.set()

    def test_an_exception_with_no_words(self):
        self.assertEqual(server._public_error(ValueError()), "ValueError")


class LocalServer(Tmp):
    def setUp(self):
        super().setUp()
        app = SimpleNamespace(cfg=SimpleNamespace(port=0, data_dir=str(self.tmp)),
                              health=lambda: {"ok": True})
        self.server = server.ThreadedServer(("127.0.0.1", 0), server.make_handler(app))
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def ask(self, method, path, host=None, body=None, headers=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        self.addCleanup(conn.close)
        conn.request(method, path, body, {"Host": host or f"127.0.0.1:{self.port}", **(headers or {})})
        resp = conn.getresponse()
        return resp, resp.read()

    def test_another_name_for_this_machine_gets_no_key(self):
        for path in ("/", "/index.html", "/js/core.js", "/api/health"):
            resp, body = self.ask("GET", path, host=f"evil.test:{self.port}")
            self.assertEqual(resp.status, 403, path)
            self.assertNotIn(b"cf-secret", body)
        self.assertEqual(self.ask("GET", "/")[0].status, 200)
        self.assertEqual(self.ask("GET", "/api/health")[0].status, 200)

    def test_an_oversized_post_is_not_read_as_a_second_request(self):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        self.addCleanup(conn.close)
        conn.putrequest("POST", "/api/settings")
        conn.putheader("Content-Length", str(server.MAX_BODY_BYTES + 1))
        conn.endheaders(b"GET /api/health HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n")
        resp = conn.getresponse()
        self.assertEqual(resp.status, 413)
        self.assertTrue(resp.will_close or resp.getheader("Connection") == "close" or not resp.read(0))


class InboxFiles(Tmp):
    def test_the_senders_type_is_never_used(self):
        for name, declared, want, download in (
                ("essay.pdf", "application/xml", "application/pdf", False),
                ("run.js", "text/javascript", "application/octet-stream", True),
                ("page.xml", "application/xml", "application/octet-stream", True),
                ("photo", "image/png", "application/octet-stream", True),
                ("photo.png", "text/html", "image/png", False)):
            app = SimpleNamespace(
                store=SimpleNamespace(root=self.tmp),
                client=SimpleNamespace(conversation=lambda *a, **k: {"messages": []},
                                       download=lambda *a: None))
            asset = {"name": name, "mime": declared, "url": "u", "kind": "pdf"}
            with mock.patch.object(inbox, "find_asset", return_value=asset), \
                    mock.patch.object(inbox, "canvas_base", return_value=""):
                _p, mime, _n, down = inbox.fetch_file(app, "5", "u-" + "a" * 16)
            self.assertEqual((mime, down), (want, download), name)


class Updating(Tmp):
    def tree(self, root, files):
        for name, text in files.items():
            (root / name).parent.mkdir(parents=True, exist_ok=True)
            (root / name).write_text(text, encoding="utf-8")

    def test_a_file_that_cannot_be_written_puts_everything_back(self):
        src, dst = self.tmp / "new", self.tmp / "app"
        self.tree(src, {"a.py": "new", "b.py": "new", "c/d.py": "new"})
        self.tree(dst, {"a.py": "old", "b.py": "old"})
        real = update._place

        def place(s, t):
            if t.name == "d.py":
                raise PermissionError("locked")
            real(s, t)
        with mock.patch.object(update, "_place", place), self.assertRaises(update.Rolledback) as got:
            update._copy_over(src, dst, lambda *_: None, self.tmp / "before")
        self.assertIn("nothing changed", str(got.exception))
        self.assertEqual([(dst / n).read_text() for n in ("a.py", "b.py")], ["old", "old"])
        self.assertEqual(list(dst.rglob("*.new")), [])

    def test_a_version_that_does_not_start_is_not_installed(self):
        self.tree(self.tmp, {"courseforge/__init__.py": "",
                             "courseforge/server.py": "import a_package_nobody_has\n"})
        self.assertIn("a_package_nobody_has", update._will_not_start(self.tmp))

    def test_a_checkout_git_cannot_answer_for_is_left_alone(self):
        (self.tmp / ".git").mkdir()
        status = update.Status()
        with mock.patch.object(update, "_run_git", return_value=(-1, "", "no git")):
            self.assertFalse(update._guard_local_edits(status, self.tmp))
        self.assertIn("git could not be asked", status.why_not)


class Closing(unittest.TestCase):
    """The window itself needs tkinter; what Quit decides does not."""

    def close(self, busy=(), updating=False, yes=True):
        fakes = {n: mock.MagicMock() for n in ("tkinter", "tkinter.font", "tkinter.messagebox")}
        fakes["tkinter"].messagebox = fakes["tkinter.messagebox"]
        fakes["tkinter.messagebox"].askokcancel.return_value = yes
        with mock.patch.dict(sys.modules, fakes):
            sys.modules.pop("courseforge.launcher", None)
            launcher = importlib.import_module("courseforge.launcher")
            sys.modules.pop("courseforge.launcher", None)
        win = launcher.Launcher.__new__(launcher.Launcher)
        order = []
        win.quitting, win.updating, win.thread = False, updating, None
        win.app = SimpleNamespace(jobs=SimpleNamespace(active=lambda: list(busy)))
        win.root, win.status = mock.MagicMock(), mock.MagicMock()
        win.root.after = lambda _ms, fn: fn()
        win.root.destroy = lambda: order.append("closed")
        win._set_state = lambda *_a: None
        win.server = SimpleNamespace(shutdown=lambda: order.append("server stopped"),
                                     server_close=lambda: None)
        with mock.patch.object(launcher.llm, "shutdown_all", lambda: order.append("claude stopped")), \
                mock.patch.object(launcher.blender, "shutdown_all", lambda: None), \
                mock.patch.object(launcher.threading, "Thread",
                                  lambda target, daemon: SimpleNamespace(start=target)):
            win.on_close(then=lambda: order.append("new copy"))
        return order

    def test_cancel_stops_nothing(self):
        self.assertEqual(self.close(busy=["push"], yes=False), [])

    def test_an_update_is_never_cut_short(self):
        self.assertEqual(self.close(updating=True), [])

    def test_the_new_copy_starts_after_the_port_is_free(self):
        self.assertEqual(self.close(), ["server stopped", "claude stopped", "new copy", "closed"])


class Settings(Tmp):
    def test_a_config_with_a_mistake_is_never_replaced(self):
        path = self.tmp / "config.json"
        text = '{"allow_canvas_writes": false, "data_dir": "%s" "oops"}' % self.tmp.as_posix()
        path.write_text(text, encoding="utf-8")
        cfg = config.Config(data_dir=str(self.tmp))
        cfg._path = path
        with self.assertRaises(ValueError):
            cfg.persist(model="sonnet")
        self.assertEqual(path.read_text(encoding="utf-8"), text)

    def test_a_byte_order_mark_is_fine(self):
        path = self.tmp / "config.json"
        path.write_text(json.dumps({"port": 9123, "data_dir": str(self.tmp)}), encoding="utf-8-sig")
        self.assertEqual(config.Config.load(path).port, 9123)

    def test_todays_count_is_the_local_day(self):
        with mock.patch.object(ledger, "read", return_value=[{"at": "x"}, {"at": "y"}]), \
                mock.patch.object(ledger, "_local_day", side_effect=lambda at: (
                    __import__("datetime").datetime.now().date().isoformat() if at == "x" else "2020-01-01")):
            self.assertEqual(ledger.today_counts(self.tmp), {"writes": 1})

    def test_a_waived_late_penalty_is_work_the_other_computer_needs(self):
        draft = {"students": {"1": {"total": 5}}}
        before = handoff.grading_fingerprint(draft)
        draft["students"]["1"]["late_share"] = None
        self.assertEqual(handoff.grading_fingerprint(draft), before)
        draft["students"]["1"]["late_share"] = 0
        self.assertNotEqual(handoff.grading_fingerprint(draft), before)


class HiddenGrades(unittest.TestCase):
    """A push shows only what its confirmation listed."""

    def push(self, client, students, extracted):
        from courseforge import confirm
        from tests.test_grade_review import bare_app
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, True)
        app = bare_app(tmp, client)
        app.cfg.base_url = "https://canvas.example"
        app._late_cache = {"1": {"kind": "none"}}
        app.store.save_draft("1", "2", {"rubric": [], "points_possible": 100, "students": students})
        app.store.save_extracted("1", "2", extracted)
        with self.assertRaises(confirm.ConfirmRequired) as asked:
            app.push("1", "2", dry_run=False)
        app.push("1", "2", dry_run=False, confirm_token=asked.exception.token)
        return asked.exception.summary

    def test_a_held_back_student_stays_hidden(self):
        from tests.test_canvas_late import RecordingCanvas
        shown = []

        class Canvas(RecordingCanvas):
            def release_grades(self, _aid, ids, hide=False):
                shown.extend(ids)
                return {"_id": "1"}

            def wait_progress(self, _id):
                return {"workflow_state": "completed"}

        row = {"source": "human", "scores": {}, "total": 80}
        hidden = {"status": "submitted", "canvas_score": 80, "canvas_posted_at": None}
        summary = self.push(Canvas(), {
            "7": {**row, "user_id": "7"},
            "8": {**row, "user_id": "8"},
            "9": {**row, "user_id": "9", "error": "could not be read", "needs_human": True}}, {
            "7": {"user_id": "7", "name": "New Example", "status": "submitted"},
            "8": {"user_id": "8", "name": "Hidden Example", **hidden},
            "9": {"user_id": "9", "name": "Held Example", **hidden}})
        self.assertIn("Write 2 grade(s)", summary)
        self.assertEqual(sorted(shown), ["7", "8"])


class StartingUp(Tmp):
    def test_a_missing_package_says_so(self):
        """Run as pythonw runs it, with a tkinter that cannot be imported."""
        import os
        import subprocess
        (self.tmp / "tkinter").mkdir()
        (self.tmp / "tkinter" / "__init__.py").write_text("import a_package_nobody_has\n")
        root = Path(__file__).resolve().parent.parent
        env = {**os.environ, "APPDATA": str(self.tmp),
               "PYTHONPATH": os.pathsep.join([str(self.tmp), str(root)])}
        done = subprocess.run([sys.executable, "-m", "courseforge.launcher"], env=env,
                              capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, 1)
        log = self.tmp / "CourseForge-Studio" / "startup-error.log"
        self.assertIn("a_package_nobody_has", log.read_text(encoding="utf-8"))
        self.assertIn("pip install", done.stderr)


if __name__ == "__main__":
    unittest.main()
