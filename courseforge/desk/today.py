"""One list of what is waiting on the instructor, across every course.

Each line has a reason and a door: what it is, how long it has waited, and the
screen where it gets done. The order is lateness against the instructor's own
goals for answering and grading, so the list says what to do next and not only
what exists.
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta

from .common import ago, day_of, days_since, is_thanks, nice_day, parse_date, parse_iso, plural
from .sweep import due_for

STOP = set("""a about all am an and any are as at be been but by can cant could did didnt do does dont for
from get go had has have hello help her hey hi him his how i id if im in is isnt it its ive just know let
like may me mine more my need new no not of on one or our out please she should so some somewhere still
tell than thank thanks that the their them there they this to too up us use want was way we were what when
where which who why will with would you your yours else posted find send professor instructor question
class course assignment work canvas module modules link""".split())


def _stem(word: str) -> str:
    for tail in ("ing", "es", "ed", "s"):
        if word.endswith(tail) and len(word) - len(tail) >= 4:
            return word[: -len(tail)]
    return word


def keywords(text: str) -> set[str]:
    words = re.findall(r"[a-z0-9]+", str(text or "").lower().replace("'", ""))
    return {_stem(w) for w in words if w not in STOP and (len(w) > 2 or w.isdigit())}


def waiting_threads(threads: list[dict]) -> list[dict]:
    """Inbox threads where the last word is the student's and it asks for something."""
    return [t for t in threads
            if t.get("in_inbox") and not t.get("i_spoke_last") and t.get("people") and not is_thanks(t["last"])]


def same_question(threads: list[dict], least: int = 3) -> list[dict]:
    """Threads in one course that ask about the same thing."""
    out = []
    for cid in {t["course"] for t in threads}:
        rows = [(t, keywords(f"{t['subject']} {t['last']}")) for t in threads if t["course"] == cid]
        used: set[str] = set()
        for t, mine in rows:
            if t["id"] in used or len(mine) < 2:
                continue
            near = [(o, w) for o, w in rows if o["id"] not in used
                    and len(mine & w) >= 2 and len(mine & w) >= 0.5 * min(len(mine), len(w))]
            people = {o["people"][0]["id"] for o, _w in near}
            if len(people) < least:
                continue
            used |= {o["id"] for o, _w in near}
            tally: dict[str, int] = {}
            for _o, words in near:
                for w in words:
                    tally[w] = tally.get(w, 0) + 1
            common = {w for w, n in tally.items() if n >= 0.6 * len(near)}
            out.append({"course": cid, "threads": [o for o, _w in near], "about": _in_order(common, near)})
    return out


def _in_order(common: set[str], near) -> str:
    """The shared words as somebody wrote them: the shortest stretch of one message holding them all."""
    best = ""
    for t, _w in near:
        words = re.findall(r"[A-Za-z0-9'-]+", t["last"])
        stems = [_stem(w.lower()) for w in words]
        spots = [i for i, w in enumerate(stems) if w in common]
        for a in spots:
            for b in spots:
                if a <= b and set(stems[a:b + 1]) >= common and (not best or b - a + 1 < len(best.split())):
                    best = " ".join(words[a:b + 1])
    return best if 0 < len(best.split()) <= 6 else ", ".join(sorted(common)[:4])


def open_comments(snap: dict, now: datetime) -> list[dict]:
    """Questions students left on their own work that nobody has answered.

    A comment made before the grade came back was read with the work. On
    ungraded work only a real question counts, since the grading line already
    covers it."""
    names = {a["id"]: a for a in snap["assignments"]}
    out = []
    for s in snap["subs"]:
        said = s.get("said") or []
        if not said or s["u"] not in snap["students"] or said[-1]["by"] != s["u"]:
            continue
        last = said[-1]
        if is_thanks(last["text"]) or (s["graded"] and str(last["at"]) <= str(s["graded"]) and s["current"]):
            continue
        if not s["graded"] and "?" not in last["text"]:
            continue
        a = names.get(s["a"]) or {}
        out.append({"course_id": snap["id"], "course": snap["title"], "assignment_id": s["a"],
                    "assignment": a.get("name") or "", "user_id": s["u"],
                    "name": snap["students"][s["u"]]["name"], "text": last["text"], "at": last["at"],
                    "url": a.get("url") or ""})
    return sorted(out, key=lambda c: str(c["at"]))


def needs_grade(s: dict) -> bool:
    if s["excused"] or not s["sent"]:
        return False
    return s["state"] in ("submitted", "pending_review") or not s["current"]


def to_grade(snap: dict, now: datetime) -> list[dict]:
    """Assignments with work waiting. Early work isn't waiting until it's due."""
    out = []
    waiting: dict[str, list[dict]] = {}
    for s in snap["subs"]:
        if needs_grade(s) and s["u"] in snap["students"]:
            waiting.setdefault(s["a"], []).append(s)
    for a in snap["assignments"]:
        rows = waiting.get(a["id"])
        if not rows:
            continue
        since = []
        for s in rows:
            sent = parse_iso(s["sent"])
            due = parse_iso(due_for(a, s["u"], snap["students"][s["u"]].get("section_id") or ""))
            since.append(max(sent, due) if due else sent)
        oldest = min(since)
        out.append({"course_id": snap["id"], "course": snap["title"], "assignment_id": a["id"], "name": a["name"],
                    "n": len(rows), "since": oldest.isoformat(), "early": oldest > now,
                    "again": sum(1 for s in rows if s["state"] == "graded"),
                    "late": sum(1 for s in rows if s["late"]), "points": a["points"], "url": a["url"],
                    "quiz": bool(a["quiz"]), "due": a["due"]})
    return sorted(out, key=lambda r: r["since"])


def build(snaps, threads, duties, findings, slipping, follow, cfg, hidden, now: datetime) -> dict:
    """The day's list. Every line: when it belongs, what it is, why, and where to go."""
    items: list[dict] = []
    today = now.astimezone().date()
    titles = {s["id"]: s["title"] for s in snaps}

    def add(key, kind, when, sort, title, why, href, label, course_id="", **more):
        items.append({"id": key, "kind": kind, "when": when, "sort": sort, "title": title, "why": why,
                      "href": href, "label": label, "course_id": course_id,
                      "course": titles.get(course_id) or "", **more})

    for d in duties:
        due = parse_date(d.get("due"))
        if d.get("done") or not due:
            continue
        left = (due - today).days
        if left > max(7, int(d.get("lead") or 0)):
            continue
        when = "now" if left <= 0 else "today" if left <= 2 else "week"
        why = (f"{plural(-left, 'day')} overdue" if left < 0 else "Due today" if left == 0
               else "Due tomorrow" if left == 1 else f"Due {nice_day(due)}")
        if left <= 0 and d.get("time"):
            why += f" at {d['time']}"
        add(f"duty:{d['id']}", "duty", when, left - 50, d["title"], why, f"#/paperwork/{d['id']}", "Open",
            d.get("course_id") or "", due=d["due"])

    mail = waiting_threads(threads)
    groups = same_question(mail)
    grouped = {t["id"] for g in groups for t in g["threads"]}
    goal = max(1, int(cfg["reply_hours"]))
    for g in groups:
        oldest = min(g["threads"], key=lambda t: str(t["at"]))
        about = g["about"]
        add("same:" + "-".join(sorted(t["id"] for t in g["threads"])), "same", "now", -60,
            f"{len(g['threads'])} students are asking the same thing" + (f": {about}" if about else ""),
            f"The first one has waited {ago(oldest['at'], now)}. One announcement can answer all of them.",
            f"#/announce/{g['course']}", "Answer once", g["course"],
            threads=[{"id": t["id"], "name": t["people"][0]["name"], "user_id": t["people"][0]["id"],
                      "text": t["last"], "at": t["at"]} for t in g["threads"]])
    for t in mail:
        if t["id"] in grouped:
            continue
        age = (days_since(t["at"], now) or 0) * 24
        when = "now" if age >= goal else "today" if age >= goal / 2 else "week"
        add(f"mail:{t['id']}:{t['at']}", "mail", when, -age / goal * 10, f"{t['people'][0]['name']} is waiting for an answer",
            f"“{t['last'][:140]}” Sent {ago(t['at'], now)} ago.", f"#/inbox/{t['id']}", "Reply", t["course"],
            user_id=t["people"][0]["id"])

    for snap in snaps:
        for c in open_comments(snap, now):
            age = (days_since(c["at"], now) or 0) * 24
            add(f"comment:{c['assignment_id']}:{c['user_id']}:{c['at']}", "comment",
                "now" if age >= goal else "today", -age / goal * 10,
                f"{c['name']} left a question on {c['assignment']}",
                f"“{c['text'][:140]}” Left {ago(c['at'], now)} ago.",
                f"#/course/{c['course_id']}/a/{c['assignment_id']}", "Open the work", c["course_id"],
                user_id=c["user_id"])
        for g in to_grade(snap, now):
            age = days_since(g["since"], now) or 0
            limit = max(1, int(cfg["grade_days"]))
            when = "now" if age >= limit else "today" if age >= limit * 0.6 else "week"
            extra = ([f"{g['late']} late"] if g["late"] else []) + ([f"{g['again']} turned in again"] if g["again"] else [])
            why = (f"Not due until {nice_day(day_of(g['due'], snap['tz']))}, so there's no rush." if g["early"]
                   else f"The oldest has waited {ago(g['since'], now)}. Your goal is {plural(limit, 'day')}.")
            if extra:
                why += f" Includes {' and '.join(extra)}."
            add(f"grade:{g['assignment_id']}:{g['n']}", "grade", "week" if g["early"] else when,
                40 if g["early"] else -age / limit * 10, f"Grade {g['name']} ({g['n']})", why,
                f"#/course/{g['course_id']}/a/{g['assignment_id']}", "Grade", g["course_id"], n=g["n"],
                early=g["early"])

    for f in findings:
        if f["level"] == "fix":
            add(f"check:{f['id']}", "check", "today", -5, f["title"], f["detail"],
                f"#/gradebook/{f['course_id']}", "Look", f["course_id"])
    fresh = [r for r in slipping if not r["contact"]
             or (days_since(r["contact"]["at"], now) or 0) > 7]
    if fresh:
        names = ", ".join(r["name"] for r in fresh[:3]) + (f" and {len(fresh) - 3} more" if len(fresh) > 3 else "")
        add("care:" + str(len(fresh)) + ":" + fresh[0]["id"], "care", "today", -4,
            f"{plural(len(fresh), 'student')} could use a word from you",
            f"{names}. Nobody has been in touch with them this week.", "#/reach", "See who")
    for c in follow:
        due = parse_date(c.get("follow_up"))
        if due and due <= today:
            add(f"follow:{c['id']}", "follow", "today", -6, f"Check back with {c.get('name') or 'a student'}",
                f"You said you would by {nice_day(due)}: {c.get('about') or ''}".strip(), "#/reach", "Open",
                c.get("course_id") or "", user_id=c.get("user_id"))

    kept, put_off = [], []
    for item in items:
        until = (hidden.get(item["id"]) or {}).get("until")
        (put_off if until and str(until) > now.isoformat() else kept).append(item)
    rank = {"now": 0, "today": 1, "week": 2}
    kept.sort(key=lambda i: (rank[i["when"]], i["sort"], i["title"]))
    return {"items": kept, "put_off": put_off}


def deadlines(snaps, duties, now: datetime, days: int = 7) -> list[dict]:
    """What is due in the next week: students' work, and the instructor's own."""
    out = []
    first = now.astimezone().date()
    last = first + timedelta(days=days)
    for snap in snaps:
        for a in snap["assignments"]:
            day = day_of(a["due"], snap["tz"])
            if a["published"] and day and first <= day < last:
                sent = sum(1 for s in snap["subs"] if s["a"] == a["id"] and s["sent"])
                out.append({"day": day.isoformat(), "title": a["name"], "course": snap["title"],
                            "course_id": snap["id"], "assignment_id": a["id"], "kind": "work",
                            "in": sent, "of": len(snap["students"])})
    for d in duties:
        day = parse_date(d.get("due"))
        if day and not d.get("done") and first <= day < last:
            out.append({"day": day.isoformat(), "title": d["title"], "kind": "duty", "id": d["id"], "course": ""})
    return sorted(out, key=lambda r: (r["day"], r["kind"], r["title"]))
