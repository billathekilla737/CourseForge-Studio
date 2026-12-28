"""Things in a gradebook that are probably not what the instructor meant.

Each finding says what is odd, who it touches and what it does to a grade. It
is arithmetic over the last read; none of it is a judgement about a student,
and nothing is changed from here without the confirm gate.
"""
from __future__ import annotations

from datetime import datetime

from .common import letter, next_letter_gap, parse_iso, plural
from .sweep import due_for

ORDER = {"fix": 0, "look": 1, "know": 2}
NEAR = 1.0                  # percent short of the next letter


def _person(snap, uid) -> dict:
    s = snap["students"].get(uid) or {}
    return {"user_id": uid, "name": s.get("name") or uid}


def _past(a, uid, snap, now) -> bool:
    due = parse_iso(due_for(a, uid, (snap["students"].get(uid) or {}).get("section_id") or ""))
    return bool(due and due < now)


def check(snap: dict, scale: dict, now: datetime) -> list[dict]:
    """Every finding for one course, the ones worth fixing first."""
    out: list[dict] = []

    def say(kind, level, title, detail, a=None, people=(), **more):
        out.append({"id": f"{snap['id']}:{kind}:{(a or {}).get('id') or ''}", "kind": kind, "level": level,
                    "title": title, "detail": detail, "course_id": snap["id"], "course": snap["title"],
                    "assignment_id": (a or {}).get("id") or "", "assignment": (a or {}).get("name") or "",
                    "url": (a or {}).get("url") or "",
                    "people": sorted((_person(snap, u) for u in people), key=lambda p: p["name"]), **more})

    enrolled = set(snap["students"])
    rows: dict[str, list[dict]] = {}
    for s in snap["subs"]:
        if s["u"] in enrolled:
            rows.setdefault(s["a"], []).append(s)
    weights = {g["id"]: g for g in snap["groups"]}
    # These two happen on nearly every assignment, so each is one line for the course.
    outside_blank: list[tuple[dict, list[str]]] = []
    never: list[tuple[dict, list[str]]] = []

    for a in snap["assignments"]:
        if not a["published"]:
            due = parse_iso(a["due"])
            if due and due < now:
                say("unpublished", "look", f"{a['name']} was due and students can't see it",
                    "It isn't published, so nobody could turn it in.", a)
            continue
        mine, points = rows.get(a["id"], []), a["points"] or 0
        counts = not a["omit"] and points > 0
        nothing_in = [s for s in mine if not s["sent"] and not s["excused"]]
        zeros = [s for s in nothing_in if s["score"] == 0 and s["state"] == "graded"]
        due_people = [s for s in mine if _past(a, s["u"], snap, now)]
        outside = "external_tool" in a["types"]

        if counts and len(mine) >= 3 and len(zeros) >= max(3, 0.6 * len(mine)):
            say("class_zero", "fix", f"{a['name']} gave {plural(len(zeros), 'student')} a zero for nothing turned in",
                "Most of the class has a zero here and no work. If this wasn't something they had to "
                "submit, excuse it or clear the zeros so it stops pulling their grades down.",
                a, [s["u"] for s in zeros])
        elif counts and outside and due_people:
            blank = [s for s in due_people if (s["score"] in (None, 0)) and not s["excused"] and not s["sent"]]
            if blank and len(blank) < len(mine):
                outside_blank.append((a, [s["u"] for s in blank]))

        turned_in_zero = [s for s in mine if s["sent"] and s["score"] == 0 and s["state"] == "graded" and points > 0]
        if turned_in_zero:
            say("zero_on_work", "fix", f"{a['name']}: {plural(len(turned_in_zero), 'student')} turned it in and has a zero",
                "Open the work and check it was meant.", a, [s["u"] for s in turned_in_zero])
        over = [s for s in mine if points and s["score"] is not None and s["score"] > points]
        if over:
            say("over", "look", f"{a['name']}: {plural(len(over), 'score')} over the {points:g} points possible",
                "Fine if it's extra credit. Otherwise it may be a typing slip.", a, [s["u"] for s in over])
        hidden = [s for s in mine if s["state"] == "graded" and s["score"] is not None and not s["posted"]]
        if hidden:
            say("hidden", "fix", f"{a['name']}: {plural(len(hidden), 'grade')} students can't see yet",
                "The scores are in but were never posted, so students still see a blank.", a,
                [s["u"] for s in hidden])
        if counts:
            open_ended = [s for s in due_people if s["score"] is None and not s["sent"] and not s["excused"]
                          and not outside and _closed(a, s["u"], snap, now)]
            if open_ended and not ({"none", "not_graded"} & set(a["types"])):
                never.append((a, [s["u"] for s in open_ended]))
            scored = [s["score"] / points for s in mine if s["score"] is not None and s["sent"]]
            if len(scored) >= 8 and sum(scored) / len(scored) < 0.6:
                say("hard", "know", f"{a['name']} averaged {100 * sum(scored) / len(scored):.0f}%",
                    "Low for the whole class. Worth a look at the instructions or the key before "
                    "deciding it was them.", a)
        if not a["due"] and counts and not a["overrides"]:
            say("no_date", "know", f"{a['name']} has no due date",
                "It won't show on anyone's calendar, and nothing marks it late or missing.", a)
        if snap["weighted"] and counts and (weights.get(a["group"]) or {}).get("weight") == 0:
            name = (weights.get(a["group"]) or {}).get("name") or "its group"
            say("no_weight", "look", f"{a['name']} counts for nothing",
                f"{name} is worth 0% of the grade, so the score here changes no one's average.", a)

    if outside_blank:
        who = {u for _a, us in outside_blank for u in us}
        say("publisher", "look", f"{plural(len(who), 'student')} with a blank or a zero on publisher work",
            "A score that never came across looks the same as work never done. Compare these with the "
            "publisher's gradebook.", people=who, items=_lines(outside_blank))
    if never:
        who = {u for _a, us in never for u in us}
        say("blank", "know", f"{plural(len(who), 'student')} with closed work that was never turned in or scored",
            "A blank doesn't count in the grade they see now, but it counts as a zero in the final grade.",
            people=who, items=_lines(never))
    if snap["weighted"] and snap["groups"]:
        total = sum(float(g["weight"] or 0) for g in snap["groups"])
        if abs(total - 100) > 0.01:
            say("weights", "fix", f"The grade weights add up to {total:g}%",
                "Canvas will still work out a percentage, but not the one in your syllabus.")

    drop, near = [], []
    for uid, s in snap["students"].items():
        now_l, end_l = letter(s["current"], scale), letter(s["final"], scale)
        if s["current"] is not None and s["final"] is not None and now_l != end_l:
            drop.append(uid)
        gap = next_letter_gap(s["current"], scale)
        if gap and gap[1] <= NEAR:
            near.append(uid)
    later = any(parse_iso(a["due"]) and parse_iso(a["due"]) > now for a in snap["assignments"] if a["published"])
    if drop and not later:
        say("mismatch", "fix", f"{plural(len(drop), 'student')} would file a lower letter than Canvas shows them",
            "Everything is due, and blanks count as zeros in the final grade. Fill in or excuse the "
            "blanks before you file.", people=drop)
    if near:
        say("near", "know", f"{plural(len(near), 'student')} within {NEAR:g} point of the next letter",
            "Worth knowing before grades are final.", people=near)
    out.sort(key=lambda f: (ORDER[f["level"]], -len(f["people"]), f["title"]))
    return out


def _lines(rows) -> list[str]:
    return [f"{a['name']}: {len(us)}" for a, us in rows]


def _closed(a, uid, snap, now) -> bool:
    lock = parse_iso(a["lock"])
    for o in a["overrides"]:
        if uid in o["students"] and "lock" in o:
            lock = parse_iso(o["lock"])
    return bool(lock and lock < now) if lock else _past(a, uid, snap, now)
