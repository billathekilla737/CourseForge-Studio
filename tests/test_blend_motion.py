"""Animation graded from the motion in the .blend, not from a video of it.

motion_samples.json holds what scripts/blend_motion.py reported for practice
files built in Blender: good projects, one common mistake each, and correct
work set up in unusual ways (rigs, the NLA, 60 fps, a body with eyes). The name
in them is made up. Blender 4.0, 5.1, 5.2 and 5.3 gave the same scores.
"""
import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from courseforge import blender, grader, motion
from courseforge.claude_cli import ClaudeResult
from courseforge.pseudonym import Pseudonymizer

SAMPLES = json.loads((Path(__file__).with_name("motion_samples.json")).read_text(encoding="utf-8"))
NAME = "Jordan Reyes"


def rubric(*rows):
    return [{"id": f"c{i}", "label": label, "points": top, "detail": "",
             "ratings": [{"points": p, "label": "", "detail": ""} for p in (top, part, 0)]}
            for i, (label, top, part) in enumerate(rows)]


BALL = rubric(("Three or more bounces, each lower than the last", 20, 10),
              ("Slow at the top of each bounce, fastest at the floor", 25, 13),
              ("Curved path between bounces", 15, 8),
              ("Squash at the floor, with the volume kept", 15, 8),
              ("Stretch on the way down, round at the top", 15, 8),
              ("Your name on screen for the whole clip", 10, 5))
TAIL = rubric(("Anticipation before the main move", 20, 10),
              ("Body eases out of its start and into its stop", 20, 10),
              ("Tail drags behind, each segment later than the one before", 25, 13),
              ("Tail carries on after the stop, then settles", 25, 13),
              ("Your name on screen for the whole clip", 10, 5))
REEL = rubric(("Opening title card with your name and contact", 15, 8),
              ("At least three pieces of your own animation from this course", 25, 13),
              ("A breakdown line on every shot", 20, 10),
              ("Strongest shot first", 10, 5),
              ("Closing card with your name and contact", 10, 5),
              ("No unlicensed music, and credit for any music or rig you didn't make", 20, 10))

# None: the file does not settle that row, so it is left to Claude and to you.
EXPECTED = {
    "p1_good": (20, 25, 15, 15, 15, 10),
    "p1_60fps": (20, 25, 15, 15, 15, 10),
    "p1_baked": (20, 25, 15, 15, 15, 10),
    "p1_hat": (20, 25, 15, 15, 15, 10),
    "p1_nla": (20, 25, 15, 15, 15, 10),
    "p1_rig_empty": (20, 25, 15, 15, 15, 10),
    "p1_rigged_ball": (20, 25, 15, 15, 15, 10),
    "p1_rolling_ball": (20, 25, 15, 15, 15, 10),
    "p1_two_balls": (20, 25, 15, 15, 15, 10),
    "p1_hidden_practice": (20, 0, 0, 15, 15, 10),     # the good ball is switched off
    "p1_two_bounces": (10, 25, 15, 15, 15, 10),
    "p1_eased_floor": (20, 0, 15, 15, 15, 10),
    "p1_linear_path": (20, 0, 0, 15, 15, 10),
    "p1_no_volume": (20, 25, 15, 8, 15, 10),
    "p1_no_squash": (20, 25, 15, 0, 0, 10),
    "p1_tumbling_box": (20, 25, 15, 0, 0, 10),
    "p1_name_offscreen": (20, 25, 15, 15, 15, 0),
    "p1_no_name": (20, 25, 15, 15, 15, None),
    "p1_mesh_text": (20, 25, 15, 15, 15, None),
    "p1_other_name": (20, 25, 15, 15, 15, None),
    "p1_physics": (None, None, None, None, None, 10),
    "p2_good": (20, 20, 25, 25, 10),
    "p2_bones": (20, 20, 25, 25, 10),
    "p2_eyes": (20, 20, 25, 25, 10),
    "p2_root_bone": (20, 20, 25, 25, 10),
    "p2_root_empty": (20, 20, 25, 25, 10),
    "p2_crouch": (None, 20, 25, 25, 10),
    "p2_no_anticipation": (0, 20, 25, 25, 10),
    "p2_linear_body": (20, 0, 25, 25, 10),
    "p2_no_offset": (20, 20, 13, 25, 10),
    "p2_dead_stop": (20, 20, 25, 0, 10),
    "p4_good": (15, 25, 20, None, 10, 20),
    "p4_scene2": (15, 25, 20, None, 10, 20),
    "p4_music": (15, 25, 20, None, 10, None),
    "p4_thin": (8, 13, 10, None, 0, 20),
}


def entry_for(sample, name=NAME, text=None):
    m = SAMPLES[sample] if isinstance(sample, str) else sample
    return {"user_id": "7", "name": name, "pseudonym": "S-001", "status": "submitted",
            "text": text or "Blender scene report for ball.blend\n" + "\n".join(motion.report_lines(m)),
            "parts": [{"label": "ball.blend", "kind": "blend", "data": {"motion": m}}]}


class MeasuredRows(unittest.TestCase):
    def test_every_practice_file_gets_the_points_its_rubric_gives(self):
        for sample, want in EXPECTED.items():
            rows = {"p1": BALL, "p2": TAIL, "p4": REEL}[sample[:2]]
            got = motion.score(entry_for(sample), rows)
            with self.subTest(sample):
                self.assertEqual(tuple(got[c["id"]]["points"] if c["id"] in got else None
                                       for c in rows), want)

    def test_only_rows_that_ask_for_something_measured_are_matched(self):
        for label in ("Squash and stretch", "Lighting and materials", "Story arc is clear",
                      "Bounce light in the render", "File name follows the pattern",
                      "Original action with a clear beginning and end", "Clean topology",
                      "Four or more principles visible in the motion", "Eases of use"):
            self.assertIsNone(motion.check_for({"label": label}), label)

    def test_a_row_can_ask_for_its_own_number(self):
        five = rubric(("At least five bounces, each lower than the last", 20, 12))
        got = motion.score(entry_for("p1_good"), five)["c0"]
        self.assertEqual(got["points"], 12)
        self.assertIn("asks for 5", got["why"])

    def test_part_credit_uses_the_rows_own_tiers(self):
        row = {"points": 20, "ratings": [{"points": p} for p in (20, 15, 9, 5, 0)]}
        self.assertEqual(motion.points_for(row, motion.PART), 9)
        self.assertEqual(motion.points_for({"points": 25}, motion.PART), 13)

    def test_a_scene_too_heavy_to_step_through_scores_nothing(self):
        m = {**SAMPLES["p1_good"], "unmeasured": "the scene is too heavy"}
        self.assertEqual(motion.score(entry_for(m), BALL), {})
        self.assertIn("Not measured: the scene is too heavy", "\n".join(motion.report_lines(m)))

    def test_the_better_of_two_files_counts(self):
        entry = entry_for("p1_eased_floor")
        entry["parts"] += entry_for("p1_good")["parts"]
        self.assertEqual(motion.score(entry, BALL)["c1"]["points"], 25)

    def test_modeling_work_is_not_touched(self):
        entry = {"parts": [{"kind": "blend", "data": {"stats": {}}}, {"kind": "text"}]}
        self.assertEqual(motion.score(entry, BALL), {})
        self.assertEqual(motion.report_lines(None), [])
        self.assertEqual(motion.flags(None), [])

    def test_flags_are_for_the_instructor_and_not_in_the_report(self):
        self.assertEqual(motion.flags(SAMPLES["p1_baked"]), [motion.FLAG_EVERY_FRAME])
        self.assertEqual(motion.flags(SAMPLES["p1_good"]), [])
        self.assertNotIn("bake", "\n".join(motion.report_lines(SAMPLES["p1_baked"])).lower())


class Grading(unittest.TestCase):
    cfg = SimpleNamespace(pseudonymize=True, video_grading=True, blend_vision=True,
                          max_images_per_student=8, model="opus", vision_model="sonnet",
                          claude_timeout_s=60)

    def grade(self, sample, points, instructions="", cfg=None, rows=BALL):
        seen = {}

        def fake_run(prompt, **kw):
            seen["prompt"] = prompt
            return ClaudeResult(text="{}", data={
                "criteria": [{"id": c["id"], "points": p, "rationale": "Claude's reason."}
                             for c, p in zip(rows, points)],
                "comment": "Speed up into the floor.", "flags": [], "confidence": "high",
                "needs_human": False, "needs_human_reason": ""})

        def fake_edit(fields, cfg, kind):
            seen["edited"] = set(fields)
            return fields, {}

        with mock.patch.object(grader.llm, "run", side_effect=fake_run), \
                mock.patch.object(grader.humanize, "enabled", return_value=True), \
                mock.patch.object(grader.humanize, "humanize_fields", side_effect=fake_edit):
            out = grader.grade_one(cfg or self.cfg, {"name": "Project 1", "points_possible": 100},
                                   rows, entry_for(sample), instructions,
                                   pseud=Pseudonymizer([{"id": 7, "name": NAME}]))
        return out, seen

    def test_the_measurement_decides_and_says_why(self):
        out, seen = self.grade("p1_eased_floor", (20, 25, 15, 15, 15, 10))
        self.assertEqual(out["scores"]["c1"], 0)
        self.assertEqual(out["total"], 75)
        self.assertTrue(out["rationales"]["c1"].startswith("Measured from the .blend: 0 of 4"))
        self.assertIn("already scored from the motion", seen["prompt"])
        self.assertNotIn("rationale:c1", seen["edited"])

    def test_a_row_claude_left_out_still_has_its_measured_points(self):
        out, _ = self.grade("p1_good", (20,))
        self.assertEqual(out["total"], 100)
        self.assertFalse(out["needs_human"])

    def test_a_row_the_file_does_not_settle_stays_with_claude(self):
        out, _ = self.grade("p1_mesh_text", (0, 0, 0, 0, 0, 5))
        self.assertEqual(out["scores"]["c5"], 5)
        self.assertEqual(out["rationales"]["c5"], "Claude's reason.")

    def test_your_instructions_can_still_change_a_measured_row(self):
        out, seen = self.grade("p1_two_bounces", (20, 25, 15, 15, 15, 10),
                               instructions="Three landings is plenty, don't dock for height.")
        self.assertEqual(out["scores"]["c0"], 20)
        self.assertIn("measured 10", " ".join(out["flags"]))
        self.assertIn("follow the instructions", seen["prompt"])

    def test_the_name_on_screen_does_not_leave_the_computer(self):
        _, seen = self.grade("p1_good", (20, 25, 15, 15, 15, 10))
        self.assertNotIn("Jordan", seen["prompt"])
        self.assertNotIn("Reyes", seen["prompt"])
        _, seen = self.grade("p4_good", (15, 25, 20, 10, 10, 20), rows=REEL)
        self.assertNotIn("jordan@example.com", seen["prompt"])

    def test_every_frame_keys_are_flagged_and_cost_nothing(self):
        out, seen = self.grade("p1_baked", (20, 25, 15, 15, 15, 10))
        self.assertEqual(out["total"], 100)
        self.assertIn(motion.FLAG_EVERY_FRAME, out["flags"])
        self.assertNotIn(motion.FLAG_EVERY_FRAME, seen["prompt"])

    def test_switched_off_every_row_is_claudes(self):
        off = SimpleNamespace(**vars(self.cfg), motion_scoring=False)
        out, seen = self.grade("p1_eased_floor", (20, 25, 15, 15, 15, 10), cfg=off)
        self.assertEqual(out["total"], 100)
        self.assertNotIn("already scored", seen["prompt"])


class TheBlenderPass(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def result(self, **stats):
        return {"ok": True, "stats": {"counts": {"objects": 1}, **stats}}

    def test_the_numbers_reach_the_part_and_the_report(self):
        part = {}
        blender.apply_result(part, self.result(motion=SAMPLES["p1_good"]), self.tmp, "7", "b", "b.blend")
        self.assertEqual(part["data"]["motion"], SAMPLES["p1_good"])
        self.assertIn("lands 4 times", part["text"])

    def test_a_still_model_reads_as_it_always_did(self):
        with_, without = {}, {}
        blender.apply_result(with_, self.result(motion=None), self.tmp, "7", "b", "b.blend")
        blender.apply_result(without, self.result(), self.tmp, "7", "b", "b.blend")
        self.assertEqual(with_, without)
        self.assertNotIn("motion", with_["data"])

    def test_a_reel_is_not_called_an_empty_scene(self):
        part = {}
        blender.apply_result(part, {**self.result(motion=SAMPLES["p4_good"]), "empty_scene": True},
                             self.tmp, "7", "r", "r.blend")
        self.assertFalse(part["data"]["empty_scene"])
        self.assertNotIn("no mesh objects", part["text"])

    def test_only_animated_files_from_before_are_read_again(self):
        moving, still = {"animation": {"keyframes": 9}}, {"animation": {"keyframes": 0}}
        self.assertTrue(blender._motion_unread({"stats": moving}))
        self.assertFalse(blender._motion_unread({"stats": {**moving, "motion": None}}))
        self.assertFalse(blender._motion_unread({"stats": still}))

    def run_out_of_time(self, write):
        out = self.tmp / "out"
        out.mkdir(exist_ok=True)
        proc = mock.Mock()

        def communicate(timeout=None):
            if timeout is None:
                return "", None
            if write:
                (out / "stats.json").write_text(json.dumps(self.result(motion={
                    "fps": 24, "frames": [1, 2], "seconds": 1, "unmeasured": "ran out of time"})),
                    encoding="utf-8")
            raise subprocess.TimeoutExpired("blender", timeout)

        proc.communicate.side_effect = communicate
        with mock.patch.object(blender, "find_blender", return_value="blender"), \
                mock.patch.object(blender.subprocess, "Popen", return_value=proc):
            return blender.extract(self.tmp / "heavy.blend", out, timeout_s=1)

    def test_running_out_of_time_on_the_motion_keeps_the_rest(self):
        self.assertIn("motion", self.run_out_of_time(write=True)["stats"])

    def test_running_out_of_time_before_the_report_is_still_an_error(self):
        with self.assertRaises(blender.BlenderError):
            self.run_out_of_time(write=False)
        # An older report in the folder is not this run's.
        (self.tmp / "out" / "stats.json").write_text("{}", encoding="utf-8")
        with self.assertRaises(blender.BlenderError):
            self.run_out_of_time(write=False)


if __name__ == "__main__":
    unittest.main()
