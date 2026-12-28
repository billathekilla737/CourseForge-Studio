"""Validate quiz questions before they reach Canvas (library and CLI).

Ported from the old toolkit's check_quiz.py and widened to the three shapes a
question shows up in around here:

- manifest shape       {text, type, points, answers: [{text, correct}]}
- toolkit shape        {name, text, answers: [["Correct", 100], ["Wrong", 0]]}
- Canvas WRITE shape   {question_text, question_type, points_possible,
                        answers: [{answer_text, answer_weight}]}

The expensive mistake it catches: a multiple-choice question with zero or more
than one correct answer, which Canvas accepts silently and no student can
answer. It also checks the count and point total when asked, because Canvas
recomputes a quiz's total from its questions.

    report = check_quiz.check(questions, expect_count=None)
    report["ok"], report["failed"], report["points"]

    python -m courseforge.content.check_quiz quiz.json [--expect-count N]
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter
from pathlib import Path

from ..canvas_content import NUMERIC_FIELDS


def plural(n: int, one: str) -> str:
    return f"{n} {one}{'' if n == 1 else 's'}"


ALLOWED_TYPES = {
    "multiple_choice_question", "true_false_question", "short_answer_question",
    "essay_question", "multiple_answers_question", "fill_in_multiple_blanks_question",
    "matching_question", "numerical_question", "text_only_question",
}
NEEDS_ONE_CORRECT = {"multiple_choice_question", "true_false_question"}
NO_ANSWERS = {"essay_question", "text_only_question"}
# Every answer listed on these is an accepted one.
ALL_ACCEPTED = {"short_answer_question", "fill_in_multiple_blanks_question", "matching_question",
                "numerical_question"}
BLANK_RE = re.compile(r"\[([A-Za-z0-9_-]+)\]")
SYLLABUS_QUIZ_RE = re.compile(r"(?i)\bsyllabus\b.*\bquiz\b")


def quiz_settings(title: str, spec: dict | None = None) -> dict:
    """The two settings Canvas gets wrong for this program when nobody says:
    it shows the right answers after the first try, and rule 16 gives one try
    on everything but the syllabus quiz (rule 3)."""
    spec = spec or {}
    tries = spec.get("allowed_attempts")
    if tries in (None, ""):
        tries = -1 if SYLLABUS_QUIZ_RE.search(title or "") else 1
    return {"show_correct_answers": bool(spec.get("show_correct_answers", False)),
            "allowed_attempts": int(tries)}


def settings_words(settings: dict) -> str:
    n = settings["allowed_attempts"]
    tries = "unlimited tries" if n < 0 else f"{n} {'try' if n == 1 else 'tries'}"
    return f"{tries}, right answers {'shown' if settings['show_correct_answers'] else 'never shown'}"


def normalize(q: dict) -> dict:
    """Any of the three shapes -> {name, text, type, points, answers:[{text, weight}]}."""
    text = q.get("text") or q.get("question_text") or ""
    qtype = q.get("type") or q.get("question_type") or "multiple_choice_question"
    points = q.get("points", q.get("points_possible", 1))
    try:
        points = float(points) if points is not None else 1.0
    except (TypeError, ValueError):
        points = 1.0
    answers: list[dict] = []
    for a in q.get("answers") or []:
        if isinstance(a, (list, tuple)):
            atext = str(a[0]) if a else ""
            try:
                weight = float(a[1]) if len(a) > 1 and a[1] is not None else 0.0
            except (TypeError, ValueError):
                weight = 0.0
        elif isinstance(a, dict):
            atext = a.get("text", a.get("answer_text", ""))
            if "correct" in a:
                weight = 100.0 if a.get("correct") else 0.0
            else:
                raw = a.get("weight", a.get("answer_weight", 0))
                try:
                    weight = float(raw or 0)
                except (TypeError, ValueError):
                    weight = 0.0
        else:
            atext, weight = str(a), 0.0
        row = {"text": str(atext or ""), "weight": weight}
        if isinstance(a, dict):
            row.update(_key_fields(qtype, a))
            if qtype in ALL_ACCEPTED and not any(k in a for k in ("correct", "weight", "answer_weight")):
                row["weight"] = 100.0
        answers.append(row)
    return {"name": q.get("name") or q.get("question_name") or "", "text": str(text),
            "type": qtype, "points": points, "answers": answers}


def _key_fields(qtype: str, a: dict) -> dict:
    """The parts of an answer that only these three types have, under one name
    each. Without them Canvas keeps the question and has no key for it."""
    out: dict = {}
    if qtype == "fill_in_multiple_blanks_question":
        blank = a.get("blank_id") or a.get("blank")
        if blank:
            out["blank_id"] = str(blank).strip("[] ")
    elif qtype == "matching_question":
        for name in ("left", "right"):
            value = a.get(name, a.get("answer_match_" + name))
            if value not in (None, ""):
                out[name] = str(value)
    elif qtype == "numerical_question":
        for name, alias in NUMERIC_FIELDS.items():
            try:
                value = a.get(name, a.get(alias))
                if value not in (None, ""):
                    out[name] = float(value)
            except (TypeError, ValueError):
                pass
        if not out:
            try:                                    # {"text": "42", "correct": true}
                out["exact"] = float(str(a.get("text", a.get("answer_text", ""))).replace(",", ""))
            except ValueError:
                pass
        if "exact" in out:
            out.setdefault("margin", 0.0)
            out["kind"] = "exact_answer"
        elif "start" in out and "end" in out:
            out["kind"] = "range_answer"
        elif "approximate" in out:
            out.setdefault("precision", 2.0)
            out["kind"] = "precision_answer"
    return out


def _write_answer(a: dict) -> dict:
    out = {"answer_text": a["text"], "answer_weight": int(a["weight"])}
    if a.get("blank_id"):
        out["blank_id"] = a["blank_id"]
    if "left" in a or "right" in a:
        out["answer_match_left"], out["answer_match_right"] = a.get("left", ""), a.get("right", "")
        out["answer_text"] = a["text"] or a.get("left", "")
        out["answer_weight"] = 100
    if a.get("kind"):
        out["numerical_answer_type"] = a["kind"]
        for name, alias in NUMERIC_FIELDS.items():
            if name in a:
                out[name] = out[alias] = a[name]
    return out


def to_write_shape(q: dict, index: int) -> dict:
    """The manifest/normalized question as Canvas accepts it (answer_text / answer_weight)."""
    n = normalize(q)
    out = {"question_name": n["name"] or f"Question {index}",
           "question_text": n["text"], "question_type": n["type"],
           "points_possible": n["points"]}
    if n["type"] not in NO_ANSWERS and n["answers"]:
        out["answers"] = [_write_answer(a) for a in n["answers"]]
    return out


def check(questions: list[dict], expect_count: int | None = None,
          expect_options: int | None = None) -> dict:
    passed: list[str] = []
    failed: list[str] = []
    warned: list[str] = []
    total = 0.0
    seen_names: Counter = Counter()

    if expect_count is not None:
        if len(questions) == expect_count:
            passed.append(f"question count matches {expect_count}")
        else:
            failed.append(f"question count is {len(questions)}, expected {expect_count} "
                          "(this changes the quiz's point total)")
    if not questions:
        failed.append("no questions")

    for i, raw in enumerate(questions, 1):
        q = normalize(raw)
        label = q["name"] or f"question {i}"
        seen_names[label] += 1
        total += q["points"]
        if q["type"] not in ALLOWED_TYPES:
            failed.append(f"{label}: unknown question type {q['type']!r}")
            continue
        plain = re.sub(r"<[^>]+>", "", q["text"]).strip()
        if not plain:
            failed.append(f"{label}: question text is empty")
        if q["points"] < 0:
            failed.append(f"{label}: negative points")
        answers = q["answers"]
        correct = [a for a in answers if a["weight"] > 0]
        blank = [a for a in answers if not a["text"].strip()]
        if blank and q["type"] not in NO_ANSWERS | {"matching_question", "numerical_question"}:
            failed.append(f"{label}: {len(blank)} answer(s) with empty text")
        if q["type"] in NO_ANSWERS:
            if answers:
                warned.append(f"{label}: answers listed on a {q['type']} are ignored")
            else:
                passed.append(f"{label}: {q['type']}, graded by hand")
            continue
        if expect_options and len(answers) != expect_options:
            failed.append(f"{label}: has {len(answers)} answer option(s), expected {expect_options}")
        if q["type"] in NEEDS_ONE_CORRECT:
            if q["type"] == "true_false_question" and len(answers) != 2:
                failed.append(f"{label}: true/false needs exactly 2 answers, has {len(answers)}")
            if len(answers) < 2:
                failed.append(f"{label}: needs at least 2 answer options")
            if len(correct) == 0:
                failed.append(f"{label}: no answer is marked correct (unanswerable)")
            elif len(correct) > 1:
                failed.append(f"{label}: {len(correct)} answers marked correct (must be exactly 1): "
                              f"{[c['text'][:40] for c in correct]}")
            else:
                passed.append(f"{label}: exactly one correct answer -> {correct[0]['text'][:60]!r}")
        elif q["type"] == "short_answer_question":
            if not answers:
                failed.append(f"{label}: fill-in-the-blank needs 1 to 3 accepted answers")
            elif len(answers) > 3:
                warned.append(f"{label}: {len(answers)} accepted answers; 1 to 3 is usual")
            elif len(correct) != len(answers):
                failed.append(f"{label}: every listed answer on a fill-in-the-blank must be correct")
            else:
                passed.append(f"{label}: {len(answers)} accepted answer(s)")
        elif q["type"] == "multiple_answers_question":
            if not correct:
                failed.append(f"{label}: no answer is marked correct")
            elif len(correct) == len(answers):
                warned.append(f"{label}: every answer is correct")
            else:
                passed.append(f"{label}: {len(correct)} of {len(answers)} correct")
        elif q["type"] == "fill_in_multiple_blanks_question":
            named = set(BLANK_RE.findall(plain))
            keyed = {a.get("blank_id") for a in answers if a.get("blank_id")}
            if any(not a.get("blank_id") for a in answers):
                failed.append(f"{label}: every answer needs the blank it fills (\"blank\")")
            elif not named or named != keyed:
                off = ", ".join(sorted(named ^ keyed)) or "none in the text"
                failed.append(f"{label}: the [blanks] in the text and the answers don't match ({off})")
            else:
                passed.append(f"{label}: {plural(len(named), 'blank')}, all with an answer")
        elif q["type"] == "matching_question":
            if len(answers) < 2 or any(not a.get("left") or not a.get("right") for a in answers):
                failed.append(f"{label}: matching needs at least 2 pairs, each with a left and a right")
            else:
                passed.append(f"{label}: {len(answers)} pairs")
        elif q["type"] == "numerical_question":
            if not answers or any(not a.get("kind") for a in answers):
                failed.append(f"{label}: a numeric answer needs an exact value (with a margin), "
                              "a start and end, or a value and precision")
            else:
                passed.append(f"{label}: {plural(len(answers), 'numeric answer')}")

    dupes = [name for name, n in seen_names.items() if n > 1]
    if dupes:
        failed.append(f"duplicate question name(s): {dupes}")
    elif questions:
        passed.append("all question names are unique")

    return {"ok": not failed, "passed": passed, "failed": failed, "warned": warned,
            "count": len(questions), "points": total}


def load_questions(data) -> list[dict]:
    if isinstance(data, dict):
        if "questions" in data:
            return list(data["questions"] or [])
        if "quiz" in data and isinstance(data["quiz"], dict):
            return list(data["quiz"].get("questions") or [])
    if isinstance(data, list):
        return data
    raise ValueError("expected a JSON array of questions or an object with a questions list")


def print_report(report: dict, out=sys.stdout) -> None:
    print(f"questions found: {report['count']}  points: {report['points']:g}", file=out)
    for msg in report["passed"]:
        print("  PASS  " + msg, file=out)
    for msg in report["warned"]:
        print("  WARN  " + msg, file=out)
    for msg in report["failed"]:
        print("  FAIL  " + msg, file=out)
    print(file=out)
    print(f"RESULT: {len(report['passed'])} passed, {len(report['failed'])} failed", file=out)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Validate quiz questions before they reach Canvas.")
    ap.add_argument("quiz_file")
    ap.add_argument("--expect-count", type=int, default=None)
    ap.add_argument("--expect-options", type=int, default=None,
                    help="expected number of answer options per question")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)
    data = json.loads(Path(args.quiz_file).read_text(encoding="utf-8"))
    report = check(load_questions(data), args.expect_count, args.expect_options)
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        print_report(report)
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
