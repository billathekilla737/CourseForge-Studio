"""Command-line verbs for the areas.

The web UI calls area functions directly. The same functions are reachable
from a terminal, and from the Assistant's Claude Code session, as
`python -m courseforge <area> <verb> ...`. Each area may ship a `cli.py` with:

    def register(sub: argparse._SubParsersAction) -> None   # add its parser(s)
    def run(args, cfg) -> int                                # execute

The dry-run rule holds on the command line too: a verb that writes to Canvas
does nothing without `--apply`, and with `--apply` it asks for a typed `yes`
unless it is running inside a gated Assistant session (`CF_STUDIO_GATED=1`),
where the person already clicked Allow on that exact command.
"""
from __future__ import annotations

import importlib
import os
import sys

from .areas import AREAS

_MODULES: dict[str, object] = {}


def register_all(sub) -> None:
    for name in AREAS:
        try:
            mod = importlib.import_module(f"courseforge.{name}.cli")
        except ModuleNotFoundError as exc:
            if exc.name and exc.name.endswith(f"{name}.cli"):
                continue
            raise
        except Exception as exc:  # noqa: BLE001
            print(f"[courseforge] {name} CLI unavailable: {exc}", file=sys.stderr)
            continue
        if hasattr(mod, "register"):
            mod.register(sub)
            _MODULES[name] = mod


def dispatch(args, cfg) -> int:
    area = getattr(args, "area", None) or (args.command or "").split("-")[0]
    mod = _MODULES.get(area)
    if mod is None or not hasattr(mod, "run"):
        print(f"unknown command {args.command!r}", file=sys.stderr)
        return 2
    return int(mod.run(args, cfg) or 0)


def _allowed_in_studio(sentence: str) -> bool:
    """Every way this can fail is a no."""
    from .assistant import hook
    try:
        answer = hook.ask_studio({
            "secret": os.environ.get("CF_STUDIO_SECRET", ""),
            "course": os.environ.get("CF_STUDIO_COURSE", ""),
            "apply_argv": sys.argv[1:], "what": sentence, "summary": sentence,
            "why": "changes the live Canvas course",
        }, int(os.environ.get("CF_STUDIO_PORT") or 0))
    except Exception as exc:  # noqa: BLE001
        print(f"Not applied: CourseForge Studio could not be asked ({exc}).", file=sys.stderr)
        return False
    if isinstance(answer, dict) and answer.get("decision") == "allow":
        return True
    print("Not applied: " + str((answer or {}).get("reason") or "it was not allowed."),
          file=sys.stderr)
    return False


def confirm_apply(sentence: str) -> bool:
    """The second click, on the command line.

    Inside an Assistant session the Allow click was the confirmation, and the
    Studio is asked whether there was one for this command. It used to be taken
    as read, so a command the gate misjudged wrote to Canvas with no card at
    all. With no matching click the Studio shows the card now, with the real
    sentence on it. Anywhere else a person has to type it; a non-interactive
    stdin is a no.
    """
    if os.environ.get("CF_STUDIO_GATED") == "1":
        return _allowed_in_studio(sentence)
    print(sentence)
    try:
        answer = input("Type yes to apply this to Canvas: ")
    except EOFError:
        return False
    return answer.strip().lower() == "yes"
