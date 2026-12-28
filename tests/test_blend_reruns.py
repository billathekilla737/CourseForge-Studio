"""A second attempt at a .blend must never wear the first one's results."""
from __future__ import annotations

import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from courseforge import blender, motion
from courseforge.store import Store

CFG = SimpleNamespace(blender_path="", blend_concurrency=2)


class Reruns(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.store = Store(self.tmp)
        self.adir = self.store.assignment_dir(1, 2)
        self.scene = self.adir / "files" / "11_scene.blend"
        self.during = lambda: None
        self.addCleanup(mock.patch.stopall)
        mock.patch.object(blender, "find_blender", return_value="blender").start()

        def fake(path, out_dir, *a, **kw):
            out_dir.mkdir(parents=True, exist_ok=True)
            faces = int(path.read_bytes().split(b"#")[1])
            result = {"ok": True, "stats": {"totals": {"faces": faces}}}
            (out_dir / "stats.json").write_text(json.dumps(result))
            (out_dir / "contact.png").write_bytes(b"sheet %d" % faces)
            self.during()
            return result
        self.extract = mock.patch.object(blender, "extract", side_effect=fake).start()

    def hand_in(self, faces, attempt=1, *others):
        self.scene.parent.mkdir(parents=True, exist_ok=True)
        self.scene.write_bytes(b"BLENDER-v300#%d" % faces)
        os.utime(self.scene, (attempt * 1e9, attempt * 1e9))
        self.store.save_extracted(1, 2, {"11": {
            "user_id": "11", "attempt": attempt, "parts": [
                {"label": p.name, "kind": "binary", "path": str(p)} for p in (self.scene, *others)]}})

    def run_blender(self, **kw):
        blender.process_assignment(CFG, self.store, 1, 2, **kw)
        return self.store.extracted(1, 2)["11"]

    def test_the_new_picture_goes_with_the_new_numbers(self):
        self.hand_in(10)
        self.run_blender()
        self.hand_in(240, 3)        # newer than the stats written "now"? force says so
        part = self.run_blender(force=True)["parts"][0]
        self.assertEqual(part["data"]["stats"]["faces"], 240)
        self.assertEqual((self.adir / "files" / part["data"]["sheet"]).read_bytes(), b"sheet 240")

    def test_the_backup_beside_a_scene_is_not_read(self):
        backup = self.adir / "files" / "11_scene.blend1"
        self.hand_in(200, 1, backup)
        backup.write_bytes(b"BLENDER-v300#10")
        entry = self.run_blender()
        self.assertEqual(self.extract.call_count, 1)
        self.assertEqual(entry["parts"][0]["data"]["stats"]["faces"], 200)
        self.assertNotEqual(blender.result_name(self.scene), blender.result_name(backup))

    def test_a_sync_that_lands_meanwhile_is_kept(self):
        self.hand_in(10)
        self.during = lambda: self.hand_in(99, 2)
        entry = self.run_blender()
        self.assertEqual(entry["attempt"], 2)
        self.assertEqual(entry["parts"][0]["kind"], "binary")


class ACrash(unittest.TestCase):
    def test_last_times_numbers_are_not_read_back(self):
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, True)
        (tmp / "stats.json").write_text('{"ok": true, "stats": {}}')
        proc = mock.Mock(returncode=11)
        proc.communicate.return_value = ("Segmentation fault", None)
        with mock.patch.object(blender, "find_blender", return_value="b"), \
                mock.patch.object(blender.subprocess, "Popen", return_value=proc):
            with self.assertRaises(blender.BlenderError):
                blender.extract(tmp / "x.blend", tmp)


class WhatTheRowAsksFor(unittest.TestCase):
    def test_each_one_is_not_a_count(self):
        self.assertEqual(motion._wanted("Bounces get smaller, each one lower than the last", 3), 3)
        self.assertEqual(motion._wanted("At least one bounce", 3), 1)
        self.assertEqual(motion._wanted("Four bounces, each one smaller", 3), 4)


if __name__ == "__main__":
    unittest.main()
