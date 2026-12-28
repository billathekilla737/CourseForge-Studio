"""One student, one assignment, a few more days, and the standing rule.

The Extensions screen moves everything due during an absence. This is the
everyday one: a student writes, the instructor wants to know whether they have
already had their free extension in this class, says yes, and it has to be
written down. The date change goes through the same planner as the big one, so
a shared override or an odd section date is refused here for the same reasons.
"""
from __future__ import annotations

import json
from datetime import date, datetime

from .. import audit, extend
from ..canvas import CanvasError
from . import sweep
from .books import Book, settings
from .common import day_of, is_test, nice_day, parse_date, plural

KINDS = ("standing rule", "instructor's call", "illness or emergency", "accommodation", "college event", "other")


class Refused(ValueError):
    pass


def history(app, course_ids: list[str]) -> list[dict]:
    """Every extension given in these courses: the ones made here, and the ones written in by hand."""
    out = []
    for cid in course_ids:
        for e in audit.read(app.course_dir(cid), limit=100_000, area="extend"):
            detail = e.get("detail") or {}
            if e.get("result") != "ok" or e.get("action") != "extended":
                continue
            for p in e.get("students") or []:
                out.append({"id": f"r{e.get('seq') or e.get('at')}", "at": e.get("at"), "course_id": cid,
                            "user_id": str(p.get("id") or p.get("user_id") or ""), "name": p.get("name") or "",
                            "assignment_id": str(detail.get("assignment_id") or ""),
                            "assignment": detail.get("title") or _title(e.get("sentence")),
                            "was": p.get("was"), "now": p.get("now"), "kind": detail.get("kind") or "",
                            "by": detail.get("granted_by") or "", "note": detail.get("note") or "", "how": "canvas",
                            "absence": detail.get("absence") or ""})
    for row in Book(app, "extensions").rows().values():
        if row.get("course_id") in course_ids:
            out.append({**row, "how": "by hand", "at": row.get("at") or row.get("created")})
    out.sort(key=lambda r: str(r.get("at") or ""), reverse=True)
    return out


def _title(sentence) -> str:
    text = str(sentence or "")
    return text.split('"')[1] if text.count('"') >= 2 else ""


def verdict(rows: list[dict], uid: str, cid: str, assignment: dict, cfg: dict) -> dict:
    """What the standing rule says about one more. The instructor still decides.

    An absence that moved six dates at once was one decision, so it counts
    once, and only the ones given under the rule count against it."""
    mine = [r for r in rows if r["user_id"] == uid and r["course_id"] == cid]
    used, seen = [], set()
    for r in mine:
        if r["kind"] in ("accommodation", "college event", "illness or emergency"):
            continue
        key = r["absence"] if r.get("absence") else (r["assignment_id"] or r["assignment"] or r["id"])
        if key not in seen:
            seen.add(key)
            used.append(r)
    free, days = int(cfg["free_extensions"]), int(cfg["extension_days"])
    rule = f"Your rule is {plural(free, 'free extension')} per student in each class, {plural(days, 'day')} long"
    rule += ", not counting tests." if cfg["tests_excluded"] else "."
    if cfg["tests_excluded"] and is_test(assignment):
        return {"ok": False, "why": "This is a test, and your rule leaves tests out. It's your call.", "used": len(used),
                "free": free, "rule": rule, "before": mine}
    if len(used) < free:
        return {"ok": True, "why": ("They haven't had an extension in this class yet." if not used else
                                   f"They've had {len(used)} of {free} in this class."),
                "used": len(used), "free": free, "rule": rule, "before": mine}
    last = used[0]
    return {"ok": False, "why": f"They've already used it in this class"
                                f"{', on ' + last['assignment'] if last.get('assignment') else ''}. It's your call.",
            "used": len(used), "free": free, "rule": rule, "before": mine}


def work_out(app, cid: str, aid: str, uid: str, to: date) -> dict:
    """The one date change this would make, from what Canvas holds right now."""
    client = app.client
    a = client.assignment(cid, aid) or {}
    tz = (client.course_detail(cid) or {}).get("time_zone") or ""
    person = next((p for p in client.students_with_sections(cid) if str(p.get("id")) == uid), None)
    if not person:
        raise Refused("That student isn't in this course.")
    overrides = client.assignment_overrides(cid, aid)
    for o in overrides:
        if o.get("group_id") is not None:
            try:
                o["group_members"] = client.group_member_ids(o["group_id"])
            except CanvasError:
                o["group_members"] = None
    sections = {uid: [str(e.get("course_section_id")) for e in person.get("enrollments") or []]}
    held = extend.effective(a, overrides, uid, sections[uid])
    if not held["due_at"]:
        raise Refused(f"No due date applies to {person.get('name')} on {a.get('name')}, so there's nothing to move.")
    was = day_of(held["due_at"], tz)
    days = (to - was).days
    if days < 1:
        raise Refused(f"{a.get('name')} is already due {nice_day(was)} for them. Pick a later day.")
    if days > extend.MAX_DAYS:
        raise Refused(f"That's {days} days, past the {extend.MAX_DAYS} this tool will move a date.")
    label = app._cached_course_label(cid) or next(
        (c.get("title") for c in app.courses(False) if str(c.get("id")) == cid), "") or cid
    target = {"course_id": cid, "course_label": label, "time_zone": tz, "assignment_id": aid,
              "title": a.get("name") or "", "due_at": a.get("due_at"), "lock_at": a.get("lock_at"),
              "only_visible_to_overrides": bool(a.get("only_visible_to_overrides")),
              "html_url": a.get("html_url") or "", "overrides": overrides, "enrolled": {uid}, "sections": sections}
    got = extend.plan([{"user_id": uid, "name": person.get("name") or uid}], [target], days, set(), True)
    if not got["rows"]:
        why = (got["skipped"] or [{}])[0].get("why") or "it can't be moved from here"
        raise Refused(f"{a.get('name')} was left alone: {why}")
    row = got["rows"][0]
    # Work that reopens in the past reopens nothing.
    return {"row": row, "days": days, "was": was.isoformat(), "to": to.isoformat(), "tz": tz,
            "from_text": extend.pretty(row["from_due"], tz), "to_text": extend.pretty(row["to_due"], tz),
            "lock_text": extend.pretty(row["to_lock"], tz) if row["to_lock"] else "",
            "outside": "external_tool" in (a.get("submission_types") or []),
            "assignment": {"id": aid, "name": a.get("name") or "", "types": a.get("submission_types") or []}}


def preview(app, cid, aid, uid, to) -> dict:
    out = work_out(app, cid, aid, uid, to)
    out["verdict"] = verdict(history(app, [cid]), uid, cid, out["assignment"], settings(app))
    out["reply"] = reply(out["row"]["name"], out["row"]["title"], to, out["lock_text"] != "")
    out.pop("row")
    return out


def reply(name: str, title: str, to: date, closes: bool) -> str:
    first = (name.split() or ["there"])[0]
    return (f"Hi {first},\n\nYou have until {to:%A}, {to:%B} {to.day} at the usual time to turn in {title}. "
            "Canvas shows your new date now." + (" It closes after that." if closes else ""))


def give(app, body: dict, token: str | None, log) -> dict:
    """Move the date in Canvas, write down why, and say what's left to do."""
    cid, aid, uid = (str(body.get(k) or "") for k in ("course_id", "assignment_id", "user_id"))
    to = parse_date(body.get("to"))
    kind = str(body.get("kind") or KINDS[0])
    if not (cid.isdigit() and aid.isdigit() and uid.isdigit() and to):
        raise Refused("Pick the student, the assignment and the new date.")
    if kind not in KINDS:
        raise Refused("Unknown kind of extension.")
    log("Reading the dates in Canvas")
    plan = work_out(app, cid, aid, uid, to)
    row = plan["row"]
    note = str(body.get("note") or "").strip()[:500]
    app._gate("desk.extend", {"row": extend.batches([row]), "kind": kind},
              f"Give {row['name']} until {plan['to_text']} on {row['title']} in {row['course_label']}. "
              "Nobody else's date changes.", token,
              detail=json.dumps([{"label": f"{row['name']} · {row['title']}", "from": plan["from_text"],
                                  "to": plan["to_text"] + (f" (closes {plan['lock_text']})" if plan["lock_text"] else "")}]),
              what="moving one student's due date")
    dates = extend.write_dates(row)
    if row["action"] == "update":
        app.client.update_override(cid, aid, row["override_id"], dates=dates)
    else:
        app.client.create_override(cid, aid, [uid], extend.title_for(row["name"], uid), dates=dates)
    audit.record(
        app.course_dir(cid), "extend", "extended",
        f"Moved the due date on \"{row['title']}\" in {row['course_label']} {plan['days']} day(s) later for "
        f"{row['name']}, from {plan['from_text']} to {plan['to_text']}. Nobody else's date changed.",
        students=[audit.person(uid, row["name"], was=row["from_due"], now=row["to_due"])],
        count=1, course_id=cid, result="ok", url=row.get("html_url") or None,
        detail={"assignment_id": aid, "title": row["title"], "days": plan["days"], "kind": kind,
                "granted_by": "instructor", "note": note, "measured_from": row.get("source"),
                "lock_from": row.get("from_lock"), "lock_to": row.get("to_lock"), "override": row["action"]})
    if plan["outside"]:
        Book(app, "duties").put(f"pub-{cid}-{aid}-{uid}", title=f"Move the due date on the publisher's site too: "
                                f"{row['title']}", due=datetime.now().date().isoformat(), course_id=cid,
                                note=f"For {row['name']}, until {plan['to_text']}. Canvas is already changed.",
                                done="", source="publisher", repeat="", link="", steps=[], time="", lead=0)
    log("Done")
    return {"message": f"{row['name']} has until {plan['to_text']} on {row['title']}.",
            "outside": plan["outside"], "reply": reply(row["name"], row["title"], to, bool(plan["lock_text"]))}


def write_down(app, body: dict) -> dict:
    """An extension given somewhere else: on paper, in the publisher's site, before this was installed."""
    cid, uid = str(body.get("course_id") or ""), str(body.get("user_id") or "")
    snap = sweep.course(app, cid) if cid.isdigit() else None
    if not snap or uid not in snap["students"]:
        raise Refused("Pick the class and the student.")
    title = str(body.get("assignment") or "").strip()
    if not title:
        raise Refused("Say which assignment it was for.")
    kind = str(body.get("kind") or KINDS[0])
    was, now = parse_date(body.get("was")), parse_date(body.get("to"))
    if not now:
        raise Refused("Pick the new due date.")
    return Book(app, "extensions").put(
        "", course_id=cid, user_id=uid, name=snap["students"][uid]["name"], assignment=title[:200],
        assignment_id=str(body.get("assignment_id") or ""), was=was.isoformat() if was else "",
        now=now.isoformat(), kind=kind if kind in KINDS else "other", by="instructor",
        note=str(body.get("note") or "")[:500], absence="", at=datetime.now().astimezone().isoformat(timespec="seconds"))
