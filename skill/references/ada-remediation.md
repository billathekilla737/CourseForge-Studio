# ADA remediation playbook (Anthology Ally)

How to take an existing Canvas course's accessibility score up — learned end-to-end on MGCCC
courses (Ally scanner). Use this when an instructor says "make my course ADA compliant", "fix my
Ally score", or hands you an Ally issue export (CSV: Title, Type, Issue). Pair with
`style-guide.md` (the component library + the two looks).

## The scanner
MGCCC uses **Anthology Ally**, which gives a course a 0–100% score. It scans **HTML** (pages,
assignments, quiz/discussion bodies, the syllabus) **and documents** (PPTX, PDF, DOCX). Each issue
lowers the score by severity. "Potential …" issues are **advisory** (instructor can review/mark
resolved) but still pull the number down until cleared.

## What Ally flags, and how to clear each (HTML)
| Ally issue string | Real cause | Fix |
|---|---|---|
| Insufficient text color contrast | text < 4.5:1 on its background; also `rgba()` fills it can't composite | use the tested palette (all ≥4.5:1); solid backgrounds, never `rgba` |
| **Potential use of color alone** | (a) **any `background:` fill** — even neutral gray; (b) chromatic **non-heading** body text; (c) links distinguished by color only | remove fills, default-black body text, underline links. **Navy headings + borders of any color are EXEMPT.** |
| Headings may be missing / Styles instead of semantic markup / Page contains skipped headings | bold/large text faking a heading; no real `<h2>/<h3>`; level jumps | one real `<h2>` (title) then `<h3>` sections, no skipped levels; sub-labels = bold `<div><strong>` |
| Alternative text uses filename / image missing alt | `alt="img123.png"` or no `alt` | descriptive `alt` (see below); decorative → `alt=""` |
| **Alternative text is too lengthy** | alt is a paragraph | keep alt **concise (≤ ~110 chars)** — one short phrase, not a transcript |
| Table does not include header rows / missing scope | data table without `<th scope>` | real data table → add `<th scope="col">`/`<th scope="row">`; layout table → label/value rows |
| Link does not contain text | empty/icon-only `<a>` | put descriptive text inside the link |
| Linked or embedded external content… | a linked PDF / publisher site / embedded video | **manual** — about the external resource, not your HTML; surface to instructor |

## "Styles might be used instead of semantic markup" — triage before you fix

This is the most commonly **mis-fixed** Ally check. The message suggests headings
("Consider using proper headings (`<h1>`-`<h6>`)"), so the tempting move is to promote every
flagged block to a heading. That is wrong most of the time and can make a page worse.

**What actually trips it:** a paragraph whose *entire* content is one emphasis element —
`<p><strong>...</strong></p>` or `<p><em>...</em></p>`. Length is irrelevant. Verified
firing on all three of these:

```html
<p><strong>You Do It 1<br></strong></p>                        <!-- 11 chars -->
<p><strong>Access your full e-book from MindTap ...</strong></p><!-- 94 chars -->
<p><strong>&nbsp;&nbsp;...&nbsp; public new string ToString()</strong></p>
```

Bolding a **word or phrase inside** a sentence is fine — Ally's own text says so. The flag
is for bolding the whole block.

**Triage each hit into one of three fixes.** One real course had ~70 wholly-bold paragraphs
and only ~16 wanted a heading:

| What the text actually is | Fix | Why not a heading |
|---|---|---|
| Short structural label — `You Do It 1`, `Instructions:`, `HINTS:`, `SAMPLE:` | promote to a real `<h3>` | — this IS the heading case |
| An instruction or note sentence, often 90-500+ chars | **drop the blanket `<strong>`**, keep the paragraph and wording | a sentence-length heading misrepresents the outline and still reads wrong to a screen-reader user navigating by headings |
| Code faked with bold + `&nbsp;` indentation | convert the whole run to **one** code block | code as a heading is nonsense, and the `&nbsp;` indent is unreadable either way |

**Use an allowlist of label texts, never a length rule.** Deciding by length misfires: a
27-char `*Updated: February 7, 2025*` is not a heading, a 16-char `I will go first:` in a
discussion is not structure, and `public new string ToString()` is code. List the labels you
mean and touch only those.

**Check the heading level before promoting.** Canvas renders the page/assignment title as
the only `<h1>`, so bodies carry one `<h2>` hero and `<h3>` sections. Promote to `<h3>` only
if an `<h2>` already exists — otherwise you clear this flag and immediately raise
*"Page contains skipped headings"* instead. Count first.

**Converting faked code:** turn `&nbsp;` runs back into real spaces inside a
`white-space: pre-wrap` block so the indentation survives, re-escape `< > &`, and collapse
the whole run of paragraphs into a single block. On a **clean-look** page drop the
`background: #F5F5F5` from the code-block component — a fill would trade this flag for the
*"use of color"* advisory.

Gate every rewrite on the **visible text being byte-identical** before and after; these
fixes are pure markup changes and should never alter a word.

`a11y bold-structure` does the triage. It reports and classifies by default, and writes
only with `--apply`.

## Two looks and the score trade-off (decide up front)
- **RICH** (filled navy bands, colored callouts) looks best but raises Ally's *advisory* "use of color"
  on **every filled element** — roughly **~12 per page**. Across a 20-page course that's hundreds of
  advisory flags; you will **not** reach a high score with filled bands.
- **CLEAN** (no `background:` fills; color only in **navy headings + borders**; default-black body;
  underlined links) scores **0** on use-of-color.
- **For a target like ≥90%, use CLEAN.** Confirm the trade with the instructor; many like the filled
  look until they see it caps the score. Both looks must still pass the *hard* checks above.

## Generating alt text (you can usually SEE the images)
- An `<img src>` whose URL contains the **course's own id** and a **`?verifier=<hash>`** token is
  downloadable: `curl -s -o tmp.png -L "<src, &amp; → &>"`, then read the PNG and describe it.
- An image hosted in a **different** course (a publisher/master id) usually returns **HTTP 403** —
  can't view; write alt from the surrounding text.
- **Concise** always (≤ ~110 chars). Decorative → `alt=""`.
- **Many-image gallery pages** (a deck rendered as 40–80 slide images): viewing every one is too slow;
  use **positional alt** ("Access Chapter 1 — slide graphic 5") — it clears the filename/missing flag
  fast and losslessly. Note to the instructor it's positional, not described.

## Remediating an existing course (use the verbs, don't improvise)

1. **Dump** with `a11y dump --course ID`. It downloads every body Ally scans (pages,
   assignment descriptions, discussion messages, quiz descriptions, the syllabus) and strips
   the theme tags Canvas adds. The assignment entry behind a quiz or a discussion is skipped,
   because the real body is on the quiz or the topic.
2. **Restyle** with `a11y restyle --course ID --look clean`. It only touches styling, wraps
   bodies that have no structure, and encodes non-ASCII characters. `clean` is the default and
   uses NO background fills, so Ally raises about zero "use of color" advisories. `hybrid` and
   `rich` look more designed and bring those back, 2 to 7 a page, so use them when the
   instructor would rather have the look and mark the advisories reviewed.
   `a11y scan --course ID` lists the hard problems (alt, headings, tables, links).
   **Image alt text still needs eyes on it.** View course-hosted images (see above) and fix the
   alt before you verify.
3. **Verify** with `a11y verify --course ID`. It proves, per item, that the visible text and
   the links are the same, the headings survived, nothing is dark on navy, and the source is
   plain ASCII. An item that fails is left out of the push.
4. **Push** with `a11y push --course ID`, a dry run until you add `--apply`. It replaces bodies
   in place and never changes modules, titles or publish state, then reads every item back.
5. Have the instructor **re-scan in Ally**; advisory "use of color" items from fills are reviewed +
   marked resolved there (decorative navy).

## Operational gotchas (do not relearn)
- **Inherited `<span style="border: 1px solid #d7dce3">` emphasis boxes** are a common find in courses that
  have been edited in the RCE for years (one course had **80 across 22 items** — pages, assignment
  descriptions, a discussion). A border on an *inline* span fragments when the text wraps, so a sentence
  renders inside a thin box with ragged open edges, and it conveys emphasis by decoration alone — a screen
  reader announces nothing, so the emphasis does not exist for anyone not looking at it. Sweep them with
  `a11y bordered-boxes`. **Do not blanket-strip every bordered element:** the `<div>` card
  component legitimately uses the same grey border (`border: 1px solid #d7dce3; border-top: 4px solid #E9A821`)
  and pills ring in gold — match **spans only**. And do not unwrap a span that carries other declarations
  (`font-size: 14pt; border: ...`) or you delete the sizing with the box; remove just the border declaration.
- **Quiz descriptions IGNORE form-encoded PUTs** — HTTP 200, nothing saved (same family as the tabs
  API). Send JSON: `{"quiz":{"description":"..."}}`. Push-CanvasRemediation does this.
- **Quiz-/discussion-backed assignments 400 on `assignment[description]`** — they are shells; edit the
  quiz description / topic message instead. Dump-CanvasContent skips the shells automatically.
- **Never hand a hashtable body to PS 5.1 `Invoke-RestMethod` for big HTML PUTs** — its form serializer
  mis-encodes some bodies and Canvas drops the param and 200-no-ops (observed live: push "succeeded",
  content unchanged). Build the form body with `[uri]::EscapeDataString` (chunked; it throws on very
  long strings) or send JSON.
- **Raw 4-byte emoji in a body = Canvas API 500** (generic Apache error page). Entity-encode ALL
  non-ASCII before pushing (`restyle_html.py` asciify does this).
- **Canvas auto-injects the account theme `<link>/<script>` on READ** — strip before PUT or it gets
  stored and double-injected (dump does this).
- **PS 5.1 `Set-Content -Encoding UTF8` writes a BOM** that breaks `python json.load` — write manifests
  BOM-less (`[IO.File]::WriteAllText` + `UTF8Encoding($false)`) and read with `utf-8-sig`.
- **Test-write before bulk-pushing a past course.** Some concluded courses are **write-locked**: a PUT
  returns **403** on *all* content (even a no-op page edit) despite `workflow_state: available` — usually
  a **closed grading period / concluded-with-restrictions**. The instructor/registrar must re-open it.
- **Published duplicate:** Canvas auto-appends `-2` to a duplicate-title slug, so a course can hold two
  same-titled pages (one published, one not). Restyle the **published** one; flag the dup for deletion.
- **Canvas keeps real `<table>`s** on API write (the "no layout table" rule is a house mobile preference,
  not a sanitizer limit). The sanitizer DOES strip styling `class=`, `box-shadow`, `<style>` (a Canvas
  file-link's own `class="instructure_file_link"` survives and is functional — keep it).

## Documents (PPTX / PDF / DOCX) — Ally scans these too
- **`.pptx` (modern):** the `docs` verbs do it.
  1. `docs list --course ID --kind pptx`, then `docs fetch --course ID --kind pptx`, which keeps the original and scans
     it: missing, filename or over-long alt, untitled slides, tables with no header row, low
     contrast.
  2. `docs describe --course ID --kind pptx` drafts the alt text (110 characters at most, empty for a
     decorative picture) and the slide titles. Show them to the person.
  3. `docs push --course ID --kind pptx` applies the fixes, checks again, and uploads over the original with
     the same name in the same folder, so **course links keep working**. Dry run until `--apply`.
  - Untitled slides get the title placeholder filled, or a cloned/synthesized title positioned
    **off-canvas** — visuals unchanged, screen readers announce it (the Microsoft-documented technique).
  - **Contrast is REPORT-ONLY** (recoloring an instructor's design is their call) — surface the list.
  - Never touch **submission attachments** (student work) — course Files only.
  - Round-trip validated end-to-end (upload → download → re-verify = 0 hard issues) on MGCCC, 2026-07,
    including a worst-case deck (image-only slides, statements baked into pixels: alt must carry the
    statement text AND the artwork content, since a screen reader gets nothing else).
  - **Overwrite changes the file id** (name preserved; Canvas keeps replacement pointers so module/page
    links generally redirect) — after pushing to a real course, click a module link to the file to confirm.
  - **Image-only text decks:** the durable fix is rebuilding as real text slides (also helps zoom users) —
    that changes the design, so offer it to the instructor; the alt-text pass is the non-invasive fix.
- **`.ppt` (legacy):** `python-pptx` **cannot** read it; convert to `.pptx` first (PowerPoint/LibreOffice)
  — not headless-automatable here.
- **`.docx`:** the same `docs` verbs with `--kind docx`. They find missing or filename alt, documents with no real
  heading styles, and tables without a repeating header row. Turning a bold paragraph into a
  heading changes how it looks, so it's offered and never applied by itself. Honest scope: alt,
  headings and table header rows, not full document tagging.
- **`.pdf`:** the `pdf` verbs (`references/pdf-fastlane.md`): text layers for scans, basic tags,
  title and language, fonts, and alt for figures, each file checked before it is written or left
  for a person. Honest scope: BASIC structure. Tables and reading order in a file that had no tags
  stay manual work, so say so. `pdf list` is the read-only count when the instructor only wants to
  know which PDFs hurt the score.
  Wrong names, dates or contact details inside a PDF are a content fix, not an accessibility one.
  The Studio's PDF screen can change words in many files; the instructor runs that there.
- **Many courses at once:** `a11y batch`, dry run first, always.
- **Publisher decks (Pearson/Cengage):** edits may revert on the consortium's next import — the
  instructor's **own** files are the durable win; do those first.
