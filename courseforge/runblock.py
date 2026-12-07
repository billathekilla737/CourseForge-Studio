"""The block Grade all writes into an assignment's instructions, and Claude's
reading of it.

Grade all keeps a run's instructions in each ticked assignment's
instructions.md, between two marker lines, because that is where everything
that applies them reads (see courseforge/gradeall). Inside the block, after
the instructor's words, one more line can record what Claude read those words
to say about late penalties:

    [Grade all: for every assignment in the run]
    Do not take off any points for submissions being late.
    [late penalty, read by Claude: waived for everyone | 3f2a9c1d]
    [end of Grade all instructions]

The reading is made once, from the instructor's text alone (never student
work), and shown before the run starts. latepolicy then follows it for the
block instead of matching phrases. The key at the end is a hash of the words
it read: edit them on the assignment page and the key no longer matches, so
the line is ignored and the phrase rules read the new words instead.

This module has no imports from the app, so latepolicy and gradeall can both
use it.
"""
from __future__ import annotations

import hashlib
import re

BEGIN = "[Grade all: for every assignment in the run]"
END = "[end of Grade all instructions]"
READ_PREFIX = "[late penalty, read by Claude:"

_READING = re.compile(
    r"^\[late penalty, read by Claude: (?P<what>[^\]|\n]+?) \| (?P<key>[0-9a-f]{8})\][ \t]*$",
    re.M)


def normalize(text: str) -> str:
    text = str(text or "").replace("\r\n", "\n").replace("\r", "\n")
    return "\n".join(line.rstrip() for line in text.strip().split("\n"))


def key_of(text: str) -> str:
    """Eight hex digits naming exactly these words."""
    return hashlib.sha256(normalize(text).encode("utf-8")).hexdigest()[:8]


def _parts(text: str):
    """(own, inner, block_raw) where inner is everything between the markers."""
    text = str(text or "")
    start = text.find(BEGIN)
    if start < 0:
        return text.strip(), "", ""
    end = text.find(END, start)
    stop = end + len(END) if end >= 0 else len(text)
    inner = text[start + len(BEGIN):end if end >= 0 else len(text)]
    own = (text[:start] + text[stop:]).strip()
    return own, inner, text[start:stop]


def split(text: str) -> tuple[str, str, dict | None]:
    """(the assignment's own instructions, the run's words, Claude's reading).

    The reading is None when there is none, or when its key does not match
    the words: a reading of other words is not a reading of these.
    """
    own, inner, _raw = _parts(text)
    match = _READING.search(inner)
    said = normalize(_READING.sub("", inner))
    if not match or match.group("key") != key_of(said):
        return own, said, None
    return own, said, _parse(match.group("what"))


def _parse(what: str) -> dict | None:
    what = what.strip()
    if what == "waived for everyone":
        return {"scope": "all", "names": []}
    if what == "not waived":
        return {"scope": "none", "names": []}
    if what.startswith("waived for:"):
        names = [n.strip() for n in what[len("waived for:"):].split(";") if n.strip()]
        return {"scope": "some", "names": names} if names else {"scope": "none", "names": []}
    return None


def reading_line(reading: dict, said: str) -> str:
    """The line that records a reading of `said`."""
    scope = (reading or {}).get("scope")
    if scope == "all":
        what = "waived for everyone"
    elif scope == "some" and (reading.get("names") or []):
        clean = [re.sub(r"[\]|;\n]", " ", str(n)).strip() for n in reading["names"]]
        what = "waived for: " + "; ".join(n for n in clean if n)
    else:
        what = "not waived"
    return f"{READ_PREFIX} {what} | {key_of(said)}]"


def compose(own: str, said: str, reading: dict | None = None) -> str:
    """An assignment's instructions with the run's block at the end."""
    own, said = str(own or "").strip(), normalize(said)
    if not said:
        return own
    lines = [BEGIN, said]
    if reading is not None:
        lines.append(reading_line(reading, said))
    lines.append(END)
    block = "\n".join(lines)
    return f"{own}\n\n{block}" if own else block


def with_own(text: str, own: str) -> str:
    """Replace the assignment's own instructions, keeping the block exactly."""
    _old, _inner, raw = _parts(text)
    own = str(own or "").strip()
    if not raw:
        return own
    return f"{own}\n\n{raw}" if own else raw
