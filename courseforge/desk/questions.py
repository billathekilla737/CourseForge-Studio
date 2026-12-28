"""Which quiz questions the class missed, and which ones may be keyed wrong."""
from __future__ import annotations

import html
import re


def review(stats: dict) -> dict:
    out = []
    for q in stats.get("question_statistics") or []:
        answers = []
        for a in q.get("answers") or []:
            n = int(a.get("responses") or 0)
            answers.append({"text": _plain(a.get("text") or a.get("html") or "No answer")[:200],
                            "right": bool(a.get("correct")), "n": n})
        took = int(q.get("responses") or 0) or sum(a["n"] for a in answers)
        right = sum(a["n"] for a in answers if a["right"])
        if not answers or not any(a["right"] for a in answers) or not took:
            continue                # an essay or a file upload has no key to check
        rate = right / took
        rival = max((a for a in answers if not a["right"]), key=lambda a: a["n"], default=None)
        note = ""
        if rival and rival["n"] > right and took >= 5:
            note = "More students picked one wrong answer than the right one. Check the key."
        elif rate < 0.5 and took >= 5:
            note = "More than half missed it. Reteach it, or reword the question."
        out.append({"n": q.get("position") or len(out) + 1, "text": _plain(q.get("question_text") or "")[:400],
                    "took": took, "right": right, "rate": round(100 * rate), "note": note,
                    "answers": sorted(answers, key=lambda a: -a["n"])})
    out.sort(key=lambda q: q["rate"])
    return {"questions": out, "flagged": sum(1 for q in out if q["note"])}


def _plain(text: str) -> str:
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", str(text))).split())
