"""HTTP routes for Grade all.

    GET  /api/courses/<cid>/grade-all                 the review queue
    POST /api/courses/<cid>/grade-all/plan            a job: what would be graded (reads only)
    POST /api/courses/<cid>/grade-all/run   {assignment_ids, instructions, regrade}
                                                      a job, stoppable: sync and grade
    POST /api/courses/<cid>/grade-all/read  {text}  a job: Claude reads the late part
    POST /api/courses/<cid>/grade-all/notes {assignment_id, text}
                                                      one assignment's own instructions
    POST /api/courses/<cid>/grade-all/approve {items: [{assignment_id, user_ids}], reviewed}
    POST /api/courses/<cid>/grade-all/push  {dry_run, comments, justifications, confirm}
                                                      a job: the approved grades to Canvas
    POST /api/courses/<cid>/grade-all/clear           forget the queue; no grade changes
    POST /api/courses/<cid>/grade-all/carry {queue_only, force}
                                                      a job: the other computer's progress

Grading reads submissions, so this runs on the grading client like the rest of
the grader. The only Canvas write is the push, and it goes through the confirm
gate (see gradeall.push_all).
"""
from __future__ import annotations

from .. import gradeall
from ..routing import HTTPError, route

AREA = "grade"


def install(app) -> None:  # noqa: ARG001  (routes register on import)
    return None


@route("GET", "/api/courses/{cid}/grade-all", area=AREA)
def queue(req):
    return gradeall.queue(req.app, req.params["cid"])


@route("POST", "/api/courses/{cid}/grade-all/plan", area=AREA)
def plan(req):
    app, cid = req.app, req.params["cid"]
    return req.job("grade-all.plan", lambda log: gradeall.plan(app, cid, log))


@route("POST", "/api/courses/{cid}/grade-all/run", area=AREA)
def run(req):
    app, cid = req.app, req.params["cid"]
    body = req.body or {}
    ids = [str(a) for a in (body.get("assignment_ids") or []) if str(a).strip()]
    if not ids:
        raise HTTPError(400, "No assignments are ticked. Tick at least one.")
    text = body.get("instructions")
    text = None if text is None else str(text)
    regrade = bool(body.get("regrade"))
    return req.job("grade-all", lambda log: gradeall.run(app, cid, ids, log, text,
                                                         regrade=regrade),
                   cancellable=True)


@route("POST", "/api/courses/{cid}/grade-all/read", area=AREA)
def read(req):
    """A job: Claude reads the run's instructions for what they say about late
    work. The instructions only, names swapped for tags; never student work."""
    app, cid = req.app, req.params["cid"]
    text = str((req.body or {}).get("text") or "")
    return req.job("grade-all.read", lambda log: gradeall.read_instructions(app, cid, text, log))


@route("POST", "/api/courses/{cid}/grade-all/notes", area=AREA)
def notes(req):
    body = req.body or {}
    aid = str(body.get("assignment_id") or "").strip()
    if not aid:
        raise HTTPError(400, "No assignment was named.")
    try:
        return gradeall.set_notes(req.app, req.params["cid"], aid, body.get("text") or "")
    except gradeall.Refused as exc:
        raise HTTPError(400, str(exc)) from exc


@route("POST", "/api/courses/{cid}/grade-all/approve", area=AREA)
def approve(req):
    body = req.body or {}
    items = body.get("items") or []
    if not isinstance(items, list) or not items:
        raise HTTPError(400, "Nobody was picked.")
    out = gradeall.approve(req.app, req.params["cid"], items,
                           body.get("reviewed", True) is not False)
    out["queue"] = gradeall.queue(req.app, req.params["cid"])
    return out


@route("POST", "/api/courses/{cid}/grade-all/push", area=AREA)
def push(req):
    app, cid = req.app, req.params["cid"]
    body = req.body or {}
    dry = body.get("dry_run", True) is not False
    mode = body.get("comments")
    if mode not in ("none", "selected", "all"):
        mode = "selected"
    why = body.get("justifications") is True
    token = req.confirm
    return req.job("grade-all.push", lambda log: gradeall.push_all(
        app, cid, dry, mode, why, token, log))


@route("POST", "/api/courses/{cid}/grade-all/clear", area=AREA)
def clear(req):
    return gradeall.clear(req.app, req.params["cid"])


@route("POST", "/api/courses/{cid}/grade-all/carry", area=AREA)
def carry(req):
    """A job: bring in the other computer's queue and drafts. Body
    {"queue_only": true} for the Grade page's quick look; {"force": true}
    to ask again within the couple of minutes a check is good for."""
    app, cid = req.app, req.params["cid"]
    body = req.body or {}
    only, force = body.get("queue_only") is True, body.get("force") is True
    return req.job("grade-all.carry", lambda log: gradeall.carry(app, cid, log, only, force))
