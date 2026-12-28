"""The desk, held to the trouble planted in the practice college.

Everything here runs against invented people in memory. No test reaches Canvas.
"""
import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from courseforge import audit
from courseforge.confirm import ConfirmRequired, ConfirmStale
from courseforge.desk import (care, duties, evidence, exceptions, finals, gradecheck, outcomes, publisher, questions,
                              rosters, routes, sweep, today)
from courseforge.desk import books
from courseforge.desk.books import Book
from courseforge.desk.common import csv_text, is_thanks, letter, now_utc
from courseforge.practice.run import build, practice_config
from courseforge.practice.world import FOUND, GAME, MODEL, NEXT
from courseforge.routing import FileResponse, HTTPError, JobStart, Request

SCALE = {"A": 90, "B": 80, "C": 70, "D": 60}


class Desk(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls.make()

    @classmethod
    def make(cls):
        cfg = practice_config(0, Path(cls._tmp.name) / cls.__name__)
        cfg.state_to_canvas = cfg.audit_to_canvas = False
        cls.srv, cls.app, cls.back = build(cfg)
        sweep.run(cls.app)

    @classmethod
    def tearDownClass(cls):
        cls.srv.server_close()
        cls.app.state_sync.close()
        cls._tmp.cleanup()

    def call(self, fn, body=None, query=None, confirm=True, **params):
        """Call a route the way the page does, agreeing to whatever it asks."""
        def once(extra):
            req = Request(self.app, None, "POST", "", params, {k: [v] for k, v in (query or {}).items()},
                          {**(body or {}), **extra})
            got = fn(req)
            return got.fn(lambda *_a, **_k: None) if isinstance(got, JobStart) else got
        try:
            return once({})
        except ConfirmRequired as ask:
            self.asked = ask
            if not confirm:
                return None
            return once({"confirm": ask.token})

    def snap(self, cid):
        return sweep.course(self.app, cid)

    def cast(self, who):
        return str(self.back.world.cast[who])

    def held(self, cid, aid, uid):
        return self.back.world.courses[cid]["submissions"][int(aid)][int(uid)]

    def named(self, cid, start):
        return next(a for a in self.snap(cid)["assignments"] if a["name"].startswith(start))


class Reading(Desk):
    def test_every_course_in_the_term_is_read_and_next_term_is_not(self):
        got = {s["id"] for s in sweep.everything(self.app)}
        self.assertEqual(got, {str(GAME), str(MODEL), str(FOUND)})

    def test_a_course_that_fails_keeps_its_last_copy(self):
        real = self.app.client.assignments_with_overrides

        def broken(cid, *a, **k):
            if str(cid) == str(MODEL):
                raise RuntimeError("Canvas is down")
            return real(cid, *a, **k)
        self.app.client.assignments_with_overrides = broken
        try:
            out = sweep.run(self.app)
        finally:
            del self.app.client.assignments_with_overrides
        self.assertEqual([f["course_id"] for f in out["failed"]], [str(MODEL)])
        self.assertIsNotNone(self.snap(MODEL))
        sweep.run(self.app)

    def test_a_course_with_nothing_published_asks_for_no_submissions(self):
        snap = sweep.read_course(self.app, next(c for c in self.app.courses() if c["id"] == NEXT))
        self.assertTrue(snap["assignments"])

    def test_reading_writes_nothing(self):
        before = len(self.back.world.writes)
        sweep.run(self.app)
        routes.build_today(self.app)
        self.assertEqual(len(self.back.world.writes), before)

    def test_a_students_own_date_beats_the_classs(self):
        a = {"due": "2026-01-01T00:00:00Z", "overrides": [
            {"students": ["7"], "sets_due": True, "due": "2026-01-05T00:00:00Z", "section": "", "lock": None},
            {"students": [], "sets_due": True, "due": "2026-01-03T00:00:00Z", "section": "2", "lock": None}]}
        self.assertEqual(sweep.due_for(a, "7", "2"), "2026-01-05T00:00:00Z")
        self.assertEqual(sweep.due_for(a, "8", "2"), "2026-01-03T00:00:00Z")
        self.assertEqual(sweep.due_for(a, "8", "1"), "2026-01-01T00:00:00Z")


class Today(Desk):
    def lines(self, kind):
        return [i for i in routes.build_today(self.app)["items"] if i["kind"] == kind]

    def test_five_students_asking_one_thing_is_one_line(self):
        same = self.lines("same")
        self.assertEqual(len(same), 1)
        self.assertEqual(len(same[0]["threads"]), 5)
        self.assertIn("chapter 9", same[0]["title"].lower())
        singles = {i["id"].split(":")[1] for i in self.lines("mail")}
        self.assertFalse(singles & {t["id"] for t in same[0]["threads"]})

    def test_a_thank_you_and_an_answered_thread_are_not_waiting(self):
        said = " ".join(i["why"] for i in self.lines("mail"))
        self.assertNotIn("Great, thank you", said)
        self.assertNotIn("I was sick", said)

    def test_the_question_left_on_graded_work_is_found_and_the_thanks_is_not(self):
        got = self.lines("comment")
        self.assertTrue(any("menu section" in i["why"] for i in got))
        self.assertFalse(any("Thank you" in i["why"] for i in got))

    def test_grading_counts_work_and_marks_early_work(self):
        rows = {i["title"]: i for i in self.lines("grade")}
        self.assertIn("Grade Journal 9: Teaching without text (13)", rows)
        early = next(i for t, i in rows.items() if "Journal 10" in t)
        self.assertTrue(early["early"])
        self.assertEqual(early["when"], "week")

    def test_putting_a_line_off_hides_it_until_it_is_brought_back(self):
        line = self.lines("mail")[0]
        self.call(routes.hide, {"id": line["id"], "days": 2})
        data = routes.build_today(self.app)
        self.assertNotIn(line["id"], {i["id"] for i in data["items"]})
        self.assertIn(line["id"], {i["id"] for i in data["put_off"]})
        self.call(routes.hide, {"id": line["id"], "back": True})
        self.assertIn(line["id"], {i["id"] for i in routes.build_today(self.app)["items"]})

    def test_a_new_message_in_a_put_off_thread_comes_back(self):
        line = self.lines("mail")[0]
        self.assertIn(":20", line["id"], "the key carries when the last message came")

    def test_overdue_paperwork_is_a_now_line(self):
        day = now_utc().astimezone().date()
        row = self.call(routes.duties_put, {"title": "Sign the roster", "due": str(day - timedelta(days=3))})["row"]
        line = next(i for i in self.lines("duty") if i["id"] == f"duty:{row['id']}")
        self.assertEqual((line["when"], line["why"]), ("now", "3 days overdue"))
        self.call(routes.duties_remove, id=row["id"])

    def test_the_same_words_in_two_courses_are_not_one_question(self):
        def t(i, cid, text):
            return {"id": str(i), "course": cid, "subject": "", "last": text, "people": [{"id": str(i), "name": "x"}]}
        rows = [t(1, "1", "starter file chapter nine?"), t(2, "1", "the chapter nine starter file"), t(3, "2", "chapter nine starter file")]
        self.assertEqual(today.same_question(rows), [])
        self.assertEqual(len(today.same_question([{**r, "course": "1"} for r in rows])), 1)

    def test_thanks_that_ask_something_are_not_thanks(self):
        self.assertTrue(is_thanks("Thank you!"))
        self.assertTrue(is_thanks("ok got it"))
        self.assertFalse(is_thanks("Thanks! Could you also look at quiz 3?"))
        self.assertFalse(is_thanks("My file won't open"))
        self.assertFalse(is_thanks("Yesterday I turned in the wrong file"))


class Gradebook(Desk):
    def found(self, cid):
        return {f["kind"]: f for f in gradecheck.check(self.snap(cid), SCALE, now_utc())}

    def test_every_planted_problem_is_found(self):
        game, model, found = self.found(GAME), self.found(MODEL), self.found(FOUND)
        self.assertEqual(len(game["class_zero"]["people"]), 16)
        self.assertEqual(len(game["zero_on_work"]["people"]), 1)
        self.assertEqual(len(game["hidden"]["people"]), 14)
        self.assertEqual(len(model["over"]["people"]), 1)
        self.assertIn("90%", found["weights"]["title"])
        self.assertEqual(len(found["publisher"]["people"]), 4)
        self.assertNotIn("weights", game)

    def test_the_letter_warning_waits_for_the_end_of_the_term(self):
        self.assertNotIn("mismatch", self.found(GAME))
        late = now_utc() + timedelta(days=80)
        kinds = {f["kind"] for f in gradecheck.check(self.snap(GAME), SCALE, late)}
        self.assertIn("mismatch", kinds)

    def test_letters_are_never_rounded_up(self):
        self.assertEqual([letter(x, SCALE) for x in (90, 89.99, 59.99, 0, None)], ["A", "B", "F", "F", ""])


class Zeros(Desk):
    def test_excusing_asks_first_then_excuses_only_automatic_zeros(self):
        a = self.named(GAME, "Milestone")
        everyone = list(self.snap(GAME)["students"])
        body = {"how": "excuse", "assignment_id": a["id"], "user_ids": everyone}
        before = len(self.back.world.writes)
        self.assertIsNone(self.call(routes.zeros, body, confirm=False, cid=str(GAME)))
        self.assertEqual(len(self.back.world.writes), before, "nothing goes out before the yes")
        # One of them turns something in while the page is open.
        late = self.held(GAME, a["id"], everyone[0])
        late["submitted_at"] = "2026-12-01T00:00:00Z"
        got = self.call(routes.zeros, body, cid=str(GAME))
        self.assertEqual(got["done"], 15)
        self.assertFalse(late["excused"])
        self.assertTrue(self.held(GAME, a["id"], everyone[1])["excused"])
        rows = audit.read(self.app.course_dir(str(GAME)), area="desk")
        self.assertEqual(len(rows[0]["students"]), 15)
        again = self.call(routes.zeros, body, cid=str(GAME))
        self.assertEqual(again["done"], 0)

    def test_a_yes_to_one_change_is_not_a_yes_to_another(self):
        a = self.named(FOUND, "MyLab Chapter 6")
        zero = [s["u"] for s in self.snap(FOUND)["subs"] if s["a"] == a["id"] and s["score"] == 0]
        body = {"how": "clear", "assignment_id": a["id"], "user_ids": zero}
        self.call(routes.zeros, body, confirm=False, cid=str(FOUND))
        with self.assertRaises(ConfirmStale):
            self.call(routes.zeros, {**body, "how": "excuse", "confirm": self.asked.token}, cid=str(FOUND))
        self.assertEqual(self.held(FOUND, a["id"], zero[0])["score"], 0)
        self.assertEqual(self.call(routes.zeros, body, cid=str(FOUND))["done"], 3)
        self.assertIsNone(self.held(FOUND, a["id"], zero[0])["score"])

    def test_hidden_grades_are_shown(self):
        a = self.named(GAME, "Project 2")
        self.assertEqual(self.call(routes.show_grades, {"assignment_id": a["id"]}, cid=str(GAME))["done"], 14)
        kinds = {f["kind"] for f in gradecheck.check(self.snap(GAME), SCALE, now_utc())}
        self.assertNotIn("hidden", kinds)


class Extensions(Desk):
    def test_give_one_then_the_rule_says_it_is_used(self):
        a, uid = self.named(GAME, "Journal 10"), str(self.back.world.people[1001]["id"])
        to = date.fromisoformat(a["due"][:10]) + timedelta(days=2)
        body = {"course_id": str(GAME), "assignment_id": a["id"], "user_id": uid, "to": str(to)}
        shown = self.call(routes.exceptions_preview, body)
        self.assertTrue(shown["verdict"]["ok"])
        self.assertIn("Journal 10", shown["reply"])
        got = self.call(routes.exceptions_give, {**body, "kind": "standing rule", "note": "worked doubles"})
        self.assertIn("has until", got["message"])
        made = [o for o in self.back.world.courses[GAME]["overrides"][int(a["id"])].values() if int(uid) in o["student_ids"]]
        self.assertEqual(len(made), 1)
        # Same clock time as the class's, on the new day.
        self.assertEqual(made[0]["due_at"][11:16], a["due"][11:16])
        after = self.call(routes.exceptions_preview, {**body, "to": str(to + timedelta(days=3))})
        self.assertFalse(after["verdict"]["ok"])
        rows = self.call(routes.exceptions_get)["rows"]
        self.assertEqual(rows[0]["assignment"], a["name"])
        self.assertEqual(rows[0]["note"], "worked doubles")

    def test_a_second_one_moves_the_same_override(self):
        a = self.named(GAME, "Journal 10")
        uid = str(sorted(self.back.world.courses[GAME]["enrollments"])[6])      # already has one, set by hand
        to = date.fromisoformat(a["due"][:10]) + timedelta(days=8)
        table = self.back.world.courses[GAME]["overrides"][int(a["id"])]
        before = len(table)
        self.call(routes.exceptions_give, {"course_id": str(GAME), "assignment_id": a["id"], "user_id": uid,
                                           "to": str(to), "kind": "instructor's call"})
        self.assertEqual(len(table), before)

    def test_an_earlier_day_and_a_missing_student_are_refused_in_words(self):
        a = self.named(GAME, "Journal 10")
        base = {"course_id": str(GAME), "assignment_id": a["id"], "to": "2020-01-01"}
        for uid, words in (("1002", "Pick a later day"), ("1030", "isn't in this course")):
            with self.assertRaises(HTTPError) as got:
                self.call(routes.exceptions_preview, {**base, "user_id": uid})
            self.assertIn(words, str(got.exception))

    def test_tests_are_left_out_and_illness_does_not_use_it_up(self):
        cfg = books.DEFAULTS
        test = {"name": "Test 3", "types": ["online_quiz"]}
        self.assertFalse(exceptions.verdict([], "1", "2", test, cfg)["ok"])
        sick = [{"id": "a", "user_id": "1", "course_id": "2", "kind": "illness or emergency", "assignment_id": "9",
                 "assignment": "Lab", "absence": ""}]
        work = {"name": "Lab 4", "types": ["online_upload"]}
        self.assertTrue(exceptions.verdict(sick, "1", "2", work, cfg)["ok"])
        self.assertFalse(exceptions.verdict([{**sick[0], "kind": "standing rule"}], "1", "2", work, cfg)["ok"])

    def test_one_absence_across_six_assignments_counts_once(self):
        rows = [{"id": str(i), "user_id": "1", "course_id": "2", "kind": "", "assignment_id": str(i),
                 "assignment": "x", "absence": "2026-10-01 to 2026-10-03"} for i in range(6)]
        got = exceptions.verdict(rows, "1", "2", {"name": "Lab", "types": []}, {**books.DEFAULTS, "free_extensions": 2})
        self.assertEqual(got["used"], 1)
        self.assertTrue(got["ok"])

    def test_publisher_work_leaves_a_reminder(self):
        a = self.named(FOUND, "MyLab Chapter 8")
        uid = next(iter(self.snap(FOUND)["students"]))
        to = date.fromisoformat(a["due"][:10]) + timedelta(days=30)
        got = self.call(routes.exceptions_give, {"course_id": str(FOUND), "assignment_id": a["id"], "user_id": uid, "to": str(to)})
        self.assertTrue(got["outside"])
        self.assertTrue(any("publisher" in r["title"] for r in self.call(routes.duties_get)["rows"]))

    def test_written_by_hand(self):
        uid = next(iter(self.snap(MODEL)["students"]))
        row = self.call(routes.exceptions_give, {"by_hand": True, "course_id": str(MODEL), "user_id": uid,
                                                 "assignment": "Paper sketch", "to": "2026-12-01"})["row"]
        rows = self.call(routes.exceptions_get)["rows"]
        self.assertTrue(any(r["how"] == "by hand" and r["assignment"] == "Paper sketch" for r in rows))
        self.assertTrue(self.call(routes.exceptions_remove, id=row["id"])["ok"])


class Reach(Desk):
    def test_the_planted_students_are_found_and_the_rest_are_not(self):
        got = {r["user_id"]: r for r in self.call(routes.reach)["rows"] if r["course_id"] == str(GAME)}
        for who in ("no_show", "stopped"):
            self.assertIn(self.cast(who), got)
        self.assertIn("never turned anything in", " ".join(got[self.cast("no_show")]["reasons"]))
        self.assertLess(len(got), 6, "most of a class is doing fine")

    def test_an_automatic_zero_for_everyone_is_held_against_nobody(self):
        got = {r["user_id"]: r for r in self.call(routes.reach)["rows"] if r["course_id"] == str(GAME)}
        owed = [o["name"] for r in got.values() for o in r["owed"]]
        self.assertNotIn("Milestone check-in", owed)

    def test_the_draft_names_only_work_that_can_still_come_in(self):
        row = {"name": "Ann Able", "course": "Art", "reasons": ["missed 2"], "owed": [
            {"name": "Open one", "due": "2026-01-02T05:59:00Z", "open": True},
            {"name": "Shut one", "due": "2026-01-01T05:59:00Z", "open": False}]}
        text = care.draft(row, {"tz": "America/Chicago"}, now_utc())
        self.assertIn("Open one", text)
        self.assertNotIn("Shut one", text)
        self.assertNotIn("grade", text)

    def test_send_writes_one_private_message_each_and_logs_it(self):
        rows = self.call(routes.reach)["rows"][:2]
        body = {"messages": [{"user_id": r["user_id"], "course_id": r["course_id"], "body": r["draft"]} for r in rows]}
        before = len(self.back.world.sent)
        got = self.call(routes.reach_send, body)
        self.assertIn(rows[0]["draft"][:20], self.asked.detail.replace("\\n", "\n"))
        self.assertEqual(len(got["sent"]), 2)
        self.assertEqual([len(m["to"]) for m in self.back.world.sent[before:]], [1, 1])
        sweep.run(self.app)
        after = {r["id"]: r for r in self.call(routes.reach)["rows"]}
        self.assertEqual(after[rows[0]["id"]]["contact"]["how"], "message")

    def test_a_student_not_in_the_course_is_never_messaged(self):
        with self.assertRaises(HTTPError):
            self.call(routes.reach_send, {"messages": [{"user_id": "1030", "course_id": str(GAME), "body": "hi"}]})

    def test_a_call_is_logged_and_its_follow_up_comes_due(self):
        uid = self.cast("quiet")
        day = now_utc().astimezone().date()
        row = self.call(routes.contacts_put, {"user_id": uid, "course_id": str(GAME), "how": "phone",
                                              "about": "Lost their laptop", "follow_up": str(day)})["row"]
        lines = [i for i in routes.build_today(self.app)["items"] if i["kind"] == "follow"]
        self.assertTrue(any(i["id"] == f"follow:{row['id']}" for i in lines))
        self.call(routes.contacts_put, {"id": row["id"], "follow_up": ""})
        self.assertFalse(any(i["id"] == f"follow:{row['id']}" for i in routes.build_today(self.app)["items"]))
        with self.assertRaises(HTTPError):
            self.call(routes.contacts_put, {"user_id": uid, "how": "phone", "about": ""})


class Paperwork(Desk):
    def test_starters_are_dated_from_the_term_on_weekdays_and_only_once(self):
        rows = self.call(routes.duties_starters)["rows"]
        self.assertTrue(rows)
        self.assertTrue(all(date.fromisoformat(r["due"]).weekday() < 5 for r in rows))
        n = len(rows)
        self.assertEqual(self.call(routes.duties_put, {"rows": rows})["added"], n)
        self.assertEqual(self.call(routes.duties_put, {"rows": rows})["added"], 0)
        self.assertEqual(self.call(routes.duties_starters)["rows"], [])

    def test_a_repeating_item_makes_the_next_one_once(self):
        row = self.call(routes.duties_put, {"title": "Time sheet", "due": "2026-01-31", "repeat": "monthly",
                                            "steps": [{"text": "hours", "done": True}]})["row"]
        got = self.call(routes.duties_done, id=row["id"])
        self.assertFalse(got["next"]["done"])
        self.assertFalse(got["next"]["steps"][0]["done"])
        self.assertGreaterEqual(got["next"]["due"], now_utc().astimezone().date().isoformat())
        self.assertIsNone(self.call(routes.duties_done, id=row["id"])["next"])

    def test_the_end_of_a_short_month(self):
        self.assertEqual(duties.after(date(2026, 1, 31), "monthly"), date(2026, 2, 28))
        self.assertEqual(duties.after(date(2026, 12, 15), "monthly"), date(2027, 1, 15))

    def test_dates_are_read_out_of_an_email(self):
        day = date(2026, 12, 28)
        text = ("Hello all,\nPlease submit your no-show report by Friday, January 15 at noon. "
                "The potluck was fun.\nGrant forms are due 2/3/2027.\nEnrollment was 412 on 13/45.\n"
                "Send me your schedule by Wednesday.")
        got = {(r["due"], r["time"]) for r in duties.find_dates(text, day)}
        self.assertEqual(got, {("2027-01-15", "noon"), ("2027-02-03", ""), ("2026-12-30", "")})

    def test_the_calendar_file_is_one_outlook_will_read(self):
        out = duties.ics([{"id": "a", "title": "Send forms; budget, final " + "é" * 60, "due": "2026-12-31", "note": "one\ntwo"},
                          {"id": "b", "title": "done", "due": "2026-12-31", "done": "2026-12-30"}],
                         datetime(2026, 12, 1, tzinfo=timezone.utc))
        self.assertTrue(all(len(x.encode()) <= 75 for x in out.split("\r\n")))
        self.assertIn("DTEND;VALUE=DATE:20270101", out)
        self.assertIn("forms\\; budget\\,", out)
        self.assertEqual(out.count("BEGIN:VEVENT"), 1)

    def test_bad_input_is_refused_in_words(self):
        for body in ({"title": ""}, {"title": "x", "due": "soon"}, {"title": "x", "repeat": "weekly"},
                     {"title": "x", "link": "javascript:alert(1)"}):
            with self.assertRaises(HTTPError):
                self.call(routes.duties_put, body)


class Finals(Desk):
    def test_the_sheet_shows_both_letters_and_remembers_what_was_filed(self):
        data = self.call(routes.finals_get, cid=str(GAME))
        row = next(r for r in data["rows"] if r["current_letter"] != r["final_letter"])
        self.assertTrue(any("files as" in f for f in row["flags"]))
        other = "A" if row["final_letter"] != "A" else "B"
        got = self.call(routes.finals_put, {"letters": {row["user_id"]: other, "999999": "A"}}, cid=str(GAME))
        after = next(r for r in got["rows"] if r["user_id"] == row["user_id"])
        self.assertTrue(after["moved"])
        self.assertEqual(got["filed"], 1)
        with self.assertRaises(HTTPError):
            self.call(routes.finals_put, {"letters": {row["user_id"]: "93%"}}, cid=str(GAME))

    def test_the_gradebook_copy_has_every_score_and_opens_safely(self):
        import csv
        import io
        import zipfile
        snap = self.snap(GAME)
        rows = list(csv.reader(io.StringIO(finals.gradebook_csv(snap).lstrip("\ufeff"))))
        self.assertEqual(len(rows), 4 + 16)
        self.assertEqual(len({len(r) for r in rows}), 1)
        self.assertIn("'=SUM(A1)", csv_text([["=SUM(A1)"]]))
        got = self.call(routes.gradebooks)
        self.assertIsInstance(got, FileResponse)
        self.assertEqual(len(zipfile.ZipFile(got.path).namelist()), 3)


class Rosters(Desk):
    def test_opening_canvas_is_not_taking_part(self):
        data = self.call(routes.roster, cid=str(GAME))
        shows = {r["user_id"] for r in data["rows"] if r["no_show"]}
        self.assertEqual(shows, {self.cast("no_show")})
        snap = {**self.snap(GAME)}
        got = rosters.audit_rows(snap, now_utc(), books.DEFAULTS, {self.cast("no_show"): "2026-12-01"})
        self.assertEqual(got["no_shows"], 0, "a present mark in class counts")

    def test_signing_keeps_a_dated_line(self):
        self.call(routes.roster_sign, {}, cid=str(GAME))
        data = self.call(routes.roster, cid=str(GAME))
        self.assertEqual(len(data["signed"]), 1)
        text = self.call(routes.roster_csv, cid=str(GAME)).path.read_text(encoding="utf-8")
        self.assertIn("Signed", text)


class Evidence(Desk):
    def test_only_the_instructors_own_work_is_counted(self):
        snap = self.snap(FOUND)                 # everything there is graded by Canvas or the publisher
        got = evidence.weeks(snap, [], [], now_utc())
        self.assertEqual(sum(w["cells"]["grades"] for w in got["weeks"]), 0)
        self.assertEqual(sum(w["cells"]["news"] for w in got["weeks"]), 3)
        self.assertGreater(got["gaps"], 4)

    def test_this_week_is_never_a_gap_and_turnaround_is_sane(self):
        got = self.call(routes.evidence_get, cid=str(GAME))
        self.assertFalse(got["weeks"][-1]["gap"])
        self.assertTrue(1 < got["turnaround"] < 6)
        self.assertEqual(len(got["weeks"]), 10)


class Outcomes(Desk):
    def test_paste_tie_and_count(self):
        self.call(routes.outcomes_put, {"paste": "GELO 2: Think critically about rules\n- Write clearly for a reader"}, cid=str(GAME))
        rows = self.call(routes.outcomes_get, cid=str(GAME))["rows"]
        self.assertEqual({r["code"] for r in rows}, {"GELO 2", ""})
        gelo = next(r for r in rows if r["code"])
        self.assertIsNone(gelo["percent"])
        a = self.named(GAME, "Project 1")
        got = self.call(routes.outcomes_put, {"id": gelo["id"], "assignments": [a["id"]]}, cid=str(GAME))["rows"]
        r = next(r for r in got if r["code"])
        self.assertEqual(r["assessed"], 15)
        table = [s["score"] for s in self.snap(GAME)["subs"] if s["a"] == a["id"] and s["score"] is not None]
        self.assertEqual(r["met"], sum(1 for s in table if s >= 70))
        text = outcomes.to_csv(self.snap(GAME), got)
        for p in self.snap(GAME)["students"].values():
            self.assertNotIn(p["name"], text)


class Publisher(Desk):
    def test_mismatches_are_listed_on_canvass_scale_and_copied(self):
        snap = self.snap(FOUND)
        a = self.named(FOUND, "MyLab Chapter 6")
        rows = ["Course report,,", "Last name,First name,Email,Chapter 6 (%)"]
        zeros = [s["u"] for s in snap["subs"] if s["a"] == a["id"] and s["score"] == 0]
        for uid, p in snap["students"].items():
            last, first = p["sortable"].split(", ")
            held = next(s["score"] for s in snap["subs"] if s["a"] == a["id"] and s["u"] == uid)
            rows.append(f"{last},{first},{p['login']}@school.edu,{80 if uid in zeros else round(100 * held / 30, 4)}")
        rows.append("Nobody,Known,nk@school.edu,50")
        text = "\n".join(rows)
        got = self.call(routes.publisher_compare, {"text": text}, cid=str(FOUND))
        self.assertEqual(got["columns"][0]["assignment_id"], a["id"])
        self.assertTrue(got["columns"][0]["percent"])
        self.assertEqual({r["user_id"] for r in got["rows"]}, set(zeros))
        self.assertEqual({r["publisher"] for r in got["rows"]}, {24.0})
        self.assertEqual(got["lost"], ["Known Nobody"])
        send = [{"assignment_id": r["assignment_id"], "user_id": r["user_id"], "score": r["publisher"], "canvas": r["canvas"]}
                for r in got["rows"]]
        self.held(FOUND, a["id"], zeros[0]).update(score=12.0, entered_score=12.0)   # somebody else fixed one
        out = self.call(routes.publisher_apply, {"rows": send}, cid=str(FOUND))
        self.assertEqual(out["done"], 2)
        self.assertEqual(len(out["skipped"]), 1)
        self.assertEqual(self.held(FOUND, a["id"], zeros[0])["score"], 12)
        self.assertEqual(self.held(FOUND, a["id"], zeros[1])["score"], 24)

    def test_chapter_3_is_never_chapter_4(self):
        work = [{"id": "1", "name": "MyLab Chapter 3"}, {"id": "2", "name": "MyLab Chapter 4"}]
        self.assertEqual(publisher.match_columns(["Name", "Chapter 4 Lab", "Overall score"], work), {1: "2"})

    def test_two_students_with_one_name_match_neither(self):
        same = {"sis": "", "login": "", "name": "Ann Able", "sortable": "Able, Ann"}
        table = {"headers": ["Name", "x"], "rows": [["Ann Able", "1"]]}
        found, lost = publisher.match_people(table, {"1": same, "2": same})
        self.assertEqual((found, lost), ({}, ["Ann Able"]))

    def test_a_file_that_is_not_a_gradebook(self):
        with self.assertRaises(HTTPError):
            self.call(routes.publisher_compare, {"text": "hello\nthere"}, cid=str(FOUND))


class Questions(Desk):
    def test_a_question_most_people_missed_is_flagged(self):
        a = self.named(GAME, "Quiz 1")
        got = self.call(routes.quiz_questions, cid=str(GAME), qid=a["quiz"])
        self.assertIn("feedback loops", got["questions"][0]["text"])
        self.assertIn("Check the key", got["questions"][0]["note"])
        self.assertEqual(questions.review({})["questions"], [])


class Ready(Desk):
    def test_what_a_course_copy_leaves_behind(self):
        got = self.call(routes.ready_, cid=str(NEXT))
        bad = {c["key"] for c in got["checks"] if c["level"] == "bad"}
        self.assertLessEqual({"stale", "outside", "quizzes", "modules"}, bad)
        self.assertEqual(self.call(routes.ready_last, cid=str(NEXT))["course_id"], str(NEXT))

    def test_a_running_course_is_mostly_fine(self):
        got = self.call(routes.ready_, cid=str(GAME))
        self.assertFalse([c for c in got["checks"] if c["level"] == "bad"], [c for c in got["checks"] if c["level"] == "bad"])


class Announce(Desk):
    def test_one_announcement_in_two_courses(self):
        body = {"title": "Office closed", "text": "No class Monday.\n- Read chapter 2\n- See https://a.example/x?a=1&b=2.\n\n<b>Bye</b>",
                "course_ids": [str(GAME), str(MODEL)]}
        got = self.call(routes.announce, body)
        self.assertEqual(len(got["done"]), 2)
        t = [t for t in self.back.world.courses[GAME]["topics"].values() if t["title"] == "Office closed"][0]
        self.assertTrue(t["is_announcement"])
        self.assertIn("&lt;b&gt;Bye", t["message"])
        self.assertIn('<a href="https://a.example/x?a=1&amp;b=2">', t["message"])
        self.assertIn("<ul><li>Read chapter 2</li>", t["message"])

    def test_a_past_time_and_a_strange_course_are_refused(self):
        for more in ({"later": "2020-01-01T00:00:00Z"}, {"course_ids": ["12"]}, {"text": ""}):
            with self.assertRaises(HTTPError):
                self.call(routes.announce, {"title": "x", "text": "y", "course_ids": [str(GAME)], **more})


class Books(Desk):
    def test_the_later_change_stands_and_a_removal_stays_removed(self):
        a = {"1": {"t": "old", "updated": "1"}, "2": {"deleted": True, "updated": "5"}}
        b = {"1": {"t": "new", "updated": "2"}, "2": {"t": "back", "updated": "3"}, "3": {"t": "x", "updated": "1"}}
        got = books.merge(a, b)
        self.assertEqual(got["1"]["t"], "new")
        self.assertTrue(got["2"]["deleted"])
        self.assertEqual(books.merge(b, a), got)

    def test_two_computers_share_a_book_through_canvas(self):
        cfg = practice_config(0, Path(self._tmp.name) / "second")
        cfg.audit_to_canvas = False
        cfg.client_factory = lambda: self.app.client
        from courseforge import server
        srv, other = server.build_server(cfg)
        self.app.cfg.state_to_canvas = True
        try:
            row = Book(self.app, "answers").put("", title="A", text="from one")
            Book(self.app, "answers").carry()
            Book(other, "answers").carry()
            self.assertEqual(Book(other, "answers").get(row["id"])["text"], "from one")
            Book(other, "answers").put(row["id"], text="from two")
            Book(other, "answers").carry()
            Book(self.app, "answers").carry()
            self.assertEqual(Book(self.app, "answers").get(row["id"])["text"], "from two")
            Book(self.app, "answers").drop(row["id"])
            Book(self.app, "answers").carry()
            Book(other, "answers").carry()
            self.assertIsNone(Book(other, "answers").get(row["id"]))
        finally:
            self.app.cfg.state_to_canvas = False
            srv.server_close()
            other.state_sync.close()

    def test_settings_refuse_nonsense(self):
        with self.assertRaises(HTTPError):
            self.call(routes.settings_put, {"grade_days": "soon"})
        self.assertEqual(self.call(routes.settings_put, {"grade_days": 5, "nope": 1})["grade_days"], 5)
        self.call(routes.settings_put, {"grade_days": 7})


class Locked(Desk):
    def test_with_writes_locked_nothing_goes_out(self):
        self.app.cfg.allow_canvas_writes = False
        try:
            before = len(self.back.world.writes)
            with self.assertRaises(Exception):
                self.call(routes.announce, {"title": "x", "text": "y", "course_ids": [str(GAME)]})
            self.assertEqual(len(self.back.world.writes), before)
        finally:
            self.app.cfg.allow_canvas_writes = True


class TheRestOfTheStudio(Desk):
    """The older screens' own reads, on the practice college."""

    def test_the_build_area_answers(self):
        # It called the module gate without the course's modules, so it failed for every course.
        from courseforge.content import routes as build
        got = self.call(build.state, cid=str(GAME))
        self.assertEqual(got["course_id"], str(GAME))
        self.assertIn("pages", got["state"])

    def test_the_menu_can_open_every_link_the_desk_hands_out(self):
        web = Path(routes.__file__).resolve().parents[1] / "web" / "js"
        text = "".join((web / f).read_text(encoding="utf-8") for f in ("desk.js", "deskcourse.js", "core.js"))
        day = self.call(routes.today_)
        links = {i["href"] for i in day["items"]} | {r["href"] for r in self.call(routes.jump)["rows"]}
        self.assertGreater(len(links), 20)
        for href in links:
            parts = href.removeprefix("#/").split("/")
            if parts[0] != "c":
                self.assertTrue(f"id: '{parts[0]}'" in text or f"parts[0] === '{parts[0]}'" in text, href)
            elif len(parts) > 2 and parts[2] != "a":
                self.assertIn(f"screen('{parts[2]}'", text, href)

    def test_a_second_practice_college_leaves_the_first_one_alone(self):
        import contextlib
        import io
        import socket
        import tempfile
        from unittest import mock

        from courseforge.practice import run
        with tempfile.TemporaryDirectory() as tmp, socket.socket() as busy, \
                mock.patch.object(run.tempfile, "gettempdir", return_value=tmp):
            busy.bind(("127.0.0.1", 0))
            busy.listen()
            port = busy.getsockname()[1]
            kept = Path(run.practice_config(port).data_dir) / "kept.txt"
            kept.parent.mkdir()
            kept.write_text("x", encoding="utf-8")
            with contextlib.redirect_stdout(io.StringIO()) as said:
                self.assertEqual(run.serve(port), 1)
            self.assertTrue(kept.exists())
            self.assertIn("already open", said.getvalue())

    def test_practice_never_leaves_the_computer(self):
        import socket
        real, tried = socket.create_connection, []
        socket.create_connection = lambda *a, **_k: tried.append(a) or (_ for _ in ()).throw(OSError("no"))
        try:
            sweep.run(self.app)
            self.app.courses(True)
        finally:
            socket.create_connection = real
        self.assertEqual(tried, [])


if __name__ == "__main__":
    unittest.main()
