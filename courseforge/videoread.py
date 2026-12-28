"""Read a student's video the only way a model can: what is said, and what is
on screen.

Claude takes pictures and text, not video. So a recording becomes two things a
model can read. The audio becomes a transcript, made on this computer by
faster-whisper; the sound never leaves the machine. The picture becomes still
frames spread evenly through the video, tiled into a few contact sheets with
each frame's time stamped on it, so the model knows when it saw what.

That is snapshots, not watching: no motion, no tone of voice, no timing. The
prompt says so, and the grade says it came from a reading of the video.

Both are slow next to everything else the grader does, so they are kept beside
the assignment in video/ and redone only when the file changes.

The libraries are optional (`video` in pyproject.toml, `video_reader` in
tools.py). Without them every video is left for the instructor to watch.
"""
from __future__ import annotations

import glob
import hashlib
import importlib.metadata
import importlib.util
import json
import threading
from pathlib import Path

from . import folders

VERSION = 1                    # bump to redo every cached reading
FRAMES = 36                    # spread evenly through the video
GRID = 3                       # 3 x 3 frames on each contact sheet
TILE_W = 512                   # wide enough to read on-screen text in a game UI
MAX_SECONDS = 3 * 60 * 60      # past this it is not a class video; leave it to a person
WHISPER_MODEL = "base"         # small and quick on a CPU; downloaded on first use
# huggingface.co lists the model and hands the file itself to a server at hf.co,
# so a network that allows sites by name has to allow both.
MODEL_SITES = "huggingface.co and hf.co"
HEARD_AT = 16000               # samples a second, what the speech model takes
PACKAGE = "faster-whisper"     # what pip installs; PyAV (av) comes with it
LIBRARIES = ("faster_whisper", "av")

_whisper = None
_whisper_lock = threading.Lock()


class Unreadable(RuntimeError):
    """The video could not be read. The message says why in a few words, and
    never names the file: it is kept with the grade, and students name files
    after themselves."""


def installed() -> bool:
    """Whether this computer has the libraries that read video. Looks without
    loading them, because the page asks each time an assignment is opened."""
    return all(importlib.util.find_spec(name) for name in LIBRARIES)


def version() -> str:
    try:
        return importlib.metadata.version(PACKAGE)
    except importlib.metadata.PackageNotFoundError:
        return ""


def check() -> dict:
    """For doctor. Unlike installed(), this loads the libraries, so ones that
    are there but broken say so, and looks for the speech model on disk."""
    try:
        import av  # noqa: F401
        import faster_whisper
    except Exception as exc:                      # noqa: BLE001  a missing DLL, say
        return {"ok": False, "detail": f"{type(exc).__name__}: {exc}", "model": False}
    try:
        folder = faster_whisper.download_model(WHISPER_MODEL, local_files_only=True)
        model = (Path(folder) / "model.bin").is_file()
    except Exception:                             # noqa: BLE001  not downloaded yet
        model = False
    return {"ok": True, "detail": "", "model": model}


def _stamp(seconds: float) -> str:
    s = int(max(0, seconds))
    h, rest = divmod(s, 3600)
    m, s = divmod(rest, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def _sig(path: Path) -> str:
    st = path.stat()
    return f"{VERSION}:{st.st_size}:{st.st_mtime_ns}"


def key(video) -> str:
    """A short id for one of a student's files, the same on every computer
    that has it. Another student's file can have the same one."""
    return hashlib.sha1(Path(video).name.encode("utf-8")).hexdigest()[:10]


def cache_dir_for(video: Path, root: Path) -> Path:
    """video/<stem>-<hash>/ under the assignment: one folder per student's file.

    The student's id is in the hash because two of them can both turn in a
    clip.mp4. By name alone the second reading replaced the first, and two made
    side by side put one student's frames under the other's transcript.
    """
    whose = f"{folders.id_of(video.parent)}/{video.name}"
    return root / f"{video.stem[:40]}-{hashlib.sha1(whose.encode('utf-8')).hexdigest()[:10]}"


def cached(video: Path, root: Path) -> dict | None:
    """The reading already on disk for this exact file, or None. Never computes."""
    hit = _reading_in(cache_dir_for(video, root), video)
    if hit:
        return hit
    # An older version kept it by the file's name alone. That one is still good
    # unless another student here has a file of the same name.
    hit = _reading_in(root / f"{video.stem[:40]}-{key(video)}", video)
    alike = video.parent.parent.glob(f"*/{glob.escape(video.name)}") if hit else ()
    return None if any(other != video for other in alike) else hit


def _reading_in(folder: Path, video: Path) -> dict | None:
    try:
        meta_path = folder / "reading.json"
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        if meta.get("sig") != _sig(video):
            return None
        sheets = [meta_path.parent / name for name in meta.get("sheets") or []]
        if not all(sheet.is_file() for sheet in sheets):
            return None                           # cleared out by hand: read it again
        meta["sheets"] = [str(sheet) for sheet in sheets]
        return meta
    except (OSError, ValueError):
        return None


# ------------------------------------------------------------------- frames
def _rotate(image, frame):
    # Phone recordings are stored sideways with a note to turn them. Without
    # this every portrait video reads as a picture lying on its side.
    turn = int(getattr(frame, "rotation", 0) or 0) % 360
    return image.rotate(turn, expand=True) if turn else image


def _frames(video: Path, count: int) -> tuple[float, list]:
    import av                                     # ships with faster-whisper
    try:
        container = av.open(str(video))
    except Exception as exc:                      # noqa: BLE001
        # Not str(exc), which has the whole path in it.
        raise Unreadable("the file could not be opened as video ("
                         f"{getattr(exc, 'strerror', None) or type(exc).__name__})") from None
    with container:
        streams = [s for s in container.streams if s.type == "video"]
        if not streams:
            raise Unreadable("the file has sound but no picture")
        stream = streams[0]
        if stream.duration and stream.time_base:
            duration = float(stream.duration * stream.time_base)
        else:
            duration = float(container.duration or 0) / 1_000_000
        if duration <= 0:
            raise Unreadable("the file does not say how long it is")
        if duration > MAX_SECONDS:
            raise Unreadable(f"it is {_stamp(duration)} long, and the limit is "
                             f"{_stamp(MAX_SECONDS)}")
        # Centre of each slice, so the first frame is not a black title card
        # and the last is not the stop-recording click.
        wanted = [duration * (i + 0.5) / count for i in range(count)]
        out = []
        base = float(stream.start_time * stream.time_base) if stream.start_time else 0.0
        for at in wanted:
            try:
                container.seek(int((base + at) / stream.time_base), stream=stream,
                               backward=True, any_frame=False)
                for frame in container.decode(stream):
                    t = float(frame.pts * stream.time_base) - base if frame.pts is not None else at
                    if t + 1e-3 >= at or t < 0:
                        out.append((at, _rotate(frame.to_image(), frame)))
                        break
            except Exception:                     # noqa: BLE001  one bad seek is one gap
                continue
        if not out:
            raise Unreadable("no picture in it could be read")
        return duration, out


def _sheets(frames: list, folder: Path) -> list[str]:
    from PIL import Image, ImageDraw
    names = []
    per = GRID * GRID
    for n, start in enumerate(range(0, len(frames), per), start=1):
        batch = frames[start:start + per]
        tiles = []
        for at, image in batch:
            image = image.convert("RGB")
            h = max(1, round(image.height * TILE_W / max(1, image.width)))
            tiles.append((at, image.resize((TILE_W, min(h, TILE_W * 2)))))
        tile_h = max(t.height for _, t in tiles)
        rows = (len(tiles) + GRID - 1) // GRID
        sheet = Image.new("RGB", (TILE_W * GRID, tile_h * rows), (20, 20, 20))
        draw = ImageDraw.Draw(sheet)
        for i, (at, tile) in enumerate(tiles):
            x, y = (i % GRID) * TILE_W, (i // GRID) * tile_h
            sheet.paste(tile, (x, y))
            label = _stamp(at)
            draw.rectangle((x, y, x + 12 + 9 * len(label), y + 22), fill=(0, 0, 0))
            draw.text((x + 6, y + 5), label, fill=(255, 230, 80))
        name = f"sheet-{n}.jpg"
        sheet.save(folder / name, "JPEG", quality=82)
        names.append(name)
    return names


# --------------------------------------------------------------- transcript
def _model():
    global _whisper
    if _whisper is None:
        from faster_whisper import WhisperModel
        try:
            _whisper = WhisperModel(WHISPER_MODEL, device="cpu", compute_type="int8")
        except Exception as exc:                  # noqa: BLE001  offline, or blocked
            raise Unreadable(
                "the speech model could not be loaded; the first video downloads it, so "
                f"this computer has to be able to reach {MODEL_SITES} ({type(exc).__name__})"
            ) from exc
    return _whisper


def _has_audio(video: Path) -> bool:
    import av
    try:
        with av.open(str(video)) as container:
            return any(s.type == "audio" for s in container.streams)
    except Exception as exc:                      # noqa: BLE001
        raise SoundUnread(type(exc).__name__) from exc


class SoundUnread(Exception):
    """There may be speech here, and this computer could not hear it."""


def _sound(video: Path):
    """The sound track as the speech model takes it: one channel of floats.

    Decoded here, not by faster-whisper: 1.2.1 opens a file with an option that
    PyAV 19 no longer has, and pip installs the two together on Python 3.12 and
    later, so every video with sound failed.
    """
    import av
    import numpy as np
    # 16-bit until the end: mixed to one channel as floats, a loud stereo
    # recording goes past full scale.
    resampler = av.AudioResampler(format="s16", layout="mono", rate=HEARD_AT)
    pieces = []

    def keep(frame) -> None:
        pieces.extend(f.to_ndarray().reshape(-1) for f in resampler.resample(frame)
                      if f is not None)

    with av.open(str(video)) as container:
        for packet in container.demux(audio=0):
            try:
                frames = packet.decode()
            except av.error.InvalidDataError:     # a damaged moment is a short gap
                continue
            for frame in frames:
                frame.pts = None                  # out-of-order times would stop it
                keep(frame)
    if pieces:
        keep(None)                                # the last of what it was holding
    if not pieces:
        return np.zeros(0, np.float32)
    return np.concatenate(pieces).astype(np.float32) / 32768


def _transcribe(video: Path) -> tuple[list[dict], str]:
    """Timed lines of what is said. Empty for a recording with no sound."""
    if not _has_audio(video):
        return [], ""
    # One at a time: the grader runs students in parallel, and two of these at
    # once on the same CPU is slower than one after the other.
    with _whisper_lock:
        model, sound = _model(), _sound(video)
        if not len(sound):
            raise SoundUnread("nothing in the track could be decoded")
        segments, info = model.transcribe(sound, vad_filter=True)
        lines = [{"start": round(s.start, 1), "end": round(s.end, 1),
                  "text": s.text.strip()} for s in segments if s.text.strip()]
        return lines, getattr(info, "language", "") or ""


# --------------------------------------------------------------------- read
def read(video: Path, root: Path, progress=None) -> dict:
    """Transcript and contact sheets for one video, from the cache when the
    file has not changed. Raises Unreadable when it cannot be opened."""
    video = Path(video)
    hit = cached(video, root)
    if hit:
        return hit
    folder = cache_dir_for(video, root)
    folder.mkdir(parents=True, exist_ok=True)
    say = progress or (lambda *_: None)
    say(f"taking still frames from {video.name}")
    duration, frames = _frames(video, FRAMES)
    sheets = _sheets(frames, folder)
    say(f"transcribing {_stamp(duration)} of audio from {video.name} on this computer")
    unheard = False
    try:
        transcript, language = _transcribe(video)
    except SoundUnread:
        transcript, language, unheard = [], "", True
    meta = {"sig": _sig(video), "file": video.name, "duration": round(duration, 1),
            "frames": len(frames), "sheets": sheets, "language": language,
            "transcript": transcript, **({"sound_unread": True} if unheard else {})}
    (folder / "reading.json").write_text(json.dumps(meta, indent=1), encoding="utf-8")
    return cached(video, root) or meta


def pick_sheets(reading: dict, count: int) -> tuple[list[str], int]:
    """`count` of a video's contact sheets, and how many frames are on them.

    When they cannot all go, the ones that do are spread over the whole video:
    its opening minutes are the least telling part to be left with.
    """
    sheets, frames = reading.get("sheets") or [], int(reading.get("frames") or 0)
    count = max(0, min(count, len(sheets)))
    picked = [int((i + 0.5) * len(sheets) / count) for i in range(count)]
    per = GRID * GRID
    return ([sheets[i] for i in picked],
            sum(max(0, min(per, frames - per * i)) for i in picked))


def spoken(reading: dict, limit: int = 0) -> tuple[list[str], str]:
    """The transcript as timed lines, and the time it stops at when more was
    said than `limit` characters hold ("" when all of it is there)."""
    lines, used = [], 0
    for said in reading.get("transcript") or []:
        line = f"[{_stamp(said['start'])}] {said['text']}"
        used += len(line) + 1
        if limit and used > limit:
            return lines, _stamp(said["start"])
        lines.append(line)
    return lines, ""


def as_text(label: str, reading: dict, frames: str = "", limit: int = 0) -> str:
    """The transcript as the grader's prompt reads it. `frames` says which of
    the attached pictures show this video. Only the caller knows that: it
    depends on what else is being sent."""
    head = (f"## Video: {label} ({_stamp(reading.get('duration') or 0)} long"
            + (f"; {frames}" if frames else "") + ")")
    lines, cut = spoken(reading, limit)
    if cut:
        lines.append(f"[transcript cut at {cut} for length; the video goes on]")
    body = "\n".join(lines) if lines else (
        "(this tool could not read the sound track. There may be speech in it: do not take "
        "points off for what would be said, and set needs_human true)"
        if reading.get("sound_unread") else "(no speech was heard in this video)")
    return f"{head}\nTranscript of the audio:\n{body}"


def attach_cached(extracted: dict, root: Path) -> dict:
    """Each video part that has been read gets its transcript, for the work
    pane. Nothing is computed here; the stored extract is not modified. How
    many frames a grade was given is in the grade (`videos_sent`), not here."""
    if not extracted or not root.is_dir():
        return extracted
    out = dict(extracted)
    for uid, info in extracted.items():
        if not isinstance(info, dict):
            continue
        parts, changed = [], False
        for part in info.get("parts") or []:
            if (isinstance(part, dict) and part.get("kind") == "video"
                    and part.get("path")):
                path = Path(part["path"])
                hit = cached(path, root) if path.is_file() else None
                if hit:
                    part = {**part, "transcript": hit.get("transcript") or []}
                    changed = True
            parts.append(part)
        if changed:
            out[uid] = {**info, "parts": parts}
    return out
