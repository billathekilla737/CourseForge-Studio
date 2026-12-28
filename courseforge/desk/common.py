"""Dates, letters and small words the desk's modules share."""
from __future__ import annotations

import re
from datetime import date, datetime, timedelta, timezone

from ..extend import _as_local, _zone, parse_iso

THANKS = re.compile(
    r"^\W*(ok(ay)?|got it|sounds good|great|awesome|perfect|will do|yes|no problem|"
    r"thank(s| you)( (so|very) much)?|ty|understood|appreciate it)\b", re.I)


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def stamp() -> str:
    return now_utc().isoformat(timespec="microseconds")


def local(value, tz: str = "") -> datetime | None:
    when = value if isinstance(value, datetime) else parse_iso(value)
    return _as_local(when, _zone(tz)) if when else None


def day_of(value, tz: str = "") -> date | None:
    got = local(value, tz)
    return got.date() if got else None


def parse_date(value) -> date | None:
    text = str(value or "").strip()[:10]
    try:
        return date.fromisoformat(text)
    except ValueError:
        return None


def days_since(value, now: datetime) -> float | None:
    when = parse_iso(value)
    return (now - when).total_seconds() / 86400 if when else None


def ago(value, now: datetime) -> str:
    d = days_since(value, now)
    if d is None:
        return ""
    if d < 0:
        return "just now"
    if d < 1 / 24:
        return "under an hour"
    if d < 1:
        h = int(d * 24)
        return f"{h} hour{'s' if h != 1 else ''}"
    return f"{int(d)} day{'s' if int(d) != 1 else ''}"


def nice_day(day: date | None, year: bool = False) -> str:
    if not day:
        return ""
    return f"{day:%a %b} {day.day}" + (f", {day.year}" if year else "")


def plural(n: int, one: str, many: str | None = None) -> str:
    return f"{n} {one if n == 1 else (many or one + 's')}"


def letter(score, scale: dict) -> str:
    """The letter for a percentage. No rounding: 89.99 is a B until a person says otherwise."""
    if score is None:
        return ""
    best = None
    for name, cut in (scale or {}).items():
        if float(score) >= float(cut) and (best is None or float(cut) > best[1]):
            best = (name, float(cut))
    return best[0] if best else "F"


def next_letter_gap(score, scale: dict) -> tuple[str, float] | None:
    """The next letter up and how far off it is."""
    if score is None:
        return None
    above = sorted(((float(cut), name) for name, cut in (scale or {}).items() if float(cut) > float(score)))
    return (above[0][1], round(above[0][0] - float(score), 2)) if above else None


def is_thanks(text: str) -> bool:
    """A short reply that asks for nothing: "Thank you!", "Got it"."""
    words = str(text or "").strip()
    return len(words) <= 90 and "?" not in words and bool(THANKS.match(words))


def is_test(assignment: dict) -> bool:
    """A quiz that is called a test, exam, midterm or final."""
    return bool(re.search(r"\b(test|exam|midterm|final exam|final)\b", str(assignment.get("name") or ""), re.I)) \
        and "online_quiz" in (assignment.get("types") or assignment.get("submission_types") or ["online_quiz"])


def week_start(day: date) -> date:
    return day - timedelta(days=day.weekday())


def csv_text(rows: list[list]) -> str:
    """CSV that a spreadsheet opens as text, never as a formula."""
    import csv
    import io
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\r\n")
    for row in rows:
        writer.writerow([_cell(v) for v in row])
    return "\ufeff" + out.getvalue()


def _cell(value):
    if value is None:
        return ""
    if isinstance(value, float):
        return f"{value:g}" if abs(value) < 1e6 else str(value)
    if isinstance(value, str) and value[:1] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + value
    return value
