"""The per-course build state: what this tool created, keyed by manifest key.

Ported from the state files of Push-CanvasPages.ps1 (canvas.state.<id>.json)
and Push-CanvasProject.ps1 (canvas.project.<id>.json), merged into one file
per course at data/<cid>/build/state.json.

    {
      "course_id": "12345",
      "pages":       {key: {"url": slug, "page_id": n, "title": "..."}},
      "modules":     {name: module_id},
      "items":       {"<module_id>::<page_url>": item_id},
      "assignments": {key: id}, "discussions": {key: id}, "quizzes": {key: id},
      "module_order": [names in the last rebuild],
      "built_modules": true when a project push rebuilt the modules,
      "built_module_ids": [ids of modules this tool created]
    }

`owns(state, course_id, modules)` is the module-wipe gate's evidence: every
module in the course now has to be one this tool created. A module it only put
a page into, or one added by hand since, is the instructor's.
"""
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

from .paths import BuildDir


def empty(course_id) -> dict:
    return {"course_id": str(course_id), "pages": {}, "modules": {}, "items": {},
            "assignments": {}, "discussions": {}, "quizzes": {}, "module_order": [],
            "built_modules": False, "built_module_ids": [], "updated_at": None}


def load(build: BuildDir) -> dict:
    raw = build.read_json(build.state_path)
    state = empty(build.course_id)
    if not isinstance(raw, dict):
        return state
    if raw.get("course_id") and str(raw["course_id"]) != build.course_id:
        raise ValueError(f"The state file {build.state_path} belongs to course "
                         f"{raw['course_id']}, not {build.course_id}. It was not used.")
    for key in state:
        if key in raw and raw[key] is not None:
            state[key] = raw[key]
    if "built_module_ids" not in raw and state["built_modules"]:
        # Before the ids were kept. `module_order` holds only what a rebuild
        # created; `modules` also holds ones a pages push borrowed.
        state["built_module_ids"] = [str(state["modules"][n]) for n in state["module_order"]
                                     if n in state["modules"]]
    # Pages written by the legacy script are {url, page_id, title} already; a
    # project state kept only the slug. Normalise to the dict form.
    for k, v in list(state["pages"].items()):
        if isinstance(v, str):
            state["pages"][k] = {"url": v, "page_id": None, "title": None}
    return state


def save(build: BuildDir, state: dict) -> Path:
    state["course_id"] = build.course_id
    state["updated_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    path = build.write_json(build.state_path, state)
    from .paths import notify
    notify(build.course_id)
    return path


def built(state: dict, module_id) -> None:
    ids = state.setdefault("built_module_ids", [])
    if str(module_id) not in ids:
        ids.append(str(module_id))


def owns(state: dict | None, course_id, modules: list[dict]) -> bool:
    """True when this tool created every module `course_id` has (the wipe gate)."""
    if not isinstance(state, dict):
        return False
    if str(state.get("course_id") or "") != str(course_id):
        return False
    ours = {str(i) for i in state.get("built_module_ids") or []}
    return bool(ours) and all(str(m.get("id")) in ours for m in modules)
