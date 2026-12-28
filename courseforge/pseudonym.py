"""Swap student identities for stable pseudonyms before text leaves the machine.

Best effort, not a guarantee: free-text PII (an unusual name written into an
essay, a name baked into a screenshot) can survive. The point is that the
roster mapping never leaves this machine, so a leak is not a roster leak.
"""
from __future__ import annotations

import re
import unicodedata
from functools import lru_cache, partial
from itertools import combinations, permutations
from urllib.parse import unquote, unquote_plus

from . import nicknames
from .extract import ARCHIVE_EXT, CODE_EXT, IMAGE_EXT, TEXT_EXT, VIDEO_EXT
from .identity import ALSO_WORDS, MAYBE_WORDS

# Structured identifiers worth scrubbing regardless of pseudonymization.
PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}"), "[EMAIL]"),
    (re.compile(r"(?:\(\d{3}\)\s?|\b\d{3}[-.\s])\d{3}[-.\s]\d{4}\b"), "[PHONE]"),
    # Ten digits together, as an area code has them. Not the largest whole
    # numbers a program can hold, which are in a lot of students' code.
    (re.compile(r"(?<![\w.=\-/])(?!2147483647|2147483648|4294967295|4294967296)"
                r"[2-9]\d{2}[2-9]\d{6}(?![\w.])"), "[PHONE]"),
    (re.compile(r"\b\d{3}\.[A-Za-z]\d{8,9}\b"), "[SISID]"),
    (re.compile(r"\b[A-Za-z]\d{8,9}\b"), "[USERID]"),
    (re.compile(r"\b\d{3}-\d{2}-\d{4}\b"), "[SSN]"),
    # A number somebody labelled as their id: "Student ID: 12345678", "ID# 12345678".
    # A bare number is left, because code and arithmetic are full of them; the
    # ids on the class list go whether they are labelled or not (see _ids_of).
    (re.compile(r"(?:\b(?i:(?:student|college|school|banner|sis|user|login)[ _\-]*(?:id|number|no\.?|#))"
                r"|\bID)(?i:[ _]*(?:number|no\.?|#))?\s*[:=\-]?\s*\d{7,10}\b"), "[STUDENTID]"),
]
_MIN_ID = 7


def _ids_of(users) -> re.Pattern | None:
    """The login and SIS ids on a class list, and the digits in one by themselves,
    which is how a student types it."""
    out = set()
    for user in users:
        for field in ("login_id", "sis_user_id", "sis_login_id", "integration_id"):
            value = str(user.get(field) or "").strip()
            digits = max(re.findall(r"\d+", value) or [""], key=len)
            if len(digits) >= _MIN_ID:
                out |= {value, digits}
            elif len(value) >= _MIN_ID and re.search(r"\d", value):
                out.add(value)
    if not out:
        return None
    return re.compile(r"(?<![^\W_])(?:" + "|".join(re.escape(v) for v in sorted(out, key=len, reverse=True))
                      + r")(?![^\W_])", re.IGNORECASE)

# Where a filename sits in a text: the line above each file's own text
# (extract.Submission.text), and any path with a file's ending, which is how a
# comment, a link, a scene report or a line of code names one. The folder that
# says whose computer a path is on is read as one too. Stored text has all of
# these already, so they are found here, on the way out, and not where they are
# written.
_ENDINGS = ({ext[1:] for ext in IMAGE_EXT | VIDEO_EXT | TEXT_EXT | CODE_EXT | ARCHIVE_EXT}
            | set("docx doc pptx ppt xlsx xlsm xls pdf odt odp ods pages key ipynb blend blend1 "
                  "fbx obj glb gltf stl max ma mb ztl spp svg psd kra tga exr hdr wav mp3 m4a "
                  "unitypackage uasset umap rar 7z".split()))
_BREAK = r"""\s"<>(){}\[\]|,;:="""
_NAMED = re.compile(
    r"(?<=^--- ).+(?= ---$)"
    rf"|(?<![^{_BREAK}])(?:[^{_BREAK}/\\]*[/\\])*[^{_BREAK}/\\]+(?: ?\(\d+\))?"
    rf"\.(?:{'|'.join(sorted(_ENDINGS))})(?![^\W_]|\()"
    r"|(?:(?<=\bUsers[\\/])|(?<=\bhome[\\/]))[\\/]*[\w.\-]+",
    re.MULTILINE | re.IGNORECASE)
# A script, by itself or in a label: "download failed: door.py (HTTP 404)". There
# are .c and .m files, but J.C. and A.M. are people.
_SCRIPT = re.compile(
    r"(?:^|(?<=: ))(?!(?:[^\W_]\.)+[^\W_](?: \(|$))"
    rf"\S+\.(?:{'|'.join(sorted(ext[1:] for ext in CODE_EXT))})(?= \(|$)", re.IGNORECASE)


_TAG_LEFT = re.compile(r"\b(?:S[-_]?(\d{3})|U-\d{3,})\b")


def tag_left_in(text: str, class_size: int) -> str:
    """A student's tag still in words on their way to a student, or "".

    An S-300 is a car when there are thirty in the class.
    """
    for m in _TAG_LEFT.finditer(text or ""):
        if m[1] is None or 0 < int(m[1]) <= max(class_size, 1):
            return m[0]
    return ""


class Pseudonymizer:
    """Assigns S-001, S-002... in stable user-id order for one assignment."""

    def __init__(self, users: list[dict], enabled: bool = True):
        self.enabled = enabled
        users = list(users)
        self.ids = _ids_of(users)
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
        if self.ids:
            out = self.ids.sub("[STUDENTID]", out)
        if self.enabled and own_name:
            out = _strip_name(out, own_name)
        return out

    def scrub_roster(self, text: str, own_name: str = "", files=()) -> str:
        """Replace every roster name with that student's tag, then structured PII.

        Classmates in a discussion or a quoted filename have to become tags too,
        not only the author. `own_name` is the author: "Pat_essay.docx" is their
        file, and "Pat" is them, even with another Pat in the class. `files` are
        names of theirs that the text may mention some other way: without the
        ending, or in a sentence and with spaces in it.
        """
        if self.enabled and text:
            text = _names_out(text, self._people(own_name), own_name, files)
        return self.scrub(text)

    def scrub_filename(self, name: str, own_name: str = "") -> str:
        """A filename, or a label with one in it, as a model may see it."""
        if not self.enabled:
            return self.scrub(name)
        if self.ids:
            name = self.ids.sub("[STUDENTID]", name)
        return _filename(name, partial(_part, people=self._people(own_name), own_name=own_name))

    def _people(self, own_name: str = "") -> list[tuple[str, str, str]]:
        """(name, tag, nickname) of everyone to look for, the longest name first
        and the author ahead of a name of the same length. An author who is not
        on the roster has no tag to go by."""
        book = nicknames.current()
        nicks = nicknames.plain(book.read()) if book else {}
        rows = [(row.get("name") or "", self.by_user.get(str(row.get("user_id")), tag),
                 nicks.get(str(row.get("user_id")), "")) for tag, row in self.identities.items()]
        if own_name not in [name for name, _tag, _nick in rows]:
            rows.append((own_name, "[NAME]", ""))
        return sorted((row for row in rows if _size(row[0])),
                      key=lambda row: (-len(row[0]), row[0] != own_name))

    def map_json(self) -> dict:
        return {
            "note": "Pseudonym -> identity map. Local only. Never commit or transmit.",
            "identities": self.identities,
        }


# ------------------------------------------------------------ names in a text
def _names_out(text: str, people: list[tuple], own_name: str = "", files=()) -> str:
    """A text with a tag for every name in it.

    Whole names go first, the longest ahead, so "Jordan Alvarez" is not left as
    "S-001 Alvarez" after a shorter token already matched. Filenames are next,
    since they have rules of their own, and then what is left, word by word.
    """
    text = unicodedata.normalize("NFC", text)        # a Mac keeps accents apart from letters
    # Most of a class is not in any one text, and looking properly is slow, so
    # the letters of a name are looked for first.
    there = text.translate(_PLAIN).lower()
    together = re.sub(r"[\W\d_]+", "", there)
    here, whole = [], []
    for name, tag, _nick in people:
        clues, runs, _bare_words = _clues(name)
        if any(clue in there for clue in clues):
            here.append((name, tag))
            if any(run in together for run in runs):
                whole.append((name, tag))
    for finds in (_whole, _short):
        for name, tag in whole:
            text = _swap(text, finds(name), tag)

    part = lru_cache(maxsize=None)(partial(_part, people=people, own_name=own_name))
    clean = partial(_filename, clean_part=part)
    text = _NAMED.sub(lambda m: clean(m[0]), _known_files(text, files, clean))

    for name, tag in whole:
        text = _swap(text, _joined(name), tag, code=True)
    for found, tag in _by_length(_single, here, there, own_name):
        text = _swap(text, found, tag)
    return text


def _known_files(text: str, files, clean) -> str:
    """The text with these files called what they are called everywhere else:
    over the file's own text, in a sentence, in another case, or, for a script,
    as the name of its class."""
    there, swaps = text.lower(), {}
    names = {n for f in files for n in (f, unquote_plus(f), re.split(r"[/\\]", f)[-1])}
    for name in sorted(names | {script for n in names for script in _SCRIPT.findall(n)}):
        stem, dot, ext = name.rpartition(".")
        if (stem or name).lower() not in there:
            continue
        safe = clean(name)
        if safe != name:
            swaps[name.lower()] = safe
            if stem and dot + ext.lower() in CODE_EXT:
                swaps.setdefault(stem.lower(), safe[:-len(dot + ext)])
    if not swaps:
        return text
    found = "|".join(re.escape(n) for n in sorted(swaps, key=len, reverse=True))
    # An i finds a Turkish one too, and the name with that isn't in swaps.
    return re.sub(rf"(?<!\w)(?:{found})(?!\w)", lambda m: swaps.get(m[0].lower()) or clean(m[0]),
                  text, flags=re.IGNORECASE)


def _strip_name(text: str, name: str) -> str:
    """Replace the student's own name with [NAME], however it is typed."""
    return _names_out(text, [(name, "[NAME]", "")], name) if text and _size(name or "") else text


def _by_length(finds, people: list[tuple], there: str, own_name: str) -> list[tuple]:
    """(pattern, tag) for each word of these names that may be `there`. The
    longest goes first, or Garcia would be taken out of Garcia-Lopez, and a word
    two of them share is the author's."""
    rows = [(-size, who[0] != own_name, found, tag) for *who, tag in people
            for size, clue, found in finds(*who) if clue in there]
    return [row[2:] for row in sorted(rows, key=lambda row: row[:2])]


# -------------------------------------------------------- names in a filename
def _filename(name: str, clean_part) -> str:
    """One filename with the names in it replaced, or exactly as it came.

    A name in there is seldom a word by itself: Pat_Doe_essay, PatDoe2, pdoe.
    Only the name changes, so a path still reads as one. The parts of a path are
    done one at a time, or "Doe/Pat_1.png" would lose its folder.
    """
    # Canvas gives some names percent-encoded. A line break in one must not
    # become a line break in the prompt.
    plain = unicodedata.normalize("NFC", re.sub(r"\s", " ", unquote(name)))
    out = "".join(part if n % 2 else clean_part(part)
                  for n, part in enumerate(re.split(r"([/\\])", plain)))
    return name if out == plain and len(name.splitlines()) < 2 else out


def _part(part: str, people: list[tuple], own_name: str) -> str:
    """Whole names go first, for everyone: "Pat_Doe" is Pat Doe's, not the first
    Pat's on the roster. A first name alone is the author's before anyone's."""
    code = bool(_SCRIPT.search(part))
    for pattern, repl in PATTERNS:              # an address goes whole, "_" and all
        part = pattern.sub(repl, part)
    letters = re.sub(r"[\W\d_]+", "", part.translate(_PLAIN).lower())
    left = _bare(letters)
    here = []
    for name, tag, nick in people:
        clues, _runs, bare = _clues(name, nick)
        if (any(clue in letters for clue in clues)
                or sum(all(run in left for run in word) for word in bare) > 1):
            here.append((name, nick, tag))
    for name, nick, tag in here:
        part = _swap(part, _together(name, nick), tag, code)
    for name, nick, tag in here:
        if name == own_name:
            part = _swap(part, _in_own_files(name, nick), tag, code)
    for found, tag in _by_length(_alone, here, letters, own_name):
        part = _swap(part, found, tag, code)
    for pattern, repl in PATTERNS:              # and the ones an "_" was up against
        part = _swap(part, pattern, repl, code, seen=part.replace("_", " "))
    return part


# ------------------------------------------------------- a name as it is typed
# Word turns the mark in O'Neal into a curly one, a sync turns it into a _, and
# people type García where the roster has Garcia. It is the same name each time,
# so a name is looked for in a copy of the text with its accents off.
_PLAIN = {n: unicodedata.normalize("NFD", chr(n))[0]
          for n in [*range(0xC0, 0x250), *range(0x1E00, 0x1F00)]}
_PLAIN.update(str.maketrans("ØøŁłĐđı", "OoLlDdi"))
_ACCENTED = "aeiounc"           # letters a roster may show without their accent

# Where a word starts and ends when words are run together: at anything that is
# not a letter, and at a capital. "PDoeLevel2" is P, Doe, Level, 2. One also ends
# before the lower case in "DOElevel" and the version in "doev2".
_LETTER = r"[^\W\d_]"
_CAPITAL = r"(?<=[a-z])(?=[A-Z])|(?=[A-Z][a-z])"
_START = rf"(?:(?<!{_LETTER})|{_CAPITAL})"
_END = rf"(?:(?!{_LETTER})|{_CAPITAL}|(?<=[A-Z][A-Z])(?=[a-z])|(?=[vV]\d))"
_GAP = r"[\W_]{0,5}"
_SUFFIXES = {"jr", "sr", "ii", "iii", "iv"}
# Names of three letters are as often a word in the name of a file: MaxSpeed.cs,
# LowPolyTree.fbx, WinScreen.unity.
_ORDINARY = ALSO_WORDS | set(
    "ace ash bay bob box cam day dot fox gem guy hay hue ivy jet key kit lan law lot low mac man "
    "mat max min pen ray red rod sol son sun tag tan toy tri val van von web win".split())


_WORDS_TOO = _ORDINARY | MAYBE_WORDS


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


def _stands_alone(word: str, size: int = 4) -> bool:
    """Whether a word is taken for the name with nothing beside it to say so:
    not when it is short, or an ordinary word too."""
    return len(word) >= size and word.lower() not in _ORDINARY


def _letters(word: str) -> str:
    return re.sub(r"[\W\d_]+", "", unicodedata.normalize("NFC", word).translate(_PLAIN).lower())


def _bare(word: str) -> str:
    """Its letters that no accent can have taken."""
    return re.sub(rf"[\W\d_{_ACCENTED}]+", "", word.lower())


def _clue(word: str) -> str:
    """Letters that are there if the word is, whatever became of its accents."""
    return max(re.findall("[a-z]+", word.lower()) or [word.translate(_PLAIN).lower()], key=len)


@lru_cache(maxsize=4096)
def _clues(name: str, nick: str = "") -> tuple[tuple, tuple, tuple]:
    """What a text has to have some of for the name to be in it: for a word of
    it; for several of them, once everything but letters is taken out; and for
    each word in turn, when any of its accents may be lost."""
    words = [*_words_of(name), *_halves_of(name)] or [name]
    nicks = [nick] if nick else []
    return (tuple({_clue(w) for w in [*([w for w in words if len(w) > 2] or words), *nicks]}),
            (_letters(name), *{a + b for a, b in permutations(map(_letters, words), 2)}),
            tuple(tuple(map(_bare, re.split(r"[^\x00-\x7f]+", w))) for w in [*words, *nicks]))


def _spelled(word: str, in_a_file: bool = False, beside: bool = False) -> str:
    """One word of a name as a pattern, whatever became of its marks.

    A saved file has a _ where an accent was (grader._file_name), so José is
    Jos_ there, and Ángel is ngel once the _ is trimmed. A roster may not show
    the accent. A letter of that kind is only taken for lost `beside` the rest
    of the name, because log_n.png is not Logan's.
    """
    word = unicodedata.normalize("NFC", word)
    known = sum(c.isascii() and c.isalpha() for c in word)
    out = []
    if in_a_file and word.lower() in _ENDINGS:          # chair.max is not Max's
        out.append(rf"(?!(?<=\.){word}(?: \(|$))")
    for i, c in enumerate(word):
        # In lower case, İ is an i with its dot after it.
        letter = re.escape(c.translate(_PLAIN)) + "\u0307?" * (c == "İ")
        if c.isascii():
            lost = beside and c.lower() in _ACCENTED and (known > 3 or i > 1) and _bare(word)
        else:                                       # not when that leaves too little to know it by
            lost = in_a_file and known > (1 if beside else 2)
        if not c.isalnum():
            out.append(r"[\W_]?" if in_a_file else r"(?:[^\w\s]|_)?")
        elif not lost:
            out.append(letter)
        elif i == 0:
            out.append(rf"(?:{letter}[\W_]{{0,2}})?")
        elif i < len(word) - 1:
            out.append(rf"(?:{letter}|[\W_])[\W_]{{0,2}}")
        else:
            out.append(f"(?:{letter})?")
    return "".join(out)


def _any(words: list[str], in_a_file: bool = False, beside: bool = False) -> str:
    """Any of these words, in either case, the longest it can be."""
    forms = [_spelled(w, in_a_file, beside) for w in sorted(words, key=len, reverse=True)]
    return f"(?i:{'|'.join(forms)})" if forms else "(?!)"


def _by_itself(word: str, in_a_file: bool = False) -> str:
    """One word with nothing of the name beside it. A.M. only with its dots:
    without them it would be in "I am"."""
    return _any([word], in_a_file) if _size(word) > 2 or len(word) < 3 else f"(?i:{re.escape(word)})"


def _several(words: list[str], between: str, in_a_file: bool = False) -> list[str]:
    """Two or more of these words, as patterns, with `between` between them.

    One of them has to be longer than two letters, or the "de la" in any title
    is Maria de la Cruz. A name with none that long is taken as the roster has
    it, An Do, and turned around only in capitals: Do_An is, and do_an is not.
    """
    long = [w for w in words if _size(w) > 2]
    if long:
        word, one = _any(words, in_a_file, in_a_file), _any(long, in_a_file, in_a_file)
        return [rf"{_START}(?:{word}{between}){{1,5}}{one}(?:{between}{word}){{0,5}}{_END}",
                rf"{_START}{one}(?:{between}{word}){{1,5}}{_END}"]
    return [form for a, b in combinations(words, 2)
            for form in (rf"{_START}{_any([a])}{between}{_any([b])}{_END}",
                         rf"{_START}{_spelled(b.title())}{between}{_spelled(a.title())}{_END}")]


# -- in a text
@lru_cache(maxsize=4096)
def _whole(name: str) -> re.Pattern:
    """Finds a name as the roster has it."""
    words = name.split()
    if len(words) == 1 and words[0].lower() in _WORDS_TOO:
        return _AsAName(words[0])
    said = r"\s+".join(map(_spelled, words))
    return re.compile(rf"(?<![^\W_])(?i:{said})(?![^\W_])" if len(words) > 1 else rf"\b(?i:{said})\b")


@lru_cache(maxsize=4096)
def _short(name: str) -> re.Pattern | None:
    """Finds a person's first and last name without the middle one, or turned
    around: Doe, Pat."""
    words = [w for w in name.split() if w.strip(",.").lower() not in _SUFFIXES]
    if len(words) < 2:
        return None
    first, last = _spelled(words[0]), _spelled(words[-1])
    # An Do, turned around, is in "what I can do, an example".
    turned = rf"|{last},\s*{first}" if max(len(words[0]), len(words[-1])) > 2 else ""
    return re.compile(rf"(?<![^\W_])(?i:{first}\s+{last}{turned})(?![^\W_])")


@lru_cache(maxsize=4096)
def _joined(name: str) -> re.Pattern | None:
    """Finds words of a name run together, as code does it: PatDoeDoor, or
    Pat_Doe_key. "patdoe" counts in a filename only: in a sentence, Ben Ding
    would be found in "bending"."""
    words = [*_words_of(name), *_halves_of(name)]
    return re.compile("|".join(_several(words, rf"(?:_+|{_CAPITAL})"))) if len(words) > 1 else None


class _AsAName:
    """Finds a name that is an ordinary word too, only where it is a name.

    Long, Will and Grace were taken out of "too long and it may crash", and the
    grade was for what was left. So it has to have its capital, somewhere a
    capital says something: not in a title, not in a date, and not at the start
    of a sentence if it often starts one (ALSO_WORDS). "Robin here" is a person.
    """

    _BEFORE = re.compile(r"([^\W_][\w'’]*)[,;:]?[ \t]+[\"'“(]?$")
    _AFTER = re.compile(r"(?:['’]s)?[\"'”),]?[ \t]+([^\W_]+)")
    _MONTHS = {"april", "may", "june", "august"}
    _DATED = set("in by until till since of this last next early late mid on from to and or "
                 "before after during".split())

    def __init__(self, word: str):
        self.starts = word.lower() in ALSO_WORDS
        self.month = word.lower() in self._MONTHS
        self.pattern = re.compile(rf"\b(?:{_spelled(word)}|{_spelled(word.upper())})\b")

    def finditer(self, text: str):
        for m in self.pattern.finditer(text):
            line = text.rfind("\n", 0, m.start()) + 1
            end = text.find("\n", m.end())
            left, right = text[line:m.start()], text[m.end():end if end >= 0 else len(text)]
            if not re.search(r"\w", left + right):
                if not self.month:
                    yield m                            # a line of its own: signed
                continue
            before, after = self._BEFORE.search(left), self._AFTER.match(right)
            if not before:
                if not self.starts and not m[0].isupper() and not (
                        after and after[1] != "I" and after[1][:1].isupper()):
                    yield m
                continue
            if m[0].isupper() and before[1].isupper() and before[1] != "I":
                continue
            if self.month and (before[1].lower() in self._DATED or before[1].isdigit()
                               or re.match(r",? ?\d", right)):
                continue
            title = before[1][:1].isupper() and before[1] != "I"
            if title and (not after or after[1][:1].isupper()):
                continue
            yield m


@lru_cache(maxsize=4096)
def _single(name: str) -> tuple:
    """(length, clue, pattern) for each word of a name, to find it by itself."""
    words = [w for w in [*_words_of(name), *filter(_stands_alone, _halves_of(name))]
             if len(w) > 2]
    return tuple((_size(w), _clue(w), _AsAName(w) if w.lower() in _WORDS_TOO
                  else re.compile(rf"\b{_by_itself(w)}\b")) for w in words)


# -- in a filename
@lru_cache(maxsize=4096)
def _together(name: str, nick: str = "") -> re.Pattern | None:
    """Finds two words of a name or more, apart or not: Pat_Doe, Doe-Pat2,
    essaypat_doe. An accent can be lost when they are apart. When they are not,
    all their letters have to be there: Leo Vell is not in "level"."""
    words = [*_words_of(name), *_halves_of(name), *([nick] if nick else [])]
    if len(words) < 2:
        return None
    forms = _several(words, rf"(?:[\W_]{{1,5}}|{_CAPITAL})", True)
    long = [w for w in words if _size(w) > 2]
    if long:
        word, one = _any(words, True), _any(long, True)
        forms += [rf"{one}(?:{_GAP}{word}){{1,5}}{_END}", rf"{_START}(?:{word}{_GAP}){{1,5}}{one}",
                  rf"{one}(?:{_GAP}{one}){{1,5}}"]
    return re.compile("|".join(forms))


@lru_cache(maxsize=1024)
def _in_own_files(name: str, nick: str = "") -> re.Pattern | None:
    """Finds a student in the name of a file they turned in, with an initial
    (pdoe, PatD) or another word run into it (PatLevel, doe2, alvarezlevel). In
    a classmate's files that would find people in ordinary words: C. Hair is in
    "chair". Some still get through: "patlevel" looks no different from
    "pattern"."""
    words = [*_words_of(name), *_halves_of(name)]
    alone = [w for w in words if len(w) > 2] or [a + b for a, b in permutations(words, 2)]
    alone += [nick] * _stands_alone(nick)
    if not alone:
        return None
    one = _any(alone, True)
    part = f"(?:{_any(words, True)}|{_initial(f'{name} {nick}')})"
    begins = [_START + _any([w], True) for w in alone if len(w) > 4 and _stands_alone(w)]
    return re.compile("|".join([
        rf"{_START}(?:{part}{_GAP}){{1,3}}{one}(?:{_GAP}{part}){{0,3}}{_END}",
        rf"{_START}{one}(?:{_GAP}{part}){{1,3}}{_END}", _START + one + _END, *begins]))


@lru_cache(maxsize=4096)
def _alone(name: str, nick: str = "") -> tuple:
    """(length, clue, pattern) for each word of a name, to find it in anybody's
    file: with digits up against it (Doe2) and, unless it is an ordinary word
    too, with a capital to mark it off (JordanLevel) or an initial on it
    (jalvarez)."""
    words = _words_of(name)
    words = [w for w in words if len(w) > 2 or len(words) == 1]
    words += [half for half in _halves_of(name) if _stands_alone(half, 3)]
    words += [nick] * _stands_alone(nick)
    out = []
    for word in words:
        found = _by_itself(word, True)
        forms = [rf"(?<!{_LETTER}){found}(?!{_LETTER})"]
        if _stands_alone(word, 3):
            forms.append(_START + (_initial(name) + "?" if len(word) > 4 else "") + found + _END)
        out.append((_size(word), _clue(word), re.compile("|".join(forms))))
    return tuple(out)


def _swap(text: str, found: re.Pattern | _AsAName | None, tag: str, code: bool = False,
          seen: str | None = None) -> str:
    """The text with the tag wherever a name is found.

    Underscores beside it go, and a space is left where it was up against a
    letter or digit. A tag is turned back into a name by whole word, and in
    "S-001_essay" it would not be seen. In `code` it has to stay part of a name
    code can use, S001_Door, because a script and its class are called the same.
    """
    gap = " "
    if code:
        tag, gap = tag.replace("-", ""), "_"
    out, end = [], 0
    for m in found.finditer(text.translate(_PLAIN) if seen is None else seen) if found else ():
        before, end = text[end:m.start()], m.end()
        if not code:
            before = before.rstrip("_")
            while text[end:end + 1] == "_":
                end += 1
        out += [before, gap * before[-1:].isalnum(), tag, gap * text[end:end + 1].isalnum()]
    return "".join([*out, text[end:]])
