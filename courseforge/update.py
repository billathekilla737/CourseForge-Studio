"""Is there a newer CourseForge Studio, and can this copy fetch it itself.

The tool is installed by cloning a repository, which is fine for the person who
wrote it and a wall for everybody else. An instructor who was handed a folder
has no git, no GitHub account, and no reason to acquire either; told that an
update exists, they cannot get it. So the window has to be able to say "there
is a new version" and then go and get it, with one press and no terminal.

What that has to survive:

  * **Two kinds of install.** A git checkout is updated by git -- fetch, then a
    fast-forward -- so HEAD moves with the files. Laying the zip over a checkout
    left HEAD behind, which made every file read as an uncommitted change and
    every later update refuse until somebody ran git checkout. An unzipped
    folder knows nothing, so the updater stamps it on the way past and reads
    that stamp next time.
  * **A folder somebody is working in.** Overwriting a checkout with
    uncommitted changes destroys work that exists nowhere else, so that case is
    refused with a sentence rather than handled cleverly. "Changed" means the
    content differs from HEAD, not that git status lists it: a file rewritten
    with LF endings over a CRLF checkout is listed but holds nothing to lose.
    Nor does a file whose exact content is already in the commits being
    installed: edits made on this machine and committed upstream from
    somewhere else (a session that moved to the cloud took them along) are
    upstream work, not local work. Those are copied into the checkout's
    .git folder and then replaced by the update; anything else still refuses.
  * **Being offline, or blocked.** A check that fails must leave the window
    looking exactly as it did, because the point of the app is not updating it.
    Every failure here is reported into the status object and never raised at
    whoever happened to open the laptop.
  * **Not eating the user's own things.** The archive holds tracked files only,
    so `config.json`, `data/` and the token are not in it and cannot be
    clobbered by copying it over the top.

What it deliberately does not do: update itself without being asked, restart
without being asked, or delete anything. Files that disappear upstream are left
behind rather than removed -- a stale module costs a few kilobytes, and a
delete that goes wrong costs the install.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import time
import sys
import tempfile
import urllib.error
import urllib.request
import zipfile
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from . import __version__, libs

API = "https://api.github.com"
# The only repository this copy will fetch. A config.json that names anything
# else is refused, not followed: the updater overwrites the install.
ALLOWED_REPO = "billathekilla737/CourseForge-Studio"
# The name this repository had before. A config.json that still says it means
# this one. Keep the old name reserved: GitHub sends it here only for as long as
# nobody makes a new repository called that.
LEGACY_REPOS = {"billathekilla737/courseforge-studio-app"}
# Written into the install directory whenever an update is applied, so a folder
# that was never a git checkout still knows which revision it is running.
STAMP = "installed.json"
UA = "CourseForge-Studio-Updater"
TIMEOUT = 20
# Anything bigger than this is not our repository and will not be unpacked.
MAX_ZIP_BYTES = 120 * 1024 * 1024
# Files that must exist in a downloaded archive before it is allowed to
# overwrite a working install.
MUST_CONTAIN = ("courseforge/__init__.py", "courseforge/server.py",
                "courseforge/launcher.py")


@dataclass
class Status:
    """Everything the window needs to draw, including the bad cases."""

    checked: bool = False
    available: bool = False
    current: str = ""            # short revision of this copy, if it knows one
    latest: str = ""             # short revision upstream
    latest_sha: str = ""         # full upstream SHA, used to pin the zipball
    version: str = __version__
    notes: list = field(default_factory=list)     # recent commit subjects
    error: str = ""
    can_apply: bool = True
    why_not: str = ""
    source: str = ""

    def headline(self) -> str:
        if self.error:
            return "Could not check for updates"
        if not self.checked:
            return "Checking for updates…"
        return "Update available" if self.available else "Up to date"


# ------------------------------------------------------------- this install
def install_dir() -> Path:
    """The folder the running code lives in (the repository root)."""
    return Path(__file__).resolve().parent.parent


def is_git_checkout(root: Path | None = None) -> bool:
    return (Path(root or install_dir()) / ".git").exists()


def _run_git(root: Path, *args, timeout: int = 15) -> tuple:
    """(returncode, stdout, stderr). -1 when git could not be run at all.

    Never prompts: a credential dialog on a public fetch would hang the update
    thread with nobody watching it.
    """
    env = dict(os.environ, GIT_TERMINAL_PROMPT="0")
    try:
        out = subprocess.run(["git", "-C", str(root), *args], capture_output=True,
                             text=True, timeout=timeout, encoding="utf-8",
                             errors="replace", env=env,
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.SubprocessError) as exc:
        return -1, "", str(exc)
    return out.returncode, out.stdout, out.stderr


def _git(root: Path, *args) -> str:
    """Raw stdout, deliberately not stripped.

    `git status --porcelain` puts the status in the first two columns and the
    path from the third, so a leading space is data. Stripping the whole output
    shifts the first line by one and hands back a path with its first letter
    missing -- which then reads as a file that does not exist.
    """
    code, out, _err = _run_git(root, *args)
    return out if code == 0 else ""


def dirty_files(root: Path | None = None) -> list:
    """Tracked files whose content differs from HEAD. Empty for a non-checkout.

    `git diff HEAD` rather than `git status`. Status trusts the size it cached
    at checkout, so under core.autocrlf a file rewritten with LF endings is
    listed as modified even though its content is identical; the old zip
    overlay produced exactly that on every file and then refused to update
    again. Diff hashes the file and drops what turns out to be unchanged.
    Staged and unstaged edits both count.
    """
    root = Path(root or install_dir())
    if not is_git_checkout(root):
        return []
    out = _git(root, "diff", "--name-only", "-z", "--no-renames", "HEAD")
    return [p for p in out.split("\0") if p]


def head_sha(root: Path) -> str:
    return _git(root, "rev-parse", "HEAD").strip()


def current_revision(root: Path | None = None) -> str:
    """What this copy is running: git first, then the updater's own stamp."""
    root = Path(root or install_dir())
    if is_git_checkout(root):
        sha = head_sha(root)
        if sha:
            return sha[:7]
    stamp = read_stamp(root)
    return str(stamp.get("revision") or "")[:7]


def read_stamp(root: Path | None = None) -> dict:
    path = Path(root or install_dir()) / STAMP
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return {}


def write_stamp(root: Path, revision: str, version: str = __version__) -> None:
    path = Path(root) / STAMP
    body = {"revision": revision, "version": version,
            "installed_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "note": "Written by the in-app updater. Safe to delete; the app will "
                    "then not know which revision it is running."}
    path.write_text(json.dumps(body, indent=1), encoding="utf-8")


# ----------------------------------------------------------------- the check
def _repo(cfg) -> str:
    """The public app repo, or a ValueError if config.json tried to retarget it."""
    got = (getattr(cfg, "update_repo", "") or ALLOWED_REPO).strip("/")
    got = got[:-4] if got.lower().endswith(".git") else got
    if got.lower() in LEGACY_REPOS or got.lower() == ALLOWED_REPO.lower():
        return ALLOWED_REPO
    raise ValueError(
        f"Updates are pinned to {ALLOWED_REPO}. This copy names {got}, "
        "which will not be fetched.")


def _branch(cfg) -> str:
    return getattr(cfg, "update_branch", "") or "main"


def _token(cfg) -> str:
    """Never read from config.json. The public source needs none."""
    return os.environ.get("GITHUB_TOKEN") or ""


def _get(url: str, token: str = "", accept: str = "application/vnd.github+json"):
    req = urllib.request.Request(url)
    req.add_header("User-Agent", UA)
    req.add_header("Accept", accept)
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    return urllib.request.urlopen(req, timeout=TIMEOUT)


def check(cfg, root: Path | None = None) -> Status:
    """Ask GitHub what the branch head is. Never raises."""
    root = Path(root or install_dir())
    try:
        repo, branch = _repo(cfg), _branch(cfg)
    except ValueError as exc:
        status = Status(current=current_revision(root), error=str(exc))
        _guard_local_edits(status, root)
        return status
    status = Status(current=current_revision(root), source=f"{repo}@{branch}")

    # Before the network, not after it. Asked the other way round, a check that
    # fails to reach GitHub returns a status that still says "safe to apply",
    # and the one guard protecting uncommitted work is the one that did not run.
    _guard_local_edits(status, root)

    try:
        with _get(f"{API}/repos/{repo}/commits/{branch}", _token(cfg)) as resp:
            head = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        status.error = (
            f"GitHub said {exc.code}. The repository {repo} is private or does "
            f"not exist, so this copy cannot see updates."
            if exc.code in (401, 403, 404) else f"GitHub said {exc.code}.")
        return status
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        status.error = f"Could not reach GitHub: {exc}"
        return status
    except ValueError:
        status.error = "GitHub sent something this could not read."
        return status

    status.checked = True
    status.latest_sha = str(head.get("sha") or "")
    status.latest = status.latest_sha[:7]
    if not status.latest_sha:
        status.error = "GitHub did not name a version."
        return status
    if not status.current:
        # No git answer and no stamp. That used to be reported as "up to date",
        # so a new computer never showed the Update button. Offer the fetch.
        # After it runs, the stamp matches and the offer goes away.
        status.available = True
        status.why_not = (
            "This copy does not record which version it is, so it cannot tell "
            "whether it is behind. Update will fetch the current public version."
        )
    else:
        status.available = status.latest != status.current
        if status.available and _uses_git(root) and _contains(root, status.latest_sha):
            # A checkout that already has the upstream head -- typically the
            # machine it is written on, with commits not pushed yet. Behind
            # is news; ahead is not.
            status.available = False

    if status.available and not status.can_apply and _uses_git(root):
        _reconsider(status, root, repo, branch)
    if status.available:
        status.notes = _notes(repo, status.current, status.latest, _token(cfg))
    return status


def _guard_local_edits(status: Status, root: Path) -> bool:
    """Refuse to overwrite a checkout somebody is working in. True if safe."""
    if is_git_checkout(root) and not head_sha(root):
        status.can_apply = False
        status.why_not = (
            "This folder is a git checkout and git could not be asked whether anything "
            "in it was changed, so it is left alone. Install git (or fix its message in "
            "a terminal: git status), then update again.")
        return False
    bad = dirty_files(root)
    if not bad:
        return True
    shown = ", ".join(bad[:3]) + (f" and {len(bad) - 3} more" if len(bad) > 3 else "")
    status.can_apply = False
    status.why_not = (
        f"This folder is a git checkout with {len(bad)} uncommitted change(s) "
        f"({shown}). Updating would overwrite work that exists nowhere else, so "
        f"it is left alone. Commit or stash, then update again.")
    return False


def _shown(paths: list) -> str:
    return ", ".join(paths[:3]) + (f" and {len(paths) - 3} more" if len(paths) > 3 else "")


def _reconsider(status: Status, root: Path, repo: str, branch: str) -> None:
    """The guard refused on changed files. Fetch, and see whether every one of
    them already holds a version the update brings. Only the network decides
    that, so it is asked here, after the check reached GitHub."""
    code, _out, _err = _run_git(root, "fetch", "--no-tags", _fetch_url(repo), branch,
                                timeout=120)
    if code != 0:
        return                      # keep the refusal: it is the safe answer
    target = _target(root, status.latest_sha)
    dirty = dirty_files(root)
    upstream, local = _already_upstream(root, target, dirty)
    if local:
        status.why_not = (
            f"This folder is a git checkout with {len(local)} change(s) that are "
            f"not on GitHub ({_shown(local)}). Updating would overwrite work that "
            f"exists nowhere else, so it is left alone. Commit or stash, then "
            f"update again.")
        return
    status.can_apply = True
    status.why_not = (
        f"{len(upstream)} file(s) here were changed outside an update "
        f"({_shown(upstream)}), and the new version already holds each of those "
        f"changes, so nothing is lost. Update puts the new version in their "
        f"place and keeps a copy of each inside the .git folder.")


def _target(root: Path, sha: str) -> str:
    """The revision the check reported, or the fetched head if it is gone."""
    code, full, _err = _run_git(root, "rev-parse", "--verify", "--quiet",
                                f"{sha}^{{commit}}")
    return full.strip() if sha and code == 0 and full.strip() else "FETCH_HEAD"


def _versions_on_the_way(root: Path, target: str, paths: list) -> dict:
    """Every version (blob id) each path takes in the commits HEAD..target."""
    seen: dict = {p: set() for p in paths}
    if not paths:
        return seen
    code, out, _err = _run_git(root, "-c", "core.quotePath=false", "log", "--format=",
                               "--raw", "--no-abbrev", "--no-renames",
                               f"HEAD..{target}", "--", *paths, timeout=60)
    if code != 0:
        return seen
    for line in out.splitlines():
        if not line.startswith(":") or "\t" not in line:
            continue
        meta, path = line.split("\t", 1)
        parts = meta.split()
        if len(parts) >= 4 and path in seen and set(parts[3]) != {"0"}:
            seen[path].add(parts[3])
    return seen


def _already_upstream(root: Path, target: str, paths: list) -> tuple:
    """(already upstream, only here) for files that differ from HEAD.

    A file counts as upstream when its content, hashed the way `git add`
    would store it (line endings converted), is one of the versions the
    commits being installed give that path. A deleted file, an unreadable
    one, or anything else is only here, and blocks.
    """
    present = [p for p in paths if (root / p).is_file()]
    hashes: dict = {}
    if present:
        code, out, _err = _run_git(root, "hash-object", "--", *present, timeout=60)
        ids = out.split()
        if code == 0 and len(ids) == len(present):
            hashes = dict(zip(present, ids))
    ways = _versions_on_the_way(root, target, present)
    upstream, local = [], []
    for path in paths:
        blob = hashes.get(path)
        (upstream if blob and blob in ways.get(path, set()) else local).append(path)
    return upstream, local


def _in_the_way(root: Path, target: str) -> list:
    """Files the update adds that are already on disk, untracked."""
    out = _git(root, "-c", "core.quotePath=false", "diff", "--name-only",
               "--no-renames", "--diff-filter=A", "HEAD", target)
    return [p for p in out.splitlines() if p and (root / p).is_file()]


def _set_aside(root: Path, paths: list) -> Path | None:
    """Copy files into the checkout's git folder before they are replaced."""
    gitdir = _git(root, "rev-parse", "--absolute-git-dir").strip()
    if not gitdir or not paths:
        return None
    dest = Path(gitdir) / "courseforge-update-backup" / datetime.now().strftime("%Y%m%d-%H%M%S")
    for path in paths:
        src = root / path
        if src.is_file():
            copy = dest / path
            copy.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, copy)
    return dest


def _put_back(root: Path, saved: Path | None, paths: list) -> None:
    if not saved:
        return
    for path in paths:
        copy = saved / path
        if copy.is_file():
            (root / path).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(copy, root / path)


def _newest(cfg) -> str:
    """The branch head on GitHub right now, or "" if it cannot be asked."""
    try:
        repo, branch = _repo(cfg), _branch(cfg)
        with _get(f"{API}/repos/{repo}/commits/{branch}", _token(cfg)) as resp:
            head = json.loads(resp.read().decode("utf-8"))
    except Exception:  # noqa: BLE001  the version the window saw still installs
        return ""
    sha = str((head or {}).get("sha") or "") if isinstance(head, dict) else ""
    return sha if len(sha) == 40 and all(c in "0123456789abcdef" for c in sha.lower()) else ""


def _uses_git(root: Path) -> bool:
    """A checkout git can actually read. A folder with .git copied onto a
    machine without git falls back to the zip path and its stamp."""
    return is_git_checkout(root) and bool(head_sha(root))


def _contains(root: Path, sha: str) -> bool:
    """Is `sha` HEAD or behind it. False when the commit is not here at all."""
    if not sha:
        return False
    code, _out, _err = _run_git(root, "merge-base", "--is-ancestor", sha, "HEAD")
    return code == 0


def _fetch_url(repo: str) -> str:
    """Fetched from the pinned repository by URL, never from `origin`, which
    is whatever the person cloned from or later pointed it at."""
    return f"https://github.com/{repo}.git"


def _notes(repo: str, base: str, head: str, token: str) -> list:
    """What changed between the two revisions, as commit subjects."""
    if not base:
        return []
    try:
        with _get(f"{API}/repos/{repo}/compare/{base}...{head}", token) as resp:
            body = json.loads(resp.read().decode("utf-8"))
    except (urllib.error.URLError, urllib.error.HTTPError, OSError,
            TimeoutError, ValueError):
        return []
    out = []
    for commit in (body.get("commits") or [])[-12:]:
        line = str((commit.get("commit") or {}).get("message") or "").split("\n")[0]
        if line:
            out.append(line)
    return list(reversed(out))


# ----------------------------------------------------------------- applying
def apply(cfg, status: Status, root: Path | None = None,
          log=lambda *_a, **_k: None) -> dict:
    """Download the branch archive and lay it over this install.

    Returns {"ok": bool, "message": str, "restart": bool}. The caller decides
    what to do about restarting; nothing here kills the running app.
    """
    root = Path(root or install_dir())
    # Checked here too, against the disk, rather than trusting the flag on a
    # status object the caller handed in. A destructive step does not get to
    # rely on somebody else having asked the question earlier.
    fresh = Status()
    clean = _guard_local_edits(fresh, root)
    if not status.can_apply:
        return {"ok": False, "restart": False,
                "message": status.why_not or fresh.why_not}
    # A changed file in a checkout may hold nothing but upstream work, and
    # only git can tell, after the fetch (see _apply_git). An unzipped folder
    # has no history to ask, so there a change always refuses.
    if not clean and not _uses_git(root):
        return {"ok": False, "restart": False, "message": fresh.why_not}

    try:
        repo = _repo(cfg)
    except ValueError as exc:
        return {"ok": False, "restart": False, "message": str(exc)}
    sha = status.latest_sha or status.latest
    # The window checked when it opened, which can be hours ago. Installing
    # what it saw then meant installing a version already behind: restart,
    # "a newer version is available" again, and again while updates were
    # coming out close together. Take the newest there is now.
    newest = _newest(cfg)
    if newest and newest[:7] != str(sha or "")[:7]:
        log("a newer version came out since this window opened; getting that one…")
        sha = newest
    shown = newest[:7] if newest else (status.latest or "")
    if not sha:
        return {"ok": False, "restart": False,
                "message": "No revision to fetch."}
    if _uses_git(root):
        return _apply_git(root, repo, _branch(cfg), sha, log)
    url = f"{API}/repos/{repo}/zipball/{sha}"
    with tempfile.TemporaryDirectory(prefix="cfstudio-update-") as tmp:
        tmpdir = Path(tmp)
        archive = tmpdir / "update.zip"
        log("downloading the new version…")
        try:
            with _get(url, _token(cfg), accept="application/vnd.github+json") as resp:
                size = 0
                with open(archive, "wb") as fh:
                    while True:
                        chunk = resp.read(64 * 1024)
                        if not chunk:
                            break
                        size += len(chunk)
                        if size > MAX_ZIP_BYTES:
                            return {"ok": False, "restart": False,
                                    "message": "The download was far larger than "
                                               "this app; it was stopped."}
                        fh.write(chunk)
        except (urllib.error.URLError, urllib.error.HTTPError, OSError,
                TimeoutError) as exc:
            return {"ok": False, "message": f"Download failed: {exc}",
                    "restart": False}

        log("checking what was downloaded…")
        try:
            with zipfile.ZipFile(archive) as zf:
                names = zf.namelist()
                # GitHub wraps everything in one top-level folder.
                tops = {n.split("/")[0] for n in names if "/" in n}
                if len(tops) != 1:
                    return {"ok": False, "restart": False,
                            "message": "The archive was not shaped like this app."}
                top = tops.pop()
                if any(_unsafe(n, top) for n in names):
                    return {"ok": False, "restart": False,
                            "message": "The archive tried to write outside the "
                                       "install folder; nothing was changed."}
                have = {n[len(top) + 1:] for n in names}
                missing = [m for m in MUST_CONTAIN if m not in have]
                if missing:
                    return {"ok": False, "restart": False,
                            "message": f"The archive is missing {missing[0]}, so "
                                       f"it is not CourseForge Studio. Nothing "
                                       f"was changed."}
                zf.extractall(tmpdir)
        except (zipfile.BadZipFile, OSError) as exc:
            return {"ok": False, "message": f"The download was not readable: {exc}",
                    "restart": False}

        staged = tmpdir / top
        log("checking that the new version starts…")
        problem = _will_not_start(staged)
        if problem:
            return {"ok": False, "restart": False,
                    "message": f"The new version does not start on this computer "
                               f"({problem}), so nothing was changed."}
        log("putting the new files in place…")
        try:
            count = _copy_over(staged, root, log, tmpdir / "before")
        except Rolledback as exc:
            return {"ok": False, "restart": False, "message": str(exc)}

    write_stamp(root, shown)
    return {"ok": True, "restart": True,
            "message": f"Updated to {shown or 'the latest version'}. "
                       f"{count} file(s) written. Restart to run it.{_libraries(root)}"}


def _libraries(root: Path) -> str:
    """The new version may be tested against newer libraries than are here."""
    said = libs.sentence(libs.behind(root))
    return "\n\n" + said if said else ""


def _apply_git(root: Path, repo: str, branch: str, sha: str, log) -> dict:
    """Fetch the pinned repository and fast-forward this checkout to `sha`.

    Fast-forward only: a checkout with its own commits is somebody's work, and
    merging into it or resetting it is a decision for them, not for a button.
    A file that differs from HEAD, or an untracked one where the update puts a
    file, is replaced only when its content is already one of the versions
    being installed; anything else refuses before the folder is touched.
    """
    def fail(message: str) -> dict:
        return {"ok": False, "restart": False, "message": message}

    log("fetching the new version with git…")
    code, _out, err = _run_git(root, "fetch", "--no-tags", _fetch_url(repo), branch,
                               timeout=300)
    if code != 0:
        return fail(f"git could not fetch the update: {_last_line(err)}")

    # The revision asked for, or the fetched head when that is newer on the
    # same branch: a version that came out after the check is the one to
    # install, or the next start offers an update again. If the branch was
    # rewound and the commit is gone, the head.
    target = _target(root, sha)
    if target != "FETCH_HEAD":
        code, _out, _err = _run_git(root, "merge-base", "--is-ancestor", target, "FETCH_HEAD")
        if code == 0:
            target = _git(root, "rev-parse", "FETCH_HEAD").strip() or target

    # Asked before anything on disk changes, so a refusal leaves it exactly
    # as it was.
    code, _out, _err = _run_git(root, "merge-base", "--is-ancestor", "HEAD", target)
    if code == 1:
        return fail("This checkout has commits of its own that are not on "
                    "GitHub, so it cannot simply move forward. Nothing was "
                    "changed; use git pull and settle it there.")
    dirty = dirty_files(root)
    upstream, local = _already_upstream(root, target, dirty)
    if local:
        return fail(f"This folder is a git checkout with {len(local)} change(s) "
                    f"that are not on GitHub ({_shown(local)}). Updating would "
                    f"overwrite work that exists nowhere else, so it is left "
                    f"alone. Commit or stash, then update again.")
    loose = _in_the_way(root, target)
    loose_up, loose_local = _already_upstream(root, target, loose)
    if loose_local:
        return fail(f"Files that git does not track are in the way of the "
                    f"update ({_shown(loose_local)}). Move them out of the folder, "
                    f"then update again. Nothing was changed.")
    replaced = upstream + loose_up
    saved = None
    if replaced:
        # Their content is in the history being installed, so nothing is lost
        # by replacing them. A copy goes into .git all the same.
        saved = _set_aside(root, replaced)
        log(f"{len(replaced)} file(s) here already match the new version; replacing them…")
        if upstream:
            _run_git(root, "checkout", "HEAD", "--", *upstream)
        for path in loose_up:
            try:
                (root / path).unlink()
            except OSError:
                pass

    # Files that only differ from HEAD in their cached size -- LF rewritten over
    # a CRLF checkout -- make the merge refuse as if they were edits. Re-adding
    # them records fresh stat data; their content already equals HEAD, so
    # nothing is staged.
    _run_git(root, "add", "-u")

    log("moving this checkout forward…")
    before = head_sha(root)
    code, out, err = _run_git(root, "merge", "--ff-only", "--no-edit", target,
                              timeout=120)
    if code != 0 and replaced:
        # Put the folder back the way it was found.
        _put_back(root, saved, replaced)
    if code != 0:
        text = f"{out}\n{err}"
        if "untracked working tree files would be overwritten" in text:
            names = [l.strip() for l in text.splitlines()
                     if l.startswith(("\t", "    ")) and l.strip()]
            shown = ", ".join(names[:3]) + (f" and {len(names) - 3} more"
                                            if len(names) > 3 else "")
            return fail(f"Files that git does not track are in the way of the "
                        f"update ({shown}). Move them out of the folder, then "
                        f"update again. Nothing was changed.")
        if "fast-forward" in text.lower() or "diverg" in text.lower():
            return fail("This checkout has commits of its own that are not on "
                        "GitHub, so it cannot simply move forward. Nothing was "
                        "changed; use git pull and settle it there.")
        return fail(f"git could not apply the update: {_last_line(err or out)}")

    after = head_sha(root)
    if after == before:
        return {"ok": True, "restart": False,
                "message": f"Already at {after[:7]}; nothing to update."}
    kept = (f" {len(replaced)} file(s) changed here already matched it; a copy "
            f"of each is in {saved}." if replaced and saved else "")
    return {"ok": True, "restart": True,
            "message": f"Updated to {after[:7]} with git.{kept} Restart to run it.{_libraries(root)}"}


def _last_line(text: str) -> str:
    lines = [l.strip() for l in (text or "").splitlines() if l.strip()]
    return lines[-1] if lines else "no reason given"


def _unsafe(name: str, top: str) -> bool:
    """A zip entry that would escape the install folder."""
    if name.startswith("/") or ".." in Path(name).parts:
        return True
    return not (name == top or name.startswith(top + "/"))


# The updater never touches these, whatever an archive happens to contain.
KEEP = {"config.json", "config.local.json", "secrets.json", STAMP,
        "canvas.token", "canvas.token.enc", "canvas.token.txt"}
KEEP_DIRS = {".git", "data", "__pycache__", ".venv", "venv"}


class Rolledback(OSError):
    """The copy failed; the message says what state the folder is in now."""


def _will_not_start(staged: Path) -> str:
    """Why the downloaded copy cannot be imported here, or "" when it can."""
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
    env.pop("PYTHONPATH", None)
    try:
        out = subprocess.run(
            [sys.executable, "-c", "import courseforge.server"], cwd=str(staged), env=env,
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.SubprocessError) as exc:
        return str(exc)[:200]
    return "" if out.returncode == 0 else _last_line(out.stderr)[:200]


def _place(src: Path, target: Path) -> None:
    """Written beside the target and moved into place, so a file is never left
    half-written."""
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(target.suffix + ".new")
    try:
        shutil.copy2(src, tmp)
        for wait in (0.1, 0.3, 0.6):
            try:
                os.replace(tmp, target)
                return
            except PermissionError:         # held open for a moment
                time.sleep(wait)
        os.replace(tmp, target)
    finally:
        tmp.unlink(missing_ok=True)


def _copy_over(src: Path, dst: Path, log, before: Path) -> int:
    """Copy the staged tree over the install, leaving the user's own files.

    All or nothing: every file about to change is copied to `before` first,
    and one that cannot be written puts all of them back. A mix of old and new
    modules may not import, and then not even the updater opens.
    """
    todo = []
    for path in sorted(src.rglob("*")):
        rel = path.relative_to(src)
        if path.is_dir() or set(rel.parts) & KEEP_DIRS or rel.name in KEEP:
            continue
        todo.append(rel)
    touched: list = []
    try:
        for rel in todo:
            if (dst / rel).exists():
                (before / rel).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(dst / rel, before / rel)
        for rel in todo:
            touched.append(rel)
            _place(src / rel, dst / rel)
            if len(touched) % 40 == 0:
                log(f"{len(touched)} files…")
    except OSError as exc:
        stuck = []
        for rel in reversed(touched):
            try:
                if (before / rel).exists():
                    _place(before / rel, dst / rel)
                else:
                    (dst / rel).unlink(missing_ok=True)
            except OSError:
                stuck.append(str(rel))
        if stuck:
            raise Rolledback(f"The new files could not be written ({exc}), and these could "
                             f"not be put back: {_shown(stuck)}. Re-run the update before "
                             "closing this window.") from exc
        raise Rolledback(f"The new files could not be written ({exc}). The version you had "
                         "is back in place and nothing changed.") from exc
    return len(todo)
