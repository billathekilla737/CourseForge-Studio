"""Is the file in Canvas still the one this computer fetched?

A fixed file goes up by name and folder, so it replaces whatever has that name
now. These checks run against a file list read just before the upload, and they
are what stops last month's fixed syllabus from landing on this month's.

A file is known by its id, size, name and folder. Canvas gives a replacement a
new id, and hiding or locking a file moves `updated_at` without touching the
file, so the date is not part of it.
"""
from __future__ import annotations

UNCHANGED = "unchanged"     # still the file that was fetched
OURS = "ours"               # the copy this computer uploaded over it
CHANGED = "changed in Canvas since it was fetched; fetch it again"
GONE = "no longer in Canvas; it would have been put back"


def place(f: dict) -> tuple[str, str]:
    """Where a file sits: Canvas overwrites by exactly this pair."""
    return (str(f.get("display_name") or f.get("name") or f.get("filename") or "").lower(),
            str(f.get("folder_id")))


class Listing:
    """The course's files as Canvas has them now."""

    def __init__(self, files):
        self.files = [f for f in files or [] if isinstance(f, dict)]
        self.by_id = {str(f.get("id")): f for f in self.files}
        self.by_place = {place(f): f for f in self.files}

    def is_ours(self, meta: dict, push: dict | None) -> bool:
        f = self.by_place.get(place(meta))
        if not f or not push:
            return False
        ids = {str(push[k]) for k in ("new_id", "canvas_id") if push.get(k)}
        if ids and str(f.get("id")) not in ids:
            return False
        return bool(push.get("size")) and f.get("size") == push["size"]

    def standing(self, meta: dict, push: dict | None = None) -> str:
        """UNCHANGED, OURS, CHANGED or GONE. `meta` is what Canvas said when
        the original was fetched, plus `restored_id` when we put that original
        back; `push` is our last upload of it, if any."""
        if self.is_ours(meta, push):
            return OURS
        f = self.by_id.get(str(meta.get("id"))) or self.by_id.get(str(meta.get("restored_id")))
        if f is None:
            return CHANGED if place(meta) in self.by_place else GONE
        same = (place(f) == place(meta)
                and (meta.get("size") in (None, "") or int(meta["size"]) == f.get("size")))
        return UNCHANGED if same else CHANGED
