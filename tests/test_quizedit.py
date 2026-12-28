"""What a quiz settings edit is turned into before Canvas sees it."""
import unittest

from courseforge import quizedit


class OneSetting(unittest.TestCase):
    QUIZ = {"title": "Quiz 4", "due_at": "2026-10-02T04:59:00Z", "time_limit": 30,
            "access_code": "oldpass", "allowed_attempts": 1, "shuffle_answers": False,
            "one_question_at_a_time": False, "published": True}

    def check(self, **proposed):
        return quizedit.validate(proposed, self.QUIZ)

    def test_a_setting_already_there_is_not_sent(self):
        out = self.check(due_at="2026-10-02T04:59Z", time_limit="30", access_code="oldpass",
                         allowed_attempts="1", shuffle_answers="false", published=True)
        self.assertEqual(out, {"changes": {}, "described": [], "rejected": []})

    def test_what_is_sent_is_canvas_own_kind_of_value(self):
        out = self.check(time_limit="45", allowed_attempts="-1", shuffle_answers="on",
                         due_at="2026-10-03T04:59:00Z")
        self.assertEqual(out["changes"], {"time_limit": 45, "allowed_attempts": -1,
                                          "shuffle_answers": True,
                                          "due_at": "2026-10-03T04:59:00Z"})
        self.assertEqual(out["rejected"], [])

    def test_an_emptied_box_clears_the_setting(self):
        out = self.check(time_limit="", due_at="", access_code="")
        self.assertEqual(out["changes"], {"time_limit": None, "due_at": None,
                                          "access_code": None})

    def test_a_password_is_never_shown(self):
        out = self.check(access_code="newpass")
        self.assertEqual(out["changes"], {"access_code": "newpass"})
        said = quizedit.summary(out["described"], self.QUIZ) + str(out["described"])
        self.assertNotIn("newpass", said)
        self.assertNotIn("oldpass", said)
        self.assertIn("replaced", said)

    def test_a_value_canvas_would_not_take_is_refused_by_name(self):
        for field, value in (("time_limit", "abc"), ("time_limit", 5000),
                             ("allowed_attempts", 0), ("allowed_attempts", ""),
                             ("allowed_attempts", 101), ("shuffle_answers", "maybe"),
                             ("due_at", "2026-10-02 23:59"), ("scoring_policy", "keep_average"),
                             ("access_code", "x" * 201), ("points_possible", 50)):
            with self.subTest(field=field, value=str(value)[:20]):
                out = self.check(**{field: value})
                self.assertEqual(out["changes"], {})
                self.assertEqual([r["field"] for r in out["rejected"]], [field])

    def test_one_bad_setting_does_not_lose_the_good_ones(self):
        out = self.check(time_limit="abc", allowed_attempts=2)
        self.assertEqual(out["changes"], {"allowed_attempts": 2})


class TwoSettingsTogether(unittest.TestCase):
    def test_a_quiz_cannot_open_after_it_closes(self):
        """The other date can be one the quiz already has."""
        out = quizedit.validate({"unlock_at": "2026-12-02T04:59:00Z", "time_limit": 20},
                                {"lock_at": "2026-12-01T04:59:00Z"})
        self.assertEqual(out["changes"], {"time_limit": 20})
        self.assertEqual([d["field"] for d in out["described"]], ["time_limit"])

    def test_no_going_back_needs_one_question_at_a_time(self):
        alone = quizedit.validate({"cant_go_back": True}, {})
        self.assertEqual(alone["changes"], {})
        both = quizedit.validate({"cant_go_back": True, "one_question_at_a_time": True}, {})
        self.assertEqual(both["changes"], {"cant_go_back": True, "one_question_at_a_time": True})
        already = quizedit.validate({"cant_go_back": True}, {"one_question_at_a_time": True})
        self.assertEqual(already["changes"], {"cant_go_back": True})


if __name__ == "__main__":
    unittest.main()
