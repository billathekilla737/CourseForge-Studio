"""The Studio's screens driven in a real browser, against invented students.

Skipped where Node or Playwright is missing: nothing else in the Studio needs
either. To run it: install Node, then `npm install -g playwright` and
`npx playwright install chromium`.
"""
import os
import shutil
import socket
import subprocess
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent / "browser"
NODE = shutil.which("node")


def _playwright() -> bool:
    if not NODE:
        return False
    code = ("const fs=require('fs');const p=require('playwright').chromium.executablePath();"
            "process.exit(fs.existsSync(p)?0:1)")
    return subprocess.run([NODE, "-e", code], capture_output=True, cwd=HERE,
                          check=False).returncode == 0


@unittest.skipUnless(_playwright(), "needs Node with Playwright and Chromium")
class GradingInABrowser(unittest.TestCase):
    def test_grading_loop(self):
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        server = subprocess.Popen(
            [sys.executable, str(HERE / "serve.py"), str(port)], text=True,
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=dict(os.environ))
        try:
            self.assertIn("READY", server.stdout.readline())
            out = subprocess.run([NODE, str(HERE / "grading.js"), f"http://127.0.0.1:{port}"],
                                 capture_output=True, text=True, timeout=240, cwd=HERE, check=False)
            self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        finally:
            server.terminate()
            server.wait(10)
            server.stdout.close()

    def test_the_other_screens(self):
        out = subprocess.run([NODE, str(HERE / "screens.js")], capture_output=True, text=True,
                             timeout=300, cwd=HERE, check=False)
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)


if __name__ == "__main__":
    unittest.main()
