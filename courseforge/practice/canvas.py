"""The practice Canvas: answers the calls the Studio makes, from memory.

It sits underneath the real `CanvasClient`, in place of the network. The scope
rules, the token-host check, paging, form encoding and every method above the
transport are the ones a live course uses, so a screen that works here has been
through the same code. An address nobody taught it answers 404, the way Canvas
does, rather than pretending.
"""
from __future__ import annotations

import copy
import json
import re
import threading
import urllib.parse
from datetime import datetime, timezone
from pathlib import Path

from .. import canvas_policy
from ..canvas import CanvasClient, CanvasError
from .world import ME, World

BASE = "https://canvas.practice.invalid"


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _when(iso) -> datetime | None:
    if not iso:
        return None
    try:
        got = datetime.fromisoformat(str(iso).replace("Z", "+00:00"))
    except ValueError:
        return None
    return got if got.tzinfo else got.replace(tzinfo=timezone.utc)


def unflatten(pairs: list[tuple[str, str]]) -> dict:
    """a[b][c]=1, a[d][]=2 -> {"a": {"b": {"c": "1"}, "d": ["2"]}}.

    `x[][k]` starts a new row whenever a key repeats, which is how Canvas
    reads a form of objects."""
    out: dict = {}
    for key, value in pairs:
        parts = re.findall(r"([^\[\]]+)|(\[\])", key)
        path = [a if a else None for a, _b in parts]
        here = out
        for i, part in enumerate(path):
            last = i == len(path) - 1
            after = None if last else path[i + 1]
            if part is None:            # inside a list
                if last:
                    here.append(value)
                    break
                if not here or not isinstance(here[-1], dict) or (
                        i + 2 == len(path) and after in here[-1]):
                    here.append({})
                here = here[-1]
                continue
            if last:
                here[part] = value
                break
            want = [] if after is None else {}
            here = here.setdefault(part, want)
    return out


def _true(value) -> bool:
    return str(value).lower() in ("1", "true", "yes", "on")


def _num(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


class NotHere(Exception):
    pass


class PracticeCanvas:
    """One world and the routes over it."""

    def __init__(self, world: World | None = None):
        self.world = world or World()
        self.lock = threading.RLock()
        self.routes = [(m, re.compile("^" + p + "$"), fn) for m, p, fn in self._table()]

    # ----------------------------------------------------------- the front door
    def handle(self, method: str, path: str, query: dict, body: dict):
        with self.lock:
            for verb, pattern, fn in self.routes:
                hit = pattern.match(path)
                if verb == method and hit:
                    got = fn(query, body, *hit.groups())
                    if method != "GET":
                        self.world.writes.append({"at": _now(), "method": method, "path": path})
                    return copy.deepcopy(got)
        raise NotHere(path)

    def _table(self):
        n = r"(\d+)"
        c = f"/courses/{n}"
        return [
            ("GET", "/users/self(?:/profile)?", lambda q, b: ME),
            ("GET", "/courses", self.course_list),
            ("GET", c, self.course_get),
            ("PUT", c, self.course_put),
            ("GET", c + "/late_policy", self.late_policy),
            ("GET", c + "/sections", lambda q, b, i: self.c(i)["sections"]),
            ("GET", c + "/users", self.users),
            ("GET", c + "/enrollments", self.enrollments),
            ("GET", c + "/assignments", self.assignment_list),
            ("POST", c + "/assignments", self.assignment_new),
            ("GET", c + f"/assignments/{n}", self.assignment_get),
            ("PUT", c + f"/assignments/{n}", self.assignment_put),
            ("GET", c + f"/assignments/{n}/overrides", self.override_list),
            ("POST", c + f"/assignments/{n}/overrides", self.override_new),
            ("PUT", c + f"/assignments/{n}/overrides/{n}", self.override_put),
            ("DELETE", c + f"/assignments/{n}/overrides/{n}", self.override_del),
            ("GET", c + f"/assignments/{n}/submissions", self.submissions_one),
            ("GET", c + f"/assignments/{n}/submissions/{n}", self.submission_get),
            ("PUT", c + f"/assignments/{n}/submissions/{n}", self.submission_put),
            ("GET", c + "/students/submissions", self.submissions_many),
            ("GET", c + "/assignment_groups", self.group_list),
            ("POST", c + "/assignment_groups", self.group_new),
            ("GET", c + "/quizzes", lambda q, b, i: list(self.c(i)["quizzes"].values())),
            ("POST", c + "/quizzes", self.quiz_new),
            ("GET", c + f"/quizzes/{n}", self.quiz_get),
            ("PUT", c + f"/quizzes/{n}", self.quiz_put),
            ("GET", c + f"/quizzes/{n}/questions", self.question_list),
            ("POST", c + f"/quizzes/{n}/questions", self.question_new),
            ("PUT", c + f"/quizzes/{n}/questions/{n}", self.question_put),
            ("DELETE", c + f"/quizzes/{n}/questions/{n}", self.question_del),
            ("GET", c + f"/quizzes/{n}/submissions", self.quiz_submissions),
            ("GET", c + f"/quizzes/{n}/statistics", self.quiz_statistics),
            ("POST", c + f"/quizzes/{n}/extensions", lambda q, b, i, k: {"quiz_extensions": b.get("quiz_extensions") or []}),
            ("GET", f"/quiz_submissions/{n}/questions", lambda q, b, i: {"quiz_submission_questions": []}),
            ("GET", c + "/discussion_topics", self.topic_list),
            ("POST", c + "/discussion_topics", self.topic_new),
            ("GET", c + f"/discussion_topics/{n}", lambda q, b, i, t: self.pick(self.c(i)["topics"], t)),
            ("PUT", c + f"/discussion_topics/{n}", self.topic_put),
            ("GET", c + f"/discussion_topics/{n}/view", lambda q, b, i, t: {"participants": [], "view": [], "unread_entries": []}),
            ("GET", "/announcements", self.announcements),
            ("GET", c + "/pages", self.page_list),
            ("POST", c + "/pages", self.page_new),
            ("GET", c + "/front_page", self.front_page),
            ("GET", c + "/pages/([^/]+)", self.page_get),
            ("PUT", c + "/pages/([^/]+)", self.page_put),
            ("DELETE", c + "/pages/([^/]+)", self.page_del),
            ("GET", c + "/modules", self.module_list),
            ("POST", c + "/modules", self.module_new),
            ("PUT", c + f"/modules/{n}", self.module_put),
            ("DELETE", c + f"/modules/{n}", lambda q, b, i, m: self.c(i)["modules"].pop(int(m), {})),
            ("GET", c + f"/modules/{n}/items", lambda q, b, i, m: self.pick(self.c(i)["modules"], m)["items"]),
            ("POST", c + f"/modules/{n}/items", self.item_new),
            ("PUT", c + f"/modules/{n}/items/{n}", self.item_put),
            ("DELETE", c + f"/modules/{n}/items/{n}", self.item_del),
            ("GET", c + "/tabs", lambda q, b, i: self.c(i)["tabs"]),
            ("PUT", c + "/tabs/([^/]+)", self.tab_put),
            ("GET", c + "/rubrics", lambda q, b, i: list(self.c(i)["rubrics"].values())),
            ("GET", c + f"/rubrics/{n}", lambda q, b, i, r: self.pick(self.c(i)["rubrics"], r)),
            ("GET", c + "/files", lambda q, b, i: [self.world.files[f] for f in self.c(i)["files"]]),
            ("GET", c + "/folders", lambda q, b, i: [self.world.folders[self.c(i)["folder"]]]),
            ("GET", f"/files/{n}", lambda q, b, f: self.pick(self.world.files, f)),
            ("DELETE", f"/files/{n}", self.file_del),
            ("GET", f"/folders/{n}/files", lambda q, b, f: [x for x in self.world.files.values() if x["folder_id"] == int(f)]),
            ("GET", "/users/self/folders/by_path/(.+)", self.user_folder),
            ("GET", "/users/self/files/quota", lambda q, b: {"quota": 524288000, "quota_used": 1048576}),
            ("GET", "/conversations", self.conversation_list),
            ("POST", "/conversations", self.conversation_new),
            ("GET", f"/conversations/{n}", self.conversation_get),
            ("PUT", f"/conversations/{n}", self.conversation_put),
            ("DELETE", f"/conversations/{n}", lambda q, b, i: self.world.conversations.pop(int(i), {})),
            ("POST", f"/conversations/{n}/add_message", self.conversation_add),
            ("GET", "/accounts", lambda q, b: []),
            ("GET", f"/progress/{n}", lambda q, b, i: {"id": int(i), "workflow_state": "completed", "completion": 100}),
            ("POST", "/graphql", self.graphql),
        ]

    # ------------------------------------------------------------ helpers
    def c(self, cid) -> dict:
        return self.pick(self.world.courses, cid)

    @staticmethod
    def pick(table: dict, key):
        try:
            return table[int(key)]
        except (KeyError, ValueError):
            raise NotHere(str(key)) from None

    @staticmethod
    def many(query: dict, name: str) -> list[str]:
        return [*query.get(name + "[]", []), *query.get(name, [])]

    def person(self, uid: int) -> dict:
        return dict(self.world.people[int(uid)])

    # ------------------------------------------------------------ courses
    def course_view(self, c: dict, include=()) -> dict:
        out = {k: c[k] for k in ("id", "name", "course_code", "start_at", "end_at", "time_zone",
                                 "workflow_state", "apply_assignment_group_weights", "default_view",
                                 "public_description")}
        out["term"] = dict(c["term"])
        out["enrollment_term_id"] = c["term"]["id"]
        out["total_students"] = len(c["enrollments"])
        if "syllabus_body" in include:
            out["syllabus_body"] = c["syllabus_body"]
        if "sections" in include:
            out["sections"] = c["sections"]
        return out

    def course_list(self, q, b):
        return [self.course_view(c, self.many(q, "include")) for c in self.world.courses.values()]

    def course_get(self, q, b, cid):
        return self.course_view(self.c(cid), self.many(q, "include"))

    def course_put(self, q, b, cid):
        c = self.c(cid)
        for key, value in (b.get("course") or {}).items():
            if key in c and key not in ("id", "assignments", "enrollments", "submissions"):
                c[key] = _true(value) if isinstance(c[key], bool) else value
        return self.course_view(c, ("syllabus_body",))

    def late_policy(self, q, b, cid):
        self.c(cid)
        raise NotHere("late_policy")

    # ------------------------------------------------------------- people
    def grades_of(self, c: dict, uid: int) -> dict:
        """Current and final percentages, the way the gradebook works them out."""
        def total(final: bool):
            parts = []
            for g in c["groups"].values():
                rows = []
                for a in c["assignments"].values():
                    if a["assignment_group_id"] != g["id"] or not a["published"] \
                            or not a.get("points_possible") or a.get("omit_from_final_grade"):
                        continue
                    s = c["submissions"][a["id"]].get(uid) or {}
                    if s.get("excused"):
                        continue
                    score = s.get("score") if s.get("posted_at") or s.get("workflow_state") != "graded" else None
                    if score is None and not final:
                        continue
                    rows.append((score or 0.0, a["points_possible"]))
                for _ in range(int(g["rules"].get("drop_lowest") or 0)):
                    if len(rows) > 1:
                        rows.remove(min(rows, key=lambda r: r[0] / r[1]))
                if rows:
                    parts.append((sum(r[0] for r in rows) / sum(r[1] for r in rows), g["group_weight"]))
            weight = sum(w for _, w in parts)
            if not weight:
                return None
            got = sum(p * w for p, w in parts)
            return round(got / (weight if not final or weight < 100 else 100) * 100, 2)
        return {"current_score": total(False), "final_score": total(True),
                "current_grade": None, "final_grade": None,
                "unposted_current_score": total(False), "unposted_final_score": total(True),
                "html_url": f"{BASE}/courses/{c['id']}/grades/{uid}"}

    def enrollment_view(self, c: dict, e: dict) -> dict:
        return {**e, "grades": self.grades_of(c, e["user_id"]), "user": self.person(e["user_id"]),
                "html_url": f"{BASE}/courses/{c['id']}/users/{e['user_id']}"}

    def enrollments(self, q, b, cid):
        c = self.c(cid)
        want = self.many(q, "type") or ["StudentEnrollment"]
        states = self.many(q, "state") or ["active"]
        return [self.enrollment_view(c, e) for e in c["enrollments"].values()
                if e["type"] in want and e["enrollment_state"] in states]

    def users(self, q, b, cid):
        c = self.c(cid)
        want = self.many(q, "enrollment_type")
        if want and "student" not in want:
            return []
        rows = []
        for uid, e in c["enrollments"].items():
            person = self.person(uid)
            if "enrollments" in self.many(q, "include"):
                person["enrollments"] = [self.enrollment_view(c, e)]
            rows.append(person)
        return sorted(rows, key=lambda p: p["sortable_name"])

    # -------------------------------------------------------- assignments
    def assignment_view(self, c: dict, a: dict, include=()) -> dict:
        out = dict(a)
        rows = c["submissions"][a["id"]].values()
        out["needs_grading_count"] = sum(
            1 for s in rows if s["submitted_at"] and s["workflow_state"] in ("submitted", "pending_review"))
        out["has_submitted_submissions"] = any(s["submitted_at"] for s in rows)
        out["graded_submissions_exist"] = any(s["workflow_state"] == "graded" for s in rows)
        out["has_overrides"] = bool(c["overrides"].get(a["id"]))
        if "overrides" in include:
            out["overrides"] = list((c["overrides"].get(a["id"]) or {}).values())
        if not out.get("rubric"):
            out.pop("rubric", None)
        return out

    def assignment_list(self, q, b, cid):
        c = self.c(cid)
        rows = [self.assignment_view(c, a, self.many(q, "include")) for a in c["assignments"].values()]
        if (q.get("order_by") or [""])[0] == "due_at":
            rows.sort(key=lambda a: a["due_at"] or "9999")
        return rows

    def assignment_get(self, q, b, cid, aid):
        c = self.c(cid)
        return self.assignment_view(c, self.pick(c["assignments"], aid), self.many(q, "include"))

    def _set_assignment(self, a: dict, fields: dict) -> None:
        for key, value in fields.items():
            if key in ("due_at", "unlock_at", "lock_at"):
                when = _when(value)
                value = when.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ") if when else None
            elif key in ("points_possible",):
                value = _num(value)
            elif key == "assignment_group_id":
                value = int(value)
            elif isinstance(a.get(key), bool):
                value = _true(value)
            a[key] = value

    def assignment_put(self, q, b, cid, aid):
        c = self.c(cid)
        a = self.pick(c["assignments"], aid)
        self._set_assignment(a, b.get("assignment") or {})
        for quiz in c["quizzes"].values():
            if quiz["assignment_id"] == a["id"]:
                quiz.update({k: a[k] for k in ("due_at", "lock_at", "unlock_at", "published")})
        return self.assignment_view(c, a)

    def assignment_new(self, q, b, cid):
        c = self.c(cid)
        gid = next(iter(c["groups"]), None) or self.world.group(c, "Assignments", 0)
        fields = b.get("assignment") or {}
        a = self.world.assignment(c, gid, fields.get("name") or "New assignment", 0, None)
        a["published"] = False
        self._set_assignment(a, fields)
        return self.assignment_view(c, a)

    def group_list(self, q, b, cid):
        c = self.c(cid)
        rows = []
        for g in c["groups"].values():
            row = dict(g)
            if "assignments" in self.many(q, "include"):
                row["assignments"] = [self.assignment_view(c, a) for a in c["assignments"].values()
                                      if a["assignment_group_id"] == g["id"]]
            rows.append(row)
        return rows

    def group_new(self, q, b, cid):
        c = self.c(cid)
        gid = self.world.group(c, b.get("name") or "Group", _num(b.get("group_weight")) or 0)
        return c["groups"][gid]

    # ---------------------------------------------------------- overrides
    def override_list(self, q, b, cid, aid):
        return list((self.c(cid)["overrides"].get(int(aid)) or {}).values())

    def _dates(self, row: dict, fields: dict, clear: bool) -> None:
        for key in ("due_at", "unlock_at", "lock_at"):
            if key in fields:
                when = _when(fields[key])
                row[key] = when.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ") if when else None
            elif clear:
                row.pop(key, None)          # Canvas drops a date a PUT leaves out

    def override_new(self, q, b, cid, aid):
        c = self.c(cid)
        self.pick(c["assignments"], aid)
        f = b.get("assignment_override") or {}
        ids = [int(u) for u in f.get("student_ids") or []]
        table = c["overrides"].setdefault(int(aid), {})
        if any(set(ids) & set(o.get("student_ids") or []) for o in table.values()):
            raise CanvasError(400, "overrides", "a student is already in an override here")
        oid = self.world.new_id()
        row = {"id": oid, "assignment_id": int(aid), "student_ids": ids, "title": f.get("title") or ""}
        self._dates(row, f, False)
        table[oid] = row
        return row

    def override_put(self, q, b, cid, aid, oid):
        row = self.pick(self.c(cid)["overrides"].get(int(aid)) or {}, oid)
        f = b.get("assignment_override") or {}
        if f.get("title") is not None:
            row["title"] = f["title"]
        if f.get("student_ids"):
            row["student_ids"] = [int(u) for u in f["student_ids"]]
        self._dates(row, f, True)
        return row

    def override_del(self, q, b, cid, aid, oid):
        table = self.c(cid)["overrides"].get(int(aid)) or {}
        self.pick(table, oid)
        return table.pop(int(oid))

    # --------------------------------------------------------- submissions
    def due_for(self, c, a, uid):
        for o in (c["overrides"].get(a["id"]) or {}).values():
            if uid in (o.get("student_ids") or []) and "due_at" in o:
                return o["due_at"]
        return a["due_at"]

    def submission_view(self, c, s: dict, include=()) -> dict:
        a = c["assignments"][s["assignment_id"]]
        due = _when(self.due_for(c, a, s["user_id"]))
        sent = _when(s["submitted_at"])
        out = dict(s)
        out["cached_due_date"] = self.due_for(c, a, s["user_id"])
        status = s.get("late_policy_status")
        out["late"] = bool(due and sent and sent > due) if status is None else status == "late"
        out["missing"] = (status == "missing") or bool(
            status is None and not sent and due and due < datetime.now(timezone.utc)
            and s["workflow_state"] != "graded" and not s.get("excused")
            and "none" not in a["submission_types"] and "on_paper" not in a["submission_types"])
        out["seconds_late"] = int((sent - due).total_seconds()) if out["late"] and sent and due else 0
        out["preview_url"] = f"{a['html_url']}/submissions/{s['user_id']}?preview=1"
        if "submission_comments" not in include:
            out.pop("submission_comments", None)
        if "assignment" in include:
            out["assignment"] = self.assignment_view(c, a)
        if "user" in include:
            out["user"] = self.person(s["user_id"])
        if s.get("attempt") and "submission_history" in include:
            out["submission_history"] = [dict(s)]
        return out

    def submissions_one(self, q, b, cid, aid):
        c = self.c(cid)
        self.pick(c["assignments"], aid)
        return [self.submission_view(c, s, self.many(q, "include"))
                for uid, s in c["submissions"][int(aid)].items() if uid in c["enrollments"]]

    def submissions_many(self, q, b, cid):
        c = self.c(cid)
        who, which = self.many(q, "student_ids"), self.many(q, "assignment_ids")
        rows = []
        for aid, table in c["submissions"].items():
            if which and str(aid) not in which:
                continue
            for uid, s in table.items():
                if who and "all" not in who and str(uid) not in who:
                    continue
                if uid in c["enrollments"]:
                    rows.append(self.submission_view(c, s, self.many(q, "include")))
        return rows

    def submission_get(self, q, b, cid, aid, uid):
        c = self.c(cid)
        return self.submission_view(c, self.pick(c["submissions"].get(int(aid)) or {}, uid),
                                    self.many(q, "include"))

    def submission_put(self, q, b, cid, aid, uid):
        c = self.c(cid)
        s = self.pick(c["submissions"].get(int(aid)) or {}, uid)
        f = b.get("submission") or {}
        if b.get("rubric_assessment"):
            s["rubric_assessment"] = {
                k: {"points": _num(v.get("points")), "comments": v.get("comments") or "", "rating_id": None}
                for k, v in b["rubric_assessment"].items()}
            points = [v["points"] for v in s["rubric_assessment"].values() if v["points"] is not None]
            if points:
                f = {"posted_grade": str(sum(points)), **f}
        if "excuse" in f:
            on = _true(f["excuse"])
            s["excused"] = on
            if on:
                s.update(score=None, grade=None, entered_score=None, entered_grade=None,
                         workflow_state="graded", graded_at=_now(), posted_at=_now(), grader_id=ME["id"],
                         late_policy_status=None)
        if "late_policy_status" in f:
            s["late_policy_status"] = f["late_policy_status"] or None
        if "posted_grade" in f:
            raw = str(f["posted_grade"]).strip()
            score = _num(raw.rstrip("%"))
            if raw == "":
                s.update(score=None, grade=None, entered_score=None, entered_grade=None,
                         workflow_state="submitted" if s["submitted_at"] else "unsubmitted",
                         graded_at=None, posted_at=None)
            elif score is not None:
                if raw.endswith("%"):
                    score = score * (c["assignments"][int(aid)]["points_possible"] or 0) / 100
                s.update(score=score, grade=f"{score:g}", entered_score=score, entered_grade=f"{score:g}",
                         workflow_state="graded", graded_at=_now(), grader_id=ME["id"], excused=False,
                         posted_at=None if c["assignments"][int(aid)].get("post_manually") else _now(),
                         grade_matches_current_submission=True)
        text = (b.get("comment") or {}).get("text_comment")
        if text:
            self.world.comment(c, c["assignments"][int(aid)], int(uid), ME, text, _now())
        return self.submission_view(c, s, ("submission_comments",))

    # ------------------------------------------------------------- quizzes
    def quiz_get(self, q, b, cid, qid):
        return self.pick(self.c(cid)["quizzes"], qid)

    def quiz_put(self, q, b, cid, qid):
        c = self.c(cid)
        quiz = self.pick(c["quizzes"], qid)
        for key, value in (b.get("quiz") or {}).items():
            if isinstance(quiz.get(key), bool):
                value = _true(value)
            elif key in ("time_limit", "points_possible"):
                value = _num(value)
            elif key == "access_code":
                value = value or None
            quiz[key] = value
        a = c["assignments"].get(quiz["assignment_id"])
        if a:
            a.update(name=quiz["title"], due_at=quiz["due_at"], lock_at=quiz["lock_at"],
                     unlock_at=quiz["unlock_at"], published=bool(quiz["published"]))
        return quiz

    def quiz_new(self, q, b, cid):
        c = self.c(cid)
        f = b.get("quiz") or {}
        gid = int(f.get("assignment_group_id") or next(iter(c["groups"]), 0)) or self.world.group(c, "Quizzes", 0)
        a, quiz = self.world.quiz(c, gid, f.get("title") or "New quiz", 0, None, [])
        quiz["published"] = a["published"] = False
        return self.quiz_put(q, b, cid, quiz["id"])

    def question_list(self, q, b, cid, qid):
        c = self.c(cid)
        self.pick(c["quizzes"], qid)
        return [{k: v for k, v in row.items() if k != "correct_rate"} for row in c["questions"].get(int(qid)) or []]

    def question_new(self, q, b, cid, qid):
        c = self.c(cid)
        quiz = self.pick(c["quizzes"], qid)
        rows = c["questions"].setdefault(int(qid), [])
        row = {"id": self.world.new_id(), "quiz_id": int(qid), "position": len(rows) + 1,
               **(b.get("question") or {})}
        for answer in row.get("answers") or []:
            if isinstance(answer, dict):
                answer.setdefault("id", self.world.new_id())
                answer.setdefault("weight", answer.pop("answer_weight", 0))
                answer.setdefault("text", answer.pop("answer_text", ""))
        rows.append(row)
        quiz["question_count"] = len(rows)
        quiz["points_possible"] = sum(_num(r.get("points_possible")) or 0 for r in rows)
        return row

    def question_put(self, q, b, cid, qid, kid):
        for row in self.c(cid)["questions"].get(int(qid)) or []:
            if row["id"] == int(kid):
                row.update(b.get("question") or {})
                return row
        raise NotHere(kid)

    def question_del(self, q, b, cid, qid, kid):
        rows = self.c(cid)["questions"].get(int(qid)) or []
        rows[:] = [r for r in rows if r["id"] != int(kid)]
        return None

    def quiz_submissions(self, q, b, cid, qid):
        c = self.c(cid)
        quiz = self.pick(c["quizzes"], qid)
        out = []
        for uid, s in c["submissions"].get(quiz["assignment_id"], {}).items():
            if s["submitted_at"]:
                out.append({"id": s["id"] + 500000, "quiz_id": int(qid), "user_id": uid, "submission_id": s["id"],
                            "attempt": 1, "score": s["score"], "kept_score": s["score"],
                            "workflow_state": "complete", "finished_at": s["submitted_at"]})
        return {"quiz_submissions": out}

    def quiz_statistics(self, q, b, cid, qid):
        c = self.c(cid)
        quiz = self.pick(c["quizzes"], qid)
        took = sum(1 for s in c["submissions"].get(quiz["assignment_id"], {}).values() if s["submitted_at"])
        rows = []
        for item in c["questions"].get(int(qid)) or []:
            right = round(took * float(item.get("correct_rate") or 0.8))
            wrong = took - right
            answers = []
            bad = [x for x in item["answers"] if not x["weight"]]
            for x in item["answers"]:
                n = right if x["weight"] else (wrong if bad and x is bad[0] else 0)
                answers.append({"id": str(x["id"]), "text": x["text"], "correct": bool(x["weight"]), "responses": n})
            rows.append({"id": str(item["id"]), "question_type": item["question_type"],
                         "question_text": item["question_text"], "position": item["position"],
                         "responses": took, "answers": answers})
        return {"quiz_statistics": [{"id": str(quiz["id"]), "submission_statistics": {"unique_count": took},
                                     "question_statistics": rows}]}

    # ------------------------------------------------------------- topics
    def topic_list(self, q, b, cid):
        only = _true((q.get("only_announcements") or ["false"])[0])
        rows = [t for t in self.c(cid)["topics"].values() if t["is_announcement"] == only]
        return sorted(rows, key=lambda t: t["posted_at"] or "", reverse=True)

    def announcements(self, q, b):
        out = []
        for code in self.many(q, "context_codes"):
            cid = code.split("_")[-1]
            out += [{**t, "context_code": code} for t in self.c(cid)["topics"].values() if t["is_announcement"]]
        return sorted(out, key=lambda t: t["posted_at"] or "", reverse=True)

    def topic_new(self, q, b, cid):
        c = self.c(cid)
        t = self.world.topic(c, b.get("title") or "", b.get("message") or "", _now(),
                             _true(b.get("is_announcement")))
        if b.get("delayed_post_at"):
            t["delayed_post_at"] = b["delayed_post_at"]
        t["published"] = _true(b.get("published", "true"))
        return t

    def topic_put(self, q, b, cid, tid):
        t = self.pick(self.c(cid)["topics"], tid)
        t.update({k: (_true(v) if isinstance(t.get(k), bool) else v) for k, v in b.items()})
        return t

    # -------------------------------------------------------------- pages
    def page_list(self, q, b, cid):
        keep = "body" in self.many(q, "include")
        return [{k: v for k, v in p.items() if keep or k != "body"} for p in self.c(cid)["pages"].values()]

    def page_get(self, q, b, cid, slug):
        got = self.c(cid)["pages"].get(urllib.parse.unquote(slug))
        if not got:
            raise NotHere(slug)
        return got

    def front_page(self, q, b, cid):
        for p in self.c(cid)["pages"].values():
            if p["front_page"]:
                return p
        raise NotHere("front_page")

    def page_new(self, q, b, cid):
        f = b.get("wiki_page") or {}
        return self.world.page(self.c(cid), f.get("title") or "Untitled", f.get("body") or "",
                               _true(f.get("published")))

    def page_put(self, q, b, cid, slug):
        p = self.page_get(q, b, cid, slug)
        p.update({k: (_true(v) if isinstance(p.get(k), bool) else v)
                  for k, v in (b.get("wiki_page") or {}).items()})
        return p

    def page_del(self, q, b, cid, slug):
        return self.c(cid)["pages"].pop(self.page_get(q, b, cid, slug)["url"])

    # ------------------------------------------------------------ modules
    def module_list(self, q, b, cid):
        items = "items" in self.many(q, "include")
        return [{k: v for k, v in m.items() if items or k != "items"} for m in self.c(cid)["modules"].values()]

    def module_new(self, q, b, cid):
        c = self.c(cid)
        self.world.module(c, (b.get("module") or {}).get("name") or "Module", [], False)
        return list(c["modules"].values())[-1]

    def module_put(self, q, b, cid, mid):
        m = self.pick(self.c(cid)["modules"], mid)
        for k, v in (b.get("module") or {}).items():
            m[k] = _true(v) if k == "published" else v
        return m

    def item_new(self, q, b, cid, mid):
        m = self.pick(self.c(cid)["modules"], mid)
        f = b.get("module_item") or {}
        row = {"id": self.world.new_id(), "module_id": int(mid), "position": len(m["items"]) + 1,
               "published": True, "indent": 0, **f}
        m["items"].append(row)
        m["items_count"] = len(m["items"])
        return row

    def item_put(self, q, b, cid, mid, iid):
        for row in self.pick(self.c(cid)["modules"], mid)["items"]:
            if row["id"] == int(iid):
                row.update(b.get("module_item") or {})
                return row
        raise NotHere(iid)

    def item_del(self, q, b, cid, mid, iid):
        m = self.pick(self.c(cid)["modules"], mid)
        m["items"] = [r for r in m["items"] if r["id"] != int(iid)]
        return None

    def tab_put(self, q, b, cid, tid):
        for t in self.c(cid)["tabs"]:
            if t["id"] == urllib.parse.unquote(tid):
                if "hidden" in b:
                    t["hidden"] = _true(b["hidden"])
                    t["visibility"] = "admins" if t["hidden"] else "public"
                if b.get("position"):
                    t["position"] = int(b["position"])
                return t
        raise NotHere(tid)

    # -------------------------------------------------------------- files
    def folder_named(self, name: str) -> int:
        for fid, row in self.world.folders.items():
            if row.get("mine") and row["full_name"] == name:
                return fid
        fid = self.world.new_id()
        self.world.folders[fid] = {"id": fid, "name": name.split("/")[-1], "full_name": name, "mine": True}
        return fid

    def user_folder(self, q, b, name):
        name = urllib.parse.unquote(name)
        for row in self.world.folders.values():
            if row.get("mine") and row["full_name"] == name:
                return [row]
        raise NotHere(name)

    def file_del(self, q, b, fid):
        self.world.blobs.pop(int(fid), None)
        return self.world.files.pop(int(fid), {})

    # ------------------------------------------------------ conversations
    def _thread_view(self, t: dict, full: bool) -> dict:
        last = t["messages"][0]
        out = {k: v for k, v in t.items() if full or k != "messages"}
        mine = [m for m in t["messages"] if m["author_id"] == ME["id"]]
        out.update(message_count=len(t["messages"]), last_message=last["body"][:120],
                   last_message_at=last["created_at"],
                   last_authored_message=mine[0]["body"][:120] if mine else None,
                   last_authored_message_at=mine[0]["created_at"] if mine else None)
        return out

    def conversation_list(self, q, b):
        scope = (q.get("scope") or [""])[0]
        only = self.many(q, "filter")
        rows = []
        for t in self.world.conversations.values():
            if only and t["context_code"] not in only:
                continue
            state = t["workflow_state"]
            if scope == "sent":
                if not any(m["author_id"] == ME["id"] for m in t["messages"]):
                    continue
            elif scope in ("unread", "archived"):
                if state != scope:
                    continue
            elif state == "archived" or t.get("sent_only"):
                continue
            rows.append(self._thread_view(t, False))
        return sorted(rows, key=lambda r: r["last_message_at"], reverse=True)

    def conversation_get(self, q, b, cid):
        t = self.pick(self.world.conversations, cid)
        if _true((q.get("auto_mark_as_read") or ["false"])[0]) and t["workflow_state"] == "unread":
            t["workflow_state"] = "read"
        return self._thread_view(t, True)

    def conversation_put(self, q, b, cid):
        t = self.pick(self.world.conversations, cid)
        t["workflow_state"] = (b.get("conversation") or {}).get("workflow_state") or t["workflow_state"]
        return self._thread_view(t, False)

    def conversation_add(self, q, b, cid):
        t = self.pick(self.world.conversations, cid)
        msg = {"id": self.world.new_id(), "author_id": ME["id"], "created_at": _now(),
               "body": b.get("body") or "", "generated": False, "attachments": [], "media_comment": None,
               "forwarded_messages": [], "participating_user_ids": [p["id"] for p in t["participants"]]}
        t["messages"].insert(0, msg)
        t["properties"] = ["last_author"]
        self.world.sent.append({"to": list(t["audience"]), "body": msg["body"], "at": msg["created_at"]})
        return {**self._thread_view(t, False), "messages": [msg]}

    def conversation_new(self, q, b):
        out = []
        code = str(b.get("context_code") or "").split("_")[-1]
        for who in b.get("recipients") or []:
            uid = int(who)
            cid = int(code) if code.isdigit() else next(
                (c["id"] for c in self.world.courses.values() if uid in c["enrollments"]), 0)
            if uid not in self.world.people:
                raise CanvasError(400, "conversations", "invalid recipient")
            t = self.world.thread(uid, cid, b.get("subject") or "", [(False, b.get("body") or "", 0)], "read")
            t["messages"][0]["created_at"] = _now()
            t["sent_only"] = True
            self.world.sent.append({"to": [uid], "body": b.get("body") or "", "at": _now()})
            out.append(self._thread_view(t, True))
        return out

    # ------------------------------------------------------------ graphql
    def graphql(self, q, b):
        text = b.get("query") or ""
        var = b.get("variables") or {}
        w = self.world

        def find(aid):
            for c in w.courses.values():
                if int(aid) in c["assignments"]:
                    return c, c["assignments"][int(aid)]
            raise NotHere(aid)
        ok = {"progress": {"_id": "1", "state": "completed"}, "errors": None}
        if "setAssignmentPostPolicy" in text:
            find(var["aid"])[1]["post_manually"] = bool(var["m"])
            return {"data": {"setAssignmentPostPolicy": {"postPolicy": {"postManually": bool(var["m"])}, "errors": None}}}
        if "setCoursePostPolicy" in text:
            for a in self.c(var["cid"])["assignments"].values():
                a["post_manually"] = bool(var["m"])
            return {"data": {"setCoursePostPolicy": {"postPolicy": {"postManually": bool(var["m"])}, "errors": None}}}
        for name in ("hideAssignmentGrades", "postAssignmentGrades"):
            if name in text:
                c, a = find(var["aid"])
                only = {str(u) for u in var.get("ids") or []}
                for uid, s in c["submissions"][a["id"]].items():
                    if s["workflow_state"] == "graded" and (not only or str(uid) in only):
                        s["posted_at"] = None if name.startswith("hide") else _now()
                return {"data": {name: ok}}
        if "postPolicy" in text:
            data = {"course": {"postPolicy": {"postManually": False}}}
            if var.get("aid"):
                data["assignment"] = {"postPolicy": {"postManually": bool(find(var["aid"])[1].get("post_manually"))}}
            return {"data": data}
        return {"errors": [{"message": "the practice Canvas does not know this query"}]}


class PracticeClient(CanvasClient):
    """The real client with the practice Canvas where the network was."""

    practice = True

    def __init__(self, back: PracticeCanvas | None = None, scope: str = "grading"):
        super().__init__(BASE, "practice", 60, scope, [])
        self.back = back or PracticeCanvas()

    def scoped(self, scope: str) -> "PracticeClient":
        return PracticeClient(self.back, scope)

    def _request(self, method, url, data=None, content_type=None, attempts=4, timeout=None, repeat=None):
        if url.startswith("/"):
            url = f"{self.base}/api/v1{url}"
        canvas_policy.assert_token_host(self.base, url, self.allowed_hosts)
        canvas_policy.check_scope(self.scope, method, url)
        parsed = urllib.parse.urlparse(url)
        path = parsed.path
        for prefix in ("/api/v1", "/api"):
            if path.startswith(prefix + "/"):
                path = path[len(prefix):]
                break
        query = urllib.parse.parse_qs(parsed.query, keep_blank_values=True)
        body: dict = {}
        if data:
            text = data.decode("utf-8")
            if "json" in (content_type or ""):
                body = json.loads(text)
            else:
                body = unflatten(urllib.parse.parse_qsl(text, keep_blank_values=True))
        try:
            return self.back.handle(method.upper(), path.rstrip("/"), query, body), {}
        except NotHere:
            raise CanvasError(404, url, '{"errors":[{"message":"The practice Canvas has nothing here."}]}') from None

    # Files never touch the network either.
    def _fetch_bytes(self, url, timeout, limit=0, sink: Path | None = None):
        hit = re.search(r"/files/(\d+)", url or "")
        blob = self.back.world.blobs.get(int(hit.group(1))) if hit else None
        if blob is None:
            raise RuntimeError("could not download the attachment (not in the practice Canvas)")
        if sink is not None:
            Path(sink).write_bytes(blob)
            return len(blob)
        return blob

    def download_file(self, url, dest, expect_size=None):
        dest = Path(dest)
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(self._fetch_bytes(url, 0))
        return dest

    def upload_user_file(self, name, payload, folder="canvas-grader",
                         content_type="application/octet-stream", on_duplicate="overwrite"):
        with self.back.lock:
            fid = self.back.folder_named(folder)
            if on_duplicate == "overwrite":
                for old in [f for f, row in self.back.world.files.items()
                            if row["folder_id"] == fid and row["display_name"] == name]:
                    self.back.file_del({}, {}, old)
            return dict(self.back.world.file(name, bytes(payload), content_type, folder=fid))

    def upload_course_file(self, course_id, name, path, *args, **kwargs):
        with self.back.lock:
            return dict(self.back.world.file(name, Path(path).read_bytes(), "application/octet-stream",
                                             course=self.back.c(course_id)))
