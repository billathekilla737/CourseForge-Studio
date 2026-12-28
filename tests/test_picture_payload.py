"""What is sent, what the prompt says is sent, and what the page says was sent.

The grader tests fake llm.run, so for a while a student with eight screenshots
and a video was graded with no frames at all: the backends cut the list of
pictures after the prompt had described it. These read the payload itself, on
both backends: the NDJSON written to `claude -p`, and the arguments of
messages.create. Every picture is told apart by its own bytes.

No video library is needed. The readings are put where videoread keeps them.
What a question about a student sends is in test_ask_payload.py, which uses the
same stand-ins.
"""
import base64
import hashlib
import io
import json
import os
import re
import sys
import tempfile
import threading
import types
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from PIL import Image

try:
    import pikepdf  # noqa: F401  Loaded once here: patch.dict(sys.modules) would drop
except ImportError:  # it after a test, and its second import ends the process.
    pass

from courseforge import claude_cli, grader, llm, nicknames, videoread
from courseforge.pseudonym import Pseudonymizer

REPLY = json.dumps({"criteria": [{"id": "c1", "points": 8, "rationale": "Fine."}],
                    "comment": "Good.", "flags": [], "confidence": "high",
                    "needs_human": False, "needs_human_reason": ""})
RUBRIC = [{"id": "c1", "label": "Content", "points": 10, "detail": "", "ratings": []}]


def picture(path: Path, shade: int, size=(24, 16)) -> Path:
    """A picture whose bytes no other picture in the test has."""
    Image.new("RGB", size, (shade % 256, shade // 256, 77)).save(path)
    return path


# ----------------------------------------------------------- the two backends
class _Stdin:
    def __init__(self, sent):
        self.sent, self.closed = sent, threading.Event()

    def write(self, text):
        self.sent.append(text)

    def close(self):
        self.closed.set()


class ClaudeProcess:
    """Stands in for `claude -p`: keeps what was written to it, then answers."""
    sent: list
    commands: list
    reply = REPLY
    returncode = 0

    def __init__(self, cmd, **kw):
        self.args, self.stderr = cmd, io.StringIO("")
        self.stdin, self.stdout = _Stdin(self.sent), self._answer()
        self.commands.append(cmd)

    def _line(self):
        reply = self.reply
        if callable(reply):
            reply = reply(json.loads(self.sent[-1])["message"]["content"])
        return json.dumps({"type": "result", "result": reply, "is_error": False}) + "\n"

    def _answer(self):
        self.stdin.closed.wait(10)
        yield self._line()

    def communicate(self, text=None, timeout=None):
        self.sent.append(text)
        return self._line(), ""

    def wait(self, timeout=None):
        return 0

    def kill(self):
        pass


def anthropic_module(sent, reply=REPLY):
    """Stands in for the SDK: keeps what messages.create was called with."""
    mod = types.ModuleType("anthropic")
    for name in ("AuthenticationError", "RateLimitError", "APIStatusError",
                 "APIConnectionError"):
        setattr(mod, name, type(name, (Exception,), {}))

    class Anthropic:
        def __init__(self, api_key=None):
            self.messages = self

        def with_options(self, **kw):
            return self

        def create(self, **kw):
            sent.append(kw)
            text = reply(kw["messages"][0]["content"]) if callable(reply) else reply
            return SimpleNamespace(stop_reason="end_turn", id="msg",
                                   content=[SimpleNamespace(type="text", text=text)],
                                   usage=SimpleNamespace(input_tokens=1, output_tokens=1))

    mod.Anthropic = Anthropic
    return mod


class ViaTheCli:
    """Mixed into a TestCase: every llm.run call is caught at the process."""
    def listen(self, reply=REPLY):
        sent, commands = [], []
        process = type("Process", (ClaudeProcess,),
                       {"sent": sent, "commands": commands,
                        "reply": staticmethod(reply) if callable(reply) else reply})
        for patch in (mock.patch.object(claude_cli.subprocess, "Popen", process),
                      mock.patch.object(claude_cli, "cli_path", lambda: "claude"),
                      mock.patch.object(llm, "_cfg", SimpleNamespace(llm_backend="cli"))):
            patch.start()
            self.addCleanup(patch.stop)
        self.contents = lambda: [json.loads(text)["message"]["content"]
                                 if text.startswith("{") else [{"type": "text", "text": text}]
                                 for text in sent]
        self.models = lambda: [cmd[cmd.index("--model") + 1] for cmd in commands]
        self.systems = lambda: [cmd[cmd.index("--append-system-prompt") + 1]
                                for cmd in commands]


class ViaTheApi:
    """The same, caught at messages.create."""
    def listen(self, reply=REPLY):
        sent = []
        cfg = SimpleNamespace(llm_backend="api", anthropic_api_key_env="", api_models={})
        for patch in (mock.patch.dict(sys.modules, anthropic=anthropic_module(sent, reply)),
                      mock.patch.dict(os.environ, ANTHROPIC_API_KEY="not-a-key"),
                      mock.patch.object(llm, "_cfg", cfg)):
            patch.start()
            self.addCleanup(patch.stop)
        self.contents = lambda: [kw["messages"][0]["content"] for kw in sent]
        # "claude-sonnet-5" back to the name the grader asked for.
        self.models = lambda: [kw["model"].split("-")[1] for kw in sent]
        self.systems = lambda: [kw["system"] for kw in sent]


def pictures_in(content) -> list[bytes]:
    return [base64.b64decode(block["source"]["data"])
            for block in content if block["type"] == "image"]


class StudentWork:
    """One student's pictures and videos on disk. Mixed into a TestCase."""
    lead = "7_"                             # how an older sync kept them, all in files/

    def work_in(self, adir: Path, files: Path):
        self.adir, self.files = adir, files
        files.mkdir(parents=True, exist_ok=True)
        self.shades = iter(range(10, 9000, 7))
        self.frames_on = {}                 # a sheet's bytes -> (its video, frames on it)
        self.names = {}                     # the id a grade keeps -> the video's name
        self.cfg = SimpleNamespace(
            pseudonymize=True, video_grading=True, blend_vision=True,
            max_images_per_student=8, model="opus", vision_model="sonnet",
            claude_timeout_s=60, humanize_auto=False, humanize=False)
        patch = mock.patch.object(videoread, "installed", return_value=True)
        self.reader = patch.start()
        self.addCleanup(patch.stop)

    def shots(self, count):
        return [str(picture(self.files / f"{self.lead}shot{i}.png", next(self.shades)))
                for i in range(count)]

    def video(self, name, frames=36, said=True, lines=1):
        """A downloaded video and the reading videoread would have made of it."""
        path = self.files / f"{self.lead}{name}"
        path.write_bytes(name.encode())
        folder = videoread.cache_dir_for(path, self.adir / "video")
        folder.mkdir(parents=True)
        sheets = []
        for start in range(0, frames, 9):
            sheet = picture(folder / f"sheet-{len(sheets) + 1}.png", next(self.shades))
            self.frames_on[sheet.read_bytes()] = (name, min(9, frames - start))
            sheets.append(sheet.name)
        self.names[videoread.key(path)] = name
        spoken = [{"start": 1.0 + 3 * n, "end": 3.0 + 3 * n,
                   "text": "This is Pat Doe talking over my level."} for n in range(lines)]
        (folder / "reading.json").write_text(json.dumps({
            "sig": videoread._sig(path), "file": path.name, "duration": 125.0,
            "frames": frames, "sheets": sheets, "language": "en",
            "transcript": spoken if said else []}), encoding="utf-8")
        return {"label": name, "kind": "video", "path": str(path), "words": 0,
                "text": "", "data": {"playable": True}}


# ------------------------------------------------------------------- grading
class GradingSends(StudentWork):
    """One student, graded for real as far as the wire. Run on each backend."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.work_in(Path(tmp.name), Path(tmp.name) / "files")
        self.listen()

    def grade(self, shots=(), videos=(), text="", **extra):
        entry = {"user_id": "7", "name": "Pat Doe", "pseudonym": "S-007",
                 "status": "submitted", "text": text, "body_text": text,
                 "words": len(text.split()), "images": list(shots),
                 "videos": [v["label"] for v in videos], "sheets": [],
                 "filenames": [v["label"] for v in videos],
                 "_files_dir": str(self.files), "parts": list(videos), **extra}
        out = grader.grade_one(self.cfg, {"name": "Show me", "points_possible": 10}, RUBRIC,
                               entry, "", pseud=Pseudonymizer([{"id": 7, "name": "Pat Doe"}]))
        shown = grader.attach_video_notes(self.cfg, {"7": entry}, {"students": {"7": out}})
        self.page = {p["label"]: p["video_note"] for p in shown["7"]["parts"]
                     if p["kind"] == "video"}
        return out, self.contents()[-1] if self.contents() else []

    def agree(self, out, content, shots=0):
        """Every account of the pictures matches the payload: their labels, the
        prompt, the grade, and the line the page shows beside each video."""
        sent, prompt = pictures_in(content), content[-1]["text"]
        self.assertLessEqual(len(sent), llm.MAX_IMAGES)
        self.assertEqual(out["images_sent"], len(sent))
        self.assertEqual([i for i, b in enumerate(sent) if b not in self.frames_on],
                         list(range(shots)), "the student's own pictures go first")
        if len(sent) > shots:
            self.assertEqual([content[i - 1].get("text") for i, block in enumerate(content)
                              if block["type"] == "image"],
                             [f"Picture {n}:" for n in range(1, len(sent) + 1)])

        self.assertEqual({self.names[v["id"]] for v in out["videos_sent"]}, set(self.page))
        for row in out["videos_sent"]:
            name = self.names[row["id"]]
            page = self.page[name]
            on = [n for n, b in enumerate(sent, start=1)
                  if self.frames_on.get(b, ("", 0))[0] == name]
            frames = sum(self.frames_on[sent[n - 1]][1] for n in on)
            has = sum(count for video, count in self.frames_on.values() if video == name)
            self.assertEqual(row["frames"], frames)
            if row["why"]:
                self.assertEqual(on, [])
                self.assertNotIn(f"## Video: {name}", prompt)
                self.assertIn(name, prompt.split("video you cannot watch: ")[1])
                self.assertEqual(page, f"Not read for this grade: {row['why']}.")
                continue
            note = re.search(rf"^- {re.escape(name)}: .*; (.*)$", prompt, re.M).group(1)
            head, _title, *lines = prompt[prompt.index(f"## Video: {name} ("):
                                          ].split("\n\n")[0].splitlines()
            self.assertTrue(head.endswith(f" long; {note})"), head)
            spoken = [line for line in lines if re.match(r"\[\d+:\d\d", line)]
            self.assertEqual(row["lines"], len(spoken))
            self.assertEqual("its transcript" in page, bool(spoken), page)
            if not on:
                self.assertEqual(note, "no still frames attached")
                self.assertIn("None of its still frames were sent", page)
                continue
            many = f"{frames} still frames" if frames == has else f"{frames} of its {has} still frames"
            self.assertEqual(on, list(range(on[0], on[-1] + 1)))
            self.assertEqual(note, many + (f" on pictures {on[0]} to {on[-1]}" if len(on) > 1
                                           else f" on picture {on[0]}"))
            self.assertIn(many, page)

        read = [row for row in out["videos_sent"] if not row["why"]]
        flag = {(True, True): grader.VIDEO_FLAG, (False, True): grader.VIDEO_FLAG_NO_SPEECH,
                (True, False): grader.VIDEO_FLAG_NO_FRAMES, (False, False): None}[
                    any(row["lines"] for row in read), any(row["frames"] for row in read)]
        self.assertEqual([f for f in out["flags"] if f.startswith("graded from")],
                         [flag] if flag else [])
        return prompt

    # -- the cases that lost frames
    def test_eight_screenshots_and_a_video(self):
        out, content = self.grade(self.shots(8), [self.video("clip.mp4")])
        prompt = self.agree(out, content, shots=8)
        self.assertEqual(out["images_sent"], 12)
        self.assertEqual(out["videos_sent"][0]["frames"], 36)
        self.assertIn("36 still frames on pictures 9 to 12", prompt)
        self.assertIn(grader.VIDEO_FLAG, out["flags"])

    def test_five_screenshots_and_a_video(self):
        out, content = self.grade(self.shots(5), [self.video("clip.mp4")])
        prompt = self.agree(out, content, shots=5)
        self.assertEqual(out["images_sent"], 9)
        self.assertIn("36 still frames on pictures 6 to 9", prompt)

    def test_the_third_of_three_videos_gets_its_frames(self):
        out, content = self.grade(
            videos=[self.video(n) for n in ("one.mp4", "two.mp4", "three.mp4")])
        prompt = self.agree(out, content)
        self.assertEqual([v["frames"] for v in out["videos_sent"]], [36, 36, 36])
        self.assertIn("- three.mp4: its transcript is in the work below; "
                      "36 still frames on pictures 9 to 12", prompt)

    def test_the_most_a_student_can_send_fits_one_message(self):
        videos = [self.video(n) for n in ("one.mp4", "two.mp4", "three.mp4")]
        out, content = self.grade(self.shots(8), videos)
        self.agree(out, content, shots=8)
        self.assertEqual(out["images_sent"], 20)
        self.assertEqual(out["images_sent"], llm.MAX_IMAGES)

    # -- less than everything goes, and everyone is told
    def test_a_short_video_counts_the_frames_it_has(self):
        out, content = self.grade(videos=[self.video("short.mp4", frames=11)])
        self.assertIn("11 still frames on pictures 1 to 2", self.agree(out, content))

    def test_a_silent_video_is_not_said_to_have_a_transcript(self):
        out, content = self.grade(videos=[self.video("clip.mp4", said=False)])
        self.agree(out, content)
        self.assertIn(grader.VIDEO_FLAG_NO_SPEECH, out["flags"])
        self.assertEqual(self.page["clip.mp4"], "Graded from 36 still frames. No speech was "
                                                "heard in it. Watch it to check the score.")

    def test_short_of_room_every_video_still_gets_some(self):
        self.cfg.max_images_per_student = 12
        videos = [self.video(n) for n in ("one.mp4", "two.mp4", "three.mp4")]
        out, content = self.grade(self.shots(12), videos)
        prompt = self.agree(out, content, shots=12)
        self.assertEqual([v["frames"] for v in out["videos_sent"]], [27, 27, 18])
        self.assertIn("18 of its 36 still frames on pictures 19 to 20", prompt)

    def test_no_room_at_all_is_said_not_hidden(self):
        self.cfg.max_images_per_student = 20
        out, content = self.grade(self.shots(20), [self.video("clip.mp4")])
        prompt = self.agree(out, content, shots=20)
        self.assertEqual(out["videos_sent"][0]["frames"], 0)
        self.assertIn("you have seen nothing of what is on the screen", prompt)
        self.assertIn(grader.VIDEO_FLAG_NO_FRAMES, out["flags"])

    def test_no_room_and_no_speech_leaves_it_to_you(self):
        self.cfg.max_images_per_student = 20
        out, content = self.grade(self.shots(20), [self.video("clip.mp4", said=False)])
        self.agree(out, content, shots=20)
        self.assertIn("no room for its still frames", out["videos_sent"][0]["why"])
        self.assertIn("1 video to watch, not part of this grade", out["flags"])

    def test_what_is_said_in_a_long_video_is_shared_too(self):
        """Cut by build_prompt's own limit, it all came off the last video."""
        videos = [self.video(n, lines=900) for n in ("one.mp4", "two.mp4", "three.mp4")]
        out, content = self.grade(videos=videos, text="word " * 15_000)
        prompt = self.agree(out, content)
        cuts = {v["cut"] for v in out["videos_sent"]}
        self.assertEqual(len(cuts), 1)
        cut = cuts.pop()
        self.assertEqual(prompt.count(f"[transcript cut at {cut} for length"), 3)
        self.assertIn(f"three.mp4: its transcript is in the work below, as far as {cut};", prompt)
        self.assertIn(f"its transcript as far as {cut} and 36 still frames", self.page["three.mp4"])
        self.assertEqual(prompt.count("[...truncated for length...]"), 1)    # the writing
        self.assertLess(len(prompt), 125_000)

    def test_scene_reports_do_not_push_out_what_is_said(self):
        """They go ahead of the writing, and come out of its room."""
        videos = [self.video(n, lines=900) for n in ("one.mp4", "two.mp4", "three.mp4")]
        scenes = [{"label": f"chair{n}.blend", "kind": "blend", "path": f"/x/chair{n}.blend",
                   "text": f"Blender scene report for chair{n}.blend\n" + "Lid 4 faces\n" * 200
                           + f"end of scene {n}"} for n in range(1, 4)]
        out, content = self.grade(videos=videos, text="word " * 15_000,
                                  parts=[*videos, *scenes])
        prompt = self.agree(out, content)
        for scene in scenes:
            self.assertIn(f"--- {scene['label']} ---\n{scene['text']}\n", prompt)
        self.assertEqual(prompt.count("[...truncated for length...]"), 1)    # the writing
        self.assertEqual(len(re.findall(r"^\[transcript cut at", prompt, re.M)), 3)
        self.assertLess(len(prompt), 125_000)

    def test_a_fourth_video_is_yours_to_watch(self):
        videos = [self.video(f"clip{n}.mp4") for n in range(1, 5)]
        out, content = self.grade(videos=videos)
        self.agree(out, content)
        self.assertEqual([bool(v["why"]) for v in out["videos_sent"]],
                         [False, False, False, True])
        self.assertIn("1 video to watch, not part of this grade", out["flags"])

    def test_switched_off_nothing_of_a_video_is_sent(self):
        self.cfg.video_grading = False
        out, content = self.grade(self.shots(2), [self.video("clip.mp4")],
                                  text="My write-up of the level I built.")
        prompt = self.agree(out, content, shots=2)
        self.assertNotIn("talking over", prompt)
        self.assertNotIn("still frames", prompt)
        self.assertIn("switched off", out["videos_sent"][0]["why"])

    def test_more_screenshots_than_go_are_owned_up_to(self):
        out, content = self.grade(self.shots(10), [self.video("clip.mp4")])
        prompt = self.agree(out, content, shots=8)
        self.assertIn("2 more pictures came with this submission than are attached", prompt)

    # -- a picture that needs work first, or cannot be sent
    def test_a_picture_that_cannot_be_sent_takes_no_place(self):
        shots = self.shots(5)
        broken = self.files / "7_photo.heic"
        broken.write_bytes(b"not a picture Pillow can open")
        out, content = self.grade([shots[0], str(broken), *shots[1:]],
                                  [self.video("clip.mp4")])
        prompt = self.agree(out, content, shots=5)
        self.assertIn("36 still frames on pictures 6 to 9", prompt)
        self.assertIn("1 more picture came with this submission", prompt)

    def test_nothing_but_pictures_that_cannot_be_sent_is_yours(self):
        """Claude was told the work was in the attached images, with none."""
        gone = str(self.files / "7_shot.png")
        out, content = self.grade([gone])
        self.assertEqual(content, [], "no call is made")
        self.assertIsNone(out["total"])
        self.assertEqual(out["unscored_reason"], "1 picture could not be sent to Claude - "
                         "re-sync and re-grade, or grade this student yourself")
        _out, content = self.grade([gone], text="See the screenshot.")
        prompt = content[-1]["text"]
        self.assertNotIn("the student's work is in the attached images", prompt)
        self.assertIn("1 more picture came with this submission than are attached", prompt)

    def test_an_oversized_picture_is_shrunk_and_sent(self):
        shots = self.shots(3)
        with mock.patch.object(claude_cli, "MAX_IMAGE_BYTES", 3000):
            big = self.files / "7_photo.png"
            Image.effect_noise((64, 64), 90).save(big)
            self.assertGreater(big.stat().st_size, 3000)
            out, content = self.grade([*shots, str(big)])
        self.assertEqual(len(pictures_in(content)), 4)
        self.assertEqual(out["images_sent"], 4)
        self.assertNotIn(big.read_bytes(), pictures_in(content))

    # -- the other picture that is described
    def test_a_contact_sheet_is_described_only_when_it_goes(self):
        picture(self.files / "contact.png", next(self.shades))
        for vision, count in ((True, 1), (False, 0)):
            self.cfg.blend_vision = vision
            out, content = self.grade(text="My notes.", sheets=["contact.png"])
            self.assertEqual(len(pictures_in(content)), count)
            self.assertEqual(out["images_sent"], count)
            self.assertEqual("attached contact sheet" in content[-1]["text"], vision)

    # -- names
    def test_a_name_in_a_file_that_will_not_open_goes_nowhere(self):
        _out, content = self.grade(self.shots(1), text="My write-up. " * 30,
                                   filenames=["Pat_Doe_essay.docx"],
                                   unreadable=["Pat_Doe_essay.docx"])
        prompt = content[-1]["text"]
        self.assertIn("could not be converted to text: S-", prompt)
        self.assertNotIn("Doe", prompt)

    def test_a_name_in_a_video_file_goes_nowhere(self):
        """Not to the model, and not into the grade, which travels to Canvas
        when an assignment is handed off."""
        videos = [self.video(f"Pat_Doe_level{n}.mp4") for n in range(1, 5)]
        Path(videos[2]["path"]).write_bytes(b"changed since it was read")
        with mock.patch.object(videoread, "_frames", side_effect=OSError(
                28, "No space left on device", videos[2]["path"])):
            out, content = self.grade(videos=videos)
        prompt = content[-1]["text"]
        self.assertIn("level4", prompt)
        self.assertIn("No space left on device", json.dumps(out))
        for name in ("Pat", "Doe"):
            self.assertNotIn(name, prompt)
            self.assertNotIn(name, json.dumps(out))

    def test_a_name_over_a_files_text_goes_nowhere(self):
        """A sync puts each file's name above its text, and a scene report says
        whose .blend it read."""
        nicknames.bind(self.adir)
        self.addCleanup(nicknames.bind, None)
        nicknames.current().write({"7": {"nickname": "Patty", "updated": ""}})
        _out, content = self.grade(
            text="--- Pat_Doe_essay.docx ---\nPatty here. My map is Patty_map.png, from "
                 "Level_1.Pat_Doe.\n\nBlender scene report for Pat_Doe_chair.blend",
            filenames=["Pat_Doe_essay.docx", "Patty_map.png", "Level_1.Pat_Doe",
                       "Pat_Doe_chair.blend", "PatDoe2.png", "pdoe_old.png"])
        prompt = content[-1]["text"]
        names = r"(?:patdoe|pdoe|(?<![a-z])(?:pat|doe|patty)(?![a-z]))"
        self.assertEqual(re.findall(f".*{names}.*", prompt, re.I), [])
        self.assertIn("S-001 chair.blend, S-001 2.png, S-001 old.png", prompt)
        self.assertIn("--- S-001 essay.docx ---\nS-001 here. My map is S-001 map.png, from "
                      "Level_1.S-001.\n\nBlender scene report for S-001 chair.blend", prompt)


class GradingThroughTheCli(ViaTheCli, GradingSends, unittest.TestCase):
    pass


class GradingThroughTheApi(ViaTheApi, GradingSends, unittest.TestCase):
    pass


# ------------------------------------------------------------- the transport
class NothingIsDroppedOnTheWay:
    """A picture handed to a backend is sent, or the call is refused."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.listen()

    def pictures(self, count):
        return [picture(self.dir / f"p{i}.png", 20 + i) for i in range(count)]

    def test_a_full_message_arrives_whole_and_in_order(self):
        given = self.pictures(llm.MAX_IMAGES)
        llm.run("look", images=given)
        self.assertEqual(pictures_in(self.contents()[0]), [p.read_bytes() for p in given])

    def test_one_too_many_is_refused(self):
        with self.assertRaises(llm.ClaudeError):
            llm.run("look", images=self.pictures(llm.MAX_IMAGES + 1))
        self.assertEqual(self.contents(), [])

    def test_a_missing_picture_is_refused(self):
        with self.assertRaises(llm.ClaudeError) as caught:
            llm.run("look", images=[*self.pictures(2), self.dir / "7_pat_doe.png"])
        self.assertEqual(self.contents(), [])
        self.assertNotIn("doe", str(caught.exception), "it is saved with the grade")

    def test_each_goes_out_as_what_it_is(self):
        """The label came from the file's name. A BMP in a .png, or a WebP
        saved as .jpg, was sent as something it isn't."""
        shot = Image.effect_noise((40, 30), 60).convert("RGB")
        names = []
        for name, kind in (("a.png", "PNG"), ("b.jpg", "JPEG"), ("c.jpg", "WEBP"),
                           ("d.jpg", "PNG"), ("e.png", "BMP"), ("f.png", "TIFF"),
                           ("g.png", "GIF"), ("h", "PNG")):
            shot.save(self.dir / name, kind)
            names.append(self.dir / name)
        self.assertEqual(llm.sendable(names), names)
        llm.run("look", images=names)
        sent = [b["source"] for b in self.contents()[0] if b["type"] == "image"]
        really = ["image/" + Image.open(io.BytesIO(base64.b64decode(s["data"]))).format.lower()
                  for s in sent]
        self.assertEqual([s["media_type"] for s in sent], really)
        self.assertEqual(really, ["image/png", "image/jpeg", "image/webp", "image/png",
                                  "image/jpeg", "image/jpeg", "image/gif", "image/png"])

    def test_sendable_is_what_gets_through(self):
        (self.dir / "bad.heic").write_bytes(b"nothing")
        given = [self.dir / "gone.png", self.dir / "bad.heic", *self.pictures(25)]
        chosen = llm.sendable(given)
        self.assertEqual(chosen, given[2:2 + llm.MAX_IMAGES])
        self.assertEqual(llm.sendable(given, 3), given[2:5])
        llm.run("look", images=chosen)
        self.assertEqual(len(pictures_in(self.contents()[0])), llm.MAX_IMAGES)


class TransportThroughTheCli(ViaTheCli, NothingIsDroppedOnTheWay, unittest.TestCase):
    pass


class TransportThroughTheApi(ViaTheApi, NothingIsDroppedOnTheWay, unittest.TestCase):
    pass


class TheLimit(unittest.TestCase):
    def test_it_stays_where_pictures_keep_their_size(self):
        """Past twenty in one request, the API holds every picture to a smaller
        size, and a contact sheet from a phone held upright is over it."""
        self.assertEqual(llm.MAX_IMAGES, 20)

    def test_it_holds_the_usual_most_a_student_sends(self):
        from courseforge.config import Config
        per_video = -(-videoread.FRAMES // videoread.GRID ** 2)
        self.assertEqual(grader.VIDEO_SHEETS_MAX, grader.VIDEOS_READ_MAX * per_video)
        self.assertLessEqual(Config().max_images_per_student + grader.VIDEO_SHEETS_MAX,
                             llm.MAX_IMAGES)


# ------------------------------------------------- the other batches of pictures
class AltTextSends:
    """The list in the prompt and the pictures beside it are the same length,
    in the same order. One short, and every later description goes to the
    wrong picture."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.listen(lambda content: json.dumps({"alts": [
            {"n": n, "alt": self.words_for(data)}
            for n, data in enumerate(pictures_in(content), 1)]}))

    @staticmethod
    def words_for(data):
        """A description only this picture could have been given."""
        return "a picture known as " + hashlib.sha256(data).hexdigest()[:10]

    def listed(self, content):
        prompt = content[-1]["text"]
        return re.findall(r"^\d+\. .*$", prompt[prompt.index("\nPictures:"):], re.M)

    def check(self, given):
        contents = self.contents()
        sent = [picture for content in contents for picture in pictures_in(content)]
        self.assertCountEqual(sent, [p.read_bytes() for p in given])
        for content in contents:
            self.assertEqual(len(self.listed(content)), len(pictures_in(content)))
        self.assertEqual(max(len(pictures_in(c)) for c in contents), 10)

    def test_word_and_powerpoint(self):
        from courseforge.docs import describe, gateway
        given = [picture(self.dir / f"{i}.png", 20 + i) for i in range(12)]
        kind = gateway.KINDS["docx"]
        item = gateway.Item({"id": 1, "display_name": "week1.docx"}, self.dir, kind, report={
            "images": [{"key": f"k{i}", "path": str(p), "hash": f"h{i}", "needs_alt": True}
                       for i, p in enumerate(given)]}, fixes={})
        app = SimpleNamespace(cfg=SimpleNamespace(describe_model="sonnet"))
        out = describe.describe_item(app, "1", kind, item)
        self.assertEqual(out["errors"], [])
        self.assertEqual(out["described"], 12)
        self.check(given)
        saved = json.loads(item.fixes_path.read_text(encoding="utf-8"))["alts"]
        self.assertEqual(saved,
                         {f"k{i}": self.words_for(p.read_bytes()) for i, p in enumerate(given)})

    def test_pdf(self):
        from courseforge.pdf import course_pdfs
        wd = self.dir / "pdf"
        (wd / "101").mkdir(parents=True)
        given = [picture(self.dir / f"{i}.png", 20 + i) for i in range(12)]
        (wd / "alt-todo.json").write_text(json.dumps({
            f"h{i}": {"png": str(p), "kind": "image", "used_by": [{"file": f"file{i}.pdf"}]}
            for i, p in enumerate(given)}), encoding="utf-8")
        app = SimpleNamespace(cfg=SimpleNamespace(describe_model="sonnet"),
                              course_dir=lambda cid: self.dir)
        with mock.patch.object(course_pdfs.engine, "collect_alt_todo"), \
                mock.patch.object(course_pdfs.tools, "wire_env"), \
                mock.patch.object(course_pdfs, "apply_and_verify", return_value={}):
            out = course_pdfs.describe(app, "1")
        self.assertEqual(out["errors"], [])
        self.assertEqual(out["described"], 12)
        self.check(given)
        saved = json.loads((wd / "alt.json").read_text(encoding="utf-8"))
        self.assertEqual(saved,
                         {f"h{i}": self.words_for(p.read_bytes()) for i, p in enumerate(given)})


class AltTextThroughTheCli(ViaTheCli, AltTextSends, unittest.TestCase):
    pass


class AltTextThroughTheApi(ViaTheApi, AltTextSends, unittest.TestCase):
    pass


if __name__ == "__main__":
    unittest.main()
