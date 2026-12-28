"""What the motion in a student's .blend is worth.

scripts/blend_motion.py steps through the file inside Blender and reports numbers.
This turns them into two things: lines for the scene report, which Claude and the
instructor read, and points for the rubric rows a measurement can settle, such as
"fastest at the floor" or "squash, with the volume kept".

A row is scored here only when its own wording asks for something that was
measured AND the file gives a clear answer. Anything else returns nothing and is
left to Claude, as before. An unusual setup is a reason to look, not a reason to
take points off.
"""
from __future__ import annotations

import re

FULL, PART, NONE = 2, 1, 0
FLAG_EVERY_FRAME = "keyed on every frame: check it wasn't baked or imported"
FLAG_PHYSICS = "moved by a physics simulation, not keyframes"

_NUMBERS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6,
            "seven": 7, "eight": 8, "nine": 9, "ten": 10}
_CONTACT = re.compile(r"[\w.+-]+@[\w-]+\.\w+|https?:|www\.|\b\w+\.(?:com|net|org|io|art|me)\b"
                      r"|\(?\d{3}\)?[-. ]\d{3}[-. ]\d{4}", re.I)


def _plain(value) -> str:
    return f"{float(value):g}"


def _pct(value) -> str:
    return f"{round(100 * float(value))}%"


def _join(values) -> str:
    return ", ".join(str(v) for v in values)


# --------------------------------------------------------------------- the report
def report_lines(motion: dict | None) -> list[str]:
    """The motion as short facts, for the scene report. Empty for a still file."""
    if not motion:
        return []
    lines = []
    if motion.get("unmeasured") or "last_motion_frame" in motion:
        lines.append(
            f"Motion measured from the file, frame by frame ({motion['fps']:g} fps, frames "
            f"{motion['frames'][0]}-{motion['frames'][1]}, {motion['seconds']} seconds, "
            f"output {motion.get('output') or 'not set'}):")
    if motion.get("unmeasured"):
        lines.append(f"  - Not measured: {motion['unmeasured']}.")
    elif motion.get("last_motion_frame") is not None:
        if motion.get("objects") or motion.get("carried"):
            lines.append(f"  - The last frame where anything moves is {motion['last_motion_frame']}.")
        else:
            lines.append("  - No object moves or changes shape in this frame range.")
        if motion.get("carried"):
            lines.append(f"  - {motion['carried']} objects move only because their parent does.")
    for name, row in (motion.get("objects") or {}).items():
        lines.extend(_object_lines(name, row))
    if motion.get("objects_omitted"):
        lines.append(f"  - {motion['objects_omitted']} more moving objects omitted.")
    for text in motion.get("text") or []:
        lines.append(f"  - Text \"{' '.join(text['says'].split())}\": readable from the camera on "
                     f"{text['frames_readable']} of {text['frames']} frames"
                     + (f", {_pct(text['height'])} of the picture tall" if text["height"] else "")
                     + ".")
    if "last_motion_frame" in motion and not motion.get("text") and not motion.get("edit"):
        lines.append("  - No text objects. Text turned into a mesh would not be listed here.")
    edit = motion.get("edit")
    if edit:
        lines.append(f"Video editor ({edit['scene']}, {edit['seconds']} seconds at "
                     f"{edit['fps']:g} fps), strips in order:")
        for s in edit["strips"]:
            what = f"\"{' '.join(s['says'].split())}\"" if s.get("says") else s.get("file") or s["name"]
            lines.append(f"  - {s['type'].lower()} {s['start']}-{s['end']}: {what}"
                         + (" (muted)" if s.get("muted") else ""))
    return lines


def _object_lines(name: str, row: dict) -> list[str]:
    out = []
    keys = row.get("keys")
    out.append(f"  - {name}: " + (
        f"{keys['channels']} keyed channels, keys on {keys['count']} frames, "
        f"interpolation {_join(k.lower() for k in keys['easing'])}" if keys
        else "moved by a physics simulation, not by keyframes" if row.get("physics")
        else "no keyframes of its own (moved by a parent or a rig)"))
    if row.get("bounces"):
        falls = row["bounces"]["falls"]
        out.append(f"      lands {len(falls)} times; fall heights {_join(f['height'] for f in falls)}")
        out.append("      speed leaving each top " + _join(_pct(f["speed_leaving_top"]) for f in falls)
                   + "; speed at each landing " + _join(_pct(f["speed_at_floor"]) for f in falls)
                   + " (100% is that fall's fastest)")
        out.append("      curve of each path " + _join(_pct(f["bend"]) for f in falls)
                   + " (0% is a straight line)")
        out.append("      gap under it at each landing, as a share of its height: "
                   + _join(_pct(g) for g in row["bounces"]["gap_at_landings"]))
    shape = row.get("shape")
    if shape:
        out.append(f"      height ranges from {_pct(shape['shortest'])} to "
                   f"{_pct(shape['tallest'])} of its usual height")
        for spot in shape.get("landings") or []:
            out.append(f"      landing at frame {spot['frame']}: {_pct(spot['height_at_top'])} tall at "
                       f"the top, up to {_pct(spot['tallest_in_fall'])} on the way down, "
                       f"{_pct(spot['shortest'])} at the floor"
                       + (f" with {_pct(spot['volume'])} of its volume"
                          if spot.get("volume") is not None else ""))
    trip = row.get("travel")
    if trip and not row.get("bounces"):
        back = trip.get("backward_first")
        out.append(f"      main move frames {trip['main_move'][0]}-{trip['main_move'][1]}, "
                   f"{trip['distance']} units on {trip['axis']}; starts at "
                   f"{_pct(trip['start_speed'])} and stops at {_pct(trip['stop_speed'])} of top speed; "
                   + (f"goes backward first by {_pct(back['share_of_main_move'])} of the move"
                      if back else "no backward move first"
                      + (", but it turns or changes shape before moving"
                         if trip.get("other_windup") else "")))
    tail = row.get("followers")
    if tail:
        out.append(f"      parts that follow it: {_join(tail['parts'])}, swinging "
                   f"{_join(tail['swing_degrees'])} degrees; frames each one is later than the "
                   f"one before: {_join(tail['frames_later_than_the_one_before']) or 'only one part'}")
        out.append(f"      the end trails {_pct(tail['farthest_behind'])} of its length behind during "
                   f"the move, swings {_pct(tail['past_the_body_after_stop'])} past after the stop, "
                   f"changes direction {tail['swings_after_stop']} times, moves for "
                   f"{tail['frames_moving_after_stop']} frames after the stop and "
                   + ("settles" if tail["settled_by_end"] else "is still moving at the last frame"))
    return out


def flags(motion: dict | None) -> list[str]:
    """For the instructor only. Every-frame keys can be honest work, so the
    report Claude reads leaves this out and no points depend on it."""
    rows = ((motion or {}).get("objects") or {}).values()
    return ([FLAG_EVERY_FRAME] if any((r.get("keys") or {}).get("every_frame") for r in rows)
            else []) + ([FLAG_PHYSICS] if any(r.get("physics") for r in rows) else [])


# --------------------------------------------------------- the rows it can settle
# Each check takes (motion, object row, criterion wording, student's name) and
# returns (level, sentence), or None when the file does not settle it.
def _wanted(wording: str, default: int) -> int:
    """How many the row asks for. "Each one smaller than the last" asks for none:
    a lone "one" counts only in front of what is being counted."""
    for found in re.finditer(r"\b(" + "|".join(_NUMBERS) + r"|\d+)\b(?=(\s+\w+)?)", wording, re.I):
        n = _NUMBERS.get(found[1].lower()) or int(found[1])
        if n > 1 or re.match(r"\s+(bounce|landing|hop|clip|shot|video|time)", found[2] or "", re.I):
            return n
    return default


def _long_falls(row: dict) -> list[dict]:
    """A two-frame hop is too short to show easing or an arc either way."""
    falls = (row.get("bounces") or {}).get("falls") or []
    return [f for f in falls if f["floor_frame"] - f["top_frame"] >= 4] or falls


def _share(good: int, total: int) -> int:
    return FULL if total and good == total else PART if good else NONE


def _bounce_count(motion, row, wording, name):
    falls = (row.get("bounces") or {}).get("falls") or []
    if not falls:
        return None
    heights = [f["height"] for f in falls]
    lower = all(b < a for a, b in zip(heights, heights[1:]))
    need = _wanted(wording, 3)
    said = f"{len(falls)} landings, from heights of {_join(_plain(h) for h in heights)}"
    if len(falls) >= need and lower:
        return FULL, said + ", each lower than the last."
    return PART, said + (f"; the row asks for {need}." if len(falls) < need
                         else "; one is not lower than the bounce before it.")


def _spacing(motion, row, wording, name):
    falls = _long_falls(row)
    if not falls:
        return None
    good = [f for f in falls if f["speed_at_floor"] >= 0.85 and f["speed_leaving_top"] <= 0.75]
    return _share(len(good), len(falls)), (
        f"{len(good)} of {len(falls)} falls start slow and are fastest at the floor (speed at "
        f"the landings: {_join(_pct(f['speed_at_floor']) for f in falls)} of each fall's fastest).")


def _arcs(motion, row, wording, name):
    falls = _long_falls(row)
    if not falls:
        return None
    good = [f for f in falls if f["bend"] >= 0.03]
    return _share(len(good), len(falls)), (
        f"{len(good)} of {len(falls)} falls follow a curve instead of a straight line.")


def _squash(motion, row, wording, name):
    spots = (row.get("shape") or {}).get("landings") or []
    if not spots:
        return None
    flat = [s for s in spots if s["shortest"] < 0.97]
    if not flat:
        return NONE, "The height doesn't change at any landing, so there's no squash."
    said = f"Squashes to {_pct(min(s['shortest'] for s in flat))} of its height"
    if any(s.get("volume") is None for s in flat):
        return None
    worst = max(flat, key=lambda s: abs(s["volume"] - 1))["volume"]
    gap = max((row.get("bounces") or {}).get("gap_at_landings") or [0])
    if abs(worst - 1) > 0.1:
        return PART, said + f", but its volume goes to {_pct(worst)}, so it isn't getting wider to match."
    if gap > 0.03:
        return PART, said + f" and keeps its volume, but sits {_pct(gap)} of its height off the floor."
    return FULL, said + " at the floor and keeps its volume."


def _stretch(motion, row, wording, name):
    spots = (row.get("shape") or {}).get("landings") or []
    if not spots:
        return None
    most = max(s["tallest_in_fall"] for s in spots)
    long_ = most > 1.02
    round_ = all(abs(s["height_at_top"] - 1) < 0.06 for s in spots)
    said = (f"Stretches to {_pct(most)} of its height on the way down" if long_
            else "Doesn't stretch on the way down")
    if not long_:
        return NONE, said + "."
    return (FULL, said + " and is round at the top.") if round_ else (
        PART, said + ", but isn't back to round at every top.")


def _anticipation(motion, row, wording, name):
    trip = row.get("travel")
    if not trip or not row.get("followers"):
        return None
    back = trip.get("backward_first")
    if back:
        share = back["share_of_main_move"]
        said = (f"Moves backward by {_pct(share)} of the main move on frames "
                f"{back['frames'][0]}-{back['frames'][1]}, before it goes")
        return (FULL, said + ".") if share >= 0.03 else (PART, said + ", which is too small to notice.")
    if trip.get("other_windup"):
        return None                     # a lean or a crouch counts; someone has to look
    return NONE, "The body goes straight into the main move with nothing before it."


def _eases(motion, row, wording, name):
    trip = row.get("travel")
    if not trip or not row.get("followers"):
        return None
    start, stop = trip["start_speed"] <= 0.6, trip["stop_speed"] <= 0.6
    return start + stop, (f"The body starts at {_pct(trip['start_speed'])} of its top speed and stops "
                          f"at {_pct(trip['stop_speed'])}"
                          + (", easing at both ends." if start and stop else
                             ", easing out of the start only." if start else
                             ", easing into the stop only." if stop else ", with no easing."))


def _drag(motion, row, wording, name):
    tail = row.get("followers")
    if not tail:
        return None
    behind = tail["farthest_behind"]
    if behind <= max(0.04, tail["farthest_ahead"]):
        return NONE, "The end of the tail doesn't trail behind the body during the move."
    late = tail["frames_later_than_the_one_before"]
    need = 3 if "segment" in wording or "part" in wording else 2
    said = f"The end trails {_pct(behind)} of the tail's length behind"
    if len(tail["parts"]) >= need and late and all(
            1 <= n <= max(8, motion["fps"] / 3) for n in late):
        return FULL, said + f", and each part is later than the one before (by {_join(late)} frames)."
    return PART, said + (f", but only {len(tail['parts'])} part(s) swing." if len(tail["parts"]) < need
                         else f", but some parts move together (frames later: {_join(late)}).")


def _settles(motion, row, wording, name):
    tail = row.get("followers")
    if not tail:
        return None
    past, moving = tail["past_the_body_after_stop"] > 0.03, tail["frames_moving_after_stop"]
    if not past and moving < motion["fps"] / 4:
        return NONE, "The tail stops when the body stops."
    said = f"The tail keeps moving for {moving} frames after the body stops"
    if past and tail["swings_after_stop"] >= 2 and tail["settled_by_end"]:
        return FULL, said + ", swings back and forth and settles."
    return PART, said + (", but never settles before the clip ends." if not tail["settled_by_end"]
                         else ", but stops without swinging back and forth.")


def _names(name: str) -> list[str]:
    return [t for t in re.split(r"[^\w']+", (name or "").lower()) if len(t) >= 3]


def _is_named(text: str, name: str) -> bool:
    squashed = re.sub(r"[\W_]+", "", text.lower())
    return any(re.sub(r"\W+", "", t) in squashed for t in _names(name))


def _on_screen(motion, row, wording, name):
    """Only the student's own name counts. A nickname goes to a person."""
    mine = [t for t in motion.get("text") or [] if _is_named(t["says"], name)]
    if not mine:
        return None
    best = max(mine, key=lambda t: (t["frames_readable"], t["height"]))
    seen, frames = best["frames_readable"], best["frames"]
    said = f"The name is readable from the camera on {seen} of {frames} frames"
    if not seen:
        return NONE, "The name is in the file, but the camera never shows it."
    if best["height"] < 0.015:
        return PART, said + ", but it's very small."
    whole = re.search(r"\b(whole|entire|every|throughout|all)\b", wording)
    enough = seen >= 0.95 * frames if whole else seen >= min(frames, motion["fps"])
    return (FULL, said + ".") if enough else (PART, said + ".")


# ---- the edit
def _cut(motion):
    strips = [s for s in (motion.get("edit") or {}).get("strips") or [] if not s.get("muted")]
    clips = [s for s in strips if s["type"] in ("MOVIE", "SCENE", "IMAGE", "META")]
    return clips, [s for s in strips if s["type"] == "TEXT"], [s for s in strips if s["type"] == "SOUND"]


def _card(cards: list[dict], name: str, which: str):
    if not cards:
        return NONE, "There's no text before the first clip." if which == "opening" else (
            "There's no text after the last clip.")
    words = " ".join(c["says"] for c in cards)
    named, contact = _is_named(words, name), bool(_CONTACT.search(words))
    if not named:
        return None                     # maybe a nickname or a studio name
    return (FULL, f"The {which} card has the name and a way to get in touch.") if contact else (
        PART, f"The {which} card has the name but no email, link or phone number.")


def _opening(motion, row, wording, name):
    clips, texts, _ = _cut(motion)
    if not clips:
        return None
    first = min(c["start"] for c in clips)
    lead = min(max(c["end"] for c in clips), first + motion["edit"]["fps"])
    return _card([t for t in texts if t["start"] <= first and t["end"] <= lead], name, "opening")


def _closing(motion, row, wording, name):
    clips, texts, _ = _cut(motion)
    if not clips:
        return None
    last = max(c["end"] for c in clips)
    return _card([t for t in texts if t["end"] >= last and t["start"] >= last - motion["edit"]["fps"]],
                 name, "closing")


def _pieces(motion, row, wording, name):
    clips, _, _ = _cut(motion)
    if not clips or any(c["type"] != "MOVIE" for c in clips):
        return None
    need, have = _wanted(wording, 3), len({c.get("file") or c["name"] for c in clips})
    return (FULL if have >= need else PART if have >= 2 else NONE), (
        f"{have} different clip{'' if have == 1 else 's'} in the edit"
        + ("." if have >= need else f"; the row asks for {need}."))


def _breakdowns(motion, row, wording, name):
    clips, texts, _ = _cut(motion)
    if not clips:
        return None
    # A title card that only touches the edge of a clip is not that clip's line.
    lined = [c for c in clips if any(
        min(t["end"], c["end"]) - max(t["start"], c["start"]) >= 0.25 * (c["end"] - c["start"])
        for t in texts)]
    return _share(len(lined), len(clips)), f"{len(lined)} of {len(clips)} shots have text over them."


def _music(motion, row, wording, name):
    clips, _, sounds = _cut(motion)
    if not clips or sounds:
        return None                     # whose music it is takes a person
    return FULL, "There's no sound in the edit, so nothing needs a license."


CHECKS = [
    (_bounce_count, r"\bbounc", r"\b(lower|smaller|shorter|less|decreas\w+|shrink\w*)\b"),
    (_spacing, r"\b(fast\w*|speed\w*|accelerat\w+)\b", r"\b(floor|ground|landing|impact|bottom)\b"),
    (_arcs, r"\b(curv\w+|arcs?|arced)\b", r"\b(bounc\w+|path|ball)\b"),
    (_squash, r"\bsquash", r"\b(volume|floor|ground|landing|impact)\b"),
    (_stretch, r"\bstretch", r"\b(down|fall\w*|top|round)\b"),
    (_anticipation, r"\banticipat", r"\b(before|main|move|action)\b"),
    (_eases, r"\beas(e|es|ing)\b", r"\b(start|stop)\b"),
    (_drag, r"\bdrag", r"\b(tail|segment\w*|behind|later)\b"),
    (_settles, r"\bsettl", r"\b(tail|stop\w*|after)\b"),
    (_opening, r"\bopening\b", r"\bcontact\b"),
    (_closing, r"\bclosing\b", r"\bcontact\b"),
    (_pieces, r"\b(pieces|clips|shots)\b", r"\bat least\b"),
    (_breakdowns, r"\bbreakdown\b", r"\b(every|each)\b"),
    (_music, r"\bmusic\b", r"\b(licen[sc]\w*|credit\w*)\b"),
    (_on_screen, r"\bname\b", r"\bon[- ]screen\b"),
]
_NEEDS_OBJECT = {_bounce_count, _spacing, _arcs, _squash, _stretch,
                 _anticipation, _eases, _drag, _settles}


def check_for(criterion: dict):
    """The one check a row's name asks for. Two or more means a person decides:
    a single "squash and stretch" row is worth more judgment than one number."""
    label = str(criterion.get("label") or "").lower()
    hits = [fn for fn, a, b in CHECKS if re.search(a, label) and re.search(b, label)]
    if _squash in hits and re.search(r"\bstretch", label) or (
            _stretch in hits and re.search(r"\bsquash", label)):
        return None
    return hits[0] if len(hits) == 1 else None


def points_for(criterion: dict, level: int) -> float:
    """Full marks, nothing, or the rating nearest the middle of the row."""
    top = float(criterion.get("points") or 0)
    if level != PART:
        return top if level == FULL else 0.0
    tiers = []
    for rating in criterion.get("ratings") or []:
        try:
            tiers.append(float(rating.get("points")))
        except (TypeError, ValueError, AttributeError):
            continue
    between = [t for t in tiers if 0 < t < top]
    return min(between, key=lambda t: (abs(t - top / 2), -t)) if between else float(-(-top // 2))


def motions(entry: dict) -> list[dict]:
    """Every measured .blend in one submission."""
    found = ((p.get("data") or {}).get("motion") for p in entry.get("parts") or []
             if isinstance(p, dict) and p.get("kind") == "blend")
    return [m for m in found if m]


def _settle(motion: dict, rubric: list[dict], name: str) -> dict:
    if motion.get("unmeasured"):
        return {}
    rows = {str(c["id"]): (c, check_for(c)) for c in rubric}
    rows = {cid: pair for cid, pair in rows.items() if pair[1]}

    def run(row, want_object):
        out = {}
        for cid, (crit, fn) in rows.items():
            if (fn in _NEEDS_OBJECT) != want_object:
                continue
            got = fn(motion, row, str(crit.get("label") or "").lower(), name)
            if got:
                out[cid] = {"points": points_for(crit, got[0]), "why": got[1]}
        return out

    # The object that answers the most rows, then the one that does best on
    # them: a scene can hold a practice ball beside the real one.
    # What a simulation did isn't the student's timing, so a person judges that.
    tries = [run(row, True) for row in (motion.get("objects") or {}).values()
             if not row.get("physics")]
    best = max(tries, key=lambda t: (len(t), sum(r["points"] for r in t.values())), default={})
    return {**best, **run({}, False)}


def score(entry: dict, rubric: list[dict]) -> dict:
    """{criterion id: {"points", "why"}} for the rows the files settle."""
    tries = [_settle(m, rubric or [], entry.get("name") or "") for m in motions(entry)]
    return max(tries, key=lambda t: (len(t), sum(r["points"] for r in t.values())), default={})


def prompt_lines(settled: dict, rubric: list[dict], instructed: bool) -> list[str]:
    """What Claude is told about rows that already have points."""
    if not settled:
        return []
    lines = [
        "## Rubric rows already scored from the motion in the .blend",
        "These were measured frame by frame, which a still picture can't show. Return "
        "exactly these points for these rows, and use the reasons when you write the "
        "comment."
        + (" The one exception: when the instructor's custom instructions above change how "
           "one of these rows is graded, follow the instructions and say so in that rationale."
           if instructed else "")]
    for crit in rubric:
        row = settled.get(str(crit["id"]))
        if row:
            lines.append(f"- [{crit['id']}] {crit['label']}: {row['points']:g} of "
                         f"{float(crit['points'] or 0):g}. {row['why']}")
    return lines + [""]


def apply(settled: dict, rubric: list[dict], scores: dict, rationales: dict,
          instructed: bool) -> tuple[list[str], list[str]]:
    """Put the measured points and reasons in the draft.

    Returns (criterion ids that carry the measured points, flags).

    Claude's number stands only where the instructor's own instructions could
    have changed the row, and then the flag says which rows differ.
    """
    kept, changed = [], []
    for crit in rubric:
        cid = str(crit["id"])
        row = settled.get(cid)
        if not row:
            continue
        why = "Measured from the .blend: " + row["why"]
        if instructed and cid in scores and scores[cid] != row["points"]:
            changed.append(f"{crit['label']} (measured {row['points']:g})")
            rationales[cid] = (rationales.get(cid, "") + " " + why).strip()
            continue
        scores[cid], rationales[cid] = row["points"], why
        kept.append(cid)
    return kept, (["your instructions changed a measured row: " + "; ".join(changed)]
                  if changed else [])
