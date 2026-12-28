"""The paperwork: what the college asks of an instructor besides teaching.

Dates in the starter list are worked out from the term and are only a guess at
a campus's own calendar, so each one is shown and edited before it is kept.
"""
from __future__ import annotations

import re
from datetime import date, datetime, timedelta

from .common import nice_day, parse_date, parse_iso

REPEATS = ("", "weekly", "monthly")

# key, title, measured from, days, per course, note
STARTERS = (
    ("check_links", "Open the course as a student and click every day-one link", "start", -5, True,
     "The readiness check finds most of what a course copy leaves behind."),
    ("syllabus", "Post the syllabus and send a copy to the division office", "start", -1, True, ""),
    ("welcome", "Send the welcome announcement", "start", 0, True, ""),
    ("prereq", "Check the roster for missing prerequisites", "start", 3, True, ""),
    ("accommodation", "Read the accommodation letters and set the extra time", "start", 7, False,
     "Extra time goes on each student's quizzes under Accommodations."),
    ("no_show", "Report no-shows", "start", 14, True,
     "The roster check lists who has never turned anything in or opened the course."),
    ("audit", "Sign the attendance roster", "start", 28, True, ""),
    ("access", "Bring every course to the college's accessibility score", "start", 45, False, ""),
    ("midterm", "Post midterm grades", "middle", 0, True, ""),
    ("publisher", "Match the publisher's grades to Canvas", "end", -7, True, ""),
    ("evals", "Remind students about course evaluations", "end", -14, True, ""),
    ("grades", "File final grades", "end", 3, True, "Usually due at noon. Compare the letters with Canvas first."),
    ("backup", "Save every gradebook and turn the copies in", "end", 4, False, ""),
    ("outcomes", "Send in the outcome results", "end", 7, True, ""),
    ("verify", "Check the filed grades against Canvas once more", "end", 10, False, ""),
)

_MONTHS = {m: i for i, m in enumerate(
    "january february march april may june july august september october november december".split(), 1)}
_MONTHS |= {k[:3]: v for k, v in _MONTHS.items()} | {"sept": 9}
_WEEK = {d: i for i, d in enumerate("monday tuesday wednesday thursday friday saturday sunday".split())}
_DAY = re.compile(
    r"\b(?P<m>" + "|".join(sorted(_MONTHS, key=len, reverse=True)) + r")\.?\s+(?P<d>\d{1,2})(?:st|nd|rd|th)?\b"
    r"(?:,?\s*(?P<y>20\d{2}))?"
    r"|(?<![\d/.-])(?P<m2>\d{1,2})/(?P<d2>\d{1,2})(?:/(?P<y2>\d{4}|\d{2}))?(?![\d/])"
    r"|\b(?:by|due|on|before|this|next)\s+(?P<w>" + "|".join(_WEEK) + r")\b", re.I)
_ASK = re.compile(r"\b(due|deadline|submit|turn in|complete|sign|report|send|return|respond|reply|reminder|"
                  r"must|need|please|by|no later|required|register|rsvp)\b", re.I)


def clean(body: dict, old: dict | None = None) -> dict:
    """One row as it may be saved. Raises ValueError with a sentence."""
    row = {**(old or {}), **{k: v for k, v in (body or {}).items() if v is not None}}
    title = re.sub(r"\s+", " ", str(row.get("title") or "")).strip()
    if not title:
        raise ValueError("Say what has to be done.")
    due = parse_date(row.get("due"))
    if row.get("due") and not due:
        raise ValueError(f"{row.get('due')} isn't a date.")
    repeat = str(row.get("repeat") or "")
    if repeat not in REPEATS:
        raise ValueError("It can repeat weekly, monthly or not at all.")
    if repeat and not due:
        raise ValueError("Something that repeats needs a first date.")
    link = str(row.get("link") or "").strip()
    if link and not re.match(r"^https?://", link, re.I):
        raise ValueError("The link needs to start with https://")
    steps = [{"text": str(s.get("text") or "").strip()[:300], "done": bool(s.get("done"))}
             for s in row.get("steps") or [] if isinstance(s, dict) and str(s.get("text") or "").strip()][:40]
    return {"title": title[:200], "due": due.isoformat() if due else "", "time": str(row.get("time") or "")[:20],
            "repeat": repeat, "course_id": str(row.get("course_id") or ""), "note": str(row.get("note") or "")[:4000],
            "link": link[:500], "steps": steps, "done": str(row.get("done") or ""),
            "source": str(row.get("source") or "")[:80], "lead": min(60, max(0, int(row.get("lead") or 0)))}


def after(due: date, repeat: str) -> date:
    if repeat == "weekly":
        return due + timedelta(days=7)
    year, month = (due.year + 1, 1) if due.month == 12 else (due.year, due.month + 1)
    day = due.day
    while True:
        try:
            return date(year, month, day)
        except ValueError:
            day -= 1


def finish(row: dict, today: date) -> tuple[dict, dict | None]:
    """(this one marked done, the next one if it repeats)."""
    done = {**row, "done": today.isoformat()}
    due = parse_date(row.get("due"))
    if not row.get("repeat") or not due:
        return done, None
    nxt = after(due, row["repeat"])
    while nxt < today:                      # caught up after a break: don't pile up the ones missed
        nxt = after(nxt, row["repeat"])
    fresh = {k: v for k, v in row.items() if k not in ("id", "created", "updated", "done")}
    fresh.update(due=nxt.isoformat(), done="", steps=[{**s, "done": False} for s in row.get("steps") or []])
    return done, fresh


def starters(courses: list[dict], have: set[str]) -> list[dict]:
    """The starter list with dates for these courses, minus what is already kept.

    Courses that share the same dates share one line for anything that isn't
    done course by course in practice; the page lets each be unticked."""
    out = []
    spans: dict[tuple, list[dict]] = {}
    for c in courses:
        start, end = parse_iso(c.get("start")), parse_iso(c.get("end"))
        if not start or not end:
            continue
        spans.setdefault((start.date(), end.date()), []).append(c)
    for (start, end), group in sorted(spans.items()):
        for key, title, base, days, each, note in STARTERS:
            day = {"start": start, "end": end, "middle": start + (end - start) / 2}[base] + timedelta(days=days)
            while day.weekday() > 4:
                day += timedelta(days=1 if days >= 0 else -1)
            for c in (group if each else [None]):
                source = f"{key}:{c['id'] if c else start.isoformat()}"
                if source in have:
                    continue
                out.append({"title": title + (f": {c['title']}" if c else ""), "due": day.isoformat(),
                            "course_id": c["id"] if c else "", "note": note, "source": source, "lead": 0})
    return sorted(out, key=lambda r: (r["due"], r["title"]))


def find_dates(text: str, today: date) -> list[dict]:
    """Lines of a pasted email that name a date and ask for something.

    Plain matching, so it works with no Claude signed in. The person ticks which
    ones are real."""
    out, seen = [], set()
    parts = re.split(r"(?<=[.!?])\s+(?=[A-Z])|\n+|[\u2022\u25cf]", str(text or "")[:20000])
    for part in parts:
        line = re.sub(r"\s+", " ", part).strip(" -*\t>")
        if len(line) < 6:
            continue
        # "Friday, January 15" is the fifteenth. The weekday alone only counts without one.
        for hit in sorted(_DAY.finditer(line), key=lambda h: bool(h.group("w"))):
            day = _as_date(hit, today)
            if not day or not (_ASK.search(line) or len(parts) == 1):
                continue
            key = (day, line)
            if key in seen:
                continue
            seen.add(key)
            clock = re.search(r"\b(noon|midnight|\d{1,2}(?::\d{2})?\s*[ap]\.?m\.?)", line, re.I)
            out.append({"title": line[:160], "due": day.isoformat(), "time": clock.group(1) if clock else "",
                        "note": ""})
            break
    return out[:30]


def _as_date(hit, today: date) -> date | None:
    g = hit.groupdict()
    if g["w"]:
        return today + timedelta(days=((_WEEK[g["w"].lower()] - today.weekday()) % 7) or 7)
    try:
        month = _MONTHS[g["m"].lower()] if g["m"] else int(g["m2"])
        day = int(g["d"] or g["d2"])
        year = int(g["y"] or g["y2"] or 0)
        if year and year < 100:
            year += 2000
        if year:
            return date(year, month, day)
        got = date(today.year, month, day)
        # "January 8", read in December, is next month. Something a week ago is last week.
        return got if (today - got).days < 120 else date(today.year + 1, month, day)
    except ValueError:
        return None


def ics(rows: list[dict], now: datetime) -> str:
    """The open items as a calendar file that Outlook and Google both read."""
    def text(value):
        return (str(value or "").replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,")
                .replace("\r", "").replace("\n", "\\n"))

    def fold(line):
        raw, out = line.encode("utf-8"), []
        while len(raw) > 73:
            cut = 73
            while cut and (raw[cut] & 0xC0) == 0x80:
                cut -= 1
            out.append(raw[:cut].decode("utf-8"))
            raw = b" " + raw[cut:]
        out.append(raw.decode("utf-8"))
        return "\r\n".join(out)
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//CourseForge Studio//Desk//EN", "CALSCALE:GREGORIAN"]
    for r in rows:
        due = parse_date(r.get("due"))
        if not due or r.get("done"):
            continue
        lines += ["BEGIN:VEVENT", f"UID:{r['id']}@courseforge-studio", f"DTSTAMP:{now:%Y%m%dT%H%M%SZ}",
                  f"DTSTART;VALUE=DATE:{due:%Y%m%d}", f"DTEND;VALUE=DATE:{due + timedelta(days=1):%Y%m%d}",
                  f"SUMMARY:{text(r['title'])}" + (f" ({text(r['time'])})" if r.get("time") else "")]
        if r.get("note") or r.get("link"):
            lines.append("DESCRIPTION:" + text("\n".join(filter(None, [r.get("note"), r.get("link")]))))
        if r.get("repeat"):
            lines.append(f"RRULE:FREQ={r['repeat'].upper()}")
        lines += ["TRANSP:TRANSPARENT", "BEGIN:VALARM", "ACTION:DISPLAY", f"DESCRIPTION:{text(r['title'])}",
                  "TRIGGER:-PT15H", "END:VALARM", "END:VEVENT"]
    lines.append("END:VCALENDAR")
    return "\r\n".join(fold(x) for x in lines) + "\r\n"


def say(row: dict, today: date) -> str:
    due = parse_date(row.get("due"))
    if not due:
        return "no date"
    left = (due - today).days
    return ("today" if left == 0 else "tomorrow" if left == 1 else f"{-left} days overdue" if left < -1
            else "1 day overdue" if left == -1 else nice_day(due, year=due.year != today.year))
