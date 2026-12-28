# Third-party notices

CourseForge Studio's own source is MIT licensed (see `LICENSE`). It uses other
people's work in three ways, and each keeps its own licence. This file lists
them. Two tests compare the first two tables with `requirements.lock` and the
`vendor` folder, so a library cannot be added or updated without a line here.

## 1. Copied into this repository

These are in the download itself, unchanged.

| What | Version | Licence | Where |
|---|---|---|---|
| highlight.js | 11.12.0 | BSD-3-Clause | `courseforge/web/vendor/highlight` |
| Office Open XML viewer (`@silurus/ooxml`), Word part only | 0.88.0 | MIT; its own bundled parts are in `THIRD_PARTY_NOTICES.md` beside it | `courseforge/web/vendor/ooxml` |
| PDF.js (`pdfjs-dist`) | 6.3.289 | Apache-2.0; the fonts and decoders it ships have licence files in `standard_fonts` and `wasm` | `courseforge/web/vendor/pdfjs` |
| three.js | 0.185.1 | MIT | `courseforge/web/vendor/three` |
| Humanizer skill | 2.7.0 | MIT | `courseforge/knowledge/humanizer.md` |

Each `vendor` folder holds its licence and a `VERSION.txt`.

### Humanizer skill — MIT

| | |
|---|---|
| Version | 2.7.0 (`courseforge/knowledge/humanizer.md`, a verbatim copy of the skill's `SKILL.md`) |
| Source | https://github.com/blader/humanizer |
| Licence | MIT, copyright (c) 2025 Siqi Chen |

The editor's brief for the second pass over everything the grader writes
(`courseforge/humanize.py`). It is a Markdown prompt, not code, and it is not
modified: the file is byte-for-byte the upstream `SKILL.md`, frontmatter
included, and `humanize.py` strips the frontmatter when it reads it. When the
person has the skill installed in `~/.claude/skills/humanizer/`, that copy is
used instead and this one is the fallback.

The MIT licence asks that the copyright and permission notice travel with the
copy, so here it is:

> MIT License. Copyright (c) 2025 Siqi Chen.
>
> Permission is hereby granted, free of charge, to any person obtaining a copy
> of this software and associated documentation files (the "Software"), to deal
> in the Software without restriction, including without limitation the rights
> to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
> copies of the Software, and to permit persons to whom the Software is
> furnished to do so, subject to the following conditions: The above copyright
> notice and this permission notice shall be included in all copies or
> substantial portions of the Software. THE SOFTWARE IS PROVIDED "AS IS",
> WITHOUT WARRANTY OF ANY KIND, EXPRESS OR IMPLIED, INCLUDING BUT NOT LIMITED
> TO THE WARRANTIES OF MERCHANTABILITY, FITNESS FOR A PARTICULAR PURPOSE AND
> NONINFRINGEMENT. IN NO EVENT SHALL THE AUTHORS OR COPYRIGHT HOLDERS BE LIABLE
> FOR ANY CLAIM, DAMAGES OR OTHER LIABILITY, WHETHER IN AN ACTION OF CONTRACT,
> TORT OR OTHERWISE, ARISING FROM, OUT OF OR IN CONNECTION WITH THE SOFTWARE OR
> THE USE OR OTHER DEALINGS IN THE SOFTWARE.

## 2. Python libraries installed by `requirements.lock`

pip downloads these from PyPI. They are not in this repository.

| Library | Version | Licence |
|---|---|---|
| fonttools | 4.65.0 | MIT |
| lxml | 6.1.3 | BSD-3-Clause |
| packaging | 26.3 | Apache-2.0 or BSD-2-Clause |
| pikepdf | 10.13.0.post1 | MPL-2.0 |
| pillow | 13.0.0 | MIT-CMU |
| pymupdf | 1.28.2 | **AGPL-3.0 or a paid commercial licence** (see below) |
| pypdf | 7.4.2 | BSD-3-Clause |
| python-docx | 1.2.0 | MIT |
| python-pptx | 1.0.2 | MIT |
| typing-extensions | 4.16.0 | PSF-2.0 |
| tzdata | 2026.4 | Apache-2.0 |
| xlsxwriter | 3.2.9 | BSD-2-Clause |

Optional, installed only by someone who wants the feature: `faster-whisper`
(MIT, student videos), `pillow-heif` (BSD-3-Clause, iPhone photos, brings the
LGPL libheif) and `anthropic` (Apache-2.0, the hosted build).

### PyMuPDF is AGPL-3.0: an open decision

PyMuPDF is imported directly by the PDF fixer (`courseforge/pdf/fastlane.py`)
and by the grader when it looks at a PDF. Its licence is the AGPL or a paid one
from Artifex, and this repository is public under MIT. The choices, from least
effort to most:

1. **Keep it for use inside the college.** Running it on staff computers is
   not usually read as distributing it to the public.
2. **Release CourseForge under AGPL-3.0** in place of MIT. That settles it, and
   binds anyone who reuses the code.
3. **Buy a commercial licence** from Artifex.
4. **Replace PyMuPDF.** A large rewrite: it draws the pages for OCR, cuts out
   the figures and checks that a fixed page still looks the same.

A hosted server is a separate case, because the AGPL also covers use over a
network. See `docs/DEPLOYMENT-SCHOOL.md`.

## 3. Programs the Studio can install for you

Fetched from their own publishers after you agree, and run as separate
programs. CourseForge does not redistribute them.

| Program | Licence | Source |
|---|---|---|
| veraPDF | GPL-3.0 or MPL-2.0 | https://github.com/veraPDF |
| Tesseract OCR | Apache-2.0 | https://github.com/tesseract-ocr/tesseract |
| A Java runtime (Eclipse Temurin) | GPL-2.0 with the Classpath Exception | https://adoptium.net/ |

Anyone who later builds an installer that contains these would be
redistributing them, and would owe their licence texts and source links.

*This file records licence facts. It is not legal advice.*
