"""What pushing course content may not do to a course that already has some.

Each case here was a way to lose an instructor's work, or to show students an
answer key, with a confirmation that said nothing of the kind.
"""
from __future__ import annotations

import copy
import json
import unittest

from courseforge.canvas import CanvasUnsure
from courseforge.canvas_content import ContentOps, compare_questions
from courseforge.content import check_quiz, generate, place, push_pages, push_project, rubrics
from courseforge.content import manifest as mf
from courseforge.content import state as statemod
from tests.test_content import (GOOD_HTML, PAGES_MANIFEST, PROJECT_MANIFEST, FakeClient, TempCourse,
                                hero_page)

QUESTIONS = PROJECT_MANIFEST["quizzes"][0]["questions"]


class Base(TempCourse):
    def setUp(self):
        super().setUp()
        self.write_project_files()
        self.state = statemod.empty("12345")

    def push(self, client, manifest=PROJECT_MANIFEST, **kw):
        kw.setdefault("publish", False)
        return push_project.apply(client, "12345", manifest, self.root, self.state,
                                  backup_dir=self.build.backups_dir, **kw)

    def backup(self, name):
        found = sorted(self.build.backups_dir.glob(name + "-*.json"))
        self.assertTrue(found, f"no {name} backup")
        return json.loads(found[-1].read_text(encoding="utf-8"))


class ModuleRebuild(Base):
    def test_putting_a_page_in_a_module_does_not_make_it_ours(self):
        self.write("week3.html", hero_page("Week 3: Loops"))
        self.write("week4.html", hero_page("Week 4: Functions"))
        client = FakeClient(modules=[{"id": 7, "name": "Week 3"}, {"id": 8, "name": "Theirs"}])
        push_pages.apply(client, "12345", PAGES_MANIFEST, self.root, self.state, False)
        with self.assertRaises(push_project.ModuleWipeRefused) as caught:
            push_project.module_gate(client, "12345", self.state)
        self.assertIn("Week 3, Theirs", str(caught.exception))
        self.assertNotIn("Week 4", str(caught.exception))

    def test_a_module_added_by_hand_since_brings_the_question_back(self):
        client = FakeClient()
        self.push(client)
        client._modules.append({"id": 5, "name": "Added by hand"})
        with self.assertRaises(push_project.ModuleWipeRefused):
            self.push(client)

    def test_a_rebuild_keeps_the_rules_and_says_what_it_drops(self):
        client = FakeClient()
        self.push(client)
        quiz = self.state["quizzes"]["final"]
        first, second = client._modules
        first["items"] = [{"type": "ExternalUrl", "title": "My link"}]
        second.update(prerequisite_module_ids=[first["id"]], unlock_at="2026-09-01T05:00:00Z", items=[
            {"type": "Quiz", "content_id": quiz, "title": "Final Exam",
             "completion_requirement": {"type": "min_score", "min_score": 10}}])
        plan = push_project.plan(client, "12345", PROJECT_MANIFEST, self.root, self.state)
        self.assertIn("My link", plan["sentence"])
        sent = []
        real = client.add_module_item
        client.add_module_item = lambda c, m, item: (sent.append(item), real(c, m, item))[1]
        self.push(client)
        new_first, new_second = client._modules
        self.assertEqual(new_second["prerequisite_module_ids"], [new_first["id"]])
        self.assertEqual(new_second["unlock_at"], "2026-09-01T05:00:00Z")
        rule = next(i for i in sent if i.get("type") == "Quiz")["completion_requirement"]
        self.assertEqual(rule, {"type": "min_score", "min_score": 10})
        self.assertEqual(self.backup("modules")[0]["items"][0]["title"], "My link")

    def test_an_old_state_file_only_vouches_for_what_a_rebuild_made(self):
        self.build.write_json(self.build.state_path, {
            "course_id": "12345", "built_modules": True, "module_order": ["A"],
            "modules": {"A": 1, "Borrowed": 2}})
        self.assertEqual(statemod.load(self.build)["built_module_ids"], ["1"])


class SameTitle(Base):
    def client(self, **quiz):
        c = FakeClient(quizzes=[{"id": 50, "title": "Final Exam", "published": True, **quiz}],
                       assignments=[{"id": 60, "name": "Final Exam", "quiz_id": 50}])
        c._questions[50] = [{"id": n, "question_text": f"Mine {n}", "question_type": "essay_question",
                             "points_possible": 4} for n in range(25)]
        return c

    def test_a_quiz_somebody_else_made_is_not_wiped(self):
        client = self.client()
        plan = push_project.plan(client, "12345", PROJECT_MANIFEST, self.root, self.state)
        self.assertTrue(plan["gate"]["refused"])
        self.assertIn("quiz 'Final Exam'", plan["gate"]["sentence"])
        with self.assertRaises(push_project.OverwriteRefused):
            self.push(client)
        self.assertEqual(client.writes, [])
        self.assertEqual(len(client._questions[50]), 25)

    def test_with_the_tick_it_says_so_backs_up_and_keeps_it_published(self):
        client = self.client()
        plan = push_project.plan(client, "12345", PROJECT_MANIFEST, self.root, self.state, overwrite=True)
        self.assertIn("delete 25 questions from Final Exam", plan["sentence"])
        self.push(client, overwrite=True)
        self.assertEqual(len(self.backup("quiz-50")["questions"]), 25)
        self.assertEqual(len(client._questions[50]), 3)
        self.assertTrue(client._quizzes[0]["published"])

    def test_a_quiz_students_took_is_refused_even_with_the_tick(self):
        client = self.client()
        client._assignments[0]["has_submitted_submissions"] = True
        with self.assertRaisesRegex(push_project.OverwriteRefused, "already taken"):
            self.push(client, overwrite=True)
        self.assertEqual(client.writes, [])

    def test_a_push_without_publish_does_not_unpublish_the_course(self):
        client = FakeClient()
        self.push(client, publish=True)
        self.push(client)
        for row in client._assignments + client._discussions + client._quizzes + list(client._pages.values()):
            self.assertTrue(row["published"], row.get("title") or row.get("name"))

    def test_a_retitled_quiz_is_still_the_same_quiz(self):
        client = FakeClient()
        self.push(client)
        manifest = copy.deepcopy(PROJECT_MANIFEST)
        manifest["quizzes"][0]["title"] = "The Final"
        self.push(client, manifest)
        self.assertEqual([q["title"] for q in client._quizzes], ["The Final"])

    def test_a_quiz_that_failed_halfway_can_be_finished(self):
        client = FakeClient()
        real, client.create_quiz_question = client.create_quiz_question, None
        with self.assertRaises(TypeError):
            self.push(client)
        client.create_quiz_question = real
        self.push(client, skip_modules=True)
        self.assertEqual(len(client._quizzes), 1)
        self.assertEqual(len(client._questions[client._quizzes[0]["id"]]), 3)


class AnswerKeys(Base):
    def test_one_try_and_no_answers_unless_the_manifest_says_so(self):
        client = FakeClient()
        manifest = copy.deepcopy(PROJECT_MANIFEST)
        manifest["quizzes"].append({"key": "s", "title": "Syllabus Quiz", "questions": QUESTIONS})
        manifest["quizzes"].append({"key": "p", "title": "Practice", "questions": QUESTIONS,
                                    "allowed_attempts": 3, "show_correct_answers": True})
        self.push(client, manifest)
        got = {q["title"]: (q["allowed_attempts"], q["show_correct_answers"]) for q in client._quizzes}
        self.assertEqual(got, {"Final Exam": (1, False), "Syllabus Quiz": (-1, False), "Practice": (3, True)})

    def test_a_quiz_whose_answers_came_back_wrong_is_not_published(self):
        client = FakeClient()
        real = client.create_quiz_question

        def lossy(cid, qid, q):
            q = {**q, "answers": [{**a, "answer_weight": 0} for a in q.get("answers") or []]}
            return real(cid, qid, q)
        client.create_quiz_question = lossy
        out = self.push(client, publish=True)
        self.assertIn("left unpublished", " ".join(out["mismatches"]))
        self.assertFalse(client._quizzes[0]["published"])

    def test_the_three_odd_types_keep_their_key(self):
        rows = [
            {"text": "Pi to 2 places?", "type": "numerical_question", "points": 1,
             "answers": [{"exact": 3.14, "margin": 0.01}]},
            {"text": "Between?", "type": "numerical_question", "points": 1, "answers": [{"start": 1, "end": 2}]},
            {"text": "Roses are [c1], violets are [c2].", "type": "fill_in_multiple_blanks_question",
             "points": 2, "answers": [{"blank": "c1", "text": "red"}, {"blank": "c2", "text": "blue"}]},
            {"text": "Match", "type": "matching_question", "points": 2,
             "answers": [{"left": "cat", "right": "meow"}, {"left": "dog", "right": "woof"}]}]
        rep = check_quiz.check(rows)
        self.assertEqual([f for f in rep["failed"] if "duplicate" not in f], [])
        sent = [check_quiz.to_write_shape(q, n) for n, q in enumerate(rows, 1)]
        self.assertEqual(sent[0]["answers"][0]["answer_exact"], 3.14)
        self.assertEqual(sent[1]["answers"][0]["numerical_answer_type"], "range_answer")
        self.assertEqual(sent[2]["answers"][1]["blank_id"], "c2")
        self.assertEqual(sent[3]["answers"][0]["answer_match_right"], "meow")
        # and the shape Canvas gives back for the same key counts as the same
        back = [{"question_type": "numerical_question", "points_possible": 1.0, "answers": [
                    {"exact": 3.14, "margin": 0.01, "numerical_answer_type": "exact_answer", "weight": 100}]},
                {"question_type": "numerical_question", "points_possible": 1.0, "answers": [
                    {"start": 1.0, "end": 2.0, "numerical_answer_type": "range_answer", "weight": 100}]},
                {"question_type": "fill_in_multiple_blanks_question", "points_possible": 2.0, "answers": [
                    {"text": "blue", "weight": 100, "blank_id": "c2"}, {"text": "red", "weight": 100, "blank_id": "c1"}]},
                {"question_type": "matching_question", "points_possible": 2.0, "answers": [
                    {"text": "dog", "left": "dog", "right": "woof"}, {"text": "cat", "left": "cat", "right": "meow"}]}]
        self.assertEqual(compare_questions(sent, back), [])
        back[3]["answers"][0]["right"] = "moo"
        self.assertTrue(compare_questions(sent, back))

    def test_a_key_that_is_missing_is_refused(self):
        for q in ({"type": "numerical_question", "answers": [{"text": "about ten", "correct": True}]},
                  {"type": "fill_in_multiple_blanks_question", "answers": [{"text": "red", "correct": True}]},
                  {"type": "matching_question", "answers": [{"left": "cat"}, {"left": "dog", "right": "woof"}]}):
            self.assertFalse(check_quiz.check([{"text": "A [b] question", "points": 1, **q}])["ok"], q)


class Retries(Base):
    def test_a_page_whose_module_step_failed_is_not_made_again(self):
        self.write("week3.html", hero_page("Week 3: Loops"))
        self.write("week4.html", hero_page("Week 4: Functions"))
        client = FakeClient(modules=[{"id": 7, "name": "Week 3"}])
        real, client.add_module_item = client.add_module_item, None
        for _ in range(3):
            with self.assertRaises(TypeError):
                push_pages.apply(client, "12345", PAGES_MANIFEST, self.root, self.state, False)
        client.add_module_item = real
        push_pages.apply(client, "12345", PAGES_MANIFEST, self.root, self.state, False)
        self.assertEqual(sum(w[0] == "create_page" for w in client.writes), 2)

    def test_a_retitled_page_is_linked_once(self):
        self.write("week3.html", hero_page("Week 3: Loops"))
        client = FakeClient()
        manifest = {"pages": [dict(PAGES_MANIFEST["pages"][0])]}
        push_pages.apply(client, "12345", manifest, self.root, self.state, False)

        def moved(cid, slug, body=None, title=None, published=None, front_page=None):
            page = client._pages.pop(slug)
            page.update(url="week-3-new", title=title, body=body)
            client._pages["week-3-new"] = page
            return dict(page)
        client.update_page = moved
        manifest["pages"][0]["title"] = "Week 3: New"
        push_pages.apply(client, "12345", manifest, self.root, self.state, False)
        self.assertEqual(sum(w[0] == "add_item" for w in client.writes), 1)

    def test_a_module_deleted_in_canvas_is_made_again(self):
        self.write("week3.html", hero_page("Week 3: Loops"))
        client = FakeClient()
        self.state["modules"]["Week 3"] = 999
        push_pages.apply(client, "12345", {"pages": [PAGES_MANIFEST["pages"][0]]}, self.root, self.state, False)
        self.assertEqual([m["name"] for m in client._modules], ["Week 3"])

    def draft(self):
        return {"kind": "quiz", "title": "Final", "html": GOOD_HTML,
                "quiz": {"questions": QUESTIONS}, "assignment": {"points": 10}}

    def test_placing_a_half_built_quiz_again_finishes_it(self):
        client, kept = FakeClient(), []
        real, count = client.create_quiz_question, []

        def third_fails(*a):
            count.append(1)
            if len(count) == 3:
                raise CanvasUnsure(0, "x", "timed out")
            return real(*a)
        client.create_quiz_question = third_fails
        with self.assertRaises(CanvasUnsure):
            place.place(client, "https://c", "1", self.draft(), on_partial=kept.append)
        out = place.place(client, "https://c", "1", self.draft(), resume=kept[-1], on_partial=kept.append)
        self.assertEqual(len(client._quizzes), 1)
        self.assertEqual(len(client._questions[out["id"]]), 3)
        self.assertEqual(out["mismatches"], [])

    def test_a_create_nobody_heard_back_from_is_looked_up_first(self):
        client, kept = FakeClient(), []
        real = client.create_quiz

        def unheard(cid, **f):
            real(cid, **f)
            raise CanvasUnsure(0, "x", "timed out")
        client.create_quiz = unheard
        with self.assertRaises(CanvasUnsure):
            place.place(client, "https://c", "1", self.draft(), on_partial=kept.append)
        client.create_quiz = real
        with self.assertRaisesRegex(ValueError, "may be from it"):
            place.place(client, "https://c", "1", self.draft(), resume=kept[-1])
        self.assertEqual(len(client._quizzes), 1)


class WhatWasApproved(Base):
    def test_a_changed_body_file_is_a_different_push(self):
        before = mf.with_bodies(PROJECT_MANIFEST, self.root)
        self.write("home.html", hero_page("Something else"))
        after = mf.with_bodies(PROJECT_MANIFEST, self.root)
        self.assertNotEqual(mf.digest(before), mf.digest(after))
        client = FakeClient()
        self.push(client, before)
        self.assertNotIn("Something else", client._pages["home"]["body"])


class Rubrics(unittest.TestCase):
    ENTRY = {"assignment": "Final", "title": "R", "criteria": [
        {"description": "Gameplay", "points": 40, "ratings": [{"description": "Full", "points": 40}]},
        {"description": "New one", "points": 5, "ratings": [{"description": "Full", "points": 5}]}]}

    def client(self):
        c = FakeClient(assignments=[{"id": 1, "name": "Final", "points_possible": 50,
                                     "rubric_settings": {"id": 9}, "has_submitted_submissions": True}])
        c._rubrics = [{"id": 9, "title": "R", "data": [
            {"id": "_11", "description": "gameplay", "points": 30, "ratings": [{"id": "r1", "description": "Full"}]},
            {"id": "_12", "description": "Docs", "points": 20, "ratings": []}]}]
        return c

    def test_marks_stay_attached_to_a_criterion_that_stays(self):
        client = self.client()
        rubrics.apply(client, "1", [self.ENTRY])
        data = client._rubrics[0]["data"]
        self.assertEqual(data[0]["id"], "_11")
        self.assertEqual(data[0]["ratings"][0]["id"], "r1")
        self.assertNotIn("id", data[1])
        fields = dict(ContentOps()._rubric_fields("R", data, None))
        self.assertEqual(fields["rubric[criteria][0][id]"], "_11")

    def test_the_confirmation_says_what_changes_and_who_it_touches(self):
        sentence = rubrics.plan(self.client(), "1", [self.ENTRY])["sentence"]
        for words in ("removes the criteria Docs", "worth: gameplay", "adds up to 45", "worth 50",
                      "already turned work in on Final"):
            self.assertIn(words, sentence)


class Drafting(unittest.TestCase):
    def test_the_prompt_does_not_ask_for_made_up_policy(self):
        text = generate.system_prompt()
        self.assertIn(generate.POLICY_PLACEHOLDER, text)
        self.assertNotIn("ADA and Title IX statement", text)
        self.assertIn("No calendar dates", text)
        self.assertIn("No time estimates in graded work", text)

    def test_a_syllabus_with_the_placeholder_still_in_it_is_not_placed(self):
        client = FakeClient()
        html = GOOD_HTML.rstrip()[:-6] + f"<p>{generate.POLICY_PLACEHOLDER}</p></div>"
        with self.assertRaisesRegex(ValueError, "Section 504"):
            place.place(client, "https://c", "1", {"kind": "syllabus", "title": "Syllabus", "html": html})
        self.assertEqual(client.writes, [])


if __name__ == "__main__":
    unittest.main()
