"""Due-date rollover: lay the Week N modules onto the term calendar and write
one due date per week onto the assignments and quizzes in each module.

Ported from Compute-DueDates.ps1 and Set-DueDates.ps1. The rule (see
knowledge/academic-calendar.md, "DEFAULT due rule"):

- each instructional week's items are due the chosen weekday of the NEXT
  calendar week at the chosen time (Monday 23:59 by default);
- Week 1's due day is the first such weekday more than six days after the
  start, so a Thursday start and the following Monday start give one table;
- a calendar week that is entirely a break (Thanksgiving) is stepped over;
- a due day that is itself a holiday moves forward to the next class day;
- the last week (the final) is due on the final's own date, a week before grades
  are due. A course with a separate "Final Exam" module gets that date there;
- a week that lands on or after the final is flagged, never quietly placed.

An item's opening and closing dates move with its due date, so work that closed
two days after it was due still does. Dates set for one student or section are
not moved; the items that have them are named.

Facts come from Canvas where they can: the start from the course (then the
term), the length from the highest "Week N" module, the final's date and breaks
from the calendar file for that start AND length. Anything missing is reported
so the page can ask for it.

Dates are written as UTC instants. The page sends the instructor's timezone
(an IANA name and the JavaScript offset); the machine's own clock is the
fallback, so a local wall-clock 23:59 becomes the right UTC moment.
"""
from __future__ import annotations

import re
from datetime import date, datetime, timedelta, timezone

from .. import ledger
from . import calendar as cal
from .common import (AREA, Gate, Log, area_dir, as_int, course_label, date_part,
                     load_json, now_iso, plural, quiet_log, save_json)

WEEKDAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
# "Week 3", "WEEK12", and "Weeks 2-3" (work that spans weeks is due after the last).
WEEK_RE = re.compile(r"(?i)\bweeks?\s*(\d{1,2})(?:\s*(?:-|\u2013|\u2014|&|to|and|through)\s*(\d{1,2}))?\b")
FINAL_RE = re.compile(r"(?i)\bfinals?\b(?!\s+project)")
SYLLABUS_QUIZ_RE = re.compile(r"(?i)\bsyllabus\b.*\bquiz\b")
# Every date on an item that has to keep its distance from the due date.
SHIFTED = ("unlock_at", "lock_at", "show_correct_answers_at", "hide_correct_answers_at")
DATE_NAMES = {"unlock_at": "opens", "lock_at": "closes",
              "show_correct_answers_at": "answers show", "hide_correct_answers_at": "answers hide"}
START_HERE_RE = re.compile(r"(?i)^\s*start\s*here")
PLAN_FILE = "dates/plan.json"
APPLY_FILE = "dates/last-apply.json"


# ------------------------------------------------------------- the table
def compute(start, weeks: int, finals_end, breaks=None, weekday: str = "Monday",
            time: str = "23:59") -> list[dict]:
    """[{week, due_date, due_at, moved}] with due_at as a naive local
    'yyyy-mm-ddThh:mm:00'. `moved` says why a row is not on the plain weekday."""
    start_d = cal.parse_day(start)
    finals_d = cal.parse_day(finals_end)
    weeks = int(weeks)
    if weeks < 1:
        raise ValueError("weeks must be at least 1")
    if weekday not in WEEKDAYS:
        raise ValueError(f"weekday must be one of {', '.join(WEEKDAYS)}")
    m = re.match(r"^(\d{1,2}):(\d{2})$", str(time).strip())
    if not m or int(m.group(1)) > 23 or int(m.group(2)) > 59:
        raise ValueError(f"time must be hh:mm (got {time!r})")
    hour, minute = int(m.group(1)), int(m.group(2))

    holidays = cal.expand_breaks(breaks or [])
    target = WEEKDAYS.index(weekday)

    def is_holiday(d: date) -> bool:
        return d in holidays

    def full_break_week(monday: date) -> bool:
        return all(is_holiday(monday + timedelta(days=i)) for i in range(5))

    def week_start(d: date) -> date:
        return d - timedelta(days=d.weekday())

    def shift_past_holidays(d: date) -> date:
        # A due day that lands on a holiday moves to the next class day, and a
        # class day is Monday to Friday. When the chosen weekday is itself a
        # Saturday or Sunday the weekend is not a reason to move: otherwise
        # every "due Sunday" table quietly became "due Monday".
        weekend_is_off = target < 5
        while is_holiday(d) or (weekend_is_off and d.weekday() >= 5):
            d += timedelta(days=1)
        return d

    anchor = start_d + timedelta(days=7)
    while anchor.weekday() != target:
        anchor += timedelta(days=1)
    while (anchor - start_d).days <= 6:
        anchor += timedelta(days=7)

    rows = []
    ws = week_start(anchor) - timedelta(days=7)
    for n in range(1, weeks + 1):
        while full_break_week(ws):
            ws += timedelta(days=7)
        moved = ""
        if n == weeks:
            due_day = finals_d
            moved = "final"
        else:
            nxt = ws + timedelta(days=7)
            skipped = False
            while full_break_week(nxt):
                nxt += timedelta(days=7)
                skipped = True
            plain = nxt + timedelta(days=target)
            due_day = shift_past_holidays(plain)
            if skipped:
                moved = "steps over a full break week"
            if due_day != plain:
                moved = (moved + "; " if moved else "") + \
                    f"moved off a holiday ({plain.isoformat()})"
        problem = ""
        if n != weeks and due_day >= finals_d:
            problem = (f"lands on the day of the final ({finals_d.isoformat()})" if due_day == finals_d
                       else f"lands after the final ({finals_d.isoformat()})")
        rows.append({
            "week": n,
            "due_date": due_day.isoformat(),
            "due_at": f"{due_day.isoformat()}T{hour:02d}:{minute:02d}:00",
            "moved": moved,
            "problem": problem,
        })
        ws += timedelta(days=7)
    return rows


# --------------------------------------------------------------- timezones
def _machine_offset_min() -> int:
    """JavaScript-style offset for right now: minutes to add to local to get UTC."""
    off = datetime.now().astimezone().utcoffset() or timedelta(0)
    return -int(off.total_seconds() // 60)


def to_utc_iso(local_iso: str, tz_name: str | None = None, tz_offset_min=None) -> str:
    """A wall-clock time in the instructor's zone -> 'yyyy-mm-ddThh:mm:ssZ'.

    Prefers the IANA name (correct across the DST change in November). Without
    tz data, the machine's own clock is used when its offset matches the
    browser's; only then does a fixed offset stand in.
    """
    text = str(local_iso).strip()
    if text.endswith("Z") or re.search(r"[+-]\d{2}:\d{2}$", text):
        aware = datetime.fromisoformat(text.replace("Z", "+00:00"))
        return aware.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    naive = datetime.fromisoformat(text)
    aware = None
    zone = _zone(tz_name)
    if zone is not None:
        aware = naive.replace(tzinfo=zone)
    if aware is None and tz_offset_min not in (None, ""):
        offset = int(tz_offset_min)
        if offset == _machine_offset_min():
            aware = naive.astimezone()
        else:
            aware = naive.replace(tzinfo=timezone(timedelta(minutes=-offset)))
    if aware is None:
        aware = naive.astimezone()
    return aware.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _zone(tz_name):
    if not tz_name:
        return None
    try:
        from zoneinfo import ZoneInfo
        return ZoneInfo(str(tz_name))
    except Exception:  # noqa: BLE001  (no tzdata on this machine, or a bad name)
        return None


def to_local(utc_iso: str, tz_name: str | None = None, tz_offset_min=None) -> datetime:
    """The instructor's wall clock at a Canvas instant, without a zone. The
    reverse of to_utc_iso, with the same fallbacks."""
    aware = datetime.fromisoformat(str(utc_iso).replace("Z", "+00:00"))
    if aware.tzinfo is None:
        aware = aware.replace(tzinfo=timezone.utc)
    zone = _zone(tz_name)
    if zone is not None:
        return aware.astimezone(zone).replace(tzinfo=None)
    if tz_offset_min not in (None, "") and int(tz_offset_min) != _machine_offset_min():
        return aware.astimezone(timezone(timedelta(minutes=-int(tz_offset_min)))).replace(tzinfo=None)
    return aware.astimezone().replace(tzinfo=None)


def shifted_dates(item: dict, to: str, tz_name: str | None = None, tz_offset_min=None) -> dict:
    """The item's other dates once it is due at `to`: {field: iso}, only the
    ones that change. Distances are kept on the wall clock, so "closes at 11:59
    PM two days later" stays that across the clock change."""
    old_due = item.get("current")
    out: dict[str, str] = {}
    new_due = to_local(to, tz_name, tz_offset_min)
    for field in SHIFTED:
        value = item.get(field)
        if not value:
            continue
        if old_due:
            moved = to_local(value, tz_name, tz_offset_min) \
                + (new_due - to_local(old_due, tz_name, tz_offset_min))
        else:
            # There was no due date to measure from. Only a closing date that
            # would shut the item before it is due has to move.
            was = to_local(value, tz_name, tz_offset_min)
            if field != "lock_at" or was >= new_due:
                continue
            moved = new_due
        iso = to_utc_iso(moved.isoformat(), tz_name, tz_offset_min)
        if not same_instant(iso, value):
            out[field] = iso
    return out


def same_instant(a: str | None, b: str | None) -> bool:
    if not a and not b:
        return True
    if not a or not b:
        return False
    try:
        da = datetime.fromisoformat(str(a).replace("Z", "+00:00"))
        db = datetime.fromisoformat(str(b).replace("Z", "+00:00"))
    except ValueError:
        return str(a) == str(b)
    if da.tzinfo is None:
        da = da.replace(tzinfo=timezone.utc)
    if db.tzinfo is None:
        db = db.replace(tzinfo=timezone.utc)
    return da == db


# ------------------------------------------------------------------ facts
def week_number(module_name: str) -> int | None:
    m = WEEK_RE.search(module_name or "")
    if not m:
        return None
    first, last = int(m.group(1)), int(m.group(2) or 0)
    return last if last > first else first


def is_final_module(module_name: str) -> bool:
    """"Final Exam", with no week number of its own."""
    return week_number(module_name) is None and not START_HERE_RE.match(module_name or "") \
        and bool(FINAL_RE.search(module_name or ""))


def _from_calendar(f: dict) -> dict:
    """Fill term, breaks, the final's date and the grades deadline from the
    calendar, for this start and this length."""
    out = {**f, "sources": dict(f.get("sources") or {})}
    start, weeks = out.get("start"), out.get("weeks")
    out.update(term=None, finals_end=None, grades_due="", breaks=[], format="")
    if not start:
        return out
    out["term"] = term = cal.term_name(start)
    try:
        found = cal.lookup(start, weeks=weeks)
    except (OSError, ValueError, KeyError):
        found = None
    src = out["sources"]
    if not found:
        src["finals_end"] = src["breaks"] = f"{term} is not in the academic calendar"
        return out
    out["breaks"] = found["breaks"]
    src["breaks"] = f"{term} in the academic calendar"
    out["format"] = found["format"]
    out["finals_end"] = found["final_due"] or None
    if found["grades_due"]:
        out["grades_due"] = found["grades_due"]
        due = found["grades_due"].replace("T12:00", " at noon")
        src["finals_end"] = f"a week before grades are due, {due} ({term}, {found['format']})"
    elif found["final_due"]:
        src["finals_end"] = f"the last day of finals, {term}" + \
            (f", {found['format']}" if found["format"] else "")
    elif weeks:
        src["finals_end"] = (f"the calendar has no {weeks}-week term starting {start}, "
                             "so the final's date has to come from you")
    return out


def facts(app, course_id, modules: list[dict] | None = None) -> dict:
    """What can be derived without asking: start, weeks, term, the final's date,
    the grades deadline and breaks."""
    c = app.content
    course = c.course_detail(course_id) or {}
    sources: dict[str, str] = {}

    start = date_part(course.get("start_at"))
    if start:
        sources["start"] = "course start date in Canvas"
    else:
        try:
            with_term = c.course_detail(course_id, include=["term"]) or {}
            start = date_part((with_term.get("term") or {}).get("start_at"))
        except Exception:  # noqa: BLE001
            start = None
        if start:
            sources["start"] = "term start date in Canvas (the course has none)"
    if modules is None:
        modules = c.modules(course_id, include_items=True)
    weeks = max([week_number(m.get("name") or "") or 0 for m in modules], default=0)
    final_module = next((m.get("name") for m in modules if is_final_module(m.get("name") or "")), None)
    if weeks:
        sources["weeks"] = f"highest Week N module ({weeks})"
        if final_module:
            weeks += 1
            sources["weeks"] += f", plus \"{final_module}\""

    f = _from_calendar({
        "course": {"id": course.get("id", course_id), "name": course.get("name"),
                   "code": course.get("course_code"),
                   "end_at": course.get("end_at")},
        "start": start, "weeks": weeks or None,
        "weekday": "Monday", "time": "23:59", "final_module": final_module or "",
        "sources": sources, "known_terms": cal.known_terms(),
    })
    f["missing"] = [k for k in ("start", "weeks", "finals_end") if not f.get(k)]
    return f


def _apply_overrides(f: dict, overrides: dict | None) -> dict:
    o = overrides or {}
    out = dict(f)
    if o.get("start"):
        out["start"] = cal.parse_day(o["start"]).isoformat()
        out["sources"] = {**out["sources"], "start": "typed in"}
    if o.get("weeks"):
        out["weeks"] = int(o["weeks"])
        out["sources"] = {**out["sources"], "weeks": "typed in"}
    if o.get("start") or o.get("weeks"):
        # A different start or length is a different term format, with its own
        # breaks and its own deadline.
        out = _from_calendar(out)
    if o.get("finals_end"):
        out["finals_end"] = cal.parse_day(o["finals_end"]).isoformat()
        out["sources"] = {**out["sources"], "finals_end": "typed in"}
    if "breaks" in o and o["breaks"] is not None:
        b = o["breaks"]
        out["breaks"] = cal.parse_breaks_text(b) if isinstance(b, str) else [str(x) for x in b]
        out["sources"] = {**out["sources"], "breaks": "typed in"}
    if o.get("term"):
        out["term"] = str(o["term"])
    if o.get("weekday"):
        out["weekday"] = str(o["weekday"]).capitalize()
    if o.get("time"):
        out["time"] = str(o["time"])
    if out.get("start") and out.get("term") in (None, "") :
        out["term"] = cal.term_name(out["start"])
    out["missing"] = [k for k in ("start", "weeks", "finals_end") if not out.get(k)]
    return out


# ------------------------------------------------------------------- plan
def plan(app, course_id, overrides: dict | None = None, tz_name: str | None = None,
         tz_offset_min=None) -> dict:
    """The week table: per Week N module, its dated items, current and proposed
    due dates, and a note. Nothing is written."""
    c = app.content
    modules = c.modules(course_id, include_items=True)
    f = _apply_overrides(facts(app, course_id, modules), overrides)
    out = {"facts": f, "rows": [], "table": [], "writes": 0, "tz_name": tz_name,
           "tz_offset_min": tz_offset_min, "computed_at": now_iso(),
           "overrides": {k: v for k, v in (overrides or {}).items() if v not in (None, "")},
           "overridden": [], "warnings": []}
    if f["missing"]:
        out["note"] = "Tell me the missing facts above and the table is computed from them."
        save_json(area_dir(app, course_id) / PLAN_FILE, out)
        return out

    table = compute(f["start"], f["weeks"], f["finals_end"], f["breaks"], f["weekday"], f["time"])
    by_week = {r["week"]: r for r in table}
    out["table"] = table

    live = live_items(app, course_id)
    seen: set[tuple[str, str]] = set()
    rows = []
    for m in sorted(modules, key=lambda x: (x.get("position") or 0, x.get("id") or 0)):
        name = m.get("name") or ""
        base = {"module_id": m.get("id"), "module": name, "items": []}
        if START_HERE_RE.match(name):
            rows.append({**base, "week": None, "note": "Start Here is skipped", "due_local": None,
                         "due_utc": None})
            continue
        wk = week_number(name)
        final_here = is_final_module(name)
        items = m.get("items")
        if items is None:
            items = c.module_items(course_id, m["id"])
        found = []
        for it in items or []:
            row = live.get(it.get("type"), {}).get(str(it.get("content_id") or ""))
            if not row:
                continue
            row = dict(row)
            key = (row["kind"], row["id"])
            if key in seen:
                row["skip"] = "also in an earlier module; dated there"
            elif SYLLABUS_QUIZ_RE.search(row["name"]):
                # Students need 100% on it to open the course, and a late
                # penalty would put that out of reach.
                row["skip"] = "not dated"
            elif wk or final_here:
                seen.add(key)
            found.append(row)
        if not wk and not final_here:
            # Say what was left out, so the table never looks complete when it
            # is not.
            left = [x for x in found if not x.get("skip")]
            if left:
                rows.append({**base, "week": None, "items": [{**x, "skip": "not dated"} for x in left],
                             "note": f"not dated: the module name has no week number "
                                     f"({plural(len(left), 'graded item')})",
                             "due_local": None, "due_utc": None})
            continue
        due = by_week.get(f["weeks"] if final_here else wk)
        due_utc = to_utc_iso(due["due_at"], tz_name, tz_offset_min) if due else None
        notes = []
        if not due:
            notes.append(f"no computed date for week {wk}")
        else:
            notes.extend(x for x in (due.get("problem"), due.get("moved")) if x)
            if due.get("problem"):
                out["warnings"].append(f"{name} {due['problem']}")
        dated = [x for x in found if not x.get("skip")]
        if not dated:
            notes.append("nothing graded in this module")
        elif due and all(same_instant(x.get("current"), due_utc) for x in dated):
            notes.append("already on this date")
        rows.append({**base, "week": wk, "final": final_here, "items": found,
                     "due_local": due["due_at"] if due else None, "due_utc": due_utc,
                     "note": "; ".join(notes)})
    out["rows"] = rows
    if not f.get("grades_due") and f["sources"].get("finals_end") != "typed in":
        out["warnings"].append("the calendar has no grades deadline for this term, so check the final's date")
    if f.get("grades_due") and f["finals_end"] > f["grades_due"][:10]:
        out["warnings"].append(f"the final is due after grades are due ({f['grades_due'].replace('T', ' ')})")
    out["overridden"] = [x["name"] for r in rows for x in r["items"]
                         if x.get("has_overrides") and not x.get("skip")]
    out["writes"] = len(build_writes(rows, tz_name, tz_offset_min))
    save_json(area_dir(app, course_id) / PLAN_FILE, out)
    return out


def live_items(app, course_id) -> dict:
    """Everything with a due date, as Canvas has it now, by module item type and
    content id: {'Assignment': {id: row}, 'Quiz': {...}, 'Discussion': {...}}.
    A graded discussion is dated through the assignment behind it."""
    c = app.content
    out: dict[str, dict[str, dict]] = {"Assignment": {}, "Quiz": {}, "Discussion": {}}

    def row(kind, ident, name, raw, **more):
        got = {"kind": kind, "id": str(ident), "name": name or "", "current": raw.get("due_at"),
               "published": raw.get("published"), "has_overrides": bool(raw.get("has_overrides"))}
        got.update({k: raw.get(k) for k in SHIFTED if raw.get(k)})
        got.update(more)
        return got

    for q in c.quizzes_content(course_id):
        out["Quiz"][str(q["id"])] = row("quiz", q["id"], q.get("title"), q)
    for a in c.assignments_content(course_id):
        ident = str(a["id"])
        if a.get("quiz_id"):
            got = out["Quiz"].get(str(a["quiz_id"])) or row("quiz", a["quiz_id"], a.get("name"), a)
            got["current"] = got.get("current") or a.get("due_at")
            got["has_overrides"] = got["has_overrides"] or bool(a.get("has_overrides"))
            out["Quiz"][str(a["quiz_id"])] = got
        else:
            got = row("assignment", ident, a.get("name"), a)
            topic = a.get("discussion_topic") or {}
            if topic.get("id"):
                got["discussion"] = True
                out["Discussion"][str(topic["id"])] = got
        out["Assignment"][ident] = got
    return out


# ------------------------------------------------------------------ apply
def build_writes(rows: list[dict], tz_name: str | None = None, tz_offset_min=None) -> list[dict]:
    """Rows from the page (edited proposed dates) ->
    [{kind, id, name, week, from, to, dates, was}].

    `dates` is every field to send, `was` the same fields as they are now. An
    item with `restore` (the ledger's roll back) carries its own exact dates,
    and None there means clear the date. Otherwise the row's `due_local` is
    converted and the item's other dates move with it."""
    writes = []
    for row in rows or []:
        row_to = None
        if row.get("due_local"):
            row_to = to_utc_iso(row["due_local"], tz_name, tz_offset_min)
        elif row.get("due_utc"):
            row_to = to_utc_iso(row["due_utc"])
        for it in row.get("items") or []:
            if it.get("skip") or it.get("kind") not in ("assignment", "quiz") or not it.get("id"):
                continue
            base = {"kind": it["kind"], "id": str(it["id"]), "name": it.get("name") or "",
                    "week": row.get("week"), "from": it.get("current"),
                    "has_overrides": bool(it.get("has_overrides"))}
            if isinstance(it.get("restore"), dict):
                dates = {k: v for k, v in it["restore"].items() if k == "due_at" or k in SHIFTED}
                if dates:
                    writes.append({**base, "to": dates.get("due_at"), "dates": dates,
                                   "was": {k: it.get("current") if k == "due_at" else it.get(k)
                                           for k in dates}, "restore": True})
                continue
            to = to_utc_iso(it["to"]) if it.get("to") else row_to
            if not to or same_instant(it.get("current"), to):
                continue
            dates = {"due_at": to, **shifted_dates(it, to, tz_name, tz_offset_min)}
            writes.append({**base, "to": to, "dates": dates,
                           "was": {k: it.get("current") if k == "due_at" else it.get(k) for k in dates},
                           "unlock_at": dates.get("unlock_at") or it.get("unlock_at")})
    return writes


def _with_live_dates(app, course_id, rows: list[dict]) -> tuple[list[dict], list[str]]:
    """The rows with each item's dates read from Canvas now, and the names of
    the items that changed since the table was made. The page can be hours old,
    and its "from" is what a roll back returns to."""
    live = live_items(app, course_id)
    now = {(x["kind"], x["id"]): x for group in live.values() for x in group.values()}
    out, changed = [], []
    for row in rows or []:
        items = []
        for it in row.get("items") or []:
            cur = now.get((it.get("kind"), str(it.get("id"))))
            if it.get("skip"):
                items.append(it)
                continue
            if cur is None:
                changed.append(f"{it.get('name') or it.get('id')} (no longer in the course)")
                continue
            keep = {k: it[k] for k in ("to", "restore") if k in it}
            # Canvas serves an older copy of an unpublished quiz, so its dates
            # cannot be compared with what was just written there.
            stale = cur["kind"] == "quiz" and not cur.get("published")
            if stale and "restore" in it:
                items.append({**cur, "current": it.get("current"), **keep,
                              **{k: it.get(k) for k in SHIFTED if it.get(k)}})
                continue
            if not same_instant(it.get("current"), cur.get("current")) or any(
                    k in it and not same_instant(it.get(k), cur.get(k)) for k in SHIFTED):
                changed.append(cur["name"] or cur["id"])
                if "restore" in it:
                    continue
            items.append({**cur, **keep})
        out.append({**row, "items": items})
    return out, changed


def row_warnings(rows: list[dict], grades_due: str = "") -> list[str]:
    """What is wrong with the dates as they stand, edits included."""
    out, last = [], None
    for row in rows or []:
        due = str(row.get("due_local") or "")
        if not due or not any(not x.get("skip") for x in row.get("items") or []):
            continue
        name = row.get("module") or (f"Week {row['week']}" if row.get("week") else "a row")
        if grades_due and due[:16] > grades_due[:16]:
            out.append(f"{name} is due after grades are due")
        if last and due < last[0]:
            out.append(f"{name} is due before {last[1]}")
        if last is None or due > last[0]:
            last = (due, name)
    return out


def _put_dates(c, course_id, w: dict) -> dict:
    """Send an item's dates in one call, so Canvas never sees it due outside
    the days it is open, and return the dates read back."""
    if w["kind"] == "assignment":
        c.update_assignment_content(course_id, w["id"], **w["dates"])
        return c.get(f"/courses/{course_id}/assignments/{w['id']}") or {}
    echo = c.update_quiz_content(course_id, w["id"], **w["dates"]) or {}
    # An unpublished quiz object is stale on GET (gotcha 3); the PUT echo is
    # what Canvas stored. Published ones read back true.
    if echo.get("published"):
        return c.quiz_content(course_id, w["id"]) or {}
    return echo


def _landed(got: dict, dates: dict) -> bool:
    return all(same_instant(got.get(k), v) for k, v in dates.items())


def apply(app, course_id, rows: list[dict], gate: Gate, log: Log = quiet_log,
          tz_name: str | None = None, tz_offset_min=None) -> dict:
    """Write the due dates, read each back, compare, record in the ledger."""
    c = app.content
    course = c.course_detail(course_id) or {}
    label = course_label(course, course_id)
    rolling_back = any("restore" in it for r in rows or [] for it in r.get("items") or [])
    rows, changed = _with_live_dates(app, course_id, rows)
    if changed and not rolling_back:
        raise ValueError("These changed in Canvas after the table was made: "
                         + ", ".join(changed[:8]) + (" and more" if len(changed) > 8 else "")
                         + ". Compute the week table again, then apply it.")
    writes = build_writes(rows, tz_name, tz_offset_min)
    shut = [w["name"] for w in writes if not w.get("restore") and w.get("unlock_at")
            and same_or_after(w["unlock_at"], w["to"])]
    if shut:
        raise ValueError("These would be due before they open: " + ", ".join(shut[:8])
                         + ". Change the opening date in Canvas, or pick a later due date.")
    left = ("Left alone, because they changed in Canvas since: " + ", ".join(changed)) if changed else ""
    skipped = [{"name": n, "reason": "edited in Canvas since"} for n in changed]
    if not writes:
        return {"written": 0, "failed": 0, "results": [], "skipped": skipped,
                "note": left or "Every item already has its proposed date; nothing to write."}

    na = sum(1 for w in writes if w["kind"] == "assignment")
    nq = sum(1 for w in writes if w["kind"] == "quiz")
    parts = []
    if na:
        parts.append(plural(na, "assignment"))
    if nq:
        parts.append(plural(nq, "quiz", "quizzes"))
    weeks = sorted({w["week"] for w in writes if w.get("week")})
    span = f" for weeks {weeks[0]} to {weeks[-1]}" if len(weeks) > 1 else (f" for week {weeks[0]}" if weeks else "")
    moved = sum(1 for w in writes if len(w["dates"]) > 1)
    own = [w["name"] for w in writes if w["has_overrides"]]
    saved = last_plan(app, course_id) or {}
    warnings = [] if rolling_back else row_warnings(
        rows, str((saved.get("facts") or {}).get("grades_due") or ""))
    sentence = (f"{'Put back' if rolling_back else 'Set'} the due date on {' and '.join(parts)} in {label}{span}. "
                + (f"Opening and closing dates move with it on {plural(moved, 'item')}. " if moved else "")
                + (f"{', '.join(own)} {'has' if len(own) == 1 else 'have'} different dates for some "
                   "students or sections, and those are not changed. " if own else "")
                + (f"Check first: {'; '.join(warnings)}. " if warnings else "")
                + (left + ". " if left else "")
                + "Nothing is deleted and publish state is not changed. "
                "The previous dates are kept, so this can be rolled back.")

    def words(dates: dict) -> str:
        bits = [dates.get("due_at") or "no due date"] if "due_at" in dates else []
        bits += [f"{DATE_NAMES[k]} {dates[k] or 'any time'}" for k in SHIFTED if k in dates]
        return ", ".join(bits)
    detail = [{"label": f"Week {w['week']}: {w['name']}" if w.get("week") else w["name"],
               "from": words(w["was"]), "to": words(w["dates"])} for w in writes]
    payload = {"course_id": str(course_id),
               "writes": [{"kind": w["kind"], "id": w["id"], "dates": w["dates"]} for w in writes]}
    gate("courseops.dates", payload, sentence, detail)

    results = []
    ok = 0
    for i, w in enumerate(writes, 1):
        log(f"{w['kind']} {w['name']}: due {w['to'] or 'cleared'}", i, len(writes))
        got, note = {}, ""
        try:
            got = _put_dates(c, course_id, w)
        except Exception as exc:  # noqa: BLE001
            note = f"{type(exc).__name__}: {exc}"
        good = not note and _landed(got, w["dates"])
        if not good and not note:
            note = "Canvas answered but the date read back differs"
        ok += 1 if good else 0
        results.append({**w, "ok": good, "got": got.get("due_at"), "note": note})
    # Everything that was sent goes in, landed or not: a write whose reply was
    # lost may well have gone through. Rolling back skips an item that is not
    # on the date recorded here.
    undo_rows = [{"week": w["week"], "items": [{
        "kind": w["kind"], "id": w["id"], "name": w["name"], "current": w["dates"].get("due_at", w["from"]),
        **{k: v for k, v in w["dates"].items() if k in SHIFTED}, "restore": w["was"]}]}
        for w in results]
    ledger.record(app.course_dir(course_id), AREA,
                  f"{'Put back' if rolling_back else 'Set'} due dates on {plural(ok, 'item')} in {label}" +
                  (f" (weeks {weeks[0]} to {weeks[-1]})" if len(weeks) > 1 else ""),
                  url=f"{app.cfg.base_url}/courses/{course_id}/assignments", count=ok, kind="dates",
                  undo={"route": f"/tools/{course_id}/dates/apply", "body": {"rows": undo_rows}}
                  if undo_rows else None)
    out = {"written": ok, "failed": len(results) - ok, "results": results, "at": now_iso(),
           "warnings": warnings, "note": left, "skipped": skipped}
    save_json(area_dir(app, course_id) / APPLY_FILE, out)
    return out


def same_or_after(a: str, b: str) -> bool:
    return to_utc_iso(a) >= to_utc_iso(b)


def last_plan(app, course_id) -> dict | None:
    return load_json(area_dir(app, course_id) / PLAN_FILE)


def last_apply(app, course_id) -> dict | None:
    return load_json(area_dir(app, course_id) / APPLY_FILE)


def table_text(rows: list[dict]) -> str:
    """The week table for a terminal."""
    lines = [f"{'Week':>4}  {'Module':<34} {'Proposed due':<20} {'Items':>5}  Note"]
    for r in rows:
        wk = r.get("week")
        lines.append(f"{(wk if wk is not None else '-'):>4}  {(r.get('module') or '')[:34]:<34} "
                     f"{(r.get('due_local') or '-'):<20} {len([x for x in r.get('items') or [] if not x.get('skip')]):>5}  "
                     f"{r.get('note') or ''}")
    return "\n".join(lines)


__all__ = ["compute", "facts", "plan", "apply", "build_writes", "to_utc_iso", "same_instant",
           "week_number", "table_text", "last_plan", "last_apply", "WEEKDAYS"]
