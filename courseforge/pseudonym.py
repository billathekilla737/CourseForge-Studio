"""Swap student identities for stable pseudonyms before text leaves the machine.

Best effort, not a guarantee: free-text PII (an unusual name written into an
essay, a name baked into a screenshot) can survive. The point is that the
roster mapping never leaves this machine, so a leak is not a roster leak.
"""
from __future__ import annotations

import functools
import re
import unicodedata
from urllib.parse import unquote

from .extract import ARCHIVE_EXT, CODE_EXT, IMAGE_EXT, TEXT_EXT, VIDEO_EXT

# Structured identifiers worth scrubbing regardless of pseudonymization.
PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}"), "[EMAIL]"),
    (re.compile(r"\(?\b\d{3}\)?[-.\s]\d{3}[-.\s]\d{4}\b"), "[PHONE]"),
    (re.compile(r"\b\d{3}\.[A-Za-z]\d{8,9}\b"), "[SISID]"),
    (re.compile(r"\b[A-Za-z]\d{8,9}\b"), "[USERID]"),
    (re.compile(r"\b\d{3}-\d{2}-\d{4}\b"), "[SSN]"),
]

# Where a filename sits in text: the line above each file's text
# (extract.Submission.text), the one above a transcript (videoread.as_text),
# and any path with a file's ending, which is how a comment, a link, a Blender
# report or a line of code names one. Stored text has these lines already, so
# they are found here, on the way out, and not where they are written.
_ENDINGS = "|".join(sorted(
    {ext[1:] for ext in IMAGE_EXT | VIDEO_EXT | TEXT_EXT | CODE_EXT | ARCHIVE_EXT}
    | set("docx doc pptx ppt xlsx xlsm xls pdf odt pages blend blend1 fbx obj glb gltf stl "
          "svg psd tga exr hdr wav mp3 m4a rar 7z".split())))
_GAP = r"""\s"<>(){}\[\]|,;:="""
_FILENAME = re.compile(
    r"^--- .+ ---$|^## Video: .+$"
    rf"|(?<![^{_GAP}])(?:[^{_GAP}/\\]*[/\\])*[^{_GAP}/\\]+(?: ?\(\d+\))?\.(?:{_ENDINGS})(?![^\W_]|\()",
    re.MULTILINE | re.IGNORECASE)

# In a filename a name is seldom a word by itself: Pat_Doe_essay, PatDoe2,
# essay-patdoe. So a word there also ends at an underscore, a digit, or the
# capital that starts the next one.
_LETTER = r"[^\W\d_]"
_HUMP = r"(?<=[a-z])(?=[A-Z])|(?=[A-Z][a-z])"
_START = rf"(?:(?<!{_LETTER})|{_HUMP})"
_STOP = rf"(?:(?!{_LETTER})|{_HUMP})"
# Between two words of a name, in one part of a path. Run together, one of them
# needs three letters: the "tile" in tileSet and floorTile is not Ti Le.
_JOIN = (rf"(?:[^\w/\\]{{1,5}}|{_HUMP}"
         r"|(?<=[A-Za-z][a-z]{2})|(?<=[A-Z]{3})|(?=[a-z]{3}|[A-Z]{3}))")
_WORD = re.compile(rf"{_LETTER}(?:[.'\u2019]?{_LETTER})+")      # Pat, O'Neil, T.J
_ACCENTED = frozenset("aeiounc")        # letters a roster may show without their accent


class Pseudonymizer:
    """Assigns S-001, S-002... in stable user-id order for one assignment."""

    def __init__(self, users: list[dict], enabled: bool = True):
        self.enabled = enabled
        self.by_user: dict[str, str] = {}
        self.identities: dict[str, dict] = {}
        for index, user in enumerate(sorted(users, key=lambda u: int(u.get("id", 0))), start=1):
            uid = str(user.get("id"))
            tag = f"S-{index:03d}"
            self.by_user[uid] = tag
            self.identities[tag] = {
                "user_id": uid,
                "name": user.get("name", ""),
                "sortable_name": user.get("sortable_name", ""),
            }

    def tag(self, user_id) -> str:
        uid = str(user_id)
        if not self.enabled:
            return uid
        return self.by_user.get(uid, f"U-{uid}")

    def label(self, user_id, name: str) -> str:
        """What the model is told to call this student."""
        return self.tag(user_id) if self.enabled else name

    def scrub(self, text: str, own_name: str = "") -> str:
        """Remove structured PII and, when enabled, the student's own name."""
        if not text:
            return text
        out = text
        for pattern, repl in PATTERNS:
            out = pattern.sub(repl, out)
        if self.enabled and own_name:
            out = _strip_name(out, own_name)
        return out

    def scrub_roster(self, text: str, own_name: str = "") -> str:
        """Replace every roster name with that student's tag, then structured PII.

        Longest names first so "Jordan Alvarez" is not left as "S-001 Alvarez"
        after a shorter token already matched. Classmates in a discussion or a
        quoted filename have to become tags too, not only the author.

        `own_name` is whose work this is: "Pat_essay.docx" is their file, even
        with another Pat in the class.
        """
        if not text:
            return text
        out = text
        if self.enabled:
            out = _scrub_filenames(out, self._people(own_name))
            for name, tag in self._people():
                out = _replace_name(out, name, tag)
        return self.scrub(out)

    def scrub_filename(self, name: str, own_name: str = "") -> str:
        """A filename, or a label with one in it, as a model may see it."""
        if not self.enabled:
            return self.scrub(name)
        return _scrub_filename(name, [*self._people(own_name), (own_name, "[NAME]")])

    def _people(self, first: str = "") -> list[tuple[str, str]]:
        """(name, tag) for everyone on the roster: `first`, then longest names first."""
        rows = [(row.get("name") or "", self.by_user.get(str(row.get("user_id")), ""))
                for row in self.identities.values()]
        return sorted((r for r in rows if r[0] and r[1]), key=lambda r: (r[0] != first, -len(r[0])))

    def map_json(self) -> dict:
        return {
            "note": "Pseudonym -> identity map. Local only. Never commit or transmit.",
            "identities": self.identities,
        }


def _replace_name(text: str, name: str, repl: str) -> str:
    """Replace a person's name tokens, case-insensitively."""
    if not name or not text:
        return text
    text = _swap(re.compile(rf"\b{re.escape(name)}\b", re.IGNORECASE), repl, text)
    tokens = {t.strip(",.") for t in re.split(r"[\s,]+", name) if len(t.strip(",.")) >= 3}
    for token in sorted(tokens, key=len, reverse=True):
        text = re.sub(rf"\b{re.escape(token)}\b", repl, text, flags=re.IGNORECASE)
    return text


def _strip_name(text: str, name: str) -> str:
    """Replace the student's own name tokens with [NAME], case-insensitively."""
    return _replace_name(_scrub_filenames(text, [(name, "[NAME]")]), name, "[NAME]")


def _swap(pattern: re.Pattern[str], repl: str, text: str) -> str:
    """Every match replaced, with "_" read as a space so \\b works beside one.

    Underscores touching a match go with it, and a space is left where it
    touched a letter or digit: a tag is turned back into a name by \\b too,
    which would not see it in "S-001_essay".
    """
    out, at = [], 0
    for m in pattern.finditer(text.replace("_", " ")):
        before = text[at:m.start()].rstrip("_")
        at = m.end()
        while text[at:at + 1] == "_":
            at += 1
        out += [before, " " if before[-1:].isalnum() else "", repl,
                " " if text[at:at + 1].isalnum() else ""]
    return "".join(out) + text[at:]


def _scrub_filenames(text: str, people: list[tuple[str, str]]) -> str:
    """Names out of every filename in a text; the rest of it is not touched."""
    return _FILENAME.sub(lambda m: _scrub_filename(m.group(0), people), text)


def _scrub_filename(filename: str, people: list[tuple[str, str]]) -> str:
    """One filename with the names in it replaced, or exactly as it came.

    Whole names go first, for everyone: "Pat_Doe" is Pat Doe's, not the first
    Pat's on the roster. A first name alone goes to whoever is first in `people`.
    """
    # Canvas gives some names percent-encoded. A line break in one must not
    # become a line break in the prompt.
    plain = _no_accents(re.sub(r"\s", " ", unquote(filename)))
    have = set(plain.lower())
    whole, single = [], []
    for name, repl in people:
        together, words = _name_patterns(name)
        here = [w for w in words if w[0] <= have]     # mostly none, and quick to tell
        if len(here) > 1:
            whole.append((together, repl))
        single += [(size, pattern, repl) for _, size, pattern in here if pattern]
    single.sort(key=lambda row: row[0], reverse=True)
    out = plain
    for pattern, repl in PATTERNS:        # an address goes whole, "_" and all
        out = pattern.sub(repl, out)
    for pattern, repl in [*whole, *(row[1:] for row in single), *PATTERNS]:
        out = _swap(pattern, repl, out)
    return filename if out == plain else out


@functools.lru_cache(maxsize=2048)
def _name_patterns(name: str) -> tuple[re.Pattern[str] | None, list[tuple]]:
    """How one name can look in a filename: two or more of its words together,
    then for each word the letters that have to be there, its length and its
    pattern. A word of two letters has none, and only counts beside another."""
    words = sorted(set(_WORD.findall(unicodedata.normalize("NFC", name))),
                   key=lambda w: (-len(w), w))
    size = {w: sum(c.isalpha() for c in w) for w in words}
    long = [w for w in words if size[w] > 2 or len(words) == 1]
    together = None
    if len(words) > 1:
        part = f"(?i:{'|'.join(_spelled(w, beside=True) for w in words)})"
        together = rf"{_START}{part}(?:{_JOIN}{part}){{1,5}}{_STOP}"
        if long:            # run into something: essaypat_doe, pat_doefinal, essaypatdoefinal
            full = f"(?i:{'|'.join(map(_spelled, long))})"
            together += (rf"|{full}(?:{_JOIN}{part}){{1,5}}{_STOP}"
                         rf"|{_START}(?:{part}{_JOIN}){{1,5}}{full}"
                         rf"|{full}{{2,5}}")
        together = re.compile(together)
    return together, [
        (_sure(w), size[w], re.compile(rf"{_START}(?i:{_spelled(w)}){_STOP}") if w in long else None)
        for w in words]


def _sure(word: str) -> frozenset[str]:
    """The letters of a word that no accent can have taken."""
    return frozenset(c for c in word.lower() if c.isascii() and c.isalpha()) - _ACCENTED


def _spelled(word: str, beside: bool = False) -> str:
    """One word of a name as a pattern, for a filename with its accents off.

    O'Neil is also O_Neil and ONeil. A saved file has "_" where an accent was
    (grader._file_name), so José is Jos_ there, and Ángel is ngel once the "_"
    is trimmed. A roster may not show the accent; a "_" is then only taken for
    a letter `beside` the rest of the name, because log_n.png is not Logan's.
    """
    plain = sum(c.isascii() and c.isalpha() for c in word)
    out = ""
    for i, c in enumerate(word):
        letter = _no_accents(c)
        if c.isascii():
            lost = beside and _sure(word) and c.lower() in _ACCENTED and (plain > 3 or i > 1)
        else:
            lost = plain > (1 if beside else 2)
        if not c.isalpha():
            out += r"\W?"
        elif not lost:
            out += letter
        elif not i:
            out += f"(?:{letter} ?)?"
        elif i < len(word) - 1:
            out += f"[{letter} ] ?"
        else:
            out += f"{letter}?"
    return out


def _no_accents(text: str) -> str:
    if text.isascii():
        return text
    return unicodedata.normalize("NFC", "".join(
        c for c in unicodedata.normalize("NFD", text) if not unicodedata.combining(c)))
