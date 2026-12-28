"""Grades at the end of the term: what to file, what was filed, and a copy.

Canvas shows a student the grade on what has been scored. The college wants the
final grade, where a blank is a zero. When those two are different letters the
wrong one gets filed, and it takes a form and a dean to put right. So both are
here, side by side, with what was actually filed and a warning if Canvas moves
afterwards.
"""
from __future__ import annotations

import io
import re
import zipfile

from .common import csv_text, letter, nice_day, day_of, stamp
from .sweep import due_for


def sheet(snap: dict, filed: dict, scale: dict) -> dict:
    blanks: dict[str, int] = {}
    counted = {a["id"] for a in snap["assignments"] if a["published"] and not a["omit"] and (a["points"] or 0) > 0}
    waiting: dict[str, int] = {}
    for s in snap["subs"]:
        if s["a"] not in counted or s["excused"]:
            continue
        if s["score"] is None:
            blanks[s["u"]] = blanks.get(s["u"], 0) + 1
            if s["sent"]:
                waiting[s["u"]] = waiting.get(s["u"], 0) + 1
    rows = []
    for uid, p in snap["students"].items():
        now_l, final_l = letter(p["current"], scale), letter(p["final"], scale)
        was = filed.get(f"{snap['id']}:{uid}") or {}
        flags = []
        if waiting.get(uid):
            flags.append(f"{waiting[uid]} turned in and not graded")
        if now_l != final_l and final_l:
            flags.append(f"sees {now_l or 'no grade'} in Canvas, files as {final_l}")
        moved = bool(was.get("letter") and final_l and was["letter"] != final_l)
        if moved:
            flags.append(f"filed {was['letter']}, Canvas now says {final_l}")
        rows.append({"user_id": uid, "name": p["name"], "sortable": p["sortable"], "section": p["section"],
                     "sis": p["sis"], "current": p["current"], "current_letter": now_l, "final": p["final"],
                     "final_letter": final_l, "blank": blanks.get(uid, 0), "flags": flags, "moved": moved,
                     "filed": was.get("letter") or "", "filed_at": was.get("at") or "",
                     "last_work": last_work(snap, uid)})
    rows.sort(key=lambda r: r["sortable"].lower())
    spread: dict[str, int] = {}
    for r in rows:
        spread[r["final_letter"] or "none"] = spread.get(r["final_letter"] or "none", 0) + 1
    return {"course_id": snap["id"], "course": snap["title"], "rows": rows, "spread": spread,
            "filed": sum(1 for r in rows if r["filed"]), "moved": sum(1 for r in rows if r["moved"]),
            "flagged": sum(1 for r in rows if r["flags"]), "at": snap["at"], "end": snap["end"]}


def last_work(snap: dict, uid: str) -> str | None:
    return max((s["sent"] for s in snap["subs"] if s["u"] == uid and s["sent"]), default=None)


def file_letters(book, snap: dict, letters: dict, scale: dict) -> int:
    """Write down the letters that were filed with the college. Changes nothing in Canvas."""
    changes = {}
    for uid, value in (letters or {}).items():
        uid = str(uid)
        if uid not in snap["students"]:
            continue
        value = str(value or "").strip().upper()[:4]
        if value and not re.match(r"^[A-Z][A-Z+-]{0,3}$", value):
            raise ValueError(f"{value} doesn't look like a letter grade.")
        changes[f"{snap['id']}:{uid}"] = {
            "course_id": snap["id"], "user_id": uid, "name": snap["students"][uid]["name"], "letter": value,
            "final": snap["students"][uid]["final"], "canvas_letter": letter(snap["students"][uid]["final"], scale),
            "at": stamp() if value else ""}
    if changes:
        book.put_many(changes)
    return len(changes)


def sheet_csv(data: dict) -> str:
    rows = [["Student", "Student ID", "Section", "Current %", "Current letter", "Final %", "Final letter",
             "Filed", "Blank scores", "Last work turned in", "Notes"]]
    for r in data["rows"]:
        rows.append([r["sortable"], r["sis"], r["section"], r["current"], r["current_letter"], r["final"],
                     r["final_letter"], r["filed"], r["blank"], str(r["last_work"] or "")[:10], "; ".join(r["flags"])])
    return csv_text(rows)


def gradebook_csv(snap: dict) -> str:
    """Every score, one row per student. EX is excused and a blank is a blank."""
    work = sorted((a for a in snap["assignments"] if a["published"]), key=lambda a: (a["due"] or "9999", a["name"]))
    names = {g["id"]: g["name"] for g in snap["groups"]}
    pair = {(s["a"], s["u"]): s for s in snap["subs"]}
    rows = [["Student", "Student ID", "Login", "Section"] + [a["name"] for a in work] + ["Current %", "Final %"],
            ["Points possible", "", "", ""] + [a["points"] for a in work] + ["", ""],
            ["Group", "", "", ""] + [names.get(a["group"]) or "" for a in work] + ["", ""],
            ["Due", "", "", ""] + [nice_day(day_of(a["due"], snap["tz"]), True) for a in work] + ["", ""]]
    for uid, p in sorted(snap["students"].items(), key=lambda x: x[1]["sortable"].lower()):
        cells = []
        for a in work:
            s = pair.get((a["id"], uid)) or {}
            cells.append("EX" if s.get("excused") else s.get("score"))
        rows.append([p["sortable"], p["sis"], p["login"], p["section"]] + cells + [p["current"], p["final"]])
    return csv_text(rows)


def file_name(snap: dict, what: str) -> str:
    """The way a records office asks for it: term, course, section."""
    parts = [str(snap.get("term_code") or ""), snap["code"]]
    parts += sorted({p.split()[-1] for p in snap["sections"].values() if p.split()})[:3]
    text = re.sub(r"[^A-Za-z0-9]+", "-", "-".join(p for p in parts if p)).strip("-")
    return f"{text}-{what}.csv"


def backup_zip(snaps: list[dict]) -> bytes:
    out = io.BytesIO()
    used: dict[str, int] = {}
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for snap in snaps:
            name = file_name(snap, "gradebook")
            used[name] = used.get(name, 0) + 1
            if used[name] > 1:
                name = name.replace("-gradebook", f"-{snap['id']}-gradebook")
            z.writestr(name, gradebook_csv(snap))
    return out.getvalue()


__all__ = ["sheet", "file_letters", "sheet_csv", "gradebook_csv", "backup_zip", "file_name", "due_for"]
