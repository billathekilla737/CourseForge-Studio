"""The invented college: people, courses, work, messages.

Every date is worked out from today, so the term is always ten weeks in. The
names are made up from two lists and belong to nobody. The trouble in here is
planted on purpose, one of each thing the desk is supposed to notice; PLANTED
says what and where, and the tests hold the desk to it.
"""
from __future__ import annotations

import random
from datetime import date, datetime, time, timedelta, timezone

from .. import terms

ME = {"id": 900, "name": "Practice Instructor", "sortable_name": "Instructor, Practice",
      "short_name": "Practice Instructor", "primary_email": "instructor@practice.invalid",
      "login_id": "practice.instructor"}

FIRST = ("Avery Bram Celia Dario Elsie Farid Greta Hollis Imani Jonah Keiko Lionel Maren Nico "
         "Odette Pascal Quincy Rosalind Silas Tamsin Ulric Vesna Wendell Ximena Yusuf Zelda "
         "Alden Bettina Corwin Delphine Emeka Fiora Gideon Hattie Ivo Junia").split()
LAST = ("Ashgrove Bellweather Calloway Dunmore Eastlake Fennimore Garnett Hollowell Inskeep "
        "Jarrow Kestrel Larkspur Merriweather Northcott Oakhurst Pemberton Quillfeather Ravenel "
        "Stonebrook Thackery Underhill Vantongeren Whitlock Yarborough Zellweger Applegarth "
        "Birdsong Copperfield Drinkwater Elderkin Foxglove Greenhalgh Hightower Ironwood "
        "Jessamine Kingfisher").split()

GAME, MODEL, FOUND, NEXT = 4101, 4102, 4103, 5101
WEEKS_IN = 10
TERM_WEEKS = 16

PLANTED = {
    "no_show": "one student in the game course has never opened or turned in anything",
    "auto_zero": "a milestone past due where Canvas filled in zeros for people who turned nothing in",
    "zero_on_work": "a turned-in quiz holding a zero",
    "hidden": "grades on one assignment that students cannot see",
    "over_max": "a score above the points possible",
    "weights": "the foundations course's groups add up to 90%",
    "comment": "a student question left as a comment on graded work",
    "same_question": "five students asking for the same missing file",
    "publisher": "lab scores that never came across from the publisher",
    "next_term": "next term's course with last term's dates and name still in it",
}


def utc(day: date, hour: int = 23, minute: int = 59) -> str:
    """A moment on `day`, given as a Central wall-clock time, in Canvas's form."""
    local = datetime.combine(day, time(hour, minute))
    try:
        from zoneinfo import ZoneInfo
        local = local.replace(tzinfo=ZoneInfo("America/Chicago"))
    except Exception:  # noqa: BLE001  (no timezone data on this computer)
        local = local.replace(tzinfo=timezone(timedelta(hours=-6)))
    return local.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _ago(now: datetime, hours: float) -> str:
    return (now - timedelta(hours=hours)).strftime("%Y-%m-%dT%H:%M:%SZ")


class World:
    """Everything the practice Canvas knows. Plain dicts, keyed by id."""

    def __init__(self, today: date | None = None, seed: int = 11):
        self.now = datetime.now(timezone.utc)
        if today is not None:
            self.now = datetime.combine(today, time(18, 0), timezone.utc)
        self.today = self.now.astimezone().date() if today is None else today
        self.rng = random.Random(seed)
        self._next = 70000
        self.start = self.today - timedelta(days=self.today.weekday()) \
            - timedelta(weeks=WEEKS_IN - 1)
        self.end = self.start + timedelta(weeks=TERM_WEEKS) - timedelta(days=3)
        self.people: dict[int, dict] = {}
        self.courses: dict[int, dict] = {}
        self.files: dict[int, dict] = {}
        self.blobs: dict[int, bytes] = {}
        self.folders: dict[int, dict] = {}
        self.conversations: dict[int, dict] = {}
        self.sent: list[dict] = []
        self.writes: list[dict] = []        # every write, for the tests and the banner
        self._people()
        self._game()
        self._model()
        self._foundations()
        self._next_term()
        self._inbox()

    # ------------------------------------------------------------ helpers
    def new_id(self) -> int:
        self._next += 1
        return self._next

    def week(self, n: int, weekday: int = 6) -> date:
        """The Sunday (or given weekday) that closes week n."""
        return self.start + timedelta(weeks=n - 1, days=weekday)

    def _people(self) -> None:
        firsts, lasts = list(FIRST), list(LAST)
        self.rng.shuffle(firsts)
        self.rng.shuffle(lasts)
        for i, (first, last) in enumerate(zip(firsts, lasts)):
            uid = 1001 + i
            self.people[uid] = {
                "id": uid, "name": f"{first} {last}", "sortable_name": f"{last}, {first}",
                "short_name": first, "sis_user_id": f"P{uid}",
                "login_id": f"{first}.{last}".lower(),
                "email": f"{first}.{last}@practice.invalid".lower()}

    def course(self, cid: int, code: str, title: str, sections: list[str],
               uids: list[int], term_code: str = "", **more) -> dict:
        term_code = term_code or terms.current_code(self.today)
        c = {
            "id": cid, "name": f"{term_code} {code} {title}", "course_code": f"{term_code} {code}",
            "term_code": term_code,
            "term": {"id": int(term_code), "name": terms.label_for(term_code),
                     "start_at": utc(self.start, 0, 0), "end_at": utc(self.end)},
            "start_at": utc(self.start, 0, 0), "end_at": utc(self.end),
            "time_zone": "America/Chicago", "workflow_state": "available",
            "apply_assignment_group_weights": True, "default_view": "modules",
            "syllabus_body": "", "public_description": "",
            "sections": [{"id": cid * 10 + i, "name": f"{code} {s}", "course_id": cid,
                          "sis_section_id": f"{term_code}-{code.replace(' ', '')}-{s}"}
                         for i, s in enumerate(sections)],
            "enrollments": {}, "assignments": {}, "groups": {}, "submissions": {},
            "overrides": {}, "quizzes": {}, "questions": {}, "topics": {}, "pages": {},
            "modules": {}, "rubrics": {}, "tabs": [], "files": [], "folder": self.new_id(),
            "late_policy": None, **more,
        }
        self.folders[c["folder"]] = {"id": c["folder"], "name": "course files",
                                     "full_name": "course files", "course_id": cid}
        for i, uid in enumerate(uids):
            sec = c["sections"][i % len(c["sections"])]
            c["enrollments"][uid] = {
                "id": self.new_id(), "user_id": uid, "course_id": cid,
                "type": "StudentEnrollment", "role": "StudentEnrollment",
                "enrollment_state": "active", "course_section_id": sec["id"],
                "last_activity_at": _ago(self.now, self.rng.randint(2, 60)),
                "last_attended_at": None, "total_activity_time": self.rng.randint(9, 60) * 3600,
                "created_at": utc(self.start - timedelta(days=20), 9, 0)}
        for i, (tid, label) in enumerate((("home", "Home"), ("announcements", "Announcements"),
                                          ("syllabus", "Syllabus"), ("modules", "Modules"),
                                          ("assignments", "Assignments"), ("quizzes", "Quizzes"),
                                          ("grades", "Grades"), ("people", "People"),
                                          ("files", "Files"), ("pages", "Pages"))):
            c["tabs"].append({"id": tid, "label": label, "type": "internal", "position": i + 1,
                              "visibility": "admins" if tid in ("files", "pages") else "public",
                              **({"hidden": True} if tid in ("files", "pages") else {})})
        self.courses[cid] = c
        return c

    def group(self, c: dict, name: str, weight: float, drop: int = 0) -> int:
        gid = self.new_id()
        c["groups"][gid] = {"id": gid, "name": name, "position": len(c["groups"]) + 1,
                            "group_weight": weight,
                            "rules": {"drop_lowest": drop} if drop else {}}
        return gid

    def assignment(self, c: dict, gid: int, name: str, points: float, due: date | None,
                   types=("online_text_entry",), **more) -> dict:
        aid = self.new_id()
        a = {
            "id": aid, "course_id": c["id"], "name": name, "points_possible": points,
            "due_at": utc(due) if due else None, "unlock_at": None,
            "lock_at": utc(due + timedelta(days=2)) if due else None,
            "assignment_group_id": gid, "submission_types": list(types), "published": True,
            "grading_type": "points", "description": more.pop("description", ""),
            "position": len(c["assignments"]) + 1, "omit_from_final_grade": False,
            "muted": False, "post_manually": False, "only_visible_to_overrides": False,
            "allowed_attempts": -1, "has_overrides": False, "locked_for_user": False,
            "html_url": f"https://canvas.practice.invalid/courses/{c['id']}/assignments/{aid}",
            "rubric": None, **more}
        c["assignments"][aid] = a
        c["submissions"][aid] = {}
        for uid in c["enrollments"]:
            c["submissions"][aid][uid] = self.blank(c, aid, uid)
        return a

    def blank(self, c, aid, uid) -> dict:
        return {"id": self.new_id(), "assignment_id": aid, "user_id": uid, "score": None,
                "grade": None, "entered_score": None, "entered_grade": None,
                "workflow_state": "unsubmitted", "submitted_at": None, "graded_at": None,
                "posted_at": None, "attempt": None, "excused": None, "body": None,
                "submission_type": None, "late_policy_status": None, "points_deducted": None,
                "grader_id": None, "grade_matches_current_submission": True,
                "submission_comments": [], "attachments": [], "redo_request": False}

    def turn_in(self, c, a, uid, when: str, body: str = "", kind: str = "online_text_entry",
                attachments=None) -> dict:
        s = c["submissions"][a["id"]][uid]
        s.update(submitted_at=when, workflow_state="submitted", attempt=(s["attempt"] or 0) + 1,
                 submission_type=kind, body=body or None, attachments=attachments or [])
        return s

    def grade(self, c, a, uid, score, when: str, posted: bool = True, auto: bool = False) -> dict:
        s = c["submissions"][a["id"]][uid]
        s.update(score=float(score), grade=f"{score:g}", entered_score=float(score),
                 entered_grade=f"{score:g}", workflow_state="graded", graded_at=when,
                 posted_at=when if posted else None,
                 grader_id=-a["id"] if auto else ME["id"],
                 grade_matches_current_submission=True)
        return s

    def comment(self, c, a, uid, author: dict, text: str, when: str) -> None:
        c["submissions"][a["id"]][uid]["submission_comments"].append({
            "id": self.new_id(), "author_id": author["id"], "author_name": author["name"],
            "comment": text, "created_at": when, "edited_at": None,
            "author": {"id": author["id"], "display_name": author["name"]}})

    def topic(self, c, title: str, message: str, when: str, announcement: bool = True) -> dict:
        tid = self.new_id()
        c["topics"][tid] = {
            "id": tid, "title": title, "message": message, "posted_at": when,
            "created_at": when, "delayed_post_at": None, "published": True,
            "is_announcement": announcement, "assignment_id": None,
            "author": {"id": ME["id"], "display_name": ME["name"]},
            "html_url": f"https://canvas.practice.invalid/courses/{c['id']}/discussion_topics/{tid}"}
        return c["topics"][tid]

    def page(self, c, title: str, body: str, published: bool = True, front: bool = False) -> dict:
        slug = "-".join("".join(ch if ch.isalnum() else " " for ch in title.lower()).split())
        c["pages"][slug] = {"page_id": self.new_id(), "url": slug, "title": title, "body": body,
                            "published": published, "front_page": front,
                            "editing_roles": "teachers", "updated_at": _ago(self.now, 500),
                            "html_url": f"https://canvas.practice.invalid/courses/{c['id']}/pages/{slug}"}
        return c["pages"][slug]

    def module(self, c, name: str, items: list[tuple[str, object, str]], published=True) -> None:
        mid = self.new_id()
        rows = []
        for i, (kind, ref, title) in enumerate(items):
            row = {"id": self.new_id(), "module_id": mid, "position": i + 1, "title": title,
                   "type": kind, "indent": 0, "published": True}
            if kind == "Page":
                row["page_url"] = ref
            elif kind != "SubHeader":
                row["content_id"] = ref
            rows.append(row)
        c["modules"][mid] = {"id": mid, "name": name, "position": len(c["modules"]) + 1,
                             "published": published, "items": rows, "items_count": len(rows),
                             "state": "completed", "unlock_at": None, "prerequisite_module_ids": []}

    def file(self, name: str, payload: bytes, ctype: str, course: dict | None = None,
             folder: int | None = None) -> dict:
        fid = self.new_id()
        where = folder or (course["folder"] if course else 0)
        row = {"id": fid, "display_name": name, "filename": name, "content-type": ctype,
               "size": len(payload), "folder_id": where,
               "url": f"https://canvas.practice.invalid/files/{fid}/download",
               "updated_at": _ago(self.now, 1), "created_at": _ago(self.now, 1),
               "modified_at": _ago(self.now, 1), "mime_class": "file", "locked": False,
               "hidden": False}
        self.files[fid] = row
        self.blobs[fid] = payload
        if course is not None:
            course["files"].append(fid)
        return row

    def quiz(self, c, gid, name, points, due, questions, **more) -> tuple[dict, dict]:
        a = self.assignment(c, gid, name, points, due, ("online_quiz",))
        qid = self.new_id()
        a["quiz_id"] = qid
        c["quizzes"][qid] = {
            "id": qid, "title": name, "description": more.pop("description", ""),
            "quiz_type": "assignment", "points_possible": points, "assignment_id": a["id"],
            "assignment_group_id": gid, "due_at": a["due_at"], "lock_at": a["lock_at"],
            "unlock_at": None, "published": True, "time_limit": more.pop("time_limit", 45),
            "allowed_attempts": 1, "question_count": len(questions), "access_code": None,
            "shuffle_answers": True, "show_correct_answers": False, "scoring_policy": "keep_highest",
            "one_question_at_a_time": False, "html_url": a["html_url"].replace("assignments", "quizzes"),
            **more}
        c["questions"][qid] = []
        for i, (text, right, wrong, rate) in enumerate(questions):
            c["questions"][qid].append({
                "id": self.new_id(), "quiz_id": qid, "position": i + 1, "question_name": f"Question {i + 1}",
                "question_type": "multiple_choice_question", "question_text": f"<p>{text}</p>",
                "points_possible": points / len(questions), "correct_rate": rate,
                "answers": [{"id": self.new_id(), "text": right, "weight": 100}]
                + [{"id": self.new_id(), "text": w, "weight": 0} for w in wrong]})
        return a, c["quizzes"][qid]

    # ------------------------------------------------------------ the class
    def _ability(self, uids) -> dict[int, float]:
        out = {}
        for i, uid in enumerate(uids):
            out[uid] = min(0.99, max(0.55, self.rng.gauss(0.85, 0.08)))
        return out

    def _fill(self, c, a, ability: dict, graded: bool = True, skip=(), late=(),
              text=None, by_canvas: bool = False, posted: bool = True, turnaround_h: float = 60):
        due = datetime.strptime(a["due_at"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
        kind = a["submission_types"][0]
        for uid, level in ability.items():
            if uid in skip:
                continue
            before = self.rng.uniform(1, 40)
            when = due - timedelta(hours=before)
            if uid in late:
                when = due + timedelta(hours=self.rng.uniform(4, 26))
            if when > self.now:
                when = self.now - timedelta(hours=self.rng.uniform(1, 12))
            body = text(uid) if text else ""
            files = None
            if kind == "online_upload":
                name = f"{self.people[uid]['short_name'].lower()}-{a['name'].split()[0].lower()}.txt"
                f = self.file(name, (body or "Work file.").encode(), "text/plain")
                files, body = [dict(f)], ""
            stamp = when.strftime("%Y-%m-%dT%H:%M:%SZ")
            s = self.turn_in(c, a, uid, stamp, body, kind, files)
            s["late"] = uid in late
            if graded:
                raw = max(0.4, min(1.0, self.rng.gauss(level, 0.05)))
                score = round(raw * a["points_possible"] * 2) / 2
                at = when if by_canvas else min(self.now - timedelta(hours=1),
                                                max(when, due) + timedelta(hours=turnaround_h))
                self.grade(c, a, uid, min(score, a["points_possible"]),
                           at.strftime("%Y-%m-%dT%H:%M:%SZ"), posted=posted, auto=by_canvas)

    # ---------------------------------------------------------- the courses
    def _game(self) -> None:
        uids = [1001 + i for i in range(16)]
        c = self.course(GAME, "GDD 1313", "Introduction to Game Design", ["001", "300"], uids)
        c["syllabus_body"] = (
            "<h2>Late work</h2><p>Work turned in late loses 10% a day for two days, then closes.</p>"
            "<h2>Attendance</h2><p>Students are expected in class each week. A student who misses the "
            "first two weeks is reported as a no-show.</p>")
        ability = self._ability(uids)
        # Known trajectories, so each screen has someone real-looking to show.
        no_show, slipping, stopped, near, quiet = uids[15], uids[14], uids[13], uids[12], uids[11]
        ability[slipping], ability[stopped], ability[near] = 0.72, 0.78, 0.895
        c["enrollments"][no_show].update(last_activity_at=None, total_activity_time=0)
        c["enrollments"][stopped]["last_activity_at"] = _ago(self.now, 24 * 19)
        c["enrollments"][slipping]["last_activity_at"] = _ago(self.now, 24 * 8)
        self.cast = {"no_show": no_show, "slipping": slipping, "stopped": stopped,
                     "near": near, "quiet": quiet}
        journals = self.group(c, "Design Journals", 30)
        quizzes = self.group(c, "Quizzes", 20, drop=1)
        projects = self.group(c, "Projects", 50)

        prompts = ("A game I keep going back to", "Rules, goals and conflict", "Paper prototype notes",
                   "Playtest report", "Balancing one mechanic", "Level sketch", "Interface teardown",
                   "Difficulty and flow")

        def words(uid, topic):
            who = self.people[uid]["short_name"]
            lines = (
                f"For this journal I looked at {topic.lower()}. The rule that did the most work was the "
                "turn limit, because it made every move cost something.",
                "My first version was too easy. Two friends finished it in four minutes, so I cut the "
                "starting coins from ten to six and they had to plan.",
                "What I would change next is the scoring. Right now one player can sit still and still win.",
                f"- {who}")
            return "<p>" + "</p><p>".join(lines[: 4 if ability[uid] > 0.8 else 2]) + "</p>"

        for i, topic in enumerate(prompts):
            wk = i + 1 if i < 8 else i + 2
            a = self.assignment(c, journals, f"Journal {i + 1}: {topic}", 20, self.week(wk),
                                description=f"<p>Write about a page on {topic.lower()}. Name the game, "
                                            "the rule, and what changed when you tried it.</p>")
            skip = {no_show}
            if wk >= 6:
                skip |= {slipping} if wk % 2 == 0 else set()
            if wk >= 7:
                skip |= {stopped}
            self._fill(c, a, ability, skip=skip, late={uids[4]} if i % 3 == 0 else (),
                       text=lambda uid, t=topic: words(uid, t), turnaround_h=60 if i < 6 else 90)
            if i == 6:
                self.comment(c, a, uids[2], self.people[uids[2]],
                             "I redid the last part after class. Can you look at it again and tell me "
                             "if the menu section makes sense now?", _ago(self.now, 76))
            if i == 5:
                self.comment(c, a, uids[1], ME, "The spacing between rooms works. Label the exits.",
                             _ago(self.now, 24 * 20))
                self.comment(c, a, uids[1], self.people[uids[1]], "Thank you!", _ago(self.now, 24 * 19))
        # Turned in, waiting to be graded: one old batch and one new.
        a9 = self.assignment(c, journals, "Journal 9: Teaching without text", 20, self.week(9),
                             description="<p>Pick a level that teaches a rule without words. Show how.</p>")
        self._fill(c, a9, ability, graded=False, skip={no_show, stopped, slipping},
                   text=lambda uid: words(uid, "teaching without text"))
        a10 = self.assignment(c, journals, "Journal 10: Final project pitch", 20, self.week(11),
                              description="<p>One paragraph: the player, the goal, the twist.</p>")
        for uid in uids[:4]:
            self.turn_in(c, a10, uid, _ago(self.now, self.rng.uniform(3, 20)), words(uid, "my pitch"))

        bank = [("Which of these is a game mechanic?", "Rolling a die to move",
                 ["The color of the box", "The name of the hero", "The price"], 0.93),
                ("A dominant strategy is one that", "wins no matter what the others do",
                 ["always loses", "needs a partner", "takes the longest"], 0.71),
                ("Negative feedback loops in a game tend to", "pull players back together",
                 ["end the game early", "reward the leader", "make it louder"], 0.34),
                ("A playtester gets stuck. You should first", "watch and take notes",
                 ["tell them the answer", "stop the test", "change the rules"], 0.88),
                ("Which is an example of emergent play?", "Rocket jumping",
                 ["Reading the manual", "Choosing a save slot", "Watching the credits"], 0.62)]
        for n, wk in ((1, 3), (2, 6), (3, 9)):
            a, _q = self.quiz(c, quizzes, f"Quiz {n}", 25, self.week(wk, 4), bank)
            skip = {no_show} | ({stopped} if wk >= 7 else set())
            self._fill(c, a, ability, skip=skip, by_canvas=True)
            if n == 2:
                # A finished quiz sitting at zero.
                self.grade(c, a, uids[5], 0, _ago(self.now, 24 * 20), auto=True)

        proto = self.assignment(c, projects, "Project 1: Board game prototype", 100, self.week(5),
                                ("online_text_entry",),
                                description="<p>Build a paper board game and write up two playtests.</p>")
        self._rubric(c, proto, "Prototype rubric", (("Playable rules", 40), ("Playtest evidence", 40),
                                                     ("Clear write-up", 20)))
        self._fill(c, proto, ability, skip={no_show}, text=lambda uid: words(uid, "my prototype"),
                   turnaround_h=100)
        digital = self.assignment(c, projects, "Project 2: One-room level", 100, self.week(8),
                                  description="<p>One room, one rule, one surprise.</p>")
        self._fill(c, digital, ability, skip={no_show, stopped},
                   text=lambda uid: words(uid, "my level"), posted=False, turnaround_h=100)
        # Canvas filled this one in by itself: a check-in nobody was meant to submit.
        final = self.assignment(c, projects, "Milestone check-in", 50, self.week(9, 2), ("online_upload",))
        for uid in uids:
            s = self.grade(c, final, uid, 0, _ago(self.now, 24 * 5), auto=True)
            s["late_policy_status"] = "missing"
            s["missing"] = True
        self.assignment(c, projects, "Final project", 150, self.week(15, 2),
                        description="<p>Your finished game, with a short video.</p>")
        # A student already given time on something, by hand, in Canvas.
        oid = self.new_id()
        a10["has_overrides"] = True
        c["overrides"].setdefault(a10["id"], {})[oid] = {
            "id": oid, "assignment_id": a10["id"], "student_ids": [uids[6]], "title": "1 student",
            "due_at": utc(self.week(11) + timedelta(days=3)),
            "lock_at": utc(self.week(11) + timedelta(days=5)), "unlock_at": None,
            "all_day": False}

        for wk in (1, 2, 3, 5, 6, 9):
            self.topic(c, f"Week {wk}: what we're doing",
                       f"<p>This week we work on journal {wk}. Bring your notes to class.</p>",
                       utc(self.week(wk, 0), 8, 0))
        self.page(c, "Welcome to Game Design", "<h2>Start here</h2><p>Read the syllabus, then open "
                                               "Module 1.</p>", front=True)
        for wk in range(1, 11):
            p = self.page(c, f"Week {wk} notes", f"<h2>Week {wk}</h2><p>Notes and links for the week.</p>")
            due = [a for a in c["assignments"].values()
                   if a["due_at"] and self.week(wk, 0) <= _day(a["due_at"]) <= self.week(wk)]
            self.module(c, f"Week {wk}", [("Page", p["url"], p["title"])]
                        + [("Quiz", a["quiz_id"], a["name"]) if a.get("quiz_id")
                           else ("Assignment", a["id"], a["name"]) for a in due])

    def _rubric(self, c, a, title, rows) -> None:
        rid = self.new_id()
        crit = [{"id": f"_{self.new_id()}", "description": name, "long_description": "",
                 "points": float(pts),
                 "ratings": [{"id": f"r{self.new_id()}", "description": "Full marks", "points": float(pts)},
                             {"id": f"r{self.new_id()}", "description": "Partly there", "points": pts / 2},
                             {"id": f"r{self.new_id()}", "description": "Not shown", "points": 0.0}]}
                for name, pts in rows]
        c["rubrics"][rid] = {"id": rid, "title": title, "data": crit,
                             "points_possible": sum(p for _, p in rows)}
        a["rubric"] = crit
        a["rubric_settings"] = {"id": rid, "title": title, "points_possible": c["rubrics"][rid]["points_possible"]}
        a["use_rubric_for_grading"] = True

    def _model(self) -> None:
        uids = [1001 + i for i in list(range(8, 14)) + list(range(16, 26))]
        c = self.course(MODEL, "ART 2413", "3D Modeling I", ["001"], uids)
        c["syllabus_body"] = "<h2>Late work</h2><p>Late work loses 10% a day for two days.</p>"
        ability = self._ability(uids)
        away = uids[-1]
        ability[away] = 0.62
        c["enrollments"][away]["last_activity_at"] = _ago(self.now, 24 * 12)
        self.cast["away"] = away
        labs = self.group(c, "Modeling Labs", 60)
        crit = self.group(c, "Critiques", 40)
        names = ("Coffee mug", "Low-poly lamp", "Wooden crate", "Chess piece", "Desk scene",
                 "Hard-surface toy", "Organic form")
        for i, name in enumerate(names):
            a = self.assignment(c, labs, f"Lab {i + 1}: {name}", 50, self.week(i + 2, 4), ("online_upload",),
                                description="<p>Turn in your model and a note on your edge flow.</p>")
            self._rubric(c, a, f"Lab {i + 1} rubric", (("Form and proportion", 25), ("Topology", 15),
                                                      ("Presentation", 10)))
            skip = {away} if i >= 4 else set()
            self._fill(c, a, ability, skip=skip,
                       text=lambda uid, n=name: f"{n}: I kept the topology in quads and used a bevel on "
                                                "the hard edges. The base is one loop cut too heavy.")
            if i == 2:
                self.grade(c, a, uids[3], 55, _ago(self.now, 24 * 30))
        lab8 = self.assignment(c, labs, "Lab 8: Texture sheet", 50, self.week(9, 5), ("online_upload",))
        self._rubric(c, lab8, "Lab 8 rubric", (("UV layout", 25), ("Texture detail", 25)))
        self._fill(c, lab8, ability, graded=False, skip={away, uids[2]},
                   text=lambda uid: "Texture sheet with a 2K map. Seams are hidden along the back.")
        self.comment(c, lab8, uids[0], self.people[uids[0]],
                     "My file would not upload at first so I sent the zip. Does it open for you?",
                     _ago(self.now, 50))
        for n, wk in ((1, 5), (2, 8)):
            a = self.assignment(c, crit, f"Critique {n}", 40, self.week(wk, 3), ("discussion_topic",))
            t = self.topic(c, f"Critique {n}", "<p>Post your render and reply to two classmates.</p>",
                           utc(self.week(wk, 0), 9, 0), announcement=False)
            t["assignment_id"] = a["id"]
            a["discussion_topic"] = {"id": t["id"], "title": t["title"]}
            self._fill(c, a, ability, skip={away} if wk > 6 else set())
        self.assignment(c, labs, "Lab 9: Turntable", 50, self.week(11, 4), ("online_upload",))
        self.assignment(c, crit, "Final portfolio", 100, self.week(15, 2), ("online_upload",))
        for wk in (1, 2, 4, 5, 7, 8, 9, 10):
            self.topic(c, f"Lab notes, week {wk}", "<p>Files for this week's lab are in Modules.</p>",
                       utc(self.week(wk, 1), 9, 0))
        self.page(c, "Welcome to 3D Modeling", "<h2>Start here</h2><p>Install Blender first.</p>", front=True)

    def _foundations(self) -> None:
        uids = [1001 + i for i in range(18, 36)]
        c = self.course(FOUND, "IST 1124", "IT Foundations", ["300"], uids)
        ability = self._ability(uids)
        labs = self.group(c, "Publisher Labs", 50)
        tests = self.group(c, "Tests", 40)          # 90, on purpose
        for i in range(1, 9):
            a = self.assignment(c, labs, f"MyLab Chapter {i}", 30, self.week(i + 1), ("external_tool",))
            a["external_tool_tag_attributes"] = {"url": "https://publisher.practice.invalid/launch"}
            skip = set(uids[-3:]) if i >= 6 else {uids[0]}
            self._fill(c, a, ability, skip=skip, by_canvas=True)
            if i in (6, 7):
                for uid in uids[-3:]:
                    self.grade(c, a, uid, 0, _ago(self.now, 24 * 6), auto=True)
        bank = [("Which part holds data when the power is off?", "Solid-state drive",
                 ["RAM", "CPU cache", "Registers"], 0.81),
                ("A router's main job is to", "send traffic between networks",
                 ["store files", "print pages", "cool the case"], 0.77),
                ("Two-factor sign-in means", "a password and one more proof",
                 ["two passwords", "two people", "two computers"], 0.9),
                ("In binary, 1010 is", "10", ["8", "12", "5"], 0.41)]
        for n, wk in ((1, 4), (2, 8)):
            a, q = self.quiz(c, tests, f"Test {n}", 100, self.week(wk, 3), bank, time_limit=75)
            self._fill(c, a, ability, by_canvas=True)
            q["access_code"] = f"practice{n}"
        a, q = self.quiz(c, tests, "Test 3", 100, self.week(11, 3), bank, time_limit=75)
        q["access_code"] = "practice3"
        for wk in (1, 4, 8):
            self.topic(c, f"Test reminder, week {wk}", "<p>The test opens Monday.</p>",
                       utc(self.week(wk, 0), 9, 0))

    def _next_term(self) -> None:
        """Next term's copy of the game course, with what a course copy leaves behind."""
        old = terms.current_code(self.today)
        new = {"10": old[:4] + "30", "20": old[:4] + "30", "30": f"{int(old[:4]) + 1}10"}[old[4:]]
        uids = [1001 + i for i in range(30, 36)]
        c = self.course(NEXT, "GDD 1313", "Introduction to Game Design", ["001"], uids, new)
        start = self.end + timedelta(days=24)
        c.update(start_at=utc(start, 0, 0), end_at=utc(start + timedelta(weeks=TERM_WEEKS)),
                 workflow_state="unpublished")
        c["term"].update(start_at=c["start_at"], end_at=c["end_at"])
        for e in c["enrollments"].values():
            e.update(last_activity_at=None, total_activity_time=0)
        c["syllabus_body"] = f"<p>Welcome to {terms.label_for(old)}. Late work loses 10% a day.</p>"
        g = self.group(c, "Design Journals", 50)
        p = self.group(c, "Projects", 50)
        self.group(c, "Imported Assignments", 0)
        self.assignment(c, g, "Journal 1: A game I keep going back to", 20, self.week(1))
        self.assignment(c, g, "Journal 2: Rules, goals and conflict", 20, None)
        a = self.assignment(c, g, "Journal 3: Paper prototype notes", 20, start + timedelta(weeks=3))
        a["published"] = False
        self.assignment(c, p, "Project 1: Board game prototype", 100, start + timedelta(weeks=5))
        a, q = self.quiz(c, p, "Unit test", 100, start + timedelta(weeks=8), [])
        self.page(c, "Welcome", f"<p>Welcome to {terms.label_for(old)}!</p>", front=True)
        self.page(c, "Instructor notes", "<p>Old notes.</p>", published=False)

    # ------------------------------------------------------------ messages
    def thread(self, uid: int, cid: int, subject: str, turns: list[tuple[bool, str, float]],
               state: str = "unread") -> dict:
        """turns: (from_student, text, hours_ago), oldest first."""
        conv = self.new_id()
        c = self.courses[cid]
        msgs = [{"id": self.new_id(), "author_id": uid if theirs else ME["id"],
                 "created_at": _ago(self.now, hours), "body": text, "generated": False,
                 "attachments": [], "media_comment": None, "forwarded_messages": [],
                 "participating_user_ids": [uid, ME["id"]]}
                for theirs, text, hours in turns]
        msgs.reverse()
        self.conversations[conv] = {
            "id": conv, "subject": subject, "workflow_state": state,
            "context_code": f"course_{cid}", "context_name": c["name"],
            "audience": [uid], "audience_contexts": {"courses": {str(cid): ["StudentEnrollment"]}, "groups": {}},
            "participants": [{"id": uid, "name": self.people[uid]["name"], "full_name": self.people[uid]["name"]},
                             {"id": ME["id"], "name": ME["name"], "full_name": ME["name"]}],
            "messages": msgs, "private": True, "subscribed": True, "starred": False,
            "properties": ["last_author"] if msgs[0]["author_id"] == ME["id"] else []}
        return self.conversations[conv]

    def _inbox(self) -> None:
        g = sorted(self.courses[GAME]["enrollments"])
        m = sorted(self.courses[MODEL]["enrollments"])
        f = sorted(self.courses[FOUND]["enrollments"])
        asks = ("Hi, the starter file for the MyLab chapter 9 project isn't in Modules. Where do I find it?",
                "I can't find the starter file for chapter 9. Is it posted somewhere else?",
                "Where is the chapter 9 starter file? The link in the module goes nowhere.",
                "hello, is there a starter file for chapter 9? mine is missing",
                "The chapter 9 starter file link is broken for me. Can you send the file?")
        for i, text in enumerate(asks):
            self.thread(f[i], FOUND, "Chapter 9", [(True, text, 30 + i * 7)])
        self.thread(g[3], GAME, "Extension", [
            (True, "I had to work double shifts this week. Could I get a few more days on Journal 10?", 21)])
        self.thread(m[4], MODEL, "Lab 7 grade", [
            (True, "I got a 38 on lab 7 and I don't see which part lost points.", 74)], state="read")
        self.thread(g[7], GAME, "Missed class", [
            (True, "I was sick on Tuesday. What did I miss?", 130),
            (False, "Hope you're better. The notes are on the week 9 page, and Journal 9 is the only thing due.", 118)],
            state="read")
        self.thread(f[8], FOUND, "Test 3", [
            (True, "What is the access code for the test?", 5)])
        self.thread(m[1], MODEL, "Thanks", [
            (False, "Your chess piece file opens fine now.", 60), (True, "Great, thank you!", 58)], state="read")


def _day(iso: str) -> date:
    when = datetime.strptime(iso, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    try:
        from zoneinfo import ZoneInfo
        return when.astimezone(ZoneInfo("America/Chicago")).date()
    except Exception:  # noqa: BLE001
        return (when - timedelta(hours=6)).date()
