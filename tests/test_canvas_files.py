"""Uploading a course file, and the export and import calls, end to end.

The upload goes to a small server on this computer standing in for Canvas's
storage, so what is checked is what was really sent.
"""
import re
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest import mock

from courseforge.canvas import CanvasClient, CanvasError
from courseforge.canvas_files import file_ext

PDF = b"%PDF-1.7\n" + bytes(range(256)) * 900


class Storage(BaseHTTPRequestHandler):
    seen: list = []
    answer = 303

    def do_POST(self):
        body = self.rfile.read(int(self.headers["Content-Length"]))
        self.seen.append((dict(self.headers), body))
        self.send_response(self.answer)
        if self.answer == 303:
            self.send_header("Location", "https://canvas.example.edu/api/v1/files/9/create_success")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def log_message(self, *a):
        pass


class Uploading(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "week1.pdf"
        self.path.write_bytes(PDF)
        self.handler = type("H", (Storage,), {"seen": []})
        self.server = HTTPServer(("127.0.0.1", 0), self.handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        patch = mock.patch.dict("os.environ", no_proxy="127.0.0.1", NO_PROXY="127.0.0.1")
        patch.start()
        self.addCleanup(patch.stop)
        self.client = CanvasClient("https://canvas.example.edu", "secret-token")
        self.asked, self.confirmed = [], []

        def post(method, path, fields):
            self.asked.append((method, path, dict(fields)))
            return {"id": 77, "upload_url": self.url, "upload_params": {"key": "abc", "policy": "p"},
                    "pre_attachment": {"upload_url": self.url, "upload_params": {"key": "abc"}}}

        def request(method, url, *a, **k):
            self.confirmed.append((method, url))
            return {"id": 9, "display_name": "week1.pdf"}, {}

        self.url = "http://127.0.0.1:%d/up" % self.server.server_port
        self.client._post_form, self.client._request = post, request

    def file_part(self):
        headers, body = self.handler.seen[0]
        boundary = re.search("boundary=(.+)", headers["Content-Type"]).group(1).encode()
        parts = body.split(b"--" + boundary)
        self.assertEqual(parts[-1], b"--\r\n")
        return headers, parts[1:-1]

    def test_the_file_arrives_whole_after_canvas_fields_and_without_the_token(self):
        out = self.client.upload_course_file(1, "week1.pdf", self.path, folder_id=5,
                                             content_type="application/pdf")
        self.assertEqual(out["id"], 9)
        method, path, fields = self.asked[0]
        self.assertEqual((method, path), ("POST", "/courses/1/files"))
        self.assertEqual(fields, {"name": "week1.pdf", "size": str(len(PDF)),
                                  "content_type": "application/pdf",
                                  "on_duplicate": "overwrite", "parent_folder_id": "5"})
        headers, parts = self.file_part()
        self.assertNotIn("secret-token", str(headers))
        self.assertEqual([re.search(rb'name="(\w+)"', p).group(1) for p in parts],
                         [b"key", b"policy", b"file"])
        self.assertEqual(parts[-1].split(b"\r\n\r\n", 1)[1], PDF + b"\r\n")
        self.assertEqual(self.confirmed, [
            ("GET", "https://canvas.example.edu/api/v1/files/9/create_success")])

    def test_a_file_name_cannot_write_its_own_header(self):
        self.client.upload_course_file(1, 'a"\r\nX-Evil: 1.pdf', self.path)
        _, parts = self.file_part()
        head = parts[-1].split(b"\r\n\r\n", 1)[0]
        self.assertNotIn(b"\r\nX-Evil", head)
        self.assertIn(b'filename="a%22', head)

    def test_a_refused_upload_is_an_error(self):
        self.handler.answer = 403
        with self.assertRaises(CanvasError) as caught:
            self.client.upload_course_file(1, "week1.pdf", self.path)
        self.assertEqual(caught.exception.status, 403)
        self.assertEqual(self.confirmed, [])

    def test_no_slot_is_an_error_not_a_silence(self):
        self.client._post_form = lambda *a: {"errors": "quota"}
        with self.assertRaises(RuntimeError):
            self.client.upload_course_file(1, "week1.pdf", self.path)

    def test_a_cartridge_import_sends_the_cartridge(self):
        self.client.get = lambda path, *a: {"path": path, "workflow_state": "running"}
        out = self.client.start_cartridge_import(4, self.path)
        self.assertEqual(self.asked[0][2]["migration_type"], "common_cartridge_importer")
        self.assertEqual(self.file_part()[1][-1].split(b"\r\n\r\n", 1)[1], PDF + b"\r\n")
        self.assertEqual(out["path"], "/courses/4/content_migrations/77")


class Finding(unittest.TestCase):
    FILES = [{"id": 1, "display_name": "a.pdf", "folder_id": 5},
             {"id": 2, "display_name": "a.pdf", "folder_id": 6},
             {"id": 3, "display_name": "notes", "folder_id": 6, "content-type": "application/pdf"},
             {"id": 4, "display_name": "pic.png", "folder_id": 6, "content-type": "image/png"}]

    def setUp(self):
        self.client = CanvasClient("https://canvas.example.edu", "t")
        self.client.paged = lambda path, *a, **k: iter([dict(f) for f in self.FILES])

    def test_the_folder_tells_two_files_of_one_name_apart(self):
        self.assertEqual(self.client.find_course_file(1, "a.pdf", 6)["id"], 2)
        self.assertIsNone(self.client.find_course_file(1, "a.pdf", 7))

    def test_a_file_with_no_extension_is_known_by_its_type(self):
        self.assertEqual([f["id"] for f in self.client.course_documents(1)], [1, 2, 3])
        self.assertEqual(file_ext({"filename": "X.DOCX", "content-type": ""}), ".docx")


class Waiting(unittest.TestCase):
    def setUp(self):
        self.client = CanvasClient("https://canvas.example.edu", "t")
        patch = mock.patch("courseforge.canvas_course.time.sleep")
        patch.start()
        self.addCleanup(patch.stop)

    def test_an_export_is_watched_until_it_settles(self):
        states = iter(["created", "exporting", "waiting_for_external_tool", "exported"])
        self.client.get = lambda path, *a: {"workflow_state": next(states)}
        self.assertEqual(self.client.wait_export(1, 2)["workflow_state"], "exported")

    def test_a_failed_import_comes_back_as_failed(self):
        self.client.get = lambda path, *a: {"workflow_state": "failed"}
        self.assertEqual(self.client.wait_migration(1, 2)["workflow_state"], "failed")

    def test_a_wait_that_runs_out_says_so(self):
        self.client.get = lambda path, *a: {"workflow_state": "running"}
        with self.assertRaises(TimeoutError):
            self.client.wait_export(1, 2, timeout_s=0)

    def test_an_empty_export_is_not_a_backup(self):
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "c.imscc"
            self.client.download_file = lambda url, d: (d.write_bytes(b"x" * 10), d)[1]
            with self.assertRaises(RuntimeError):
                self.client.download_export({"attachment": {"url": "https://x"}}, dest)
            self.assertFalse(dest.exists())


if __name__ == "__main__":
    unittest.main()
