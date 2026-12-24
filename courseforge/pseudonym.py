"""Swap student identities for stable pseudonyms before text leaves the machine.

Best effort, not a guarantee: free-text PII (an unusual name written into an
essay, a name baked into a screenshot) can survive. The point is that the
roster mapping never leaves this machine, so a leak is not a roster leak.
"""
from __future__ import annotations

import re
import unicodedata
from functools import lru_cache
from itertools import permutations

from .identity import ALSO_WORDS

# Structured identifiers worth scrubbing regardless of pseudonymization.
PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}"), "[EMAIL]"),
    (re.compile(r"\(?\b\d{3}\)?[-.\s]\d{3}[-.\s]\d{4}\b"), "[PHONE]"),
    (re.compile(r"\b\d{3}\.[A-Za-z]\d{8,9}\b"), "[SISID]"),
    (re.compile(r"\b[A-Za-z]\d{8,9}\b"), "[USERID]"),
    (re.compile(r"\b\d{3}-\d{2}-\d{4}\b"), "[SSN]"),
]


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
            out = _replace_name(out, own_name, "[NAME]")
        return out

    def scrub_roster(self, text: str, own_name: str = "") -> str:
        """Replace every roster name with that student's tag, then structured PII.

        Whole names first, the longest ahead, so "Jordan Alvarez" is not left as
        "S-001 Alvarez" after a shorter token already matched. Classmates in a
        discussion or a quoted filename have to become tags too, not only the
        author. `own_name` is the author, who a name two students share is
        taken for.
        """
        return self.scrub(self._tagged(text, own_name)) if text else text

    def scrub_file_name(self, text: str, own_name: str = "", nickname=None) -> str:
        """The same for the name of a file, where names get run into other words.

        Whoever turned the file in is looked for hardest, because theirs is the
        name most likely to be there: PatLevel, doe2, pdoe. `nickname` gives the
        nickname for a user id.
        """
        if self.enabled and text and own_name:
            uid, tag = next(((row["user_id"], tag) for tag, row in self.identities.items()
                             if row["name"] == own_name), ("", "[NAME]"))
            own = _in_own_files(own_name, nickname(uid) if nickname and uid else "")
            text = _swap(unicodedata.normalize("NFC", text), own, tag, " ")
        return self.scrub(self._tagged(text, own_name, in_a_file=True), own_name=own_name)

    def _tagged(self, text: str, own_name: str = "", in_a_file: bool = False) -> str:
        if not self.enabled or not text:
            return text
        text = unicodedata.normalize("NFC", text)        # a Mac keeps accents apart from letters
        # Most of a class is not in any one text, and looking properly is slow, so
        # the letters of a name are looked for first.
        there = text.translate(_PLAIN).lower()
        together = re.sub(r"[\W\d_]+", "", there)
        here = []
        for tag, row in self.identities.items():
            name = row.get("name") or ""
            words, runs = _letters_of(name) if _size(name) else ((), ())
            if any(w in there for w in words):
                here.append((name, tag, in_a_file or any(run in together for run in runs)))
        here.sort(key=lambda person: -len(person[0]))
        written = [(name, tag) for name, tag, several in here if several]
        for name, tag in written:
            text = _swap(text, _whole(name, in_a_file), tag)
        for name, tag in written:
            text = _swap(text, _short(name, in_a_file), tag)
            # Code is graded too, and S001_Controller can still name a class.
            text = (_swap(text, _joined(name, True), tag, " ") if in_a_file
                    else _swap(text, _joined(name, False), tag.replace("-", ""), "_"))
        for name, tag, _ in sorted(here, key=lambda person: person[0] != own_name):
            text = _swap(text, _single(name, in_a_file), tag, " ")
        return text

    def map_json(self) -> dict:
        return {
            "note": "Pseudonym -> identity map. Local only. Never commit or transmit.",
            "identities": self.identities,
        }


# ------------------------------------------------------- a name as it is typed
# Word turns the mark in O'Neal into a curly one, a sync turns it into a _, and
# people type García where the roster has Garcia. It is the same name each time,
# so a name is looked for in a copy of the text with its accents off.
_PLAIN = {n: unicodedata.normalize("NFD", chr(n))[0]
          for n in [*range(0xC0, 0x250), *range(0x1E00, 0x1F00)]}
_PLAIN.update(str.maketrans("ØøŁłĐđı", "OoLlDdi"))

# Where a word starts and ends when words are run together: at anything that is
# not a letter, and at a capital. "PDoeLevel2" is P, Doe, Level, 2. One also ends
# before the lower case in "DOElevel" and the version in "doev2".
_LETTER = r"[^\W\d_]"
_CAPITAL = r"(?<=[a-z])(?=[A-Z])|(?=[A-Z][a-z])"
_START = rf"(?:(?<!{_LETTER})|{_CAPITAL})"
_END = rf"(?:(?!{_LETTER})|{_CAPITAL}|(?<=[A-Z][A-Z])(?=[a-z])|(?=[vV]\d))"
_GAP = r"[\W_]{0,3}"
_SUFFIXES = {"jr", "sr", "ii", "iii", "iv"}


def _size(word: str) -> int:
    """How many letters and digits are in it."""
    return sum(c.isalnum() for c in word)


def _words_of(name: str) -> list[str]:
    """The words of a name, without any Jr. or III."""
    words = [w.strip(",.()\"'") for w in re.split(r"[\s,]+", unicodedata.normalize("NFC", name))]
    return [w for w in words if _size(w) > 1 and w.lower() not in _SUFFIXES]


def _halves_of(name: str) -> list[str]:
    """Smith and Jones, for Smith-Jones."""
    return [half for w in _words_of(name) if "-" in w for half in w.split("-") if _size(half) > 1]


def _initial(name: str) -> str:
    """Any one of a name's initials, as a pattern."""
    words = re.split(r"[\W\d_]+", unicodedata.normalize("NFC", name).translate(_PLAIN).lower())
    letters = "".join(sorted({w[0] for w in words if w and w not in _SUFFIXES}))
    return f"(?i:[{letters}])" if letters else "(?!)"


def _stands_alone(word: str) -> bool:
    """Whether a nickname or half a name is hidden by itself: not when it is
    short, or an ordinary word too."""
    return len(word) > 3 and word.lower() not in ALSO_WORDS


@lru_cache(maxsize=4096)
def _letters_of(name: str) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """What a text has to have some of for the name to be in it: for a word of
    it, and for several of them, once everything but letters is taken out."""
    words = [*_words_of(name), *_halves_of(name)] or [name]
    long = [w for w in words if len(w) > 2] or words
    clues = {max(re.findall("[a-z]+", w.lower()) or [w.translate(_PLAIN).lower()], key=len)
             for w in long}
    bare = [re.sub(r"[\W\d_]+", "", unicodedata.normalize("NFC", w).translate(_PLAIN).lower())
            for w in [name, *words]]
    return tuple(clues), (bare[0], *{a + b for a, b in permutations(bare[1:], 2)})


def _spelled(word: str, in_a_file: bool = False) -> str:
    """One word of a name as a pattern, whatever became of its marks. On disk an
    accented letter can be a _, or a plain one with a _ after it."""
    mark = r"[\W_]?" if in_a_file else r"(?:[^\w\s]|_)?"
    # Not when that leaves too little to know it by.
    lost = in_a_file and sum(c.isascii() and c.isalpha() for c in word) > 2
    out = []
    for c in unicodedata.normalize("NFC", word):
        plain = c.translate(_PLAIN)
        out.append(mark if not c.isalnum()
                   else rf"(?:{plain}[\W_]?|[\W_])" if lost and plain != c
                   # In lower case, İ is an i with its dot after it.
                   else re.escape(plain) + "\u0307?" * (c == "İ"))
    return "".join(out)


def _any(words: list[str], in_a_file: bool) -> str:
    """Any of these words, in either case, the longest it can be."""
    forms = [_spelled(w, in_a_file) for w in sorted(words, key=len, reverse=True)]
    return f"(?i:{'|'.join(forms)})" if forms else "(?!)"


@lru_cache(maxsize=4096)
def _whole(name: str, in_a_file: bool) -> re.Pattern:
    """Finds a name as the roster has it."""
    said = r"\s+".join(_spelled(w, in_a_file) for w in name.split())
    return _found(f"(?i:{said})", in_a_file)


@lru_cache(maxsize=4096)
def _short(name: str, in_a_file: bool) -> re.Pattern | None:
    """Finds a person's first and last name without the middle one, or turned
    around: Doe, Pat."""
    words = [w for w in name.split() if w.strip(",.").lower() not in _SUFFIXES]
    if len(words) < 2:
        return None
    first, last = _spelled(words[0], in_a_file), _spelled(words[-1], in_a_file)
    # An Do, turned around, is in "what I can do, an example".
    turned = rf"|{last},\s*{first}" if max(len(words[0]), len(words[-1])) > 2 else ""
    return _found(rf"(?i:{first}\s+{last}{turned})", in_a_file)


@lru_cache(maxsize=4096)
def _single(name: str, in_a_file: bool) -> re.Pattern:
    """Finds each word of a name by itself."""
    words = [*_words_of(name), *filter(_stands_alone, _halves_of(name))]
    forms = [_any([w for w in words if _size(w) > 2], in_a_file)]
    # A.M. only with its dots. Without them it would be in "I am".
    forms += [f"(?i:{re.escape(w)})" for w in words if _size(w) < 3 <= len(w)]
    return _found(f"(?:{'|'.join(forms)})", in_a_file)


def _found(pattern: str, in_a_file: bool) -> re.Pattern:
    """As a word of its own. In a file's name, digits can be up against it."""
    return re.compile(rf"(?<!{_LETTER}){pattern}(?!{_LETTER})" if in_a_file
                      else rf"\b{pattern}\b")


@lru_cache(maxsize=4096)
def _joined(name: str, in_a_file: bool) -> re.Pattern | None:
    """Finds words of a name run together, as in PatDoe or Pat_Doe_chair.
    "patdoe", "jalvarez" and "JordanLevel" count in a file's name only: in a
    sentence, Ben Ding would be found in "bending"."""
    words = [*_words_of(name), *_halves_of(name)]
    if len(words) < 2:
        return None
    word = _any(words, in_a_file)
    forms = [rf"{word}(?:(?:_+|{_CAPITAL}){word}){{1,3}}"]
    long = [w for w in words if len(w) > 2]
    if in_a_file and long:
        word = _any(long, True)
        forms.append(rf"{word}(?:{_GAP}{word}){{1,3}}")
        forms += [_any([w], True) for w in long if _stands_alone(w)]
        forms += [_initial(name) + _any([w], True) for w in long
                  if _stands_alone(w) and len(w) > 4]
    return re.compile(rf"{_START}(?:{'|'.join(forms)}){_END}")


@lru_cache(maxsize=1024)
def _in_own_files(name: str, nickname: str = "") -> re.Pattern | None:
    """Finds a student in the name of a file they turned in, with an initial
    (pdoe, PatD) or another word run into it (PatLevel, doe2, alvarezlevel). In
    a classmate's files that would find people in ordinary words: C. Hair is in
    "chair". Some still get through: "patlevel" looks no different from
    "pattern"."""
    words = [*_words_of(name), *_halves_of(name)]
    alone = [w for w in words if len(w) > 2] or [a + b for a, b in permutations(words, 2)]
    alone += [nickname] * _stands_alone(nickname)
    if not alone:
        return None
    words += [nickname] * bool(nickname)
    one = _any(alone, True)
    part = f"(?:{_any(words, True)}|{_initial(f'{name} {nickname}')})"
    two = [rf"(?i:{_spelled(a, True)}{_GAP}{_spelled(b, True)})"
           for a, b in permutations(words, 2) if len(a + b) > 5]
    begins = [_START + _any([w], True) for w in alone if len(w) > 4 and _stands_alone(w)]
    return re.compile("|".join([
        rf"{_START}(?:{part}{_GAP}){{1,3}}{one}(?:{_GAP}{part}){{0,3}}{_END}",
        rf"{_START}{one}(?:{_GAP}{part}){{1,3}}{_END}", *two, _START + one + _END, *begins]))


def _swap(text: str, found: re.Pattern | None, tag: str, gap: str = "") -> str:
    """The text with the tag wherever a name is found. `gap` keeps the tag apart
    from a word the name was run into."""
    out, end = [], 0
    for m in found.finditer(text.translate(_PLAIN)) if found else ():
        before, after = text[m.start() - 1:m.start()], text[m.end():m.end() + 1]
        out += [text[end:m.start()], gap * before.isalnum(), tag, gap * after.isalnum()]
        end = m.end()
    return "".join([*out, text[end:]])


def _replace_name(text: str, name: str, repl: str) -> str:
    """Replace a person's name, however it is typed."""
    if not text or not _size(name or ""):
        return text
    text = unicodedata.normalize("NFC", text)
    for finds in (_whole, _short, _joined, _single):
        text = _swap(text, finds(name, False), repl, "_")
    return text


def _strip_name(text: str, name: str) -> str:
    """Replace the student's own name tokens with [NAME], case-insensitively."""
    return _replace_name(text, name, "[NAME]")
