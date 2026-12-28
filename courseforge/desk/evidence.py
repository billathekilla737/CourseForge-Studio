"""Proof of teaching, week by week, for an online course.

34 CFR 600.2 asks an online course for regular and substantive interaction the
instructor starts, of at least two kinds, on a predictable schedule, plus
someone watching how students are doing. This counts what is already in Canvas
and in the contact log, by week, so the answer exists before anyone asks.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta
from statistics import median

from .common import csv_text, day_of, nice_day, parse_iso, week_start
from .sweep import due_for

KINDS = (("news", "Announcements"), ("feedback", "Written feedback"), ("grades", "Work graded by you"),
         ("messages", "Messages to students"), ("contacts", "Calls and talks"))


def weeks(snap: dict, threads: list[dict], contacts: list[dict], now: datetime) -> dict:
    tz, me = snap["tz"], snap["me"]
    start = day_of(snap["start"], tz) or _first(snap, tz)
    end = min(filter(None, [day_of(snap["end"], tz), now.astimezone().date()]))
    if not start or start > end:
        return {"course_id": snap["id"], "course": snap["title"], "weeks": [], "kinds": KINDS, "gaps": 0,
                "turnaround": None, "at": snap["at"]}
    table: dict[date, dict[str, int]] = {}
    here = week_start(start)
    while here <= end:
        table[here] = {k: 0 for k, _ in KINDS}
        here += timedelta(days=7)

    def add(kind, value, n=1):
        day = value if isinstance(value, date) else day_of(value, tz)
        if day and week_start(day) in table:
            table[week_start(day)][kind] += n
    for t in snap["news"]:
        add("news", t["at"])
    took = []
    pieces = {a["id"]: a for a in snap["assignments"]}
    for s in snap["subs"]:
        for c in s.get("said") or []:
            if c["by"] == me:
                add("feedback", c["at"])
        # Canvas's own marks (an automatic quiz score, a filled-in zero) are not the instructor's.
        if s["graded"] and s["score"] is not None and s["sent"] and s["grader"] == me:
            add("grades", s["graded"])
            a = pieces.get(s["a"])
            due = parse_iso(due_for(a, s["u"])) if a else None
            begun = max(filter(None, [parse_iso(s["sent"]), due]))
            took.append(max(0.0, (parse_iso(s["graded"]) - begun).total_seconds() / 86400))
    for t in threads:
        if t["course"] == snap["id"] and t.get("mine_at"):
            add("messages", t["mine_at"])
    for c in contacts:
        if c.get("course_id") == snap["id"] and not c.get("sent_here"):
            day = day_of(c.get("at"), "") if "T" in str(c.get("at") or "") else date.fromisoformat(str(c.get("at"))[:10]) \
                if c.get("at") else None
            if day:
                add("contacts", day)
    out = []
    this = week_start(now.astimezone().date())
    for i, (monday, cells) in enumerate(sorted(table.items())):
        kinds = sum(1 for v in cells.values() if v)
        out.append({"n": i + 1, "start": monday.isoformat(), "label": nice_day(monday), "cells": cells,
                    "kinds": kinds, "now": monday == this, "gap": kinds < 2 and monday != this})
    return {"course_id": snap["id"], "course": snap["title"], "weeks": out, "kinds": KINDS,
            "gaps": sum(1 for w in out if w["gap"]), "turnaround": round(median(took), 1) if took else None,
            "graded": len(took), "at": snap["at"]}


def _first(snap, tz):
    days = [d for d in (day_of(a["due"], tz) for a in snap["assignments"]) if d]
    return min(days) if days else None


def to_csv(data: dict) -> str:
    rows = [["Course", data["course"]], ["Read from Canvas", str(data["at"])[:10]],
            ["Middle turnaround on graded work, days", data["turnaround"] if data["turnaround"] is not None else ""], [],
            ["Week", "Week of"] + [label for _k, label in data["kinds"]] + ["Kinds of contact"]]
    for w in data["weeks"]:
        rows.append([w["n"], w["start"]] + [w["cells"][k] for k, _ in data["kinds"]] + [w["kinds"]])
    return csv_text(rows)
