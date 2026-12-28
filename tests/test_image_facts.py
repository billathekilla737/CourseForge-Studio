"""Grading image-heavy work from the files, not from guesses about pictures.

Reported December 2026 on a pixel-textured low-poly prop: a 64 x 64 texture
with a small palette lost most of a criterion for "about 20 shades", counted
off a UV screenshot, and every criterion was marked down for what the .blend
"could not" show. The grader now measures submitted image files itself, and
is told that what it cannot check is not something the student got wrong.
"""
import shutil
import tempfile
import unittest
from pathlib import Path

from PIL import Image

from courseforge import grader
from courseforge.pseudonym import Pseudonymizer


class ImageFacts(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def texture(self, name="lantern_texture.png", colours=12, size=64, clear=True):
        im = Image.new("RGBA", (size, size), (0, 0, 0, 0) if clear else (9, 9, 9, 255))
        for i in range(colours):
            for x in range(i * 4, i * 4 + 4):
                for y in range(size // 2):
                    im.putpixel((x % size, y), (200, 10 * i, 40, 255))
        path = self.tmp / name
        im.save(path)
        return path

    def test_a_texture_gets_its_exact_size_and_colour_count(self):
        facts = grader.image_facts([self.texture()])
        self.assertEqual(facts, ["- lantern_texture.png: 64 x 64 px PNG, exactly 12 distinct "
                                 "colours (plus fully transparent pixels)"])

    def test_a_screenshot_is_sized_but_not_counted(self):
        shot = self.tmp / "uv_layout.png"
        Image.new("RGB", (1600, 900), (40, 40, 40)).save(shot)
        self.assertIn("colours not counted", grader.image_facts([shot])[0])

    def test_the_students_name_is_not_in_a_filename_sent(self):
        path = self.texture(name="Robin_Marlowe_texture.png")
        pseud = Pseudonymizer([{"id": 1, "name": "Robin Marlowe"}])
        facts = grader.image_facts([path], pseud, "Robin Marlowe")
        self.assertNotIn("Robin", facts[0])
        self.assertNotIn("Marlowe", facts[0])

    def test_the_files_line_drops_a_name_joined_by_underscores(self):
        # Found while adding the measurement: whole-word matching never saw
        # the name inside "Robin_Marlowe_Lantern.blend", on the existing line too.
        pseud = Pseudonymizer([{"id": 1, "name": "Robin Marlowe"}])
        entry = {"user_id": "1", "name": "Robin Marlowe", "status": "submitted", "text": "x",
                 "filenames": ["Robin_Marlowe_Lantern.blend", "uv-layout.png"]}
        prompt = grader.build_prompt({"name": "Prop", "points_possible": 100}, [], entry, "",
                                     "S-001", pseud=pseud)
        self.assertNotIn("Robin", prompt)
        self.assertNotIn("Marlowe", prompt)
        self.assertIn("uv-layout.png", prompt)

    def test_the_prompt_carries_the_measurement(self):
        path = self.texture()
        entry = {"user_id": "1", "status": "submitted", "text": "", "images": [str(path)]}
        prompt = grader.build_prompt({"name": "Pixel-textured Low-Poly Prop", "points_possible": 100},
                                     [], entry, "", "S-001")
        self.assertIn("## Measured from the image files the student submitted", prompt)
        self.assertIn("exactly 12 distinct colours", prompt)
        self.assertIn("never count colours from a screenshot", prompt)

    def test_a_broken_image_is_skipped_not_raised(self):
        bad = self.tmp / "broken.png"
        bad.write_bytes(b"not a png")
        self.assertEqual(grader.image_facts([bad, self.tmp / "gone.png"]), [])


class WhatCannotBeCheckedIsNotWrong(unittest.TestCase):
    def test_the_rule_is_in_the_grading_prompt(self):
        self.assertIn("Something you cannot check is not something the student got wrong",
                      grader.SYSTEM_PROMPT)
        self.assertIn("Only a deliverable that was not submitted at all, or a\ndefect you "
                      "can actually see, costs points.", grader.SYSTEM_PROMPT)

    def test_an_unreadable_file_is_said_to_be_submitted(self):
        entry = {"user_id": "1", "status": "submitted", "text": "x",
                 "unreadable": ["lantern.blend"]}
        prompt = grader.build_prompt({"name": "Prop", "points_possible": 100}, [], entry, "", "S-001")
        self.assertIn("They were submitted; you cannot read them.", prompt)


if __name__ == "__main__":
    unittest.main(verbosity=2)
