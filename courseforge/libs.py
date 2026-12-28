"""Whether the libraries installed here are the ones this version was tested on.

An update replaces requirements.lock along with the code, and nothing else ever
looked at it again: a security fix in the library that opens student files
reached nobody who had already installed the Studio. This says so. It never
installs anything.
"""
from __future__ import annotations

import re
import sys
from importlib import metadata
from pathlib import Path

LOCK = "requirements.lock"
COMMAND = "python -m pip install -r requirements.lock"
_PIN = re.compile(r"^([A-Za-z0-9][\w.\-]*)==([^\s;\\]+)\s*(?:;\s*(.*?))?\s*\\?$", re.MULTILINE)


def _version(text: str) -> tuple:
    return tuple(int(n) for n in re.findall(r"\d+", text)[:4])


def pins(text: str) -> dict[str, str]:
    """{library: version} from the lock, without the ones for another system."""
    out = {}
    for name, version, marker in _PIN.findall(text or ""):
        if "win32" in marker and sys.platform != "win32":
            continue
        out[name.lower()] = version
    return out


def behind(root: Path) -> list[dict]:
    """Every library that is missing or older than the lock says. A newer one is
    somebody's own choice and is left out."""
    try:
        text = (Path(root) / LOCK).read_text(encoding="utf-8")
    except OSError:
        return []
    out = []
    for name, want in pins(text).items():
        try:
            have = metadata.version(name)
        except metadata.PackageNotFoundError:
            have = ""
        if not have or _version(have) < _version(want):
            out.append({"name": name, "have": have, "want": want})
    return out


def sentence(rows: list[dict]) -> str:
    """What to tell the person, or "" when there is nothing to do."""
    if not rows:
        return ""
    names = ", ".join(f"{r['name']} {r['have'] or 'missing'} (needs {r['want']})" for r in rows[:4])
    more = f" and {len(rows) - 4} more" if len(rows) > 4 else ""
    return (f"Some libraries here are older than this version was tested with: {names}{more}. "
            f"Close the Studio, open a black window in its folder and run: {COMMAND}")
