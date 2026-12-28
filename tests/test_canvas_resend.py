"""A write Canvas was slow to answer is not sent again.

Every call used to be tried four times on a timeout or a 502. For a class
message that is four messages, when Canvas did the first one and only its
answer was lost. The opener is replaced here; nothing leaves this computer.
"""
import io
import json
import unittest
import urllib.error
from unittest import mock

from courseforge import canvas
from courseforge.canvas import CanvasClient, CanvasUnsure

BASE = "https://canvas.example.edu"


class Answer(io.BytesIO):
    headers: dict = {}


def answer(payload):
    return Answer(json.dumps(payload).encode())


def http(code, body=""):
    return urllib.error.HTTPError(BASE, code, "no", {}, io.BytesIO(body.encode()))


class Resend(unittest.TestCase):
    def setUp(self):
        self.client = CanvasClient(BASE, "x" * 40)
        self.script, self.sent = [], []

        def open_api(_client, req, timeout=None):
            self.sent.append(req.get_method())
            step = self.script.pop(0)
            if isinstance(step, Exception):
                raise step
            return step

        for p in (mock.patch.object(CanvasClient, "_open_api", open_api),
                  mock.patch.object(canvas.time, "sleep", lambda s: None)):
            p.start()
            self.addCleanup(p.stop)

    def message(self):
        return self.client.create_conversation([1, 2], "Hi", "Words")

    def test_a_message_goes_out_once(self):
        for trouble in (TimeoutError("timed out"), http(502), http(504),
                        ConnectionResetError("reset"), urllib.error.URLError(TimeoutError())):
            with self.subTest(trouble=repr(trouble)):
                self.sent.clear()
                self.script[:] = [trouble, answer([{}])]
                with self.assertRaises(CanvasUnsure) as caught:
                    self.message()
                self.assertEqual(self.sent, ["POST"])
                self.assertIn("Check Canvas before", str(caught.exception))

    def test_a_message_canvas_never_got_is_tried_again(self):
        self.script[:] = [http(403, "403 Forbidden (Rate Limit Exceeded)"),
                          urllib.error.URLError(ConnectionRefusedError()), answer([{"id": 1}])]
        self.assertEqual(self.message(), [{"id": 1}])

    def test_reads_and_grades_are_still_tried_again(self):
        self.script[:] = [http(502), TimeoutError(), answer({"id": 1})]
        self.assertEqual(self.client.get("/courses/1"), {"id": 1})
        self.script[:] = [http(502), answer({"score": 9})]
        self.assertEqual(self.client.post_grade(1, 2, 3, score=9), {"score": 9})

    def test_a_comment_that_landed_is_not_sent_again(self):
        sub = {"entered_score": 9, "submission_comments": [{"comment": "Good  work."}]}
        self.script[:] = [TimeoutError(), answer(sub)]
        self.assertEqual(self.client.post_grade(1, 2, 3, score=9, comment="Good work."), sub)
        self.assertEqual(self.sent, ["PUT", "GET"])

    def test_a_comment_that_may_not_have_landed_is_reported(self):
        self.script[:] = [TimeoutError(), answer({"entered_score": 9, "submission_comments": []})]
        with self.assertRaises(CanvasUnsure):
            self.client.post_grade(1, 2, 3, score=9, comment="Good work.")
        self.assertEqual(self.sent, ["PUT", "GET"])


if __name__ == "__main__":
    unittest.main()
