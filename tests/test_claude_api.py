"""The hosted backend answers and fails the way the local one does."""
import os
import sys
import unittest
from types import SimpleNamespace
from unittest import mock

from courseforge import claude_api
from courseforge.claude_cli import ClaudeError, NotLoggedIn
from tests.test_picture_payload import anthropic_module


class TheApiBackend(unittest.TestCase):
    def run_it(self, reply='{"a": 1}', stop="end_turn", error=None, key="k", **kw):
        self.sent = []
        module = anthropic_module(self.sent, reply)
        create = module.Anthropic.create

        def answer(client, **sent):
            if error:
                exc = getattr(module, error)("no")
                exc.status_code, exc.message = 500, "no"
                raise exc
            out = create(client, **sent)
            out.stop_reason = stop
            return out

        module.Anthropic.create = answer
        with mock.patch.dict(sys.modules, anthropic=module), \
                mock.patch.dict(os.environ, ANTHROPIC_API_KEY=key):
            return claude_api.run("Hello", cfg=SimpleNamespace(api_models=None), **kw)

    def test_an_answer_is_parsed(self):
        out = self.run_it(system="Be brief.", model="sonnet")
        self.assertEqual(out.data, {"a": 1})
        self.assertFalse(out.repaired)
        self.assertEqual(self.sent[0]["system"], "Be brief.")
        self.assertEqual(self.sent[0]["model"], claude_api.DEFAULT_MODELS["sonnet"])

    def test_every_failure_is_one_the_callers_catch(self):
        for error, kind in (("AuthenticationError", NotLoggedIn), ("RateLimitError", ClaudeError),
                            ("APIStatusError", ClaudeError), ("APIConnectionError", ClaudeError)):
            with self.subTest(error=error), self.assertRaises(kind):
                self.run_it(error=error)

    def test_no_key_says_which_setting_is_missing(self):
        with self.assertRaises(NotLoggedIn) as caught:
            self.run_it(key="")
        self.assertIn("ANTHROPIC_API_KEY", str(caught.exception))
        self.assertEqual(self.sent, [])

    def test_a_missing_package_says_what_to_install(self):
        with mock.patch.dict(sys.modules, anthropic=None), \
                self.assertRaises(ClaudeError) as caught:
            claude_api.run("Hello")
        self.assertIn("pip install anthropic", str(caught.exception))

    def test_a_refusal_and_a_cut_answer_are_not_answers(self):
        with self.assertRaises(ClaudeError):
            self.run_it(stop="refusal")
        with self.assertRaises(ClaudeError):
            self.run_it(reply="Half a sen", stop="max_tokens", expect_json=False)

    def test_an_answer_that_is_not_json_says_so(self):
        out = self.run_it(reply="Sorry, no.")
        self.assertIsNone(out.data)
        self.assertTrue(out.parse_error)


if __name__ == "__main__":
    unittest.main()
