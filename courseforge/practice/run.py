"""Start the Studio against the practice college.

Its data folder is its own, inside the system's temporary folder, and is
emptied each time, so nothing practised here can mix with a real course.
"""
from __future__ import annotations

import shutil
import socket
import tempfile
from pathlib import Path

from .. import server
from ..config import Config
from .canvas import BASE, PracticeCanvas, PracticeClient

FOLDER = "courseforge-practice"


def practice_config(port: int = 8901, folder: Path | None = None) -> Config:
    """A config that cannot reach the real one: other data, no token, no updates."""
    cfg = Config()
    cfg.data_dir = str(Path(folder) if folder else Path(tempfile.gettempdir()) / f"{FOLDER}-{port}")
    cfg.port = port
    cfg.base_url = BASE
    cfg.check_updates = False
    cfg.humanize_auto_update = False
    cfg.practice = True
    cfg.has_token = lambda: True
    cfg.token = lambda: "practice"
    cfg.save_token = lambda _token: Path("practice")
    return cfg


def build(cfg: Config, world=None):
    """(server, app, practice canvas) ready to serve. Nothing here opens a socket to Canvas."""
    back = PracticeCanvas(world)
    cfg.client_factory = lambda: PracticeClient(back)
    srv, app = server.build_server(cfg)
    app.practice = back
    return srv, app, back


def seed(app) -> None:
    """A little history of the instructor's own, so no screen opens empty."""
    from datetime import timedelta

    from ..desk.books import Book
    world = app.practice.world
    today = world.today

    def day(n):
        return (today + timedelta(days=n)).isoformat()
    rows = {
        "practice1": ("Sign the attendance roster: IT Foundations", day(-2), "4103", ""),
        "practice2": ("Send the division chair next term's schedule changes", day(1), "", "noon"),
        "practice3": ("Match the publisher's grades to Canvas: IT Foundations", day(5), "4103", ""),
        "practice4": ("Turn in the work-study time sheet", day(8), "", ""),
        "practice5": ("File final grades: Introduction to Game Design", (world.end + timedelta(days=3)).isoformat(),
                      "4101", "noon")}
    Book(app, "duties").put_many({k: {
        "title": title, "due": due, "course_id": cid, "time": clock, "done": "", "source": "", "lead": 0, "link": "",
        "repeat": "monthly" if k == "practice4" else "", "steps": [], "note": ""} for k, (title, due, cid, clock) in rows.items()})
    who = world.people[world.cast["stopped"]]
    Book(app, "contacts").put("practice1", user_id=str(who["id"]), name=who["name"], course_id="4101", how="phone",
                              about="Called about the missing journals. Started a new job, wants to finish.",
                              outcome="Will turn in Journal 8 by Friday.", at=day(-9), follow_up=day(-1), sent_here=False)
    used = world.people[world.cast["slipping"]]
    Book(app, "extensions").put("practice1", course_id="4101", user_id=str(used["id"]), name=used["name"],
                                assignment="Journal 4: Playtest report", assignment_id="", was=day(-38), now=day(-35),
                                kind="standing rule", by="instructor", note="Asked in class.", absence="", at=day(-39))
    Book(app, "answers").put_many({
        "practice1": {"title": "Where the notes are", "text": "The notes for each week are on that week's page in Modules.", "used": 3},
        "practice2": {"title": "Late work", "text": "You can still turn it in for two days after the due date. "
                                                    "It loses 10% for each day.", "used": 6}})


def answers(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(0.5)
        return sock.connect_ex(("127.0.0.1", port)) == 0


def fresh(folder: Path) -> None:
    """Empty the practice folder, and only a folder this module made."""
    if folder.name.startswith(FOLDER + "-") and folder.is_dir() and not folder.is_symlink():
        shutil.rmtree(folder, ignore_errors=True)


def serve(port: int = 8901, browser: bool = False) -> int:
    # Asked first: emptying the folder of a copy that is running would break it.
    if answers(port):
        print(f"Something is already open on port {port}. If it is the practice college, it is at "
              f"http://127.0.0.1:{port}\nFor another copy: python -m courseforge practice --port {port + 1}")
        return 1
    cfg = practice_config(port)
    fresh(cfg.data)
    try:
        srv, _app, _back = build(cfg)
    except OSError as exc:
        print(f"Port {port} is in use ({exc}). Try: python -m courseforge practice --port {port + 1}")
        return 1
    seed(_app)
    print(f"CourseForge Studio, practice college  ->  http://127.0.0.1:{port}")
    print("  Everyone in it is invented. Nothing here reaches Canvas.")
    print("Ctrl+C to stop.")
    if browser:
        import webbrowser
        webbrowser.open(f"http://127.0.0.1:{port}")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\nstopped")
    return 0
