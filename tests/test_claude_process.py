"""The `claude` process: when it hangs, dies, or quotes something awkward.
A small script stands in for it."""
from __future__ import annotations

import json
import os
import shutil
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from courseforge import claude_cli


@unittest.skipIf(os.name == "nt", "the stand-in is a shell script")
class Process(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.addCleanup(claude_cli._REFUSED.clear)

    def claude(self, script):
        path = self.tmp / "claude"
        path.write_text("#!/bin/sh\n" + script)
        path.chmod(0o755)
        patch = mock.patch.object(claude_cli, "cli_path", return_value=str(path))
        patch.start()
        self.addCleanup(patch.stop)

    def answers(self, text, **more):
        (self.tmp / "out").write_text(json.dumps({"type": "result", "result": text, **more}))
        return f"cat {self.tmp}/out\n"

    def test_a_quote_about_logins_is_an_answer(self):
        self.claude(self.answers('{"why": "shows You are not logged in"}'))
        self.assertIn("not logged in", claude_cli.run("x").data["why"])

    def test_a_real_login_error_is_still_one(self):
        self.claude(self.answers("Not logged in · Please run /login", is_error=True))
        with self.assertRaises(claude_cli.NotLoggedIn):
            claude_cli.run("x")
        self.claude("echo 'Not logged in' >&2; exit 1\n")
        with self.assertRaises(claude_cli.NotLoggedIn):
            claude_cli.run("x")

    def test_a_log_with_no_answer_is_an_error(self):
        self.claude("""echo '{"type": "system", "subtype": "init"}'; exit 1\n""")
        with self.assertRaises(claude_cli.ClaudeError):
            claude_cli.run("x", expect_json=False, on_activity=lambda _: None)

    def test_a_timeout_ends_what_the_wrapper_started(self):
        self.claude("sleep 20 &\nwait\n")
        for watching in (None, lambda _: None):
            began = time.monotonic()
            with self.assertRaises(claude_cli.ClaudeError):
                claude_cli.run("x", timeout_s=1, on_activity=watching)
            self.assertLess(time.monotonic() - began, 8)

    def test_an_older_cli_is_asked_again_without_the_flag(self):
        self.claude('case "$*" in *no-session-persistence*) '
                    'echo "error: unknown option --no-session-persistence" >&2; exit 1;; esac\n'
                    + self.answers("fine"))
        self.assertEqual(claude_cli.run("x", expect_json=False).text, "fine")

    def test_cmd_wrappers_get_the_rules_on_stdin(self):
        seen = {}

        class Proc:
            returncode, args, pid = 0, [], None

            def __init__(self, cmd, **kw):
                seen["cmd"] = cmd

            def communicate(self, text, timeout=None):
                seen["stdin"] = text
                return '{"result": "ok"}', ""
        with mock.patch.object(claude_cli, "cli_path", return_value=r"C:\npm\claude.cmd"), \
                mock.patch.object(claude_cli.subprocess, "Popen", Proc):
            claude_cli.run("the work", system="rule one\nrule two", expect_json=False)
        self.assertNotIn("--append-system-prompt", seen["cmd"])
        self.assertTrue(seen["stdin"].startswith("rule one\nrule two\n\nthe work"))


if __name__ == "__main__":
    unittest.main()
