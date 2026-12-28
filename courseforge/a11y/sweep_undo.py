"""The way back from a course-wide sweep.

"Bold used as structure" and "bordered boxes" rewrite pages, assignments and
quiz questions in place. Each body is kept on disk just before it is replaced,
one file per run under sweeps/, and `undo` puts those bodies back. A body
somebody has edited since the sweep is left as it is.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from .bordered_boxes import read_row, write_row
from .workdir import now_iso, stamp, strip_theme


class Keeper:
    """Holds what one run replaced. `before` is called ahead of each write, so
    closing the app halfway still leaves a copy of everything it touched. A write
    that failed keeps its copy too, because one that timed out may have landed."""

    def __init__(self, wd, sweep: str):
        folder = Path(wd) / "sweeps"
        folder.mkdir(parents=True, exist_ok=True)
        name = base = "%s-%s" % (sweep, stamp())
        n = 1
        while (folder / (name + ".json")).exists():
            n += 1
            name = "%s-%d" % (base, n)
        self.stamp = name
        self.path = folder / (name + ".json")
        self.data = {"sweep": sweep, "at": now_iso(), "items": []}

    def _save(self) -> None:
        part = self.path.with_suffix(".part")
        part.write_text(json.dumps(self.data, indent=1), encoding="utf-8")
        part.replace(self.path)

    def before(self, it: dict, body: str) -> None:
        self.data["items"].append({k: it.get(k) for k in ("key", "kind", "id", "quiz_id", "label")}
                                  | {"before": body, "after": it["after"]})
        self._save()

    def after(self, body: str) -> None:
        """What Canvas holds now; it may tidy the HTML it was sent."""
        self.data["items"][-1]["after"] = body
        self._save()


def load(wd, name: str) -> dict | None:
    if not re.fullmatch(r"[a-z\-]+-\d{8}-\d{6}(-\d+)?", str(name or "")):
        return None
    path = Path(wd) / "sweeps" / (name + ".json")
    if not path.is_file():
        return None
    return json.loads(path.read_text(encoding="utf-8"))


def sentence(data: dict, course_label: str) -> str:
    n = len(data["items"])
    return ("Put back the previous version of %s in %s, as %s before the change made %s. "
            "Anything edited in Canvas since then is left alone."
            % ("1 item" if n == 1 else "%d items" % n, course_label,
               "it was" if n == 1 else "they were", data["at"][:16].replace("T", " ")))


def undo(client, course_id, data: dict, log=None) -> dict:
    written, errors, skipped = [], [], []
    rows = data["items"]
    for i, it in enumerate(rows, 1):
        row = {"key": it["key"], "label": it["label"]}
        try:
            live = strip_theme(read_row(client, course_id, it))
            if live == it["before"]:
                skipped.append({**row, "reason": "already the way it was"})
            elif live != it["after"]:
                skipped.append({**row, "reason": "edited in Canvas since; left alone"})
            else:
                write_row(client, course_id, it, it["before"])
                written.append(row)
        except Exception as exc:  # noqa: BLE001
            errors.append({**row, "error": str(exc)[:300]})
        if log:
            log("put back %s" % it["label"] if written and written[-1] is row
                else "left %s" % it["label"], i, len(rows))
    return {"written": written, "written_count": len(written), "errors": errors,
            "skipped": skipped}
