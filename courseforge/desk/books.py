"""The desk's own records: paperwork, contacts, filed grades, saved answers.

Each book is a file of rows keyed by id under data/desk/. A row carries when it
was last changed, and a removed row stays as a marker, so two computers signed
in as the same instructor can merge theirs through Canvas user files without
either one bringing back what the other took out. Same rules as watchnotes.py.
"""
from __future__ import annotations

import json
import secrets
import threading
from pathlib import Path

from ..watchnotes import keep_damaged
from .common import stamp

FOLDER = "desk"
NAMES = ("duties", "contacts", "filed", "answers", "outcomes", "extensions", "signoffs",
         "hidden", "settings")

_lock = threading.RLock()


def folder(app) -> Path:
    return Path(app.store.root) / FOLDER


def merge(left: dict, right: dict) -> dict:
    """Row by row, the later change stands. A tie keeps left."""
    out = {}
    for key in {**(right or {}), **(left or {})}:
        a, b = (left or {}).get(key), (right or {}).get(key)
        if not isinstance(a, dict):
            pick = b
        elif not isinstance(b, dict):
            pick = a
        else:
            pick = a if str(a.get("updated") or "") >= str(b.get("updated") or "") else b
        if isinstance(pick, dict):
            out[str(key)] = pick
    return out


class Book:
    def __init__(self, app, name: str):
        if name not in NAMES:
            raise ValueError(f"no such book: {name}")
        self.app, self.name = app, name
        self.path = folder(app) / f"{name}.json"

    # ---------------------------------------------------------- on this disk
    def raw(self) -> dict:
        try:
            got = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        rows = got.get("rows") if isinstance(got, dict) else None
        return {str(k): v for k, v in rows.items() if isinstance(v, dict)} if isinstance(rows, dict) else {}

    def _write(self, rows: dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        keep_damaged(self.path)
        tmp = self.path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps({"rows": rows}, indent=1, ensure_ascii=False), encoding="utf-8")
        tmp.replace(self.path)

    def rows(self) -> dict[str, dict]:
        return {k: {**v, "id": k} for k, v in self.raw().items() if not v.get("deleted")}

    def get(self, key) -> dict | None:
        return self.rows().get(str(key))

    def put(self, key, **fields) -> dict:
        """Add or change one row. Returns it."""
        return self.put_many({str(key or secrets.token_hex(6)): fields})[0]

    def put_many(self, changes: dict[str, dict]) -> list[dict]:
        now = stamp()
        with _lock:
            rows = self.raw()
            out = []
            for key, fields in changes.items():
                old = rows.get(key) or {}
                if old.get("deleted"):
                    old = {}
                rows[key] = {"created": now, **old, **fields, "updated": now}
                rows[key].pop("id", None)
                out.append({**rows[key], "id": key})
            self._write(rows)
        self.carry_soon()
        return out

    def drop(self, key) -> bool:
        with _lock:
            rows = self.raw()
            if str(key) not in rows or rows[str(key)].get("deleted"):
                return False
            rows[str(key)] = {"deleted": True, "updated": stamp()}
            self._write(rows)
        self.carry_soon()
        return True

    # -------------------------------------------------- the other computer
    def carry(self) -> str:
        """Fold in the Canvas copy and send what is new here."""
        sync = getattr(self.app, "state_sync", None)
        if sync is None or not getattr(sync, "enabled", False):
            return "local"
        mine = self.raw()

        def both(ours, theirs):
            other = theirs.get("rows") if isinstance(theirs, dict) else None
            return {"rows": merge(ours["rows"], other if isinstance(other, dict) else {})}
        got = sync.merged(f"desk-{self.name}.json", {"rows": mine}, both)["rows"]
        with _lock:
            now = self.raw()
            both_ways = merge(now, got)
            if both_ways != now:
                self._write(both_ways)
        return "sent"

    def carry_soon(self) -> None:
        """After a save. Canvas can be slow, and the person has already moved on."""
        with _lock:
            waiting = _due.setdefault(id(self.app), {})
            if self.name in waiting:
                return
            waiting[self.name] = True

        def later():
            _gate.wait(1.5)         # a run of edits goes up once
            with _lock:
                waiting.pop(self.name, None)
            try:
                self.carry()
            except Exception:  # noqa: BLE001
                pass                # the next save or sweep tries again
        threading.Thread(target=later, daemon=True).start()


_gate = threading.Event()           # never set: a wait that is only a pause
_due: dict[int, dict] = {}


def carry_all(app) -> None:
    for name in NAMES:
        try:
            Book(app, name).carry()
        except Exception:  # noqa: BLE001
            pass


DEFAULTS = {
    "reply_hours": 48,          # how soon a student should hear back
    "grade_days": 7,            # how soon work should come back
    "free_extensions": 1,       # per student, per class
    "extension_days": 3,
    "tests_excluded": True,     # a test is never extended by the standing rule
    "quiet_days": 10,           # no sign of a student for this long
    "benchmark": 70,            # percent that counts as meeting an outcome
    "no_show_day": 14,          # days into the term when no-shows are reported
    "signature": "",
}


def settings(app) -> dict:
    row = Book(app, "settings").get("desk") or {}
    out = dict(DEFAULTS)
    for key, base in DEFAULTS.items():
        if key in row:
            out[key] = row[key]
    return out


def save_settings(app, changes: dict) -> dict:
    clean = {}
    for key, value in (changes or {}).items():
        if key not in DEFAULTS:
            continue
        base = DEFAULTS[key]
        if isinstance(base, bool):
            clean[key] = bool(value)
        elif isinstance(base, int):
            try:
                n = int(value)
            except (TypeError, ValueError):
                raise ValueError(f"{key.replace('_', ' ')} needs to be a whole number.") from None
            if not 0 <= n <= 365:
                raise ValueError(f"{key.replace('_', ' ')} needs to be between 0 and 365.")
            clean[key] = n
        else:
            clean[key] = str(value or "")[:400]
    if clean:
        Book(app, "settings").put("desk", **clean)
    return settings(app)
