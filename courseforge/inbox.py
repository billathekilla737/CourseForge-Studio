"""The Canvas Inbox: what students asked, what it means, and a drafted reply.

Three things happen here and they are worth keeping apart.

**Reading** is a Canvas call on the grading-scoped client, because
`/conversations` is student data and `canvas_policy` refuses it to everything
else. Opening one thread marks that thread read. The list itself does not.

**Thinking** happens with the names taken out. A student's message goes to
Claude as `Student-14 wrote`, and the body is scrubbed of names, emails, ids
and phone numbers first -- including the names of other students they mention,
which is the case a per-message swap would miss. Claude answers in tags. The
tags become names again on the way to the screen and on the way into the reply,
so what the student eventually reads says their name and what Anthropic saw
never did.

**Sending** is the instructor's, always. A draft sits in a box until somebody
presses Send on that specific reply, and that press goes through the same
confirm gate as every other Canvas write: refused once, shown as a sentence,
sent on the second pass. There is no rule engine and no unattended send. A
message to a student under somebody's own name is the least reversible thing
this tool can do, and the one place where "it seemed right at the time" is not
a defence anybody wants to make to a dean.
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import html
import json
import mimetypes
import re
import secrets
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urljoin

from . import audit, humanize, identity, llm, pseudonym

MAX_BODY = 4000          # of one message, before it is handed to a model
MAX_THREADS = 60


# HTML, and only HTML. A student's "#include <iostream>" and "a < b && c > d"
# have the same marks in them, and they are what the question is about.
_TAG = re.compile(
    r"<!--.*?-->|</?(?:a|abbr|b|blockquote|br|center|code|dd|div|dl|dt|em|font|h[1-6]|hr|i|"
    r"iframe|img|li|ol|p|pre|s|small|source|span|strike|strong|sub|sup|table|tbody|td|tfoot|"
    r"th|thead|tr|u|ul|video|audio)"
    r"(?:\s+[\w:-]+(?:\s*=\s*(?:\"[^\"]*\"|'[^']*'|[^\s\"'<>]+))?)*\s*/?>", re.I | re.S)


def _text(raw: str) -> str:
    """Canvas message bodies are plain text with the odd entity. Flatten.

    Tags come out, which is what used to drop every picture. Files are lifted
    off the message first (see message_assets) and shown beside this text.
    """
    out = html.unescape(_TAG.sub(" ", str(raw or "")))
    return re.sub(r"[ \t]+\n", "\n", re.sub(r"[ \t]{2,}", " ", out)).strip()


_IMG = re.compile(r"<img\b([^>]*)>", re.I)
_ANCHOR = re.compile(r"<a\b([^>]*)>(.*?)</a>", re.I | re.S)
_ATTR = re.compile(r"""\b(src|href|alt)\s*=\s*("|\')(.*?)\2""", re.I)
_FILE_ID = re.compile(r"/files/(\d+)")
_KEY = re.compile(r"^[a-z]-\d{1,20}$|^u-[0-9a-f]{16}$")


def _attr(tag: str, name: str) -> str:
    for found, _q, value in _ATTR.findall(tag or ""):
        if found.lower() == name:
            return html.unescape(value).strip()
    return ""


def _abs_url(base: str, src: str) -> str:
    src = html.unescape(str(src or "")).strip()
    if not src or src.lower().startswith(("javascript:", "data:", "blob:")):
        return ""
    if src.startswith("//"):
        src = "https:" + src
    if src.startswith("/") and base:
        return base.rstrip("/") + src
    if src.startswith(("http://", "https://")):
        return src
    if base:
        return urljoin(base.rstrip("/") + "/", src)
    return ""


def _file_id(url: str):
    match = _FILE_ID.search(url or "")
    return match.group(1) if match else ""


def _ext_of(name: str) -> str:
    base = (name or "").rsplit("/", 1)[-1].split("?", 1)[0]
    return base.rsplit(".", 1)[-1].lower() if "." in base else ""


def _kind(mime: str, name: str, url: str = "") -> str:
    mime = (mime or "").split(";")[0].strip().lower()
    ext = _ext_of(name) or _ext_of(url)
    if "svg" in mime or ext == "svg" or mime in ("text/html", "application/xhtml+xml"):
        return "file"
    if mime.startswith("image/") or ext in ("png", "jpg", "jpeg", "gif", "webp", "bmp"):
        return "image"
    if mime.startswith("video/") or ext in ("mp4", "webm", "mov", "m4v"):
        return "video"
    if mime.startswith("audio/") or ext in ("mp3", "m4a", "wav", "ogg"):
        return "audio"
    if mime == "application/pdf" or ext == "pdf":
        return "pdf"
    return "file"


def _safe_name(name: str, fallback: str) -> str:
    text = re.sub(r"[\r\n\t]+", " ", str(name or "")).strip()
    text = re.sub(r"\s+", " ", text)
    return (text or fallback)[:180]


def _asset(key: str, name: str, mime: str, url: str, size=None, hint: str = "") -> dict:
    name = _safe_name(name, "file")
    mime = (mime or "").split(";")[0].strip().lower()
    kind = _kind(mime, name, url)
    if (hint == "image" and kind == "file" and "svg" not in mime
            and "svg" not in (url or "").lower()):
        kind = "image"
    if kind == "file" and ("svg" in mime or mime in ("text/html", "application/xhtml+xml")):
        mime = "application/octet-stream"
    try:
        size = int(size) if size is not None else None
    except (TypeError, ValueError):
        size = None
    return {"key": key, "name": name, "mime": mime, "kind": kind, "size": size, "url": url}


def message_assets(msg: dict, base: str = "") -> list[dict]:
    """Files on one Canvas message: attachments, a media comment, inline images.

    The url stays here for the download. The screen gets public_asset, which
    leaves it out, and the browser loads the file through this app.
    """
    if not isinstance(msg, dict):
        return []
    out = []
    seen = set()

    def add(asset: dict) -> None:
        if not asset or not asset.get("url") or not asset.get("key"):
            return
        if asset["key"] in seen:
            return
        fid = _file_id(asset["url"])
        if fid and fid in seen:
            return
        seen.add(asset["key"])
        if fid:
            seen.add(fid)
        out.append(asset)

    def walk(one: dict) -> None:
        for att in one.get("attachments") or []:
            if not isinstance(att, dict):
                continue
            fid = str(att.get("id") or "").strip()
            url = _abs_url(base, att.get("url") or "")
            if not fid.isdigit() or not url:
                continue
            mime = att.get("content-type") or att.get("content_type") or ""
            add(_asset("a-" + fid,
                       att.get("display_name") or att.get("filename") or "file",
                       mime, url, att.get("size")))
        media = one.get("media_comment") or {}
        if isinstance(media, dict) and (media.get("url") or media.get("media_id")):
            url = _abs_url(base, media.get("url") or "")
            mid = re.sub(r"[^A-Za-z0-9_-]", "", str(media.get("media_id") or ""))[:40]
            fid = _file_id(url)
            key = ("a-" + fid) if fid else ("u-" + hashlib.sha256(url.encode("utf-8")).hexdigest()[:16])
            if mid and not fid:
                key = "u-" + hashlib.sha256(("media:" + mid).encode("utf-8")).hexdigest()[:16]
            mime = media.get("content-type") or media.get("content_type") or ""
            if not mime and media.get("media_type") == "video":
                mime = "video/mp4"
            elif not mime and media.get("media_type") == "audio":
                mime = "audio/mp4"
            add(_asset(key, media.get("display_name") or "recording", mime, url))
        body = str(one.get("body") or "")
        for tag in _IMG.findall(body):
            url = _abs_url(base, _attr(tag, "src"))
            if not url:
                continue
            fid = _file_id(url)
            key = ("a-" + fid) if fid else ("u-" + hashlib.sha256(url.encode("utf-8")).hexdigest()[:16])
            add(_asset(key, _attr(tag, "alt") or "image", "", url, hint="image"))
        for tag, inner in _ANCHOR.findall(body):
            url = _abs_url(base, _attr(tag, "href"))
            fid = _file_id(url)
            if not url or not fid:
                continue
            label = _text(inner) or "file"
            add(_asset("a-" + fid, label, "", url))
        for child in one.get("forwarded_messages") or []:
            if isinstance(child, dict):
                walk(child)

    walk(msg)
    return out


def public_asset(asset: dict) -> dict:
    """What the browser is allowed to see. The Canvas URL stays on the server."""
    return {key: asset.get(key) for key in ("key", "name", "mime", "kind", "size")}


def find_asset(messages, key: str, base: str = "") -> dict | None:
    if not _KEY.match(str(key or "")):
        return None
    for msg in messages or []:
        if not isinstance(msg, dict):
            continue
        for asset in message_assets(msg, base):
            if asset["key"] == key:
                return asset
    return None


def _echoed(reply: str, instruction: str) -> bool:
    """True when the draft is the direction pasted back, not a message."""
    def norm(text):
        return re.sub(r"\s+", " ", (text or "").strip()).casefold()

    got, told = norm(reply), norm(instruction)
    if not got or not told:
        return False
    if got == told:
        return True
    if told in got and len(got) - len(told) < 40:
        return True
    return False


def _when(iso: str | None) -> str:
    if not iso:
        return ""
    try:
        when = datetime.fromisoformat(str(iso).replace("Z", "+00:00"))
    except ValueError:
        return str(iso)
    hours = (datetime.now(timezone.utc) - when.astimezone(timezone.utc)).total_seconds() / 3600
    if hours < 1:
        return "just now"
    if hours < 36:
        return "%d hour%s ago" % (round(hours), "" if round(hours) == 1 else "s")
    return "%d days ago" % round(hours / 24)


def course_of(row: dict):
    """The course a thread belongs to, or None for account-level mail.

    A message started from the inbox often has no context_code. Canvas still
    names the course under audience_contexts.
    """
    code = str(row.get("context_code") or "")
    if code.startswith("course_"):
        return code.split("course_", 1)[1]
    contexts = row.get("audience_contexts") or {}
    courses = contexts.get("courses") if isinstance(contexts, dict) else None
    if isinstance(courses, dict) and courses:
        return str(next(iter(courses)))
    return None


def course_label(app, row: dict, course_id) -> str:
    """The short course name shown beside the sender. Never an id."""
    known = {}
    for c in (app.store.courses() or []):
        if isinstance(c, dict) and c.get("id") is not None:
            known[str(c.get("id"))] = c.get("title") or c.get("name") or ""
    ids = []
    if course_id:
        ids.append(str(course_id))
    contexts = row.get("audience_contexts") or {}
    courses = contexts.get("courses") if isinstance(contexts, dict) else None
    if isinstance(courses, dict):
        for cid in courses:
            if str(cid) not in ids:
                ids.append(str(cid))
    names = [known.get(cid) or "" for cid in ids]
    names = [n for n in names if n]
    if names:
        return ", ".join(names)
    return str(row.get("context_name") or "").strip()


# Stands in for a name that could be more than one person's.
CLASSMATE = "a classmate"


class Thread:
    """One conversation, and the tags for the people in it.

    Tags come from the course's own map where the thread has a course, so
    Student-14 means the same person here as in the Assistant. A thread with no
    course gets a map of its own, because a message still has to be readable
    without a name in it.
    """

    def __init__(self, app, row: dict, me_id=None):
        self.app = app
        self.row = row
        self.id = row.get("id")
        self.course_id = course_of(row)
        self.me_id = str(me_id or "")
        self.names = (identity.for_course(app, self.course_id)
                      if self.course_id else identity.NameMap("inbox", []))
        people = [p for p in (row.get("participants") or [])
                  if str(p.get("id")) != self.me_id]
        # Canvas Inbox threads are usually account-level rather than
        # course-level, so the first question is whether this person is already
        # tagged in some course on this machine. If they are, they keep that
        # number: Student-2 has to mean the same person here as in the
        # Assistant, or the tag is just a different name for them.
        for p in people:
            if self.names.tag_for(p.get("id")):
                continue
            hit = identity.known(app, p.get("id"))
            if hit:
                self.names.adopt(hit[0], hit[1])
        missing = [p for p in people if not self.names.tag_for(p.get("id"))]
        if missing:
            self.names.absorb(missing)
        self.people = people
        self._seeded = bool(self.course_id)

    def _seed(self) -> None:
        """Account-level mail has no course map. Take in every student this
        machine knows, so a classmate named in the body is swapped too, not
        only the people Canvas listed as participants. Done when something is
        about to be masked: the list of threads never needs it."""
        if self._seeded:
            return
        self._seeded = True
        known = [(hit["tag"], hit["row"]) for hit in identity.known_all(self.app).values()]
        # A course the Assistant was never opened on has a class list and no tags.
        store = self.app.store
        lists = getattr(store, "students", None)
        for course in (store.courses() or []) if lists else []:
            if isinstance(course, dict) and course.get("id") is not None:
                known += [("", s) for s in (lists(course["id"]) or []) if isinstance(s, dict)]
        self.names.adopt_all(known)

    def tag(self, user_id) -> str:
        return self.names.tag_for(user_id) or "Someone"

    def mask(self, text: str) -> str:
        """Names out of a message body, whoever they belong to.

        Every roster name, not only the sender's: a student writing "Jordan
        said the deadline moved" hands over somebody else's name, and a swap
        that only knew the sender would let it through.
        """
        self._seed()
        out = self._own_name(_text(text)[:MAX_BODY])
        masked = self.names.mask(out)
        out = masked.text
        # What the Assistant would stop and ask about. There is nobody to ask
        # here, so it comes out: a first name two students share, or a name
        # typed badly. The person in this thread is the likeliest meaning.
        mine = {self.names.tag_for(p.get("id")) for p in self.people} - {""}
        for hit in masked.ambiguous:
            tags = mine & set(self.names.shared_tags(hit["wrote"]))
            out = identity.replace(out, hit["wrote"],
                                   tags.pop() if len(tags) == 1 else CLASSMATE)
        near = masked.near or (self.names.near_misses(out) if masked.ambiguous else [])
        for hit in near:
            if hit.get("word"):         # "a brown background", and nobody to ask
                continue
            out = identity.replace(out, hit["wrote"],
                                   hit["tag"] if hit["tag"] in mine else CLASSMATE)
        return pseudonym.Pseudonymizer([], enabled=False).scrub(out)

    def _own_name(self, text: str) -> str:
        """The writer signing off or saying who they are. "Will" and "Bo" are
        left alone in a sentence, where they are more often words; at the end
        of a message or after "this is" they are the student's name."""
        for p in self.people:
            tag = self.names.tag_for(p.get("id"))
            words = [w for w in re.split(r"[\s,]+", str(p.get("name") or "")) if len(w) > 1]
            if not tag or not words:
                continue
            name = "(?:" + "|".join(re.escape(w) for w in words) + ")"
            full = name + r"(?:\s+" + name + ")*"
            text = re.sub(r"(?im)(^|[,\-–—~]|\b(?:this\s+is|name\s+is|name['’]s|i\s+am|i['’]m))"
                          r"([ \t]*)" + full + r"([ \t.!]*)$",
                          lambda m: f"{m.group(1)}{m.group(2)}{tag}{m.group(3)}", text)
            text = re.sub(r"(?i:\b(this\s+is|name\s+is|name['’]s|i\s+am|i['’]m))(\s+)"
                          + full + r"(?!\w)",
                          lambda m: f"{m.group(1)}{m.group(2)}{tag}", text)
        return text

    def unmask(self, text: str, legal: bool = False) -> str:
        return self.names.unmask(text or "", legal)

    def private_to(self, msg: dict) -> list[dict] | None:
        """The people a message was between, when that is not all of them.

        In a group thread Canvas lets a student answer only the instructor.
        """
        among = {str(u) for u in (msg.get("participating_user_ids") or [])}
        if not among:
            return None
        some = [p for p in self.people if str(p.get("id")) in among]
        return some if some and len(some) < len(self.people) else None

    def answer_to(self) -> list[dict] | None:
        """Who a reply goes to unless somebody says otherwise: the people on
        the newest message from a student. None means the whole thread."""
        for msg in self.row.get("messages") or []:          # newest first
            if str(msg.get("author_id") or "") not in ("", self.me_id):
                return self.private_to(msg)
        return None

    def view(self) -> dict:
        """The thread as the screen draws it: real names, this machine only."""
        last = self.row.get("last_message") or ""
        return {
            "id": self.id,
            "course_id": self.course_id,
            "course_name": course_label(self.app, self.row, self.course_id),
            "subject": self.row.get("subject") or "(no subject)",
            "unread": self.row.get("workflow_state") == "unread",
            "messages": self.row.get("message_count") or 1,
            "at": self.row.get("last_message_at"),
            "ago": _when(self.row.get("last_message_at")),
            "preview": _text(last)[:180],
            "with": [{"tag": self.tag(p.get("id")), "name": p.get("name") or "",
                      "user_id": str(p.get("id"))} for p in self.people],
        }

    def transcript(self, full: dict, mask: bool = True, base: str = "") -> list[dict]:
        """Every message in the thread, oldest first.

        `mask` is for the model, not for the screen. The instructor is reading
        their own inbox: if a student wrote their phone number, showing them
        "[PHONE]" is the tool withholding the very thing the student sent. So
        the screen gets the message as written, and only the copy that leaves
        the machine has anything taken out of it.

        Files are named on both copies. The Canvas address stays off both:
        the screen loads the bytes through this app, and the model only hears
        that a file was attached.
        """
        out = []
        for msg in reversed(full.get("messages") or []):
            author = str(msg.get("author_id") or "")
            body = msg.get("body") or ""
            files = []
            for asset in message_assets(msg, base):
                shown = public_asset(asset)
                if mask:
                    shown["name"] = self.mask(shown.get("name") or "")
                files.append(shown)
            private = self.private_to(msg)
            out.append({
                "private": [self.tag(p.get("id")) for p in private] if private else None,
                "id": msg.get("id"),
                "from": "you" if author == self.me_id else self.tag(author),
                "at": msg.get("created_at"),
                "body": self.mask(body) if mask else _text(body),
                "files": files,
            })
        return out


# ------------------------------------------------------------------ reading
def unread_count(app) -> dict:
    """What the header chip shows. One Canvas call, and it may fail quietly:
    a number in the corner is never worth a banner across the page."""
    try:
        rows = app.client.conversations(scope="unread", limit=MAX_THREADS)
        return {"unread": len(rows), "at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    except Exception as exc:  # noqa: BLE001
        return {"unread": None, "detail": "%s: %s" % (type(exc).__name__, exc)}


def listing(app, scope: str = "", course_id=None, limit: int = 40) -> dict:
    rows = app.client.conversations(scope=scope, course_id=course_id, limit=limit)
    me = app.me_id
    threads = [Thread(app, row, me).view() for row in rows]
    return {
        "scope": scope or "inbox",
        "course_id": str(course_id) if course_id else None,
        "threads": threads,
        "unread": sum(1 for t in threads if t["unread"]),
        "note": "Opening a thread marks it read. Nothing is sent until you "
                "press Send on a reply.",
    }


def canvas_base(app) -> str:
    cfg = getattr(app, "cfg", None)
    return str(getattr(cfg, "base_url", "") or "").rstrip("/")


def thread(app, conversation_id) -> dict:
    row = app.client.conversation(conversation_id, mark_read=True)
    t = Thread(app, row, app.me_id)
    out = t.view()
    out["transcript"] = t.transcript(row, mask=False, base=canvas_base(app))
    out["reply_to"] = out_people(t, t.answer_to())
    return out


# ----------------------------------------------------------------- thinking
SYSTEM = """You are helping a college instructor answer their Canvas Inbox.

Students reach you as tags: Student-14, Student-3. You never see a real name
and must never invent one; write the tag if you need to refer to someone.

Answer with JSON and nothing else:
{"asking": "...", "kind": "...", "urgency": "routine|soon|today",
 "needs_you": true|false, "why": "...", "reply": "..."}

- "asking" is one sentence: what this student actually wants.
- "kind" is a short label: deadline, grade question, rubric, technical, absence,
  accommodation, thanks, other.
- "needs_you" is true when answering needs a judgement only the instructor can
  make -- anything about a grade, an accommodation, a late penalty, a personal
  circumstance, or anything you would be guessing at.
- "reply" is a draft the instructor can send as written: their voice, two or
  three sentences, no greeting beyond the student's tag, no sign-off, no
  promises about grades or extensions, and no invented facts about the course.
  If you do not know something, say what you would need rather than filling it
  in. When needs_you is true, draft the part you can and leave the decision to
  them in plain words.

When the instructor has given a direction, that direction decides what the
reply should do. It is not the reply. Never copy the direction into "reply",
and do not answer with their note lightly reworded. Write the short message
the student will read, in the instructor's voice, that carries out the
direction. If they said there is no extension, the reply tells the student
that, in a sentence a student can understand. If the direction cannot be
squared with what the student asked, follow the direction and say what the
mismatch is in "why" rather than quietly splitting the difference. When a
direction is present and it already decides the question, "needs_you" is false."""


def read_thread(app, conversation_id, model: str | None = None,
                instructions: str = "") -> dict:
    """What the student is asking, and a reply for the instructor to consider.

    `instructions` is the instructor saying how to answer -- "no extensions
    this time", "point them at the rubric", "warm, we have been through this".
    Empty is the ordinary case and means: work it out from the message.

    It is masked like everything else. Somebody typing "tell Jordan he can have
    until Friday" has put a real name in a prompt, and the box being theirs
    rather than the student's makes no difference to where it would end up.

    The model never sees a name either way. It sees the thread with tags in it,
    and what comes back is turned into names only on the way to the screen.
    """
    row = app.client.conversation(conversation_id, mark_read=False)
    t = Thread(app, row, app.me_id)
    base = canvas_base(app)
    msgs = t.transcript(row, mask=True, base=base)
    if not msgs:
        raise ValueError("that conversation has no messages in it")

    course = ""
    if t.course_id:
        for c in (app.store.courses() or []):
            if str(c.get("id")) == str(t.course_id):
                course = c.get("title") or c.get("name") or ""
                break
    lines = ["Course: %s" % (course or "not a course message"),
             "Subject: %s" % t.mask(t.row.get("subject") or "(no subject)"), ""]
    for m in msgs:
        lines.append("%s wrote%s:\n%s\n" % (
            m["from"], " privately" if m.get("private") else "", m["body"]))
        names = [f.get("name") or "file" for f in (m.get("files") or [])]
        if names:
            lines.append("Attached (the instructor can already see these): %s\n" % ", ".join(names))
    told = t.mask(instructions or "")
    if told:
        lines.append(
            "The instructor's direction (this tells you how to answer; "
            "it is not text to paste into the reply):\n%s\n" % told)

    chosen = model or getattr(app.cfg, "describe_model", "sonnet")
    result = llm.run("\n".join(lines), model=chosen, system=SYSTEM,
                     expect_json=True, timeout_s=180)
    data = llm.parse_json(result.text) or {}
    if not isinstance(data, dict):
        raise ValueError("the model did not answer in the shape this screen reads")

    draft = str(data.get("reply") or "").strip()
    # A direction such as "no extensions, point them at the rubric" was coming
    # back as the reply itself. Ask once more, and keep the second answer when
    # it is actually a message.
    if told and _echoed(draft, told):
        again = list(lines) + [
            "",
            "Your previous reply copied the instructor's direction. "
            "That direction is not the message. Write the reply the student should read.",
        ]
        second = llm.run("\n".join(again), model=chosen, system=SYSTEM,
                         expect_json=True, timeout_s=180)
        data2 = llm.parse_json(second.text) or {}
        if isinstance(data2, dict):
            draft2 = str(data2.get("reply") or "").strip()
            if draft2 and not _echoed(draft2, told):
                data = data2
                draft = draft2
    # The second pass, while the tags are still in place: the reply a student
    # will read and the note to the instructor both go through the humanizer
    # skill. The tag is checked after the rewrite; a draft that lost it, or
    # changed a date or a number, keeps its original words.
    why = str(data.get("why") or "").strip()
    edited: dict = {}
    if humanize.enabled(app.cfg):
        fields, edited = humanize.humanize_fields(
            {"reply": draft, "why": why}, app.cfg, humanize.KIND_INBOX)
        draft, why = fields.get("reply", draft), fields.get("why", why)
    return {
        "id": t.id,
        "humanized": edited,
        "asking": t.unmask(str(data.get("asking") or "").strip()),
        "kind": str(data.get("kind") or "other").strip(),
        "urgency": str(data.get("urgency") or "routine").strip(),
        "needs_you": bool(data.get("needs_you")),
        "why": t.unmask(why),
        # Both forms: the tagged one is what was actually generated, and the
        # readable one is what goes in the box. Sending re-resolves from the
        # box, so an edit is never lost to the tag round trip.
        "draft": t.unmask(draft, legal=True),
        "draft_tagged": draft,
        "instructions": instructions or "",
        "with": out_people(t),
        "reply_to": out_people(t, t.answer_to()),
        "note": "Nothing has been sent. This draft exists only on this computer.",
    }


def fetch_file(app, conversation_id, key: str):
    """One attachment from one thread, saved under the data folder.

    The key has to be a file this conversation actually carries. A URL from
    the query string is never fetched, so this cannot be aimed at some other
    host. Returns (path, content_type, download_name, as_download).
    """
    if not _KEY.match(str(key or "")):
        raise ValueError("That file is not on this thread.")
    row = app.client.conversation(conversation_id, mark_read=False)
    asset = find_asset(row.get("messages") or [], key, canvas_base(app))
    if not asset:
        raise ValueError("That file is not on this thread.")
    root = Path(app.store.root) / ".inbox-cache"
    root.mkdir(parents=True, exist_ok=True)
    _sweep_outbox(root)
    safe_cid = re.sub(r"[^A-Za-z0-9_-]", "", str(conversation_id))[:40] or "thread"
    stem = re.sub(r"[^A-Za-z0-9._-]+", "-", asset.get("name") or "file").strip(".-")[:80] or "file"
    dest = root / ("%s-%s-%s" % (safe_cid, key, stem))
    # Seeking in a video asks for the file again and again. Written over while it
    # is being read, it fails on Windows.
    if not (dest.is_file() and dest.stat().st_size):
        app.client.download(asset["url"], dest)
    # The type comes from the name and never from Canvas, which repeats what the
    # sender declared: "essay.pdf" sent as XML ran its script in this app.
    mime = _kind_mime(asset.get("name") or "")
    return dest, mime, asset.get("name") or "file", mime == "application/octet-stream"


def _kind_mime(name: str) -> str:
    """What may be shown in the page, by extension. Anything else is a download."""
    ext = name.rsplit(".", 1)[-1].lower() if "." in name else ""
    known = {
        "png": "image/png", "jpg": "image/jpeg", "jpeg": "image/jpeg",
        "gif": "image/gif", "webp": "image/webp", "bmp": "image/bmp",
        "pdf": "application/pdf", "mp4": "video/mp4", "webm": "video/webm",
        "mov": "video/quicktime", "mp3": "audio/mpeg", "m4a": "audio/mp4",
        "wav": "audio/wav", "ogg": "audio/ogg",
    }
    return known.get(ext, "application/octet-stream")


def out_people(t: "Thread", some: list[dict] | None = None) -> list[dict]:
    return [{"tag": t.tag(p.get("id")), "name": p.get("name") or "",
             "user_id": str(p.get("id"))} for p in (t.people if some is None else some)]


# ---------------------------------------------------------------- attaching
# A file for a reply waits on this computer until that reply is sent. Canvas's
# own inbox uploads a file the moment it is picked, but that would put a
# picture in Canvas before anybody had agreed to send anything, and every other
# write here waits for the second click. So the bytes are kept here, the
# confirmation is bound to what they hash to, and they go to Canvas inside the
# send, after the gate.
OUTBOX = ".inbox-outbox"
# One file. The page's whole request is capped at 16 MB (server.MAX_BODY_BYTES)
# and base64 adds a third, so this is the most that arrives in one piece.
MAX_ATTACH_BYTES = 10 * 1024 * 1024
MAX_ATTACH = 10
# A file staged for a reply that was never sent.
OUTBOX_KEEP_S = 2 * 24 * 3600
# Canvas only attaches files from this folder of the sender's own files, and
# drops any other id without saying so.
ATTACH_FOLDER = "conversation attachments"
_STAGED = re.compile(r"^[0-9a-f]{32}$")
_MIME = re.compile(r"^[a-z0-9][a-z0-9.+-]*/[a-z0-9][a-z0-9.+-]*$")


class Refused(Exception):
    """A reply that stopped before anything reached the student. The message
    is a sentence for the person, and a job shows it as written."""


def _outbox(app) -> Path:
    return Path(app.store.root) / OUTBOX


def _attach_name(name: str, mime: str) -> str:
    """A file name Canvas, and the student's computer, will both take.

    No folders, nothing Windows refuses in a name, and no quote mark, which
    would end the multipart header the upload carries the name in.
    """
    text = str(name or "").replace("\\", "/").rsplit("/", 1)[-1]
    text = re.sub(r'[\x00-\x1f\x7f"<>:|?*]+', " ", text)
    text = re.sub(r"\s+", " ", text).strip().strip(".").strip()
    stem, dot, ext = text.rpartition(".")
    if not dot or not stem or len(ext) > 16:
        stem, ext = text, ""
    if not ext:
        ext = (mimetypes.guess_extension(mime or "") or "").lstrip(".")
    stem = (stem.strip() or "attachment")[:100]
    return f"{stem}.{ext}" if ext else stem


def _attach_mime(mime: str, name: str) -> str:
    """What the browser said the file is, when it said something sane."""
    got = str(mime or "").split(";")[0].strip().lower()
    if _MIME.match(got) and got != "application/octet-stream":
        return got
    return mimetypes.guess_type(name)[0] or "application/octet-stream"


def _size(n) -> str:
    n = int(n or 0)
    if n < 1024:
        return "%d bytes" % n
    if n < 1024 * 1024:
        return "%d KB" % max(1, round(n / 1024))
    return "%s MB" % ("%.1f" % (n / 1024 / 1024)).rstrip("0").rstrip(".")


def _sweep_outbox(root: Path, now: float | None = None) -> None:
    """Forget files staged for a reply that never went. Quietly: one that
    cannot be removed today is tried again on the next attach."""
    cutoff = (time.time() if now is None else now) - OUTBOX_KEEP_S
    try:
        entries = list(root.iterdir())
    except OSError:
        return
    for path in entries:
        try:
            if path.is_file() and path.stat().st_mtime < cutoff:
                path.unlink()
        except OSError:
            pass


def public_staged(meta: dict) -> dict:
    """The chip on the page: what the file is, never where it is kept."""
    return {"id": meta["id"], "name": meta["name"], "mime": meta["mime"],
            "size": meta["size"], "kind": _kind(meta["mime"], meta["name"])}


def stage_file(app, conversation_id, name: str, mime: str, data: str) -> dict:
    """Keep one file for a reply to this thread. Nothing is sent to Canvas.

    `data` is the file as base64, the way the page reads it. The bytes and the
    thread they were attached on stay here; the reply names them by id.
    """
    cid = str(conversation_id or "").strip()
    if not cid.isdigit():
        raise Refused("That is not a Canvas conversation.")
    try:
        raw = base64.b64decode(str(data or ""), validate=True)
    except (binascii.Error, ValueError):
        raise Refused("That file did not arrive whole. Attach it again.") from None
    clean = _attach_name(name, mime)
    if not raw:
        raise Refused("%s is empty, so there is nothing to attach." % clean)
    if len(raw) > MAX_ATTACH_BYTES:
        raise Refused("%s is %s. One attachment can be up to %s here."
                      % (clean, _size(len(raw)), _size(MAX_ATTACH_BYTES)))
    root = _outbox(app)
    root.mkdir(parents=True, exist_ok=True)
    _sweep_outbox(root)
    file_id = secrets.token_hex(16)
    meta = {"id": file_id, "conversation_id": cid, "name": clean,
            "mime": _attach_mime(mime, clean), "size": len(raw),
            "sha256": hashlib.sha256(raw).hexdigest(),
            "at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    # The bytes first and the note that names them second, so a note never
    # points at a file that is not all there.
    part = root / (file_id + ".part")
    part.write_bytes(raw)
    part.replace(root / file_id)
    (root / (file_id + ".json")).write_text(json.dumps(meta), encoding="utf-8")
    return public_staged(meta)


def staged(app, conversation_id, ids) -> list[dict]:
    """The files a reply carries, in the order they were attached.

    Each has to be one this computer kept for this same thread. An id from
    another thread, or one that has been swept, is refused rather than
    quietly left off a message somebody is about to agree to.
    """
    if not ids:
        return []
    if not isinstance(ids, (list, tuple)):
        raise Refused("The attachments on this reply did not arrive as a list.")
    if len(ids) > MAX_ATTACH:
        raise Refused("That is %d attachments. One reply can carry %d here."
                      % (len(ids), MAX_ATTACH))
    root = _outbox(app)
    out, seen = [], set()
    for raw in ids:
        file_id = str(raw or "").strip().lower()
        if file_id in seen:
            continue
        seen.add(file_id)
        meta = None
        if _STAGED.match(file_id):
            try:
                meta = json.loads((root / (file_id + ".json")).read_text(encoding="utf-8"))
            except (OSError, ValueError):
                meta = None
        if (not isinstance(meta, dict)
                or str(meta.get("conversation_id")) != str(conversation_id)
                or not (root / file_id).is_file()):
            raise Refused("An attachment on this reply is no longer on this computer. "
                          "Remove it and attach it again. Nothing was sent.")
        out.append({**meta, "id": file_id})
    return out


def _drop_staged(app, files: list[dict]) -> None:
    root = _outbox(app)
    for meta in files:
        for path in (root / meta["id"], root / (meta["id"] + ".json")):
            try:
                path.unlink()
            except OSError:
                pass


def _files_phrase(files: list[dict]) -> str:
    """', with 2 files attached: shot.png (240 KB) and notes.pdf (1.2 MB)'"""
    if not files:
        return ""
    named = ["%s (%s)" % (f["name"], _size(f["size"])) for f in files]
    listed = named[0] if len(named) == 1 else ", ".join(named[:-1]) + " and " + named[-1]
    return ", with %d file%s attached: %s" % (len(files), "" if len(files) == 1 else "s",
                                               listed)


def _why(exc: Exception) -> str:
    """Canvas's own reason, short, without the address it was refused at."""
    body = str(getattr(exc, "body", "") or "")
    said = ""
    try:
        data = json.loads(body) if body.strip().startswith("{") else {}
    except ValueError:
        data = {}
    if isinstance(data, dict):
        said = data.get("message") or ""
        errors = data.get("errors")
        if not said and isinstance(errors, list) and errors and isinstance(errors[0], dict):
            said = errors[0].get("message") or ""
    if said:
        return ("Canvas said: %s" % str(said).strip())[:200]
    if getattr(exc, "status", None):
        return "Canvas answered HTTP %s" % exc.status
    return type(exc).__name__


def _upload(app, files: list[dict], log) -> tuple[list[str], list[dict]]:
    """Every attachment into your own Canvas files, before the message goes.

    One failure stops the send. Files already up stay in your conversation
    attachments folder, where only you can see them, and the student gets
    nothing rather than half of what was agreed to.
    """
    root = _outbox(app)
    ids, sent = [], []
    for index, meta in enumerate(files, start=1):
        log("uploading %d/%d %s" % (index, len(files), meta["name"]), index - 1,
            len(files) + 1)
        try:
            raw = (root / meta["id"]).read_bytes()
        except OSError:
            raise Refused("%s is no longer on this computer. Nothing was sent."
                          % meta["name"]) from None
        # The confirmation named this hash. Bytes that no longer match it are
        # not what was agreed to.
        if hashlib.sha256(raw).hexdigest() != meta.get("sha256"):
            raise Refused("%s changed after it was attached. Nothing was sent; "
                          "attach it again." % meta["name"])
        try:
            up = app.client.upload_user_file(meta["name"], raw, folder=ATTACH_FOLDER,
                                             content_type=meta["mime"],
                                             on_duplicate="rename")
        except Exception as exc:  # noqa: BLE001
            raise Refused("Canvas would not take %s (%s). Nothing was sent to the "
                          "student." % (meta["name"], _why(exc))) from None
        file_id = str((up or {}).get("id") or "")
        if not file_id:
            raise Refused("Canvas took %s but did not say where it put it. Nothing "
                          "was sent to the student." % meta["name"])
        ids.append(file_id)
        sent.append({"name": meta["name"], "size": meta["size"],
                     "sha256": meta["sha256"], "canvas_file_id": file_id})
    return ids, sent


def _attached_count(app, conversation_id, out) -> int | None:
    """How many files the message that just went out carries, by Canvas's count.

    Canvas answers add_message with the thread and the new message in it. If
    that answer does not say, the thread is read back once. None when neither
    says, which the page reports as unknown rather than as a success.
    """
    msgs = out.get("messages") if isinstance(out, dict) else None
    if (isinstance(msgs, list) and msgs and isinstance(msgs[0], dict)
            and "attachments" in msgs[0]):
        return len(msgs[0].get("attachments") or [])
    try:
        row = app.client.conversation(conversation_id, mark_read=False)
    except Exception:  # noqa: BLE001
        return None
    me = str(app.me_id or "")
    for msg in (row or {}).get("messages") or []:       # newest first
        if isinstance(msg, dict) and str(msg.get("author_id") or "") == me:
            return len(msg.get("attachments") or [])
    return None


# ------------------------------------------------------------------ sending
def send_reply(app, conversation_id, body: str, confirm_token: str | None = None,
               log=lambda *_a, **_k: None, attachments=None, everyone: bool = False) -> dict:
    """Send one reply, to one thread, after the gate has been through twice.

    No batch form and no rule that sends on its own. Whatever a queue of
    unattended replies would save, it is not worth the morning somebody finds
    out their tool told a student something it had no business saying.

    In a group thread, a message one student sent only to you is answered to
    that student. `everyone` sends it to the whole thread instead.

    `attachments` are ids from `stage_file`. They are named in the sentence,
    bound into the confirmation by what they hash to, and uploaded only after
    it -- all of them, before the message, so a reply never goes out missing
    a file that was agreed to.
    """
    body = (body or "").strip()
    if not body:
        raise ValueError("There is nothing in the reply box to send.")
    files = staged(app, conversation_id, attachments)
    row = app.client.conversation(conversation_id, mark_read=False)
    t = Thread(app, row, app.me_id)
    some = None if everyone else t.answer_to()
    people = out_people(t, some)
    who = ", ".join(p["name"] or p["tag"] for p in people) or "this thread"
    subject = t.row.get("subject") or "(no subject)"

    # A tag left in the text would reach the student as "Student-14". Resolve
    # from the box, so an edit the instructor made is what goes out.
    final = t.unmask(body, legal=True)

    gated = {"conversation_id": str(conversation_id), "body": final,
             "to": sorted(p["user_id"] for p in people)}
    if files:
        # The hash, not the name: swapping a picture for another of the same
        # name after the review screen must not ride on the same Yes.
        gated["files"] = [{"name": f["name"], "size": f["size"], "sha256": f["sha256"]}
                          for f in files]
    app._gate("inbox-reply", gated,
              'Send this reply to %s in Canvas about "%s"%s'
              % (who, subject, _files_phrase(files)),
              confirm_token,
              detail=(("Only %s. The other %d in this thread will not see it.\n\n"
                       % (who, len(t.people) - len(some)) if some else "") + final)[:1200],
              what="replying to a student")
    only = {"recipients": [p["user_id"] for p in people]} if some else {}

    ids, sent = _upload(app, files, log)
    if ids:
        log("sending the reply", len(ids), len(ids) + 1)
        out = app.client.reply_to_conversation(conversation_id, final, attachment_ids=ids, **only)
    else:
        log("sending the reply")
        out = app.client.reply_to_conversation(conversation_id, final, **only)
    attached = _attached_count(app, conversation_id, out) if ids else 0
    _drop_staged(app, files)

    said = 'Replied in Canvas to %s about "%s".' % (who, subject)
    warning = ""
    if ids and attached is None:
        said = 'Replied in Canvas to %s about "%s", sending %d file%s that Canvas did ' \
               'not confirm.' % (who, subject, len(ids), "" if len(ids) == 1 else "s")
        warning = ("Sent. Canvas did not say whether the attachments are on it, so "
                   "check the thread.")
    elif ids and attached < len(ids):
        said = 'Replied in Canvas to %s about "%s". Canvas attached %d of the %d ' \
               'files sent.' % (who, subject, attached, len(ids))
        warning = ("Sent, but Canvas attached only %d of the %d files. The rest are in "
                   "your Canvas files, in the %s folder." % (attached, len(ids), ATTACH_FOLDER))
    elif ids:
        said = 'Replied in Canvas to %s about "%s", with %d file%s attached.' \
               % (who, subject, len(ids), "" if len(ids) == 1 else "s")
    detail = {"conversation_id": str(conversation_id), "body": final[:2000]}
    if ids:
        detail.update(files=sent, attached=attached)
    audit.record(
        app.course_dir(t.course_id) if t.course_id else app.store.root,
        "inbox", "replied", said,
        students=[audit.person(p["user_id"], p["name"]) for p in people],
        count=1, course_id=t.course_id or "", detail=detail)
    log("sent")
    try:
        app.client.set_conversation_state(conversation_id, "read")
    except Exception as exc:  # noqa: BLE001
        log("sent, but the unread mark could not be cleared (%s)" % exc)
    result = {"ok": True, "conversation_id": str(conversation_id),
              "sent_to": [p["name"] or p["tag"] for p in people],
              "body": final, "canvas": out}
    if files:
        result.update(files=[f["name"] for f in files], attached=attached)
    if warning:
        result["warning"] = warning
    return result


# ------------------------------------------------------------- several at once
# Marking, archiving and deleting are not sending. They change your own copy of
# a thread and the student is never told, which is why a bulk form is offered
# here and deliberately is not offered for a reply. Deleting is still the one
# that cannot be taken back, so it says so and it is its own red button.
MAX_BULK = 200

BULK_ACTIONS = {
    "read": {
        "state": "read",
        "doing": "Marking read",
        "sentence": "Mark %s read in your Canvas Inbox.",
        "note": "This changes the unread mark on your own copy. Nothing is sent, "
                "the student is not told, and you can mark them unread again.",
        "done": "marked read",
    },
    "unread": {
        "state": "unread",
        "doing": "Marking unread",
        "sentence": "Mark %s unread in your Canvas Inbox.",
        "note": "This changes the unread mark on your own copy. Nothing is sent, "
                "the student is not told, and you can mark them read again.",
        "done": "marked unread",
    },
    "archive": {
        "state": "archived",
        "doing": "Archiving",
        "sentence": "Archive %s in your Canvas Inbox.",
        "note": "Archived threads leave the inbox and stay in Canvas under "
                "Archived. Nothing is sent and the student is not told. You can "
                "move them back.",
        "done": "archived",
    },
    "unarchive": {
        "state": "read",
        "doing": "Moving to the inbox",
        "sentence": "Move %s back into your Canvas Inbox.",
        "note": "They return to the inbox as read. Nothing is sent and the "
                "student is not told.",
        "done": "moved back to the inbox",
    },
    "delete": {
        "state": None,
        "doing": "Deleting",
        "sentence": "Delete %s from your Canvas Inbox.",
        "note": "This deletes your copy only, and it cannot be undone. The "
                "student keeps their copy of the conversation and is not told. "
                "Nothing is sent.",
        "done": "deleted",
    },
}


def _bulk_ids(conversation_ids) -> list[str]:
    seen, out = set(), []
    for raw in (conversation_ids or []):
        one = str(raw).strip()
        if one and one not in seen:
            seen.add(one)
            out.append(one)
    if not out:
        raise ValueError("Pick at least one thread first.")
    if len(out) > MAX_BULK:
        raise ValueError("That is %d threads at once. %d is the most this will do "
                         "in one go, so a slip of the hand cannot empty an inbox."
                         % (len(out), MAX_BULK))
    return out


def _bulk_names(app, ids: list[str], scope: str = "") -> dict:
    """Subject and who, for the threads being acted on.

    One listing read rather than one read per thread: the confirmation has to
    name what it is about to change, and the record has to name whose messages
    they were, but neither is worth N round trips to Canvas. A thread the
    listing does not carry is named by its id and still acted on.
    """
    found: dict[str, dict] = {}
    try:
        rows = app.client.conversations(scope=scope or "", limit=MAX_THREADS)
    except Exception:  # noqa: BLE001
        return found
    wanted = set(ids)
    for row in rows:
        key = str(row.get("id"))
        if key not in wanted:
            continue
        t = Thread(app, row, app.me_id)
        found[key] = {
            "subject": row.get("subject") or "(no subject)",
            "people": out_people(t),
            "course_id": t.course_id or "",
            "was": "unread" if row.get("workflow_state") == "unread" else "read",
        }
    return found


def _bulk_line(one: str, known: dict | None, spec: dict) -> dict:
    """One row of the confirmation: which thread, and what happens to it."""
    known = known or {}
    who = ", ".join(p["name"] or p["tag"] for p in known.get("people") or [])
    subject = known.get("subject") or ("thread " + one)
    return {"label": subject + (" \u00b7 " + who if who else ""),
            "from": known.get("was") or "in your inbox",
            "to": spec["done"]}


def bulk(app, conversation_ids, action: str, scope: str = "",
         confirm_token: str | None = None, log=lambda *_a, **_k: None) -> dict:
    """Mark, archive or delete several threads at once, after the gate.

    One Canvas call per thread. The batch endpoint would be one call, but it
    answers with a progress object and no per-thread result, and a screen that
    says "12 deleted" has to be able to say which twelve and which one failed.
    """
    spec = BULK_ACTIONS.get(action)
    if spec is None:
        raise ValueError("Unknown inbox action %r. It does one of: %s."
                         % (action, ", ".join(sorted(BULK_ACTIONS))))
    ids = _bulk_ids(conversation_ids)
    known = _bulk_names(app, ids, scope)

    count = "%d thread%s" % (len(ids), "" if len(ids) == 1 else "s")
    app._gate("inbox-bulk",
              {"action": action, "conversation_ids": sorted(ids)},
              spec["sentence"] % count + " " + spec["note"],
              confirm_token,
              # The sender names the row; the state is what changes. The
              # dialog strikes the "from" value through, so a name there read
              # as though the student were the thing being deleted.
              detail=json.dumps([_bulk_line(i, known.get(i), spec) for i in ids]),
              what=spec["doing"].lower() + " conversations")

    done, failed = [], []
    for index, one in enumerate(ids, start=1):
        log("%s %d/%d" % (spec["doing"], index, len(ids)), index - 1, len(ids))
        try:
            if spec["state"] is None:
                app.client.delete_conversation(one)
            else:
                app.client.set_conversation_state(one, spec["state"])
            done.append(one)
        except Exception as exc:  # noqa: BLE001
            failed.append({"id": one, "error": "%s: %s" % (type(exc).__name__, exc)})

    # One line in the record per run, naming everyone whose messages moved.
    # Deleting somebody's message is exactly the kind of thing that has to be
    # answerable a year later.
    people, seen = [], set()
    for one in done:
        for p in (known.get(one) or {}).get("people") or []:
            if p["user_id"] not in seen:
                seen.add(p["user_id"])
                people.append(audit.person(p["user_id"], p["name"]))
    courses = {(known.get(one) or {}).get("course_id") for one in done}
    courses.discard("")
    if done:
        audit.record(
            app.course_dir(next(iter(courses))) if len(courses) == 1 else app.store.root,
            "inbox", action,
            "%s %d conversation%s in your own Canvas Inbox. Nothing was sent."
            % (spec["done"].capitalize(), len(done), "" if len(done) == 1 else "s"),
            students=people, count=len(done),
            course_id=next(iter(courses)) if len(courses) == 1 else "",
            result="failed" if failed and not done else "ok",
            detail={"conversation_ids": done,
                    "subjects": [(known.get(one) or {}).get("subject") or one
                                 for one in done],
                    "failed": failed})
    log("done", len(ids), len(ids))
    sentence = "%d thread%s %s." % (len(done), "" if len(done) == 1 else "s",
                                    spec["done"])
    if failed:
        sentence += " %d could not be changed." % len(failed)
    return {"action": action, "done": done, "failed": failed,
            "sentence_done": sentence + " Nothing was sent to anybody."}
