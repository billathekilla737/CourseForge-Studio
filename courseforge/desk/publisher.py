"""Compare a publisher's gradebook with Canvas.

The publisher's site exports a spreadsheet and its Canvas link drops scores.
This lines the two up by student and by assignment, shows only what disagrees,
and can copy the ticked scores into Canvas behind the confirm gate. The file is
read here on this computer and isn't kept.
"""
from __future__ import annotations

import csv
import io
import re

MAX_BYTES = 4_000_000
_SKIP = re.compile(r"^(student|learner|user|name|first|last|email|e-mail|login|id|sis|section|class|course|group|"
                   r"overall|total|average|current|final|time|status|username)\b", re.I)


def _norm(text) -> str:
    return re.sub(r"[^a-z0-9]+", " ", str(text or "").lower()).strip()


def _number(value) -> float | None:
    text = str(value or "").strip().replace(",", "").rstrip("%").strip()
    try:
        got = float(text.split("/")[0]) if text else None
    except ValueError:
        return None
    return got if got is not None and got == got and abs(got) < 1e6 else None


def read(text: str) -> dict:
    """{headers, rows} from a CSV or a pasted table, skipping any title lines above the header."""
    text = str(text or "").lstrip("\ufeff")
    if len(text.encode("utf-8")) > MAX_BYTES:
        raise ValueError("That file is too big to be a gradebook export.")
    first = next((x for x in text.splitlines() if x.strip()), "")
    tab = "\t" if first.count("\t") > first.count(",") else ";" if first.count(";") > first.count(",") else ","
    rows = [[c.strip() for c in r] for r in csv.reader(io.StringIO(text), delimiter=tab)]
    rows = [r for r in rows if any(r)]
    for i, row in enumerate(rows[:15]):
        named = [_norm(c) for c in row]
        if len([c for c in row if c]) >= 2 and any(
                re.search(r"\b(name|student|learner|email|login|username|student id)\b", c) for c in named):
            width = len(row)
            return {"headers": row, "rows": [(r + [""] * width)[:width] for r in rows[i + 1:]]}
    raise ValueError("No row of headings was found. The file needs a column for the student's name, email or ID.")


def people_columns(headers: list[str]) -> dict:
    out = {}
    for i, h in enumerate(headers):
        n = _norm(h)
        if re.search(r"\bemail\b|\be mail\b", n):
            out.setdefault("email", i)
        elif re.search(r"\b(login|username|user name)\b", n):
            out.setdefault("login", i)
        elif re.search(r"\b(student id|sis id|school id|id number)\b", n) or n == "id":
            out.setdefault("sis", i)
        elif re.search(r"\bfirst\b", n):
            out.setdefault("first", i)
        elif re.search(r"\blast\b", n) and "login" not in n and "access" not in n:
            out.setdefault("last", i)
        elif re.search(r"\b(name|student|learner)\b", n):
            out.setdefault("name", i)
    return out


def _keys(name: str) -> set[str]:
    name = str(name or "").strip()
    if "," in name:
        last, _, first = name.partition(",")
        name = f"{first} {last}"
    words = _norm(name).split()
    return {" ".join(words), f"{words[0]} {words[-1]}"} if len(words) >= 2 else ({" ".join(words)} if words else set())


def match_people(table: dict, students: dict) -> tuple[dict[int, str], list[str]]:
    """{row number: user id}, and the names nobody matched. A name two students share matches neither."""
    cols = people_columns(table["headers"])
    by: dict[str, dict[str, set]] = {"sis": {}, "login": {}, "name": {}}
    for uid, p in students.items():
        by["sis"].setdefault(_norm(p["sis"]), set()).add(uid)
        login = str(p["login"] or "").lower()
        for key in {login, login.split("@")[0]}:
            by["login"].setdefault(key, set()).add(uid)
        for key in _keys(p["name"]) | _keys(p["sortable"]):
            by["name"].setdefault(key, set()).add(uid)
    found, lost = {}, []
    for i, row in enumerate(table["rows"]):
        def cell(key, r=row):
            return r[cols[key]].strip() if key in cols else ""
        name = cell("name") or f"{cell('first')} {cell('last')}".strip()
        tries = [by["sis"].get(_norm(cell("sis"))) if cell("sis") else None,
                 by["login"].get(cell("login").lower()) if cell("login") else None,
                 by["login"].get(cell("email").lower()) if cell("email") else None,
                 by["login"].get(cell("email").lower().split("@")[0]) if cell("email") else None]
        tries += [by["name"].get(k) for k in sorted(_keys(name))]
        hit = next((t for t in tries if t and len(t) == 1), None)
        if hit:
            found[i] = next(iter(hit))
        elif name or cell("email"):
            lost.append(name or cell("email"))
    seen: dict[str, int] = {}
    for i, uid in list(found.items()):
        if uid in seen:             # the same student on two rows: trust neither by itself
            lost.append(f"{students[uid]['name']} is listed twice")
            found.pop(i)
        else:
            seen[uid] = i
    return found, [x for x in lost if not re.match(r"^(points|average|total|class|max|possible|mean|median)\b", x, re.I)]


def match_columns(headers: list[str], assignments: list[dict]) -> dict[int, str]:
    """{column: assignment id} where the titles clearly mean the same thing."""
    people = set(people_columns(headers).values())
    scored = []
    for i, h in enumerate(headers):
        if i in people or _SKIP.match(h.strip()) or not _norm(h):
            continue
        a_words = set(_norm(re.sub(r"\(.*?\)|\[.*?\]", " ", h)).split())
        for a in assignments:
            b_words = set(_norm(a["name"]).split())
            if not a_words or not b_words:
                continue
            nums = ({w for w in a_words if w.isdigit()}, {w for w in b_words if w.isdigit()})
            if nums[0] != nums[1]:
                continue            # Chapter 3 is never Chapter 4
            score = len(a_words & b_words) / len(a_words | b_words)
            if score >= 0.4:
                scored.append((score, i, a["id"]))
    out, taken = {}, set()
    for _score, i, aid in sorted(scored, reverse=True):
        if i not in out and aid not in taken:
            out[i] = aid
            taken.add(aid)
    return out


def compare(snap: dict, table: dict, columns: dict[int, str] | None = None, percent: dict | None = None) -> dict:
    """Every place the two disagree. Scores are put on Canvas's scale first."""
    work = {a["id"]: a for a in snap["assignments"] if a["published"] and (a["points"] or 0) > 0}
    if columns is None:
        columns = match_columns(table["headers"], list(work.values()))
    columns = {int(i): str(a) for i, a in columns.items() if str(a) in work and 0 <= int(i) < len(table["headers"])}
    people, lost = match_people(table, snap["students"])
    pair = {(s["a"], s["u"]): s for s in snap["subs"]}
    rows, same, cols = [], 0, []
    for i, aid in sorted(columns.items()):
        a = work[aid]
        values = {uid: _number(table["rows"][r][i]) for r, uid in people.items()}
        given = [v for v in values.values() if v is not None]
        header = table["headers"][i]
        # Percentages when the file says so, or when scores can't be points.
        as_percent = (percent or {}).get(str(i))
        if as_percent is None:
            as_percent = bool(re.search(r"%|percent", header, re.I)) or any(
                "%" in table["rows"][r][i] for r in people) or (bool(given) and max(given) > a["points"] * 1.2)
        cols.append({"column": i, "header": header, "assignment_id": aid, "assignment": a["name"],
                     "points": a["points"], "percent": bool(as_percent)})
        for uid, v in values.items():
            if v is None:
                continue
            want = round(v * a["points"] / 100, 2) if as_percent else round(v, 2)
            s = pair.get((aid, uid)) or {}
            held = s.get("entered")
            if s.get("excused") or (held is not None and abs(held - want) <= max(0.01, 0.005 * a["points"])):
                same += 1
                continue
            if held is None and want == 0:
                continue            # a zero there and a blank here is usually work not done yet
            rows.append({"user_id": uid, "name": snap["students"][uid]["name"], "assignment_id": aid,
                         "assignment": a["name"], "publisher": want, "canvas": held, "points": a["points"],
                         "over": want > a["points"],
                         "lower": held is not None and want < held})
    rows.sort(key=lambda r: (r["assignment"], r["name"]))
    unused = [{"column": i, "header": h} for i, h in enumerate(table["headers"])
              if i not in columns and i not in people_columns(table["headers"]).values() and h.strip() and not _SKIP.match(h)]
    return {"rows": rows, "same": same, "columns": cols, "unused": unused, "matched": len(people), "lost": lost,
            "assignments": [{"id": a["id"], "name": a["name"]} for a in work.values()]}
