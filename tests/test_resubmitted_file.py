"""A student hands in essay.txt, then a corrected essay.txt.

Canvas gives the new one a new file id and the same name. The copy on disk was
trusted by name, so attempt 2 was graded from attempt 1's words.
"""
import os
import shutil
import tempfile
import unittest
from pathlib import Path

from courseforge import grader
from courseforge.config import Config
from courseforge.store import Store


class FakeClient:
    def __init__(self):
        self.files, self.downloads = {}, []
        self.row = None

    def hand_in(self, attempt, *files):
        """files: (canvas id, name, text)"""
        atts = []
        for fid, name, text in files:
            self.files[f"https://c/{fid}"] = text.encode()
            atts.append({"id": fid, "filename": name, "display_name": name, "size": len(text),
                         "url": f"https://c/{fid}", "created_at": "2026-10-01T00:00:00Z"})
        self.row = {"user_id": 11, "workflow_state": "submitted", "attempt": attempt,
                    "submitted_at": f"2026-10-0{attempt}T00:00:00Z", "body": "",
                    "attachments": atts}

    def assignment(self, cid, aid):
        return {"id": aid, "name": "Essay", "points_possible": 10,
                "submission_types": ["online_upload"]}

    def submissions(self, cid, aid, history=False):
        return [self.row]

    def download(self, url, dest, max_bytes=None):
        self.downloads.append(url)
        Path(dest).parent.mkdir(parents=True, exist_ok=True)
        Path(dest).write_bytes(self.files[url])
        return dest


class Resubmitted(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.store = Store(self.tmp)
        self.store.save_students(1, [{"id": 11, "name": "Ann Able"}])
        self.client = FakeClient()

    def text(self):
        grader.sync_assignment(Config(), self.client, self.store, 1, 2)
        return "\n".join(p.get("text") or "" for p in
                         self.store.extracted(1, 2)["11"]["parts"])

    def test_the_new_file_is_read(self):
        self.client.hand_in(1, (501, "essay.txt", "FIRST DRAFT, much longer than the next"))
        self.assertIn("FIRST DRAFT", self.text())
        for fid, words in ((502, "second"), (503, "THIRD!")):     # shorter, then the same size
            self.client.hand_in(2, (fid, "essay.txt", words))
            got = self.text()
            self.assertIn(words, got)
            self.assertNotIn("FIRST DRAFT", got)

    def test_the_same_file_is_fetched_once(self):
        self.client.hand_in(1, (501, "essay.txt", "words"))
        self.text()
        self.text()
        self.assertEqual(len(self.client.downloads), 1)

    def test_a_copy_from_before_ids_were_kept(self):
        self.client.hand_in(1, (501, "essay.txt", "AAAAA"))
        self.text()
        (self.store.assignment_dir(1, 2) / "fetched.json").unlink()
        old = next((self.store.assignment_dir(1, 2) / "files").rglob("essay.txt"))
        os.utime(old, (1_600_000_000, 1_600_000_000))            # before Canvas had 502
        self.client.hand_in(2, (502, "essay.txt", "BBBBB"))
        self.assertIn("BBBBB", self.text())

    def test_two_files_with_one_name(self):
        self.client.hand_in(1, (501, "main.txt", "part one"), (502, "main.txt", "part two"))
        got = self.text()
        self.assertIn("part one", got)
        self.assertIn("part two", got)

    def test_the_old_copy_is_not_read_when_the_new_one_fails(self):
        self.client.hand_in(1, (501, "essay.txt", "FIRST DRAFT"))
        self.text()
        self.client.hand_in(2, (502, "essay.txt", "second"))
        self.client.files.clear()
        self.assertNotIn("FIRST DRAFT", self.text())


if __name__ == "__main__":
    unittest.main()
