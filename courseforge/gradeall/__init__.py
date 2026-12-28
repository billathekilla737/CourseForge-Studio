"""Grade all: every assignment's open work in one run, and one place to review it.

Near the end of a term the job is "get everyone a grade where they stand", and
doing that one assignment at a time means opening a dozen pages, syncing each,
grading each, and pushing each. Grade all does the same steps across a course:

1. **Plan.** Ask Canvas how grading stands (reads only) and list every
   assignment with work waiting: never graded, or handed in again after it
   was. Publisher and other external-tool assignments are listed as skipped,
   because their scores come from the tool and there is no file to read.
   The instructor unticks anything to leave out.
2. **Run.** Sync each ticked assignment, then grade only the submissions
   that are still open. A student with no work turned in is left alone: no
   zero is drafted for missing work. A student whose draft here is already
   for the attempt Canvas holds is not graded again; it joins the review as
   it stands. Regrade graded, ticked in the plan, grades everyone who turned
   work in, finished grades included, and offers the assignments already
   graded too. Grading goes through grader.grade_assignment, so the late
   policy, the humanizer and every check on a single assignment apply.
3. **Review.** One queue across the assignments. Nothing in it is pushed
   until the instructor approves it (the same "reviewed" mark the roster
   uses), and the push takes only approved grades.
4. **Push.** One plan, one confirmation, then each assignment's own push,
   which refuses to write if its grades moved after that confirmation.

Instructions given before a run go where an assignment's own instructions
already live (instructions.md), as one marked block in each ticked
assignment. That is where everything downstream reads them: the prompt,
which swaps names for tags; the late waiver; the repricing that runs when an
assignment is opened; a later re-grade of one student. Kept anywhere else,
they would apply to the batch and be silently undone by the next of those.
The next run replaces the block rather than adding another, and an empty box
takes it out of the assignments that run touches.

Two computers. The queue is carried through the instructor's Canvas user
files like the rest of the Studio's state (statesync), and each assignment's
drafts through the grading handoff (canvas-grader/). A run lines each
assignment up with the other computer before it grades and sends it after;
opening the queue checks the other computer again. The two queues are merged,
never one thrown over the other: they are lists of whom to show.

What the queue holds is kept in grade_all.json in the course folder: which
students each run graded or picked up, never a score. Scores are always read
from the assignment's own draft, so an edit made on the assignment page shows
here too.
"""
from __future__ import annotations

from datetime import datetime
from pathlib import Path

import time

from .. import (blender, curve, gradesync, grader, latepolicy, llm, nicknames, quizgrade,
               runblock, statesync)
from ..pseudonym import Pseudonymizer

FILE = "grade_all.json"

# Submission types with nothing for a model to read.
OFFLINE = {"none", "on_paper", "not_graded"}

SKIP_TOOL = ("Publisher or external tool (Pearson and the like): the score comes "
             "from the tool, and there is no file here to read.")
SKIP_OFFLINE = "Nothing is turned in online for this one."


# The marked block in an assignment's instructions that Grade all owns.
BLOCK_BEGIN = runblock.BEGIN
BLOCK_END = runblock.END
MAX_INSTRUCTIONS = 8000
# Readings of instruction texts kept in grade_all.json, newest last.
KEEP_READINGS = 20


class Refused(RuntimeError):
    """A sentence for the person. The job runner shows it as written (its
    class name is on server.PLAIN_ERRORS) instead of naming the exception."""


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _int(value) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def _when(value) -> datetime | None:
    """A timestamp as an aware datetime. Canvas writes UTC with a Z; this
    machine writes local time with no zone, which is read as local."""
    if not value:
        return None
    text = str(value).strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        stamp = datetime.fromisoformat(text)
    except ValueError:
        return None
    return stamp if stamp.tzinfo else stamp.astimezone()


def _first(exc: Exception) -> str:
    text = str(exc).strip()
    return text.splitlines()[0][:200] if text else type(exc).__name__


def _same(a, b) -> bool:
    try:
        return abs(float(a) - float(b)) < 0.005
    except (TypeError, ValueError):
        return False


# ---------------------------------------------------------------- instructions
def split_instructions(text: str) -> tuple[str, str]:
    """(the assignment's own instructions, the Grade all block's words)."""
    own, said, _reading = runblock.split(text)
    return own, said


def merge_instructions(own: str, block: str, reading: dict | None = None) -> str:
    """An assignment's instructions with the Grade all block at the end, and
    Claude's reading of the block's words when there is one."""
    return runblock.compose(own, block, reading)


def _clean(text) -> str:
    text = str(text or "").replace("\r\n", "\n").strip()
    if len(text) > MAX_INSTRUCTIONS:
        raise Refused(f"The instructions are {len(text)} characters long; keep them "
                      f"under {MAX_INSTRUCTIONS}.")
    if BLOCK_BEGIN in text or BLOCK_END in text or runblock.READ_PREFIX in text:
        raise Refused("The instructions contain Grade all's own marker line. Take it out "
                      "and try again.")
    return text


def _save_instructions(app, course_id, assignment_id, text: str) -> bool:
    """Write an assignment's instructions the way its own Save does, so the
    late waiver follows them. True if the text changed.

    The waiver is applied to the grades already drafted every time, changed
    text or not. Reported: a run whose wording an older build did not read
    as a waiver left a late zero behind; the rerun on a build that did read
    it saved the same words, skipped the waiver because nothing had changed,
    and did not re-grade the student either, because the draft was already
    for the attempt Canvas holds.
    """
    changed = text != app.store.instructions(course_id, assignment_id)
    if changed:
        app.store.save_instructions(course_id, assignment_id, text)
    try:
        app.apply_late_instructions(course_id, assignment_id, text)
    except Exception:  # noqa: BLE001  the next grade applies the waiver anyway
        pass
    return changed


def set_run_instructions(app, course_id, assignment_ids, text,
                         reading: dict | None = None) -> list[str]:
    """Put this run's instructions into each assignment, replacing an older
    block. Empty text takes the block out. With `reading` (Claude's, of these
    words), the block records it and the late waiver follows it. Returns the
    ids that changed."""
    text = _clean(text)
    keep = reading if reading and reading.get("source") == "claude" else None
    changed = []
    for aid in assignment_ids:
        own, _old = split_instructions(app.store.instructions(course_id, aid))
        if _save_instructions(app, course_id, aid, merge_instructions(own, text, keep)):
            changed.append(str(aid))
    return changed


def set_notes(app, course_id, assignment_id, text) -> dict:
    """An assignment's own notes, edited from the plan. The Grade all block
    in the same file, with its reading, is kept exactly as it is."""
    text = _clean(text)
    current = app.store.instructions(course_id, assignment_id)
    _save_instructions(app, course_id, assignment_id, runblock.with_own(current, text))
    return {"ok": True, "assignment_id": str(assignment_id), "notes": text}


# ------------------------------------------------- Claude reads the late part
READ_SYSTEM = (
    "You read an instructor's grading instructions for a batch grading run and "
    "report one thing: what they say about late penalties. You never see student "
    "work. Reply with JSON only.")

READ_PROMPT = """These are the instructor's own instructions for grading every assignment in this run.
Students, where named, appear as tags like S-014.

<instructions>
{text}
</instructions>

Question: do these instructions lift the late penalty (points taken off because work was handed in late)?

Reply with JSON only:
{{"late": "all" | "some" | "none", "students": ["S-014"], "why": "one short sentence that quotes the words you went by"}}

- "all": no late penalty for anyone. For example "ignore late grades", "do not take off any points for submissions being late", "grade it all as if it were on time".
- "some": lifted only for the students named. List their tags in "students".
- "none": nothing about lateness, keep the penalty, or unclear. When unsure, answer "none" and say in "why" what was unclear.
Lateness is the only question. Leniency about anything else (file names, formatting, length) is not a late waiver."""


def _summary(reading: dict) -> str:
    scope, names = reading.get("scope"), reading.get("names") or []
    if scope == "all":
        return "Late penalty: waived for every assignment in this run."
    if scope == "some":
        shown = " and ".join([", ".join(names[:-1]), names[-1]] if len(names) > 1 else names)
        return f"Late penalty: waived only for {shown}."
    return ("Late penalty: not waived. It applies as the syllabus says, unless an "
            "assignment's own notes lift it.")


def _roster(app, course_id) -> list:
    """Everyone the instructions could name, to swap for tags: the class list
    on this computer, which still has whoever dropped, and then Canvas's, which
    has whoever enrolled since. A list that is here already stays as it is,
    because the tags on synced work are numbered by it."""
    saved = app.store.students(course_id) or []
    now = app.client.students(course_id) or []
    if now and not saved:
        app.store.save_students(course_id, now)
    known = {(str(s.get("id")), s.get("name")) for s in saved}
    return saved + [s for s in now if (str(s.get("id")), s.get("name")) not in known]


def _phrase_reading(text: str, key: str, why: str) -> dict:
    reading = {"key": key, "scope": "all" if latepolicy.waives_everyone(text) else "none",
               "names": [], "source": "phrases", "error": why}
    reading["summary"] = (
        f"Claude could not read these instructions just now ({why}). The built-in "
        f"phrase rules will be used instead. " + _summary(reading))
    return reading


def read_instructions(app, course_id, text, log=None) -> dict:
    """What this run's instructions say about late penalties, as Claude reads
    them. One call for the whole run, from the instructor's words alone, with
    names swapped for tags. Kept per wording, so the run uses the reading the
    instructor saw. If Claude cannot be asked, the phrase rules answer, and
    that is not kept: the next look asks Claude again.
    """
    log = log or (lambda *_a, **_k: None)
    text = _clean(text)
    if not text:
        return {"key": "", "scope": "none", "names": [], "source": "empty",
                "summary": "No instructions for this run. Each assignment goes by its "
                           "own notes and the syllabus."}
    key = runblock.key_of(text)
    store, cfg = app.store, app.cfg
    batch = load(store, course_id)
    readings = batch.get("readings") if isinstance(batch.get("readings"), dict) else {}
    if isinstance(readings.get(key), dict) and readings[key].get("source") == "claude":
        return readings[key]

    private = bool(getattr(cfg, "pseudonymize", True))
    try:
        roster = _roster(app, course_id) if private else []
    except Exception as exc:  # noqa: BLE001
        return _phrase_reading(text, key, f"the class list could not be read, so the "
                                          f"instructions were not sent: {_first(exc)}")
    if private and not roster:
        return _phrase_reading(text, key, "the class list is empty here, so the "
                                          "instructions were not sent")
    pseud = Pseudonymizer(roster, enabled=private)
    sent = nicknames.redact(pseud.scrub_roster(text), pseud) if private else text
    log("Reading your instructions for anything about late work")
    try:
        model = getattr(cfg, "humanize_model", "") or "sonnet"
        out = llm.run(READ_PROMPT.format(text=sent), model=model, timeout_s=180,
                      system=READ_SYSTEM, expect_json=True)
        data = out.data if isinstance(getattr(out, "data", None), dict) else llm.parse_json(out.text)
    except llm.NotLoggedIn as exc:
        return _phrase_reading(text, key, f"Claude is not signed in: {_first(exc)}")
    except Exception as exc:  # noqa: BLE001
        return _phrase_reading(text, key, _first(exc))
    if not isinstance(data, dict) or data.get("late") not in ("all", "some", "none"):
        return _phrase_reading(text, key, "its answer could not be read")

    names = []
    for item in data.get("students") or []:
        who = pseud.identities.get(str(item).strip(), {}).get("name") if private else str(item)
        if who and who not in names:
            names.append(who)
    scope = data["late"]
    if scope == "some" and not names:
        scope = "none"
    reading = {"key": key, "scope": scope, "names": names if scope == "some" else [],
               "why": str(data.get("why") or "")[:300], "source": "claude"}
    if private and reading["why"]:
        # Its sentence quotes the tags it was shown; the page shows names.
        for tag, who in pseud.identities.items():
            reading["why"] = reading["why"].replace(tag, who.get("name") or tag)
    reading["summary"] = _summary(reading)
    readings[key] = reading
    for old in list(readings)[:-KEEP_READINGS]:
        readings.pop(old, None)
    batch = load(store, course_id)
    batch["readings"] = readings
    save(store, course_id, batch)
    return reading


# ------------------------------------------------------------------- the file
def path(store, course_id) -> Path:
    return store.course_dir(course_id) / FILE


def load(store, course_id) -> dict:
    raw = store.read(path(store, course_id), {}) or {}
    if not isinstance(raw, dict):
        raw = {}
    if not isinstance(raw.get("assignments"), dict):
        raw["assignments"] = {}
    if not isinstance(raw.get("order"), list):
        raw["order"] = list(raw["assignments"])
    return raw


def save(store, course_id, batch: dict) -> None:
    store.write(path(store, course_id), batch)


def clear(app, course_id) -> dict:
    """Forget the queue. No grade, draft or Canvas row is touched.

    What is left is an empty queue that says when it was cleared, so the
    other computer's copy, merged in later, does not bring it all back.
    """
    store = getattr(app, "store", app)
    old = load(store, course_id)
    save(store, course_id, {"order": [], "assignments": {}, "cleared_at": _now(),
                            "readings": old.get("readings") or {}})
    if store is not app:
        push_queue(app, course_id)
    return {"ok": True}


# ----------------------------------------------------- carrying it to another PC
def queue_key(course_id) -> str:
    return f"gradeall-{course_id}.json"


def _later(a, b) -> bool:
    """True when timestamp a is after b. A missing one is never later."""
    wa, wb = _when(a), _when(b)
    return bool(wa and (wb is None or wa > wb))


def merge_queues(local: dict, remote: dict) -> dict:
    """Both computers' queues as one.

    A queue is a list of whom to show, so nothing is thrown away: students
    are joined per assignment, and where both ran the same assignment the
    later run's counts stand. A clear on either side drops every assignment
    last run before it.
    """
    local = local if isinstance(local, dict) else {}
    remote = remote if isinstance(remote, dict) else {}
    stamps = [c for c in (local.get("cleared_at"), remote.get("cleared_at")) if c and _when(c)]
    cleared = max(stamps, key=_when) if stamps else None
    newer = remote if _later(remote.get("started_at"), local.get("started_at")) else local
    out = {k: v for k, v in newer.items() if k not in ("assignments", "order", "readings")}
    if cleared:
        out["cleared_at"] = cleared
    slots: dict = {}
    order: list = []
    for side in (local, remote):
        for aid in side.get("order") or list((side.get("assignments") or {})):
            slot = (side.get("assignments") or {}).get(aid)
            if not isinstance(slot, dict):
                continue
            if cleared and not _later(slot.get("run_at"), cleared):
                continue
            have = slots.get(aid)
            if have is None:
                slots[aid] = dict(slot)
                order.append(aid)
                continue
            pick = slot if _later(slot.get("run_at"), have.get("run_at")) else have
            joined = list(have.get("students") or [])
            joined += [u for u in slot.get("students") or [] if u not in joined]
            slots[aid] = {**pick, "students": joined}
    out["order"], out["assignments"] = order, slots
    readings = dict(remote.get("readings") or {})
    readings.update(local.get("readings") or {})
    out["readings"] = dict(list(readings.items())[-KEEP_READINGS:])
    return out


def _syncer(app):
    sync = getattr(app, "state_sync", None)
    return sync if sync is not None and getattr(sync, "enabled", False) else None


def push_queue(app, course_id) -> dict:
    """Merge the other computer's queue into this one and send the result.
    Best effort: offline, or with Canvas writes locked, it says so and the
    queue here is untouched."""
    sync = _syncer(app)
    if sync is None:
        return {"did": "off"}
    store, key = app.store, queue_key(course_id)
    local = load(store, course_id)
    try:
        remote = statesync.pull(app.client, key, sync.folder)
    except Exception as exc:  # noqa: BLE001
        return {"did": "error", "error": _first(exc)}
    theirs = (remote or {}).get("payload") if isinstance(remote, dict) else None
    merged = merge_queues(local, theirs) if isinstance(theirs, dict) else local
    if merged != local:
        save(store, course_id, merged)
    if isinstance(theirs, dict) and merged == merge_queues(theirs, {}):
        return {"did": "in_step", "from": (remote.get("machine") or {}).get("name") or ""}
    if not merged.get("order") and not theirs and not merged.get("cleared_at"):
        return {"did": "nothing"}
    if not getattr(sync, "writes_ok", True):
        return {"did": "error", "error": "Canvas writes are locked in config.json"}
    try:
        sync.put(key, merged, force=True)       # merged already holds both sides
    except Exception as exc:  # noqa: BLE001
        return {"did": "error", "error": _first(exc)}
    return {"did": "sent", "picked_up": merged != local}


def _line_up(app, course_id, aid, log) -> str:
    """Take in the other computer's drafts for one assignment, or send this
    one's, the way opening the assignment does. Returns what happened."""
    reconcile = getattr(app, "handoff_reconcile", None)
    if reconcile is None:
        return "off"
    try:
        return str((reconcile(course_id, aid, log) or {}).get("did") or "nothing")
    except Exception as exc:  # noqa: BLE001
        return "error: " + _first(exc)


def _send_after(app, course_id, aid, log) -> str:
    """Send this computer's drafts after grading, unless the other computer
    moved too: then nothing is overwritten and opening the assignment asks."""
    status, send = getattr(app, "handoff_status", None), getattr(app, "handoff_send", None)
    if status is None or send is None:
        return "off"
    try:
        st = status(course_id, aid)
        if st.get("error"):
            return "error: " + str(st["error"])[:200]
        remote, local = st.get("remote"), st.get("local") or {}
        if st.get("diverged") or (remote and int(remote.get("rev") or 0) > int(local.get("rev") or 0)):
            return "diverged"
        send(course_id, aid, log=log)
        return "handed_off"
    except Exception as exc:  # noqa: BLE001
        return "error: " + _first(exc)


# One check per course every couple of minutes is plenty while a page is open.
CARRY_EVERY_S = 120
_LAST_CARRY: dict[str, float] = {}


def carry(app, course_id, log=None, queue_only: bool = False, force: bool = False) -> dict:
    """What opening Grade all does on either computer: bring in the other
    computer's queue, then each assignment's drafts. An assignment this
    computer has never synced is synced first, so its students have names."""
    log = log or (lambda *_a, **_k: None)
    key = f"{id(app)}:{course_id}:{'q' if queue_only else 'all'}"
    if not force and time.monotonic() - _LAST_CARRY.get(key, -1e9) < CARRY_EVERY_S:
        return {"did": "recent", "queue": queue(app, course_id)}
    _LAST_CARRY[key] = time.monotonic()
    log("Checking your other computer for Grade all progress")
    q = push_queue(app, course_id)
    out = {"did": q.get("did"), "error": q.get("error"), "picked_up": [], "diverged": [],
           "synced": [], "failed": []}
    if queue_only:
        out["queue"] = queue(app, course_id)
        return out
    batch = load(app.store, course_id)
    for aid in batch["order"]:
        slot = batch["assignments"].get(aid) or {}
        name = slot.get("name") or aid
        if not app.store.extracted(course_id, aid):
            log(f"{name}: syncing it here for the first time")
            remembered = (app.store.draft(course_id, aid) or {}).get("large_downloads")
            try:
                grader.sync_assignment(app.cfg, app.client, app.store, course_id, aid,
                                       _quiet(log, name), me_id=getattr(app, "me_id", None),
                                       large=remembered if remembered in ("all", "skip") else "skip")
                out["synced"].append(name)
            except Exception as exc:  # noqa: BLE001
                out["failed"].append({"name": name, "error": _first(exc)})
                continue
        did = _line_up(app, course_id, aid, log)
        if did == "picked_up":
            out["picked_up"].append(name)
        elif did == "diverged":
            out["diverged"].append({"id": str(aid), "name": name})
        elif did.startswith("error"):
            out["failed"].append({"name": name, "error": did[7:]})
    out["queue"] = queue(app, course_id)
    return out


# ------------------------------------------------------------------- planning
def skip_reason(row: dict) -> str:
    types = {str(t) for t in (row.get("submission_types") or [])}
    if "external_tool" in types or "basic_lti_launch" in types:
        return SKIP_TOOL
    if types and types <= OFFLINE:
        return SKIP_OFFLINE
    return ""


def plan_rows(rows: list[dict]) -> dict:
    """Every assignment with open work, ticked unless it has to be skipped.

    `rows` is the assignment list as GET /api/courses/<cid>/assignments
    draws it: `waiting` is never-graded work, `resubmitted` is work handed in
    again after a grade, `turned_in` is everyone who handed work in.

    `done` is the assignments with work turned in and none of it waiting.
    The plan offers them only when Regrade graded is ticked, and never ticks
    them for you.
    """
    assignments, skipped, done = [], [], []
    for row in rows or []:
        if not isinstance(row, dict) or not row.get("id"):
            continue
        fresh, again = _int(row.get("waiting")), _int(row.get("resubmitted"))
        turned = row.get("turned_in")
        if row.get("graded") or fresh + again <= 0:
            had_work = _int(turned) > 0 if turned is not None else bool(row.get("has_submissions"))
            if had_work and not skip_reason(row):
                done.append({
                    "id": str(row["id"]), "name": row.get("name") or "",
                    "due_at": row.get("due_at"), "points_possible": row.get("points_possible"),
                    "fresh": 0, "resubmitted": 0,
                    "turned_in": None if turned is None else _int(turned),
                    "has_rubric": bool(row.get("has_rubric")),
                    "is_discussion": bool(row.get("is_discussion")),
                    "is_quiz": "online_quiz" in (row.get("submission_types") or []),
                    "published": row.get("published"),
                    "synced_at": row.get("synced_at"),
                })
            continue
        item = {
            "id": str(row["id"]), "name": row.get("name") or "",
            "due_at": row.get("due_at"), "points_possible": row.get("points_possible"),
            "fresh": fresh, "resubmitted": again,
            "turned_in": None if turned is None else max(_int(turned), fresh + again),
            "has_rubric": bool(row.get("has_rubric")),
            "is_discussion": bool(row.get("is_discussion")),
            "is_quiz": "online_quiz" in (row.get("submission_types") or []),
            "published": row.get("published"),
            "synced_at": row.get("synced_at"),
        }
        why = skip_reason(row)
        if why:
            skipped.append({**item, "skip": why})
        else:
            assignments.append(item)
    # Oldest due date first: that is the backlog. Undated work goes last.
    order = lambda a: (a["due_at"] is None, str(a["due_at"] or ""), a["name"].lower())  # noqa: E731
    assignments.sort(key=order)
    skipped.sort(key=order)
    done.sort(key=order)
    return {"assignments": assignments, "skipped": skipped, "done": done,
            "fresh": sum(a["fresh"] for a in assignments),
            "resubmitted": sum(a["resubmitted"] for a in assignments)}


def plan(app, course_id, log=None) -> dict:
    """Bring the course's grading status up to date, then plan. Reads only."""
    from ..hub.routes import check_course
    log = log or (lambda *_a, **_k: None)
    try:
        check_course(app, course_id, force=True, log=log)
        rows = app.assignments(course_id)
    except llm.NotLoggedIn:
        raise
    except Exception as exc:  # noqa: BLE001
        raise Refused(f"Could not read how grading stands in Canvas: {_first(exc)}") from exc
    out = plan_rows(rows)
    for row in out["assignments"] + out["done"]:
        row["notes"] = split_instructions(app.store.instructions(course_id, row["id"]))[0]
    batch = load(app.store, course_id)
    out["instructions"] = str(batch.get("instructions") or "")
    out["queue"] = summary(app, course_id)
    return out


# ------------------------------------------------------------------ targeting
def drafted_for_this_attempt(entry: dict | None, info: dict | None,
                             rubric=None, possible=None) -> bool:
    """True when the draft here already grades the work Canvas holds now.

    Such a student is reviewed as they stand, not graded again: grading
    again costs a model call and would replace a draft that may carry the
    instructor's own edits. A draft made before the latest hand-in, a score
    that only mirrors Canvas, a skip and a failure are all graded again.
    """
    entry, info = entry or {}, info or {}
    source = entry.get("source")
    if source not in ("claude", "human") or not curve.is_scored(entry):
        return False
    if source == "human" and gradesync.is_resubmission(info):
        # Canvas's score belongs to an earlier attempt. If what is here is
        # that same score, it is the earlier attempt's grade too.
        synced = entry.get("synced_score")
        if synced is not None and _same(synced, curve.final_total(entry, rubric or [], possible)):
            return False
    sent = _when(info.get("submitted_at"))
    if sent is None:
        return True
    keys = ("graded_at",) if source == "claude" else ("graded_at", "edited_at")
    stamps = [s for s in (_when(entry.get(k)) for k in keys) if s]
    return bool(stamps) and max(stamps) >= sent


def read_after_grading(adir: Path | None, uid: str, info: dict | None,
                       entry: dict | None) -> bool:
    """True when Claude's draft was made before the student's .blend was read.

    Grade all once skipped the Blender pass, so those drafts were graded from
    screenshots with every .blend reported as unreadable. Once the file has
    been read, the draft is out of date. A grade edited by hand is the
    instructor's and is never counted here.
    """
    entry, info = entry or {}, info or {}
    if adir is None or entry.get("source") != "claude":
        return False
    graded = _when(entry.get("graded_at"))
    if graded is None:
        return False
    for _part, path in blender.blend_parts(info):
        stats = blender.result_dir(Path(adir), uid, path.stem) / "stats.json"
        try:
            read_at = datetime.fromtimestamp(stats.stat().st_mtime).astimezone()
        except OSError:
            continue
        if read_at > graded:
            return True
    return False


def targets(extracted: dict, draft: dict, adir: Path | None = None) -> tuple[list[str], list[str]]:
    """(to grade, already drafted) among the submissions still open."""
    draft = draft if isinstance(draft, dict) else {}
    entries = draft.get("students") if isinstance(draft.get("students"), dict) else {}
    rubric, possible = draft.get("rubric") or [], draft.get("points_possible")
    grade, ready = [], []
    for info in gradesync.open_submissions(extracted or {}, entries, rubric, possible):
        uid = str(info.get("user_id") or "")
        if not uid:
            continue
        if (drafted_for_this_attempt(entries.get(uid), info, rubric, possible)
                and not read_after_grading(adir, uid, info, entries.get(uid))):
            ready.append(uid)
        else:
            grade.append(uid)
    return sorted(grade, key=_uid_key), sorted(ready, key=_uid_key)


def everyone_turned_in(extracted: dict) -> list[str]:
    """Regrade graded: every student who turned work in, graded or not."""
    uids = {str(i.get("user_id") or "") for i in gradesync.turned_in(extracted or {})}
    return sorted((u for u in uids if u), key=_uid_key)


def _uid_key(uid: str):
    return (0, int(uid)) if str(uid).isdigit() else (1, str(uid))


def _graded_since(entry: dict | None, since: datetime | None) -> bool:
    stamp = _when((entry or {}).get("graded_at"))
    return bool(stamp and (since is None or stamp >= since))


# ------------------------------------------------------------------ the sinks
class _Stage:
    """The job's sink, seen by one assignment's grading.

    grade_assignment counts its own students; the batch bar counts every
    student in the run. Stop and the live student rows pass straight through.
    """

    def __init__(self, sink, label: str, offset: int, total: int):
        self._sink, self._label = sink, label
        self._offset, self._total = offset, total

    @property
    def job_id(self):
        return getattr(self._sink, "job_id", None)

    @property
    def stopped(self) -> bool:
        return bool(getattr(self._sink, "stopped", False))

    def __call__(self, message: str, done: int | None = None,
                 total: int | None = None) -> None:
        line = f"{self._label}: {message}"
        if done is None:
            self._sink(line)
        else:
            self._sink(line, self._offset + max(0, min(int(done), int(total or done))),
                       self._total)

    def item(self, key: str, state: str, detail: str = "", finished: bool = False) -> None:
        item = getattr(self._sink, "item", None)
        if item:
            item(key, state, detail, finished)


def _quiet(sink, label: str):
    """A sync's own counts would fight the batch bar; its words still show."""
    def say(message: str, done: int | None = None, total: int | None = None) -> None:
        sink(f"{label}: {message}")
    return say


# --------------------------------------------------------------------- running
def run(app, course_id, assignment_ids, log=None, instructions=None,
        regrade: bool = False) -> dict:
    """Sync and grade the open work in each picked assignment. Stoppable.

    `regrade` (Regrade graded) grades everyone who turned work in, a grade
    already on Canvas or a draft here included. Missing work is still left
    alone: regrading is for work, not for zeros.

    Assignments the plan would skip are refused here as well, so a page
    cannot send one. An assignment that fails to sync or grade is named in
    the result and the rest carry on; a Claude login problem stops the run.

    `instructions`, when given, become each picked assignment's Grade all
    block before anything is graded (None leaves the blocks as they are).
    """
    log = log or (lambda *_a, **_k: None)
    stopped = lambda: bool(getattr(log, "stopped", False))  # noqa: E731
    store, cfg = app.store, app.cfg
    rows = {str(r.get("id")): r for r in (app.assignments(course_id) or [])
            if isinstance(r, dict) and r.get("id")}
    wanted, seen = [], set()
    for aid in assignment_ids or []:
        aid = str(aid)
        if aid in rows and aid not in seen and not skip_reason(rows[aid]):
            wanted.append(aid)
            seen.add(aid)
    if not wanted:
        raise Refused("None of the picked assignments can be graded here.")
    text = None if instructions is None else _clean(instructions)
    # The reading shown on the ask screen, from the cache; asked here only if
    # the page never got one. Before the queue file is loaded below, because
    # asking saves into that file.
    reading = read_instructions(app, course_id, text, log) if text else None

    started_at = _now()
    since = _when(started_at)
    batch = load(store, course_id)
    batch["started_at"] = started_at
    batch.pop("finished_at", None)
    batch["stopped"] = False
    batch["regrade"] = bool(regrade)
    if text is not None:
        batch["instructions"] = text
        batch["reading"] = reading
        if reading:
            log(reading.get("summary") or "")
        changed = set_run_instructions(app, course_id, wanted, text, reading)
        if changed:
            log(f"Instructions for this run {'added to' if text else 'taken out of'} "
                f"{len(changed)} assignment(s)")
    report: dict[str, dict] = {}

    def slot(aid: str) -> dict:
        row = rows[aid]
        prior = batch["assignments"].get(aid) or {}
        out = {"id": aid, "name": row.get("name") or prior.get("name") or aid,
               "due_at": row.get("due_at"),
               "students": list(prior.get("students") or []),
               "graded": [], "ready": [], "not_reached": [], "error": None,
               "blender": None,
               "run_at": started_at}
        batch["assignments"][aid] = out
        if aid not in batch["order"]:
            batch["order"].append(aid)
        report[aid] = out
        return out

    def keep(slot_: dict, uids) -> None:
        have = slot_["students"]
        for uid in uids:
            if uid not in have:
                have.append(uid)

    # 1. Sync, one assignment at a time. The bar counts assignments here.
    synced: list[str] = []
    for index, aid in enumerate(wanted):
        if stopped():
            break
        name = rows[aid].get("name") or aid
        log(f"Syncing {name} ({index + 1} of {len(wanted)})", index, len(wanted))
        slot_ = slot(aid)
        remembered = (store.draft(course_id, aid) or {}).get("large_downloads")
        # Nobody is here to answer "download 3 GB?", so the files over the
        # limit wait (videos, almost always). Re-sync on the assignment asks.
        large = remembered if remembered in ("all", "skip") else "skip"
        try:
            out = grader.sync_assignment(cfg, app.client, store, course_id, aid,
                                         _quiet(log, name), me_id=app.me_id, large=large)
        except llm.NotLoggedIn:
            raise
        except Exception as exc:  # noqa: BLE001  one assignment must not sink the rest
            slot_["error"] = f"Could not sync: {_first(exc)}"
            log(f"{name}: {slot_['error']}")
            continue
        if isinstance(out, dict) and out.get("download_check"):
            slot_["error"] = "Could not sync: the download needs an answer. Open the assignment and sync it there."
            continue
        synced.append(aid)

    if stopped():
        batch["stopped"] = True
        batch["finished_at"] = _now()
        save(store, course_id, batch)
        raise grader.JobStopped("Stopped before grading began. Nothing was graded.")

    # Take in the other computer's drafts before deciding who to grade, so a
    # student it already graded is reviewed here rather than graded twice.
    for aid in synced:
        did = _line_up(app, course_id, aid, log)
        report[aid]["carry"] = did
        if did == "picked_up":
            log(f"{report[aid]['name']}: picked up the other computer's grading first")
        elif did == "diverged":
            log(f"{report[aid]['name']}: this computer and the other both have unsent "
                "grading; open the assignment to choose which to keep")

    # 2. The .blend files, read the way the Blender pass button reads them,
    # for everyone still open. Without this every .blend reached the grader
    # as "could not be converted" and was judged from screenshots.
    for aid in synced:
        if stopped():
            break
        _blender_pass(app, course_id, report[aid], log, everyone=regrade)

    # 3. Who is still open in each, and who is already drafted.
    work: list[tuple[str, list[str]]] = []
    for aid in synced:
        slot_ = report[aid]
        if regrade:
            grade, ready = everyone_turned_in(store.extracted(course_id, aid)), []
        else:
            grade, ready = targets(store.extracted(course_id, aid), store.draft(course_id, aid),
                                   store.assignment_dir(course_id, aid))
        slot_["ready"] = ready
        keep(slot_, ready)
        if grade:
            work.append((aid, grade))
    total = sum(len(g) for _, g in work)
    save(store, course_id, batch)

    # 4. Grade. The bar counts students across the whole run now.
    halted = False
    if total:
        log(f"Grading {total} submission(s) across {len(work)} assignment(s)", 0, total)
        policy = app.course_late_policy(course_id)
        offset = 0
        for aid, grade in work:
            slot_ = report[aid]
            name = slot_["name"]
            if stopped():
                halted = True
                slot_["not_reached"] = list(grade)
                continue
            stage = _Stage(log, name, offset, total)
            try:
                grader.grade_assignment(cfg, store, course_id, aid, only=list(grade),
                                        progress=stage, late_policy=policy,
                                        addressed=False)
            except grader.JobStopped:
                halted = True
            except llm.NotLoggedIn:
                _settle(store, course_id, slot_, grade, since)
                batch["finished_at"] = _now()
                save(store, course_id, batch)
                raise
            except Exception as exc:  # noqa: BLE001
                slot_["error"] = f"Could not grade: {_first(exc)}"
                log(f"{name}: {slot_['error']}")
            _settle(store, course_id, slot_, grade, since)
            offset += len(grade)
            save(store, course_id, batch)

    # Send what this run made, and the queue, for the other computer.
    for aid, slot_ in report.items():
        if slot_.get("graded") and slot_.get("carry") != "diverged":
            slot_["carry"] = _send_after(app, course_id, aid, log)
    batch["finished_at"] = _now()
    batch["stopped"] = halted
    save(store, course_id, batch)
    carried = push_queue(app, course_id)
    if carried.get("did") == "error":
        log(f"The queue could not be sent to Canvas for your other computer: {carried['error']}")
    result = {"assignments": [report[a] for a in wanted if a in report],
              "graded": sum(len(s["graded"]) for s in report.values()),
              "ready": sum(len(s["ready"]) for s in report.values()),
              "not_reached": sum(len(s["not_reached"]) for s in report.values()),
              "failed": [s["name"] for s in report.values() if s.get("error")]}
    if halted:
        raise grader.JobStopped(
            f"Stopped. {result['graded']} submission(s) were graded before the stop "
            "and are in the review queue; nobody else was changed.")
    log(f"Done: {result['graded']} graded, {result['ready']} already drafted, "
        "all waiting for your review", total or 1, total or 1)
    return result


def _blender_pass(app, course_id, slot_: dict, log, everyone: bool = False) -> None:
    """Read the open students' .blend files (everyone's who turned work in,
    for Regrade graded). Files already read and unchanged are reused, so this
    costs time only on new ones. What happened goes on the slot for the queue
    to show."""
    store, aid, name = app.store, slot_["id"], slot_["name"]
    extracted = store.extracted(course_id, aid) or {}
    draft = store.draft(course_id, aid) or {}
    entries = draft.get("students") or {}
    rubric, possible = draft.get("rubric") or [], draft.get("points_possible")
    open_ = (gradesync.turned_in(extracted) if everyone
             else gradesync.open_submissions(extracted, entries, rubric, possible))
    uids = [str(i.get("user_id")) for i in open_ if any(blender.blend_parts(i))]
    if not uids:
        return
    try:
        blender.find_blender(getattr(app.cfg, "blender_path", "") or "")
    except blender.BlenderError:
        slot_["blender"] = {"missing": True, "students": len(uids)}
        log(f"{name}: Blender is not on this computer, so {len(uids)} .blend "
            "submission(s) will be graded from their screenshots only")
        return
    log(f"{name}: reading {len(uids)} student(s)' .blend files with Blender")
    try:
        out = blender.process_assignment(app.cfg, store, course_id, aid, only=uids,
                                         progress=_quiet(log, name))
    except Exception as exc:  # noqa: BLE001  grading still goes ahead
        slot_["blender"] = {"error": _first(exc), "students": len(uids)}
        log(f"{name}: the Blender pass failed: {_first(exc)}")
        return
    slot_["blender"] = {"students": len(uids), "failed": int((out or {}).get("failed") or 0)}


def _settle(store, course_id, slot_: dict, grade: list[str], since) -> None:
    """Which of `grade` this run actually wrote, and which it never reached."""
    entries = (store.draft(course_id, slot_["id"]) or {}).get("students") or {}
    done = [uid for uid in grade if _graded_since(entries.get(uid), since)]
    slot_["graded"] = done
    slot_["not_reached"] = [uid for uid in grade if uid not in done]
    for uid in done:
        if uid not in slot_["students"]:
            slot_["students"].append(uid)


# -------------------------------------------------------------------- the queue
def _rubric(draft: dict, assignment: dict) -> list[dict]:
    rubric = draft.get("rubric") or grader._rubric_of(assignment or {})  # noqa: SLF001
    return [{"id": str(c.get("id")), "label": c.get("label") or c.get("description") or "",
             "points": c.get("points"), "locked": bool(c.get("locked"))}
            for c in rubric if isinstance(c, dict) and c.get("id") is not None]


def row_for(uid: str, entry: dict | None, info: dict | None, draft: dict) -> dict:
    """One student's line in the queue, read from the assignment's draft."""
    entry, info = entry or {}, info or {}
    rubric = draft.get("rubric") or []
    possible = draft.get("points_possible")
    scored = curve.is_scored(entry)
    final = curve.final_total(entry, rubric, possible) if scored else None
    earned = curve.earned_total(entry, rubric) if scored else None
    on_canvas = bool(scored and entry.get("synced_score") is not None
                     and _same(entry.get("synced_score"), final))
    held = grader.overlap_held(draft, uid)
    flagged = bool(quizgrade.hold_for_review(entry, info) or held)
    if entry.get("source") == "error":
        state = "failed"
    elif on_canvas:
        state = "on_canvas"
    elif not scored:
        state = "no_score"
    elif entry.get("human_ok"):
        state = "approved"
    else:
        state = "review"
    late = entry.get("late_penalty") or {}
    return {
        "user_id": uid,
        "name": info.get("name") or entry.get("name") or uid,
        "state": state,
        "source": entry.get("source"),
        "score": final, "earned": earned, "possible": possible,
        "scores": {str(k): v for k, v in (entry.get("scores") or {}).items()},
        "rationales": entry.get("rationales") or {},
        "comment": entry.get("comment") or "",
        "post_comment": bool(entry.get("post_comment")),
        "flagged": flagged,
        "why": (entry.get("needs_human_reason") or "") if entry.get("needs_human") else "",
        "overlap_with": [m.get("with_name") or "" for m in held],
        "flags": [str(f) for f in (entry.get("flags") or []) if f],
        "confidence": entry.get("confidence"),
        "unscored_reason": entry.get("unscored_reason") or "",
        "human_ok": bool(entry.get("human_ok")),
        "reviewed_at": entry.get("reviewed_at"),
        "late": bool(info.get("late")),
        "late_note": (late.get("summary") or "") if late.get("applied") or late.get("waived") else "",
        "late_points": late.get("points") if late.get("applied") else None,
        "curved": bool(entry.get("curve")),
        # Canvas still holds the score of an earlier attempt.
        "resubmitted": gradesync.is_resubmission(info),
        "submitted_at": info.get("submitted_at"),
        "graded_at": entry.get("graded_at"),
        "cost_usd": entry.get("cost_usd"),
        "conflict": bool(entry.get("conflict")),
        # Work posted in the comment box: a tag, and the outside links to open.
        "by_comment": bool(info.get("comment_work")),
        "comment_links": [u for w in info.get("comment_work") or [] for u in w.get("links") or []],
    }


def queue(app, course_id) -> dict:
    """Everything the review screen draws."""
    store = app.store
    batch = load(store, course_id)
    # Canvas's "Last, First", so a surname of two words sorts by its first.
    sortable = {str(s.get("id")): s.get("sortable_name") or ""
                for s in (store.students(course_id) or []) if isinstance(s, dict)}
    out = []
    for aid in batch["order"]:
        slot_ = batch["assignments"].get(aid)
        if not isinstance(slot_, dict):
            continue
        draft = store.draft(course_id, aid) or {}
        extracted = store.extracted(course_id, aid) or {}
        entries = draft.get("students") or {}
        rows = [row_for(str(uid), entries.get(str(uid)), extracted.get(str(uid)), draft)
                for uid in slot_.get("students") or []]
        for row in rows:
            row["sortable_name"] = sortable.get(row["user_id"], "")
        rows.sort(key=_by_surname)
        out.append({
            "id": str(aid), "name": slot_.get("name") or draft.get("assignment_name") or aid,
            "due_at": slot_.get("due_at"),
            "points_possible": draft.get("points_possible"),
            "rubric": _rubric(draft, store.assignment(course_id, aid)),
            "students": rows,
            "error": slot_.get("error"),
            "blender": slot_.get("blender") if isinstance(slot_.get("blender"), dict) else None,
            "carry": slot_.get("carry"),
            "not_reached": len(slot_.get("not_reached") or []),
            "run_at": slot_.get("run_at"),
        })
    return {"course_id": str(course_id), "started_at": batch.get("started_at"),
            "finished_at": batch.get("finished_at"), "stopped": bool(batch.get("stopped")),
            "instructions": str(batch.get("instructions") or ""),
            "reading": batch.get("reading") if isinstance(batch.get("reading"), dict) else None,
            "assignments": out, "counts": _counts(out)}


def _by_surname(row: dict):
    """Last name, then first. Canvas's sortable name when there is one."""
    sortable = str(row.get("sortable_name") or "")
    if "," in sortable:
        last, first = (part.strip().lower() for part in sortable.split(",", 1))
        return (last, first)
    words = str(row.get("name") or "").split()
    return (words[-1].lower() if words else "", " ".join(words).lower())


def _counts(assignments: list[dict]) -> dict:
    counts = {"review": 0, "approved": 0, "on_canvas": 0, "no_score": 0, "failed": 0,
              "flagged": 0, "total": 0, "not_reached": 0, "cost_usd": 0.0}
    for a in assignments:
        counts["not_reached"] += _int(a.get("not_reached"))
        for row in a.get("students") or []:
            counts["total"] += 1
            counts[row["state"]] = counts.get(row["state"], 0) + 1
            if row.get("flagged") and row["state"] in ("review", "approved"):
                counts["flagged"] += 1
            try:
                counts["cost_usd"] += float(row.get("cost_usd") or 0)
            except (TypeError, ValueError):
                pass
    counts["cost_usd"] = round(counts["cost_usd"], 2)
    return counts


def summary(app, course_id) -> dict | None:
    """The queue's counts alone, for the Grade page's button. None if empty."""
    if not path(app.store, course_id).is_file():
        return None
    q = queue(app, course_id)
    return {"counts": q["counts"], "started_at": q["started_at"],
            "finished_at": q["finished_at"]} if q["assignments"] else None


def _same_grade(row: dict, seen: dict) -> bool:
    a, b = row.get("score"), seen.get("score")
    if (a is None) != (b is None):
        return False
    if a is not None:
        try:
            if abs(float(a) - float(b)) >= 0.005:
                return False
        except (TypeError, ValueError):
            return False
    return str(row.get("comment") or "") == str(seen.get("comment") or "")


def approve(app, course_id, items: list[dict], reviewed: bool = True) -> dict:
    """The roster's "Mark reviewed", across assignments."""
    out = {"marked": 0, "no_score": 0, "changed": []}
    now = {}
    if reviewed and any(isinstance(i, dict) and i.get("seen") for i in items or []):
        now = {(str(a["id"]), str(r["user_id"])): r
               for a in queue(app, course_id)["assignments"]
               for r in a.get("students") or []}
    for item in items or []:
        if not isinstance(item, dict):
            continue
        aid = str(item.get("assignment_id") or "")
        uids = [str(u) for u in (item.get("user_ids") or []) if str(u)]
        # What the page was showing when it was approved. A grade redone since
        # (a second computer, a rerun) is one nobody has read.
        seen = item.get("seen") if reviewed else None
        for uid in list(uids) if isinstance(seen, dict) else []:
            row, was = now.get((aid, uid)), seen.get(uid)
            if row and isinstance(was, dict) and not _same_grade(row, was):
                uids.remove(uid)
                out["changed"].append({"assignment_id": aid, "user_id": uid,
                                       "name": row.get("name") or uid})
        if not aid or not uids:
            continue
        r = app.mark_reviewed(course_id, aid, uids, reviewed)
        out["marked"] += len(r.get("marked") or [])
        out["no_score"] += len(r.get("no_score") or [])
    return out


# ----------------------------------------------------------------------- pushing
def approved_scope(store, course_id) -> dict[str, list[str]]:
    """Approved, scored and not yet on Canvas, per assignment. Worked out
    here, never taken from the page, so a push cannot reach past the review."""
    batch = load(store, course_id)
    scope: dict[str, list[str]] = {}
    for aid in batch["order"]:
        slot_ = batch["assignments"].get(aid) or {}
        draft = store.draft(course_id, aid) or {}
        entries = draft.get("students") or {}
        extracted = store.extracted(course_id, aid) or {}
        uids = []
        for uid in slot_.get("students") or []:
            row = row_for(str(uid), entries.get(str(uid)), extracted.get(str(uid)), draft)
            if row["state"] == "approved":
                uids.append(str(uid))
        if uids:
            scope[str(aid)] = uids
    return scope


def push_all(app, course_id, dry_run: bool = True, comment_mode: str = "selected",
             justifications: bool = False, confirm_token: str | None = None,
             log=None) -> dict:
    """Push every approved grade in the queue, asking once.

    The plan is each assignment's own dry run. The confirmation is bound to
    all of them together; each assignment's push then checks its own part
    against what was confirmed and refuses if it moved.
    """
    log = log or (lambda *_a, **_k: None)
    quiet = lambda *_a, **_k: None  # noqa: E731
    mode = comment_mode if comment_mode in ("none", "selected", "all") else "selected"
    justifications = bool(justifications)
    scope = approved_scope(app.store, course_id)
    listed = load(app.store, course_id)["assignments"]
    names = {aid: (listed.get(aid) or {}).get("name") or aid for aid in scope}
    plans: dict[str, dict] = {}
    for aid, uids in scope.items():
        plans[aid] = app.push(course_id, aid, dry_run=True, only=uids, log=quiet,
                              comment_mode=mode, justifications=justifications)

    def shaped(aid: str, plan_: dict) -> dict:
        return {"id": aid, "name": names.get(aid, aid),
                "would_post": plan_.get("would_post") or [],
                "skipped": plan_.get("skipped") or [],
                "unchanged": plan_.get("unchanged") or [],
                "rubric_note": plan_.get("rubric_note") or "",
                "late_note": plan_.get("late_note") or ""}

    n_write = sum(len(p.get("would_post") or []) for p in plans.values())
    if dry_run:
        return {"dry_run": True, "comment_mode": mode, "justifications": justifications,
                "assignments": [shaped(aid, p) for aid, p in plans.items()],
                "would_post": n_write,
                "comments_n": sum(1 for p in plans.values()
                                  for i in p.get("would_post") or [] if i.get("comment"))}

    payloads = {aid: app.push_payload(course_id, aid, p.get("would_post") or [], mode,
                                      justifications, False)
                for aid, p in plans.items() if p.get("would_post")}
    if not payloads:
        raise Refused("Nothing approved is waiting to go to Canvas.")
    app._gate("push-all",  # noqa: SLF001  the same gate every write goes through
              {"course_id": str(course_id), "assignments": payloads},
              f"Write {n_write} grade(s) across {len(payloads)} assignment(s) to "
              "Canvas. Students will be able to see them, and any hold on new grades "
              "for these assignments is turned off.",
              confirm_token, what="posting grades")

    done = []
    for index, aid in enumerate(payloads, start=1):
        name = names.get(aid, aid)
        log(f"Pushing {name} ({index} of {len(payloads)})", index - 1, len(payloads))
        try:
            r = app.push(course_id, aid, dry_run=False, only=scope[aid],
                         log=lambda m, *_a, _n=name: log(f"{_n}: {m}"),
                         comment_mode=mode, justifications=justifications,
                         preapproved=payloads[aid])
            done.append({"id": aid, "name": name, "posted": len(r.get("posted") or []),
                         "failed": [{"name": f.get("name"), "error": str(f.get("error"))[:200]}
                                    for f in r.get("failed") or []],
                         "error": None})
        except Exception as exc:  # noqa: BLE001  the next assignment still goes
            done.append({"id": aid, "name": name, "posted": 0, "failed": [],
                         "error": _first(exc)})
    log("Done", len(payloads), len(payloads))
    return {"dry_run": False, "assignments": done,
            "posted": sum(d["posted"] for d in done),
            "failed": sum(len(d["failed"]) for d in done) + sum(1 for d in done if d["error"])}
