"""Keep the local draft and the Canvas gradebook in step without losing work.

Two machines, one gradebook. A grade pushed from the home PC should be waiting
on the work PC the next time it looks, and a grade half-finished on the work PC
must never be overwritten by that look. So every entry remembers the score Canvas
held the last time this machine and Canvas agreed (``synced_score``), and a pull
is a three-way compare against that baseline:

    local == canvas                    in step: refresh the baseline
    local == baseline, canvas moved    the other machine graded it: take Canvas
    canvas == baseline, local moved    unpushed work here: keep it, say nothing
    both moved, or no baseline yet     conflict: record both sides, change nothing

Comparing against a baseline rather than against clocks means two machines with
drifting clocks, or a grade typed straight into the Canvas gradebook, still
resolve correctly. Nothing in this module writes to Canvas; the only writes are
to draft.json and extracted.json.
"""
from __future__ import annotations

import re
from datetime import datetime

from . import curve, quizgrade
from .canvas import CanvasClient
from .config import Config
from .store import Store

# Local entries that carry no decision anyone would mind losing: a placeholder
# for a missing submission, or a failed grading run.
_PLACEHOLDER_SOURCES = ("auto-skip", "no-submission", "error")


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _same(a, b) -> bool:
    if a is None or b is None:
        return False
    return abs(float(a) - float(b)) < 0.005


# ------------------------------------------------------------------ reading
def canvas_grade_fields(sub: dict, me_id: str | int | None) -> dict:
    """The gradebook-side facts about one submission row, as stored on the
    extracted entry. `posted_at` is Canvas's own word for "visible to the
    student"; null with a score present means the grade is there but hidden.
    `grade_matches_current_submission` turns false when the student hands in
    again after being graded: the score is for an older attempt."""
    rubric: dict[str, float] = {}
    for cid, cell in (sub.get("rubric_assessment") or {}).items():
        if isinstance(cell, dict) and cell.get("points") is not None:
            rubric[str(cid)] = float(cell["points"])
    comment = ""
    if me_id is not None:
        mine = [c for c in (sub.get("submission_comments") or [])
                if str(c.get("author_id") or "") == str(me_id)
                and str(c.get("comment") or "").strip()]
        mine.sort(key=lambda c: c.get("created_at") or "")
        if mine:
            comment = str(mine[-1]["comment"]).strip()
    # Canvas's automatic late policy takes its cut off the score it shows and
    # keeps the grade that was entered beside it. The entered grade is the one
    # this side compares with: comparing the cut one read Canvas's deduction
    # as another machine regrading, and copied it over the instructor's grade.
    entered = sub.get("entered_score")
    return {
        "canvas_score": entered if entered is not None else sub.get("score"),
        "canvas_shown_score": sub.get("score"),
        "canvas_points_deducted": sub.get("points_deducted") or 0,
        "canvas_late_status": sub.get("late_policy_status"),
        "canvas_state": sub.get("workflow_state"),
        "canvas_graded_at": sub.get("graded_at"),
        "canvas_posted_at": sub.get("posted_at"),
        "canvas_grade_matches": sub.get("grade_matches_current_submission"),
        "canvas_grader_id": sub.get("grader_id"),
        "excused": bool(sub.get("excused")),
        "canvas_rubric": rubric,
        "canvas_comment": comment,
    }


# ------------------------------------------------------------------ merging
def _adopted(existing: dict | None, uid: str, info: dict, rubric: list[dict]) -> dict:
    """A draft entry built from what Canvas holds.

    The rubric breakdown comes along when Canvas has one that adds up to the
    score. A total typed straight into the gradebook has no breakdown, and
    inventing one would be worse than admitting it: such an entry is marked
    ``total_only`` and its total is trusted as-is until a slider is moved.
    """
    total = round(float(info["canvas_score"]), 2)
    ids = {str(c.get("id")) for c in rubric}
    cells = info.get("canvas_rubric") or {}
    scores = ({cid: pts for cid, pts in cells.items() if cid in ids} if ids else dict(cells))
    total_only = not scores or not _same(sum(scores.values()), total)
    if total_only:
        scores = {}
    now = _now()
    entry = {
        "user_id": uid,
        "source": "canvas",
        "scores": scores,
        "total": total,
        "total_only": total_only,
        "comment": info.get("canvas_comment") or "",
        "rationales": {},
        "flags": [],
        "needs_human": False,
        "needs_human_reason": "",
        "adopted_at": now,
        "canvas_graded_at": info.get("canvas_graded_at"),
        # This is the score Canvas holds and this machine now agrees with.
        "synced_score": total,
        "synced_at": now,
    }
    if existing:
        # Claude's draft stays visible underneath ("Claude proposed 34") even
        # though the instructor's own grade from the other machine now stands.
        for key in ("ai", "model", "cost_usd", "rationales"):
            if existing.get(key) is not None:
                entry[key] = existing[key]
        # Words typed here and never sent are not in Canvas's copy.
        typed = (existing.get("comment") or "").strip()
        if (typed and existing.get("comment_by") == "human"
                and typed != (existing.get("pushed_comment") or "").strip()):
            for key in ("comment", "comment_by", "post_comment"):
                if existing.get(key) is not None:
                    entry[key] = existing[key]
    return entry


def merge_canvas_grades(store: Store, course_id, assignment_id,
                        extracted: dict) -> dict:
    """Fold the Canvas grades in `extracted` into the draft. See module doc."""
    with store.lock:
        draft = store.draft(course_id, assignment_id)
        rubric = draft.get("rubric") or []
        possible = draft.get("points_possible")
        entries = draft.setdefault("students", {})
        out = {"adopted": [], "in_sync": [], "kept": [], "conflicts": [], "cleared": [],
               "unsubmitted": []}
        now = _now()

        for uid, info in extracted.items():
            uid = str(uid)
            cscore = info.get("canvas_score")
            local = entries.get(uid)

            if cscore is None:
                # Canvas holds nothing for this student. A conflict recorded
                # against a score that has since been removed is moot.
                if local and local.pop("conflict", None) is not None:
                    out["cleared"].append(uid)
                continue

            placeholder = (local is None or local.get("total") is None
                           or local.get("source") in _PLACEHOLDER_SOURCES)

            if placeholder and info.get("status") == "unsubmitted":
                # Canvas holds a score for a student who turned nothing in:
                # almost always the missing-submission policy's zero. This
                # tool keeps non-submissions out of averages unless asked
                # (see README), so the score is shown beside the student but
                # not adopted as a grade. A zero the instructor sets by hand
                # here is a scored entry and takes the normal path below.
                out["unsubmitted"].append(uid)
                continue

            if placeholder and info.get("quiz_needs_written"):
                # Canvas scored the multiple choice and left the essay open.
                # Adopting that partial score would look like the test was
                # finished, and the written answer would never be graded.
                out.setdefault("quiz_open", []).append(uid)
                continue

            if placeholder:
                entries[uid] = _adopted(local, uid, info, rubric)
                out["adopted"].append(uid)
                continue

            lfinal = curve.final_total(local, rubric, possible)
            if _same(lfinal, cscore):
                local["synced_score"] = round(float(cscore), 2)
                local["synced_at"] = info.get("canvas_graded_at") or now
                local.pop("conflict", None)
                out["in_sync"].append(uid)
                continue

            if automatic_part_only(info):
                # Canvas marked the multiple choice and is waiting on the
                # written answers. Nobody gave that score, so it cannot
                # disagree with the grade here: the grade here is unpushed
                # work, and the next push finishes the quiz on Canvas.
                local.pop("conflict", None)
                out.setdefault("quiz_open", []).append(uid)
                out["kept"].append(uid)
                continue

            base = local.get("synced_score")
            local_moved = base is None or not _same(lfinal, base)
            canvas_moved = base is None or not _same(cscore, base)
            if canvas_moved and not local_moved:
                entries[uid] = _adopted(local, uid, info, rubric)
                out["adopted"].append(uid)
            elif local_moved and not canvas_moved:
                local.pop("conflict", None)
                out["kept"].append(uid)
            else:
                local["conflict"] = {
                    "canvas_score": cscore,
                    "canvas_rubric": info.get("canvas_rubric") or {},
                    "canvas_comment": info.get("canvas_comment") or "",
                    "canvas_graded_at": info.get("canvas_graded_at"),
                    "canvas_posted_at": info.get("canvas_posted_at"),
                    "local_score": lfinal,
                    "seen_at": now,
                }
                out["conflicts"].append(uid)

        draft["pulled_at"] = now
        store.save_draft(course_id, assignment_id, draft)
        return out


def resolve_conflicts(store: Store, course_id, assignment_id,
                      user_ids: list[str], choice: str) -> dict:
    """Settle recorded conflicts one way or the other.

    ``canvas``  the other side wins: the entry is rebuilt from what Canvas holds.
    ``mine``    this side wins: the local score stays, and Canvas's score becomes
                the acknowledged baseline, so the next pull is quiet and the next
                push overwrites it on purpose.
    """
    if choice not in ("canvas", "mine"):
        raise ValueError("choice must be 'canvas' or 'mine'")
    with store.lock:
        draft = store.draft(course_id, assignment_id)
        rubric = draft.get("rubric") or []
        entries = draft.setdefault("students", {})
        settled, untouched = [], []
        for uid in user_ids:
            uid = str(uid)
            local = entries.get(uid)
            conflict = (local or {}).get("conflict")
            if not conflict:
                untouched.append(uid)
                continue
            if choice == "canvas":
                entries[uid] = _adopted(local, uid, conflict, rubric)
            else:
                local["synced_score"] = round(float(conflict["canvas_score"]), 2)
                local["synced_at"] = _now()
                local.pop("conflict", None)
            settled.append(uid)
        store.save_draft(course_id, assignment_id, draft)
        return {"ok": True, "choice": choice, "settled": settled, "untouched": untouched}


# ------------------------------------------------------------------ pulling
def posting_state(extracted: dict) -> dict:
    """Who has a grade in Canvas, and who can already see it.

    ``live`` is the count the page shows. ``hidden`` is only the leftover
    from an older hold; new grades are posted so students can see them.
    """
    hidden, live = [], []
    for uid, info in extracted.items():
        if not isinstance(info, dict) or info.get("canvas_score") is None:
            continue
        (live if info.get("canvas_posted_at") else hidden).append(str(uid))
    return {"hidden": hidden, "live": live}


def automatic_part_only(info: dict) -> bool:
    """True when the score Canvas holds is only a quiz's automatic part.

    The written answers are still open there and the score is exactly what
    Canvas marked on its own. A total that differs from the automatic part was
    entered by someone (another machine's push leaves the pending flag behind),
    so it is a grade and is compared like one. A scan from before the automatic
    part was recorded cannot tell the two apart and is compared too.
    """
    if not info.get("quiz_needs_written"):
        return False
    return _same(info.get("canvas_score"), info.get("quiz_auto_score"))


def _quiz_still_open(info: dict) -> bool:
    quiz = info.get("quiz") or {}
    return bool(info.get("quiz_needs_written")
                or info.get("status") == "pending_review"
                or info.get("canvas_state") == "pending_review"
                or quiz.get("workflow") == "pending_review")


def whole_grade_posted(info: dict, entry: dict | None = None,
                       rubric: list | None = None, possible=None) -> bool:
    """True when the score students can see is the finished grade.

    Posting the total through the gradebook does not clear a quiz's
    "pending review" flag. The flag only means the essays were not marked
    inside the quiz. If Canvas is showing the same total held here, or a
    total other than the automatic part, the assignment grade is posted.
    """
    score = info.get("canvas_score")
    if score is None or not info.get("canvas_posted_at"):
        return False
    if entry and curve.is_scored(entry):
        held = entry.get("final_total")
        if held is None:
            held = curve.final_total(entry, rubric or [], possible)
        return _same(held, score)
    if _quiz_still_open(info):
        auto = info.get("quiz_auto_score")
        return auto is not None and not _same(score, auto)
    return True


def assignment_is_graded(needs_grading, extracted, has_submissions=False,
                         students=None, rubric=None, possible=None,
                         graded_submissions_exist=False) -> bool:
    """True when every turned-in submission has a finished posted grade.

    A score on the automatic questions is not enough: a quiz still in
    pending review is not graded until the posted total is the whole grade.
    An assignment nobody has turned in is not graded either. Canvas's
    needs-grading count stays up after a gradebook post, so it is not the
    only signal.
    """
    submitted = turned_in(extracted)
    if not submitted:
        try:
            if int(needs_grading or 0) > 0:
                return False
        except (TypeError, ValueError):
            return False
        # Publisher quizzes are graded in an outside tool. Canvas records the
        # scores and sets graded_submissions_exist, but leaves
        # has_submitted_submissions false, so a list refresh never looked graded
        # until the assignment was opened and resynced.
        return bool(has_submissions or graded_submissions_exist)
    return waiting_count(extracted, students, rubric, possible) == 0


def turned_in(extracted) -> list[dict]:
    people = [s for s in (extracted or {}).values() if isinstance(s, dict)]
    return [s for s in people if str(s.get("status") or "") not in ("", "unsubmitted")]


def student_still_open(info: dict, entry: dict | None = None,
                       rubric: list | None = None, possible=None) -> bool:
    """True when this one turned-in submission still needs a grade.

    A score that is there but not yet posted is not open: it is graded and
    waiting on the post. A quiz with its written answers unmarked, or a
    submission with no score at all, is. So is a resubmission (see
    is_resubmission): Canvas counts the new attempt as waiting until it is
    graded. Written answers scored on this computer but not pushed are open
    too: Canvas still holds only the automatic part.
    """
    if info.get("excused"):
        return False
    if is_resubmission(info):
        return True
    recorded = (quizgrade.written_scores_recorded(entry, info)
                and info.get("canvas_score") is not None
                and not quizgrade.hold_for_review(entry, info)
                and not automatic_part_only(info))
    if whole_grade_posted(info, entry, rubric, possible) or recorded:
        return False
    return _quiz_still_open(info) or info.get("canvas_score") is None


# ------------------------------------------------- work turned in as a comment
# Some students paste a link, or attach the file, in the comment box on the
# submission instead of submitting. Canvas does not count that as a hand-in, so
# they read as missing. The instructor asked for that work to be graded.
_URL = re.compile(r"https?://[^\s<>\"'\)\]]+", re.I)


def comment_work(sub: dict | None) -> list[dict]:
    """The student's own submission comments that carry work: a link, or a
    file attached to the comment. A comment with words only ("sorry it is
    late") is not work, and neither is anything the instructor wrote."""
    if not isinstance(sub, dict):
        return []
    uid = str(sub.get("user_id") or "")
    out = []
    for c in sub.get("submission_comments") or []:
        if not isinstance(c, dict) or not uid or str(c.get("author_id") or "") != uid:
            continue
        text = str(c.get("comment") or "")
        links = [u.rstrip(".,;:!?") for u in _URL.findall(text)]
        files = [a for a in (c.get("attachments") or []) if isinstance(a, dict) and a.get("url")]
        if links or files:
            out.append({"at": c.get("created_at"), "text": text, "links": links,
                        "attachments": files})
    return out


def handed_in_at(sub: dict | None):
    """When the work came in: the submission, or else the first comment that
    carried work."""
    if not isinstance(sub, dict):
        return None
    if sub.get("submitted_at"):
        return sub["submitted_at"]
    stamps = sorted(str(w["at"]) for w in comment_work(sub) if w.get("at"))
    return stamps[0] if stamps else None


def comment_work_at(sub: dict | None):
    """The latest comment that carried work, or None."""
    stamps = sorted(str(w["at"]) for w in comment_work(sub) if w.get("at"))
    return stamps[-1] if stamps else None


def is_resubmission(info: dict) -> bool:
    """True when the score Canvas holds was given to an earlier attempt.

    The student handed in again after being graded, often over a placeholder
    zero. Canvas says so with grade_matches_current_submission. A row read
    before that field was kept here falls back on the dates: back in the
    "submitted" state with a submit time after the grade.

    Work posted in a comment after the grade counts too: Canvas has no
    attempt for it, so the grade it holds (usually the missing-work zero) is
    for nothing the student turned in.
    """
    if not isinstance(info, dict) or info.get("canvas_score") is None:
        return False
    later = info.get("comment_work_at")
    if later:
        graded = info.get("canvas_graded_at")
        if not graded or str(later) > str(graded):
            return True
    match = info.get("canvas_grade_matches")
    if match is not None:
        return match is False
    graded, sent = info.get("canvas_graded_at"), info.get("submitted_at")
    return (info.get("canvas_state") == "submitted"
            and bool(graded and sent) and str(sent) > str(graded))


def waiting_count(extracted, students=None, rubric=None, possible=None) -> int:
    """How many turned-in submissions still need a grade, by the rule above."""
    return len(open_submissions(extracted, students, rubric, possible))


def open_submissions(extracted, students=None, rubric=None, possible=None) -> list[dict]:
    """The turned-in submissions that still need a grade, resubmissions included."""
    entries = students or {}
    return [info for info in turned_in(extracted)
            if student_still_open(info, entries.get(str(info.get("user_id") or "")),
                                  rubric, possible)]


def handed_in_since(sub: dict, info: dict) -> bool:
    """True when Canvas has work newer than the copy read here.

    A pull refreshes the gradebook side only, so without this a resubmission
    showed as waiting while the text on this computer was still the old one,
    and Auto-grade graded that."""
    sent = str(sub.get("submitted_at") or "")
    if sent and sent > str((info.get("submitted_at") if not info.get("by_comment") else "") or ""):
        return True
    return str(comment_work_at(sub) or "") > str(info.get("comment_work_at") or "")


def needs_sync(extracted) -> list[str]:
    """The students whose work here is older than what Canvas holds."""
    return [str(uid) for uid, info in (extracted or {}).items()
            if isinstance(info, dict) and info.get("needs_sync")]


def _moment(value) -> datetime | None:
    """Canvas writes UTC with a Z; this machine writes local time, no zone."""
    try:
        when = datetime.fromisoformat(str(value).strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    return when if when.tzinfo else when.astimezone()


def older_than_work(entry: dict | None, info: dict | None) -> bool:
    """True when the grade here was given before the latest hand-in.

    Pushing it would mark the new attempt as graded, and nobody would look at
    it again. An approval or a hand edit made since the hand-in settles it.
    """
    entry, info = entry or {}, info or {}
    if entry.get("source") == "canvas" and not entry.get("reviewed_at"):
        return is_resubmission(info)
    sent = max((m for m in (_moment(info.get(k)) for k in ("submitted_at", "comment_work_at"))
                if m), default=None)
    keys = ["graded_at", "reviewed_at"] + (["edited_at"] if entry.get("source") == "human" else [])
    stamps = [m for m in (_moment(entry.get(k)) for k in keys) if m]
    return bool(sent and stamps) and max(stamps) < sent


def work_status(sub: dict, assignment: dict | None = None) -> str | None:
    """The `status` an extracted entry carries for one Canvas submission row.

    Canvas reports workflow_state "graded" for a student who never turned
    anything in but already has a posted zero, so whether work exists is read
    from attempt and submitted_at (and, for a quiz, quizgrade.was_submitted).
    """
    really = bool(sub.get("submitted_at")) or bool(sub.get("attempt"))
    if not really and quizgrade.was_submitted(sub, assignment):
        really = True
    if really and quizgrade.publisher_zero(sub, assignment):
        really = False
    if not really and comment_work(sub):
        # Turned in through the comment box. Canvas still calls it
        # unsubmitted, or graded when a missing-work zero was posted.
        return "graded" if sub.get("workflow_state") == "graded" else "submitted"
    return sub.get("workflow_state") if really else "unsubmitted"


def pull_grades(cfg: Config, client: CanvasClient, store: Store,
                course_id, assignment_id, me_id: str | int | None) -> dict:
    """Refresh the Canvas side of every extracted entry and merge.

    One paged submissions call; no attachments are downloaded, so this is cheap
    enough to run on a timer while the workspace is open.
    """
    if not store.extracted(course_id, assignment_id):
        raise RuntimeError("Nothing synced for this assignment yet -- run Sync first.")
    asked_at = _now()
    rows = list(client.submissions(course_id, assignment_id))
    # Read again after the wait on the network, and kept locked until it is
    # saved: a sync that finished meanwhile was overwritten with the old copy.
    with store.lock:
        extracted = store.extracted(course_id, assignment_id)
        entries = store.draft(course_id, assignment_id).get("students") or {}
        for sub in rows:
            uid = str(sub.get("user_id"))
            info = extracted.get(uid)
            if info is None:
                continue
            if str((entries.get(uid) or {}).get("pushed_at") or "") > asked_at:
                continue        # pushed since; this row is from before that
            info.update(canvas_grade_fields(sub, me_id))
            if handed_in_since(sub, info):
                info["needs_sync"] = True
        store.save_extracted(course_id, assignment_id, extracted)
        out = merge_canvas_grades(store, course_id, assignment_id, extracted)
    out["needs_sync"] = needs_sync(extracted)
    out.update(posting_state(extracted))
    out["pulled_at"] = _now()
    return out
