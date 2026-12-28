"""Step 3 of the HTML remediation: put the restyled bodies back in place, and
the undo (a port of Push-CanvasRemediation.ps1).

    page       -> PUT /pages/:slug           wiki_page[body]
    assignment -> PUT /assignments/:id       assignment[description]
    discussion -> PUT /discussion_topics/:id message
    quiz       -> PUT /quizzes/:id           quiz[description]   (JSON; form is ignored)
    syllabus   -> PUT /courses/:id           course[syllabus_body]

The client's `write_content_body` picks the encoding per kind.

Gates, each learned the hard way:
  - Nothing but the body field is ever touched: not modules, publish state,
    titles.
  - `plan` is the dry run. Nothing here writes unless `push` is called, and
    the route puts the confirm gate between the two.
  - The verify report must exist and describe the exact files about to be
    pushed (sha256 per styled file, and per original). A stale report used to
    let never-verified bodies into a live course; now it refuses. An item that
    failed its check is left out; the rest go.
  - Empty-body guard: a styled body under MIN_BODY characters is never written
    (an empty PUT returns 200 and wipes the item).
  - Before each write the live body is read and compared with the fetched
    original. An item edited in Canvas since the fetch is skipped, not
    clobbered.
  - The first write that answers 403 aborts the run: the course is
    write-locked (concluded, closed grading period). The client already
    retries rate-limit 403s, so one that surfaces here is not a throttle.
  - Live re-verify: every written item is fetched back and must be non-empty,
    carry the navy fill when one was added, and read the same visible text.
  - An unpublished quiz is left out: Canvas answers with its last published
    text, so what is stored now cannot be read and might be newer.
  - The original of each item is kept under pushed/<stamp>/ before its write,
    and `restore` writes them back with the same guards. An item edited since
    the push is left alone unless somebody picks it.
"""
from __future__ import annotations

import hashlib
import json
import re
import shutil
from collections import Counter
from pathlib import Path

from . import restyle
from .workdir import (UNPUBLISHED_QUIZ, describe_counts, fmt_size, kind_label, load_fixes,
                      load_manifest, load_push_result, load_report, now_iso,
                      read_text, save_manifest, save_push_result,
                      save_restore_result, stamp, strip_theme, write_text,
                      _read_json, _write_json)

MIN_BODY = 20
KINDS = ("page", "assignment", "discussion", "quiz", "syllabus")


class PushRefused(Exception):
    """A gate said no. The message is a sentence for a person."""


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _same(text: str) -> str:
    """A body the way two copies of it are compared."""
    return strip_theme(text or "").replace("\r\n", "\n").replace("\r", "\n")


class _Originals:
    """What one push replaced, on disk ahead of each write, so closing the app
    halfway still leaves the way back."""

    def __init__(self, wd, course_id, manifest: dict):
        base = wd / "pushed"
        name = first = stamp()
        n = 1
        while (base / name).exists():
            n += 1
            name = "%s-%d" % (first, n)
        self.name, self.folder = name, base / name
        self.data = {"course_id": str(course_id), "pushed_at": now_iso(),
                     "look": manifest.get("look"), "dumped_at": manifest.get("dumped_at"),
                     "items": []}

    def _save(self) -> None:
        _write_json(self.folder / "originals.json", self.data)

    def before(self, row: dict, it: dict, original: str, pushed: str) -> None:
        rel = "bodies/" + Path(str(it["file"])).name
        write_text(self.folder / rel, original)
        self.data["items"].append({
            "key": row["key"], "kind": it["kind"], "id": it["id"], "title": row["title"],
            "label": row["label"], "file": rel, "chars": len(original),
            "pushed_sha": _sha(_same(pushed)), "pushed_text": _sha(restyle.visible_text(pushed)),
            "pushed_carried": _carried(pushed)})
        self._save()

    def drop(self, row: dict) -> None:
        self.data["items"] = [r for r in self.data["items"] if r["key"] != row["key"]]
        if self.data["items"]:
            self._save()
        else:
            shutil.rmtree(self.folder, ignore_errors=True)

    def landed(self, row: dict, sha: str) -> None:
        for rec in self.data["items"]:
            if rec["key"] == row["key"]:
                rec["landed_sha"] = sha
        self._save()


def _navy():
    return re.compile(re.escape(restyle.NAVY), re.I)


def _carried(html: str) -> dict:
    """How many links, pictures and embeds a body holds. Counts, because Canvas
    may rewrite the addresses when it saves."""
    return Counter(t.lower() for t in re.findall(r"<(a|img|iframe|video|audio|object|embed)\b", html or "", re.I))


def _status(exc) -> int | None:
    status = getattr(exc, "status", None)
    try:
        return int(status) if status is not None else None
    except (TypeError, ValueError):
        return None


# ------------------------------------------------------------------ gates

def check_report(wd, manifest: dict) -> dict:
    """The verify report must exist and match the styled files on disk.
    Returns the report keyed by styled_file, or raises PushRefused."""
    report = load_report(wd)
    if report is None:
        raise PushRefused("There is no verify report for this course yet. Restyle and "
                          "verify first; nothing is pushed without a passing verify.")
    by_file = {str(r["styled_file"]): r for r in report if r.get("styled_file")}
    if not by_file:
        raise PushRefused("The verify report carries no file digests. Verify again.")
    stale = []
    for it in manifest.get("items", []):
        sf = it.get("styled_file")
        if not sf:
            continue
        rec = by_file.get(str(sf))
        title = it.get("title") or it.get("name") or str(it.get("id"))
        if not rec:
            stale.append("%s (not in the verify report)" % title)
            continue
        path = Path(restyle.resolve_path(wd, sf))
        if not path.is_file():
            stale.append("%s (styled file missing)" % title)
            continue
        if _sha(read_text(wd, sf)) != str(rec.get("styled_sha256")):
            stale.append("%s (changed since verify)" % title)
        elif rec.get("original_sha256") and _sha(read_text(wd, it["file"])) != rec["original_sha256"]:
            stale.append("%s (the original changed since verify)" % title)
    if stale:
        shown = "; ".join(stale[:8]) + (" ..." if len(stale) > 8 else "")
        raise PushRefused("The verify report is stale: %d styled file(s) changed after it "
                          "was written (%s). Verify again before pushing." % (len(stale), shown))
    return by_file


# ------------------------------------------------------------------- plan

def plan(wd, kinds=None, exclude=None, only=None) -> dict:
    """The dry run. Which styled bodies would be written, and which would not,
    and why. `only` is the keys the person ticked, or None for all of them.
    Nothing is sent."""
    wd = Path(wd)
    m = load_manifest(wd)
    if not m or not m.get("items"):
        raise PushRefused("Nothing has been fetched for this course yet. Fetch first.")
    kinds = set(k.lower() for k in kinds) if kinds else None
    exclude = set(exclude or [])
    only = None if only is None else {str(k) for k in only}
    report = check_report(wd, m)
    rows, skipped = [], []
    for it in m["items"]:
        key = restyle.item_key(it)
        title = it.get("title") or it.get("name") or str(it.get("id"))
        base = {"key": key, "kind": it["kind"], "id": it.get("id"), "title": title,
                "label": "%s: %s" % (kind_label(it["kind"]), title)}
        if not it.get("styled_file"):
            skipped.append(dict(base, reason="empty original; nothing to restyle"))
            continue
        if kinds and it["kind"] not in kinds:
            skipped.append(dict(base, reason="kind not selected"))
            continue
        if only is not None and key not in only:
            skipped.append(dict(base, reason="not ticked"))
            continue
        if key in exclude:
            skipped.append(dict(base, reason="excluded by you"))
            continue
        rec = report.get(str(it["styled_file"])) or {}
        if not rec.get("ok"):
            skipped.append(dict(base, failed=True, reason="failed its check: %s" % (
                "; ".join(str(x) for x in rec.get("issues") or [])[:200] or "verify again")))
            continue
        if it["kind"] == "quiz" and it.get("published") is False:
            skipped.append(dict(base, reason=UNPUBLISHED_QUIZ))
            continue
        styled = read_text(wd, it["styled_file"])
        original = read_text(wd, it["file"])
        if len(styled.strip()) < MIN_BODY:
            skipped.append(dict(base, reason="styled body is empty; writing it would wipe the item"))
            continue
        if styled == original:
            skipped.append(dict(base, reason="already matches; no change"))
            continue
        rows.append(dict(base, **{"from": fmt_size(len(original)), "to": fmt_size(len(styled)),
                                  "from_chars": len(original), "to_chars": len(styled),
                                  "fills_added": int(it.get("fills_added") or 0),
                                  "published": it.get("published"),
                                  "transform_note": it.get("transform_note")}))
    counts = Counter(r["kind"] for r in rows)
    return {"course_id": m.get("course_id"), "course_label": m.get("course_label"),
            "look": m.get("look"), "verified_at": m.get("verified_at"),
            "rows": rows, "skipped": skipped, "count": len(rows),
            "counts": dict(counts), "phrase": describe_counts(counts)}


def confirm_sentence(p: dict, course_label: str) -> str:
    return ("Replace the bodies of %s in %s with the restyled versions (%s look). "
            "Visible text is verified unchanged. Modules and publish state are not "
            "touched. The previous bodies are kept here and can be put back with Restore."
            % (p["phrase"], course_label, p.get("look") or "clean"))


def confirm_detail(p: dict) -> str:
    return json.dumps([{"label": r["label"], "from": r["from"], "to": r["to"]}
                       for r in p["rows"]])


# ------------------------------------------------------------------- push

def _log(log, message, done=None, total=None):
    if log:
        try:
            log(message, done, total)
        except TypeError:
            log(message)


def push(client, course_id, wd, log=None, kinds=None, exclude=None, only=None) -> dict:
    """Write the planned bodies. Call `plan` first and put the confirm gate in
    between; this re-runs every gate itself right before the first write."""
    wd = Path(wd)
    p = plan(wd, kinds=kinds, exclude=exclude, only=only)
    m = load_manifest(wd)
    by_key = {restyle.item_key(it): it for it in m["items"]}
    look = m.get("look") or "clean"
    if not p["rows"]:
        raise PushRefused("Nothing to push: every restyled body is excluded, unchanged or empty.")

    written, errors, skipped = [], [], list(p["skipped"])
    kept = _Originals(wd, course_id, m)
    total = len(p["rows"])
    first = True
    for i, row in enumerate(p["rows"], 1):
        it = by_key[row["key"]]
        body = read_text(wd, it["styled_file"])
        if len(body.strip()) < MIN_BODY:                 # belt and braces
            errors.append(dict(row, error="styled body empty; skipped so the item is not wiped"))
            continue
        # Do not clobber an edit made in Canvas since the fetch.
        try:
            live_now = strip_theme(client.read_content_body(course_id, it["kind"], it["id"]))
        except Exception as exc:  # noqa: BLE001
            errors.append(dict(row, error="could not read the live body first: %s" % str(exc)[:200]))
            continue
        original = read_text(wd, it["file"])
        # The whole body, not just its words: a mended link or a swapped picture
        # leaves the words alone. Our own last push is not somebody's edit.
        live_now = _same(live_now)
        if live_now != original and _sha(live_now) != it.get("landed_sha"):
            skipped.append(dict(row, reason="changed in Canvas since it was fetched; fetch again"))
            _log(log, "skipped %s: changed in Canvas since the fetch" % row["label"], i, total)
            continue
        if _sha(live_now) == it.get("landed_sha") and _sha(body) == it.get("pushed_sha"):
            skipped.append(dict(row, reason="already pushed; no change"))
            continue
        kept.before(row, it, original, body)
        try:
            client.write_content_body(course_id, it["kind"], it["id"], body)
        except Exception as exc:  # noqa: BLE001
            status = _status(exc)
            if status and status < 500:               # refused, so nothing landed
                kept.drop(row)
            if first and status == 403:
                raise PushRefused(
                    "The first write (%s) was refused with 403 and it is not a rate limit, "
                    "so the course is probably write-locked: concluded, or in a closed "
                    "grading period. Nothing has been changed. Ask the instructor or the "
                    "registrar to re-open it." % row["label"]) from exc
            first = False
            errors.append(dict(row, error=str(exc)[:300], status=status))
            _log(log, "failed %s: %s" % (row["label"], str(exc)[:120]), i, total)
            continue
        first = False
        written.append(row)
        _log(log, "wrote %s (%s -> %s)" % (row["label"], row["from"], row["to"]), i, total)

    # Live re-verify: only what was actually written.
    live = []
    navy = _navy()
    for j, row in enumerate(written, 1):
        it = by_key[row["key"]]
        pushed_body = read_text(wd, it["styled_file"])
        rec = {"key": row["key"], "kind": it["kind"], "title": row["title"],
               "label": row["label"], "ok": True, "issues": [], "note": ""}
        live_body = ""
        try:
            live_body = client.read_content_body(course_id, it["kind"], it["id"]) or ""
        except Exception as exc:  # noqa: BLE001
            rec["issues"].append("could not fetch it back: %s" % str(exc)[:160])
        else:
            rec["chars"] = len(live_body)
            if len(live_body.strip()) < MIN_BODY:
                rec["issues"].append("empty on the live course")
            expect_navy = look != "clean" and int(it.get("fills_added") or 0) > 0
            if expect_navy and not navy.search(live_body):
                rec["issues"].append("navy fill missing")
            if restyle.visible_text(strip_theme(live_body)) != restyle.visible_text(pushed_body):
                rec["issues"].append("visible text differs on the live course")
            if _carried(live_body) != _carried(pushed_body):
                rec["issues"].append("a link, picture or embed is missing on the live course")
        if not rec["issues"] and live_body:
            it["landed_sha"] = _sha(_same(live_body))
            it["pushed_sha"] = _sha(pushed_body)
            kept.landed(row, it["landed_sha"])
        rec["ok"] = not rec["issues"]
        live.append(rec)
        _log(log, "%s %s" % ("verified" if rec["ok"] else "CHECK", row["label"]), j, len(written))

    result = {
        "course_id": str(course_id), "look": look, "pushed_at": now_iso(),
        "dumped_at": m.get("dumped_at"), "verified_at": m.get("verified_at"),
        "written": written, "written_count": len(written),
        "errors": errors, "skipped": skipped,
        "live": live, "live_fails": sum(1 for r in live if not r["ok"]),
        "keys": [r["key"] for r in written],
        "stamp": kept.name if kept.data["items"] else None,
        "originals_dir": "pushed/" + kept.name if kept.data["items"] else None,
        "counts": dict(Counter(r["kind"] for r in written)),
        "phrase": describe_counts(Counter(r["kind"] for r in written)),
    }
    before = load_push_result(wd) or {}
    same = before.get("dumped_at") == m.get("dumped_at") and not before.get("restored_at")
    result["pushed_keys"] = sorted(set(result["keys"]) | (
        set(before.get("pushed_keys") or before.get("keys") or []) if same else set()))
    if not written:
        # Nothing was replaced, so the last push is still the one to undo.
        return result
    save_push_result(wd, result)
    m["pushed_at"] = result["pushed_at"]
    for row in written:
        by_key[row["key"]]["pushed_at"] = result["pushed_at"]
    save_manifest(wd, m)
    _log(log, "push complete: %d written, %d error(s), %d live check(s) failed"
         % (len(written), len(errors), result["live_fails"]), len(written), len(written))
    return result


# ---------------------------------------------------------------- restore

def _pushes(wd) -> list[str]:
    """Every push with originals still here, the newest first."""
    base = Path(wd) / "pushed"
    if not base.is_dir():
        return []
    return sorted((d.name for d in base.iterdir() if (d / "originals.json").is_file()),
                  key=lambda n: [int(x) for x in re.findall(r"\d+", n)], reverse=True)


def restore_plan(wd, stamp: str = "") -> dict:
    """What Restore would write back: the originals kept by one push. `stamp`
    names it; without one, the newest push that has not been undone."""
    wd = Path(wd)
    names = _pushes(wd)
    if stamp and stamp not in names:
        raise PushRefused("The originals from that push are not on this computer.")
    last = load_push_result(wd) or {}
    if not names:
        if last.get("originals_dir"):
            raise PushRefused("The originals kept by the last push are missing (%s)."
                              % (wd / last["originals_dir"]))
        raise PushRefused("Nothing has been pushed from here, so there is nothing to restore.")
    metas = {n: _read_json(wd / "pushed" / n / "originals.json", {}) or {}
             for n in ([stamp] if stamp else names)}
    name = stamp or next((n for n in names if not metas[n].get("restored_at")), names[0])
    meta, folder = metas[name], wd / "pushed" / name
    rows, skipped = [], []
    for it in meta.get("items", []):
        path = folder / it["file"]
        if not path.is_file():
            skipped.append(dict(it, reason="original file missing"))
            continue
        text = path.read_text(encoding="utf-8")
        if not text.strip():
            skipped.append(dict(it, reason="original is empty; writing it would wipe the item"))
            continue
        rows.append(dict(it, **{"from": "restyled", "to": fmt_size(len(text)),
                                "path": str(path)}))
    counts = Counter(r["kind"] for r in rows)
    return {"course_id": meta.get("course_id"), "pushed_at": meta.get("pushed_at"),
            "stamp": name, "look": meta.get("look") or last.get("look"),
            "rows": rows, "skipped": skipped,
            "count": len(rows), "counts": dict(counts), "phrase": describe_counts(counts),
            "restored_at": meta.get("restored_at")}


def _edited_since(row: dict, live: str) -> bool:
    """Whether somebody has changed this item since the push. Canvas tidies
    what it saves, so the words and what they carry count as the same body."""
    if not row.get("pushed_sha"):
        return False                       # pushed before this was recorded
    if _sha(live) in (row.get("landed_sha"), row["pushed_sha"]):
        return False
    if row.get("landed_sha"):
        return True
    return (_sha(restyle.visible_text(live)) != row.get("pushed_text")
            or dict(_carried(live)) != dict(row.get("pushed_carried") or {}))


def restore_sentence(p: dict, course_label: str) -> str:
    return ("Put back the previous bodies of %s in %s, undoing the restyle pushed %s. "
            "Anything edited in Canvas since then is left alone. "
            "Modules and publish state are not touched. The restyled versions stay "
            "here and can be pushed again."
            % (p["phrase"], course_label, (p.get("pushed_at") or "")[:16].replace("T", " ")))


def restore(client, course_id, wd, log=None, stamp: str = "", overwrite=None) -> dict:
    """`overwrite` lists the items to put back even though they were edited
    after the push."""
    wd = Path(wd)
    p = restore_plan(wd, stamp)
    overwrite = {str(k) for k in overwrite or []}
    if overwrite:
        p["rows"] = [r for r in p["rows"] if r["key"] in overwrite]
    if not p["rows"]:
        raise PushRefused("Nothing to restore: no usable originals from the last push.")
    written, errors, live, skipped = [], [], [], list(p["skipped"])
    first = True
    total = len(p["rows"])
    for i, row in enumerate(p["rows"], 1):
        body = Path(row["path"]).read_text(encoding="utf-8")
        try:
            now = _same(client.read_content_body(course_id, row["kind"], row["id"]))
        except Exception as exc:  # noqa: BLE001
            errors.append(dict(row, error="could not read the live body first: %s" % str(exc)[:200]))
            continue
        if now == _same(body):
            skipped.append(dict(row, reason="already the way it was"))
            continue
        if row["key"] not in overwrite and _edited_since(row, now):
            skipped.append(dict(row, edited=True, reason="edited in Canvas since the push; left alone"))
            _log(log, "left %s: edited in Canvas since" % row["label"], i, total)
            continue
        try:
            client.write_content_body(course_id, row["kind"], row["id"], body)
        except Exception as exc:  # noqa: BLE001
            status = _status(exc)
            if first and status == 403:
                raise PushRefused(
                    "The first write (%s) was refused with 403, so the course is probably "
                    "write-locked. Nothing has been changed." % row["label"]) from exc
            first = False
            errors.append(dict(row, error=str(exc)[:300], status=status))
            _log(log, "failed %s: %s" % (row["label"], str(exc)[:120]), i, total)
            continue
        first = False
        written.append(row)
        _log(log, "restored %s" % row["label"], i, total)
    for j, row in enumerate(written, 1):
        body = Path(row["path"]).read_text(encoding="utf-8")
        rec = {"key": row["key"], "kind": row["kind"], "title": row["title"],
               "label": row["label"], "ok": True, "issues": [], "note": ""}
        try:
            live_body = client.read_content_body(course_id, row["kind"], row["id"]) or ""
        except Exception as exc:  # noqa: BLE001
            rec["issues"].append("could not fetch it back: %s" % str(exc)[:160])
        else:
            if not live_body.strip():
                rec["issues"].append("empty on the live course")
            elif restyle.visible_text(strip_theme(live_body)) != restyle.visible_text(body):
                rec["issues"].append("visible text differs from the original")
        rec["ok"] = not rec["issues"]
        live.append(rec)
        _log(log, "%s %s" % ("verified" if rec["ok"] else "CHECK", row["label"]), j, len(written))
    result = {"course_id": str(course_id), "restored_at": now_iso(),
              "undoes_push_at": p.get("pushed_at"), "written": written,
              "written_count": len(written), "errors": errors, "live": live,
              "stamp": p["stamp"], "skipped": skipped,
              "edited": [{"key": r["key"], "label": r["label"]} for r in skipped if r.get("edited")],
              "live_fails": sum(1 for r in live if not r["ok"]),
              "counts": dict(Counter(r["kind"] for r in written)),
              "phrase": describe_counts(Counter(r["kind"] for r in written))}
    save_restore_result(wd, result)
    if errors and not written:
        return result                      # nothing went back, so it is still to do
    meta_path = wd / "pushed" / p["stamp"] / "originals.json"
    meta = _read_json(meta_path, {}) or {}
    meta["restored_at"] = result["restored_at"]
    _write_json(meta_path, meta)
    last = load_push_result(wd) or {}
    if last.get("originals_dir") == "pushed/" + p["stamp"]:
        last["restored_at"] = result["restored_at"]
        save_push_result(wd, last)
    m = load_manifest(wd)
    if m:
        m["restored_at"] = result["restored_at"]
        save_manifest(wd, m)
    return result


def excluded_keys(wd) -> list[str]:
    return list(load_fixes(wd).get("excluded") or [])
