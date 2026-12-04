"""The auto-grade dialog closes itself on a clean finish, and stays up when a
student failed, so the failure is still read."""
import unittest
from pathlib import Path

JS = Path(__file__).resolve().parents[1] / "courseforge" / "web" / "js"
GRADE_JS = (JS / "grade.js").read_text(encoding="utf-8")
CORE_JS = (JS / "core.js").read_text(encoding="utf-8")


class GradingClosesItsDialog(unittest.TestCase):
    def test_grade_asks_to_close_unless_someone_failed(self):
        self.assertIn("{ stoppable: true, autoClose: draft => !failedIn(draft) }", GRADE_JS)
        self.assertIn("(rows[uid] || {}).source === 'error'", GRADE_JS)

    def test_run_job_takes_a_function(self):
        self.assertIn("typeof J.opts.autoClose === 'function'", CORE_JS)
        self.assertIn("if (J.node && close) closeJobNode(J);", CORE_JS)


if __name__ == "__main__":
    unittest.main(verbosity=2)
