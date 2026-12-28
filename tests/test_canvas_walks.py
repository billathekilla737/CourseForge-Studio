"""Where a Canvas request may go next: pages, redirects and refusals."""
from __future__ import annotations

import io
import tempfile
import unittest
import urllib.error
import urllib.request
from email.message import Message
from pathlib import Path
from unittest import mock

from courseforge import canvas, canvas_policy, htmlclean
from courseforge.canvas import CanvasClient

BASE = "https://school.instructure.com"
S3 = "https://instructure-uploads.s3.amazonaws.com/x"
REGIONAL = "https://instructure-uploads.s3.us-east-1.amazonaws.com/x?sig=1"


def headers(**kw):
    out = Message()
    for key, value in kw.items():
        out[key.replace("_", "-")] = value
    return out


class Body(io.BytesIO):
    def __init__(self, data, **kw):
        super().__init__(data)
        self.headers, self.status = headers(**kw), 200


class Pages(unittest.TestCase):
    def walk(self, pages, payload):
        client = CanvasClient(BASE, "token")
        def request(method, url, **kw):
            n = int(url.rsplit("=", 1)[1]) if "p=" in url else 1
            link = f'<{BASE}/api/v1/x?p={n + 1}>; rel="next"' if n < pages else ""
            return payload(n), {"Link": link}
        client._request = request
        return client

    def test_a_list_of_sixty_pages_is_all_there(self):
        client = self.walk(60, lambda n: [{"id": n}])
        self.assertEqual(len(list(client.paged("/x"))), 60)

    def test_a_list_that_never_ends_is_an_error(self):
        client = self.walk(10 ** 9, lambda n: [{"id": n}])
        with self.assertRaisesRegex(RuntimeError, "not complete"):
            list(client.paged("/x"))

    def test_quiz_submissions_past_the_first_hundred(self):
        client = self.walk(3, lambda n: {"quiz_submissions": [{"id": n}]})
        self.assertEqual([r["id"] for r in client.quiz_submissions(1, 2)], [1, 2, 3])


class Redirects(unittest.TestCase):
    def next_hop(self, client, url):
        req = urllib.request.Request(BASE + "/api/v1/courses/1/pages")
        req.add_header("Authorization", "Bearer token")
        return canvas._ApiRedirect(client).redirect_request(
            req, io.BytesIO(), 302, "Found", headers(), url)

    def test_the_token_stays_on_canvas(self):
        with self.assertRaises(canvas_policy.PolicyDenied):
            self.next_hop(CanvasClient(BASE, "token"), "https://elsewhere.example/x")

    def test_a_redirect_is_held_to_the_same_scope(self):
        client = CanvasClient(BASE, "token", scope="content")
        with self.assertRaises(canvas_policy.PolicyDenied):
            self.next_hop(client, BASE + "/api/v1/courses/1/users")
        self.assertTrue(self.next_hop(client, BASE + "/api/v1/courses/1/modules"))

    def test_too_many_requests_is_tried_again(self):
        client = CanvasClient(BASE, "token")
        script = [urllib.error.HTTPError(BASE, 429, "slow", headers(), io.BytesIO(b"")),
                  Body(b'{"ok": 1}')]
        def answer(_self, _req, _timeout):
            step = script.pop(0)
            if isinstance(step, Exception):
                raise step
            return step
        with mock.patch.object(CanvasClient, "_open_api", answer), \
                mock.patch.object(canvas.time, "sleep"):
            self.assertEqual(client.get("/x"), {"ok": 1})


class Files(unittest.TestCase):
    def fetch(self, last, size=None):
        client = CanvasClient(BASE, "token", scope="content")
        hops = {BASE + "/files/5/download": S3, S3: REGIONAL}
        def open_url(url, use_token, timeout, cookies=None):
            if url in hops:
                raise urllib.error.HTTPError(url, 302, "Found", headers(Location=hops[url]),
                                             io.BytesIO(b""))
            return last()
        client._open_url = open_url
        client.get = lambda *a, **k: {}
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        return client.download_file(BASE + "/files/5/download", self.folder / "a.pdf", size)

    def test_a_course_file_two_redirects_away(self):
        got = self.fetch(lambda: Body(b"%PDF", Content_Type="application/pdf"), 4)
        self.assertEqual(got.read_bytes(), b"%PDF")

    def test_half_a_file_is_not_kept(self):
        for size, kw in ((10, {}), (None, {"Content_Length": "10"})):
            with self.subTest(size=size), self.assertRaisesRegex(RuntimeError, "short download"):
                self.fetch(lambda: Body(b"%PDF", **kw), size)
            self.assertEqual(list(self.folder.iterdir()), [])


class Policy(unittest.TestCase):
    def test_a_suffix_does_not_open_a_roster(self):
        for path in ("/courses/1/users.json", "/courses/1/enrollments.xml",
                     "/courses/1/Students.JSON", "/courses/1/users.json?per_page=1"):
            with self.subTest(path=path), self.assertRaises(canvas_policy.PolicyDenied):
                canvas_policy.check_scope("content", "GET", BASE + "/api/v1" + path)

    def test_an_upload_can_be_confirmed(self):
        canvas_policy.check_scope("content", "GET",
                                  BASE + "/api/v1/files/9/create_success?uuid=a")


class Overlay(unittest.TestCase):
    def test_a_description_stays_in_its_own_place(self):
        html = htmlclean.clean('<div style="position:fixed; INSET:0;z-index:9;color:red;'
                               'pos\\69tion:fixed;/**/position:fixed">x</div>', BASE)
        self.assertIn("color:red", html)
        for gone in ("fixed", "INSET", "z-index"):
            self.assertNotIn(gone, html)


if __name__ == "__main__":
    unittest.main()
