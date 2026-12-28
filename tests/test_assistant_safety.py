"""What the Assistant may see, and whose name comes back.

No Claude session, no Canvas: the manager, the gate and the name map are driven
directly.
"""
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from courseforge import identity, statesync
from courseforge.assistant import gate, sync
from courseforge.assistant import manager as M
from courseforge.identity import NameMap
from tests.test_assistant_names import Base

CLASS = [
    {"id": 1, "name": "Jordan Alvarez", "sortable_name": "Alvarez, Jordan"},
    {"id": 2, "name": "José García", "sortable_name": "García, José"},
    {"id": 3, "name": "Mary Smith-Jones", "sortable_name": "Smith-Jones, Mary"},
    {"id": 4, "name": "Bo Li", "sortable_name": "Li, Bo"},
    {"id": 5, "name": "Conor O'Brien", "sortable_name": "O'Brien, Conor"},
    {"id": 6, "name": "Alex Brown", "sortable_name": "Brown, Alex"},
    {"id": 7, "name": "Casey Turner", "sortable_name": "Turner, Casey", "short_name": "Will"},
]


class HoweverItIsTyped(unittest.TestCase):
    def setUp(self):
        self.nm = NameMap("1", CLASS)

    def test_case_accents_and_marks_do_not_matter(self):
        for typed, sent in {
                "why is jordan failing": "why is Student-1 failing",
                "JORDAN is late": "Student-1 is late",
                "is alvarez behind": "is Student-1 behind",
                "Jose is behind": "Student-2 is behind",
                "Jose\u0301 Garci\u0301a": "Student-2",
                "Mrs. Smith": "Mrs. Student-3",
                "mary smith jones": "Student-3",
                "Is Bo caught up": "Is Student-4 caught up",
                "O\u2019Brien is late": "Student-5 is late",
                "Conor O\u2019Brien": "Student-5",
                "write to jalvarez@x.edu": "write to Student-1"}.items():
            with self.subTest(typed=typed):
                got = self.nm.mask(typed)
                self.assertEqual((got.text, got.clean), (sent, True))

    def test_ordinary_sentences_are_left_alone(self):
        for typed in ("When will the class finish", "Put it in the li tag",
                      "how many points for the marker page", "ask dr.hall@x.edu"):
            with self.subTest(typed=typed):
                got = self.nm.mask(typed)
                self.assertEqual((got.text, got.clean), (typed, True))

    def test_a_name_that_is_a_word_too_is_asked_about(self):
        got = self.nm.mask("use a brown background")
        self.assertEqual([n["suggestion"] for n in got.near], ["Alex Brown"])
        self.assertEqual(self.nm.mask("Is Brown late").text, "Is Student-6 late")

    def test_a_lower_case_typo_is_asked_about(self):
        for typed in ("is alvares behind", "jordn alvarez"):
            with self.subTest(typed=typed):
                self.assertEqual([n["suggestion"] for n in self.nm.mask(typed).near],
                                 ["Jordan Alvarez"])

    def test_a_display_name_two_people_have_is_not_guessed(self):
        nm = NameMap("1", [{"id": 1, "name": "Casey Doe", "short_name": "Jack"},
                           {"id": 2, "name": "Jack Turner", "short_name": "Jack Turner"}])
        got = nm.mask("How is Jack doing")
        self.assertEqual(got.text, "How is Jack doing")
        self.assertEqual(got.ambiguous[0]["candidates"], ["Casey Doe", "Jack Turner"])

    def test_what_was_left_in_can_be_taken_out(self):
        nm = NameMap("1", [{"id": 1, "name": "Ana García"}, {"id": 2, "name": "Leo García"}])
        got = nm.mask("García said so")
        self.assertEqual(identity.replace(got.text, got.ambiguous[0]["wrote"], "X"), "X said so")


class NoRosterYet(Base):
    def break_it(self):
        def no(_cid):
            raise TimeoutError("slow")
        self.mgr.app.client.students, self.good = no, self.mgr.app.client.students

    def test_nothing_is_sent_and_the_next_try_works(self):
        self.break_it()
        with self.assertRaises(M.NameProblem) as caught:
            self.mgr.send("734975", "Why is Jordan Alvarez failing")
        self.assertTrue(caught.exception.view()["can_send_anyway"])
        self.assertEqual(self.session.sent, [])
        self.mgr.app.client.students = self.good
        self.mgr.send("734975", "Why is Jordan Alvarez failing")
        self.assertEqual(self.session.sent, ["Why is Student-1 failing"])

    def test_it_can_be_sent_anyway(self):
        self.break_it()
        self.mgr.send("734975", "Draft a page on lighting", allow_near=True)
        self.assertEqual(self.session.sent, ["Draft a page on lighting"])

    def test_a_course_with_nobody_in_it_is_not_a_failure(self):
        self.mgr.app.client.students = lambda _cid: []
        self.mgr.send("734975", "Draft a page")
        self.assertEqual(self.session.sent, ["Draft a page"])


class TwoSessions(Base):
    def test_an_old_session_cannot_end_the_new_one(self):
        old, new = SimpleNamespace(), self.session
        self.c.busy = True
        self.mgr._on_event(self.c, {"kind": "exit", "code": 1}, old)
        self.assertIs(self.c.session, new)
        self.assertTrue(self.c.busy)
        self.mgr._on_event(self.c, {"kind": "exit", "code": 0, "stopped": True}, new)
        self.assertIsNone(self.c.session)


class AnotherComputer(unittest.TestCase):
    def maps(self):
        a = NameMap("9", [{"id": 1, "name": "Ana Bell"}, {"id": 5, "name": "Cy Dorn"}])
        b = NameMap("9", [{"id": 1, "name": "Ana Bell"}, {"id": 3, "name": "Late Enrollee"},
                          {"id": 5, "name": "Cy Dorn"}])
        return a, b

    def carry(self, payload, names):
        with tempfile.TemporaryDirectory() as tmp:
            sync.apply(Path(tmp), payload, "pc-b", names)
            text = (Path(tmp) / "conversation.txt").read_text("utf-8")
            return text, sync.pack(Path(tmp), "9", "pc-b", names)

    def test_the_chat_names_the_same_person(self):
        a, b = self.maps()
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "conversation.txt").write_text("Student-2 is failing\n", "utf-8")
            payload = sync.pack(Path(tmp), "9", "pc-a", a)
        self.assertNotIn("Dorn", str(payload))
        text, repacked = self.carry(payload, b)
        self.assertEqual(b.unmask(text), "Cy Dorn is failing\n")
        self.assertEqual(statesync._digest(payload), statesync._digest(repacked),
                         "picking it up made it look edited here")

    def test_a_chat_that_does_not_say_names_nobody(self):
        _a, b = self.maps()
        text, _ = self.carry({"machine_id": "pc-a", "files": {
            "conversation.txt": "Student-2 is failing"}}, b)
        self.assertEqual(b.unmask(text), text)

    def test_somebody_not_on_this_list_gets_a_number_of_their_own(self):
        _a, b = self.maps()
        text, _ = self.carry({"machine_id": "pc-a", "tags": {"Student-2": "77"}, "files": {
            "conversation.txt": "Student-2 is failing"}}, b)
        self.assertEqual(text, "Student-4 is failing")
        self.assertEqual(b.unmask(text), text)
        b.absorb([{"id": 77, "name": "Pat Doe"}])
        self.assertEqual(b.unmask(text), "Pat Doe is failing")


class WhatTheGateSees(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.data = Path(tmp.name) / "data"
        self.course = self.data / "734975 - Game Art (Fall 2026)"
        self.cwd = self.course / "workspace"
        self.cwd.mkdir(parents=True)
        # The gate waves temp folders through, and this test lives in one.
        patch = mock.patch.object(gate, "_is_temp", lambda _p: False)
        patch.start()
        self.addCleanup(patch.stop)

    def kind(self, tool, **ti):
        got = gate.classify(tool, ti, str(self.cwd))
        return got["decision"], got["kind"]

    def test_everything_about_students_is_grading_data(self):
        for path in ("123 - Essay/files/500 - Marlowe, Robin/essay.txt", "123 - Essay/draft.json",
                     "submissions.json", "students.json", "audit/2026-12.jsonl", "anything.txt",
                     "../accommodations.json", "../audit/2026-12.jsonl", "../888 - Other/9/x.txt"):
            full = os.path.normpath(self.course / path)
            for tool, ti in (("Read", {"file_path": full}),
                             ("Read", {"file_path": os.path.relpath(full, self.cwd)}),
                             ("Bash", {"command": 'cat "%s"' % full}),
                             ("Glob", {"pattern": full + "/*"})):
                with self.subTest(path=path, tool=tool):
                    self.assertEqual(self.kind(tool, **ti), ("ask", "student-data"))

    def test_drafts_and_the_workspace_still_open(self):
        for path in ("workspace/a.md", "build/page.json", "a11y/dump.json"):
            with self.subTest(path=path):
                self.assertEqual(self.kind("Read", file_path=str(self.course / path))[0], "allow")
        self.assertEqual(self.kind("Glob", pattern="**/*.md")[0], "allow")
        self.assertEqual(self.kind("Glob", pattern="../build/*.json")[0], "allow")

    def test_a_pattern_cannot_climb_out(self):
        for pattern in ("../**", "../*/files/*", "**/../../*", str(self.data) + "/**",
                        "~/*", "{../,x}*"):
            with self.subTest(pattern=pattern):
                self.assertEqual(self.kind("Glob", pattern=pattern)[0], "ask")

    def test_a_file_handed_to_the_studio_is_looked_at(self):
        run = "python -m courseforge content draft --course 1 --kind page --title x "
        for flag in ("--brief-file ../names.json", "--source-file=../123/essay.txt",
                     "--source ../names.json"):
            with self.subTest(flag=flag):
                self.assertEqual(self.kind("Bash", command=run + flag), ("ask", "student-data"))
        self.assertEqual(self.kind("Bash", command=run + "--brief-file notes.md")[0], "allow")
        self.assertEqual(self.kind("Bash", command="python -m courseforge course export "
                                                   "--course 1 --out ../../x.imscc")[0], "ask")

    def test_the_card_warns_about_a_shell_command_too(self):
        got = M.Pending("r", "1", {"kind": "student-data", "tool_input": {
            "command": "cat ../names.json"}}, 5).view()
        self.assertTrue(got["leaks_names"])


if __name__ == "__main__":
    unittest.main()
