"""No student's name in what a model is sent, however it was typed.

A name was looked for as a word by itself, spelled as the roster spells it. But
people run it into the name of a file (PatDoe2.png, pdoe.png), Word curls the
mark in O'Neal, and a sync writes García as Garc_a. All of those went out.

What the wire carries is checked in test_ask_payload and test_picture_payload.
"""
import tempfile
import unicodedata
import unittest

from courseforge import grader, nicknames
from courseforge.pseudonym import Pseudonymizer

ROSTER = ["Pat Doe", "Sam Roe", "De'Andre O'Neal", "José García", "Ana Smith-Jones",
          "Linh Nguyễn", "Jordan Alvarez", "Bo Li", "An Do", "Hunter Ward", "Max Moon",
          "Carl Hair", "İpek Kaya"]                        # S-001 to S-013

OWN_FILES = {
    "Pat Doe": {
        "Pat_Doe_level.png": "S-001 level.png",
        "PatDoe_level.png": "S-001 level.png",
        "DoePat2.png": "S-001 2.png",
        "patdoelevel.png": "S-001 level.png",
        "Pat_Doelevel.png": "S-001 level.png",
        "level_PATDOE.blend": "level S-001.blend",
        "PDoe_level.png": "S-001 level.png",
        "pdoe.png": "S-001.png",
        "PatD.png": "S-001.png",
        "doev2.blend": "S-001 v2.blend",
        "DOElevel.png": "S-001 level.png",
        "PatLevel.png": "S-001 Level.png",
        "Pat+Doe+essay.docx": "S-001+essay.docx",
        "Level_1.PatDoe": "Level_1.S-001"},
    "De'Andre O'Neal": {
        "De_Andre_O_Neal.png": "S-003.png",
        "DeAndreONeal2.png": "S-003 2.png",
        "O%27Neal+map.png": "S-003+map.png"},
    "José García": {
        "Jos__Garc_a.png": "S-004.png",
        "JoseGarcia.png": "S-004.png",
        "Jos%C3%A9+Garc%C3%ADa.png": "S-004.png",
        unicodedata.normalize("NFD", "José García.png"): "S-004.png"},
    "Ana Smith-Jones": {
        "Ana_Smith-Jones_level.png": "S-005 level.png",
        "SmithJones_Ana.png": "S-005.png",
        "asmith3.docx": "S-005 3.docx"},
    "Linh Nguyễn": {
        "Nguyễn_level.png": "S-006 level.png",
        "Nguy_n_level.png": "S-006 level.png",
        "linhnguyen.png": "S-006.png"},
    "Jordan Alvarez": {
        "jalvarez1.png": "S-007 1.png",
        "alvarezprop.blend": "S-007 prop.blend"},
    "Bo Li": {
        "BoLi.png": "S-008.png",
        "boli2.png": "S-008 2.png"},
}


class NamesHidden(unittest.TestCase):
    def setUp(self):
        self.pseud = self.of(ROSTER)

    def of(self, names):
        return Pseudonymizer([{"id": n, "name": name} for n, name in enumerate(names, start=1)])

    def file(self, name, own="Pat Doe"):
        return grader.safe_filename(name, self.pseud, own)

    def work(self, text, own="Pat Doe", kind="text", files=()):
        """What goes out of one file's text. It's named in `files`."""
        return grader._work_for_model(
            {"name": own, "body_text": "" if kind == "blend" else text, "filenames": list(files),
             "parts": [{"label": f, "kind": kind, "text": text, "path": ""} for f in files]},
            self.pseud)

    # -- file names
    def test_a_students_own_files(self):
        for own, names in OWN_FILES.items():
            for name, sent in names.items():
                with self.subTest(own=own, name=name):
                    self.assertEqual(self.file(name, own), sent)

    def test_a_classmates_name_on_a_file(self):
        for name, sent in {"Group_SamRoe_JordanAlvarez.zip": "Group S-002 S-007.zip",
                           "samroe_map.png": "S-002 map.png", "Roe2.png": "S-002 2.png",
                           "jalvarez1.png": "S-007 1.png", "JordanLevel.png": "S-007 Level.png",
                           "garcia_part2.docx": "S-004 part2.docx",
                           "Jones_map.png": "S-005 map.png"}.items():
            with self.subTest(name=name):
                self.assertEqual(self.file(name), sent)

    def test_a_nickname_on_a_file(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        nicknames.bind(tmp.name)
        self.addCleanup(nicknames.bind, None)
        nicknames.current().write({"1": {"nickname": "Patty", "updated": ""},
                                   "2": {"nickname": "Sky", "updated": ""}})
        self.assertEqual(self.file("PattyDoe_map.png"), "S-001 map.png")
        self.assertEqual(self.file("patty2.png"), "S-001 2.png")
        self.assertEqual(self.file("pattylevel.png"), "S-001 level.png")
        self.assertEqual(self.file("SkyRoe.png", "Sam Roe"), "S-002.png")
        self.assertEqual(self.file("SkyRoe.png"), "S-002.png")
        self.assertEqual(self.file("sky.png", "Sam Roe"), "sky.png", "a word, like any other")
        self.assertEqual(self.file("Patty_map.png", "Sam Roe"), "S-001 map.png")

    def test_other_file_names_stay(self):
        """With a Hunter, a Max, a C. Hair and an An Do in the class."""
        for name in ("shot1.png", "Screenshot2026.png", "Screenshot 2026-10-02 at 3.45.12 PM.png",
                     "MarketScene.png", "SampleScene.unity", "Level1Final.mp4", "pattern.png",
                     "chair.blend", "chair.max", "HunterAI.cs", "do_an.png", "like.png",
                     "MaxSpeed.cs", "Plane.001", "100%_done.png", "C%2B%2B+notes.txt", "café.png",
                     "scan.pdf page 3", "Canvas text entry"):
            with self.subTest(name=name):
                self.assertEqual(self.file(name), name)
        self.assertEqual(self.file("MaxMoon.cs"), "S011.cs")
        self.assertEqual(self.file("Level.Max.fbx"), "Level.S-011.fbx", "only a file's ending stays")

    # -- what they wrote
    def test_a_name_in_a_sentence(self):
        for own, said, sent in (
                ("De'Andre O'Neal", "By De’Andre O’Neal.", "By S-003."),
                ("José García", "Jose Garcia made it.", "S-004 made it."),
                ("José García", unicodedata.normalize("NFD", "José García, café"), "S-004, café"),
                ("Linh Nguyễn", "Linh Nguyễn, or Linh Nguyen", "S-006, or S-006"),
                ("İpek Kaya", "Ipek, or " + "İpek".lower(), "S-013, or S-013"),
                ("Ana Smith-Jones", "Ana Smith helped.", "S-005 S-005 helped."),
                ("Pat Doe", "Doe, Pat. With Sam Roe.", "S-001. With S-002."),
                ("Pat Doe", "The door is in PatLevel.png.", "The door is in S-001 Level.png."),
                ("Pat Doe", r"Saved in C:\Users\pdoe\game", r"Saved in C:\Users\S-001\game"),
                ("Pat Doe", r"Saved in C:\Users\Pat Doe\game", r"Saved in C:\Users\S-001\game")):
            with self.subTest(said=said):
                self.assertEqual(self.work(said, own), sent)

    def test_other_words_stay(self):
        said = "What I can do, an example: bending the chair I like. World War III did that."
        self.pseud = self.of([*ROSTER, "Ben Ding", "Lee Roe III"])
        self.assertEqual(self.work(said), said)

    def test_a_roster_with_odd_names(self):
        """None, no letters, only digits, or initials that spell a word."""
        self.pseud = self.of(["Pat Doe", "", None, "???", "123 456", "A.M. Roe", "Bo", "李 明",
                              "I. J. Lark"])
        self.assertEqual(self.work("I am here, by Room 7."), "I am here, by Room 7.")
        self.assertEqual(self.work("Lark's loop adds i_j."), "S-009's loop adds i_j.")
        self.assertEqual(self.work("A.M. Roe, AM Roe, A.M. and Bo, 李 明"),
                         "S-006, S-006, S-006. and S-007, S-008")
        for own in ("Pat Doe", "???", "123 456", "A.M. Roe", "Bo", "李 明"):
            self.assertEqual(self.file("level.png", own), "level.png")
        self.assertEqual(self.file("AMRoe_map.png", "A.M. Roe"), "S-006 map.png")

    def test_a_name_two_students_share_is_the_authors(self):
        """"By Pat Smith" went out as two other students, "By S-003 S-002"."""
        self.pseud = self.of(["Pat Smith", "Christopher Smith", "Pat Smith-Jones"])
        self.assertEqual(self.work("By Pat Smith. Smith 2. Thanks, Pat Smith-Jones!", "Pat Smith"),
                         "By S-001. S-001 2. Thanks, S-003!")

    def test_a_name_that_is_part_of_another(self):
        self.pseud = self.of(["Maria Fernanda Garcia", "Ana Garcia-Lopez"])
        for own, garcia in (("Maria Fernanda Garcia", "S-001"), ("Ana Garcia-Lopez", "S-002")):
            self.assertEqual(self.work("Garcia-Lopez, then Garcia.", own), f"S-002, then {garcia}.")
            self.assertEqual(self.file("Garcia-Lopez_map.png", own), "S-002 map.png")

    def test_initials_for_a_first_name(self):
        """Quick to miss: the check for who is in a text looks at whole words."""
        self.pseud = self.of(["T.J. Quist", "Pat Doe", "J.C. Lark"])
        for text, sent in (("With T.J. on doors.", "With S-001. on doors."),
                           ("Not a .c file: J.C. made it.", "Not a .c file: S-003. made it."),
                           ("T.J. Quist, TJ_Quist_map.png", "S-001, S-001 map.png")):
            self.assertEqual(self.work(text), sent)
        self.assertEqual(self.file("map by T.J.png"), "map by S-001.png")
        self.assertEqual(self.file("TJ_map.png", "T.J. Quist"), "S-001 map.png")

    def test_a_discussion_two_students_named_pat_are_in(self):
        """Each one's own words are theirs. As somebody else's, a post reads as
        a student saying they are a classmate."""
        self.pseud = self.of(["Pat Roe", "Pat Doe", "Sam Poe"])
        work = grader._work_for_model({"name": "Pat Doe", "body_text": "", "discussion": {
            "post": {"words": 6, "text": "Pat here. My map is Pat_map.png."},
            "replies": [{"to": "Pat Roe", "to_id": "1", "words": 4,
                         "to_excerpt": "I'm Pat and I like caves.", "text": "Pat too. Sam agrees."}]}},
            self.pseud)
        self.assertIn("S-002 here. My map is S-002 map.png.", work)
        self.assertIn("--- REPLY to S-001 (4 words) ---\n"
                      "[they were replying to: I'm S-001 and I like caves.]\n"
                      "S-002 too. S-003 agrees.", work)

    def test_code_is_still_code(self):
        """And a script and its class are still called the same."""
        self.assertEqual(
            self.work("--- PatDoeDoor.cs ---\nclass PatDoeDoor { float moveSpeed; Pat_Doe_Key k; }",
                      files=["PatDoeDoor.cs"]),
            "--- S001_Door.cs ---\nclass S001_Door { float moveSpeed; S001_Key k; }")
        self.assertEqual(self.work("--- pdoe_lab3.py ---\nimport pdoe_lab3", files=["pdoe_lab3.py"]),
                         "--- S001_lab3.py ---\nimport S001_lab3")
        self.assertEqual(self.work("import pdoe_lab3",
                                   files=["pdoe_lab3.py (attached to a comment)"]),
                         "import S001_lab3")

    def test_the_line_above_a_file_from_an_older_sync(self):
        """There, the text is all that has the name. This one has spaces in it."""
        self.assertEqual(self.work("--- pdoe final draft.docx ---\nMy level."),
                         "--- S-001 final draft.docx ---\nMy level.")

    def test_file_names_that_differ_by_a_letter(self):
        """By its case, where one shows a name and the other could be a word, or
        by a Turkish i, which matches a plain one and isn't it."""
        self.assertEqual(self.work("PatLevel.png, patlevel.png",
                                   files=["PatLevel.png", "patlevel.png"]),
                         "S-001 Level.png, S-001 Level.png")
        self.assertEqual(self.work("PatDoe_kiz, PatDoe_kız, PATDOE_KİZ", files=["PatDoe_kiz.cs"]),
                         "S001_kiz, S-001 kız, S-001 KİZ")

    def test_the_objects_in_a_scene_report(self):
        self.assertEqual(
            self.work("Blender scene report for room.blend\nDoe_Chair, DoeTable.002, Plane.001, "
                      "chair", kind="blend", files=["room.blend"]),
            "--- room.blend ---\nBlender scene report for room.blend\n"
            "S-001 Chair, S-001 Table.002, Plane.001, chair")
        self.assertEqual(self.work("chair, chair_leg", "Carl Hair", "blend", ["room.blend"]),
                         "--- room.blend ---\nchair, S-012 leg",
                         "a plain word is not a name run into another")

    def test_names_stay_when_tags_are_off(self):
        self.pseud = Pseudonymizer([{"id": 1, "name": "Pat Doe"}], enabled=False)
        self.assertEqual(self.file("PatDoe2.png"), "PatDoe2.png")
        self.assertEqual(self.work("By Pat Doe: PatDoe2.png"), "By Pat Doe: PatDoe2.png")


if __name__ == "__main__":
    unittest.main()
