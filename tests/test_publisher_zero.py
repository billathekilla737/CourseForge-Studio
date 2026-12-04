"""A zero on a publisher project is not a submission.

Pearson's Grader projects (Word 2G, Excel 3G) live in the publisher's site and
send Canvas only a score. A student given an extension keeps the zero posted
before it, Canvas turns "missing" off, and the page used to list them as
having turned work in.
"""
import unittest

from courseforge import gradesync, quizgrade

PUBLISHER = {"submission_types": ["external_tool"]}


def row(**extra):
    return {"user_id": "7", "workflow_state": "graded", "missing": False, **extra}


class AZeroIsNotWork(unittest.TestCase):
    def test_policy_zero_after_an_extension(self):
        self.assertEqual(gradesync.work_status(row(score=0, grade="0"), PUBLISHER),
                         "unsubmitted")

    def test_zero_the_publisher_sent_with_a_submit_time(self):
        sub = row(score=0.0, submitted_at="2026-11-20T05:00:00Z", attempt=1,
                  submission_type="basic_lti_launch",
                  url="https://canvas.example/courses/1/external_tools/retrieve?url=x")
        self.assertEqual(gradesync.work_status(sub, PUBLISHER), "unsubmitted")

    def test_a_real_score_still_counts(self):
        self.assertEqual(gradesync.work_status(row(score=42), PUBLISHER), "graded")
        sub = row(score=88, submitted_at="2026-11-20T05:00:00Z", attempt=1)
        self.assertEqual(gradesync.work_status(sub, PUBLISHER), "graded")

    def test_only_publisher_assignments(self):
        sub = row(score=0, submitted_at="2026-11-20T05:00:00Z", attempt=1)
        self.assertEqual(gradesync.work_status(sub, {"submission_types": ["online_upload"]}),
                         "graded")

    def test_a_zero_with_files_or_a_recording_is_still_work(self):
        self.assertFalse(quizgrade.publisher_zero(
            row(score=0, attachments=[{"filename": "a.xlsx"}]), PUBLISHER))
        self.assertFalse(quizgrade.publisher_zero(
            row(score=0, external_tool_url="https://x.instructuremedia.com/lti/launch"),
            PUBLISHER))


if __name__ == "__main__":
    unittest.main(verbosity=2)
