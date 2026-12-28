"""Build a project or capstone course from a project manifest (Push-CanvasProject.ps1).

Pages upsert by slug, the front page sets `default_view=wiki`, the syllabus
tab is written, assignments upsert by name with submission types and an
auto-created assignment group, graded discussions upsert by title, quizzes are
created unpublished, the questions posted as JSON in the WRITE shape, and
published only if asked. Modules are rebuilt in manifest order.

Two safety gates come first and before any write:

- modules. When the course has a module this tool did not create, refuse with a
  plain sentence unless the caller passed `rebuild_modules`. `skip_modules`
  sidesteps the rebuild and the gate for a content-only pass. The old list is
  saved to backups/ first, and prerequisites, opening dates and completion
  rules carry over to the new module of the same name.
- items. A page, assignment, discussion or quiz that has the manifest's title
  but is not on record as ours was made by somebody. It is not written over
  without `overwrite`. A quiz students have taken never has its questions
  replaced.

An item that is already in the course keeps the publish state it has, unless
`publish` is on.

Quiz PUTs carry one concern each (metadata, then description, then dates):
combined they can 400 on this instance (gotcha 12).
"""
from __future__ import annotations

import json
from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import Callable

from ..canvas_content import compare_questions, question_key, question_words
from . import check_quiz, manifest as mf
from .common import num, quiet_log, same_text
from . import state as statemod

NOTE_BOX = ('<div style="padding: 10px 12px; border-radius: 8px; background: #fff8e6; '
            'border-left: 4px solid #E9A821; font-size: 14px; color: #061E3F; margin-bottom: 12px;">'
            '<strong>{label}</strong> {note}</div>')


class ModuleWipeRefused(RuntimeError):
    """The course has modules this tool did not build. Nothing was written."""


class OverwriteRefused(RuntimeError):
    """Something in the course would be written over. Nothing was written."""


def _s(n: int, one: str, many: str = "") -> str:
    return f"{n} {one if n == 1 else (many or one + 's')}"


def _names(names: list[str], most: int = 6) -> str:
    return ", ".join(names[:most]) + (f" and {len(names) - most} more" if len(names) > most else "")


def module_gate(client, course_id, state: dict | None, rebuild_modules: bool = False,
                skip_modules: bool = False) -> dict:
    """Decide whether the module rebuild may run. Returns the facts either way;
    raises ModuleWipeRefused when it may not."""
    if skip_modules:
        return {"modules": None, "owned": False, "refused": False,
                "skipped": True, "sentence": "Modules are left untouched on this run."}
    existing = list(client.modules(course_id))
    owned = statemod.owns(state, course_id, existing)
    n = len(existing)
    refused = n > 0 and not owned and not rebuild_modules
    if refused:
        ours = {str(i) for i in (state or {}).get("built_module_ids") or []}
        theirs = [m.get("name") or "" for m in existing if str(m.get("id")) not in ours]
        sentence = (f"This course already has {n} module{'s' if n != 1 else ''}, and there is no "
                    f"record that this tool built {_names(theirs)}. Pushing the manifest would delete that "
                    "module structure and rebuild it from the manifest. Nothing has been written. "
                    "Choose 'Update content, leave modules alone' or turn on 'Rebuild modules' to "
                    "go ahead anyway.")
    elif n == 0:
        sentence = "The course has no modules yet; the manifest's modules will be created."
    elif owned:
        sentence = f"This tool built the {n} existing module{'s' if n != 1 else ''}; they are rebuilt in manifest order."
    else:
        sentence = (f"Rebuild modules is on: the {n} existing module{'s' if n != 1 else ''} will be "
                    "deleted and rebuilt from the manifest. Pages, assignments and quizzes survive; "
                    "only the module list changes.")
    facts = {"modules": n, "owned": owned, "refused": refused, "skipped": False,
             "rebuild_modules": bool(rebuild_modules), "sentence": sentence,
             "names": [m.get("name") for m in existing][:40]}
    if refused:
        exc = ModuleWipeRefused(sentence)
        exc.facts = facts  # type: ignore[attr-defined]
        raise exc
    return facts


def _by(rows, field) -> dict[str, dict]:
    return {(r.get(field) or "").strip(): r for r in rows if isinstance(r, dict)}


def _entries(manifest: dict, key: str) -> list[dict]:
    return [r for r in manifest.get(key) or [] if isinstance(r, dict)]


def _slug(p: dict) -> str:
    return str(p.get("slug") or mf.slugify(p.get("title") or ""))


def _live_quiz(client, course_id, quiz: dict, spec: dict, taken: set[str]) -> dict:
    """What replacing this quiz's questions would mean."""
    sent = [check_quiz.to_write_shape(q, n) for n, q in enumerate(spec.get("questions") or [], 1)]
    old = list(client.quiz_questions(course_id, quiz["id"]))

    def tally(rows):
        return Counter((question_key(q), question_words(q)) for q in rows)
    return {"questions": old, "same": tally(sent) == tally(old), "taken": str(quiz["id"]) in taken}


def match(client, course_id, manifest: dict, state: dict) -> dict:
    """Which live item each manifest entry means, whether it is on record as
    ours, and what would be lost. Reads only.

    By the id on record first, then by title: a renamed quiz is still that quiz."""
    assignments = client.assignments_content(course_id)
    live = {"assignments": (assignments, "name"),
            "discussions": (client.discussions(course_id), "title"),
            "quizzes": (client.quizzes_content(course_id), "title")}
    out: dict = {"pages": {}, "assignments": {}, "discussions": {}, "quizzes": {}, "foreign": [], "blocked": []}

    pages = {p.get("url"): p for p in client.pages(course_id)}
    known = state.get("pages") or {}
    for p in _entries(manifest, "pages"):
        slug = _slug(p)
        stored = (known.get(slug) or {}).get("url")
        hit = pages.get(stored) or pages.get(slug)
        ours = bool(hit and stored and hit.get("url") == stored)
        out["pages"][slug] = {"hit": hit, "ours": ours}
        if hit and not ours:
            out["foreign"].append(f"page '{hit.get('title') or p.get('title') or slug}'")

    taken = {str(a["quiz_id"]) for a in assignments
             if a.get("quiz_id") and a.get("has_submitted_submissions")}
    for bucket, (rows, field) in live.items():
        by_id = {str(r.get("id")): r for r in rows}
        by_title = _by(rows, field)
        ids = state.get(bucket) or {}
        for e in _entries(manifest, bucket):
            title = str(e.get(field) or "").strip()
            stored = str(ids.get(str(e.get("key"))) or "")
            hit = by_id.get(stored) or by_title.get(title)
            ours = bool(hit) and str(hit.get("id")) in {str(v) for v in ids.values()}
            got = {"hit": hit, "ours": ours}
            word = {"assignments": "assignment", "discussions": "discussion", "quizzes": "quiz"}[bucket]
            if hit and bucket == "quizzes":
                got.update(_live_quiz(client, course_id, hit, e, taken))
                if got["taken"] and not got["same"]:
                    out["blocked"].append(title)
            if hit and not ours:
                out["foreign"].append(f"{word} '{title}'")
            out[bucket][str(e.get("key"))] = got
    return out


def overwrite_gate(found: dict, overwrite: bool = False) -> dict:
    """Refuse to write over what this tool did not make, and to replace the
    questions of a quiz students have taken."""
    if found["blocked"]:
        sentence = (f"Students have already taken {_names(found['blocked'])}, so its questions can't be "
                    "replaced. Nothing has been written. Take it out of the manifest, or give it a new "
                    "title to make a second quiz.")
    elif found["foreign"] and not overwrite:
        n = len(found["foreign"])
        sentence = (f"{_s(n, 'item')} in the course {'has' if n == 1 else 'have'} the same name as something in "
                    f"the manifest, and there is no record that this tool made {'it' if n == 1 else 'them'}: "
                    f"{_names(found['foreign'])}. Pushing would write over {'it' if n == 1 else 'them'}. Nothing "
                    "has been written. Turn on 'Write over items with the same name' to go ahead, or "
                    "rename them in the manifest.")
    else:
        return {"refused": False, "sentence": ""}
    return {"refused": True, "sentence": sentence}


def _titles(manifest: dict) -> set[str]:
    """Every title the manifest's modules will list."""
    named = {("Page", _slug(p)): p.get("title") for p in _entries(manifest, "pages")}
    for typ, bucket, field in (("Assignment", "assignments", "name"), ("Discussion", "discussions", "title"),
                               ("Quiz", "quizzes", "title")):
        named.update({(typ, str(e.get("key"))): e.get(field) for e in _entries(manifest, bucket)})
    out = set()
    for m in _entries(manifest, "modules"):
        for it in m.get("items") or []:
            key = (it.get("type"), str(it.get("slug") if it.get("type") == "Page" else it.get("key")))
            out.add(str(it.get("title") or named.get(key) or "").strip().casefold())
    return out


def _old_modules(client, course_id) -> list[dict]:
    """The module list with its items, prerequisites and rules."""
    rows = []
    for m in client.modules(course_id, include_items=True):
        # Canvas leaves the items out of a long module.
        if m.get("items") is None and (m.get("items_count") or 0) > 0:
            m = {**m, "items": list(client.module_items(course_id, m["id"]))}
        rows.append(m)
    return rows


def _module_losses(old: list[dict], manifest: dict) -> list[str]:
    """What a rebuild drops, in words."""
    keep = _titles(manifest)
    names = {str(m.get("name") or "").strip() for m in _entries(manifest, "modules")}
    gone = [it.get("title") or it.get("type") or "" for m in old for it in m.get("items") or []
            if it.get("type") != "SubHeader" and str(it.get("title") or "").strip().casefold() not in keep]
    out = []
    if gone:
        out.append(f"{_s(len(gone), 'item')} the manifest doesn't list ({_names(gone)}) "
                   f"{'leaves' if len(gone) == 1 else 'leave'} the module list")
    ruled = [m.get("name") or "" for m in old if str(m.get("name") or "").strip() not in names and (
        m.get("prerequisite_module_ids") or m.get("unlock_at")
        or any(it.get("completion_requirement") for it in m.get("items") or []))]
    if ruled:
        out.append(f"the prerequisites, opening dates and completion rules of {_names(ruled)} are lost")
    return out


def _stash(backup_dir: Path | None, name: str, payload) -> None:
    """Keep what is about to be replaced. Failing to is a reason to stop."""
    if backup_dir is None:
        return
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    folder = Path(backup_dir)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{name}-{stamp}.json").write_text(
        json.dumps(payload, indent=2, ensure_ascii=False, default=str), encoding="utf-8")


def plan(client, course_id, manifest: dict, root: Path, state: dict, publish: bool = False,
         skip_modules: bool = False, rebuild_modules: bool = False, overwrite: bool = False) -> dict:
    """The dry run. Reads the course's pages, assignments, discussions, quizzes
    and modules to say create vs update per slot; writes nothing."""
    pub = "published" if publish else "unpublished"
    try:
        gate = module_gate(client, course_id, state, rebuild_modules, skip_modules)
    except ModuleWipeRefused as exc:
        gate = exc.facts  # type: ignore[attr-defined]

    found = match(client, course_id, manifest, state)
    over = overwrite_gate(found, overwrite)
    if over["refused"]:
        gate = {**gate, "refused": True, "over": True,
                "sentence": over["sentence"] if not gate["refused"]
                else gate["sentence"] + " " + over["sentence"]}

    def action(bucket, key):
        return "update" if (found[bucket].get(str(key)) or {}).get("hit") else "create"

    def not_ours(bucket, key):
        got = found[bucket].get(str(key)) or {}
        return "writes over one this tool did not make" if got.get("hit") and not got["ours"] else ""

    def why(*bits):
        return "; ".join(b for b in bits if b)

    rows: list[dict] = []
    for p in _entries(manifest, "pages"):
        slug = _slug(p)
        path = mf.resolve_file(p, root)
        ok = p.get("html") is not None or (path is not None and path.is_file())
        rows.append({"kind": "page", "key": slug, "title": p.get("title") or "",
                     "action": "skip" if not ok else action("pages", slug),
                     "reason": not_ours("pages", slug) if ok else f"missing file: {path}",
                     "front_page": bool(p.get("front_page"))})
    if manifest.get("syllabus_file") or manifest.get("syllabus_html") is not None:
        rows.append({"kind": "syllabus", "key": "syllabus", "title": "Syllabus tab",
                     "action": "update", "reason": "replaces the syllabus body"})
    for a in _entries(manifest, "assignments"):
        name = a.get("name") or ""
        rows.append({"kind": "assignment", "key": a.get("key"), "title": name,
                     "action": action("assignments", a.get("key")),
                     "points": a.get("points"), "group": a.get("group"),
                     "reason": why(not_ours("assignments", a.get("key")),
                                   ", ".join(a.get("submission_types") or []))})
    for d in _entries(manifest, "discussions"):
        title = d.get("title") or ""
        rows.append({"kind": "discussion", "key": d.get("key"), "title": title,
                     "action": action("discussions", d.get("key")),
                     "points": d.get("points"),
                     "reason": why(not_ours("discussions", d.get("key")),
                                   "graded discussion" if d.get("points") else "discussion")})
    replaced = 0
    for q in _entries(manifest, "quizzes"):
        title = q.get("title") or ""
        rep = check_quiz.check(list(q.get("questions") or []))
        got = found["quizzes"].get(str(q.get("key"))) or {}
        gone = len(got.get("questions") or []) if got.get("hit") and not got.get("same") else 0
        replaced += gone
        rows.append({"kind": "quiz", "key": q.get("key"), "title": title,
                     "action": action("quizzes", q.get("key")),
                     "points": rep["points"], "questions": rep["count"], "group": q.get("group"),
                     "deletes": gone,
                     "reason": (why(not_ours("quizzes", q.get("key")),
                                    f"deletes its {_s(gone, 'question')}" if gone else "",
                                    f"{rep['count']} questions",
                                    check_quiz.settings_words(check_quiz.quiz_settings(title, q)))
                                if rep["ok"] else "; ".join(rep["failed"][:2])),
                     "ok": rep["ok"]})
    modules = [{"name": m.get("name"), "items": len(m.get("items") or [])} for m in _entries(manifest, "modules")]
    counts = {"create": sum(r["action"] == "create" for r in rows),
              "update": sum(r["action"] == "update" for r in rows),
              "skip": sum(r["action"] == "skip" for r in rows)}
    parts = [f"create {counts['create']} item(s) ({pub}) and update {counts['update']}"
             + ("" if publish or not counts["update"] else ", which stay published or unpublished as they are")]
    if replaced:
        names = [r["title"] for r in rows if r.get("deletes")]
        parts.append(f"delete {_s(replaced, 'question')} from {_names(names)} and put the manifest's in "
                     "(a copy is saved on this computer first)")
    if found["foreign"]:
        parts.append(f"write over {_s(len(found['foreign']), 'item')} this tool did not make: "
                     + _names(found["foreign"]))
    if skip_modules:
        parts.append("leave the modules alone")
    elif gate.get("modules"):
        parts.append(f"delete the {gate['modules']} existing module(s) and rebuild {len(modules)} from the manifest")
    else:
        parts.append(f"create {len(modules)} module(s)")
    losses: list[str] = []
    if not skip_modules and gate.get("modules"):
        losses = _module_losses(_old_modules(client, course_id), manifest)
        if losses and not gate["refused"]:
            gate["sentence"] += " " + "; ".join(losses)[0].upper() + "; ".join(losses)[1:] + "."
    sentence = ("Push the project manifest: " + ", ".join(parts) +
                (". In the rebuild, " + "; ".join(losses) if losses else "") +
                ". No page, assignment, discussion or quiz is deleted.")
    return {"mode": "project", "publish": publish, "rows": rows, "modules": modules,
            "counts": counts, "gate": gate, "skip_modules": skip_modules,
            "rebuild_modules": rebuild_modules, "sentence": sentence, "overwrite": overwrite,
            "foreign": found["foreign"], "losses": losses,
            "keys": sorted(str(r.get("key") or r["title"]) for r in rows if r["action"] != "skip")}


def apply(client, course_id, manifest: dict, root: Path, state: dict, publish: bool,
          log: Callable | None = None, skip_modules: bool = False, rebuild_modules: bool = False,
          on_state: Callable[[dict], None] | None = None, backup_dir: Path | None = None,
          overwrite: bool = False) -> dict:
    log = quiet_log(log)
    save = on_state or (lambda s: None)
    for k in ("pages", "assignments", "discussions", "quizzes", "modules"):
        state.setdefault(k, {})
    # Both gates, again, right before the first write.
    gate = module_gate(client, course_id, state, rebuild_modules, skip_modules)
    found = match(client, course_id, manifest, state)
    over = overwrite_gate(found, overwrite)
    if over["refused"]:
        raise OverwriteRefused(over["sentence"])
    for q in _entries(manifest, "quizzes"):
        rep = check_quiz.check(list(q.get("questions") or []))
        if not rep["ok"]:
            raise ValueError(f"quiz '{q.get('title')}' has question problems: " + "; ".join(rep["failed"][:3]))
    if found["foreign"]:
        _stash(backup_dir, "overwritten", {
            "pages": [client.page(course_id, g["hit"]["url"]) for g in found["pages"].values()
                      if g["hit"] and not g["ours"]],
            **{b: [g["hit"] for g in found[b].values() if g["hit"] and not g["ours"]]
               for b in ("assignments", "discussions", "quizzes")}})

    def pub(hit) -> dict:
        """New things are unpublished unless asked; live things are left alone."""
        return {"published": publish} if publish or not hit else {}

    result: dict = {"pages": [], "syllabus": False, "assignments": [], "discussions": [],
                    "quizzes": [], "modules": [], "mismatches": [], "publish": publish, "gate": gate}
    total = (len(_entries(manifest, "pages")) + len(_entries(manifest, "assignments")) +
             len(_entries(manifest, "discussions")) + len(_entries(manifest, "quizzes")) +
             (0 if skip_modules else len(_entries(manifest, "modules"))) + 1)
    step = 0

    # ---- 1) pages (PUT by slug = upsert) -----------------------------------
    front = False
    for p in _entries(manifest, "pages"):
        step += 1
        title = p.get("title") or ""
        slug = _slug(p)
        log(f"page '{title}'", step, total)
        body = mf.body_of(p, root)
        hit = found["pages"][slug]["hit"]
        r = client.update_page(course_id, (hit or {}).get("url") or slug, body=body, title=title, **pub(hit),
                               front_page=True if p.get("front_page") else None)
        url = r.get("url") or slug
        state["pages"][slug] = {"url": url, "page_id": r.get("page_id"), "title": title}
        result["pages"].append({"slug": url, "title": title})
        front = front or bool(p.get("front_page"))
        try:
            back = client.page(course_id, url)
            if not same_text(back.get("body") or "", body):
                result["mismatches"].append(f"page '{title}': body read back differs")
        except Exception as exc:  # noqa: BLE001
            result["mismatches"].append(f"page '{title}': could not read back ({exc})")
        save(state)
    if front:
        client.update_course_content(course_id, default_view="wiki")
        log("front page set as the course landing view")

    # ---- 2) syllabus ------------------------------------------------------
    step += 1
    if manifest.get("syllabus_file") or manifest.get("syllabus_html") is not None:
        log("syllabus tab", step, total)
        body = mf.body_of({"file": manifest.get("syllabus_file"), "html": manifest.get("syllabus_html")}, root)
        if backup_dir is not None:
            try:
                old = client.course_detail(course_id, include=["syllabus_body"]).get("syllabus_body") or ""
                stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
                Path(backup_dir).mkdir(parents=True, exist_ok=True)
                (Path(backup_dir) / f"syllabus-{stamp}.html").write_text(old, encoding="utf-8")
            except Exception as exc:  # noqa: BLE001
                log(f"could not back up the old syllabus ({exc})")
        client.update_course_content(course_id, syllabus_body=body)
        back = client.course_detail(course_id, include=["syllabus_body"]).get("syllabus_body") or ""
        if not same_text(back, body):
            result["mismatches"].append("syllabus: body read back differs")
        result["syllabus"] = True

    # ---- 3) assignment groups + assignments (upsert by name) ---------------
    groups: dict[str, int] = {}
    for g in client.assignment_groups(course_id):
        groups[(g.get("name") or "").strip().lower()] = g.get("id")

    def group_id(name: str | None):
        if not name:
            return None
        key = name.strip().lower()
        if key not in groups:
            g = client.create_assignment_group(course_id, name)
            groups[key] = g.get("id")
            log(f"created assignment group '{name}'")
        return groups[key]

    for a in _entries(manifest, "assignments"):
        step += 1
        name = a.get("name") or ""
        log(f"assignment '{name}'", step, total)
        fields = {"name": name, "description": mf.body_of(a, root),
                  "points_possible": num(a.get("points"))}
        if a.get("due_at"):
            fields["due_at"] = a["due_at"]
        gid = group_id(a.get("group"))
        if gid:
            fields["assignment_group_id"] = gid
        if a.get("submission_types"):
            fields["submission_types"] = list(a["submission_types"])
        hit = found["assignments"][str(a.get("key"))]["hit"]
        fields.update(pub(hit))
        r = (client.update_assignment_content(course_id, hit["id"], **fields) if hit
             else client.create_assignment(course_id, **fields))
        state["assignments"][str(a.get("key"))] = r.get("id")
        result["assignments"].append({"key": a.get("key"), "id": r.get("id"), "name": name,
                                      "action": "update" if hit else "create"})
        if num(r.get("points_possible"), -1) != num(a.get("points")):
            result["mismatches"].append(f"assignment '{name}': points read back as {r.get('points_possible')}")
        save(state)

    # ---- 4) graded discussions (upsert by title) ---------------------------
    for d in _entries(manifest, "discussions"):
        step += 1
        title = d.get("title") or ""
        log(f"discussion '{title}'", step, total)
        message = mf.body_of(d, root)
        if d.get("note"):
            message = NOTE_BOX.format(label=d.get("note_label") or "This week's milestone:",
                                      note=d["note"]) + message
        assignment = None
        if d.get("points") is not None:
            assignment = {"points_possible": num(d.get("points")), "grading_type": "points",
                          "submission_types": ["discussion_topic"]}
            if d.get("due_at"):
                assignment["due_at"] = d["due_at"]
        hit = found["discussions"][str(d.get("key"))]["hit"]
        if hit:
            r = client.update_discussion(course_id, hit["id"], title=title, message=message,
                                         assignment=assignment, **pub(hit))
        else:
            r = client.create_discussion(course_id, title, message, published=publish,
                                         assignment=assignment)
        state["discussions"][str(d.get("key"))] = r.get("id")
        result["discussions"].append({"key": d.get("key"), "id": r.get("id"), "title": title,
                                      "action": "update" if hit else "create"})
        if assignment and not (r.get("assignment") or {}).get("id"):
            result["mismatches"].append(f"discussion '{title}': Canvas returned no grading assignment")
        save(state)

    # ---- 5) quizzes (created unpublished; questions rebuilt; one concern per PUT)
    for q in _entries(manifest, "quizzes"):
        step += 1
        title = q.get("title") or ""
        questions = list(q.get("questions") or [])
        log(f"quiz '{title}' ({len(questions)} questions)", step, total)
        meta = {"title": title, "quiz_type": "assignment", **check_quiz.quiz_settings(title, q)}
        if q.get("time_limit"):
            meta["time_limit"] = int(q["time_limit"])
        if q.get("shuffle_answers"):
            meta["shuffle_answers"] = True
        gid = group_id(q.get("group"))
        if gid:
            meta["assignment_group_id"] = gid
        desc = mf.body_of(q, root) if mf.has_body(q) else ""
        got = found["quizzes"][str(q.get("key"))]
        hit = got["hit"]
        live = bool(hit and hit.get("published"))
        refill = not hit or not got["same"]
        if hit:
            qid = hit["id"]
            if refill:
                _stash(backup_dir, f"quiz-{qid}", {"quiz": hit, "questions": got["questions"]})
                if live:
                    client.update_quiz_content(course_id, qid, published=False)
            client.update_quiz_content(course_id, qid, **meta)
            if refill:
                for old in got["questions"]:
                    client.delete_quiz_question(course_id, qid, old["id"])
        else:
            r = client.create_quiz(course_id, published=False, **meta)
            qid = r["id"]
        # On record now: a quiz that fails halfway is still ours to finish.
        state["quizzes"][str(q.get("key"))] = qid
        save(state)
        if desc:
            client.update_quiz_content(course_id, qid, description=desc)
        if q.get("due_at"):
            client.update_quiz_content(course_id, qid, due_at=q["due_at"])
        sent = [check_quiz.to_write_shape(qq, n) for n, qq in enumerate(questions, 1)]
        if refill:
            for shape in sent:
                client.create_quiz_question(course_id, qid, shape)
        wrong = compare_questions(sent, list(client.quiz_questions(course_id, qid)))
        if wrong:
            result["mismatches"].append(f"quiz '{title}': {'; '.join(wrong)}. "
                                        + ("It was left unpublished" if refill else "Check it in Canvas"))
        elif publish or (live and refill):
            client.update_quiz_content(course_id, qid, published=True)
        result["quizzes"].append({"key": q.get("key"), "id": qid, "title": title,
                                  "questions": len(questions), "action": "update" if hit else "create"})

    # ---- 6) modules (rebuild from scratch) ---------------------------------
    if skip_modules:
        log("modules left untouched")
    else:
        before = _old_modules(client, course_id)
        if before:
            _stash(backup_dir, "modules", before)
        for m in before:
            client.delete_module(course_id, m["id"])
        state["modules"] = {}
        state["built_module_ids"] = []
        was = {str(m.get("name") or "").strip(): m for m in before}
        new_ids = {}
        state["module_order"] = []
        log("cleared the existing modules")
        for pos, m in enumerate(_entries(manifest, "modules"), 1):
            step += 1
            name = m.get("name") or f"Module {pos}"
            log(f"module '{name}'", step, total)
            mod = client.create_module(course_id, name, position=pos, published=publish)
            mid = mod["id"]
            statemod.built(state, mid)
            state["modules"][name] = mid
            state["module_order"].append(name)
            save(state)
            old = was.get(name.strip()) or {}
            if old:
                new_ids[str(old["id"])] = mid
            rules = {(o.get("type"), str(o.get("page_url") or o.get("content_id"))): o["completion_requirement"]
                     for o in old.get("items") or [] if o.get("completion_requirement")}
            placed = 0
            for it in m.get("items") or []:
                t = it.get("type")
                item: dict | None = None
                if t == "Page":
                    entry = state["pages"].get(str(it.get("slug")))
                    if entry:
                        item = {"type": "Page", "page_url": entry["url"]}
                elif t in ("Assignment", "Discussion", "Quiz"):
                    bucket = {"Assignment": "assignments", "Discussion": "discussions", "Quiz": "quizzes"}[t]
                    cid = state[bucket].get(str(it.get("key")))
                    if cid:
                        item = {"type": t, "content_id": int(cid)}
                elif t == "SubHeader":
                    item = {"type": "SubHeader", "title": it.get("title") or ""}
                if item is None:
                    result["mismatches"].append(f"module '{name}': could not resolve {t} {it.get('slug') or it.get('key') or ''}")
                    continue
                if it.get("indent") is not None:
                    item["indent"] = int(it["indent"])
                if publish or it.get("type") not in ("Page", "Assignment", "Discussion", "Quiz"):
                    item["published"] = bool(publish)
                rule = rules.get((t, str(item.get("page_url") or item.get("content_id"))))
                if rule:
                    item["completion_requirement"] = {k: rule[k] for k in ("type", "min_score")
                                                      if rule.get(k) is not None}
                client.add_module_item(course_id, mid, item)
                placed += 1
            result["modules"].append({"name": name, "id": mid, "items": placed})
        # After every module exists, because a prerequisite names another one.
        for m in before:
            mid = new_ids.get(str(m.get("id")))
            if not mid:
                continue
            carry = {}
            needs = [new_ids[str(x)] for x in m.get("prerequisite_module_ids") or [] if str(x) in new_ids]
            if needs:
                carry["prerequisite_module_ids"] = needs
            if len(needs) < len(m.get("prerequisite_module_ids") or []):
                result["mismatches"].append(f"module '{m.get('name')}': a prerequisite was not rebuilt, so set it again")
            for k in ("unlock_at", "require_sequential_progress"):
                if m.get(k):
                    carry[k] = m[k]
            if m.get("published") and not publish:
                carry["published"] = True
            if carry:
                client.update_module(course_id, mid, **carry)
        state["built_modules"] = True
        save(state)

    log("done", total, total)
    result["count"] = (len(result["pages"]) + len(result["assignments"]) + len(result["discussions"])
                       + len(result["quizzes"]) + (1 if result["syllabus"] else 0))
    return result
