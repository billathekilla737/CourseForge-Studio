"""The Assistant's playbook only names commands that exist, and its reference
files are the same ones the Studio reads."""
from __future__ import annotations

import argparse
import contextlib
import io
import re
import shlex
import unittest
from pathlib import Path

from courseforge import cli

ROOT = Path(__file__).resolve().parents[1]
SKILL = ROOT / "skill"
KNOWLEDGE = ROOT / "courseforge" / "knowledge"
AREAS = ("a11y", "docs", "pdf", "content", "course")


def commands(text: str) -> list[str]:
    """Every Studio command shown on a line of its own in a code block."""
    out = []
    for block in re.findall(r"(?ms)^```[a-z]*\n(.*?)^```|((?:^    .*\n)+)", text):
        for line in (block[0] or block[1]).splitlines():
            line = re.sub(r"\s+#.*$", "", line.strip())
            line = re.sub(r"^python -m courseforge ", "", line)
            if line.split(" ")[0] in AREAS:
                out.append(line)
    return out


def parses(line: str) -> str:
    """'' when the command line is one the Studio takes, else what it said."""
    parser = argparse.ArgumentParser()
    cli.register_all(parser.add_subparsers(dest="cmd"))
    err = io.StringIO()
    try:
        with contextlib.redirect_stderr(err):
            parser.parse_args(shlex.split(line))
    except SystemExit:
        return err.getvalue().strip().splitlines()[-1]
    return ""


class Playbook(unittest.TestCase):
    def test_every_command_it_shows_is_one_the_studio_takes(self):
        seen = 0
        for path in [SKILL / "SKILL.md", *sorted((SKILL / "references").glob("*.md"))]:
            for line in commands(path.read_text(encoding="utf-8")):
                seen += 1
                self.assertEqual(parses(line), "", f"{path.name}: {line}")
        self.assertGreater(seen, 25)

    def test_every_verb_in_its_table_exists(self):
        text = (SKILL / "SKILL.md").read_text(encoding="utf-8")
        rows = re.findall(r"(?m)^\| (\w+) \| ([\w-]+) \|", text)
        known = [r for r in rows if r[0] in AREAS]
        self.assertGreater(len(known), 25)
        for area, verb in known:
            said = parses(f"{area} {verb}")
            self.assertNotIn("invalid choice", said, f"{area} {verb}")

    def test_the_references_are_the_same_files_the_studio_reads(self):
        for path in sorted((SKILL / "references").glob("*.md")):
            self.assertEqual(path.read_text(encoding="utf-8"),
                             (KNOWLEDGE / path.name).read_text(encoding="utf-8"),
                             f"{path.name}: copy it to both folders when it changes")

    def test_nothing_points_at_the_old_scripts(self):
        for path in [SKILL / "SKILL.md", *sorted(KNOWLEDGE.glob("*.md"))]:
            self.assertNotRegex(path.read_text(encoding="utf-8"), r"[\w-]+\.ps1", path.name)


if __name__ == "__main__":
    unittest.main()
