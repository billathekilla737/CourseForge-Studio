"""Outcome results: which work shows which outcome, and how many met it.

Totals only. The sheet that goes to an assessment office has counts and
percentages and no student in it.
"""
from __future__ import annotations

from .common import csv_text


def results(snap: dict, rows: list[dict], benchmark: int) -> list[dict]:
    """For each outcome, students assessed and students who met it.

    A student's result is their points over points possible across the work tied
    to the outcome. Work that was excused or never scored is left out of theirs."""
    work = {a["id"]: a for a in snap["assignments"]}
    pairs = {(s["a"], s["u"]): s for s in snap["subs"]}
    out = []
    for r in rows:
        ids = [a for a in r.get("assignments") or [] if a in work and (work[a]["points"] or 0) > 0]
        bar = int(r.get("benchmark") or benchmark)
        got = []
        for uid in snap["students"]:
            scored = [(pairs[(a, uid)]["score"], work[a]["points"]) for a in ids
                      if (a, uid) in pairs and pairs[(a, uid)]["score"] is not None and not pairs[(a, uid)]["excused"]]
            if scored:
                got.append(100 * sum(s for s, _ in scored) / sum(p for _, p in scored))
        met = sum(1 for g in got if g >= bar)
        out.append({**r, "work": [{"id": a, "name": work[a]["name"]} for a in ids], "benchmark": bar,
                    "assessed": len(got), "met": met, "percent": round(100 * met / len(got), 1) if got else None,
                    "average": round(sum(got) / len(got), 1) if got else None})
    return sorted(out, key=lambda r: (str(r.get("code") or ""), str(r.get("text") or "")))


def clean(body: dict, cid: str) -> dict:
    text = " ".join(str(body.get("text") or "").split())
    if not text:
        raise ValueError("Write the outcome first.")
    try:
        bar = int(body.get("benchmark") or 0)
    except (TypeError, ValueError):
        raise ValueError("The benchmark needs to be a percent.") from None
    if not 0 <= bar <= 100:
        raise ValueError("The benchmark needs to be between 0 and 100.")
    return {"course_id": cid, "code": str(body.get("code") or "").strip()[:40], "text": text[:600],
            "kind": str(body.get("kind") or "").strip()[:20], "benchmark": bar,
            "assignments": [str(a) for a in body.get("assignments") or [] if str(a).isdigit()][:60]}


def from_lines(text: str) -> list[dict]:
    """Outcomes pasted one to a line, with an optional code in front: "GELO 2: Think critically"."""
    import re
    out = []
    for line in str(text or "").splitlines():
        line = re.sub(r"^[\s\-*\u2022]+", "", line).strip()
        if len(line) < 6:
            continue
        hit = re.match(r"^((?:[A-Z]{2,6}\s*)?\d{1,2}(?:\.\d{1,2})?|[A-Z]{2,6}\s?\d{1,2}|[a-z])[.):]\s+(.*)$", line)
        code, words = (hit.group(1), hit.group(2)) if hit else ("", line)
        out.append({"code": code.strip(), "text": words.strip()})
    return out[:60]


def to_csv(snap: dict, rows: list[dict]) -> str:
    table = [["Course", "Code", "Outcome", "Evidence", "Benchmark %", "Students assessed", "Met", "% met", "Average %"]]
    for r in rows:
        table.append([snap["title"], r.get("code"), r.get("text"), "; ".join(w["name"] for w in r["work"]),
                      r["benchmark"], r["assessed"], r["met"], r["percent"], r["average"]])
    return csv_text(table)
