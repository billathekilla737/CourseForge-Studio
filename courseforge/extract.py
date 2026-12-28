"""Turn whatever a student submitted into text and pictures a model can grade.

Handles Canvas RCE HTML, Word (.docx, including text boxes), PowerPoint
(.pptx), Excel (.xlsx), PDF (text, or page images when it is a scan), plain
text, code, and screenshots (.png, .jpg, .jpeg, .webp, .gif, and the rest of
IMAGE_EXT). Video is only listed here. The page plays it, and grading a student
turns theirs into a transcript and still frames (videoread.py), unless
video_grading is false.
"""
from __future__ import annotations

import html as htmllib
import io
import re
import shutil
import time
import zipfile
import zlib
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import quote, unquote_plus, urlparse

from .canvas_policy import file_url_allowed
from .htmlclean import clean as clean_html

IMAGE_EXT = {".jpg", ".jpeg", ".jpe", ".jfif", ".png", ".gif", ".webp",
             ".heic", ".bmp", ".tif", ".tiff"}
# The only kinds of picture Pillow is asked to open. Left to itself it goes by
# what is in the file and not its name, and a student's "photo.png" could reach
# any of its several dozen decoders.
PICTURE_FORMATS = ("PNG", "JPEG", "GIF", "WEBP", "BMP", "TIFF")
# What the grader can hand to Claude without a conversion step.
VISION_EXT = {".png", ".jpg", ".jpeg", ".jpe", ".jfif", ".webp", ".gif"}
# Screen recordings and phone video. Nothing here reads these: they are handed to
# the browser to play. A model takes no video, so what grading sends of one is
# made from the file on this computer (videoread.py): what is said, and stills.
VIDEO_EXT = {".mov", ".mp4", ".m4v", ".webm", ".avi", ".mkv", ".mpg", ".mpeg",
             ".wmv", ".ogv", ".3gp", ".mts", ".flv"}
# What a browser will actually play. The rest still gets a card and a download
# link, because "your player cannot open this" beats a blank panel.
VIDEO_PLAYABLE = {".mp4", ".m4v", ".webm", ".ogv", ".mov"}
TEXT_EXT = {".txt", ".md", ".csv", ".tsv", ".json", ".log", ".rtf"}
# Source files are plain text and students submit them constantly. Reading them
# as text beats reporting "no extractor" and grading an empty submission.
CODE_EXT = {
    ".cs", ".py", ".js", ".ts", ".jsx", ".tsx", ".java", ".kt", ".c", ".h",
    ".cpp", ".hpp", ".cc", ".m", ".swift", ".go", ".rs", ".rb", ".php", ".lua",
    ".shader", ".hlsl", ".glsl", ".sql", ".html", ".htm", ".css", ".scss",
    ".xml", ".yaml", ".yml", ".toml", ".ini", ".cfg", ".sh", ".ps1", ".bat",
    ".gd", ".unity", ".prefab", ".asmdef",
}
# Handed in as work and named as such. An .obj is text, but a hundred thousand
# lines of vertices tell nobody what the model looks like.
MODEL_EXT = {".obj", ".fbx", ".stl", ".glb", ".gltf", ".ply", ".dae", ".3ds",
             ".max", ".ma", ".mb", ".c4d", ".ztl"}


@dataclass
class Extracted:
    label: str
    text: str = ""
    kind: str = "text"          # text | image | video | binary | error | blend
    path: str = ""
    note: str = ""
    # Structured payload for kinds the UI renders specially (a .blend scene report
    # and its artifact paths, for instance). Ignored for plain text.
    data: dict = field(default_factory=dict)

    @property
    def words(self) -> int:
        return len(self.text.split())


@dataclass
class Submission:
    parts: list[Extracted] = field(default_factory=list)

    def add(self, part: Extracted) -> None:
        self.parts.append(part)

    @property
    def text(self) -> str:
        # "blend" is included deliberately: a Blender scene report is text the
        # model should grade from, and widening here means it flows into
        # entry["text"], build_prompt and past grade_one's auto-skip for free.
        chunks = [f"--- {p.label} ---\n{p.text}" for p in self.parts
                  if p.kind in ("text", "blend") and p.text.strip()]
        return "\n\n".join(chunks).strip()

    @property
    def words(self) -> int:
        return len(self.text.split())

    @property
    def images(self) -> list[Extracted]:
        return [p for p in self.parts if p.kind == "image"]

    @property
    def videos(self) -> list[Extracted]:
        return [p for p in self.parts if p.kind == "video"]

    @property
    def left_out(self) -> list[Extracted]:
        """Work a limit in here kept from being read."""
        return [p for p in self.parts if (p.data or {}).get("left_out")]

    @property
    def unreadable(self) -> list[Extracted]:
        return [p for p in self.parts if p.kind in ("binary", "error")]


def left_out_part(what: str) -> Extracted:
    """Something handed in that a limit here kept out. It goes into the prompt
    as work Claude can't see, and holds the grade for a person."""
    return Extracted(what, kind="binary", data={"left_out": True},
                     note="left out by this tool, not by the student")


# A few hundred kilobytes of zip can hold gigabytes of XML.
MAX_MEMBER_BYTES = 50_000_000


def _member(zf: zipfile.ZipFile, name: str) -> str:
    size = zf.getinfo(name).file_size
    if size > MAX_MEMBER_BYTES:
        raise ValueError(f"{name} expands to {size / 1e6:.0f} MB, over the "
                         f"{MAX_MEMBER_BYTES / 1e6:.0f} MB limit for one part of a document")
    return zf.read(name).decode("utf-8", "replace")


# --------------------------------------------------------------------- HTML
def html_to_text(raw: str | None) -> str:
    """Canvas rich-content HTML -> readable text, keeping table and list shape."""
    if not raw:
        return ""
    t = re.sub(r"<(script|style)[^>]*>.*?</\1>", "", raw, flags=re.S | re.I)
    t = re.sub(r"<li[^>]*>", "\n  - ", t, flags=re.I)
    t = re.sub(r"<tr[^>]*>", "\n| ", t, flags=re.I)
    t = re.sub(r"</t[dh]>", " | ", t, flags=re.I)
    t = re.sub(r"<(br|/p|/div|/h[1-6]|/table)[^>]*>", "\n", t, flags=re.I)
    t = re.sub(r"<[^>]+>", "", t)
    t = htmllib.unescape(t).replace("\xa0", " ")
    # Collapse runs of spaces inside a line but keep leading indentation. Students
    # paste code into the Canvas editor, and flattening every run of whitespace
    # destroys the structure that makes it readable.
    lines = []
    for line in t.split("\n"):
        indent = re.match(r"[ \t]*", line).group(0)
        lines.append((indent + re.sub(r"[ \t]+", " ", line.strip())).rstrip())
    t = "\n".join(lines)
    return re.sub(r"\n\s*\n+", "\n\n", t).strip()


def count_inline_images(raw: str | None) -> int:
    return len(re.findall(r"<img\b", raw or "", flags=re.I))


# Canvas file references embedded in the rich-text editor, e.g.
#   <a href=".../users/USER_ID/files/FILE_ID?verifier=abc">Mover.cs</a>
#   <img src=".../users/USER_ID/files/FILE_ID/preview?verifier=abc" alt="x.png">
# These are NOT submission attachments; they live in the student's personal
# files, and the verifier in the query string is what grants access to them.
# Two patterns rather than one with an optional </a>: a combined pattern lets an
# <img> match run on and swallow a following <a>, silently losing the link.
_RCE_LINK = re.compile(
    r"""<a\b[^>]*?href\s*=\s*["'](?P<url>[^"']*?/files/(?P<fid>\d+)[^"']*)["'][^>]*?>"""
    r"""(?P<text>.*?)</a>""",
    re.I | re.S,
)
_RCE_IMG = re.compile(
    r"""<img\b[^>]*?src\s*=\s*["'](?P<url>[^"']*?/files/(?P<fid>\d+)[^"']*)["'][^>]*?>""",
    re.I | re.S,
)
_ALT = re.compile(r"""\balt\s*=\s*["']([^"']*)["']""", re.I)
_TITLE = re.compile(r"""\btitle\s*=\s*["']([^"']*)["']""", re.I)
_VERIFIER = re.compile(r"[?&]verifier=([A-Za-z0-9._-]+)")


def _attr(tag_html: str, pattern: re.Pattern) -> str:
    found = pattern.search(tag_html)
    return htmllib.unescape(found.group(1)).strip() if found else ""


def _file_label(text: str, title: str, alt: str, file_id: str) -> str:
    """The filename a Canvas file link is actually pointing at.

    The rich editor often leaves the link body empty and puts the filename
    in the title attribute. A name with an extension wins, because that is
    what tells the extractor the file is source, a picture, or a document.
    """
    def clean(value: str) -> str:
        return unquote_plus(value or "").strip()

    text, title, alt = clean(text), clean(title), clean(alt)

    def has_ext(value: str) -> bool:
        return bool(Path(value).suffix)

    for candidate in (text, title, alt):
        if candidate and has_ext(candidate):
            return candidate
    return text or title or alt or f"file_{file_id}"


def rce_file_refs(raw: str | None, base_url: str = "",
                  canvas_hosts: list[str] | None = None) -> list[dict]:
    """Find Canvas files linked or embedded in a submission body.

    Returns dicts of {file_id, url, name, tag}. `url` is rewritten to the
    /download form with the verifier preserved, which is what actually returns
    bytes; the plain link returns Canvas's file preview page instead.

    Only https URLs on the configured Canvas host, `canvas_hosts`, or a known
    Canvas file CDN are kept. A body that points at `https://evil.example/files/1`
    is ignored, not downloaded onto the instructor's PC.
    """
    out: list[dict] = []
    seen: set[str] = set()
    candidates = [("a", m) for m in _RCE_LINK.finditer(raw or "")]
    candidates += [("img", m) for m in _RCE_IMG.finditer(raw or "")]

    for tag, match in candidates:
        fid = match.group("fid")
        if fid in seen:
            continue
        seen.add(fid)
        url = htmllib.unescape(match.group("url")).strip()
        parsed = urlparse(url)
        # Protocol-relative //host/files/1 is an off-host URL, not a site-root path.
        if parsed.netloc and not parsed.scheme:
            parsed = urlparse("https:" + url)
            url = parsed.geturl()

        opening = match.group(0).split(">", 1)[0]
        text = ""
        if tag == "a":
            text = re.sub(r"<[^>]+>", "", match.group("text"))
        name = _file_label(text, _attr(opening, _TITLE), _attr(opening, _ALT), fid)

        verifier = _VERIFIER.search(url)
        path = parsed.path or url.split("?")[0]
        stem = path.rstrip("/")
        stem = re.sub(r"/(preview|download)$", "", stem)
        if parsed.scheme and parsed.netloc:
            download = f"{parsed.scheme}://{parsed.netloc}{stem}/download?download_frd=1"
        else:
            download = stem + "/download?download_frd=1"
        if verifier:
            download += "&verifier=" + verifier.group(1)
        if download.startswith("/") and base_url:
            download = base_url.rstrip("/") + download

        if not file_url_allowed(download, base_url, canvas_hosts):
            continue

        out.append({"file_id": fid, "url": download, "name": name, "tag": tag})
    return out


# --------------------------------------------------------------------- DOCX
def docx_to_text(path: Path) -> str:
    """Read a .docx without python-docx so text boxes and shapes are included.

    python-docx walks only body paragraphs and tables; a lot of student work
    lives in text boxes, which makes documents look nearly empty. Pulling <w:t>
    from the raw XML in paragraph order catches everything.
    """
    with zipfile.ZipFile(path) as zf:
        names = set(zf.namelist())
        if "word/document.xml" not in names:
            raise ValueError("not a Word document (no word/document.xml)")
        xml = _member(zf, "word/document.xml")
        side = {n: _member(zf, n) for n in sorted(names)
                if re.fullmatch(r"word/(header|footer)\d*\.xml", n)}
        notes = {kind: _member(zf, f"word/{kind}notes.xml") for kind in ("foot", "end")
                 if f"word/{kind}notes.xml" in names}

    lines = _docx_lines(xml)
    for kind, body in notes.items():
        rows = []
        for attrs, inner in re.findall(rf"<w:{kind}note\b([^>]*)>(.*?)</w:{kind}note>",
                                       body, flags=re.S):
            # The separator line Word draws above the notes is stored as one.
            text = " ".join(_docx_lines(inner)).strip()
            ident = re.search(r'\bw:id="([^"]+)"', attrs)
            if text and "w:type=" not in attrs:
                rows.append(f"{_note_mark(kind, ident.group(1) if ident else '')} {text}")
        if rows:
            lines += ["", f"{kind.capitalize()}notes:", *rows]
    seen: list[str] = []
    for name, body in side.items():
        text = " ".join(_docx_lines(body)).strip()
        if text and text not in seen:
            seen.append(text)
            lines.append(f"[page {'header' if '/header' in name else 'footer'}] {text}")
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()


def _note_mark(kind: str, ident: str) -> str:
    return f"[{'note' if kind == 'foot' else 'endnote'} {ident}]"


_DOCX_RUN = re.compile(
    r"<(?:w|m):t(?:\s[^>]*)?(?<!/)>(?P<text>.*?)</(?:w|m):t>"
    r"|(?P<tab><w:tab\s*/>)|(?P<br><w:(?:br|cr)\b[^>]*/>)"
    r"|<w:(?P<kind>foot|end)noteReference\b[^>]*\bw:id=\"(?P<id>[^\"]+)\"[^>]*/>", re.S)


def _docx_lines(xml: str) -> list[str]:
    lines: list[str] = []
    for para in re.split(r"</w:p>", xml):
        bits = []
        for run in _DOCX_RUN.finditer(para):
            if run["text"] is not None:
                bits.append(htmllib.unescape(run["text"]))
            elif run["kind"]:
                bits.append(_note_mark(run["kind"], run["id"]))
            else:
                bits.append("\t" if run["tab"] else "\n")
        # Leading tabs stay: a pasted script needs them.
        line = "".join(bits).strip("\n").rstrip()
        if line.strip():
            # A table row in docx XML is a <w:tr> holding several <w:p>; marking
            # rows keeps grids legible once they are flattened to text.
            prefix = "| " if "<w:tc>" in para or "<w:tcPr" in para else ""
            lines.append(prefix + line)
    return lines


# ---------------------------------------------------------------------- PDF
class PdfLocked(RuntimeError):
    """A PDF that wants a password before it will open at all."""


def pdf_reader(path: Path):
    """A pypdf reader for any PDF that opens without a password.

    A PDF restricted against printing or copying opens for anyone, but is
    encrypted, and pypdf needs another library for the AES kind. PyMuPDF does
    not, so it hands over a plain copy, in memory.
    """
    try:
        from pypdf import PdfReader
        from pypdf.errors import DependencyError
    except ImportError:  # pragma: no cover
        raise RuntimeError("pypdf is not installed -- run: pip install pypdf") from None
    try:
        reader = PdfReader(str(path))
        if reader.is_encrypted and not reader.decrypt(""):
            raise PdfLocked("the PDF is password-protected")
        return reader
    except DependencyError:
        try:
            import pymupdf
        except ImportError:
            raise PdfLocked("the PDF is encrypted") from None
        with pymupdf.open(str(path)) as doc:
            if doc.needs_pass:
                raise PdfLocked("the PDF is password-protected") from None
            plain = doc.tobytes(encryption=pymupdf.PDF_ENCRYPT_NONE)
        return PdfReader(io.BytesIO(plain))


def pdf_to_text(path: Path) -> str:
    reader = pdf_reader(path)
    pages = [(page.extract_text() or "") for page in reader.pages]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(pages)).strip()


PDF_PAGES_MAX = 30


def pdf_page_images(path: Path, max_pages: int = PDF_PAGES_MAX,
                    pictured: bool = False) -> tuple[list[Path], int]:
    """(pages rendered as PNGs, how many more there were), for the grader to see.

    Every page of a scan, or with `pictured` only the pages that hold a picture
    of some size: a write-up exported to PDF has text and screenshots both.

    Needs PyMuPDF. When it is not installed, returns nothing and the caller
    keeps the 'no extractable text' note.
    """
    try:
        import pymupdf
    except ImportError:
        return [], 0
    out: list[Path] = []
    more = 0
    folder = path.parent / (path.name + "-pages")
    try:
        doc = pymupdf.open(str(path))
    except Exception:  # noqa: BLE001
        return [], 0
    try:
        for index, page in enumerate(doc):
            if pictured and not _has_picture(page):
                continue
            if len(out) >= max_pages:
                more += 1
                continue
            folder.mkdir(parents=True, exist_ok=True)
            pix = page.get_pixmap(dpi=110)
            target = folder / f"page-{index + 1}.png"
            pix.save(str(target))
            out.append(target)
    except Exception:  # noqa: BLE001
        return out, more
    finally:
        doc.close()
    return out, more


def _has_picture(page) -> bool:
    """A picture covering a twelfth of the page. A letterhead logo doesn't."""
    whole = abs(page.rect.width * page.rect.height) or 1
    for info in page.get_image_info():
        x0, y0, x1, y1 = info["bbox"]
        if abs((x1 - x0) * (y1 - y0)) >= whole / 12:
            return True
    return False


# -------------------------------------------------------------------- OOXML
_OFFICE_MEDIA = {
    ".docx": "word/media/",
    ".pptx": "ppt/media/",
    ".xlsx": "xl/media/",
    ".xlsm": "xl/media/",
}
_MEDIA_EXT = {".png", ".jpg", ".jpeg", ".jpe", ".jfif", ".gif", ".webp", ".bmp", ".tif", ".tiff"}


def _xml_texts(xml: str, tag: str) -> list[str]:
    return [htmllib.unescape(t).strip()
            for t in re.findall(rf"<{tag}(?:\s[^>]*)?>(.*?)</{tag}>", xml, flags=re.S)
            if t and t.strip()]


def pptx_to_text(path: Path) -> str:
    """Slide text in order, then speaker notes. Text boxes included."""
    lines: list[str] = []
    with zipfile.ZipFile(path) as zf:
        slides = [n for n in zf.namelist()
                  if re.fullmatch(r"ppt/slides/slide\d+\.xml", n)]
        slides.sort(key=lambda n: int(re.search(r"(\d+)", n).group(1)))
        for index, name in enumerate(slides, start=1):
            bits = _xml_texts(_member(zf, name), "a:t")
            if bits:
                lines.append(f"Slide {index}")
                lines.extend(bits)
        notes = [n for n in zf.namelist()
                 if re.fullmatch(r"ppt/notesSlides/notesSlide\d+\.xml", n)]
        notes.sort(key=lambda n: int(re.search(r"(\d+)", n).group(1)))
        for index, name in enumerate(notes, start=1):
            bits = _xml_texts(_member(zf, name), "a:t")
            # The first runs are usually the slide number placeholder.
            bits = [b for b in bits if b and not b.isdigit()]
            if bits:
                lines.append(f"Notes {index}")
                lines.extend(bits)
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()


def xlsx_to_text(path: Path, max_sheets: int = 8, max_rows: int = 250,
                 max_cols: int = 30, left_out: list[str] | None = None) -> str:
    """Cell text from an .xlsx, sheet by sheet. A formula follows its value.

    What the limits keep out is named in `left_out`.
    """
    missed = left_out if left_out is not None else []
    with zipfile.ZipFile(path) as zf:
        names = set(zf.namelist())
        shared: list[str] = []
        if "xl/sharedStrings.xml" in names:
            for item in re.finditer(r"<si\b[^>]*?(?:/>|>(.*?)</si>)",
                                    _plain_tags(_member(zf, "xl/sharedStrings.xml")), re.S):
                shared.append(_rich_text(item.group(1) or ""))
        sheets = _sheets(zf, names)
        blocks: list[str] = []
        for title, name in sheets[:max_sheets]:
            rows = _sheet_rows(_plain_tags(_member(zf, name)), shared, max_rows, max_cols,
                               missed, title)
            if rows:
                blocks.append(title + "\n" + "\n".join(rows))
        if len(sheets) > max_sheets:
            missed.append(f"{len(sheets) - max_sheets} more sheet(s): "
                          + ", ".join(t for t, _ in sheets[max_sheets:max_sheets + 5]))
    return "\n\n".join(blocks).strip()


def _plain_tags(xml: str) -> str:
    """Some programs write <x:row> where Excel writes <row>."""
    found = re.search(r'xmlns:(\w+)="http://(?:schemas\.openxmlformats\.org/spreadsheetml/2006/main'
                      r'|purl\.oclc\.org/ooxml/spreadsheetml/main)"', xml[:4000])
    return re.sub(rf"(</?){found.group(1)}:", r"\1", xml) if found else xml


def _rich_text(xml: str) -> str:
    """The runs of one cell, spaces kept, without the pronunciation guide."""
    xml = re.sub(r"<rPh\b.*?</rPh>", "", xml, flags=re.S)
    return htmllib.unescape("".join(re.findall(r"<t(?:\s[^>]*)?(?<!/)>(.*?)</t>", xml, flags=re.S)))


def _sheets(zf: zipfile.ZipFile, names: set[str]) -> list[tuple[str, str]]:
    """(tab name, file) in tab order. The files are numbered in the order the
    sheets were made, which isn't the order of the tabs."""
    files = sorted((n for n in names if re.fullmatch(r"xl/worksheets/sheet\d+\.xml", n)),
                   key=lambda n: int(re.search(r"(\d+)", n).group(1)))
    targets = {}
    if "xl/_rels/workbook.xml.rels" in names:
        for tag in re.findall(r"<Relationship\b[^>]*>", _member(zf, "xl/_rels/workbook.xml.rels")):
            ident, target = re.search(r'\bId="([^"]+)"', tag), re.search(r'\bTarget="([^"]+)"', tag)
            if ident and target:
                where = target.group(1)
                targets[ident.group(1)] = where.lstrip("/") if where.startswith("/") else "xl/" + where
    out = []
    if "xl/workbook.xml" in names:
        for tag in re.findall(r"<sheet\b[^>]*>", _plain_tags(_member(zf, "xl/workbook.xml"))):
            name = re.search(r'\bname="([^"]+)"', tag)
            ident = re.search(r'\b\w+:id="([^"]+)"', tag)
            where = targets.get(ident.group(1)) if ident else None
            if name and where in names and "worksheets/" in where:
                out.append((htmllib.unescape(name.group(1)), where))
        if not out:         # no list of which file is which tab: go by order
            titles = re.findall(r'<sheet\b[^>]*\bname="([^"]+)"',
                                _plain_tags(_member(zf, "xl/workbook.xml")))
            out = [(htmllib.unescape(title), n) for title, n in zip(titles, files)]
    listed = {where for _, where in out}
    return out + [(f"Sheet {i}", n) for i, n in enumerate(files, start=1) if n not in listed]


def _column(ref: str) -> int | None:
    """0 for A1, 27 for AB3."""
    found = re.match(r"[A-Z]+", ref or "")
    if not found:
        return None
    n = 0
    for ch in found.group(0):
        n = n * 26 + ord(ch) - 64
    return n - 1


def _cell_text(attrs: str, body: str, shared: list[str]) -> str:
    kind = re.search(r'\bt="([^"]+)"', attrs)
    raw = re.search(r"<v(?:\s[^>]*)?>(.*?)</v>", body, flags=re.S)
    if kind and kind.group(1) == "s" and raw:
        try:
            value = shared[int(raw.group(1))]
        except (ValueError, IndexError):
            value = raw.group(1)
    elif raw:
        value = htmllib.unescape(raw.group(1))
    else:
        value = _rich_text(body)
    value = " ".join(value.split())
    formula = re.search(r"<f\b([^>]*?)(?:/>|>(.*?)</f>)", body, flags=re.S)
    if formula:
        # Filled down, only the first cell carries the text.
        said = htmllib.unescape(formula.group(2) or "").strip()
        value = f"{value} (={said})" if said else f"{value} (=same formula, filled)"
    return value.strip()


def _sheet_rows(xml: str, shared: list[str], max_rows: int, max_cols: int,
                left_out: list[str], title: str) -> list[str]:
    rows: list[str] = []
    more_rows, wide = 0, False
    for chunk in re.finditer(r"<row\b[^>]*(?<!/)>(.*?)</row>", xml, flags=re.S):
        cells: dict[int, str] = {}
        at = -1
        # A blank cell with a border or a fill is <c .../>, with no closing tag.
        for attrs, body in re.findall(r"<c\b([^>]*?)(?:/>|>(.*?)</c>)", chunk.group(1), flags=re.S):
            ref = re.search(r'\br="([A-Z]+)', attrs)
            at = _column(ref.group(1)) if ref else at + 1
            value = _cell_text(attrs, body, shared) if body else ""
            if value and at < max_cols:
                cells[at] = value
            wide = wide or bool(value and at >= max_cols)
        if not cells:
            continue
        if len(rows) >= max_rows:
            more_rows += 1
            continue
        rows.append(" | ".join(cells.get(i, "") for i in range(max(cells) + 1)))
    if more_rows:
        rows.append("…")
        left_out.append(f"{more_rows} more row(s) of the sheet {title}")
    if wide:
        left_out.append(f"the columns past {max_cols} of the sheet {title}")
    return rows


OFFICE_PICTURES_MAX = 40


def embedded_images(path: Path, max_images: int = OFFICE_PICTURES_MAX) -> tuple[list[Path], list[str]]:
    """(screenshots pasted into a Word, PowerPoint or Excel file, and what
    could not be taken out). One bad picture costs only itself."""
    prefix = _OFFICE_MEDIA.get(path.suffix.lower())
    if not prefix:
        return [], []
    out: list[Path] = []
    small: list[Path] = []
    missed: list[str] = []
    # The whole name: report.docx and report.xlsx are two files.
    folder = path.parent / (path.name + "-media")
    try:
        zf = zipfile.ZipFile(path)
    except (OSError, zipfile.BadZipFile):
        return [], []
    more = 0
    with zf:
        members = [n for n in zf.namelist()
                   if n.startswith(prefix) and Path(n).suffix.lower() in _MEDIA_EXT]
        for name in members:
            info = zf.getinfo(name)
            leaf = Path(name).name
            if info.file_size > MAX_MEMBER_BYTES:
                missed.append(f"{leaf}, a picture of {info.file_size / 1e6:.0f} MB")
                continue
            if len(out) + len(small) >= max_images:
                more += 1
                continue
            try:
                raw = zf.read(name)
                # Bullets and rules are stored as pictures too. Pixel art is
                # just as few bytes, so the size in pixels decides.
                tiny = info.file_size < 4096
                if tiny and not _worth_seeing(raw):
                    continue
                target = _vision_copy(folder / leaf, raw)
            except Exception as exc:  # noqa: BLE001
                missed.append(f"{leaf}, a picture that could not be read ({type(exc).__name__})")
                continue
            if target:
                (small if tiny else out).append(target)
            else:
                missed.append(f"{leaf}, a picture that could not be converted")
    if more:
        missed.append(f"{more} more picture(s)")
    return out + small, missed


def _worth_seeing(raw: bytes) -> bool:
    import io
    try:
        from PIL import Image
        with Image.open(io.BytesIO(raw), formats=PICTURE_FORMATS) as im:
            return min(im.size) >= 16
    except Exception:  # noqa: BLE001
        return False


def _vision_copy(dest: Path, raw: bytes) -> Path | None:
    """Write image bytes as a PNG or JPEG Claude can read."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    ext = dest.suffix.lower()
    if ext in VISION_EXT and ext not in {".bmp", ".tif", ".tiff", ".heic"}:
        dest.write_bytes(raw)
        return dest
    try:
        import io
        from PIL import Image
        kinds = PICTURE_FORMATS
        if ext == ".heic":
            # Pillow reads an iPhone photo only with this, where it is installed.
            try:
                import pillow_heif
                pillow_heif.register_heif_opener()
                kinds += ("HEIF",)
            except ImportError:
                return None
        with Image.open(io.BytesIO(raw), formats=kinds) as im:
            target = dest.with_suffix(".png")
            im.convert("RGB").save(target, "PNG")
        return target
    except Exception:  # noqa: BLE001
        return None


def _prepare_image(path: Path) -> Path:
    """PNG/JPEG stay as they are. BMP, TIFF and HEIC become a PNG beside them."""
    if path.suffix.lower() in VISION_EXT:
        return path
    target = path.with_name(path.stem + "-vision.png")
    try:
        # Made once. A record read again on every page load would otherwise
        # convert the same phone photo every time.
        if target.is_file() and target.stat().st_mtime_ns >= path.stat().st_mtime_ns:
            return target
        # By its own kind: handed the .png name, _vision_copy takes the bytes
        # for a PNG and writes them out unconverted.
        prepared = _vision_copy(target.with_suffix(path.suffix), path.read_bytes())
        return prepared or path
    except OSError:
        return path


def _code_lang(path: Path, label: str) -> str:
    for candidate in (path.suffix.lower(), Path(label).suffix.lower()):
        if candidate in CODE_EXT:
            return candidate.lstrip(".")
    return ""


def _decoded(raw: bytes) -> str:
    """Notepad's "Unicode" and PowerShell's output are UTF-16. Read as UTF-8
    they come out with a null after every letter."""
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        return raw.decode("utf-16", errors="replace")
    head = raw[:2000]
    if len(head) >= 4 and head[1::2].count(0) > len(head) * 0.4:
        return raw.decode("utf-16-le", errors="replace")
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        return raw.decode("cp1252", errors="replace")


def _plain_text(path: Path, limit: int = 1_000_000) -> str | None:
    """The file's text when it is plain text and the name did not say so.

    A Canvas file link with an empty body is saved under the file id, with
    no extension. Source in that file is still text. A binary file has a
    zero byte or a block of control characters and is left for the note
    that names the missing extractor.
    """
    try:
        size = path.stat().st_size
    except OSError:
        return None
    if size <= 0 or size > limit:
        return None
    raw = path.read_bytes()
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        return _decoded(raw).strip() or None
    sample = raw[:8192]
    if b"\x00" in sample:
        return None
    bad = sum(1 for byte in sample if byte < 9 or 13 < byte < 32)
    if sample and bad > len(sample) * 0.10:
        return None
    text = _decoded(raw).strip()
    return text or None


# --------------------------------------------------------------------- file
ZIP_DOCUMENT_EXT = (".docx", ".pptx", ".xlsx", ".xlsm")
_TRANSIENT = ("BadZipFile", "EOFError", "PermissionError", "OSError")


def extract_file(path: Path, label: str | None = None) -> Extracted:
    """One file to text, with one retry for a document that was not ready.

    A Word file read while something else was still writing it (another sync,
    a cloud-sync client, an antivirus scan holding it) comes back "not a zip
    file" and stays that way in the record, and the student is graded from
    whatever else was in the submission. Waiting a second and reading again
    settles that case; a file that is truly broken fails twice and is reported
    as before.
    """
    first = _extract_file_once(path, label)
    if (first.kind == "error" and path.suffix.lower() in ZIP_DOCUMENT_EXT
            and first.note.split(":")[0] in _TRANSIENT):
        time.sleep(1.0)
        second = _extract_file_once(path, label)
        if second.kind != "error":
            return second
        second.note = second.note + " (read twice, one second apart)"
        return second
    return first


_ZIP_KIND = (("word/", ".docx"), ("ppt/", ".pptx"), ("xl/", ".xlsx"))


def sniff_ext(path: Path) -> str:
    """What a file is from its first bytes, for a file saved with no name.

    A picture pasted into the Canvas text box from a phone comes down with an
    empty title, so it is saved as file_<id> with no extension. Read by name it
    was "no text extractor", and the student was graded as if they had sent
    nothing. The bytes say what it is.
    """
    try:
        with open(path, "rb") as fh:
            head = fh.read(32)
    except OSError:
        return ""
    if head.startswith(b"\xff\xd8\xff"):
        return ".jpg"
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return ".png"
    if head[:6] in (b"GIF87a", b"GIF89a"):
        return ".gif"
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return ".webp"
    if head.startswith(b"%PDF"):
        return ".pdf"
    if head[4:8] == b"ftyp":
        brand = head[8:12]
        if brand in (b"heic", b"heix", b"mif1", b"msf1", b"heim", b"heis"):
            return ".heic"
        return ".mov" if brand == b"qt  " else ".mp4"
    if head.startswith(b"PK\x03\x04"):
        try:
            with zipfile.ZipFile(path) as zf:
                names = zf.namelist()
        except (zipfile.BadZipFile, OSError):
            return ""
        for prefix, ext in _ZIP_KIND:
            if any(n.startswith(prefix) for n in names):
                return ext
        return ".zip"
    return ""


def _extract_file_once(path: Path, label: str | None = None) -> Extracted:
    label = label or path.name
    ext = path.suffix.lower() or sniff_ext(path)
    try:
        if ext in IMAGE_EXT:
            ready = _prepare_image(path)
            return Extracted(label, kind="image", path=str(ready),
                             note="image — graded from the picture")
        if ext in VIDEO_EXT:
            playable = ext in VIDEO_PLAYABLE
            return Extracted(
                label, kind="video", path=str(path),
                note=("video -- plays here; grading reads it as a transcript and "
                      "still frames, unless video_grading is false" if playable else
                      f"video ({ext}) -- most browsers cannot play this one; "
                      "download it or open it in SpeedGrader"),
                data={"ext": ext, "playable": playable,
                      "bytes": path.stat().st_size if path.is_file() else 0},
            )
        if ext == ".docx":
            return Extracted(label, text=docx_to_text(path), path=str(path))
        if ext == ".pptx":
            return Extracted(label, text=pptx_to_text(path), path=str(path))
        if ext in (".xlsx", ".xlsm"):
            missed: list[str] = []
            text = xlsx_to_text(path, left_out=missed)
            return Extracted(label, text=text, path=str(path),
                             data={"missed": missed} if missed else {})
        if ext == ".pdf":
            text = pdf_to_text(path)
            if len(text.split()) < 5:
                pages, more = pdf_page_images(path)
                if pages:
                    return Extracted(label, text=text, kind="text", path=str(path),
                                     note="scanned PDF — pages are graded as images",
                                     data=_pages_data(pages, more, "page of a scanned PDF"))
                return Extracted(label, text=text, kind="binary", path=str(path),
                                 note="PDF has no extractable text — likely a scan. "
                                      "Install PyMuPDF (pip install pymupdf) so those "
                                      "pages can be graded as images.")
            pages, more = pdf_page_images(path, pictured=True)
            return Extracted(label, text=text, path=str(path),
                             data=_pages_data(pages, more, "page of the PDF with a picture on it")
                             if pages else {})
        if ext in TEXT_EXT or ext in CODE_EXT:
            body = _decoded(path.read_bytes()).strip()
            if ext == ".rtf":
                body = re.sub(r"\\'[0-9a-fA-F]{2}", " ", body)
                body = re.sub(r"\\[a-zA-Z]+-?\d* ?", " ", body)
                body = body.replace("{", " ").replace("}", " ")
                body = re.sub(r"[ \t]+", " ", body)
                body = re.sub(r"\n{3,}", "\n\n", body).strip()
            if ext in CODE_EXT:
                lang = ext.lstrip(".")
                body = "```" + lang + "\n" + body + "\n```"
            return Extracted(label, text=body, path=str(path))
        if ext in ARCHIVE_EXT:
            return Extracted(label, kind="binary", path=str(path),
                             note="archive, not expanded yet")
        if ext in (".blend", ".blend1"):
            return Extracted(label, kind="binary", path=str(path),
                             note="Blender file, not analyzed yet - run the Blender pass")
        if ext in MODEL_EXT:
            return Extracted(label, kind="binary", path=str(path),
                             note="3D model — open it yourself; Claude can't see it")
        if ext == ".doc":
            return Extracted(label, kind="binary", path=str(path),
                             note="legacy .doc — ask the student to resubmit as .docx or PDF")
        if ext in (".xls", ".ppt"):
            return Extracted(label, kind="binary", path=str(path),
                             note=f"legacy {ext} — ask the student to resubmit as "
                                  f"{'.xlsx' if ext == '.xls' else '.pptx'}")
        plain = _plain_text(path)
        if plain is not None:
            lang = _code_lang(path, label)
            if lang:
                plain = "```" + lang + "\n" + plain + "\n```"
            return Extracted(label, text=plain, path=str(path))
        return Extracted(label, kind="binary", path=str(path),
                         note=f"no text extractor for {ext or 'this file type'}")
    except Exception as exc:  # noqa: BLE001 - report, never crash a batch
        return Extracted(label, kind="error", path=str(path), note=f"{type(exc).__name__}: {exc}")


def _pages_data(pages: list[Path], more: int, what: str) -> dict:
    return {"pages": [str(p) for p in pages], "page_note": what,
            **({"missed": [f"{more} more page(s)"]} if more else {})}


# --------------------------------------------------------------------- zip
ARCHIVE_EXT = {".zip"}

# Build output, package caches and OS cruft. A zipped Unity project is mostly
# this, and pulling it in would bury the three scripts that get graded.
SKIP_DIRS = {
    "__macosx", ".git", ".svn", ".vs", ".idea", ".vscode",
    "node_modules", "__pycache__", ".gradle",
}
# These are cruft in a Unity or Visual Studio project and plain words anywhere
# else: a student's own folder can be called "build" or "library".
PROJECT_DIRS = {"library", "temp", "obj", "bin", "build", "logs", "usersettings", "packages"}
_PROJECT = re.compile(r"(^|/)projectsettings/|\.(meta|csproj|sln|uproject|vcxproj|gradle)$", re.I)
SKIP_NAMES = {".ds_store", "thumbs.db", "desktop.ini"}
SKIP_EXT = {".meta", ".pyc", ".pyo", ".pdb", ".dll", ".exe", ".so", ".dylib",
            ".lib", ".cache", ".tmp"}


def _zip_member_wanted(name: str, project: bool = False) -> bool:
    parts = [p.lower() for p in name.replace("\\", "/").split("/") if p]
    if not parts or name.endswith("/"):
        return False
    skip = SKIP_DIRS | PROJECT_DIRS if project else SKIP_DIRS
    if any(p in skip for p in parts[:-1]):
        return False
    leaf = parts[-1]
    if leaf in SKIP_NAMES or leaf.startswith("._"):
        return False
    return Path(leaf).suffix.lower() not in SKIP_EXT


def expand_archive(archive: Path, dest_dir: Path, prefix: str = "",
                   max_files: int = 120, max_bytes: int = 150_000_000,
                   max_ratio: int = 200,
                   left_out: list[str] | None = None) -> list[tuple[Path, str]]:
    """Unpack a .zip into dest_dir, flat, returning (path, label) pairs.

    Files land flat because the app serves attachments from one directory by
    basename; the original relative path is kept as the label so
    "Scripts/Mover.cs" still reads correctly.

    Refuses path traversal, caps the number of files and the total uncompressed
    size, and rejects an implausible compression ratio so a zip bomb cannot fill
    the disk. A file that could not come out is named in `left_out`.
    """
    missed = left_out if left_out is not None else []
    out: list[tuple[Path, str]] = []
    dest_dir.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(archive) as zf:
        names = [i.filename.replace("\\", "/") for i in zf.infolist()]
        project = any(_PROJECT.search(n) for n in names)
        # Blender keeps the last save beside the file as scene.blend1.
        backups = {n + "1" for n in names if n.lower().endswith(".blend")}
        infos = [i for i in zf.infolist() if _zip_member_wanted(i.filename, project)
                 and i.filename.replace("\\", "/") not in backups]
        total = sum(i.file_size for i in infos)
        packed = max(1, sum(i.compress_size for i in infos))
        if total > max_bytes:
            raise ValueError(f"archive expands to {total/1e6:.0f} MB, over the "
                             f"{max_bytes/1e6:.0f} MB limit")
        if total / packed > max_ratio:
            raise ValueError(f"archive compression ratio {total/packed:.0f}x looks "
                             "like a zip bomb")

        if len(infos) > max_files:
            missed.append(f"{len(infos) - max_files} more file(s), past the first {max_files}")
        taken: set[str] = set()
        for info in infos[:max_files]:
            rel = info.filename.replace("\\", "/").lstrip("/")
            # Zip slip: a member named ../../x would otherwise escape dest_dir.
            if ".." in Path(rel).parts:
                continue
            if info.flag_bits & 1:
                missed.append(f"{rel}, which is password protected")
                continue
            # Short enough for Windows to open inside a deep course folder.
            flat = prefix + re.sub(r"[^A-Za-z0-9._-]", "_", rel)[-60:]
            if flat.lower() in taken:
                # "a b.txt" and "a_b.txt", or two names in another alphabet.
                flat = f"{prefix}{zlib.crc32(rel.encode('utf-8')):08x}_{flat[len(prefix):]}"
            taken.add(flat.lower())
            target = dest_dir / flat
            try:
                with zf.open(info) as src, open(target, "wb") as dst:
                    shutil.copyfileobj(src, dst, 64 * 1024)
            except Exception as exc:  # noqa: BLE001 - one bad member must not kill the zip
                missed.append(f"{rel}, which could not be unpacked ({type(exc).__name__})")
                target.unlink(missing_ok=True)
                continue
            out.append((target, rel))
    return out


def _tall_slices(path: Path, limit: int = 8) -> list[Path]:
    """A full-page screenshot as pieces. Whole, it is refused past 8,000 px and
    shrunk to a strip nobody can read well before that."""
    try:
        from PIL import Image
        with Image.open(path, formats=PICTURE_FORMATS) as im:
            w, h = im.size
            if h < 4000 or h < 3 * w:
                return []
            step = max(int(w * 1.4), -(-h // limit))
            out = []
            for n, top in enumerate(range(0, h, step), start=1):
                target = path.with_name(f"{path.stem}-part{n}.png")
                if not target.is_file() or target.stat().st_mtime_ns < path.stat().st_mtime_ns:
                    im.crop((0, top, w, min(h, top + step))).convert("RGB").save(target, "PNG")
                out.append(target)
            return out
    except Exception:  # noqa: BLE001
        return []


def unpack_file(path: Path, label: str | None = None) -> list[Extracted]:
    """The file itself, plus screenshots pasted inside it or scanned PDF pages."""
    main = extract_file(path, label)
    label = main.label
    pages = list((main.data or {}).get("pages") or [])
    missed = list((main.data or {}).get("missed") or [])
    parts: list[Extracted] = []
    if pages:
        if (main.text or "").strip():
            parts.append(main)
        for index, page in enumerate(pages, start=1):
            number = re.search(r"page-(\d+)$", Path(page).stem)
            parts.append(Extracted(f"{label} page {number.group(1) if number else index}",
                                   kind="image", path=page,
                                   note=main.data.get("page_note") or "page of a scanned PDF"))
    else:
        parts.append(main)
    if main.kind == "image":
        slices = _tall_slices(Path(main.path))
        if slices:
            return [Extracted(f"{label} (part {n} of {len(slices)}, top to bottom)", kind="image",
                              path=str(p), note="a tall screenshot, cut so it can be read")
                    for n, p in enumerate(slices, start=1)]
    else:
        images, lost = embedded_images(path)
        missed += lost
        for image in images:
            parts.append(Extracted(f"{label} — {image.name}", kind="image", path=str(image),
                                   note="image inside the submitted file"))
    parts += [left_out_part(f"In {label}: {what}") for what in missed]
    return parts


def extract_submission(body_html: str | None, files: list[Path],
                       labels: dict[str, str] | None = None) -> Submission:
    sub = Submission()
    labels = labels or {}
    body = html_to_text(body_html)
    if body:
        sub.add(Extracted("Canvas text entry", text=body))
    here = {str(p).lower() for p in files}
    for path in files:
        if path.suffix.lower() == ".blend1" and str(path)[:-1].lower() in here:
            continue        # Blender's own backup of the file beside it
        try:
            parts = unpack_file(path, labels.get(str(path)))
        except Exception as exc:  # noqa: BLE001 - one file must not stop the class
            parts = [Extracted(labels.get(str(path)) or path.name, kind="error",
                               path=str(path), note=f"{type(exc).__name__}: {exc}")]
        for part in parts:
            sub.add(part)

    # Only warn about images pasted into the editor if we did not manage to pull
    # them down. When the caller harvested them there are real image parts and
    # the note would send the instructor to SpeedGrader for nothing.
    inline = count_inline_images(body_html)
    if inline and not sub.images and len(body.split()) < 25:
        sub.add(Extracted(
            f"{inline} inline image(s)", kind="binary",
            note=("student pasted images directly into the Canvas text box and they "
                  "could not be downloaded; read them in SpeedGrader"),
        ))
    elif linked := _pictures_from_elsewhere(body_html):
        sub.add(left_out_part(f"{linked} picture(s) in the text entry that "
                              "are not Canvas files"))
    return sub


def _pictures_from_elsewhere(raw: str | None) -> int:
    """Pictures pasted by address. A Canvas file is downloaded, and a Canvas
    equation carries its own LaTeX."""
    return sum(1 for tag in re.findall(r"<img\b[^>]*>", raw or "", flags=re.I)
               if "/files/" not in tag and "equation" not in tag.lower())


_IMG = re.compile(r"<img\b[^>]*?\bsrc=\"([^\"]*)\"[^>]*>", re.I)
_FILE_ID = re.compile(r"/files/(\d+)")

# Canvas Studio and the older media recorder keep the recording in Canvas. The
# submission carries a link to it, never an attachment, so there is nothing to
# download and nothing to read: it came through as an empty submission.
STUDIO_HOST = "instructuremedia.com"
LINKED_KIND = "linked"


def linked_media_part(sub) -> dict | None:
    """A part for work that lives in Canvas, not in a file: a Canvas Studio or
    media recording, or something turned in through another outside tool."""
    if not isinstance(sub, dict) or sub.get("attachments"):
        return None
    if not (sub.get("submitted_at") or sub.get("attempt")):
        return None
    kind = sub.get("submission_type")
    if kind == "media_recording" or sub.get("media_comment"):
        label, video = "Canvas media recording", True
    elif kind == "basic_lti_launch":
        url = str(sub.get("external_tool_url") or sub.get("url") or "")
        host = (urlparse(url).hostname or "").lower()
        if host == STUDIO_HOST or host.endswith("." + STUDIO_HOST):
            label, video = "Canvas Studio recording", True
        else:
            label, video = "Work turned in through an outside tool", False
    else:
        return None
    note = ("recorded in Canvas, so it stays there and is not downloaded. "
            "Watch it in SpeedGrader and grade it yourself" if video else
            "it stays in that tool, so there is no file here. "
            "Open it in SpeedGrader and grade it yourself")
    return {"label": label, "kind": LINKED_KIND, "note": note, "words": 0,
            "text": "", "path": None, "data": {"video": video}}


NAMELESS_NOTE = "no text extractor for this file type"
INLINE_NOTE = "student pasted images directly into the Canvas text box"


def reread_nameless(extracted: dict | None) -> dict:
    """Read again, by their bytes, files an earlier sync gave up on because
    they had no name. Their parts, images, videos and text are put right, and
    the "pasted images could not be downloaded" note goes once a picture is
    found. Nothing is fetched; the entries passed in are not modified."""
    if not extracted:
        return extracted or {}
    out = None
    for uid, info in extracted.items():
        if not isinstance(info, dict):
            continue
        parts = list(info.get("parts") or [])
        fixed = []
        for i, part in enumerate(parts):
            if not (isinstance(part, dict) and part.get("kind") == "binary"
                    and part.get("note") == NAMELESS_NOTE and part.get("path")):
                continue
            path = Path(part["path"])
            if path.suffix or not path.is_file() or not sniff_ext(path):
                continue
            new = extract_file(path, part.get("label"))
            if new.kind in ("binary", "error"):
                continue
            parts[i] = {"label": new.label, "kind": new.kind, "note": new.note,
                        "words": new.words, "text": new.text, "path": new.path,
                        "data": new.data}
            fixed.append(new)
        if not fixed:
            continue
        info = dict(info)
        if any(p.kind == "image" for p in fixed):
            parts = [p for p in parts if not (isinstance(p, dict) and p.get("kind") == "binary"
                                              and str(p.get("note") or "").startswith(INLINE_NOTE))]
        labels = {p.label for p in fixed}
        info["parts"] = parts
        info["unreadable"] = [u for u in info.get("unreadable") or []
                              if u not in labels and not str(u).endswith("inline image(s)")]
        info["images"] = [*(info.get("images") or []),
                          *(p.path for p in fixed if p.kind == "image")]
        info["videos"] = [*(info.get("videos") or []),
                          *(p.label for p in fixed if p.kind == "video")]
        added = "\n\n".join(f"--- {p.label} ---\n{p.text}" for p in fixed if p.text.strip())
        if added:
            def joined(before):
                return "\n\n".join(t for t in [(before or "").strip(), added] if t)
            info["text"] = joined(info.get("text"))
            # body_text is what the grader sends when a sync recorded it.
            if info.get("body_text") is not None:
                info["body_text"] = joined(info["body_text"])
            info["words"] = len(info["text"].split())
        out = out if out is not None else dict(extracted)
        out[uid] = info
    return out if out is not None else extracted


def with_linked_media(extracted: dict | None, submissions: list | None) -> dict:
    """Entries turned in as a Canvas recording get a part that says so, and the
    recording is listed with the videos so grading leaves it to the instructor.
    A sync from before this was understood picks it up here without another
    sync. The entries passed in are not modified."""
    if not extracted:
        return extracted or {}
    found: dict[str, dict] = {}
    for sub in submissions or []:
        part = linked_media_part(sub)
        if part and sub.get("user_id") is not None:
            found[str(sub["user_id"])] = part
    if not found:
        return extracted
    out = dict(extracted)
    for uid, part in found.items():
        info = out.get(uid)
        if not isinstance(info, dict) or info.get("status") == "unsubmitted":
            continue
        if any(isinstance(p, dict) and p.get("kind") == LINKED_KIND
               for p in info.get("parts") or []):
            continue
        info = dict(info)
        info["parts"] = [*(info.get("parts") or []), part]
        if part["data"]["video"]:
            info["videos"] = [*(info.get("videos") or []), part["label"]]
        out[uid] = info
    return out


def present_text_entries(extracted: dict | None, submissions: list | None,
                         files_dir: Path, course_id, assignment_id,
                         base_url: str = "") -> dict:
    """Give each Canvas text entry the HTML the student actually wrote.

    Grading still reads the flat text. The work pane should not: a table in
    the editor is a table, not a line of pipes. The HTML is cleaned first.
    Pictures already downloaded out of that entry are pointed at the local
    file so they sit where the student put them. The stored extract is not
    modified.
    """
    extracted = reread_nameless(with_linked_media(extracted, submissions))
    bodies: dict[str, str] = {}
    for sub in submissions or []:
        if isinstance(sub, dict) and sub.get("user_id") is not None:
            bodies[str(sub["user_id"])] = sub.get("body") or ""
    if not bodies or not extracted:
        return extracted or {}
    out: dict = {}
    for uid, info in extracted.items():
        raw = bodies.get(str(uid)) or ""
        if not raw.strip() or not isinstance(info, dict):
            out[uid] = info
            continue
        html = _entry_html(raw, str(uid), files_dir, course_id, assignment_id, base_url)
        if not html:
            out[uid] = info
            continue
        info = dict(info)
        parts = []
        placed = False
        for part in info.get("parts") or []:
            if (not placed and isinstance(part, dict)
                    and part.get("label") == "Canvas text entry"):
                part = dict(part)
                part["html"] = html
                placed = True
            parts.append(part)
        if placed:
            info["parts"] = parts
        out[uid] = info
    return out


def _local_rce(files_dir: Path, uid: str, file_id: str) -> Path | None:
    """The picture in the student's folder, or flat from an older sync."""
    if not files_dir.is_dir():
        return None
    from .folders import find
    home = find(files_dir, uid)
    matches = sorted(home.glob(f"rce{file_id}_*")) if home else []
    matches = matches or sorted(files_dir.glob(f"{uid}_rce{file_id}_*"))
    return matches[0] if matches else None


def _entry_html(raw: str, uid: str, files_dir: Path, course_id, assignment_id,
                base_url: str) -> str:
    html = clean_html(raw, base_url)
    if not html:
        return ""

    def replace(match: re.Match) -> str:
        src = match.group(1)
        found = _FILE_ID.search(src)
        if not found:
            return ""
        local = _local_rce(files_dir, uid, found.group(1))
        if local is None:
            return ""
        url = (f"/api/a/{course_id}/{assignment_id}/file?name="
               + quote(local.relative_to(files_dir).as_posix()))
        return re.sub(r"\bsrc=\"[^\"]*\"", f'src="{url}"', match.group(0), count=1)

    return _IMG.sub(replace, html).strip()
