"""An extension must never shorten, lose or double a date without saying so."""
from __future__ import annotations

import json
import unittest

from courseforge import confirm, extend
from courseforge.canvas import CanvasClient, CanvasError
from courseforge.extendarea import routes
from courseforge.routing import HTTPError
from tests.test_extend_reads import SEP5, SEP8, SEP10, Base, assignment, run

SEP1 = "2026-09-02T04:59:00Z"


class Case(Base):
    def only(self, *rows):
        self.client.courses["1"]["assignments"] = list(rows)
        self.client.courses["2"]["assignments"] = []

    def plan(self, **kw):
        return run(routes.plan_, self.app, **kw)

    def move(self, plan, rows=None, **kw):
        keys = [routes._key(r) for r in (plan["rows"] if rows is None else rows)]
        with self.assertRaises(confirm.ConfirmRequired) as asked:
            run(routes.apply_, self.app, keys=keys, **kw)
        self.asked = asked.exception
        return run(routes.apply_, self.app, keys=keys, confirm=self.asked.token, **kw)


class WhatIsSent(Case):
    def test_an_update_sends_back_every_date_the_override_set(self):
        """Canvas drops a date a PUT leaves out, so the unlock date and the
        "no lock" have to go along with the new due date."""
        self.only({**assignment(10, "Essay", SEP5, overrides=[
            {"id": 9, "student_ids": [7], "title": "Extension: Jane Doe", "due_at": SEP8,
             "unlock_at": SEP1, "lock_at": None}]), "lock_at": SEP8})
        self.move(self.plan())
        dates = self.client.written[0][4]
        self.assertEqual(dates["unlock_at"], SEP1)
        self.assertIn("lock_at", dates)
        self.assertIsNone(dates["lock_at"])
        self.assertEqual(dates["due_at"], "2026-09-12T04:59:00Z")

    def test_a_null_date_reaches_canvas_as_a_field(self):
        client = CanvasClient("https://x", "t")
        sent = []
        client._form = lambda method, path, fields: sent.extend(fields) or {}
        client.update_override(1, 2, 3, dates={"due_at": SEP8, "lock_at": None})
        self.assertIn(("assignment_override[lock_at]", ""), sent)

    def test_the_confirmation_lists_every_row_and_the_lock(self):
        self.only(*[{**assignment(100 + n, f"Item {n}", SEP8), "lock_at": SEP8}
                    for n in range(20)])
        self.move(self.plan())
        lines = json.loads(self.asked.detail)
        self.assertEqual(len(lines), 20)
        self.assertTrue(all("(locks " in line["to"] for line in lines))

    def test_one_strange_failure_does_not_hide_the_dates_already_moved(self):
        self.only(assignment(10, "A", SEP8), assignment(11, "B", SEP8), assignment(12, "C", SEP8))
        real = self.client.create_override

        def flaky(cid, aid, *a, **kw):
            if str(aid) == "11":
                raise OSError("connection reset")
            return real(cid, aid, *a, **kw)
        self.client.create_override = flaky
        out = self.move(self.plan())
        self.assertEqual([r["title"] for r in out["applied"]], ["A", "C"])
        self.assertEqual([r["title"] for r in out["failed_writes"]], ["B"])

    def test_nothing_ticked_is_not_everything(self):
        for body in ({}, {"keys": []}):
            with self.assertRaises(HTTPError):
                run(routes.apply_, self.app, **body)
        with self.assertRaises(HTTPError):
            self.plan(scope="pick", course_ids=[])


class WhoseDate(Case):
    def test_a_group_date_is_measured_from(self):
        self.only(assignment(10, "Project", SEP5, overrides=[
            {"id": 4, "group_id": 55, "title": "Team 1", "due_at": SEP10}]))
        self.client.group_member_ids = lambda gid: ["7", "8"]
        row = self.plan()["rows"][0]
        self.assertEqual((row["from_due"], row["source"]), (SEP10, "their group's date"))

    def test_a_group_that_cannot_be_read_is_left_alone(self):
        self.only(assignment(10, "Project", SEP5, overrides=[
            {"id": 4, "group_id": 55, "title": "Team 1", "due_at": SEP10}]))

        def no(gid):
            raise CanvasError(403, "")
        self.client.group_member_ids = no
        out = self.plan()
        self.assertEqual(out["rows"], [])
        self.assertIn("Team 1", out["skipped"][0]["why"])

    def test_work_not_assigned_to_them_gets_no_date(self):
        """A new override would assign it to them."""
        self.only({**assignment(10, "Make-up", SEP8), "only_visible_to_overrides": True})
        out = self.plan()
        self.assertEqual(out["rows"], [])
        self.assertEqual(out["skipped"][0]["why"], "not assigned to them")


class WhatCouldNotBeRead(Case):
    def test_unread_overrides_leave_the_assignment_out_and_say_so(self):
        self.only(assignment(10, "Essay", SEP8))
        self.client.can_manage = False

        def no(cid, aid):
            raise CanvasError(500, "")
        self.client.assignment_overrides = no
        out = self.plan()
        self.assertEqual(out["rows"], [])
        self.assertIn("Essay", out["failed"][0]["course_label"])

    def test_a_failed_turned_in_check_is_said(self):
        self.only(assignment(10, "Essay", SEP8))

        def no(*a):
            raise CanvasError(500, "")
        self.client.submitted_pairs = no
        self.assertIn("already turned in", self.plan()["failed"][0]["error"])

    def test_courses_past_the_limit_are_counted(self):
        ids = ["1"] + [f"x{n}" for n in range(44)]
        for cid in ids[1:]:
            self.client.courses[cid] = {"roster": [], "assignments": []}
        out = self.plan(course_ids=ids)
        self.assertIn("5 more", out["failed"][0]["course_label"])


class TheSameAbsenceTwice(Case):
    def test_a_date_already_moved_for_it_is_marked(self):
        self.only(assignment(10, "Essay", SEP5), assignment(11, "Lab", SEP8))
        plan = self.plan(days=1)
        self.move(plan, days=1)
        # What Canvas holds now.
        self.client.courses["1"]["assignments"][1]["overrides"] = [
            {"id": 9, "student_ids": [7], "title": "Extension: Jane Doe",
             "due_at": plan["rows"][0]["to_due"]}]
        again = self.plan(days=1)["rows"][0]
        self.assertEqual(again["already_extended"]["days"], 1)
        # A different absence is a different extension.
        rows = [dict(again)]
        rows[0].pop("already_extended")
        from courseforge import audit
        extend.already_extended(rows, audit.read(self.app.course_dir("1")),
                                "2026-10-01", "2026-10-03")
        self.assertNotIn("already_extended", rows[0])


if __name__ == "__main__":
    unittest.main()
