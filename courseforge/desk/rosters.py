"""Who is really in the class: no-shows, last day of work, the sign-off.

A no-show report and a withdrawal both ask for a date a student last took part.
Opening Canvas isn't taking part; turning something in, writing to the class or
being marked present is. Both are shown and labelled, and the instructor signs.
"""
from __future__ import annotations

from datetime import datetime, timedelta

from .common import csv_text, day_of, parse_iso


def audit_rows(snap: dict, now: datetime, cfg: dict, present: dict[str, str] | None = None) -> dict:
    present = present or {}
    start = parse_iso(snap["start"])
    sent: dict[str, list[str]] = {}
    for s in snap["subs"]:
        stamps = [s["sent"]] if s["sent"] else []
        stamps += [c["at"] for c in s.get("said") or [] if c["by"] == s["u"] and c["at"]]
        if stamps:
            sent.setdefault(s["u"], []).extend(stamps)
    rows = []
    for uid, p in snap["students"].items():
        work = max(sent.get(uid) or [], default=None)
        seen = [d for d in (day_of(work, snap["tz"]), day_of(present.get(uid), "") if present.get(uid) else None) if d]
        last = max(seen).isoformat() if seen else ""
        opened = p["last_activity"]
        state = "taking part" if last else ("opened the course only" if opened else "never seen")
        rows.append({"user_id": uid, "name": p["name"], "sortable": p["sortable"], "sis": p["sis"],
                     "section": p["section"], "last_took_part": last, "last_opened": opened,
                     "hours": round((p["activity_s"] or 0) / 3600, 1), "state": state, "count": len(sent.get(uid) or []),
                     "no_show": not last})
    rows.sort(key=lambda r: (not r["no_show"], r["sortable"].lower()))
    report = (start + timedelta(days=int(cfg["no_show_day"]))) if start else None
    return {"course_id": snap["id"], "course": snap["title"], "rows": rows, "at": snap["at"],
            "started": bool(start and start <= now), "report_by": report.date().isoformat() if report else "",
            "no_shows": sum(1 for r in rows if r["no_show"])}


def present_days(book: dict) -> dict[str, str]:
    """The last day each student was marked present or tardy on the attendance calendar."""
    out: dict[str, str] = {}
    for day, cell in (book.get("marks") or {}).items():
        for uid, mark in (cell or {}).items():
            if (mark or {}).get("status") in ("present", "tardy") and day > out.get(uid, ""):
                out[uid] = day
    return out


def to_csv(data: dict, signed: dict | None = None) -> str:
    rows = [["Student", "Student ID", "Section", "Status", "Last took part", "Last opened Canvas", "Hours in Canvas"]]
    for r in data["rows"]:
        rows.append([r["sortable"], r["sis"], r["section"], "No-show" if r["no_show"] else "Attending",
                     r["last_took_part"], str(r["last_opened"] or "")[:10], r["hours"]])
    if signed:
        rows += [[], ["Signed", signed.get("name") or "", "", "", str(signed.get("at") or "")[:10]]]
    return csv_text(rows)
