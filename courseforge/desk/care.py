"""Who has gone quiet, why the desk thinks so, and what was done about it.

The reasons are counted from the gradebook and shown in full beside each
student: no score out of 100, nothing learned from anyone else. A note of every
call, talk and message is kept, because "did anyone reach out?" is the first
thing asked when a student stops coming.
"""
from __future__ import annotations

from datetime import datetime

from .common import day_of, days_since, letter, nice_day, parse_date, parse_iso, plural
from .sweep import due_for

WAYS = ("message", "email", "phone", "in person", "video call", "referral", "other")


def standing(snap: dict, uid: str, now: datetime, by_pair: dict, attend: dict | None = None) -> dict:
    """What this student owes and how recently they were seen, in one course."""
    person = snap["students"][uid]
    owed, recent, turned = [], [], []
    for a in snap["assignments"]:
        s = by_pair.get((a["id"], uid))
        if s is None or s["excused"]:
            continue
        if s["sent"]:
            turned.append(s["sent"])
        due = parse_iso(due_for(a, uid, person.get("section_id") or ""))
        if not a["published"] or not due or due > now or a["omit"] or not (a["points"] or 0):
            continue
        if {"none", "not_graded", "on_paper"} & set(a["types"]):
            continue
        # No work, and no score someone gave it: missing whether or not Canvas
        # has filled in a zero.
        gone = not s["sent"] and not (s["score"] or 0) > 0
        recent.append((due, gone))
        if gone:
            locks = [o["lock"] for o in a["overrides"] if uid in o["students"]] or [a["lock"]]
            lock = parse_iso(locks[0])
            owed.append({"assignment_id": a["id"], "name": a["name"], "due": a["due"], "points": a["points"],
                         "open": lock is None or lock > now, "url": a["url"]})
    recent.sort(reverse=True, key=lambda r: r[0])
    last_four = [gone for _due, gone in recent[:4]]
    marks = attend or {}
    return {"owed": sorted(owed, key=lambda o: str(o["due"] or ""), reverse=True), "last_four": last_four,
            "due_so_far": len(recent), "turned_in": len(turned), "last_work": max(turned, default=None),
            "last_activity": person["last_activity"], "current": person["current"],
            "absent": marks.get("absent") or 0}


def class_wide(snap: dict) -> set[str]:
    """Assignments almost nobody turned in. That says something about the
    assignment, so it is not held against anybody."""
    seen: dict[str, list[bool]] = {}
    for s in snap["subs"]:
        if s["u"] in snap["students"]:
            seen.setdefault(s["a"], []).append(bool(s["sent"] or (s["score"] or 0) > 0 or s["excused"]))
    return {aid for aid, got in seen.items() if len(got) >= 5 and sum(got) < 0.25 * len(got)}


def reasons(st: dict, now: datetime, cfg: dict) -> list[dict]:
    out = []
    missed = sum(st["last_four"])
    if st["due_so_far"] and not st["turned_in"]:
        out.append({"weight": 5, "text": "has never turned anything in"})
    elif missed >= 2:
        out.append({"weight": missed, "text": f"missed {missed} of the last {len(st['last_four'])} assignments"})
    quiet = days_since(st["last_activity"], now)
    if st["last_activity"] is None and st["due_so_far"]:
        out.append({"weight": 4, "text": "has never opened the course"})
    elif quiet is not None and quiet >= cfg["quiet_days"]:
        out.append({"weight": 3, "text": f"hasn't opened the course in {int(quiet)} days"})
    if st["current"] is not None and st["current"] < 60 and st["due_so_far"] >= 3:
        out.append({"weight": 2, "text": f"is failing with {st['current']:g}%"})
    if st["absent"] >= 3:
        out.append({"weight": 2, "text": f"absent {plural(st['absent'], 'time')}"})
    return out


def look(snaps: list[dict], cfg: dict, contacts: list[dict], now: datetime, scale: dict,
         attend=lambda _cid: {}) -> list[dict]:
    """Students worth a word, most worrying first, one row per student per class."""
    from .sweep import by_pair
    latest: dict[tuple[str, str], dict] = {}
    for c in contacts:
        for key in ((c.get("user_id"), c.get("course_id")), (c.get("user_id"), "")):
            if key not in latest or str(c.get("at")) > str(latest[key].get("at")):
                latest[key] = c
    out = []
    for snap in snaps:
        start = parse_iso(snap["start"])
        if start and start > now:
            continue
        pairs, marks, skip = by_pair(snap), attend(snap["id"]) or {}, class_wide(snap)
        trimmed = {**snap, "assignments": [a for a in snap["assignments"] if a["id"] not in skip]}
        for uid, person in snap["students"].items():
            st = standing(trimmed, uid, now, pairs, marks.get(uid))
            why = reasons(st, now, cfg)
            weight = sum(r["weight"] for r in why)
            if weight < 3:
                continue
            last = latest.get((uid, snap["id"]))
            out.append({
                "id": f"{snap['id']}:{uid}", "user_id": uid, "name": person["name"], "course_id": snap["id"],
                "course": snap["title"], "weight": weight, "reasons": [r["text"] for r in why],
                "owed": st["owed"], "still_open": sum(1 for o in st["owed"] if o["open"]),
                "current": st["current"], "letter": letter(st["current"], scale),
                "last_activity": st["last_activity"], "last_work": st["last_work"], "absent": st["absent"],
                "contact": {k: last.get(k) for k in ("id", "at", "how", "about", "follow_up")} if last else None,
            })
    out.sort(key=lambda r: (-r["weight"], r["name"]))
    return out


def draft(row: dict, snap: dict, now: datetime, first_name: str = "", signature: str = "") -> str:
    """A plain message to one student, naming what they can still turn in.

    A starting point to edit, written from the gradebook. It doesn't mention the
    grade, guess at a reason or promise more time."""
    first = first_name or (row["name"].split() or ["there"])[0]
    owed = [o for o in row["owed"]]
    can = [o for o in owed if o["open"]]
    lines = [f"Hi {first},", ""]
    if "has never opened the course" in row["reasons"] or "has never turned anything in" in row["reasons"]:
        lines.append(f"I don't see any work from you yet in {row['course']}. Are you still planning to take the class? "
                     "If you are, write back today and I'll tell you where to start.")
    elif owed:
        lines.append(f"I'm missing {plural(len(owed), 'assignment')} from you in {row['course']}.")
    else:
        lines.append(f"I haven't seen you in {row['course']} lately and wanted to check in.")
    if can and "has never turned anything in" not in row["reasons"]:
        lines += ["", "You can still turn in:"]
        lines += [f"- {o['name']} (was due {nice_day(day_of(o['due'], snap.get('tz') or ''))})" for o in can[:6]]
    if owed and not can and "has never turned anything in" not in row["reasons"]:
        lines += ["", "Those are closed now. Write back and we'll talk about where that leaves you."]
    elif can:
        lines += ["", "Start with the first one. If something is in the way, tell me what it is."]
    if signature:
        lines += ["", signature]
    return "\n".join(lines)


def clean_contact(body: dict, names: dict) -> dict:
    uid = str(body.get("user_id") or "").strip()
    if not uid.isdigit():
        raise ValueError("Pick the student first.")
    how = str(body.get("how") or "message")
    if how not in WAYS:
        raise ValueError("Unknown way of getting in touch.")
    about = str(body.get("about") or "").strip()
    if not about:
        raise ValueError("Write a line about what it was for.")
    when = parse_date(body.get("on"))
    follow = parse_date(body.get("follow_up"))
    if body.get("follow_up") and not follow:
        raise ValueError("The follow-up date isn't a date.")
    return {"user_id": uid, "name": names.get(uid) or str(body.get("name") or "")[:120],
            "course_id": str(body.get("course_id") or ""), "how": how, "about": about[:1000],
            "outcome": str(body.get("outcome") or "").strip()[:1000],
            "at": when.isoformat() if when else datetime.now().astimezone().isoformat(timespec="seconds"),
            "follow_up": follow.isoformat() if follow else "", "sent_here": bool(body.get("sent_here"))}
