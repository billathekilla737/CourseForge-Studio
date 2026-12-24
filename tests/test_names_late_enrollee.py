"""Somebody who enrolled after the class list was saved.

students.json is saved at the first sync, and later ones leave it alone: the
tags on synced work are numbered by it. So Kim Loe, who enrolled later, is in
the synced work and not on that list. Grading only hid the names on the list.
"Thanks to Kim Loe" went out in a classmate's work, and "Kim Loe had an
extension" went out in the instructions beside every student in the class.

Attendance does read the list again, and then everyone after Kim moves up a
number. Pat, who is S-001, was graded on work signed S-002, which is Sam.

These run the real sync, and read everything that is sent on both backends.
"""
import json
import re
import unittest
from types import SimpleNamespace

from courseforge import gradeall, grader
from courseforge.attendance import book
from tests.test_names_in_saved_notes import ALEX, KIM, PAT, PEOPLE, SAM, Fixture
from tests.test_picture_payload import REPLY, ViaTheApi, ViaTheCli

SHARED = ("The boat only turns when you hold the wheel down, which Kim Loe, or Kimmy, told me "
          "to try on the second day of the project, and Alex Poe agreed.")


class ALateEnrollee:
    """Mixed into Fixture, which has the real sync. Run on each backend."""

    def setUp(self):
        super().setUp()
        self.cfg.humanize_auto = False
        self.sync(PEOPLE)
        self.sync([{**KIM, "wrote": f"I am Kim Loe. {SHARED}"},
                   {**PAT, "wrote": f"Pat Doe wrote this, with Sam Roe. {SHARED}"}, SAM, ALEX])
        self.nickname("5", "Kimmy")
        self.assertEqual(self.store.students(1), PEOPLE, "a sync read the class list again")

    def read_the_list_again(self):
        book.refresh_roster(SimpleNamespace(client=self.client, store=self.store), 1)
        self.assertEqual([s["id"] for s in self.store.students(1)], [5, 7, 8, 9])

    def sent(self, reply):
        """Starts listening, and returns what gives everything sent since."""
        self.listen(reply)
        return lambda: [block["text"] for content in self.contents() for block in content
                        if block["type"] == "text"]

    # -- a grade
    def grades(self):
        """What is sent to grade each student, by the tag it goes under."""
        sent = self.sent(REPLY)
        grader.grade_assignment(self.cfg, self.store, 1, 2)
        prompts = {re.search(r"^## Student (.+)", text, re.M)[1]: text for text in sent()}
        self.assertEqual(sorted(prompts), ["S-001", "S-002", "S-003", "U-5"])
        return prompts

    def test_a_grade(self):
        self.store.save_instructions(1, 2, "Kim Loe had an extension. Kimmy is not late.")
        prompts = self.grades()
        for prompt in prompts.values():
            self.assertUnnamed(prompt)
            self.assertIn("\nU-5 had an extension. U-5 is not late.\n", prompt)
        self.assertIn("S-001 wrote this, with S-002. The boat", prompts["S-001"])
        self.assertIn("I am U-5. The boat", prompts["U-5"])
        for tag in ("S-001", "U-5"):
            self.assertIn("which U-5, or U-5, told me", prompts[tag])
            self.assertIn("and S-003 agreed.", prompts[tag])
        self.read_the_list_again()
        self.assertEqual(self.grades(), prompts, "somebody goes by another tag now")

    def test_a_new_surname(self):
        now = {**PAT, "name": "Pat Loe", "wrote": "Pat Loe wrote this, once Pat Doe."}
        self.sync([now, SAM, ALEX])
        sent = self.sent(REPLY)
        grader.grade_assignment(self.cfg, self.store, 1, 2, only=["7"])
        self.assertUnnamed(sent()[0])
        self.assertIn("S-001 wrote this, once S-001.", sent()[0])

    # -- the overlap check
    READ = json.dumps({"pairs": [{"pair": 1, "reading": "verbatim overlap",
                                  "what_i_see": "U-5 and S-001 share a passage about S-003.",
                                  "innocent_explanation": "U-5 helped S-001.",
                                  "worth_a_conversation": False}], "note": "Ask U-5."})

    def test_the_overlap_check(self):
        for again in (False, True):
            if again:
                self.read_the_list_again()
            sent = self.sent(self.READ)
            out = grader.overlap_check(self.cfg, self.store, 1, 2, only=["5", "7"])
            prompt, = sent()
            self.assertUnnamed(prompt)
            self.assertIn("## Pair 1: U-5 and S-001\n", prompt)
            self.assertIn("which U-5 or U-5 told me", prompt)
            self.assertIn("and S-003 agreed", prompt)
            # Alex's work was not compared. The instructor reads the name all the same.
            kim, pair = 'Kim "Kimmy" Loe', out["pairs"][0]
            self.assertEqual(out["read"], f"Ask {kim}.")
            self.assertEqual(pair["what_i_see"],
                             f"{kim} and Pat Doe share a passage about Alex Poe.")
            self.assertEqual(pair["innocent_explanation"], f"{kim} helped Pat Doe.")

    def test_a_name_where_a_passage_is_cut(self):
        # Cut first, this ends in "kim lo", and nothing can find a name in "lo".
        wrote = "x" * 593 + " Kim Loe told me to try it on the second day of the project"
        self.sync([{**KIM, "wrote": wrote}, {**PAT, "wrote": wrote}, SAM, ALEX])
        sent = self.sent(self.READ)
        grader.overlap_check(self.cfg, self.store, 1, 2)
        self.assertIn('x U-5 to"\n', sent()[0])

    # -- Grade all's reading of the instructions
    def reading(self, text, *tags):
        app = SimpleNamespace(store=self.store, cfg=self.cfg, client=self.client)
        sent = self.sent(json.dumps({"late": "some", "students": tags,
                                     "why": f"{' and '.join(tags)} had an extension"}))
        out = gradeall.read_instructions(app, 1, text)
        prompt, = sent()
        self.assertUnnamed(prompt)
        return prompt, out

    def test_grade_all_reads_the_instructions(self):
        """Before it syncs anything, so Canvas is asked who is in the class."""
        listed = self.store.students(1)
        prompt, out = self.reading("Kim Loe had an extension, so nothing off for Kimmy.", "S-001")
        self.assertIn("\nS-001 had an extension, so nothing off for S-001.\n", prompt)
        self.assertEqual((out["scope"], out["names"]), ("some", ["Kim Loe"]))
        self.assertEqual(out["why"], "Kim Loe had an extension")
        self.assertEqual(self.store.students(1), listed, "synced work is numbered by this list")

    def test_grade_all_and_somebody_who_dropped(self):
        self.client.people = [KIM, PAT, SAM]
        prompt, out = self.reading("Alex Poe had an extension, like Kim Loe.", "S-004", "S-001")
        self.assertIn("\nS-004 had an extension, like S-001.\n", prompt)
        self.assertEqual(out["names"], ["Alex Poe", "Kim Loe"])

    def test_grade_all_and_a_new_surname(self):
        """The waiver is looked up by the name Canvas has now."""
        self.client.people = [{**PAT, "name": "Pat Loe"}, SAM, ALEX]
        prompt, out = self.reading("Pat Doe had an extension. So did Pat Loe.", "S-002")
        self.assertIn("\nS-002 had an extension. So did S-002.\n", prompt)
        self.assertEqual(out["names"], ["Pat Loe"])


class ThroughTheCli(ViaTheCli, ALateEnrollee, Fixture):
    pass


class ThroughTheApi(ViaTheApi, ALateEnrollee, Fixture):
    pass


if __name__ == "__main__":
    unittest.main()
