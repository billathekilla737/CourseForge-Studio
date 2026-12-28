"""office_text_tool.py (courseforge) - Office (OOXML) text SCAN and targeted EDIT.

Generalizes the one-off cleanup that removed a former instructor's name from a
course's .docx/.pptx/.xlsx files into a reusable tool. OOXML files are ZIP
containers of XML parts; reading every part catches places library-level APIs
miss: docProps/core.xml (Author / Last Modified By), slide masters and layouts,
headers/footers, notes, and comments. Only words are touched. Tag names, ids
and styles are left alone, so replacing "Mark" cannot rename a bookmark.

SUBCOMMANDS
  scan   regex search over the words in every XML part (binary parts skipped).
         Reports file, internal part, and context. Legacy binary Office files
         (.doc/.ppt/.xls, OLE magic) are flagged UNSUPPORTED, never silently
         skipped. Read-only.
  apply  replace literal strings, as whole words: "Ann" leaves "Planning"
         alone unless the mapping says "partial": true. Verifies afterward: no
         find string may be left, the markup must be the original's, and the
         rewritten archive must pass a zip integrity check.

HONEST SCOPE
  - Matching is literal, against the text of a whole paragraph (or cell, or
    property). Word often SPLITS a phrase across several runs; those are joined
    for matching, and the replacement takes the formatting of the run where the
    match begins. A mapping that never matches is reported, not ignored.
  - This edits character data. It does not restructure documents, fix styles,
    or do accessibility work (that is remediate_docx.py / remediate_pptx.py).
  - Legacy .doc/.ppt/.xls cannot be edited - convert to OOXML first (Word:
    File > Save As > .docx). The tool says so per file.

USAGE
  python -m courseforge.docs.office_text scan  f1.docx [f2.pptx ...] --pattern "regex" [--json out]
  python -m courseforge.docs.office_text apply in.docx --map map.json --out fixed.docx
        map.json: [ {"find": "Jane Smith", "replace": "John Doe"}, ... ]
        options: --set-author X  --set-lastmodifiedby X  [--json report]

Library surface (what the Studio's gateway calls; nothing here prints):
  scan_file(path, pattern) -> dict         {"kind", "hits", "unsupported", "parts"}
  apply_map(path, mappings, out, set_author=None, set_lastmodifiedby=None) -> dict
  verify_file(out, mappings, original=None) -> dict       {"ok", "residual", "zip_ok"}

EXIT CODES  0 ok | 1 usage/IO | 2 verification failed | 4 unsupported format
"""
import argparse
import io
import json
import os
import re
import sys
import zipfile

from lxml import etree

BINARY_EXT = {".png", ".jpg", ".jpeg", ".gif", ".emf", ".wmf", ".bin", ".bmp",
              ".tiff", ".tif", ".mp3", ".mp4", ".wav", ".m4a", ".ttf", ".otf",
              ".jpe", ".ico", ".pdf"}
OLE_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"   # legacy .doc/.ppt/.xls
CORE_PROPS = "docProps/core.xml"


def xml_escape(s):
    return (s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"))


# ---------- where the words are ----------

W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
A = "http://schemas.openxmlformats.org/drawingml/2006/main"
S = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
CHART = "http://schemas.openxmlformats.org/drawingml/2006/chart"
XML_SPACE = "{http://www.w3.org/XML/1998/namespace}space"

# An element whose text reads as one run of words, and the elements inside it
# that hold the words.
_BLOCKS = {
    "{%s}p" % W: ("{%s}t" % W, "{%s}delText" % W),
    "{%s}p" % A: ("{%s}t" % A,),
    "{%s}si" % S: ("{%s}t" % S,),
    "{%s}is" % S: ("{%s}t" % S,),
    "{%s}text" % S: ("{%s}t" % S,),
}
# Words on their own: a field's code (a link's address is in there), a chart's
# saved label, a header or footer in a sheet, a comment's author.
_ALONE = {"{%s}instrText" % W, "{%s}v" % CHART, "{%s}author" % S,
          *("{%s}%s" % (S, n) for n in ("oddHeader", "oddFooter", "evenHeader", "evenFooter",
                                        "firstHeader", "firstFooter"))}
# Attributes that hold words. Everything else in a tag is machinery.
_WORD_ATTRS = {"{%s}author" % W, "{%s}initials" % W, "descr", "title", "tooltip",
               "author", "name@cmAuthor", "initials@cmAuthor"}


class _Slot:
    """One place words are kept, to read and to write."""

    def __init__(self, el, attr=None):
        self.el, self.attr = el, attr

    def get(self) -> str:
        return (self.el.get(self.attr) if self.attr else self.el.text) or ""

    def set(self, value: str) -> None:
        if self.attr:
            self.el.set(self.attr, value)
            return
        self.el.text = value
        if value != value.strip() and etree.QName(self.el).localname in ("t", "delText"):
            self.el.set(XML_SPACE, "preserve")


def _groups(root, part: str):
    """Lists of slots. The slots of one list read as one text."""
    props = part.startswith(("docProps/", "customXml/"))
    rels = part.endswith(".rels")
    for el in root.iter():
        if not isinstance(el.tag, str):
            continue
        holders = _BLOCKS.get(el.tag)
        if holders:
            # A text box holds paragraphs inside a paragraph; each word belongs
            # to the nearest one.
            slots = [_Slot(x) for x in el.iter(*holders)
                     if next((p for p in x.iterancestors() if p.tag in _BLOCKS), None) is el]
            if slots:
                yield slots
        elif el.tag in _ALONE or (props and len(el) == 0 and (el.text or "").strip()):
            yield [_Slot(el)]
        local = etree.QName(el).localname
        for name in el.attrib:
            if name in _WORD_ATTRS or "%s@%s" % (name, local) in _WORD_ATTRS:
                yield [_Slot(el, name)]
        if rels and el.get("TargetMode") == "External":
            yield [_Slot(el, "Target")]


def _parse(raw: bytes):
    """The part as a tree, or None when it is not XML."""
    try:
        return etree.fromstring(raw, etree.XMLParser(resolve_entities=False, no_network=True,
                                                     huge_tree=True))
    except (etree.XMLSyntaxError, ValueError):
        return None


def _iter_trees(zf):
    for item in zf.infolist():
        if os.path.splitext(item.filename)[1].lower() in BINARY_EXT:
            continue
        root = _parse(zf.read(item.filename))
        if root is not None:
            yield item, root


def _part_text(root, part: str) -> str:
    return "\n".join("".join(s.get() for s in g) for g in _groups(root, part))


def finder(m) -> "re.Pattern":
    """The mapping as a pattern: whole words, any case."""
    find = m["find"]
    head = r"(?<!\w)" if re.match(r"\w", find) and not m.get("partial") else ""
    tail = r"(?!\w)" if re.search(r"\w$", find) and not m.get("partial") else ""
    return re.compile(head + re.escape(find) + tail, re.I)


def left_over(text: str, m) -> int:
    """How often the find string is still there, not counting the copies the
    replacement itself put in ("John" to "John Doe", "canvas" to "Canvas")."""
    if m["replace"]:
        text = text.replace(m["replace"], "\x00")
    return len(finder(m).findall(text))


def _replace_in(slots, m) -> int:
    """Replace in one run of words that may be split across several elements."""
    texts = [s.get() for s in slots]
    whole = "".join(texts)
    hits = list(finder(m).finditer(whole))
    if not hits:
        return 0
    ends, at = [], 0
    for x in texts:
        at += len(x)
        ends.append(at)
    out = [[] for _ in texts]
    pos = 0

    def keep(a, b):
        start = 0
        for i, end in enumerate(ends):
            lo, hi = max(a, start), min(b, end)
            if lo < hi:
                out[i].append(whole[lo:hi])
            start = end

    for hit in hits:
        keep(pos, hit.start())
        out[next(i for i, end in enumerate(ends) if hit.start() < end)].append(m["replace"])
        pos = hit.end()
    keep(pos, len(whole))
    for slot, old, new in zip(slots, texts, map("".join, out)):
        if new != old:
            slot.set(new)
    return len(hits)


def _shape(root):
    """Everything about a part except its words."""
    rows = []
    for el in root.iter():
        if not isinstance(el.tag, str):
            continue
        local = etree.QName(el).localname
        rows.append((el.tag, tuple(sorted(
            (k, v) for k, v in el.attrib.items()
            if k != XML_SPACE and k not in _WORD_ATTRS
            and "%s@%s" % (k, local) not in _WORD_ATTRS
            and not (k == "Target" and el.get("TargetMode") == "External")))))
    return rows


def classify(path):
    """'ooxml' | 'legacy' | 'other' - never guess from extension alone."""
    try:
        with open(path, "rb") as f:
            head = f.read(8)
    except OSError:
        return "other"
    if head[:8] == OLE_MAGIC:
        return "legacy"
    if head[:2] == b"PK" and zipfile.is_zipfile(path):
        return "ooxml"
    return "other"


def _normalize(mappings):
    """Accept [{find, replace}] or {find: replace}; drop empty finds."""
    if isinstance(mappings, dict):
        mappings = [{"find": k, "replace": v} for k, v in mappings.items()]
    out = []
    for m in mappings or []:
        find = (m.get("find") or "")
        if not find:
            continue
        out.append({"find": find, "replace": m.get("replace") or "",
                    "partial": bool(m.get("partial"))})
    return out


# ---------- scan ----------

def scan_file(path, pattern):
    """Regex search over every text part of one OOXML file. Read-only."""
    kind = classify(path)
    res = {"file": str(path), "kind": kind, "hits": [], "unsupported": kind != "ooxml",
           "parts": 0, "pattern": pattern}
    if kind == "legacy":
        res["reason"] = ("legacy binary Office format; convert to .docx/.pptx/.xlsx "
                         "first (File > Save As)")
        return res
    if kind != "ooxml":
        res["reason"] = "not an OOXML container"
        return res
    rx = re.compile(pattern, re.I)
    with zipfile.ZipFile(path) as zf:
        for item, root in _iter_trees(zf):
            text = _part_text(root, item.filename)
            res["parts"] += 1
            for m in rx.finditer(text):
                s = max(0, m.start() - 70)
                res["hits"].append({"part": item.filename, "term": m.group(0),
                                    "context": re.sub(r"\s+", " ", text[s:m.end() + 70])})
    return res


def cmd_scan(args):
    hits, unsupported = [], []
    for path in args.files:
        res = scan_file(path, args.pattern)
        if res["kind"] == "legacy":
            unsupported.append(path)
            print("UNSUPPORTED %s - legacy binary Office format; convert to "
                  ".docx/.pptx/.xlsx first (File > Save As)." % path)
            continue
        if res["kind"] != "ooxml":
            print("SKIP        %s - not an OOXML container." % path)
            continue
        for h in res["hits"]:
            hits.append({"file": path, **h})
    for h in hits:
        print("HIT  %-30s %-34s %-18s ...%s..." %
              (os.path.basename(h["file"])[:30], h["part"][:34],
               h["term"][:18], h["context"][:70]))
    print("\n%d hit(s) across %d file(s); %d unsupported legacy file(s)"
          % (len(hits), len(args.files), len(unsupported)))
    if args.json:
        with open(args.json, "w", encoding="utf-8") as f:
            json.dump({"hits": hits, "unsupported": unsupported}, f, indent=1)
    return 4 if (unsupported and not hits) else 0


# ---------- apply ----------

def set_core_prop(text, tag, value):
    """Set <dc:creator> / <cp:lastModifiedBy> in core.xml text, creating if empty."""
    pat = re.compile(r"(<%s[^>]*>)(.*?)(</%s>)" % (tag, tag), re.S)
    if pat.search(text):
        return pat.sub(lambda m: m.group(1) + xml_escape(value) + m.group(3), text), True
    return text, False


def verify_file(out, mappings, original=None):
    """Archive intact, nothing left to replace, and with `original` given, the
    markup of every part exactly what it was."""
    mappings = _normalize(mappings)
    residual = {m["find"]: 0 for m in mappings}
    try:
        zv = zipfile.ZipFile(out)
    except zipfile.BadZipFile as exc:
        return {"ok": False, "zip_ok": False, "residual": residual,
                "problems": ["output is not a zip: %s" % exc]}
    with zv:
        bad_entry = zv.testzip()
        shapes = {}
        for item, root in _iter_trees(zv):
            text = _part_text(root, item.filename)
            if original:
                shapes[item.filename] = _shape(root)
            for m in mappings:
                residual[m["find"]] += left_over(text, m)
    problems = []
    if original:
        with zipfile.ZipFile(original) as zo:
            before = {item.filename: _shape(root) for item, root in _iter_trees(zo)}
        moved = sorted(k for k in set(before) | set(shapes) if before.get(k) != shapes.get(k))
        if moved:
            problems.append("the markup changed, not only the words, in " + ", ".join(moved[:4]))
    if bad_entry is not None:
        problems.append("zip integrity failed at %r" % bad_entry)
    left = {k: v for k, v in residual.items() if v}
    if left:
        problems.append("text still present: " + ", ".join("%r x%d" % kv for kv in list(left.items())[:6]))
    name = os.path.basename(str(out)).lower()
    try:
        if name.endswith(".docx"):
            from docx import Document
            Document(str(out))
        elif name.endswith(".pptx"):
            from pptx import Presentation
            Presentation(str(out))
    except Exception as exc:  # noqa: BLE001
        problems.append("file does not open as an Office document: %s" % exc)
    return {"ok": not problems, "zip_ok": bad_entry is None, "residual": residual,
            "problems": problems}


def apply_map(path, mappings, out, set_author=None, set_lastmodifiedby=None):
    """Replace every mapping across every text part, write `out`, verify it."""
    kind = classify(path)
    if kind != "ooxml":
        reason = ("legacy binary Office format; convert to OOXML first"
                  if kind == "legacy" else "not an OOXML container")
        return {"ok": False, "refused": True, "reason": reason, "kind": kind,
                "replacements": {}, "residual": {}, "parts_changed": {},
                "unmatched_mappings": [], "zip_ok": False, "notes": []}
    mappings = _normalize(mappings)
    replaced = {m["find"]: 0 for m in mappings}
    changed_parts = {}
    notes = []
    buf = io.BytesIO()
    # single pass over EVERY part: a part with nothing to replace copies
    # through byte-for-byte, the others get the replacements. (A second bookkeeping pass over the
    # half-written archive is unreadable mid-write - central directory only
    # exists after close - and cost a real crash before this comment existed.)
    with zipfile.ZipFile(path) as zin, zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zout:
        for item in zin.infolist():
            raw = zin.read(item.filename)
            if os.path.splitext(item.filename)[1].lower() in BINARY_EXT:
                zout.writestr(item, raw)
                continue
            root = _parse(raw)
            if root is None:
                zout.writestr(item, raw)
                continue
            total = 0
            for slots in _groups(root, item.filename):
                for m in mappings:
                    n = _replace_in(slots, m)
                    total += n
                    replaced[m["find"]] += n
            if total:
                changed_parts[item.filename] = total
                raw = etree.tostring(root.getroottree(), xml_declaration=True,
                                     encoding="UTF-8", standalone=True)
            if item.filename == CORE_PROPS:
                text = raw.decode("utf-8")
                for tag, value in (("dc:creator", set_author),
                                   ("cp:lastModifiedBy", set_lastmodifiedby)):
                    if value is None:
                        continue
                    text, ok = set_core_prop(text, tag, value)
                    changed_parts.setdefault(item.filename, 0)
                    if not ok:
                        notes.append("no <%s> element to set in core.xml" % tag)
                raw = text.encode("utf-8")
            zout.writestr(item, raw)
    with open(out, "wb") as f:
        f.write(buf.getvalue())

    ver = verify_file(out, mappings, original=path)
    never = [k for k, v in replaced.items() if v == 0]
    return {"ok": ver["ok"], "refused": False, "input": str(path), "output": str(out),
            "replacements": replaced, "residual": ver["residual"],
            "parts_changed": changed_parts, "unmatched_mappings": never,
            "zip_ok": ver["zip_ok"], "problems": ver["problems"], "notes": notes,
            "total": sum(replaced.values())}


def cmd_apply(args):
    with open(args.map, encoding="utf-8-sig") as f:
        mappings = json.load(f)
    res = apply_map(args.file, mappings, args.out,
                    set_author=args.set_author, set_lastmodifiedby=args.set_lastmodifiedby)
    if res.get("refused"):
        print("UNSUPPORTED: %s." % res["reason"])
        return 4
    for note in res["notes"]:
        print("  note: %s" % note)
    for k, v in res["replacements"].items():
        left = res["residual"].get(k, 0)
        flag = "" if left == 0 else "   RESIDUAL=%d !!" % left
        print("%-52s x%d%s" % (k[:52], v, flag))
    if res["unmatched_mappings"]:
        print("NEVER MATCHED (check the wording with `scan`): %s" % ", ".join(repr(n) for n in res["unmatched_mappings"]))
    if not res["zip_ok"]:
        print("ZIP INTEGRITY FAILED")
    for p, n in sorted(res["parts_changed"].items()):
        print("  part %-40s %d change(s)" % (p, n))
    print("\n%s  (%d replacement(s), %d residual)"
          % ("CLEAN" if res["ok"] else "VERIFY FAILED", res["total"],
             sum(res["residual"].values())))
    if args.json:
        with open(args.json, "w", encoding="utf-8") as f:
            json.dump(res, f, indent=1)
    return 0 if res["ok"] else 2


def main():
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("scan")
    s.add_argument("files", nargs="+")
    s.add_argument("--pattern", required=True)
    s.add_argument("--json")
    s.set_defaults(fn=cmd_scan)
    a = sub.add_parser("apply")
    a.add_argument("file")
    a.add_argument("--map", required=True)
    a.add_argument("--out", required=True)
    a.add_argument("--set-author", default=None)
    a.add_argument("--set-lastmodifiedby", default=None)
    a.add_argument("--json")
    a.set_defaults(fn=cmd_apply)
    args = ap.parse_args()
    return args.fn(args)


if __name__ == "__main__":
    sys.exit(main())
