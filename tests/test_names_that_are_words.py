"""A student called Long, in a class that writes "too long"."""
import unittest

from courseforge.pseudonym import Pseudonymizer, tag_left_in

CLASS = [{"id": 1, "name": "Casey Long"}, {"id": 2, "name": "Will May"},
         {"id": 3, "name": "Grace Hill"}, {"id": 4, "name": "Jordan Brown"}]


class Words(unittest.TestCase):
    def setUp(self):
        self.p = Pseudonymizer(CLASS)

    def test_the_work_is_graded_as_written(self):
        for text in ("The loading time is too long and it may crash",
                     "Will the door open? Grace periods are short. Long waits are bad.",
                     "I will finish in May 2026, or on 3 May", "The Long Dark",
                     "a brown fox on a hill", "How Long Should A Level Be",
                     "TOO LONG; DID NOT READ"):
            with self.subTest(text=text):
                self.assertEqual(self.p.scrub_roster(text), text)

    def test_the_person_is_still_taken_out(self):
        for text, want in {
                "Casey Long made the door": "S-001 made the door",
                "I asked Grace about it": "I asked S-003 about it",
                "Thanks to Long, it works": "Thanks to S-001, it works",
                "Long, Casey": "S-001",
                "It works.\nGrace": "It works.\nS-003",
                "Brown here, sorry it is late": "S-004 here, sorry it is late",
                "my partner Brown and jordan": "my partner S-004 and S-004"}.items():
            with self.subTest(text=text):
                self.assertEqual(self.p.scrub_roster(text), want)

    def test_a_phone_number_without_marks(self):
        self.assertEqual(self.p.scrub("call 6015551234"), "call [PHONE]")
        self.assertEqual(self.p.scrub("(601)555-1234"), "[PHONE]")
        for text in ("int max = 2147483647;", "1700000000", "id=6015551234"):
            with self.subTest(text=text):
                self.assertEqual(self.p.scrub(text), text)

    def test_a_tag_in_feedback_is_noticed(self):
        self.assertEqual(tag_left_in("Like S-012 did, add light.", 30), "S-012")
        self.assertEqual(tag_left_in("See U-90011.", 30), "U-90011")
        for text in ("The S-300 is a good model.", "Class S001x", ""):
            with self.subTest(text=text):
                self.assertEqual(tag_left_in(text, 30), "")


if __name__ == "__main__":
    unittest.main()
