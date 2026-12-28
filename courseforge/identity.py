"""Type a student's name; Anthropic sees a tag.

The grader already pseudonymises the work it sends for marking. The Assistant
did not, because the Assistant is free text: you type "why is Jordan Alvarez
failing" and every word of that goes to a model running on somebody else's
computer. Which meant the honest answer to "can I ask it about a student?" was
no.

This is the bridge. A course gets one stable map -- `Student-1`, `Student-2`,
in Canvas user-id order -- kept in `data/<course>/names.json` and never
uploaded anywhere. Outbound, every way of writing a student's name is swapped
for their tag. Inbound, the tags in Claude's reply are turned back into names
before the page draws them, so the conversation reads normally at both ends
and the roster stays on this machine.

What it does not do, said plainly because the UI says it too:

  * It only knows this course's roster. A name that is not on it is not a name
    as far as this module is concerned, and goes out as typed.
  * It covers what you type and what comes back. It cannot cover a file the
    model reads: if you let the Assistant open the gradebook, real names go
    with it. That is what the Allow card is for.
  * A surname two students share is refused rather than guessed. Guessing
    would either send a real name or attribute the question to the wrong
    person, and both are worse than a question.
"""
from __future__ import annotations

import json
import re
import threading
import time
import unicodedata
from datetime import datetime, timezone
from pathlib import Path

FILE = "names.json"
PREFIX = "Student"
TAG = re.compile(r"\b" + PREFIX + r"-(\d{1,4})\b")

# Family and given names that are also ordinary words. For these the full name
# has to be written out: swapping a bare one would rewrite "how long is the
# essay" into "how Student-4 is the essay", which is worse than not swapping.
ALSO_WORDS = {
    "april", "art", "august", "bill", "chance", "chase", "cliff", "dean",
    "drew", "earl", "faith", "forest", "frank", "grace", "grant", "green",
    "hope", "house", "hunter", "joy", "june", "king", "lane", "long", "love",
    "mark", "may", "miles", "moore", "noble", "page", "parker", "price",
    "rich", "rose", "royal", "rusty", "sky", "small", "stone", "summer",
    "will", "wood", "young",
}
# Names that are ordinary words when nobody capitalises them: a class with a
# Brown in it still writes "a brown background". Capitalised they are swapped.
# In lower case the message stops and asks, since either could be meant.
MAYBE_WORDS = {
    "ash", "bacon", "baker", "ball", "banks", "barber", "bass", "battle", "beach", "bell",
    "berry", "bird", "bishop", "black", "bond", "booker", "bowling", "brooks", "brown",
    "bush", "butler", "camp", "carpenter", "carter", "case", "cash", "chandler", "chef",
    "church", "clay", "cole", "cook", "cooper", "couch", "crane", "cross", "dawn", "day",
    "daisy", "dale", "destiny", "diamond", "duke", "early", "eden", "ever", "farmer",
    "fields", "fisher", "fleming", "flowers", "ford", "forge", "foster", "fox", "freeman",
    "gates", "gay", "gene", "ginger", "glass", "gold", "golden", "good", "gray", "guy",
    "hale", "hall", "harmony", "hardy", "hart", "haven", "hazel", "heath", "heather",
    "heaven", "hill", "holly", "holt", "honor", "hood", "iris", "ivy", "jack", "jade",
    "jasmine", "jewel", "joker", "journey", "justice", "key", "knight", "lake", "lamb",
    "land", "law", "liberty", "light", "lily", "little", "major", "marsh", "marshal",
    "mason", "max", "melody", "mercy", "merry", "miller", "mills", "moon", "morning",
    "moss", "nail", "north", "oliver", "olive", "park", "parks", "patience", "pearl",
    "penny", "pepper", "phoenix", "piper", "pool", "poole", "poor", "pope", "porter",
    "power", "powers", "prince", "queen", "raven", "ray", "reader", "reed", "reef",
    "river", "rivers", "robin", "rock", "root", "ruby", "sage", "savage", "sharp",
    "shell", "shepherd", "short", "silver", "smart", "sparks", "spring", "star", "steel",
    "storm", "strong", "swan", "swift", "sun", "sunny", "teal", "temple", "tiger",
    "trinity", "true", "tucker", "turner", "unique", "van", "von", "wade", "walker", "wall", "waters",
    "weaver", "webb", "web", "weeks", "west", "white", "wise", "wolf", "woods", "worth",
}
# Two letters are a name only with a capital, and not when they are one of these.
_TWO_LETTERS = set("an am as at be by do go he hi if in is it me my no of oh ok on or pa "
                   "so to tv uh um up us we ai pc id ip os ui ux it vr ar gb mb kb".split())
# Too short to be safely matched on their own.
MIN_TOKEN = 3

# A misspelt name is not the student's name, so it is not a roster leak in the
# strict sense. It is still close enough to identify somebody, and worse, the
# person typing it believes it was swapped. So a near miss stops the message
# and asks, exactly as an ambiguous surname does.
#
# The threshold is edit distance rather than a similarity ratio because the
# question being asked is "is this the same name typed badly", and a typo is
# one or two keystrokes. Short words are excluded outright: at four letters a
# single edit reaches too many ordinary words, and "Chem" would start asking
# about a student called Chen.
NEAR_MIN = 5


def _near_budget(n: int) -> int:
    return 1 if n < 8 else 2


# Capitalised words that turn up in course prose and are nobody's name. Without
# these the check spends its time asking whether "Monday" was meant to be a
# student. Roster names are matched before this list is consulted, so a student
# really called May is still swapped by the exact match.
NOT_NAMES = {
    "monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday",
    "january", "february", "march", "april", "may", "june", "july", "august",
    "september", "october", "november", "december",
    "canvas", "studio", "claude", "ally", "word", "excel", "powerpoint",
    "outlook", "teams", "zoom", "blender", "unity", "maya", "photoshop",
    "google", "microsoft", "adobe", "youtube", "python", "windows",
    "unit", "module", "week", "quiz", "exam", "test", "midterm", "final",
    "assignment", "syllabus", "discussion", "page", "course", "section",
    "rubric", "chapter", "lesson", "lecture", "project", "essay", "paper",
    "spring", "summer", "fall", "autumn", "winter", "term", "semester",
    # The tag prefix itself, so "Student" out of a swapped tag is never
    # offered back as somebody's misspelt name.
    "student", "students",
}


class Swap:
    """One substitution that happened, for the "3 names swapped" chip."""

    def __init__(self, wrote: str, tag: str, name: str):
        self.wrote, self.tag, self.name = wrote, tag, name

    def view(self) -> dict:
        return {"wrote": self.wrote, "tag": self.tag, "name": self.name}


class Masked:
    def __init__(self, text: str, swaps: list[Swap], ambiguous: list[dict],
                 near: list[dict] | None = None):
        self.text = text
        self.swaps = swaps
        self.ambiguous = ambiguous
        self.near = near or []

    @property
    def clean(self) -> bool:
        return not self.ambiguous and not self.near

    def sentence(self) -> str:
        """What stopped it, and what to do about it."""
        if self.ambiguous:
            parts = []
            for row in self.ambiguous:
                who = " and ".join(row["candidates"])
                parts.append(f'"{row["wrote"]}" is {who}')
            return ("Two students match what you wrote, so nothing was sent: "
                    + "; ".join(parts) + ". Write the full name and send it again.")
        if self.near:
            parts = [f'"{r["wrote"]}" looks like {r["suggestion"]}' for r in self.near]
            return ("Nothing was sent: " + "; ".join(parts)
                    + ". A name spelled even slightly wrong is not swapped, so it "
                      "would have gone out as you typed it.")
        return ""

    def view(self) -> dict:
        return {"swapped": [s.view() for s in self.swaps],
                "ambiguous": self.ambiguous, "near": self.near}


class NameMap:
    """One course's roster, its tags, and the substitutions both ways."""

    def __init__(self, course_id, students: list[dict] | None = None,
                 path: Path | None = None, enabled: bool = True):
        self.course_id = str(course_id)
        self.path = Path(path) if path else None
        self.enabled = bool(enabled)
        self.by_tag: dict[str, dict] = {}
        self.by_user: dict[str, str] = {}
        # Set when Canvas could not be asked who is in the class, so an empty
        # map is not taken for a class with nobody in it.
        self.unread = False
        self.unread_at = 0.0
        self._needles: list[tuple[re.Pattern, str]] = []
        self._doubtful: list[tuple[str, tuple]] = []
        self._shared: dict[str, tuple] = {}     # folded token -> (spelling, tags)
        self._spellings: list[tuple[str, str]] = []
        if students is not None:
            self.absorb(students)

    # -------------------------------------------------------------- the map
    def absorb(self, students: list[dict]) -> bool:
        """Add anyone not already tagged. Existing tags never move: a tag that
        changed meaning between two sessions would make the saved conversation
        say something that is not true. Returns whether anything was added."""
        known = {row.get("user_id") for row in self.by_tag.values()
                 if row.get("name")}
        highest = max((int(t.split("-")[1]) for t in self.by_tag), default=0)
        added = False
        for user in sorted(students or [], key=lambda u: _num(u.get("id"))):
            uid = str(user.get("id") or "").strip()
            if not uid or uid in known:
                continue
            tag = self.by_user.get(uid, "")      # numbered by `tag_or_new`, no name yet
            if not tag:
                highest += 1
                tag = f"{PREFIX}-{highest}"
            self.by_tag[tag] = {
                "user_id": uid,
                "name": (user.get("name") or "").strip(),
                "sortable_name": (user.get("sortable_name") or "").strip(),
                "short_name": (user.get("short_name") or "").strip(),
                "login_id": (user.get("login_id") or "").strip(),
                "sis_user_id": str(user.get("sis_user_id") or "").strip(),
                "email": (user.get("email") or "").strip(),
            }
            known.add(uid)
            added = True
        self.by_user = {row["user_id"]: tag for tag, row in self.by_tag.items()}
        self._build()
        return added

    def adopt(self, tag: str, row: dict) -> bool:
        """Take a tag a student already has somewhere else on this machine.

        Used where a thread has no course of its own: the person keeps the
        number they wear in the Assistant rather than being renumbered from one.
        """
        tag, uid = str(tag), str((row or {}).get("user_id") or "")
        if not tag or not uid or tag in self.by_tag or uid in self.by_user:
            return False
        self.by_tag[tag] = dict(row)
        self.by_user[uid] = tag
        self._build()
        return True

    def adopt_all(self, known: list[tuple[str, dict]]) -> None:
        """Take in people tagged in several courses at once.

        Every course numbers from Student-1, so most tags of a second course
        are already taken here. `adopt` turned those people away, and their
        names then went out as written. They get the next free number instead.
        """
        highest = max((int(t.split("-")[1]) for t in self.by_tag), default=0)
        late = []
        for tag, row in known:
            uid = str((row or {}).get("user_id") or (row or {}).get("id") or "")
            if not uid or uid in self.by_user:
                continue
            row = {**row, "user_id": uid}
            if tag and TAG.fullmatch(str(tag)) and tag not in self.by_tag:
                self.by_tag[str(tag)] = row
                self.by_user[uid] = str(tag)
                highest = max(highest, int(str(tag).split("-")[1]))
            else:
                late.append((uid, row))
        for uid, row in late:
            if uid in self.by_user:
                continue
            highest += 1
            self.by_tag[f"{PREFIX}-{highest}"] = row
            self.by_user[uid] = f"{PREFIX}-{highest}"
        self._build()

    def tag_or_new(self, user_id) -> str:
        """This person's tag here, given one now if they have none. For a chat
        from another computer about somebody not on this one's list."""
        uid = str(user_id or "").strip()
        if uid and uid not in self.by_user:
            highest = max((int(t.split("-")[1]) for t in self.by_tag), default=0)
            self.by_tag[f"{PREFIX}-{highest + 1}"] = {"user_id": uid, "name": ""}
            self.by_user[uid] = f"{PREFIX}-{highest + 1}"
        return self.by_user.get(uid, "")

    def tag_for(self, user_id) -> str:
        return self.by_user.get(str(user_id), "")

    def name_for(self, tag: str, legal_only: bool = False) -> str:
        """The spelling the instructor's screen uses. Tags stay in the file."""
        row = self.by_tag.get(tag) or {}
        legal = (row.get("name") or "").strip()
        if not legal or legal_only:
            return legal
        try:
            from . import nicknames
            return nicknames.shown(legal, row.get("user_id"))
        except Exception:  # noqa: BLE001
            return legal

    def __len__(self) -> int:
        return len(self.by_tag)

    # ------------------------------------------------------------- matching
    def _build(self) -> None:
        """Every spelling of every student, longest first.

        Longest first matters: "Jordan Alvarez" has to be taken before
        "Jordan", or the surname is left behind in the text.
        """
        whole: list[tuple[str, str]] = []      # (needle, tag)
        single: dict[str, tuple[str, set]] = {}     # folded token -> (spelling, tags)

        def token(word: str, tag: str) -> None:
            single.setdefault(_fold(word).lower(), (word, set()))[1].add(tag)

        def spelling(value: str, tag: str) -> None:
            # One word on its own is a token whatever field it came from: a
            # nickname or a display name can be shared, or be an ordinary word.
            if len(value.split()) > 1:
                whole.append((value, tag))
            else:
                for word in _tokens(value):
                    token(word, tag)

        try:
            from . import nicknames
        except Exception:  # noqa: BLE001
            nicknames = None
        for tag, row in self.by_tag.items():
            # sortable_name ("Alvarez, Jordan") is a needle in its own right and
            # not only as the flipped form, or the two halves match separately
            # and the message goes out reading "Student-1, Student-1".
            for field in ("name", "sortable_name", "short_name"):
                spelling((row.get(field) or "").strip(), tag)
            for field in ("login_id", "sis_user_id", "email"):
                value = (row.get(field) or "").strip()
                if len(value) >= MIN_TOKEN and value.lower() not in ALSO_WORDS:
                    whole.append((value, tag))
                # An id is often typed without its letter or its prefix.
                digits = max(re.findall(r"\d+", value) or [""], key=len) if field != "email" else ""
                if len(digits) >= 7 and digits != value:
                    whole.append((digits, tag))
            flipped = _flip(row.get("sortable_name", ""))
            if flipped:
                whole.append((flipped, tag))
            for word in _tokens(row.get("name", "")) | _tokens(flipped):
                token(word, tag)
            nick = ""
            if nicknames is not None:
                nick = nicknames.lookup(row.get("user_id") or "")
            if nick:
                # The quoted form is one needle, so John "Jack" Doe does not
                # leave the nickname sitting in the text after the legal name
                # is taken.
                shown = nicknames.format_name(row.get("name") or "", nick)
                if shown and shown.lower() != (row.get("name") or "").strip().lower():
                    whole.append((shown, tag))
                spelling(nick.strip(), tag)

        # A bare name that is also an ordinary word is left alone.
        single = {key: (word, tags) for key, (word, tags) in single.items()
                  if key not in ALSO_WORDS}
        needles: list[tuple[re.Pattern, str]] = []
        seen: set[str] = set()
        for value, tag in sorted(whole, key=lambda p: -len(p[0])):
            key = _fold(value).lower()
            if key in seen:
                continue
            seen.add(key)
            needles.append((re.compile(_bound(value), re.IGNORECASE), tag))
        self._shared, self._doubtful = {}, []
        for key, (word, tags) in sorted(single.items(), key=lambda p: -len(p[0])):
            if key in seen:
                continue
            if key in MAYBE_WORDS or len(key) < MIN_TOKEN:
                pattern = re.compile(_bound(word))          # as the roster has it
                if key in MAYBE_WORDS:
                    self._doubtful.append((key, tuple(sorted(tags))))
            else:
                pattern = re.compile(_bound(word), re.IGNORECASE)
            if len(tags) > 1:
                self._shared[key] = (pattern, sorted(tags))
            else:
                needles.append((pattern, next(iter(tags))))
        self._needles = needles
        self._single = single
        # Everything a near miss is measured against, longest first so a full
        # name wins over one of its halves.
        self._spellings = sorted(
            {_fold(v).lower(): (_fold(v), t) for v, t in whole}.values(),
            key=lambda p: -len(p[0]))
        self._spellings += [(_fold(word), next(iter(tags)))
                            for word, tags in single.values() if len(tags) == 1]

    def _addresses(self, text: str, swaps: list, ambiguous: list) -> str:
        """An address with a student's name in it, on any mail host."""
        def swap(m):
            whole = m.group(0).lower()
            tags = {tag for tag, row in self.by_tag.items()
                    if (row.get("email") or "").strip().lower() == whole}
            parts = re.split(r"[^a-z]+", _fold(whole.split("@")[0]))
            found = [] if tags else [
                (len(key), who) for key, (_word, who) in self._single.items()
                if key in parts or (len(key) > 3 and key not in MAYBE_WORDS
                                    and key in "".join(parts))]
            if found:
                tags = (set.intersection(*(who for _n, who in found))
                        or max(found, key=lambda f: f[0])[1])
            if len(tags) == 1:
                tag = next(iter(tags))
                swaps.append(Swap(m.group(0), tag, self.name_for(tag)))
                return tag
            if tags:
                ambiguous.append({"wrote": m.group(0),
                                  "candidates": [self.name_for(t) for t in sorted(tags)]})
            return m.group(0)
        return _ADDRESS.sub(swap, text)

    def mask(self, text: str, allow_near: bool = False) -> Masked:
        """Real names out, tags in. Nothing is guessed."""
        if not text or not self.enabled or not self.by_tag:
            return Masked(text or "", [], [])
        # Names are looked for in a copy with the accents off and the quotes
        # straight, which has the same length, so a place in one is the same
        # place in the other.
        out = unicodedata.normalize("NFC", text)
        swaps: list[Swap] = []
        ambiguous: list[dict] = []
        if "@" in out:
            out = self._addresses(out, swaps, ambiguous)
        for pattern, tag in self._needles:
            parts, end = [], 0
            for m in pattern.finditer(_fold(out)):
                swaps.append(Swap(out[m.start():m.end()], tag, self.name_for(tag)))
                parts += [out[end:m.start()], tag]
                end = m.end()
            if parts:
                out = "".join([*parts, out[end:]])

        # Anything left that two students could answer to. Checked against the
        # masked text, so a full name already swapped does not raise it.
        plain = _fold(out)
        for pattern, tags in self._shared.values():
            for wrote in {out[m.start():m.end()] for m in pattern.finditer(plain)}:
                ambiguous.append({"wrote": wrote,
                                  "candidates": [self.name_for(t) for t in tags]})
        near = [] if (ambiguous or allow_near) else self.near_misses(out)
        return Masked(out, swaps, ambiguous, near)

    def shared_tags(self, token: str) -> list[str]:
        """Everyone a shared first or last name could mean."""
        return list((self._shared.get(_fold(token).lower()) or ("", []))[1])

    def near_misses(self, text: str) -> list[dict]:
        """Capitalised words left in the text that look like a name typed badly.

        Run on the masked text, so anything that matched exactly is already
        gone and cannot be reported against itself. Tags are blanked first, or
        the word "Student" out of `Student-1` becomes a candidate.

        Both a pair of words and each word alone are tried, longest first. A
        sentence beginning "Is Jordam caught up" offers "Is Jordam" before
        "Jordam", and taking only the greedy match meant the typo went
        unnoticed.
        """
        if not self.by_tag:
            return []
        text = unicodedata.normalize("NFC", text)
        scan = TAG.sub(lambda m: " " * len(m.group(0)), _fold(text))
        words = [(m.group(0), m.start(), m.end())
                 for m in re.finditer(r"\b[A-Z][a-z]+\b", scan)]
        cands: list[tuple[str, int, int]] = []
        for i, (word, start, end) in enumerate(words):
            if i + 1 < len(words) and 0 < words[i + 1][1] - end <= 2:
                cands.append((word + " " + words[i + 1][0], start, words[i + 1][2]))
        cands += words
        cands.sort(key=lambda c: (-len(c[0]), c[1]))

        found: dict[str, dict] = {}
        answered: list[tuple[int, int]] = []
        for word, start, end in cands:
            if any(start < b and end > a for a, b in answered):
                continue                      # already covered by a longer hit
            if len(word) < NEAR_MIN:
                continue
            if all(part.lower() in NOT_NAMES for part in word.split()):
                continue
            hit = self._closest(word)
            if hit:
                answered.append((start, end))
                found.setdefault(word.lower(), {"wrote": word,
                                                "suggestion": hit[0], "tag": hit[1]})
        # Without a capital there is less to say it is a name, so only a word
        # that starts the same and is one keystroke off counts. Right beside a
        # name that was swapped, it is more likely the other half of it.
        for m in re.finditer(r"(?<![\w@.-])[A-Za-z]{%d,}(?![\w@])" % NEAR_MIN, scan):
            word = m.group(0)
            if re.fullmatch(r"[A-Z][a-z]+", word) or word.lower() in NOT_NAMES:
                continue
            beside = bool(re.search(TAG.pattern + r",? $", text[:m.start()])
                          or re.match(r",? " + TAG.pattern, text[m.end():]))
            hit = self._closest_plain(word.lower(), beside)
            if hit:
                found.setdefault(word.lower(), {"wrote": word,
                                                "suggestion": hit[0], "tag": hit[1]})
        # A name that is a word too, in lower case: "a brown background".
        for key, tags in self._doubtful:
            for m in re.finditer(_bound(key), scan):
                who = " or ".join(self.name_for(t) or t for t in tags)
                found.setdefault(key, {"wrote": text[m.start():m.end()],
                                       "suggestion": who, "tag": tags[0], "word": True})
        return list(found.values())

    def closest(self, written: str, limit: int = 3) -> list[dict]:
        """Roster names nearest to something typed, best first. For the UI."""
        written = (written or "").strip().lower()
        if not written:
            return []
        scored = []
        for tag, row in self.by_tag.items():
            name = row.get("name") or ""
            if not name:
                continue
            best = min((_distance(written, s.lower(), 6)
                        for s, t in self._spellings if t == tag), default=99)
            scored.append((best, name, tag))
        scored.sort()
        return [{"name": n, "tag": t} for d, n, t in scored[:limit] if d <= 6]

    def _closest(self, cand: str) -> tuple[str, str] | None:
        low = cand.lower()
        for spelling, tag in self._spellings:
            n = max(len(low), len(spelling))
            if n < NEAR_MIN:
                continue
            budget = _near_budget(n)
            d = _distance(low, spelling.lower(), budget + 1)
            if 0 < d <= budget:
                return self.name_for(tag) or spelling, tag
        return None

    def _closest_plain(self, word: str, beside: bool) -> tuple[str, str] | None:
        for spelling, tag in self._spellings:
            low = spelling.lower()
            if (" " in low or low in MAYBE_WORDS or low[:1] != word[:1]
                    or len(low) < (NEAR_MIN if beside else NEAR_MIN + 1)
                    or low + "s" == word or word + "s" == low):
                continue
            if _distance(word, low, 2) == 1:
                return self.name_for(tag) or spelling, tag
        return None

    def roster(self) -> list[dict]:
        """Tag, name and the parts worth matching on, for the @ picker."""
        return [{"tag": tag,
                 "user_id": row.get("user_id") or "",
                 "name": row.get("name") or tag,
                 "sortable": row.get("sortable_name") or ""}
                for tag, row in sorted(self.by_tag.items(),
                                       key=lambda kv: (kv[1].get("sortable_name")
                                                       or kv[1].get("name") or "").lower())]

    def unmask(self, text: str, legal: bool = False) -> str:
        """Tags back into names, for the page only. Never for anything stored,
        and never for anything on its way out. `legal` is for words a student
        will read: a nickname is on the instructor's screen and nowhere else."""
        if not text or not self.by_tag:
            return text or ""
        return TAG.sub(lambda m: self.name_for(m.group(0), legal) or m.group(0), str(text))

    def hold_len(self, text: str) -> int:
        """How much of the end of a streamed chunk might still become a tag.

        Claude's prose arrives a few characters at a time, and a tag lands
        split across events: "Stud", "ent-1 is behind". Turned back one event
        at a time, neither half matches and the page shows the tag instead of
        the name. So a chunk is cut short of anything that could still be the
        beginning of one, and the rest waits for the next chunk.
        """
        if not text or not self.by_tag:
            return 0
        stem = PREFIX + "-"
        for n in range(min(len(text), len(stem) + 4), 0, -1):
            tail = text[-n:]
            if stem.startswith(tail):
                return n
            if tail.startswith(stem) and tail[len(stem):].isdigit():
                return n
        return 0

    def unmask_event(self, ev: dict) -> dict:
        """A transcript event with every human-readable field turned back."""
        if not self.by_tag or not isinstance(ev, dict):
            return ev
        fields = [k for k in ("text", "summary", "what", "detail", "description",
                              "reason", "command") if isinstance(ev.get(k), str)]
        if not fields:
            return ev
        return dict(ev, **{k: self.unmask(ev[k]) for k in fields})

    def roster_note(self) -> str:
        """The one line the Assistant's rail shows about all this."""
        if not self.enabled:
            return ("Names are sent as you type them: pseudonymize is off in "
                    "config.json.")
        if self.unread and not self.by_tag:
            return ("Canvas did not say who is in this course, so no name can be "
                    "swapped yet. The next message tries again first.")
        if not self.by_tag:
            return ("No roster for this course: Canvas lists no students in it. "
                    "Anything you type goes out as it is.")
        return (f"{len(self.by_tag)} students are swapped for {PREFIX}-1, "
                f"{PREFIX}-2 ... before anything is sent, and turned back for you "
                "here. Ask about a student by name and the Assistant answers from "
                "what the Studio has graded on this PC; it cannot read Canvas's "
                "roster, submissions or gradebook, and the list of who is who "
                "never leaves this machine.")

    # ------------------------------------------------------------- on disk
    def to_json(self) -> dict:
        return {
            "note": "Tag -> student. Local only: this file is never uploaded, "
                    "not to Canvas and not to Anthropic.",
            "course_id": self.course_id,
            "updated": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "students": self.by_tag,
        }

    def save(self) -> None:
        if not self.path:
            return
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(self.to_json(), indent=2), encoding="utf-8")
            tmp.replace(self.path)
        except OSError:
            pass

    def load(self) -> bool:
        if not self.path or not self.path.is_file():
            return False
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return False
        students = raw.get("students")
        if not isinstance(students, dict):
            return False
        self.by_tag = {str(k): dict(v) for k, v in students.items()
                       if isinstance(v, dict) and v.get("user_id")}
        self.by_user = {row["user_id"]: tag for tag, row in self.by_tag.items()}
        self._build()
        return True


# --------------------------------------------------------------------- cache
_CACHE: dict[str, NameMap] = {}
_LOCK = threading.RLock()
RETRY_S = 30.0


def rebuild_all() -> None:
    """Nicknames changed. Rebuild matchers without rewriting names.json."""
    with _LOCK:
        for nm in _CACHE.values():
            nm._build()


def for_course(app, course_id, refresh: bool = False) -> NameMap:
    """The course's map: from memory, then disk, then Canvas.

    Canvas is only asked when there is nothing on disk or a refresh was asked
    for. A roster read is a read, so it never needs a confirmation -- but it is
    still a network call on the path of someone pressing Enter, and doing that
    every message would make the composer feel broken.
    """
    cid = str(course_id)
    with _LOCK:
        nm = _CACHE.get(cid)
        enabled = bool(getattr(app.cfg, "pseudonymize", True))
        # An empty map left by a failed read is not an answer. Ask again, but
        # not on every event the page polls for.
        stale = (nm is not None and nm.unread and not nm.by_tag
                 and time.monotonic() - nm.unread_at > RETRY_S)
        if nm is not None and not refresh and not stale:
            nm.enabled = enabled
            return nm
        path = Path(app.course_dir(cid)) / FILE
        nm = nm or NameMap(cid, path=path, enabled=enabled)
        nm.enabled = enabled
        if not nm.by_tag:
            nm.load()
        if refresh or not nm.by_tag:
            try:
                added = nm.absorb(app.client.students(cid))
                nm.unread = False
                if added:
                    nm.save()
            except Exception:  # noqa: BLE001
                # Offline, or a token without roster rights. An empty map masks
                # nothing, so the Assistant will not send with it.
                nm.unread, nm.unread_at = True, time.monotonic()
        _CACHE[cid] = nm
        return nm


def forget(course_id=None) -> None:
    with _LOCK:
        if course_id is None:
            _CACHE.clear()
        else:
            _CACHE.pop(str(course_id), None)
        _KNOWN.clear()


# A student who is already tagged somewhere on this machine keeps that tag
# wherever they turn up next. Canvas Inbox threads are usually account-level
# rather than course-level -- students write to you, not to a course -- so
# without this the same person would be Student-2 in the Assistant and
# Student-1 in the inbox, and "Student-2 means the same person everywhere"
# would be a claim the tool did not honour.
_KNOWN: dict = {}


def known(app, user_id) -> tuple[str, dict] | None:
    """(tag, row) for a student already tagged in any course on this machine."""
    uid = str(user_id or "").strip()
    if not uid:
        return None
    hit = known_all(app).get(uid)
    return (hit["tag"], hit["row"]) if hit else None


def known_all(app) -> dict:
    """Every student already tagged on this machine, keyed by Canvas user id.

    Account-level Inbox threads have no course, so a classmate named in the
    body is not a participant and would otherwise go out as written.
    """
    if not _KNOWN:
        _build_known(app)
    return dict(_KNOWN)


def _build_known(app) -> None:
    """One pass over the maps already on disk. Rebuilt when a map changes."""
    try:
        root = Path(app.cfg.data)
        for path in sorted(root.glob("*/" + FILE)):
            try:
                raw = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            for tag, row in (raw.get("students") or {}).items():
                uid = str((row or {}).get("user_id") or "")
                if uid and uid not in _KNOWN:
                    _KNOWN[uid] = {"tag": str(tag), "row": dict(row)}
    except Exception:  # noqa: BLE001
        pass


# -------------------------------------------------------------------- bits
def _num(value) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def _bound(value: str) -> str:
    """A whole-word match for something that may contain spaces or dots.

    The edges stop at word characters and at `@`, and deliberately not at a
    full stop: a name at the end of a sentence is the ordinary case, and
    refusing to match "ask Jordan Alvarez." would have left the commonest way
    of writing a name untouched.

    Matched against `_fold`ed text. A hyphen may be typed as a space, and an
    apostrophe left out.
    """
    said = re.sub(r"(?:\\[ -])+", lambda _m: r"[\s-]+", re.escape(_fold(value)))
    return r"(?<![\w@])" + said.replace("'", "'?") + r"(?![\w@])"


def replace(text: str, wrote: str, tag: str) -> str:
    """`wrote`, as `mask` reported it, out of a text it left it in."""
    text = unicodedata.normalize("NFC", text or "")
    parts, end = [], 0
    for m in re.finditer(_bound(wrote), _fold(text), re.IGNORECASE):
        parts += [text[end:m.start()], tag]
        end = m.end()
    return "".join([*parts, text[end:]])


# Accents off, and the marks Word and phones put in for ' and - made plain. One
# character for one, always, so places in the text do not move.
_FOLD = {n: unicodedata.normalize("NFD", chr(n))[0]
         for n in [*range(0xC0, 0x250), *range(0x1E00, 0x1F00)]}
_FOLD.update(str.maketrans("ØøŁłĐđı\u2018\u2019\u02bc\u02bb`\u2010\u2011\u2012\u2013\u00a0",
                           "OoLlDdi" + "'" * 5 + "---- "))
_ADDRESS = re.compile(r"[\w.+%'-]+@[\w-]+(?:\.[\w-]+)+")


def _fold(text: str) -> str:
    return unicodedata.normalize("NFC", text or "").translate(_FOLD)


def _flip(sortable: str) -> str:
    """"Alvarez, Jordan" -> "Jordan Alvarez"."""
    if "," not in (sortable or ""):
        return ""
    family, _, given = sortable.partition(",")
    given, family = given.strip(), family.strip()
    return f"{given} {family}" if given and family else ""


def _distance(a: str, b: str, cap: int) -> int:
    """Edit distance counting a swap of two neighbours as one mistake.

    Plain Levenshtein calls "Alvarze" two edits away from "Alvarez", which
    puts the single commonest typo there is outside a one-edit budget. Counting
    the transposition once is the difference between catching that and not.

    Abandoned as soon as it passes `cap`: the only question being asked is "is
    this within a keystroke or two", and giving up early keeps a long message
    from walking the whole roster at full cost.
    """
    if abs(len(a) - len(b)) > cap:
        return cap + 1
    before = None                          # row i-2, for the transposition
    previous = list(range(len(b) + 1))     # row i-1
    for i, ca in enumerate(a, start=1):
        current = [i]
        for j, cb in enumerate(b, start=1):
            best = min(previous[j] + 1, current[j - 1] + 1,
                       previous[j - 1] + (ca != cb))
            if (i > 1 and j > 1 and ca == b[j - 2] and a[i - 2] == cb):
                best = min(best, before[j - 2] + 1)
            current.append(best)
        if min(current) > cap:
            return cap + 1
        before, previous = previous, current
    return previous[-1]


def _tokens(name: str) -> set[str]:
    """The parts of a name worth matching on their own: no initials, no
    particles, nothing with a dot in it. Smith-Jones is Smith and Jones too."""
    out = set()
    for part in re.split(r"[\s,]+", name or ""):
        part = part.strip(".,'\"()")
        for word in [part, *(part.split("-") if "-" in part else [])]:
            if (len(word) >= MIN_TOKEN or (len(word) == 2 and word[:1].isupper()
                                           and word.lower() not in _TWO_LETTERS
                                           and word.lower() not in _PARTICLES)) \
                    and word[:1].isalpha() and "." not in word \
                    and word.lower() not in _PARTICLES:
                out.add(word)
    return out


_PARTICLES = set("de la le du da di del dos das der den al el st jr sr ii iii iv".split())
