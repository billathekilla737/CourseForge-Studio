"""Late-work rules from a course syllabus, applied after the auto-grader scores.

Claude grades the work as if it were on time. This module reads the syllabus
(and, when Canvas already has a late policy, that too), turns the prose into a
percent, and docks the draft total. The earned rubric scores stay as they are.
A per-day percent is taken off the assignment's points for the fraction of a
day the roster shows. Half a day is half the daily cut, not a whole day.

Studio takes the late penalty and Canvas never does. Where Canvas's own
deduction is on, a push sets each late submission's status in Canvas to None
first, so nothing comes off twice.
"""
from __future__ import annotations

import re
from datetime import datetime
from typing import Callable

from . import runblock

# Titles and bodies that are how this course treats late work — not "later in
# the term" and not a guess.
LATE_HINT = re.compile(
    r"\blate\b|"
    r"late\s*[- ]?\s*(works?|assignments?|submissions?|papers?|turn[- ]?in|polic)|"
    r"work\s+turned\s+in\s+late|"
    r"submitted\s+(?:after\s+the\s+due\s+date|late)|"
    r"(?:after|past)\s+the\s+due\s+date|"
    r"penalty\s+for\s+late|"
    r"late\s+penalty|"
    r"grace\s+period|"
    r"not\s+accept(?:ed)?\s+late|"
    r"no\s+late\s+work",
    re.I)
SYLLABUS_TITLE = re.compile(r"\bsyllabus\b|course\s+polic|late\s+work|late\s+polic", re.I)

APPLY_KINDS = frozenset({
    "percent_per_day", "percent_per_hour", "flat_percent", "none_accepted", "points_per_day",
})

# Custom instructions that cancel the syllabus late dock. A named student
# ("ignore Jane Doe's tardy") wins for that person only. A sentence with no
# name ("ignore late grades for this assignment") covers the whole class.
_WAIVE_ALL = re.compile(
    r"(?:"
    r"(?:ignore|waive|wave|skip|disregard|forgive)\s+(?:the\s+|any\s+|all\s+)?late\s+"
    r"(?:grades?|penalt(?:y|ies)|work|submissions?|docks?|deductions?)|"
    r"(?:ignore|waive|wave|skip|disregard|forgive)\s+(?:being\s+)?late\b|"
    r"(?:do not|don't|never)\s+dock\b[^.!\n]{0,40}\blate\b|"
    r"(?:do not|don't|never)\s+(?:penalize|penalise)\b[^.!\n]{0,40}\blate\b|"
    r"no\s+(?:late\s+)?(?:penalty|deduction|dock)\b[^.!\n]{0,40}\blate\b|"
    r"late\s+(?:work|submissions?|grades?)\s+(?:will|should|do)\s+not\s+"
    r"(?:be\s+)?(?:penalized|docked|counted)|"
    r"accept\s+late\s+(?:work|submissions?)\s+(?:without|with\s+no)\s+(?:a\s+)?penalty|"
    r"no\s+points?\s+off\s+for\s+(?:being\s+)?late|"
    # How people actually type it into a box before a run.
    r"(?:do not|don't|never)\s+take\s+(?:any\s+)?(?:points?\s+|marks?\s+)?off\b[^.!\n]{0,40}\blate\b|"
    r"no\s+late\s+(?:penalty|penalties|deductions?|docks?)\b|"
    r"(?:do not|don't|never)\s+(?:apply|enforce|charge|use)\s+(?:the\s+|a\s+|any\s+)?late\s+"
    r"(?:penalty|penalties|deductions?|docks?)\b|"
    r"(?:as\s+if|as\s+though)\s+(?:it|they|everything|all\s+of\s+(?:it|them))\s+(?:was|were)\s+"
    r"(?:turned\s+in\s+|submitted\s+|handed\s+in\s+)?on\s+time|"
    r"treat\s+(?:all\s+|any\s+)?late\s+(?:work|submissions?)\s+as\s+(?:if\s+it\s+(?:was|were)\s+)?on\s+time"
    r")",
    re.I)
# "Don't take points off for Jane Doe's late work" is about Jane. A capitalised
# possessive inside the match names a person, so it is not the whole class.
_NAMES_SOMEONE = re.compile(r"\b[A-Z][a-z]+(?:'s|’s)\b")
# What a sentence has to say, about lateness, to lift a penalty.
_LIFT = re.compile(
    r"\b(?:ignor(?:e|ed|ing)|waiv(?:e|ed|er|ing)|wave[ds]?|forgiv(?:e|en|ing)|skip|"
    r"disregard|excus(?:e|ed|ing)|exempt|exceptions?|extensions?)\b|"
    r"\b(?:no|without(?:\s+an?|\s+any)?)\s+(?:late\s+)?(?:penalty|penalties|deductions?|docks?)\b|"
    r"\b(?:do\s+not|don['’]?t|never|not|shouldn['’]?t)\s+(?:be\s+)?"
    r"(?:dock|penali[sz]e|deduct|count)|"
    r"\b(?:do\s+not|don['’]?t|never)\s+take\s+(?:any(?:thing)?\s+)?(?:points?\s+|marks?\s+)?off\b|"
    r"\b(?:do\s+not|don['’]?t|never)\s+(?:apply|enforce|charge|use|give)\b|"
    r"\b(?:no\s+points?|nothing)\s+off\b|"
    r"\bas\s+(?:if\s+|though\s+)?(?:it\s+|they\s+)?(?:was\s+|were\s+)?on\s+time\b", re.I)
# "Do not waive", "no extension", and "apply the full late penalty" keep it.
_KEEP = re.compile(
    r"\b(?:do\s+not|don['’]?t|never|not|won['’]?t|can['’]?t|cannot|shouldn['’]?t)\s+"
    r"(?:\w+\s+){0,2}?(?:ignor|waiv|wave|forgiv|disregard|excus|exempt)\w*|"
    r"\b(?:do\s+not|don['’]?t|never|not)\s+(?:give|grant|get|have|allow)\b[^.!?\n]{0,30}"
    r"\b(?:extension|exception|waiver)|"
    r"\bno\s+(?:late\s+)?(?:exceptions?|extensions?|waivers?)\b|"
    r"(?<!not )(?<!n['’]t )(?<!never )\b(?:apply|keep|enforce|charge|leave|use)\s+"
    r"(?:(?:the|a|any|his|her|their)\s+)?(?:(?:full|usual|normal|syllabus)\s+)?"
    r"(?:late\s+)?(?:penalty|penalties|docks?|deductions?)\b|"
    r"\bstill\b[^.!?\n]{0,40}\b(?:late|penalty|dock\w*|deduct\w*|appl(?:y|ies))\b", re.I)
_EXCEPT = re.compile(
    r"\b(?:except(?:\s+for)?|excluding|other\s+than|apart\s+from)\b|"
    r"(?:\bbut|,|;)\s+not\b", re.I)
_PRONOUN = re.compile(r"\b(?:he|she|him|her|his|hers|they|them|their|it|that\s+student)\b", re.I)
# "for Jane Doe" with nobody by that name on the list handed in. The words
# after it that are not people are named so "for Quiz 3" still means the class.
_FOR_SOMEONE = re.compile(r"\b(?:for|from|of|with|on)\s+([A-Z][a-z’'-]+)")
_NOT_A_PERSON = frozenset(
    "this these that those the any all every everyone everybody anyone anybody each both late "
    "module unit week quiz lab project assignment assignments homework chapter part midterm final "
    "exam test essay discussion canvas activity exercise lesson spring summer fall winter "
    "thanksgiving christmas easter january february march april may june july august september "
    "october november december monday tuesday wednesday thursday friday saturday sunday "
    "blender unity unreal word excel powerpoint studio claude".split())
_LATE_WORD = re.compile(r"late|tardy|tardin|waiv|wave|exception|dock|penal|extension", re.I)
_THIS_STUDENT = re.compile(r"this\s+student(?:'s|’s)?", re.I)
_WAIVE_VERB = re.compile(
    r"ignore|waive|wave|forgive|skip|disregard|no\s+penalty|don'?t\s+dock|"
    r"do\s+not\s+dock|extension",
    re.I)

_PER_INTERVAL = re.compile(
    r"(\d+(?:\.\d+)?)\s*(?:percent|%)"
    r"(?:\s+\w+){0,8}?\s+"
    r"(?:per|each|a|/)\s+(?:calendar\s+)?(day|hour)s?\b",
    re.I)
_PER_INTERVAL_FLIP = re.compile(
    r"(?:lose|loses|lost|deduct(?:ed|ion)?|taken|take)\s+"
    r"(\d+(?:\.\d+)?)\s*(?:percent|%)\s*"
    r"(?:per|a|each|/)\s*(?:calendar\s+)?(day|hour)s?\b",
    re.I)
_LETTER_PER_DAY = re.compile(
    r"(?:one|1|a)\s+letter\s+grade\s+(?:per|a|each)\s+day",
    re.I)
_FLAT_PERCENT = re.compile(
    r"(?:late[^.]*?|if\s+(?:it\s+is\s+|they\s+are\s+)?late[^.]*?)"
    r"(\d+(?:\.\d+)?)\s*(?:percent|%)\s*"
    r"(?:credit|penalty|reduction|deduction|off)",
    re.I)
_HALF_CREDIT = re.compile(
    r"half\s+credit|50\s*(?:percent|%)\s+credit",
    re.I)
_NONE = re.compile(
    r"no\s+late\s+work|"
    r"late\s+(?:work|assignments?|submissions?)\s+"
    r"(?:will\s+|is\s+|are\s+)?(?:not|never|won'?t)\s+"
    r"(?:be\s+)?(?:accepted|allowed|permitted|graded)|"
    r"will\s+not\s+accept\s+late|"
    r"not\s+accept(?:ed)?\s+late|"
    r"late\s+(?:work|assignments?)\s+is\s+not\s+accepted",
    re.I)
_ACCEPTED_NO_PENALTY = re.compile(
    r"(?:late\s+(?:work|assignments?)\s+)?(?:accepted|allowed)\s+"
    r"(?:without|with\s+no)\s+penalty|"
    r"no\s+penalty\s+for\s+late",
    re.I)
_GRACE = re.compile(
    r"(?:grace\s+period|grace)\s*(?:of\s+)?(\d+(?:\.\d+)?)\s*(hour|hr|day)s?\b|"
    r"(\d+(?:\.\d+)?)\s*[- ]?(hour|hr|day)s?\s+grace",
    re.I)
_FLOOR = re.compile(
    r"minimum(?:\s+(?:score|grade|percent))?(?:\s+(?:of|is))?\s*"
    r"(\d+(?:\.\d+)?)\s*(?:percent|%)|"
    r"not\s+(?:go\s+|fall\s+|drop\s+)?below\s+(\d+(?:\.\d+)?)\s*(?:percent|%)",
    re.I)
# The most that can come off, which is the other end of the scale: "maximum
# deduction of 30%" leaves 70, and reading it as a lowest score of 30 took 70.
_CAP = re.compile(
    r"(?:not\s+(?:to\s+)?exceed|no\s+more\s+than|up\s+to|"
    r"max(?:imum)?(?:\s+(?:late\s+)?(?:deduction|penalty|reduction))?(?:\s+(?:of|is))?)\s*"
    r"(\d+(?:\.\d+)?)\s*(?:percent|%)(?!\s+(?:credit|of\s+the\s+(?:grade|points|credit)))",
    re.I)
_MAX_DAYS = re.compile(
    r"(?:up\s+to|after|beyond|more\s+than|longer\s+than|past|(?<!graded )(?<!returned )within)\s+(?:the\s+)?(?:first\s+)?"
    r"(\d+)\s*(?:calendar\s+|school\s+)?(day|week)s?\b|"
    # "10% a day for two days, then not accepted"
    r"\bfor\s+(?:up\s+to\s+)?(?:the\s+first\s+)?(\d+)\s*(day|week)s?\b"
    r"(?=[^.]{0,40}\b(?:then|after\s+that|after\s+which|no\s+longer|not\s+accept|zero)\b)",
    re.I)
_POINTS_PER_DAY = re.compile(
    r"(\d+(?:\.\d+)?)\s*(?:points?|pts?\.?)(?:\s+\w+){0,6}?\s*"
    r"(?:per|each|every|a|/)\s*(?:calendar\s+)?day\b", re.I)

_WORD_NUMBERS = {
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
    "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "fourteen": 14, "fifteen": 15,
    "twenty": 20, "twenty-five": 25, "twenty five": 25, "thirty": 30, "forty": 40,
    "fifty": 50, "sixty": 60, "seventy": 70, "seventy-five": 75, "eighty": 80}
_NUMBER_WORD = re.compile(
    r"\b(" + "|".join(sorted((w.replace(" ", r"\s+") for w in _WORD_NUMBERS), key=len, reverse=True))
    + r")\b(?:\s*\(\s*\d+\s*%?\s*\))?(?=[\s-]*(?:%|percent|points?\b|pts?\b|"
      r"(?:calendar\s+|school\s+)?(?:days?|weeks?|hours?)\b))", re.I)
# A sentence after the late rule can go on with it ("After 3 days it is a
# zero") or be about something else that has a percent or a day count in it.
_GOES_ON = re.compile(
    r"\b(?:accept\w*|zero|penalt\w+|deduct\w*|reduc\w*|credit|percent|points?|grace|"
    r"lowest|minimum|maximum|day|days|week)\b|%", re.I)
_OTHER_TOPIC = re.compile(
    r"\b(?:quiz\w*|exams?|tests?|midterm|final|attendance|absen\w+|miss(?:es|ed|ing)?|"
    r"tard(?:y|ies|iness)|participation|discussion|extra\s+credit|make-?up|plagiar\w+|"
    r"worth|weight\w*)\b", re.I)


def _digits(text: str) -> str:
    """Number words written as digits, where a unit follows them."""
    out = _NUMBER_WORD.sub(
        lambda m: str(_WORD_NUMBERS[re.sub(r"\s+", " ", m.group(1).lower())]), text)
    return re.sub(r"\b(after|for|within|up\s+to|beyond|past)\s+(?:a|one)\s+(day|week)\b",
                  r"\1 1 \2", out, flags=re.I)


def _late_sentences(plain: str) -> str:
    """Only what the syllabus says about late work.

    The rate, the window and the grace period used to be looked for in the
    whole passage, so "Quizzes are open up to 7 days" became the late window
    and a rule about missed classes became the late penalty.
    """
    kept, about_late = [], False
    for sentence in re.split(r"(?<=[.!?;])\s+(?=[A-Z0-9(\"'])", plain):
        if LATE_HINT.search(sentence):
            about_late = True
        elif not (about_late and _GOES_ON.search(sentence) and not _OTHER_TOPIC.search(sentence)):
            about_late = False
        if about_late:
            kept.append(sentence)
    return " ".join(kept)


def empty(reason: str = "") -> dict:
    return {
        "kind": "none",
        "percent": 0.0,
        "interval": "day",
        "grace_hours": 0.0,
        "floor_percent": 0.0,
        "max_percent": None,
        "max_days": None,
        "canvas_applies": False,
        "summary": reason or "No late-work rule found in the syllabus.",
        "passage": "",
        "source": "",
    }


def extract_late_passages(text: str, window: int = 700) -> str:
    """The late-work section of a long syllabus, not the opening."""
    plain = re.sub(r"\s+", " ", text or "").strip()
    if not plain:
        return ""
    spans: list[tuple[int, int]] = []
    for match in LATE_HINT.finditer(plain):
        start = max(0, match.start() - window)
        end = min(len(plain), match.end() + window)
        if start > 0:
            dot = plain.rfind(". ", start, match.start())
            if dot != -1:
                start = dot + 2
        if end < len(plain):
            dot = plain.find(". ", match.end(), end)
            if dot != -1:
                end = dot + 1
        spans.append((start, end))
    if not spans:
        return ""
    spans.sort()
    merged = [spans[0]]
    for a, b in spans[1:]:
        pa, pb = merged[-1]
        if a <= pb + 40:
            merged[-1] = (pa, max(pb, b))
        else:
            merged.append((a, b))
    return "\n\n".join(plain[a:b].strip() for a, b in merged)[:4000]


def _num(match, *groups) -> float:
    for g in groups:
        raw = match.group(g)
        if raw:
            try:
                return float(raw)
            except ValueError:
                continue
    return 0.0


def _grace_hours(plain: str) -> float:
    match = _GRACE.search(plain)
    if not match:
        return 0.0
    amount = _num(match, 1, 3)
    unit = (match.group(2) or match.group(4) or "hour").lower()
    if unit.startswith("day"):
        return amount * 24.0
    return amount


def _floor_percent(plain: str) -> float:
    match = _FLOOR.search(plain)
    if not match:
        return 0.0
    return _num(match, 1, 2)


def _max_percent(plain: str) -> float | None:
    match = _CAP.search(plain)
    return _num(match, 1) if match else None


def _max_days(plain: str) -> int | None:
    match = _MAX_DAYS.search(plain)
    if not match:
        return None
    number, unit = (match.group(1), match.group(2)) if match.group(1) else match.group(3, 4)
    return int(number) * (7 if unit.lower() == "week" else 1)


def _percent_per(plain: str) -> tuple[float, str] | None:
    if _LETTER_PER_DAY.search(plain):
        return (10.0, "day")
    for rx in (_PER_INTERVAL, _PER_INTERVAL_FLIP):
        match = rx.search(plain)
        if match:
            pct = _num(match, 1)
            unit = (match.group(2) or "day").lower()
            if unit.startswith("hour"):
                return (pct, "hour")
            return (pct, "day")
    return None


def parse(text: str) -> dict:
    """Turn syllabus prose into a dock the auto-grader can apply."""
    plain = re.sub(r"\s+", " ", text or "").strip()
    if not plain or not LATE_HINT.search(plain):
        return empty()
    out = empty()
    out["passage"] = extract_late_passages(plain) or plain[:1500]
    out["source"] = "syllabus"
    plain = _late_sentences(_digits(plain)) or _digits(plain)
    out["grace_hours"] = _grace_hours(plain)
    out["floor_percent"] = _floor_percent(plain)
    out["max_percent"] = _max_percent(plain)
    out["max_days"] = _max_days(plain)

    if _ACCEPTED_NO_PENALTY.search(plain) and not _percent_per(plain):
        out["kind"] = "no_penalty"
        out["summary"] = "Late work is accepted without a penalty, from the syllabus."
        return out

    per = _percent_per(plain)
    if per:
        percent, interval = per
        out["kind"] = "percent_per_hour" if interval == "hour" else "percent_per_day"
        out["percent"] = percent
        out["interval"] = interval
        bits = [f"{_fmt(percent)}% per {interval} late"]
        if out["grace_hours"]:
            bits.append(f"{_fmt(out['grace_hours'])} hour grace")
        out["summary"] = ", ".join(bits + _limits(out)) + ", from the syllabus."
        return out

    points = _POINTS_PER_DAY.search(plain)
    if points:
        out["kind"] = "points_per_day"
        out["percent"] = _num(points, 1)        # points, until the assignment is known
        bits = [f"{_fmt(out['percent'])} points per day late"]
        if out["grace_hours"]:
            bits.append(f"{_fmt(out['grace_hours'])} hour grace")
        out["summary"] = ", ".join(bits + _limits(out)) + ", from the syllabus."
        return out

    half = _HALF_CREDIT.search(plain)
    flat = _FLAT_PERCENT.search(plain)
    if half or flat:
        if half:
            percent = 50.0
        else:
            percent = _num(flat, 1)
            # "50% credit" means they keep half; "50% penalty" means they lose half.
            if "credit" in flat.group(0).lower() and percent <= 100:
                percent = 100.0 - percent
        out["kind"] = "flat_percent"
        out["percent"] = percent
        out["max_percent"] = None       # a single cut has nothing to cap
        out["summary"] = ", ".join([f"{_fmt(percent)}% off if late"] + _limits(out)) + ", from the syllabus."
        return out

    if _NONE.search(plain):
        out["kind"] = "none_accepted"
        out["summary"] = "Late work is not accepted, from the syllabus."
        return out

    out["kind"] = "unknown"
    out["summary"] = "The syllabus mentions late work, but the rate was not clear."
    return out


def _limits(rule: dict) -> list[str]:
    bits = []
    if rule.get("max_days"):
        bits.append(f"zero after {rule['max_days']} day{'' if rule['max_days'] == 1 else 's'}")
    if rule.get("max_percent"):
        bits.append(f"at most {_fmt(rule['max_percent'])}% off")
    if rule.get("floor_percent"):
        bits.append(f"not below {_fmt(rule['floor_percent'])}%")
    return bits


def for_assignment(policy: dict | None, possible: float | None) -> dict:
    """The course's rule as it works out on one assignment. "10 points a day"
    is a different percent of a 20-point assignment than of a 100-point one."""
    policy = policy or {}
    if policy.get("kind") != "points_per_day":
        return policy
    if not possible:
        return {**policy, "kind": "unknown",
                "summary": "The late rule is in points and this assignment has no point total."}
    return {**policy, "kind": "percent_per_day", "points_each": policy.get("percent"),
            "percent": round(100.0 * float(policy.get("percent") or 0) / float(possible), 4)}


def _fmt(value: float) -> str:
    if float(value).is_integer():
        return str(int(value))
    return str(value)


def _after_grace(seconds_late: int | float, policy: dict) -> int:
    grace = int(float(policy.get("grace_hours") or 0) * 3600)
    return max(0, int(seconds_late or 0) - grace)


def shown_days(seconds_late: int | float, policy: dict) -> float:
    """Days late the way the roster prints them: nearest tenth, after grace.

    A fraction of a day stays a fraction. Half a day is 0.5, not a whole day.
    The tenth matches the roster label (0.5 days late, 0.7 days late).
    """
    seconds = _after_grace(seconds_late, policy)
    if seconds <= 0:
        return 0.0
    # Half-up in integer seconds, so 0.7 days is not lost to binary fractions.
    tenths = (seconds * 10 + 43200) // 86400
    return tenths / 10.0


def intervals(seconds_late: int | float, policy: dict) -> int:
    """How many late hours, Canvas-style: round up, after any grace.

    Day penalties do not use this. A fraction of a day is that fraction,
    not the next whole day. See shown_days.
    """
    seconds = _after_grace(seconds_late, policy)
    if seconds <= 0:
        return 0
    step = 3600 if (policy.get("interval") or "day") == "hour" else 86400
    return (seconds + step - 1) // step


def _nick(student: dict) -> str:
    """The instructor's nickname, if one is stored. Never required."""
    try:
        from . import nicknames
        given = student.get("nickname")
        if given:
            return nicknames.clean(given)
        return nicknames.lookup(student.get("user_id"))
    except ValueError:
        return ""
    except Exception:  # noqa: BLE001
        return ""


def _name_variants(student: dict) -> list[str]:
    found: list[str] = []
    raws = [student.get("name"), student.get("sortable_name")]
    nick = _nick(student)
    if nick:
        try:
            from . import nicknames
            raws.append(nicknames.format_name(student.get("name") or "", nick))
        except Exception:  # noqa: BLE001
            pass
        sort = str(student.get("sortable_name") or "")
        if "," in sort:
            last = sort.split(",", 1)[0].strip()
        else:
            parts = str(student.get("name") or "").split()
            last = parts[-1] if len(parts) > 1 else ""
        if last and last.lower() != nick.lower():
            raws.append(f"{nick} {last}")
    for raw in raws:
        text = " ".join(str(raw or "").split())
        if text and text.lower() not in {n.lower() for n in found}:
            found.append(text)
        if "," in text:
            last, _, rest = text.partition(",")
            flipped = " ".join((rest.strip() + " " + last.strip()).split())
            if flipped and flipped.lower() not in {n.lower() for n in found}:
                found.append(flipped)
    given = ""
    sort = str(student.get("sortable_name") or "")
    if "," in sort:
        rest = sort.split(",", 1)[1].strip()
        given = rest.split()[0] if rest else ""
    else:
        parts = str(student.get("name") or "").split()
        given = parts[0] if parts else ""
    if len(given) >= 4:
        try:
            from .identity import ALSO_WORDS
        except Exception:  # noqa: BLE001
            ALSO_WORDS = set()
        if given.lower() not in ALSO_WORDS:
            found.append(given)
    return [n for n in sorted(found, key=len, reverse=True) if n]


def _claude_reading(instructions: str) -> tuple[str, dict | None]:
    """(the words the phrase rules still read, Claude's reading of the rest).

    A Grade all block that carries a reading of its own words is settled by
    that reading: Claude read those words once, before the run, and the
    instructor saw what it understood. Only the assignment's own notes are
    left to the phrase rules then. A block with no reading, or a reading of
    other words, is read by the phrase rules like everything else.
    """
    text = instructions or ""
    if runblock.BEGIN not in text:
        return text, None
    own, _said, reading = runblock.split(text)
    return (own, reading) if reading else (text, None)


def _named(names: list, student: dict) -> bool:
    wanted = {" ".join(str(n).split()).lower() for n in names or [] if str(n).strip()}
    if not wanted or not student:
        return False
    have = {v.lower() for v in _name_variants(student)}
    nick = _nick(student)
    if nick:
        have.add(nick.lower())
    return bool(wanted & have)


def _sentences(text: str) -> list[str]:
    """The instructions one statement at a time. Lines under "no late penalty
    for:" belong to that statement."""
    joined, heading = [], False
    for line in (text or "").splitlines():
        bare = line.strip()
        if heading and bare:
            joined[-1] += " " + bare.lstrip("-*• ") + ","
            continue
        heading = False
        if bare:
            joined.append(bare)
            heading = bare.endswith(":") and bool(_LIFT.search(bare) or _KEEP.search(bare))
    out = []
    for line in joined:
        out.extend(s.strip() for s in re.split(r"(?<=[.!?])\s+|;\s+(?!not\b)", line) if s.strip())
    return out


def _needles(student: dict) -> list[str]:
    """Every way this student could be written in an instruction."""
    needles = list(_name_variants(student))
    nick = _nick(student)
    # A one-word nickname is not a full name, so it is not in the list above.
    # Ordinary words ("will", "mark") stay out: those already mean something
    # else in an instruction.
    if nick and len(nick) >= 4:
        try:
            from .identity import ALSO_WORDS
        except Exception:  # noqa: BLE001
            ALSO_WORDS = set()
        if nick.lower() not in ALSO_WORDS:
            needles.append(nick)
    return needles


class Rules:
    """What typed instructions say about late penalties, person by person.

    Read a sentence at a time. A sentence that names somebody is about them and
    nobody else, whichever way it goes: "waive it for Jane Doe" does not lift
    the class, and "do not waive it for Jane Doe" does not lift Jane. What is
    said about a person beats what is said about the class, and the last word
    on either stands.

    `roster` is everyone the words could be naming. Without it a name is only
    recognised by its capital letter.
    """

    def __init__(self, text: str, roster=()):
        self.everyone: bool | None = None      # True lifted, False kept
        self.people: dict[int, bool] = {}
        self.excepted = False
        self._roster = [s for s in roster or () if s]
        self._patterns = [
            (i, " " in name, re.compile(
                r"(?<!\w)" + re.escape(name) + r"(?:'s|’s|s['’])?(?!\w)", re.I))
            for i, s in enumerate(self._roster) for name in _needles(s)]
        last: set[int] = set()
        last_stranger = False
        for sentence in _sentences(text):
            parts = _EXCEPT.split(sentence, maxsplit=1)
            head, tail = parts[0], parts[1] if len(parts) > 1 else ""
            named, others = self._named(head), self._named(tail)
            stranger = self._stranger(head)
            verdict = self._verdict(head)
            if not named and not stranger and _PRONOUN.search(head):
                # "Jane Doe was in the hospital. Waive it for her."
                named, stranger = set(last), last_stranger
            if named or stranger or others:
                last, last_stranger = named or others, stranger
            if verdict is None:
                continue
            for i in named:
                self.people[i] = verdict
            for i in others:
                self.people[i] = not verdict
            if named or stranger:
                continue
            if verdict is False:
                self.everyone = False
            elif self._class_wide(head):
                self.everyone = True
                self.excepted = self.excepted or bool(tail)

    @staticmethod
    def _verdict(words: str) -> bool | None:
        if not _LATE_WORD.search(words) and not _WAIVE_ALL.search(words):
            return None
        if _KEEP.search(words):
            return False
        return True if _LIFT.search(words) or _WAIVE_ALL.search(words) else None

    @staticmethod
    def _class_wide(words: str) -> bool:
        return bool(_WAIVE_ALL.search(words)) and not _THIS_STUDENT.search(words)

    @staticmethod
    def _stranger(words: str) -> bool:
        if _NAMES_SOMEONE.search(words):
            return True
        return any(m.group(1).lower() not in _NOT_A_PERSON
                   for m in _FOR_SOMEONE.finditer(words))

    def _named(self, words: str) -> set[int]:
        hits = []
        for i, full, pattern in self._patterns:
            for m in pattern.finditer(words):
                # "Jane Smith" is not Jane Doe.
                if not full and re.match(r"\s+[A-Z]", words[m.end():]):
                    continue
                hits.append((m.start(), m.end(), i, full))
        # A longer name covers a shorter one inside it ("jane smith").
        kept = [h for h in hits if not any(
            o[2] != h[2] and o[0] <= h[0] and o[1] >= h[1] and o[1] - o[0] > h[1] - h[0]
            for o in hits)]
        # One first name, two students: it cannot be told which, so neither.
        # A full name settles it for that student.
        return {h[2] for h in kept if h[3] or not any(
            o[2] != h[2] and o[:2] == h[:2] for o in kept)}

    def reason(self, student: dict | None) -> str:
        """Why this student's penalty is lifted, or empty."""
        for i, person in enumerate(self._roster):
            if person is student or person == student or (student and person.get("user_id") is not None
                                     and str(person.get("user_id")) == str(student.get("user_id"))):
                if i in self.people:
                    return ("Late penalty waived for this student by your instructions."
                            if self.people[i] else "")
                break
        if self.everyone:
            return "Late penalty waived for this assignment by your instructions."
        return ""


def waives_everyone(instructions: str, roster=()) -> bool:
    """True when the note lifts the penalty for the whole class, no exceptions."""
    text, reading = _claude_reading(instructions)
    if reading and reading["scope"] == "all":
        return True
    rules = Rules(text, roster)
    return bool(rules.everyone) and not rules.excepted


def rules_for(instructions: str, roster) -> Rules:
    """One reading of the instructions to use for a whole class."""
    return Rules(_claude_reading(instructions)[0], roster)


def waives_addressed_student(instructions: str) -> bool:
    """True when the note says "this student" and waives lateness.

    The box is for the whole assignment, so this does not lift the class.
    It only means something when the instructor is grading students they picked.
    """
    text = instructions or ""
    if not text.strip() or _KEEP.search(text):
        return False
    for match in _THIS_STUDENT.finditer(text):
        window = text[max(0, match.start() - 60):match.end() + 60]
        if _WAIVE_VERB.search(window) and _LATE_WORD.search(window):
            return True
    return False


def waiver(instructions: str, student: dict | None, *, addressed: bool = False,
           roster=None) -> str:
    """Why this student's late dock is lifted, or empty if it still applies.

    A name in the instructions ("ignore Jane Doe's tardy submission") lifts
    only that person. A sentence with no name lifts the whole assignment.
    A Grade all block Claude has read goes by that reading (_claude_reading).
    `roster` is the class (or a Rules already built from it), so a sentence
    about someone else is known to be about someone else.
    """
    text, reading = _claude_reading(instructions)
    student = student or {}
    if reading and reading["scope"] == "all":
        return "Late penalty waived for this run by your instructions."
    if reading and reading["scope"] == "some" and _named(reading["names"], student):
        return "Late penalty waived for this student by your instructions."
    if not text.strip():
        return ""
    if isinstance(roster, Rules):
        rules = roster
    else:
        people = [s for s in roster or () if s]
        if student not in people:
            people.append(student)
        rules = Rules(text, people)
    why = rules.reason(student)
    if why:
        return why
    if addressed and waives_addressed_student(text):
        return "Late penalty waived for this student by your instructions."
    return ""


def share_of(entry: dict | None) -> int:
    """How much of the late penalty the instructor wants applied, 0 to 100.

    Set by the slider on the student page, in steps of ten. A missing value is
    the whole penalty, which is what every entry had before the slider existed.
    """
    raw = (entry or {}).get("late_share")
    if raw is None:
        return 100
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return 100
    return int(max(0, min(100, round(value / 10.0) * 10)))


def deduction(entry: dict, earned: float, possible: float | None = None) -> float:
    """Points to take off the earned score, after the instructor's share.

    ``late_penalty["points"]`` stays the full syllabus amount; the share on
    the entry scales it here, so re-pricing the penalty never loses the
    instructor's choice.
    """
    full = full_deduction(entry, earned, possible)
    share = share_of(entry)
    if share >= 100 or not full:
        return full
    return round(full * share / 100.0, 2)


def full_deduction(entry: dict, earned: float, possible: float | None = None) -> float:
    """Points the syllabus rule takes off the earned score. 0 if nothing applies.

    A per-day rule is that fraction of the assignment's points. 10% a day on
    a 100-point assignment is 10 points a day, so 0.5 days is 5 points off
    and 0.7 days is 7. It is not 10% of whatever score they earned, and a
    fraction of a day is not rounded up to a whole day.
    """
    lp = (entry or {}).get("late_penalty") or {}
    if not lp.get("applied"):
        return 0.0
    earned = max(0.0, float(earned or 0))
    if lp.get("kind") == "none_accepted" or lp.get("past_window"):
        return round(earned, 2)
    percent = float(lp.get("percent") or 0)
    kind = lp.get("kind") or ""
    if kind == "percent_per_day":
        days = lp.get("days")
        if days is None:
            days = float(lp.get("units") or 0)
        base = lp.get("base")
        if base is None:
            base = possible
        if not base:
            base = earned
        base = max(0.0, float(base))
        points = float(days) * percent / 100.0 * base
        floor = float(lp.get("floor_percent") or 0)
        if floor and base:
            lowest = base * floor / 100.0
            points = min(points, max(0.0, earned - lowest))
        if lp.get("max_percent"):
            points = min(points, base * float(lp["max_percent"]) / 100.0)
        return round(min(max(points, 0.0), earned), 2)
    units = int(lp.get("units") or 0)
    if kind == "flat_percent":
        pct = percent
    elif kind in ("percent_per_hour", "canvas"):
        pct = percent * max(units, 0)
    else:
        return 0.0
    floor = float(lp.get("floor_percent") or 0)
    cap = max(0.0, 100.0 - floor)
    if lp.get("max_percent"):
        cap = min(cap, float(lp["max_percent"]))
    pct = min(max(pct, 0.0), cap)
    return round(earned * pct / 100.0, 2)


UNREAD_NOTE = ("This work is late and the syllabus could not be read, so no late penalty was "
               "taken. Reopen the assignment to try again.")
UNREAD_FLAG = "late penalty not worked out"


def attach(graded: dict, submission: dict, policy: dict | None,
           possible: float | None = None) -> dict:
    """Stamp a late_penalty on one auto-grade result. Does not change scores."""
    graded = dict(graded or {})
    policy = for_assignment(policy, possible)
    if not submission or not submission.get("late"):
        return graded
    if graded.get("total") is None:
        return graded
    if policy.get("unread"):
        # Not the same as "no rule". Held, so it cannot go out at full score.
        graded["late_penalty"] = {"kind": "unread", "applied": False, "points": 0,
                                  "seconds": int(submission.get("seconds_late") or 0),
                                  "summary": UNREAD_NOTE}
        graded["needs_human"] = True
        graded["needs_human_reason"] = " ".join(
            t for t in (UNREAD_NOTE, graded.get("needs_human_reason")) if t)
        graded["flags"] = [*(graded.get("flags") or []), UNREAD_FLAG]
        return graded
    seconds = int(submission.get("seconds_late") or 0)
    kind = policy.get("kind") or "none"
    # Day cuts follow the fraction printed on the roster. Hour cuts still
    # round up; a per-day rule does not.
    if kind == "percent_per_day" and not policy.get("canvas_applies"):
        units = shown_days(seconds, policy)
    else:
        units = intervals(seconds, policy)
    lp = {
        "kind": kind,
        "seconds": seconds,
        "units": units,
        "percent": float(policy.get("percent") or 0),
        "interval": policy.get("interval") or "day",
        "grace_hours": float(policy.get("grace_hours") or 0),
        "floor_percent": float(policy.get("floor_percent") or 0),
        "max_percent": policy.get("max_percent"),
        "max_days": policy.get("max_days"),
        "summary": policy.get("summary") or "",
        "source": policy.get("source") or "syllabus",
        "applied": False,
        "past_window": False,
    }
    if kind == "percent_per_day":
        lp["days"] = units
        if possible:
            lp["base"] = float(possible)
    if policy.get("canvas_applies"):
        lp["kind"] = "canvas"
        lp["summary"] = policy.get("summary") or (
            "Canvas already deducts for lateness; Studio will not dock twice.")
        graded["late_penalty"] = lp
        return graded
    if kind not in APPLY_KINDS:
        graded["late_penalty"] = lp
        return graded
    max_days = policy.get("max_days")
    if kind in ("percent_per_day", "flat_percent") and max_days is not None:
        if _after_grace(seconds, policy) / 86400.0 > float(max_days):
            lp["past_window"] = True
            lp["kind"] = "none_accepted"
            lp["summary"] = f"Past the {max_days}-day window in the syllabus; score is zero."
    elif kind == "percent_per_hour" and max_days is not None:
        if units > int(max_days) * 24:
            lp["past_window"] = True
            lp["kind"] = "none_accepted"
            lp["summary"] = f"Past the {max_days}-day window in the syllabus; score is zero."
    if units <= 0 and not lp["past_window"] and kind != "none_accepted":
        if float(policy.get("grace_hours") or 0) and _after_grace(seconds, policy) <= 0:
            lp["summary"] = "Late, but inside the grace period. No deduction."
        elif kind == "percent_per_day":
            lp["summary"] = "Less than a tenth of a day late. No deduction."
        else:
            lp["summary"] = "Late, but inside the grace period. No deduction."
        graded["late_penalty"] = lp
        return graded
    if kind == "none_accepted" or lp["past_window"]:
        lp["applied"] = True
        lp["kind"] = "none_accepted"
        lp["points"] = round(float(graded.get("total") or 0), 2)
        lp["summary"] = lp["summary"] or "Late work is not accepted, from the syllabus."
        graded["late_penalty"] = lp
        flags = list(graded.get("flags") or [])
        flags.append("late penalty: not accepted")
        graded["flags"] = flags
        return graded
    lp["applied"] = True
    earned_now = float(graded.get("total") or 0)
    lp["points"] = deduction({"late_penalty": {**lp, "applied": True}},
                             earned_now, possible)
    if kind == "flat_percent":
        lp["summary"] = f"{_fmt(lp['percent'])}% off for being late, from the syllabus."
    elif kind == "percent_per_day":
        days = float(lp.get("days") or 0)
        word = "day" if days == 1 else "days"
        lp["summary"] = (
            f"{_fmt(days)} {word} late (−{_fmt(lp['points'])} pts), "
            + (f"{_fmt(policy['points_each'])} points per day" if policy.get("points_each")
               else f"{_fmt(lp['percent'])}% of the assignment per day") + ", from the syllabus.")
    else:
        unit = "hour" if lp["interval"] == "hour" else "day"
        lp["summary"] = (
            f"{_fmt(lp['percent'])}% × {units} {unit}{'s' if units != 1 else ''} late"
            f" (−{ _fmt(lp['points'])} pts), from the syllabus.")
    flags = list(graded.get("flags") or [])
    flags.append("late penalty applied")
    graded["flags"] = flags
    graded["late_penalty"] = lp
    return graded


def refresh(entry: dict, earned: float, possible: float | None = None) -> dict:
    """Recompute points after a hand edit of the earned score.

    A per-day cut is a fraction of the assignment, so editing the earned
    score does not change how many points the lateness costs. It still
    cannot take off more than they earned.
    """
    lp = dict((entry or {}).get("late_penalty") or {})
    if not lp:
        return lp
    if possible and not lp.get("base"):
        lp["base"] = float(possible)
    lp["points"] = deduction({"late_penalty": lp}, earned, possible)
    return lp


def load(client, course_id, plain_html: Callable[[str], str]) -> dict:
    """Syllabus (and Canvas, if it already deducts) for one course."""
    chunks: list[str] = []
    unread = False
    try:
        course = client.course_detail(course_id, include=["syllabus_body"])
        syl = plain_html(course.get("syllabus_body") or "")
        passage = extract_late_passages(syl)
        if passage:
            chunks.append(passage)
        elif LATE_HINT.search(syl or ""):
            chunks.append(syl[:2500])
    except Exception:  # noqa: BLE001
        unread = True
    try:
        pages = client.pages(course_id)
    except Exception as exc:  # noqa: BLE001
        pages = []
        # A course with Pages switched off answers 404. That is an answer.
        unread = unread or getattr(exc, "status", None) != 404
    for page in pages or []:
        title = str(page.get("title") or "")
        if not SYLLABUS_TITLE.search(title) and not LATE_HINT.search(title):
            continue
        slug = page.get("url")
        try:
            full = client.page(course_id, slug) if slug else page
        except Exception:  # noqa: BLE001
            unread = True
            continue
        plain = plain_html(full.get("body") or "")
        passage = extract_late_passages(plain) or (
            plain[:2500] if SYLLABUS_TITLE.search(title) or LATE_HINT.search(title) else "")
        if passage:
            chunks.append(passage)
    parsed = parse("\n\n".join(chunks))
    # Half of it unread with a clear rule in the other half is still a rule.
    # With none, it must not be taken for a course that has none.
    if unread and parsed.get("kind") in ("none", "unknown"):
        parsed = {**empty("The syllabus could not be read from Canvas."), "unread": True}

    canvas = None
    read_failed = False
    getter = getattr(client, "course_late_policy", None)
    try:
        if callable(getter):
            canvas = getter(course_id)
        elif hasattr(client, "get"):
            raw = client.get(f"/courses/{course_id}/late_policy")
            canvas = (raw or {}).get("late_policy") if isinstance(raw, dict) else None
    except Exception:  # noqa: BLE001
        canvas = None
        read_failed = True
    # Studio grades lateness and Canvas never does: a push clears Canvas's
    # deduction (see canvas_late_on in server.push). Canvas's own numbers are
    # used only when the syllabus states no rule of its own.
    #
    # None means "could not tell", and it is not the same as off. Reading a
    # failed request as off let Canvas take its cut on top of Studio's, and
    # Studio never saw it (IST 2824, Fall 2026): the push clears Canvas's
    # deduction whenever this is not a definite False.
    parsed["canvas_late_on"] = (None if read_failed else
                                bool(isinstance(canvas, dict)
                                     and canvas.get("late_submission_deduction_enabled")))
    parsed["canvas_applies"] = False
    if (parsed["canvas_late_on"] and (parsed.get("kind") or "none") == "none"
            and not parsed.get("unread")):
        interval = str(canvas.get("late_submission_interval") or "day").lower()
        if interval not in ("day", "hour"):
            interval = "day"
        percent = float(canvas.get("late_submission_deduction") or 0)
        floor = 0.0
        if canvas.get("late_submission_minimum_percent_enabled"):
            floor = float(canvas.get("late_submission_minimum_percent") or 0)
        parsed["kind"] = "percent_per_hour" if interval == "hour" else "percent_per_day"
        parsed["percent"] = percent
        parsed["interval"] = interval
        parsed["floor_percent"] = floor
        parsed["source"] = "canvas"
        parsed["summary"] = (
            f"{_fmt(percent)}% per {interval} late, from the Canvas late policy"
            + (f", not below {_fmt(floor)}%" if floor else "")
            + ". Studio takes it; Canvas's own deduction is cleared on push.")
    return parsed


def true_lateness(sub: dict) -> tuple[bool, int]:
    """Whether the work came in after its due date, and by how many seconds.

    Canvas stops calling a submission late once its status is set to None,
    which Studio does at the push so Canvas cannot take its own deduction.
    The work was still late, and Studio's penalty depends on knowing that,
    so a None status is checked against the submit time and the due date. The
    due date is the student's own, so an extension counts.
    """
    if sub.get("late"):
        return True, int(sub.get("seconds_late") or 0)
    if str(sub.get("late_policy_status") or "") != "none":
        return False, 0
    submitted, due = sub.get("submitted_at"), sub.get("cached_due_date")
    if not submitted or not due:
        return False, 0
    try:
        when = datetime.fromisoformat(str(submitted).replace("Z", "+00:00"))
        deadline = datetime.fromisoformat(str(due).replace("Z", "+00:00"))
        seconds = int((when - deadline).total_seconds())
    except (TypeError, ValueError):
        return False, 0
    if sub.get("submission_type") == "online_quiz":
        # Canvas allows a quiz a minute, for one that hands itself in at the
        # deadline. A forced push sets None on work that was on time too.
        seconds -= 60
    return (True, seconds) if seconds > 0 else (False, 0)
