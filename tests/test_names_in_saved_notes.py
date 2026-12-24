"""A student's name in what was saved while grading.

Reported December 2026: with `pseudonymize` on, the class summary and the
teaching read quoted saved rationales word for word, and the teaching read
listed saved flags the same way. One written before names came out of the
filenames in the grading prompt can say "Pat_Doe_essay.docx stops after two
paragraphs", and that line went to the model beside the student's tag.

Names come out on the way to the model. The draft keeps the words it has, and
what comes back is turned into names again before the instructor reads it.
"""
import re
import shutil
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from courseforge import grader, nicknames
from courseforge.attendance import book
from courseforge.claude_cli import ClaudeResult
from courseforge.config import Config
from courseforge.store import Store

PAT, SAM, ALEX = PEOPLE = [{"id": 7, "name": "Pat Doe"}, {"id": 8, "name": "Sam Roe"},
                           {"id": 9, "name": "Alex Poe"}]
KIM = {"id": 5, "name": "Kim Loe"}
NAMED = re.compile(r"(?<![a-z])(pat|sam|alex|kim|doe|roe|poe|loe)(?![a-z])", re.IGNORECASE)
BOTH = (grader.class_summary, grader.teaching_read)


class FakeClient:
    """Canvas with a typed answer from everyone who is enrolled."""

    def __init__(self, people):
        self.people = people

    def students(self, cid):
        return self.people

    def assignment(self, cid, aid):
        return {"id": aid, "name": "Reflection", "points_possible": 10,
                "submission_types": ["online_text_entry"],
                "rubric": [{"id": "c1", "description": "Content", "points": 10}]}

    def submissions(self, cid, aid, history=False):
        return [{"user_id": p["id"], "user": p, "workflow_state": "submitted", "attempt": 1,
                 "submitted_at": "2026-12-01T00:00:00Z", "body": f"<p>{p.get('wrote', 'Hello.')}</p>"}
                for p in self.people]


class Fixture(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.store = Store(self.tmp / "data")
        self.client = FakeClient(PEOPLE)
        self.cfg = Config()
        self.cfg.base_url = "https://canvas.example.edu"
        self.cfg.humanize = False
        patch = mock.patch.object(grader.browse, "refresh_quietly")
        patch.start()
        self.addCleanup(patch.stop)

    def sync(self, people):
        """The real sync, with these people enrolled. The first one saves the roster."""
        self.client.people = people
        grader.sync_assignment(self.cfg, self.client, self.store, 1, 2)

    def grade(self, people, rationale="{file} stops after two paragraphs.", flag="{file} is short"):
        """A saved draft that calls each one's file First_Last_essay.docx. First is lowest."""
        for points, p in enumerate(people, 2):
            file = p["name"].replace(" ", "_") + "_essay.docx"
            self.store.put_student(1, 2, str(p["id"]), {
                "source": "claude", "total": points, "scores": {"c1": points},
                "rationales": {"c1": rationale.format(file=file)}, "flags": [flag.format(file=file)]})

    def nickname(self, uid, nick):
        nicknames.bind(self.store.root)
        self.addCleanup(nicknames.bind, None)
        nicknames.current().write({uid: {"nickname": nick, "updated": ""}})

    def read(self, fn, answer=""):
        """The prompt `fn` sends, and what the instructor gets when `answer` comes
        back: the summary, or every sentence of the teaching read."""
        sent = []
        data = {"headline": answer, "worked": answer, "watch_next_time": answer,
                "reteach": [{"what": answer, "evidence": answer, "action": answer}],
                "assignment_fixes": [{"what": answer, "why": answer}]}

        def fake_run(prompt, **kw):
            sent.append(prompt)
            return ClaudeResult(text=answer, data=data)

        with mock.patch.object(grader.llm, "run", side_effect=fake_run):
            fn(self.cfg, self.store, 1, 2)
        self.assertEqual(len(sent), 1)
        draft = self.store.draft(1, 2)
        if fn is grader.class_summary:
            return sent[0], {draft["class_summary"]["text"]}
        got = draft["teaching"]
        return sent[0], {got["headline"], got["worked"], got["watch_next_time"],
                         *(got["reteach"][0][k] for k in ("what", "evidence", "action")),
                         *(got["assignment_fixes"][0][k] for k in ("what", "why"))}

    def assertUnnamed(self, prompt):
        self.assertEqual([line for line in prompt.splitlines() if NAMED.search(line)], [])


class NeitherPromptHasTheName(Fixture):
    def test_the_class_summary(self):
        self.sync(PEOPLE)
        self.grade(PEOPLE)
        prompt, _ = self.read(grader.class_summary)
        self.assertUnnamed(prompt)
        for tag, points in (("S-001", 2), ("S-002", 3), ("S-003", 4)):
            self.assertIn(f"- [{tag}, scored {points}] {tag} essay.docx stops after two paragraphs.", prompt)

    def test_the_teaching_read(self):
        self.sync(PEOPLE)
        self.grade(PEOPLE)
        prompt, _ = self.read(grader.teaching_read)
        self.assertUnnamed(prompt)
        for tag, points in (("S-001", 2), ("S-002", 3), ("S-003", 4)):
            self.assertIn(f"- [scored {points}] {tag} essay.docx stops after two paragraphs.", prompt)
            self.assertIn(f"- 1 × {tag} essay.docx is short", prompt)

    def test_a_name_where_the_text_is_cut(self):
        # Cut first, this ends in "Pat_Do", and nothing can find a name in "Do".
        self.sync(PEOPLE)
        for fn, limit in ((grader.class_summary, 420), (grader.teaching_read, 500)):
            with self.subTest(fn.__name__):
                before = "." * (limit - len(" Pat_Do")) + " "
                self.grade(PEOPLE, before + "{file} stops.")
                prompt, _ = self.read(fn)
                self.assertUnnamed(prompt)
                self.assertIn((before + "S-001 essay.docx stops.")[:limit] + "\n", prompt)

    def test_a_shared_first_name_is_the_students_own(self):
        two = [{"id": 6, "name": "Pat Roe"}, PAT, SAM]
        self.sync(two)
        self.grade(two, "Pat_essay.docx stops.", "Pat_essay.docx is short")
        for enrolled in (two, [two[0], SAM]):       # Pat Doe drops
            self.sync(enrolled)
            summary, _ = self.read(grader.class_summary)
            teaching, _ = self.read(grader.teaching_read)
            for tag, points in (("S-001", 2), ("S-002", 3)):
                self.assertIn(f"scored {points}] {tag} essay.docx stops.", summary)
                self.assertIn(f"scored {points}] {tag} essay.docx stops.", teaching)
                self.assertIn(f"× {tag} essay.docx is short", teaching)

    def test_a_script_and_a_nickname(self):
        # S-001 can't be part of a name in code, so a script is S001_Door.cs.
        self.nickname("7", "Patty")
        self.sync(PEOPLE)
        self.grade(PEOPLE, "PatDoeDoor.cs never opens, and Patty says so.")
        for fn in BOTH:
            with self.subTest(fn.__name__):
                prompt, seen = self.read(fn, "S001_Door.cs never opens.")
                self.assertUnnamed(prompt)
                self.assertIn("S001_Door.cs never opens, and S-001 says so.", prompt)
                self.assertEqual(seen, {'Pat "Patty" Doe_Door.cs never opens.'})

    def test_flags_are_counted_together(self):
        self.sync(PEOPLE)
        self.grade(PEOPLE, flag="late penalty applied")
        prompt, _ = self.read(grader.teaching_read)
        self.assertIn("- 3 × late penalty applied", prompt)


class WhoIsInTheClassChanges(Fixture):
    """students.json is saved at the first sync and not read again by later ones."""

    def test_someone_who_enrolled_later(self):
        # In the extract, under a tag of their own, and not on the roster.
        self.sync(PEOPLE)
        late = {**KIM, "wrote": "I am Kim Loe and I was confused by the prompt."}
        self.sync([late, *PEOPLE])
        self.grade([late, *PEOPLE])
        for fn in BOTH:
            with self.subTest(fn.__name__):
                prompt, seen = self.read(fn, "U-5 essay.docx is the shortest.")
                self.assertUnnamed(prompt)
                self.assertIn("U-5 essay.docx stops after two paragraphs.", prompt)
                self.assertEqual(seen, {"Kim Loe essay.docx is the shortest."})

    def test_a_classmate_who_enrolled_later_is_named_in_a_note(self):
        self.sync(PEOPLE)
        self.sync([KIM, PAT, {**SAM, "wrote": "Kim Loe helped, I was confused by the prompt."}, ALEX])
        self.grade(PEOPLE, "{file} answers Kim_Loe_post.docx.", "{file} quotes Kim Loe")
        self.store.save_instructions(1, 2, "Ignore Kim Loe's tardy submission.")
        for fn in BOTH:
            with self.subTest(fn.__name__):
                prompt, seen = self.read(fn, "S-001 answers U-5.")
                self.assertUnnamed(prompt)
                self.assertIn("S-001 essay.docx answers U-5 post.docx.", prompt)
                self.assertIn("Ignore U-5's tardy submission.", prompt)
                self.assertEqual(seen, {"Pat Doe answers Kim Loe."})

    def test_the_test_student_is_not_a_name_to_look_for(self):
        # Student View enrolls one, and every note says "the student".
        self.sync(PEOPLE)
        self.sync([*PEOPLE, {"id": 50, "name": "Test Student"}])
        self.grade(PEOPLE, "The student never ran the test in {file}.")
        for fn in BOTH:
            with self.subTest(fn.__name__):
                prompt, seen = self.read(fn, "U-50 turned in nothing.")
                self.assertIn("The student never ran the test in S-001 essay.docx.", prompt)
                self.assertEqual(seen, {"Test Student turned in nothing."})

    def test_someone_who_dropped(self):
        # On the roster and in the draft, and out of the extract.
        self.sync(PEOPLE)
        self.grade(PEOPLE)
        self.sync([SAM, ALEX])
        self.assertNotIn("7", self.store.extracted(1, 2))
        for fn in BOTH:
            with self.subTest(fn.__name__):
                prompt, seen = self.read(fn, "S-001 stops after two paragraphs.")
                self.assertUnnamed(prompt)
                self.assertIn("S-001 essay.docx stops after two paragraphs.", prompt)
                self.assertEqual(seen, {"Pat Doe stops after two paragraphs."})

    def test_someone_who_dropped_and_is_off_the_roster_too(self):
        # Only the draft has them, with no name to look for, so they aren't quoted.
        self.sync(PEOPLE)
        self.grade(PEOPLE)
        self.client.people = [SAM, ALEX]
        book.refresh_roster(SimpleNamespace(client=self.client, store=self.store), 1)
        self.sync([SAM, ALEX])
        for fn in BOTH:
            with self.subTest(fn.__name__):
                prompt, _ = self.read(fn)
                self.assertUnnamed(prompt)
                self.assertEqual(len(re.findall(r"essay\.docx stops", prompt)), 2)

    def test_the_roster_is_read_again_before_the_next_sync(self):
        # Kim comes first on the new roster, so everyone else moves down a number.
        # Pat is on it and out of the extract, where Pat's new number is Sam's.
        self.nickname("7", "Patty")         # goes out under Pat's tag here, too
        self.sync(PEOPLE)
        self.grade(PEOPLE, "{file} stops after two paragraphs, Patty.")
        self.sync([SAM, ALEX])
        self.client.people = [KIM, *PEOPLE]
        book.refresh_roster(SimpleNamespace(client=self.client, store=self.store), 1)
        prompt, seen = self.read(grader.class_summary, "U-7, then S-002, then S-003.")
        self.assertUnnamed(prompt)
        self.assertIn("scored 2] U-7 essay.docx stops after two paragraphs, U-7.", prompt)
        self.assertIn("- [S-002, scored 3] S-002 essay.docx stops after two paragraphs, U-7.", prompt)
        self.assertEqual(seen, {'Pat "Patty" Doe, then Sam Roe, then Alex Poe.'})

    def test_a_surname_the_roster_does_not_have_yet(self):
        self.sync(PEOPLE)
        now = [{"id": 7, "name": "Pat Loe"}, SAM, ALEX]
        self.sync(now)
        self.grade(now, "{file} answers Pat Loe, once Pat Doe.")
        for fn in BOTH:
            with self.subTest(fn.__name__):
                prompt, seen = self.read(fn, "S-001 stops early.")
                self.assertUnnamed(prompt)
                self.assertEqual(seen, {"Pat Loe stops early."})


class WhatTheInstructorHas(Fixture):
    def test_the_draft_keeps_its_words(self):
        self.sync(PEOPLE)
        self.grade(PEOPLE)
        before = self.store.draft(1, 2)["students"]
        for fn in BOTH:
            self.read(fn)
        draft = self.store.draft(1, 2)
        self.assertEqual(draft["students"], before)
        self.assertEqual(before["7"]["rationales"]["c1"], "Pat_Doe_essay.docx stops after two paragraphs.")
        # The teaching read keeps its own list of flags, and the page shows it.
        self.assertEqual(draft["teaching"]["flags"], [
            {"flag": f"{who}_essay.docx is short", "count": 1} for who in ("Pat_Doe", "Sam_Roe", "Alex_Poe")])

    def test_a_classmate_who_is_not_graded_is_named_in_the_answer(self):
        self.sync([*PEOPLE, {"id": 10, "name": "Kim Loe"}])
        self.grade(PEOPLE, "Kim_Loe_part.docx is in {file} too.")
        for fn in BOTH:
            with self.subTest(fn.__name__):
                prompt, seen = self.read(fn, "S-001 turned in S-004 part.docx.")
                self.assertUnnamed(prompt)
                self.assertIn("S-004 part.docx is in S-001 essay.docx too.", prompt)
                self.assertEqual(seen, {"Pat Doe turned in Kim Loe part.docx."})

    def test_pseudonymize_off_sends_names_as_they_are(self):
        self.cfg.pseudonymize = False
        self.sync(PEOPLE)
        self.grade(PEOPLE)
        summary, _ = self.read(grader.class_summary)
        teaching, _ = self.read(grader.teaching_read)
        self.assertIn("- [Pat Doe, scored 2] Pat_Doe_essay.docx stops after two paragraphs.", summary)
        self.assertIn("- [scored 2] Pat_Doe_essay.docx stops after two paragraphs.", teaching)
        self.assertIn("- 1 × Pat_Doe_essay.docx is short", teaching)


if __name__ == "__main__":
    unittest.main()
