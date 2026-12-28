"""A Studio with invented students and no Canvas behind it, for the browser tests.

    python tests/browser/serve.py 8931

Everything lives in a temporary folder that goes when the process ends.
"""
import datetime
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
_home = tempfile.TemporaryDirectory()
os.environ.update(CANVAS_TOKEN="fake", HOME=_home.name, XDG_CONFIG_HOME=_home.name,
                  USERPROFILE=_home.name, LOCALAPPDATA=_home.name, APPDATA=_home.name)

from courseforge import llm, server  # noqa: E402
from courseforge.config import Config  # noqa: E402

NAMES = {"101": "Ann Able", "102": "Bob Baker", "103": "Cy Carter", "104": "Dee Dunn"}


class FakeCanvas:
    def __getattr__(self, name):
        def call(*_a, **_k):
            if name == "courses":
                return [{"id": 1, "name": "Course One", "term": {"name": "T"}}]
            if name == "whoami":
                return {"id": 999, "name": "Instructor"}
            if name in ("submissions", "assignments", "students", "quiz_submissions", "user_files"):
                return []
            raise server.CanvasError(404, "fake: no " + name)
        return call


def rubric(ids, points):
    return [{"id": i, "label": "Row " + i, "points": float(p), "ratings": []}
            for i, p in zip(ids, points)]


def seed(store, aid, name, rows, scores):
    people, drafts = {}, {}
    for i, (uid, who) in enumerate(NAMES.items()):
        in_ = scores[i] is not None
        people[uid] = {
            "user_id": uid, "name": who, "sortable_name": who, "pseudonym": f"S-{i:03d}",
            "status": "submitted" if in_ else "unsubmitted", "words": 5, "filenames": [],
            "parts": [{"label": "Text", "kind": "text", "note": "", "words": 3,
                       "text": f"{name} work of {who}", "path": None, "data": None}] if in_ else [],
            "submitted_at": "2026-12-01T00:00:00Z"}
        if in_:
            drafts[uid] = {"user_id": uid, "source": "claude", "total": sum(scores[i]),
                           "scores": dict(zip([r["id"] for r in rows], scores[i])),
                           "comment": f"{name} comment for {who}", "rationales": {}}
    total = sum(r["points"] for r in rows)
    store.write(store.assignment_dir(1, aid) / "assignment.json",
                {"id": aid, "name": name, "points_possible": total, "rubric": []})
    store.save_extracted(1, aid, people)
    store.save_draft(1, aid, {
        "assignment_name": name, "rubric": rows, "points_possible": total, "students": drafts,
        "synced_at": datetime.datetime.now().isoformat(timespec="seconds")})


def main() -> None:
    cfg = Config()
    cfg.data_dir = str(Path(_home.name) / "data")
    cfg.port = int(sys.argv[1])
    cfg.base_url = "https://canvas.invalid"
    cfg.humanize_auto_update = False
    cfg.allow_canvas_writes = False
    cfg.assignment_max_age_min = 100000
    llm.doctor = lambda *a, **k: {"logged_in": True}
    srv, app = server.build_server(cfg)
    app._client = FakeCanvas()
    seed(app.store, 11, "Essay A", rubric(["c1", "c2"], [10, 10]), [(9, 9), (2, 3), (7, 7), (5, 5)])
    seed(app.store, 12, "Quiz B", rubric(["x1", "x2"], [50, 50]),
         [(40, 40), (30, 30), (20, 20), (10, 10)])
    seed(app.store, 13, "Half points", rubric(["h1", "h2"], [2.5, 0.5]),
         [(2.5, 0.5), (1.5, 0.5), (1, 0), None])
    print("READY", flush=True)
    srv.serve_forever()


if __name__ == "__main__":
    main()
