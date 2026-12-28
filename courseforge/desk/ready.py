"""Is this course ready for students? What a course copy leaves behind.

Reads course content only, through the content client, so it works on a course
nobody has enrolled in yet and can't touch a grade.
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta

from .. import terms
from ..canvas import CanvasError
from .common import day_of, nice_day, parse_iso, plural

_TERM = re.compile(r"\b(Spring|Summer|Fall|Winter)\s+(20\d{2})\b", re.I)
_MIN = {"bad": 0, "warn": 1, "ok": 2}


def check(app, course: dict, now: datetime, clashes: dict | None = None,
          log=lambda *_a, **_k: None) -> dict:
    cid, client = str(course["id"]), app.content
    base = f"{app.cfg.base_url.rstrip('/')}/courses/{cid}"
    out: list[dict] = []

    def say(key, level, title, detail="", items=(), url="", fix=""):
        out.append({"key": key, "level": level, "title": title, "detail": detail,
                    "items": [str(i) for i in list(items)[:12]], "more": max(0, len(list(items)) - 12),
                    "url": url or base, "fix": fix})
    log("Reading the course", 0, 5)
    detail = client.course_detail(cid, ["syllabus_body", "term"]) or {}
    tz = detail.get("time_zone") or ""
    start = parse_iso(detail.get("start_at") or (detail.get("term") or {}).get("start_at"))
    end = parse_iso(detail.get("end_at") or (detail.get("term") or {}).get("end_at"))
    mine = course.get("term_label") or terms.term_of(detail)["label"]
    log("Reading assignments", 1, 5)
    work = client.assignments_content(cid)
    groups = client.assignment_groups(cid)
    log("Reading quizzes", 2, 5)
    try:
        quizzes = client.quizzes_content(cid)
    except CanvasError:
        quizzes = []
    log("Reading modules and pages", 3, 5)
    modules = client.modules(cid, include_items=True)
    pages = client.pages(cid)
    texts = [("The syllabus", detail.get("syllabus_body") or "")]
    for i, p in enumerate(pages):
        if i % 10 == 0:
            log(f"Reading pages ({i} of {len(pages)})", 3, 5)
        if i < 150:
            try:
                texts.append((p.get("title") or "", (client.page(cid, p.get("url")) or {}).get("body") or ""))
            except CanvasError:
                continue
    texts += [(a.get("name") or "", a.get("description") or "") for a in work]
    log("Checking", 4, 5)

    state = detail.get("workflow_state")
    if state in ("unpublished", "created", "claimed"):
        say("published", "warn", "The course isn't published", "Students can't open it until it is.")
    else:
        say("published", "ok", "The course is published")
    if not start or not end:
        say("dates", "warn", "Canvas has no start and end date for this course",
            "Paperwork dates and week numbers are worked out from them.", url=base + "/settings")
    syllabus = re.sub(r"<[^>]+>|&nbsp;|\s", "", detail.get("syllabus_body") or "")
    if not syllabus:
        say("syllabus", "bad", "The syllabus page is empty", url=base + "/assignments/syllabus")
    else:
        say("syllabus", "ok", "The syllabus has something in it", url=base + "/assignments/syllabus")
    old = []
    for title, body in texts:
        named = {f"{s.title()} {y}" for s, y in _TERM.findall(f"{title} {re.sub(r'<[^>]+>', ' ', body)}")}
        wrong = sorted(named - {mine})
        if wrong:
            old.append(f"{title} says {', '.join(wrong)}")
    if old:
        say("stale", "bad", f"{plural(len(old), 'place')} still {'names' if len(old) == 1 else 'name'} another term",
            f"This course is {mine}.", old)
    else:
        say("stale", "ok", "No page names another term")

    live = [a for a in work if a.get("published")]
    hidden = [a.get("name") for a in work if not a.get("published")]
    if start and end:
        first, last = start - timedelta(days=1), end + timedelta(days=1)
        outside = [(a, parse_iso(a.get("due_at"))) for a in work if a.get("due_at")]
        outside = [f"{a.get('name')}: {nice_day(day_of(d, tz), True)}" for a, d in outside if d < first or d > last]
        if outside:
            say("outside", "bad", f"{plural(len(outside), 'due date')} outside the term",
                f"The course runs {nice_day(day_of(start, tz))} to {nice_day(day_of(end, tz), True)}.", outside,
                base + "/assignments", "dates")
        elif any(a.get("due_at") for a in work):
            say("outside", "ok", "Every due date falls inside the term")
    undated = [a.get("name") for a in live if not a.get("due_at") and (a.get("points_possible") or 0) > 0]
    if undated:
        say("undated", "warn", f"{plural(len(undated), 'graded assignment')} with no due date", "", undated,
            base + "/assignments", "dates")
    if hidden:
        say("hidden", "warn", f"{plural(len(hidden), 'assignment')} not published", "Fine if you mean to open "
            "them later.", hidden, base + "/assignments")
    closes = [a.get("name") for a in work if a.get("due_at") and a.get("lock_at")
              and parse_iso(a["lock_at"]) < parse_iso(a["due_at"])]
    if closes:
        say("lock", "bad", f"{plural(len(closes), 'assignment')} closing before the due date", "", closes, base + "/assignments")
    if detail.get("apply_assignment_group_weights"):
        total = sum(float(g.get("group_weight") or 0) for g in groups)
        if abs(total - 100) > 0.01:
            say("weights", "bad", f"The grade weights add up to {total:g}%", "They should come to 100.",
                [f"{g.get('name')}: {g.get('group_weight') or 0:g}%" for g in groups], base + "/assignments")
        else:
            say("weights", "ok", "The grade weights add up to 100%")
    full = {str(a.get("assignment_group_id")) for a in work}
    empty = [g.get("name") for g in groups if str(g.get("id")) not in full]
    if empty:
        say("groups", "warn", f"{plural(len(empty), 'assignment group')} with nothing inside",
            "A copy often leaves one called Imported Assignments.", empty, base + "/assignments")
    blank = [q.get("title") for q in quizzes if not q.get("question_count")]
    if blank:
        say("quizzes", "bad", f"{plural(len(blank), 'quiz', 'quizzes')} with no questions", "", blank, base + "/quizzes")
    codes = [f"{q.get('title')}: {q.get('access_code')}" for q in quizzes if q.get("access_code")]
    if codes:
        say("codes", "warn", f"{plural(len(codes), 'quiz', 'quizzes')} with an access code",
            "Change any that last term's students know, and give proctors the new ones.", codes, base + "/quizzes")
    if not modules:
        say("modules", "bad", "There are no modules", "Students usually start there.", url=base + "/modules")
    else:
        bare = [m.get("name") for m in modules if not (m.get("items") or m.get("items_count"))]
        shut = [m.get("name") for m in modules if m.get("published") is False]
        if bare:
            say("bare", "warn", f"{plural(len(bare), 'module')} with nothing inside", "", bare, base + "/modules")
        if shut:
            say("shut", "warn", f"{plural(len(shut), 'module')} not published", "", shut, base + "/modules")
        placed = {str(i.get("content_id")) for m in modules for i in m.get("items") or [] if i.get("content_id")}
        loose = [a.get("name") for a in live if str(a.get("id")) not in placed
                 and str(a.get("quiz_id") or "") not in placed
                 and str((a.get("discussion_topic") or {}).get("id") or "") not in placed]
        if loose:
            say("loose", "warn", f"{plural(len(loose), 'assignment')} not in any module",
                "Students who work through Modules won't come across them.", loose, base + "/modules")
    for night, rows in sorted((clashes or {}).items()):
        say(f"clash{night}", "warn", f"{len({r['course'] for r in rows})} of your classes have work due {nice_day(parse_iso(night).date())}",
            "A student in more than one of them has it all on one night.",
            [f"{r['course']}: {r['title']}" for r in rows])
    out.sort(key=lambda r: _MIN[r["level"]])
    count = {k: sum(1 for r in out if r["level"] == k) for k in _MIN}
    return {"course_id": cid, "course": course.get("title") or course.get("name") or cid, "checks": out,
            "count": count, "at": now.isoformat()}


def clashes(snaps: list[dict], cid: str, most: int = 2) -> dict[str, list[dict]]:
    """Nights when more than `most` of the term's classes have something due, this one among them."""
    nights: dict[str, list[dict]] = {}
    for snap in snaps:
        for a in snap["assignments"]:
            day = day_of(a["due"], snap["tz"])
            if day and a["published"]:
                nights.setdefault(day.isoformat(), []).append({"course": snap["title"], "course_id": snap["id"], "title": a["name"]})
    return {d: rows for d, rows in nights.items()
            if len({r["course_id"] for r in rows}) > most and any(r["course_id"] == str(cid) for r in rows)}
