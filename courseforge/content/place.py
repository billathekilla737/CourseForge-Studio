"""Put one draft into the course: create the page, assignment, discussion or
quiz and its module item, then read it back.

Defaults to unpublished. A quiz is created unpublished, its questions posted
in the WRITE shape, and published only if asked and only if they read back
right. What was created is reported through `on_partial` at once, and a retry
passes it back as `resume`, so a try that failed halfway is finished rather than
made a second time. A syllabus draft replaces the
course's syllabus body (backed up locally first) and has no module item.
Module items go as JSON. Nothing here calls the confirm gate or the ledger;
the route does that around this call so the CLI and the tests can use it too.
"""
from __future__ import annotations

from datetime import datetime
from html import unescape
from pathlib import Path
from typing import Callable

from ..canvas import CanvasUnsure
from ..canvas_content import compare_questions
from . import check_quiz, generate
from .common import course_url, num, publish_word, quiet_log, same_text


def sentence(draft: dict, module_name: str | None, position, publish: bool, course_name: str) -> str:
    kind = draft.get("kind") or "page"
    title = draft.get("title") or "(untitled)"
    pub = publish_word(publish)
    where = ""
    if module_name:
        where = f" in module '{module_name}'"
        if position not in (None, ""):
            where += f" at position {position}"
    if kind == "syllabus":
        return (f"Replace the syllabus of {course_name} with the draft '{title}'. The current syllabus "
                "text is saved locally first, so this can be undone.")
    if kind == "quiz":
        n = len((draft.get("quiz") or {}).get("questions") or [])
        pts = num((draft.get("assignment") or {}).get("points"))
        rules = check_quiz.settings_words(check_quiz.quiz_settings(title, draft.get("quiz")))
        return (f"Create the {pub} quiz '{title}' with {n} questions worth {pts:g} points{where} in "
                f"{course_name}. Students get {rules}. Existing content is not touched.")
    if kind in ("assignment", "discussion"):
        pts = num((draft.get("assignment") or {}).get("points"))
        what = "assignment" if kind == "assignment" else ("graded discussion" if pts else "discussion")
        return (f"Create the {pub} {what} '{title}' worth {pts:g} points{where} in {course_name}. "
                "Existing content is not touched.")
    return f"Create the {pub} page '{title}'{where} in {course_name}. Existing content is not touched."


def _still_there(client, course_id, resume: dict | None, title: str) -> dict:
    """What an earlier try left in Canvas: {'id', 'url', 'html_url'}, or {}."""
    if not resume:
        return {}
    kind = resume.get("kind")
    lists = {"page": (client.pages, "title"), "assignment": (client.assignments_content, "name"),
             "discussion": (client.discussions, "title"), "quiz": (client.quizzes_content, "title")}
    read, field = lists[kind]
    rows = read(course_id)
    if resume.get("id"):
        same = "url" if kind == "page" else "id"
        want = str(resume.get(same) or "")
        return resume if any(str(r.get(same) or "") == want for r in rows) else {}
    # The last try never heard back, so nobody knows whether it was made.
    if any((r.get(field) or "").strip() == title for r in rows):
        raise ValueError(f"The last try didn't finish, and there is a {kind} called '{title}' in the course "
                         "that may be from it. Look at it in Canvas. Delete it there, or give this "
                         "draft another title, then place it again.")
    return {}


def _linked(client, course_id, module_id, item: dict) -> dict | None:
    """The module item an earlier try already added for this content."""
    key = "page_url" if item["type"] == "Page" else "content_id"
    return next((it for it in client.module_items(course_id, int(module_id))
                 if it.get("type") == item["type"] and str(it.get(key)) == str(item[key])), None)


def place(client, base_url: str, course_id, draft: dict, module_id=None, position=None,
          publish: bool = False, group: str | None = None, log: Callable | None = None,
          backup_dir: Path | None = None, resume: dict | None = None,
          on_partial: Callable[[dict], None] | None = None) -> dict:
    log = quiet_log(log)
    failures = generate.hard_failures(draft)
    if failures:
        raise ValueError("The draft still fails the style check and was not placed: " +
                         "; ".join(failures[:3]))
    kind = draft.get("kind") or "page"
    title = (draft.get("title") or "").strip()
    html = draft.get("html") or ""
    if not title or not html.strip():
        raise ValueError("The draft needs a title and a body before it can be placed.")
    if "[Paste the college" in unescape(html):
        raise ValueError("The syllabus still has the bracketed note where the college's accommodation line and "
                         "Section 504 paragraph go. Paste the college's own wording in, then place it.")
    out: dict = {"kind": kind, "title": title, "published": bool(publish), "module_id": module_id,
                 "item_id": None, "id": None, "url": None, "html_url": None, "mismatches": []}

    def group_id(name):
        if not name:
            return None
        return client.ensure_assignment_group(course_id, name).get("id")

    what = "page" if kind == "study-guide" else kind
    got = {} if kind == "syllabus" else _still_there(client, course_id, resume, title)
    if got:
        log(f"finishing the {what} the last try started")

    def made(call, ident="id"):
        """Create it, and put it on record before anything else can fail."""
        try:
            r = call()
        except CanvasUnsure:
            if on_partial:
                on_partial({"kind": what, "id": None})
            raise
        if on_partial:
            on_partial({"kind": what, "id": r.get(ident), "url": r.get("url"), "html_url": r.get("html_url")})
        return r

    item: dict | None = None
    if kind in ("page", "study-guide"):
        log(f"creating the {publish_word(publish)} page '{title}'")
        r = (client.update_page(course_id, got["url"], body=html, title=title, published=publish) if got else
             made(lambda: client.create_page(course_id, title, html, published=publish), "page_id"))
        out["id"], out["url"] = r.get("page_id"), r.get("url")
        out["html_url"] = r.get("html_url") or course_url(base_url, course_id, f"/pages/{r.get('url')}")
        back = client.page(course_id, r.get("url"))
        if not same_text(back.get("body") or "", html):
            out["mismatches"].append("the page body read back differs from the draft")
        if bool(back.get("published")) != bool(publish):
            out["mismatches"].append(f"the page read back as {publish_word(bool(back.get('published')))}")
        item = {"type": "Page", "page_url": r.get("url"), "title": title}

    elif kind == "syllabus":
        log("backing up the current syllabus, then replacing it")
        old = client.course_detail(course_id, include=["syllabus_body"]).get("syllabus_body") or ""
        if backup_dir is not None:
            Path(backup_dir).mkdir(parents=True, exist_ok=True)
            stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
            path = Path(backup_dir) / f"syllabus-{stamp}.html"
            path.write_text(old, encoding="utf-8")
            out["backup"] = str(path)
        client.update_course_content(course_id, syllabus_body=html)
        back = client.course_detail(course_id, include=["syllabus_body"]).get("syllabus_body") or ""
        if not same_text(back, html):
            out["mismatches"].append("the syllabus read back differs from the draft")
        out["id"] = str(course_id)
        out["html_url"] = course_url(base_url, course_id, "/assignments/syllabus")

    elif kind == "assignment":
        a = draft.get("assignment") or {}
        fields = {"name": title, "description": html, "points_possible": num(a.get("points")),
                  "published": bool(publish), "grading_type": "points"}
        subs = a.get("submission_types") or ["online_upload"]
        fields["submission_types"] = list(subs)
        gid = group_id(group or draft.get("group"))
        if gid:
            fields["assignment_group_id"] = gid
        log(f"creating the {publish_word(publish)} assignment '{title}' ({fields['points_possible']:g} points)")
        r = (client.update_assignment_content(course_id, got["id"], **fields) if got else
             made(lambda: client.create_assignment(course_id, **fields)))
        out["id"], out["html_url"] = r.get("id"), r.get("html_url")
        if num(r.get("points_possible"), -1) != fields["points_possible"]:
            out["mismatches"].append(f"points read back as {r.get('points_possible')}")
        if not same_text(r.get("description") or "", html):
            out["mismatches"].append("the description read back differs from the draft")
        item = {"type": "Assignment", "content_id": int(r["id"])}

    elif kind == "discussion":
        a = draft.get("assignment") or {}
        pts = num(a.get("points"))
        assignment = None
        if pts > 0:
            assignment = {"points_possible": pts, "grading_type": "points",
                          "submission_types": ["discussion_topic"]}
            gid = group_id(group or draft.get("group"))
            if gid:
                assignment["assignment_group_id"] = gid
        log(f"creating the {publish_word(publish)} discussion '{title}'")
        r = (client.update_discussion(course_id, got["id"], title=title, message=html, published=publish,
                                      assignment=assignment) if got else
             made(lambda: client.create_discussion(course_id, title, html, published=publish,
                                                   assignment=assignment)))
        out["id"], out["html_url"] = r.get("id"), r.get("html_url")
        if assignment and not (r.get("assignment") or {}).get("id"):
            out["mismatches"].append("Canvas returned no grading assignment for the discussion")
        if not same_text(r.get("message") or "", html):
            out["mismatches"].append("the message read back differs from the draft")
        item = {"type": "Discussion", "content_id": int(r["id"])}

    elif kind == "quiz":
        quiz = draft.get("quiz") or {}
        questions = list(quiz.get("questions") or [])
        rep = check_quiz.check(questions)
        if not rep["ok"]:
            raise ValueError("The quiz questions still have problems: " + "; ".join(rep["failed"][:3]))
        meta = {"title": title, "quiz_type": "assignment", "published": False,
                **check_quiz.quiz_settings(title, quiz)}
        if quiz.get("time_limit"):
            meta["time_limit"] = int(quiz["time_limit"])
        if quiz.get("shuffle_answers"):
            meta["shuffle_answers"] = True
        gid = group_id(group or draft.get("group"))
        if gid:
            meta["assignment_group_id"] = gid
        log(f"creating the quiz '{title}' unpublished, then {len(questions)} questions")
        if got:
            r = client.update_quiz_content(course_id, got["id"], **meta) or {}
            for old in client.quiz_questions(course_id, got["id"]):
                client.delete_quiz_question(course_id, got["id"], old["id"])
            r = {**got, **r, "id": got["id"]}
        else:
            r = made(lambda: client.create_quiz(course_id, **meta))
        qid = r["id"]
        client.update_quiz_content(course_id, qid, description=html)
        sent = [check_quiz.to_write_shape(q, n) for n, q in enumerate(questions, 1)]
        for shape in sent:
            client.create_quiz_question(course_id, qid, shape)
        wrong = compare_questions(sent, list(client.quiz_questions(course_id, qid)))
        if wrong:
            publish = out["published"] = False
            out["mismatches"].append("; ".join(wrong) + ". The quiz was left unpublished")
        if publish:
            log("publishing the quiz")
            client.update_quiz_content(course_id, qid, published=True)
        out["id"], out["html_url"] = qid, r.get("html_url")
        out["questions"] = len(questions)
        item = {"type": "Quiz", "content_id": int(qid)}
    else:
        raise ValueError(f"unknown draft kind {kind!r}")

    if item is not None and module_id:
        if position not in (None, ""):
            item["position"] = int(position)
        item["published"] = bool(publish)
        log("adding the module item")
        added = _linked(client, course_id, module_id, item) if got else None
        added = added or client.add_module_item(course_id, int(module_id), item)
        out["item_id"] = added.get("id")
        if not added.get("id"):
            out["mismatches"].append("Canvas returned no module item id")
    out["placed_at"] = datetime.now().astimezone().isoformat(timespec="seconds")
    return out
