"""Read the term from Canvas once, and keep it.

One pass over the courses being taught: the assignments and their exceptions,
the class list with grades, every submission's state with its comments, the
announcements, and the Inbox list. Reads only. Each course is its own file, so
one that fails leaves the last good copy of it in place and says so.

What is kept is student data. It stays under data/, which is never committed,
and no part of it is given to a model from here.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor

from .. import schedule, terms
from . import books
from .common import stamp

SCHEMA = 3
MESSAGES = 100


def folder(app):
    return books.folder(app) / "sweep"


def courses_for(app, term: str = "") -> list[dict]:
    """The courses this pass covers: the term being taught, nothing excluded."""
    rows = [c for c in app.courses(False) if not c.get("excluded")]
    want = term or terms.summarize(rows).get("default") or ""
    return [c for c in rows if (c.get("term_label") or "") == want]


def run(app, term: str = "", log=lambda *_a, **_k: None, only: str = "") -> dict:
    """Read every course in the term, then the Inbox. Returns a short account."""
    picked = courses_for(app, term)
    if only:
        picked = [c for c in app.courses(False) if str(c.get("id")) == str(only)]
    total = len(picked) + (0 if only else 1)
    failed: list[dict] = []
    done = 0
    log(f"Reading {len(picked)} course(s)", 0, total or 1)

    def one(course):
        return course, read_course(app, course)

    # A few at a time: Canvas slows a token down that asks for everything at once.
    with ThreadPoolExecutor(max_workers=3) as pool:
        waiting = [(c, pool.submit(one, c)) for c in picked]
        for course, future in waiting:
            name = course.get("title") or str(course.get("id"))
            try:
                _c, snap = future.result()
                app.store.write(folder(app) / f"{course['id']}.json", snap)
            except Exception as exc:  # noqa: BLE001
                failed.append({"course_id": str(course["id"]), "course": name, "error": str(exc)[:200]})
                log(f"{name}: could not be read, keeping the last copy", done, total)
            done += 1
            log(f"{name}: read", done, total)

    if not only:
        try:
            app.store.write(folder(app) / "inbox.json", read_inbox(app))
        except Exception as exc:  # noqa: BLE001
            failed.append({"course_id": "", "course": "Canvas Inbox", "error": str(exc)[:200]})
        app.store.write(folder(app) / "index.json", {
            "schema": SCHEMA, "at": stamp(), "failed": failed,
            "term": term or (picked[0].get("term_label") if picked else ""),
            "courses": [str(c["id"]) for c in picked]})
        books.carry_all(app)
    log("Done", total or 1, total or 1)
    return {"at": stamp(), "courses": len(picked), "failed": failed}


def read_course(app, course: dict) -> dict:
    cid = str(course["id"])
    client = app.client
    detail = client.course_detail(cid, ["term", "sections"]) or {}
    assignments = [_assignment(a) for a in client.assignments_with_overrides(cid)]
    groups = [{"id": str(g.get("id")), "name": g.get("name") or "",
               "weight": g.get("group_weight") or 0, "rules": g.get("rules") or {}}
              for g in client.assignment_groups(cid)]
    sections = {str(s.get("id")): s.get("name") or "" for s in detail.get("sections") or []}
    students = {}
    for e in client.active_enrollments(cid):
        uid = str(e.get("user_id") or "")
        if not uid:
            continue
        user, grades = e.get("user") or {}, e.get("grades") or {}
        row = {"name": user.get("name") or uid, "sortable": user.get("sortable_name") or user.get("name") or uid,
               "sis": str(user.get("sis_user_id") or ""), "login": str(user.get("login_id") or ""),
               "section": sections.get(str(e.get("course_section_id"))) or "",
               "section_id": str(e.get("course_section_id") or ""),
               "last_activity": e.get("last_activity_at"), "activity_s": e.get("total_activity_time") or 0,
               "joined": e.get("created_at"),
               "current": grades.get("current_score"), "final": grades.get("final_score"),
               # What the grade will be once hidden scores are shown.
               "unposted": grades.get("unposted_current_score"), "url": e.get("html_url") or ""}
        if uid in students:         # in two sections of one course: one person
            row["section"] = " / ".join(filter(None, [students[uid]["section"], row["section"]]))
        students[uid] = row
    wanted = [a["id"] for a in assignments if a["published"]]
    # Asked for with nothing to ask about, Canvas would answer for every assignment.
    subs = [_submission(s) for s in client.grading_states(cid, wanted)] if wanted else []
    try:
        news = [{"title": t.get("title") or "", "at": t.get("posted_at") or t.get("created_at"),
                 "later": t.get("delayed_post_at"), "url": t.get("html_url") or ""}
                for t in client.discussions(cid, announcements=True)]
    except Exception:  # noqa: BLE001  (a course with announcements turned off)
        news = []
    return {
        "schema": SCHEMA, "at": stamp(), "id": cid, "title": schedule.course_title(
            {"name": course.get("name"), "course_code": course.get("code"), "id": cid}),
        "name": course.get("name") or "", "code": schedule.course_code(
            {"name": course.get("name"), "course_code": course.get("code"), "id": cid}),
        "term": course.get("term_label") or "", "term_code": course.get("term_code"),
        "tz": detail.get("time_zone") or "",
        "start": detail.get("start_at") or (detail.get("term") or {}).get("start_at"),
        "end": detail.get("end_at") or (detail.get("term") or {}).get("end_at"),
        "weighted": bool(detail.get("apply_assignment_group_weights")),
        "state": detail.get("workflow_state") or "",
        "me": str(app.me_id or ""), "sections": sections, "groups": groups,
        "assignments": assignments, "students": students, "subs": subs, "news": news,
    }


def _assignment(a: dict) -> dict:
    return {
        "id": str(a.get("id")), "name": a.get("name") or "", "points": a.get("points_possible"),
        "due": a.get("due_at"), "lock": a.get("lock_at"), "unlock": a.get("unlock_at"),
        "types": a.get("submission_types") or [], "published": a.get("published") is not False,
        "group": str(a.get("assignment_group_id") or ""), "url": a.get("html_url") or "",
        "omit": bool(a.get("omit_from_final_grade")), "quiz": str(a.get("quiz_id") or ""),
        "grading": a.get("grading_type") or "points",
        "manual_post": bool(a.get("post_manually")),
        "some_only": bool(a.get("only_visible_to_overrides")),
        "overrides": [{"title": o.get("title") or "", "due": o.get("due_at"), "lock": o.get("lock_at"),
                       "sets_due": "due_at" in o,
                       "students": [str(u) for u in o.get("student_ids") or []],
                       "section": str(o.get("course_section_id") or "")}
                      for o in a.get("overrides") or []],
    }


def _submission(s: dict) -> dict:
    uid = str(s.get("user_id") or "")
    entered = s.get("entered_score")
    out = {
        "a": str(s.get("assignment_id") or ""), "u": uid, "state": s.get("workflow_state") or "",
        "score": s.get("score"), "entered": entered if entered is not None else s.get("score"),
        "sent": s.get("submitted_at"), "graded": s.get("graded_at"), "posted": s.get("posted_at"),
        "late": bool(s.get("late")), "missing": bool(s.get("missing")), "excused": bool(s.get("excused")),
        "status": s.get("late_policy_status"), "cut": s.get("points_deducted") or 0,
        "grader": str(s.get("grader_id") or ""),
        # False when newer work was turned in after the grade was given.
        "current": s.get("grade_matches_current_submission") is not False,
    }
    said = [{"by": str(c.get("author_id") or ""), "at": c.get("created_at"),
             "text": str(c.get("comment") or "")[:500]}
            for c in s.get("submission_comments") or []]
    if said:
        out["said"] = sorted(said, key=lambda c: str(c["at"] or ""))
    return out


def read_inbox(app) -> dict:
    me = str(app.me_id or "")
    rows: dict[str, dict] = {}
    for scope in ("", "sent"):
        for t in app.client.conversations(scope=scope, limit=MESSAGES):
            key = str(t.get("id"))
            code = str(t.get("context_code") or "")
            inside = ((t.get("audience_contexts") or {}).get("courses") or {})
            cid = code[7:] if code.startswith("course_") else next(iter(inside), "")
            people = [{"id": str(p.get("id")), "name": p.get("name") or ""}
                      for p in t.get("participants") or [] if str(p.get("id")) != me]
            row = {"id": key, "subject": t.get("subject") or "(no subject)", "course": str(cid),
                   "course_name": t.get("context_name") or "", "people": people,
                   "last": str(t.get("last_message") or "")[:400], "at": t.get("last_message_at"),
                   "mine_at": t.get("last_authored_message_at"), "state": t.get("workflow_state") or "",
                   "i_spoke_last": "last_author" in (t.get("properties") or []),
                   "in_inbox": scope == ""}
            if key in rows:
                rows[key]["in_inbox"] = rows[key]["in_inbox"] or row["in_inbox"]
            else:
                rows[key] = row
    return {"at": stamp(), "threads": list(rows.values())}


# ------------------------------------------------------------- reading back
def index(app) -> dict:
    return app.store.read(folder(app) / "index.json", {}) or {}


def course(app, cid) -> dict | None:
    got = app.store.read(folder(app) / f"{int(cid)}.json", None)
    return got if isinstance(got, dict) and got.get("schema") == SCHEMA else None


def everything(app) -> list[dict]:
    """The term's courses as last read, in the order they were listed."""
    return [c for c in (course(app, cid) for cid in index(app).get("courses") or []) if c]


def inbox(app) -> list[dict]:
    return (app.store.read(folder(app) / "inbox.json", {}) or {}).get("threads") or []


def by_pair(snap: dict) -> dict[tuple[str, str], dict]:
    return {(s["a"], s["u"]): s for s in snap["subs"]}


def due_for(a: dict, uid: str, section: str = "") -> str | None:
    """The date this student is held to: their own, then their section's, then the class's."""
    theirs = [o for o in a["overrides"] if uid in o["students"] and o["sets_due"]]
    ours = theirs or [o for o in a["overrides"] if section and o["section"] == section and o["sets_due"]]
    if ours:
        dates = [o["due"] for o in ours]
        return None if None in dates else max(dates)
    return a["due"]
