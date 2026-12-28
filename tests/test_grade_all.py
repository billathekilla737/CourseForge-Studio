"""Grade all: one run across a course's open work, one queue, one push.

Asked for before finals 2026: "combine all of the ungraded assignments and
resubmissions into one large batch run at once, and then perform a manual
review of that batch run." The choices made with the instructor:

* work nobody turned in is left alone (no zeros are drafted);
* the plan lists what would run and every row can be unticked first;
* publisher and other external-tool assignments are skipped;
* review happens in one queue across assignments, and only approved grades
  are pushed, in one push with one confirmation.
"""
from __future__ import annotations

import shutil
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

from courseforge import confirm, gradeall, grader, latepolicy
from tests.test_grade_review import bare_app

RUBRIC = [{"id": "c1", "label": "Form", "points": 10.0, "ratings": []},
          {"id": "c2", "label": "Finish", "points": 10.0, "ratings": []}]


def local(minutes_ago: int) -> str:
    """A timestamp as this machine writes one: local, no zone."""
    return (datetime.now() - timedelta(minutes=minutes_ago)).isoformat(timespec="seconds")


def utc(minutes_ago: int) -> str:
    """A timestamp as Canvas writes one."""
    from datetime import timezone
    when = datetime.now(timezone.utc) - timedelta(minutes=minutes_ago)
    return when.strftime("%Y-%m-%dT%H:%M:%SZ")


def info(uid, status="submitted", submitted=30, **canvas):
    return {"user_id": uid, "name": f"Student {uid}", "status": status,
            "submitted_at": utc(submitted) if submitted is not None else None, **canvas}


def scored(uid, total=16, source="claude", graded=10, **extra):
    a = round(total / 2, 2)
    entry = {"user_id": uid, "source": source, "scores": {"c1": a, "c2": total - a},
             "total": total, "comment": "Clean edges; the bevel on the lid is missing.",
             **extra}
    if graded is not None:
        entry["graded_at"] = local(graded)
    return entry


ROWS = [
    {"id": 10, "name": "Lab 2", "due_at": "2026-11-20T05:59:00Z", "graded": False,
     "waiting": 3, "resubmitted": 1, "submission_types": ["online_upload"], "has_rubric": True},
    {"id": 11, "name": "Lab 1", "due_at": "2026-11-10T05:59:00Z", "graded": False,
     "waiting": 2, "resubmitted": 0, "submission_types": ["online_upload"]},
    {"id": 12, "name": "XL3G Grader", "due_at": "2026-11-15T05:59:00Z", "graded": False,
     "waiting": 5, "resubmitted": 0, "submission_types": ["external_tool"]},
    {"id": 13, "name": "Lab 3", "due_at": None, "graded": True,
     "waiting": 0, "resubmitted": 0, "submission_types": ["online_upload"]},
    {"id": 14, "name": "Lab 4", "due_at": None, "graded": False,
     "waiting": 0, "resubmitted": 0, "submission_types": ["online_upload"]},
]


class ThePlan(unittest.TestCase):
    def test_open_work_is_listed_oldest_first(self):
        out = gradeall.plan_rows(ROWS)
        self.assertEqual([a["id"] for a in out["assignments"]], ["11", "10"])
        self.assertEqual(out["fresh"], 5)
        self.assertEqual(out["resubmitted"], 1)

    def test_a_publisher_tool_is_skipped_and_says_why(self):
        out = gradeall.plan_rows(ROWS)
        self.assertEqual([a["id"] for a in out["skipped"]], ["12"])
        self.assertIn("external tool", out["skipped"][0]["skip"])

    def test_finished_or_empty_assignments_are_not_listed(self):
        ids = {a["id"] for a in gradeall.plan_rows(ROWS)["assignments"]}
        self.assertNotIn("13", ids)
        self.assertNotIn("14", ids)


class WhoIsGraded(unittest.TestCase):
    def draft(self, **students):
        return {"rubric": RUBRIC, "points_possible": 20, "students": students}

    def test_nothing_turned_in_is_left_alone(self):
        grade, ready = gradeall.targets({"1": info("1", status="unsubmitted", submitted=None)},
                                        self.draft())
        self.assertEqual((grade, ready), ([], []))

    def test_new_work_with_no_draft_is_graded(self):
        grade, ready = gradeall.targets({"1": info("1")}, self.draft())
        self.assertEqual((grade, ready), (["1"], []))

    def test_a_draft_made_after_the_hand_in_is_reviewed_not_regraded(self):
        grade, ready = gradeall.targets({"1": info("1", submitted=30)},
                                        self.draft(**{"1": scored("1", graded=10)}))
        self.assertEqual((grade, ready), ([], ["1"]))

    def test_a_draft_older_than_the_hand_in_is_graded_again(self):
        grade, ready = gradeall.targets({"1": info("1", submitted=5)},
                                        self.draft(**{"1": scored("1", graded=60)}))
        self.assertEqual((grade, ready), (["1"], []))

    def test_a_resubmission_over_a_canvas_score_is_graded(self):
        extracted = {"1": info("1", submitted=5, canvas_score=0, canvas_grade_matches=False,
                               canvas_posted_at=utc(100))}
        draft = self.draft(**{"1": scored("1", total=0, source="canvas", graded=None,
                                          synced_score=0)})
        self.assertEqual(gradeall.targets(extracted, draft), (["1"], []))

    def test_the_earlier_attempts_pushed_grade_is_not_this_attempts(self):
        # Graded here, pushed, then handed in again. The draft is still the
        # earlier grade, the same score Canvas holds.
        extracted = {"1": info("1", submitted=5, canvas_score=12, canvas_grade_matches=False)}
        draft = self.draft(**{"1": scored("1", total=12, graded=60, synced_score=12,
                                          edited_at=local(1))})
        self.assertEqual(gradeall.targets(extracted, draft), (["1"], []))

    def test_a_hand_edit_after_the_hand_in_is_kept(self):
        grade, ready = gradeall.targets(
            {"1": info("1", submitted=30)},
            self.draft(**{"1": scored("1", source="human", graded=60, edited_at=local(5))}))
        self.assertEqual((grade, ready), ([], ["1"]))

    def test_a_skip_or_a_failure_is_tried_again(self):
        skip = {"user_id": "1", "source": "auto-skip", "total": None, "scores": {},
                "graded_at": local(5)}
        bad = {"user_id": "2", "source": "error", "total": None, "scores": {},
               "graded_at": local(5)}
        grade, ready = gradeall.targets({"1": info("1"), "2": info("2")},
                                        self.draft(**{"1": skip, "2": bad}))
        self.assertEqual((grade, ready), (["1", "2"], []))


class FakeApp:
    """Only what gradeall.run touches, over a real Store."""

    def __init__(self, root: Path, rows):
        self._real = bare_app(root)
        self.store, self.cfg = self._real.store, self._real.cfg
        self.client, self.me_id = None, "99"
        self.rows = rows

    def assignments(self, course_id):
        return self.rows

    def course_late_policy(self, course_id):
        return {}

    def apply_late_instructions(self, course_id, assignment_id, text):
        self.waivers = getattr(self, "waivers", []) + [(str(assignment_id), text)]
        return 0


class TheRun(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.app = FakeApp(self.tmp, ROWS)
        store = self.app.store
        # Lab 1: one new hand-in, one already drafted, one missing.
        store.save_extracted("1", "11", {"1": info("1"), "2": info("2"),
                                         "3": info("3", status="unsubmitted", submitted=None)})
        store.save_draft("1", "11", {"rubric": RUBRIC, "points_possible": 20,
                                     "students": {"2": scored("2", graded=10)}})
        # Lab 2: one new hand-in.
        store.save_extracted("1", "10", {"5": info("5")})
        store.save_draft("1", "10", {"rubric": RUBRIC, "points_possible": 20, "students": {}})
        self.graded: list[tuple] = []

    def fake_grade(self, cfg, store, course_id, assignment_id, only=None, progress=None,
                   late_policy=None, addressed=None):
        self.graded.append((assignment_id, list(only), addressed))
        for uid in only:
            store.put_student(course_id, assignment_id, uid,
                              scored(uid, graded=0), keep_human=False)
        return store.draft(course_id, assignment_id)

    def run_it(self, ids, log=None):
        with mock.patch.object(grader, "sync_assignment", return_value={}) as sync, \
                mock.patch.object(grader, "grade_assignment", side_effect=self.fake_grade):
            out = gradeall.run(self.app, "1", ids, log)
        self.syncs = sync.call_args_list
        return out

    def test_only_open_work_is_graded_and_nobody_is_treated_as_picked(self):
        out = self.run_it(["11", "10"])
        self.assertEqual(self.graded, [("11", ["1"], False), ("10", ["5"], False)])
        self.assertEqual(out["graded"], 2)
        self.assertEqual(out["ready"], 1)

    def test_the_queue_holds_the_graded_and_the_already_drafted(self):
        self.run_it(["11", "10"])
        q = gradeall.queue(self.app, "1")
        lab1 = next(a for a in q["assignments"] if a["id"] == "11")
        self.assertEqual(sorted(r["user_id"] for r in lab1["students"]), ["1", "2"])
        self.assertTrue(all(r["state"] == "review" for r in lab1["students"]))
        self.assertEqual(q["counts"]["review"], 3)

    def test_a_publisher_tool_cannot_be_sent(self):
        with self.assertRaises(gradeall.Refused):
            self.run_it(["12"])

    def test_the_sync_never_stops_to_ask_about_big_downloads(self):
        self.run_it(["10"])
        self.assertEqual(self.syncs[0].kwargs.get("large"), "skip")

    def test_one_assignment_failing_does_not_sink_the_rest(self):
        def sync(cfg, client, store, course_id, aid, progress, me_id=None, large=None):
            if aid == "11":
                raise RuntimeError("Canvas said 500")
            return {}
        with mock.patch.object(grader, "sync_assignment", side_effect=sync), \
                mock.patch.object(grader, "grade_assignment", side_effect=self.fake_grade):
            out = gradeall.run(self.app, "1", ["11", "10"])
        self.assertEqual([g[0] for g in self.graded], ["10"])
        self.assertIn("Lab 1", out["failed"])

    def test_stop_before_grading_grades_nobody(self):
        class Sink:
            stopped = True

            def __call__(self, *a, **k):
                pass
        with self.assertRaises(grader.JobStopped):
            self.run_it(["11"], Sink())
        self.assertEqual(self.graded, [])


class TheBlenderPassRunsToo(unittest.TestCase):
    """Reported: every .blend in a Grade all run reached the grader as
    "could not be opened", because the Blender pass was a separate button
    that Grade all never pressed."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.app = FakeApp(self.tmp, ROWS)
        store = self.app.store
        adir = store.assignment_dir("1", "10")
        self.blend = adir / "files" / "lantern.blend"
        self.blend.parent.mkdir(parents=True, exist_ok=True)
        self.blend.write_bytes(b"BLENDER")
        part = {"label": "lantern.blend", "path": str(self.blend)}
        store.save_extracted("1", "10", {"5": {**info("5"), "parts": [part]},
                                         "6": {**info("6"), "parts": []}})
        store.save_draft("1", "10", {"rubric": RUBRIC, "points_possible": 20, "students": {}})
        self.graded = []

    def run_with(self, find, process=None):
        def grade(cfg, store, course_id, aid, only=None, **_k):
            self.graded.append(list(only))
        with mock.patch.object(grader, "sync_assignment", return_value={}), \
                mock.patch.object(grader, "grade_assignment", side_effect=grade), \
                mock.patch.object(gradeall.blender, "find_blender", side_effect=find), \
                mock.patch.object(gradeall.blender, "process_assignment",
                                  side_effect=process or (lambda *a, **k: {"failed": 0})) as proc:
            gradeall.run(self.app, "1", ["10"])
        return proc

    def test_the_open_blend_students_are_read_before_grading(self):
        proc = self.run_with(lambda *_a: "/usr/bin/blender")
        self.assertEqual(proc.call_args.kwargs["only"], ["5"])
        self.assertEqual(self.graded, [["5", "6"]])

    def test_no_blender_is_said_and_grading_goes_ahead(self):
        def missing(*_a):
            raise gradeall.blender.BlenderMissing()
        proc = self.run_with(missing)
        proc.assert_not_called()
        self.assertEqual(self.graded, [["5", "6"]])
        lab = gradeall.queue(self.app, "1")["assignments"][0]
        self.assertTrue(lab["blender"]["missing"])

    def test_a_draft_made_before_the_blend_was_read_is_graded_again(self):
        adir = self.app.store.assignment_dir("1", "10")
        early = scored("5", graded=60)                      # graded an hour ago
        self.app.store.save_draft("1", "10", {"rubric": RUBRIC, "points_possible": 20,
                                              "students": {"5": early}})
        self.app.store.save_extracted("1", "10", {"5": {**info("5", submitted=120),
                                                        "parts": [{"path": str(self.blend)}]}})
        stats = gradeall.blender.result_dir(adir, "5", "lantern") / "stats.json"
        stats.parent.mkdir(parents=True, exist_ok=True)
        stats.write_text("{}")                              # read just now
        grade, ready = gradeall.targets(self.app.store.extracted("1", "10"),
                                        self.app.store.draft("1", "10"), adir)
        self.assertEqual((grade, ready), (["5"], []))

    def test_a_hand_edited_grade_is_kept_even_so(self):
        adir = self.app.store.assignment_dir("1", "10")
        mine = scored("5", source="human", graded=60, edited_at=local(30))
        self.app.store.save_draft("1", "10", {"rubric": RUBRIC, "points_possible": 20,
                                              "students": {"5": mine}})
        self.app.store.save_extracted("1", "10", {"5": {**info("5", submitted=120),
                                                        "parts": [{"path": str(self.blend)}]}})
        stats = gradeall.blender.result_dir(adir, "5", "lantern") / "stats.json"
        stats.parent.mkdir(parents=True, exist_ok=True)
        stats.write_text("{}")
        self.assertEqual(gradeall.targets(self.app.store.extracted("1", "10"),
                                          self.app.store.draft("1", "10"), adir), ([], ["5"]))


class InstructionsBeforeTheRun(unittest.TestCase):
    """Typed in the plan, read for every ticked assignment, and kept where an
    assignment's own instructions live so a later re-grade, the late waiver
    and the repricing on open all see them."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.app = FakeApp(self.tmp, ROWS)
        store = self.app.store
        for aid in ("10", "11"):
            store.save_extracted("1", aid, {})
            store.save_draft("1", aid, {"rubric": RUBRIC, "points_possible": 20, "students": {}})
        store.save_instructions("1", "11", "Lab 1 only: the bevel is optional.")
        self.prompts = []

    def run_it(self, ids, text):
        def grade(cfg, store, course_id, aid, only=None, **_k):
            self.prompts.append((aid, store.instructions(course_id, aid)))
        with mock.patch.object(grader, "sync_assignment", return_value={}), \
                mock.patch.object(grader, "grade_assignment", side_effect=grade):
            return gradeall.run(self.app, "1", ids, None, text)

    def test_the_text_joins_each_ticked_assignments_own(self):
        self.run_it(["10", "11"], "Don't take off for file names.")
        lab1 = self.app.store.instructions("1", "11")
        self.assertTrue(lab1.startswith("Lab 1 only: the bevel is optional."))
        self.assertIn("Don't take off for file names.", lab1)
        self.assertEqual(gradeall.split_instructions(lab1),
                         ("Lab 1 only: the bevel is optional.", "Don't take off for file names."))
        self.assertEqual(gradeall.split_instructions(self.app.store.instructions("1", "10")),
                         ("", "Don't take off for file names."))

    def test_an_unticked_assignment_is_not_touched(self):
        self.run_it(["10"], "Be lenient on the write-up.")
        self.assertEqual(self.app.store.instructions("1", "11"),
                         "Lab 1 only: the bevel is optional.")

    def test_the_late_waiver_follows_the_text(self):
        self.run_it(["10"], "Ignore late work.")
        self.assertEqual([w[0] for w in self.app.waivers], ["10"])
        self.assertIn("Ignore late work.", self.app.waivers[0][1])

    def test_the_next_run_replaces_the_block_and_an_empty_box_removes_it(self):
        self.run_it(["11"], "First.")
        self.run_it(["11"], "Second.")
        text = self.app.store.instructions("1", "11")
        self.assertNotIn("First.", text)
        self.assertEqual(text.count(gradeall.BLOCK_BEGIN), 1)
        self.run_it(["11"], "")
        self.assertEqual(self.app.store.instructions("1", "11"),
                         "Lab 1 only: the bevel is optional.")

    def test_editing_an_assignments_notes_keeps_the_runs_block(self):
        self.run_it(["11"], "Don't take off for file names.")
        gradeall.set_notes(self.app, "1", "11", "Lab 1: the bevel counts after all.")
        self.assertEqual(gradeall.split_instructions(self.app.store.instructions("1", "11")),
                         ("Lab 1: the bevel counts after all.", "Don't take off for file names."))

    def test_the_text_is_in_place_before_grading(self):
        self.app.store.save_extracted("1", "10", {"5": info("5")})
        self.run_it(["10"], "Grade the .blend if the render is missing.")
        self.assertIn("Grade the .blend if the render is missing.", self.prompts[0][1])

    def test_the_queue_remembers_what_the_run_was_told(self):
        self.run_it(["10"], "Be lenient on the write-up.")
        self.assertEqual(gradeall.queue(self.app, "1")["instructions"],
                         "Be lenient on the write-up.")

    def test_no_instructions_given_leaves_the_blocks_alone(self):
        self.run_it(["11"], "Keep me.")
        self.run_it(["11"], None)
        self.assertIn("Keep me.", self.app.store.instructions("1", "11"))

    def test_the_marker_cannot_be_typed_in(self):
        with self.assertRaises(gradeall.Refused):
            self.run_it(["10"], gradeall.BLOCK_END)


class IgnoreLateGradesForTheRun(unittest.TestCase):
    """Asked: can the instructions make the run ignore late grades? Through
    the real App, not a stand-in: the waiver lands on students drafted before
    the run as well as on the ones it grades."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.app = bare_app(self.tmp)
        store = self.app.store
        late = {**info("5"), "late": True, "seconds_late": 2 * 86400}
        store.save_extracted("1", "10", {"5": late})
        store.save_draft("1", "10", {"rubric": RUBRIC, "points_possible": 20, "students": {
            "5": scored("5", total=18, late_penalty={
                "applied": True, "points": 3.6, "percent": 20, "days": 2,
                "summary": "2 days late at 10% per day"}, final_total=14)}})

    def entry(self):
        return self.app.store.draft("1", "10")["students"]["5"]

    def test_ignore_late_grades_lifts_a_penalty_already_drafted(self):
        gradeall.set_run_instructions(self.app, "1", ["10"], "Ignore late grades.")
        penalty = self.entry()["late_penalty"]
        self.assertFalse(penalty["applied"])
        self.assertTrue(penalty["waived"])
        self.assertEqual(penalty["points"], 0)

    def test_a_rerun_with_the_same_words_still_lifts_it(self):
        """Reported December 2026: "Do not take off any points for submissions
        being late." An older build did not read it as a waiver, so the first
        run left a late zero (earned 72, late -72). The rerun on a build that
        did read it saved the same words and skipped the waiver."""
        said = "Do not take off any points for submissions being late."
        self.app.store.save_instructions("1", "10", gradeall.merge_instructions("", said))
        gradeall.set_run_instructions(self.app, "1", ["10"], said)
        penalty = self.entry()["late_penalty"]
        self.assertFalse(penalty["applied"])
        self.assertEqual(penalty["points"], 0)

    def test_the_queue_then_shows_the_full_score(self):
        gradeall.set_run_instructions(self.app, "1", ["10"], "Ignore late grades.")
        gradeall.save(self.app.store, "1", {"order": ["10"], "assignments": {
            "10": {"id": "10", "name": "Lab 2", "students": ["5"]}}})
        row = gradeall.queue(self.app, "1")["assignments"][0]["students"][0]
        self.assertEqual(row["score"], 18)
        self.assertIsNone(row["late_points"])

    def test_the_grader_is_told_for_the_students_it_grades(self):
        gradeall.set_run_instructions(self.app, "1", ["10"], "Don't take points off for late work.")
        text = self.app.store.instructions("1", "10")
        synced = [{**c, "detail": ""} for c in RUBRIC]   # the shape a sync writes
        prompt = grader.build_prompt({"name": "Lab 2", "points_possible": 20}, synced,
                                     {**info("5"), "late": True}, text, "S-001")
        self.assertIn("penalty waived by the instructor", prompt)


class ClaudeReadsTheLatePart(unittest.TestCase):
    """Asked for after a phrase list missed "Do not take off any points for
    submissions being late." Claude reads the run's instructions once, before
    the run, from the instructor's words alone; its reading is what applies."""

    ROSTER = [{"id": 7, "name": "Ellis Ford", "sortable_name": "Ford, Ellis"},
              {"id": 8, "name": "Jane Doe", "sortable_name": "Doe, Jane"}]

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.canvas = mock.Mock(students=mock.Mock(return_value=self.ROSTER))
        self.app = bare_app(self.tmp, self.canvas)
        self.app.cfg.pseudonymize = True
        store = self.app.store
        store.save_students("1", self.ROSTER)
        late = lambda uid, name: {**info(uid), "name": name, "late": True,  # noqa: E731
                                  "seconds_late": 2 * 86400}
        store.save_extracted("1", "10", {"7": late("7", "Ellis Ford"), "8": late("8", "Jane Doe")})
        penalty = {"applied": True, "points": 72, "summary": "late work is not accepted"}
        store.save_draft("1", "10", {"rubric": RUBRIC, "points_possible": 20, "students": {
            "7": scored("7", total=18, late_penalty=dict(penalty)),
            "8": scored("8", total=18, late_penalty=dict(penalty))}})
        self.sent = []

    def claude(self, answer):
        def run(prompt, **_k):
            self.sent.append(prompt)
            return type("R", (), {"data": answer, "text": ""})()
        return mock.patch.object(gradeall.llm, "run", side_effect=run)

    def penalty(self, uid):
        return self.app.store.draft("1", "10")["students"][uid]["late_penalty"]

    def apply(self, text, answer):
        with self.claude(answer):
            reading = gradeall.read_instructions(self.app, "1", text)
        gradeall.set_run_instructions(self.app, "1", ["10"], text, reading)
        return reading

    def test_wording_no_phrase_rule_knows_is_still_understood(self):
        text = "Late stuff is fine this once, full marks either way."
        self.assertFalse(latepolicy.waives_everyone(text))
        reading = self.apply(text, {"late": "all", "students": [], "why": "late stuff is fine"})
        self.assertEqual(reading["summary"], "Late penalty: waived for every assignment in this run.")
        self.assertFalse(self.penalty("7")["applied"])
        self.assertFalse(self.penalty("8")["applied"])

    def test_claude_saying_no_stands_even_where_a_phrase_would_match(self):
        text = "Ignore late grades from the snow day only if they emailed me first."
        self.apply(text, {"late": "none", "students": [], "why": "conditional"})
        self.assertTrue(self.penalty("7")["applied"])

    def test_one_named_student_only(self):
        text = "Jane Doe had an extension, so nothing off for her being late."
        reading = self.apply(text, {"late": "some", "students": ["S-002"], "why": "S-002 had an extension"})
        self.assertEqual(reading["names"], ["Jane Doe"])
        self.assertIn("Jane Doe", reading["why"])
        self.assertTrue(self.penalty("7")["applied"])
        self.assertFalse(self.penalty("8")["applied"])

    def test_names_never_reach_claude(self):
        self.apply("Jane Doe had an extension.", {"late": "some", "students": ["S-002"], "why": ""})
        self.assertNotIn("Jane", self.sent[0])
        self.assertIn("S-002", self.sent[0])

    def test_it_is_asked_once_per_wording(self):
        with self.claude({"late": "all", "students": [], "why": "x"}):
            gradeall.read_instructions(self.app, "1", "Ignore late grades.")
            gradeall.read_instructions(self.app, "1", "Ignore late grades.")
        self.assertEqual(len(self.sent), 1)

    def test_no_claude_falls_back_to_the_phrase_rules_and_says_so(self):
        with mock.patch.object(gradeall.llm, "run", side_effect=RuntimeError("timed out")):
            reading = gradeall.read_instructions(
                self.app, "1", "Do not take off any points for submissions being late.")
        self.assertEqual(reading["source"], "phrases")
        self.assertEqual(reading["scope"], "all")
        self.assertIn("could not read", reading["summary"])
        gradeall.set_run_instructions(self.app, "1", ["10"],
                                      "Do not take off any points for submissions being late.",
                                      reading)
        self.assertFalse(self.penalty("7")["applied"])

    def test_the_first_class_list_is_kept(self):
        self.app.store.save_students("1", [])
        self.test_names_never_reach_claude()
        self.assertEqual(self.app.store.students("1"), self.ROSTER)

    def test_nothing_is_sent_until_canvas_says_who_is_in_the_class(self):
        """Somebody may have enrolled since the list here was saved."""
        self.canvas.students.side_effect = OSError("timed out")
        answer = {"late": "none", "students": [], "why": "x"}
        with self.claude(answer):
            reading = gradeall.read_instructions(self.app, "1", "Ignore late grades.")
            self.assertEqual(self.sent, [])
            self.assertEqual((reading["source"], reading["scope"]), ("phrases", "all"))
            self.assertIn("the instructions were not sent: timed out", reading["summary"])
            self.canvas.students.side_effect = None
            self.assertEqual(gradeall.read_instructions(self.app, "1", "Ignore late grades.")["source"],
                             "claude")
        self.assertEqual(len(self.sent), 1)

    def test_editing_the_words_on_the_assignment_drops_the_reading(self):
        self.apply("Late stuff is fine this once.", {"late": "all", "students": [], "why": ""})
        text = self.app.store.instructions("1", "10")
        edited = text.replace("Late stuff is fine this once.", "Grade the .blend first.")
        self.assertEqual(latepolicy.waiver(edited, {"name": "Ellis Ford"}), "")
        self.assertIn("waived", latepolicy.waiver(text, {"name": "Ellis Ford"}))

    def test_the_run_writes_the_reading_the_page_showed(self):
        app = FakeApp(self.tmp, ROWS)
        app.store, app.cfg, app.client = self.app.store, self.app.cfg, self.canvas
        with self.claude({"late": "all", "students": [], "why": "x"}):
            gradeall.read_instructions(app, "1", "Late stuff is fine.")
        with mock.patch.object(grader, "sync_assignment", return_value={}), \
                mock.patch.object(grader, "grade_assignment", return_value={}), \
                mock.patch.object(gradeall.llm, "run", side_effect=AssertionError("asked twice")):
            gradeall.run(app, "1", ["10"], None, "Late stuff is fine.")
        self.assertIn("read by Claude: waived for everyone", app.store.instructions("1", "10"))
        self.assertEqual(gradeall.queue(app, "1")["reading"]["scope"], "all")


class RecordingCanvas:
    def __init__(self):
        self.grades: list[tuple] = []

    def post_grade(self, course_id, assignment_id, user_id, score=None, comment=None,
                   rubric=None):
        self.grades.append((str(assignment_id), str(user_id), score))
        return {"score": score, "entered_score": score, "workflow_state": "graded"}

    def __getattr__(self, name):
        raise RuntimeError(f"{name} is not part of this test")


class OnePush(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.canvas = RecordingCanvas()
        self.app = bare_app(self.tmp, self.canvas)
        self.app.cfg.base_url = "https://canvas.example"
        store = self.app.store
        for aid, people in (("10", {"5": 18, "6": 14}), ("11", {"1": 16})):
            store.save_extracted("1", aid, {u: info(u) for u in people})
            store.save_draft("1", aid, {"rubric": RUBRIC, "points_possible": 20,
                                        "students": {u: scored(u, total=t)
                                                     for u, t in people.items()}})
            store.write(store.assignment_dir("1", aid) / "assignment.json",
                        {"id": int(aid), "name": f"Lab {aid}", "points_possible": 20})
        gradeall.save(store, "1", {"order": ["10", "11"], "assignments": {
            "10": {"id": "10", "name": "Lab 2", "students": ["5", "6"]},
            "11": {"id": "11", "name": "Lab 1", "students": ["1"]}}})

    def approve(self, aid, *uids):
        gradeall.approve(self.app, "1", [{"assignment_id": aid, "user_ids": list(uids)}])

    def test_nothing_unapproved_is_in_the_plan(self):
        self.approve("10", "5")
        plan = gradeall.push_all(self.app, "1", dry_run=True)
        self.assertEqual(plan["would_post"], 1)
        self.assertEqual([a["id"] for a in plan["assignments"]], ["10"])

    def test_one_confirmation_writes_every_assignment(self):
        self.approve("10", "5", "6")
        self.approve("11", "1")
        with self.assertRaises(confirm.ConfirmRequired) as asked:
            gradeall.push_all(self.app, "1", dry_run=False)
        self.assertEqual(self.canvas.grades, [])
        self.assertIn("3 grade(s) across 2 assignment(s)", asked.exception.summary)
        out = gradeall.push_all(self.app, "1", dry_run=False,
                                confirm_token=asked.exception.token)
        self.assertEqual(out["posted"], 3)
        self.assertEqual(sorted(self.canvas.grades),
                         [("10", "5", 18), ("10", "6", 14), ("11", "1", 16)])

    def test_a_grade_that_changed_since_it_was_shown_is_not_approved(self):
        rows = {r["user_id"]: r for a in gradeall.queue(self.app, "1")["assignments"]
                if a["id"] == "10" for r in a["students"]}
        seen = {u: {"score": r["score"], "comment": r["comment"]} for u, r in rows.items()}
        self.app.store.update_student("1", "10", "5", comment="Rewritten elsewhere.")
        out = gradeall.approve(self.app, "1", [
            {"assignment_id": "10", "user_ids": ["5", "6"], "seen": seen}])
        self.assertEqual([c["user_id"] for c in out["changed"]], ["5"])
        self.assertEqual(gradeall.approved_scope(self.app.store, "1"), {"10": ["6"]})

    def test_an_edit_after_the_confirmation_asks_again(self):
        self.approve("10", "5")
        with self.assertRaises(confirm.ConfirmRequired) as asked:
            gradeall.push_all(self.app, "1", dry_run=False)
        self.app.store.update_student("1", "10", "5", scores={"c1": 5, "c2": 5}, total=10)
        with self.assertRaises(confirm.ConfirmStale):
            gradeall.push_all(self.app, "1", dry_run=False,
                              confirm_token=asked.exception.token)
        self.assertEqual(self.canvas.grades, [])

    def test_last_names_sort_by_canvas_sortable_name(self):
        # A two-word surname sorts by its first word, not its last.
        self.app.store.save_students("1", [
            {"id": 5, "name": "Ana De La Cruz", "sortable_name": "De La Cruz, Ana"},
            {"id": 6, "name": "Ben Carter", "sortable_name": "Carter, Ben"}])
        self.app.store.save_extracted("1", "10", {"5": {**info("5"), "name": "Ana De La Cruz"},
                                                  "6": {**info("6"), "name": "Ben Carter"}})
        lab = next(a for a in gradeall.queue(self.app, "1")["assignments"] if a["id"] == "10")
        self.assertEqual([r["name"] for r in lab["students"]], ["Ben Carter", "Ana De La Cruz"])
        self.assertEqual(lab["students"][1]["sortable_name"], "De La Cruz, Ana")

    def test_a_pushed_grade_shows_as_on_canvas(self):
        self.approve("11", "1")
        with self.assertRaises(confirm.ConfirmRequired) as asked:
            gradeall.push_all(self.app, "1", dry_run=False)
        gradeall.push_all(self.app, "1", dry_run=False, confirm_token=asked.exception.token)
        lab1 = next(a for a in gradeall.queue(self.app, "1")["assignments"] if a["id"] == "11")
        self.assertEqual(lab1["students"][0]["state"], "on_canvas")

    def test_an_assignment_push_refuses_a_change_it_was_not_shown(self):
        self.approve("10", "5")
        plan = self.app.push("1", "10", dry_run=True, only=["5"], comment_mode="selected")
        payload = self.app.push_payload("1", "10", plan["would_post"], "selected", False, False)
        self.app.store.update_student("1", "10", "5", scores={"c1": 1, "c2": 1}, total=2)
        with self.assertRaises(confirm.ConfirmStale):
            self.app.push("1", "10", dry_run=False, only=["5"], comment_mode="selected",
                          preapproved=payload)
        self.assertEqual(self.canvas.grades, [])


WEB = Path(__file__).resolve().parents[1] / "courseforge" / "web"


class ThePageIsWired(unittest.TestCase):
    """No JavaScript runner here, so the joins between files are pinned."""

    def setUp(self):
        self.core = (WEB / "js" / "core.js").read_text(encoding="utf-8")
        self.grade = (WEB / "js" / "grade.js").read_text(encoding="utf-8")
        self.ga = (WEB / "js" / "gradeall.js").read_text(encoding="utf-8")
        self.html = (WEB / "index.html").read_text(encoding="utf-8")

    def test_the_queue_has_a_route_before_the_grade_page(self):
        queue = self.core.index("parts[2] === 'grade' && parts[3] === 'all'")
        page = self.core.index("parts[2] === 'grade') opened = openCourse")
        self.assertLess(queue, page)

    def test_a_student_link_opens_on_that_student(self):
        self.assertIn("student: parts[4] === 's'", self.core)
        self.assertIn("S.sel = focusedIndex(assignmentId);", self.grade)

    def test_the_button_is_on_the_grade_page(self):
        self.assertIn('id="pickerActions"', self.html)
        self.assertIn("paintGradeAllButton(courseId);", self.grade)

    def test_the_script_and_styles_load(self):
        self.assertIn('src="js/gradeall.js', self.html)
        self.assertIn('href="css/gradeall.css', self.html)
        self.assertLess(self.html.index('js/grade.js'), self.html.index('js/gradeall.js'))

    def test_grade_asks_before_it_starts(self):
        """Reported: pressing Grade started the run with no question asked.
        Grade now opens the ask; only Start grading starts anything."""
        pick = self.ga[self.ga.index("function paintPick("):self.ga.index("function paintAsk(")]
        ask = self.ga[self.ga.index("function paintAsk("):self.ga.index("function notesButton(")]
        self.assertIn("paintAsk(dialog, cid, plan, state)", pick)
        self.assertNotIn("startRun(", pick)
        self.assertIn('id="gaInstr"', ask)
        self.assertIn("const start = $('#gaStart');", ask)
        self.assertIn("start.onclick", ask)
        self.assertIn("startRun(cid, ids, n, chosen.length, text, state.regrade)", ask)

    def test_the_queue_can_be_sorted_and_remembers_it(self):
        for option in ("'last'", "'last-desc'", "'first'", "'grade-desc'", "'grade-asc'",
                       "'flagged'", "'late'"):
            self.assertIn("{ id: " + option, self.ga)
        self.assertIn('id="gaSort"', self.ga)
        self.assertIn(".sort(orderBy(S.ga.sort))", self.ga)
        self.assertIn("localStorage.setItem(SORT_KEY", self.ga)

    def test_start_waits_for_claudes_reading(self):
        ask = self.ga[self.ga.index("function paintAsk("):self.ga.index("function notesButton(")]
        self.assertIn('id="gaLate"', ask)
        self.assertIn("/read'", ask)
        self.assertIn("start.disabled = true", ask)

    def test_the_plan_sends_its_instructions(self):
        self.assertIn('id="gaInstr"', self.ga)
        self.assertIn("instructions: instructions || ''", self.ga)

    def test_the_run_is_stoppable_and_the_push_asks(self):
        self.assertIn("{ stoppable: true, autoClose:", self.ga)
        self.assertIn("runJobConfirmed('Pushing approved grades to Canvas'", self.ga)


class TheRunCanBeStopped(unittest.TestCase):
    def test_the_route_starts_a_cancellable_job(self):
        from courseforge import routing
        import courseforge.gradeall.routes  # noqa: F401  registers the routes
        started = {}

        class Jobs:
            def start(self, kind, fn, key="", cancellable=False):
                started.update(kind=kind, cancellable=cancellable)
                return "j1"

        class Handler:
            def _json(self, payload, status=200):
                started["reply"] = payload

        app = type("A", (), {"jobs": Jobs()})()
        url = type("U", (), {"path": "/api/courses/1/grade-all/run"})()
        self.assertTrue(routing.dispatch(app, Handler(), "POST", url, {},
                                         {"assignment_ids": ["10"]}))
        self.assertEqual(started["kind"], "grade-all")
        self.assertTrue(started["cancellable"])
        self.assertEqual(started["reply"], {"job": "j1"})


if __name__ == "__main__":
    unittest.main(verbosity=2)
