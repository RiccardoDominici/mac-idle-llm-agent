"""Entry point of `idle-agent api`: one command in, exactly one JSON object out on stdout.

Exit 0 with the command's object, or exit 1 with {"error": "<message>"} (plus "field" for a
configuration key at fault). Input, for the commands that take any, is one JSON object on stdin.
Whatever a command or a library prints goes to stderr, so stdout always parses."""
from __future__ import annotations

import argparse
import contextlib
import json
import sys

from idle_agent.config import Config


class ApiError(Exception):
    """A failure to report to the app as {"error": message, **extra}."""

    def __init__(self, message: str, **extra):
        super().__init__(message)
        self.extra = extra


class _Parser(argparse.ArgumentParser):
    def error(self, message):                       # argparse would print a usage and exit 2
        raise ApiError(f"idle-agent api: {message}")

    def exit(self, status=0, message=None):         # -h and friends
        raise ApiError((message or self.format_usage()).strip())


def load_config(tolerant: bool = False) -> Config:
    """The user's configuration. `tolerant`: an invalid file gives the defaults instead of an error,
    for the commands that must keep working while the file is broken (they are how it gets fixed)."""
    cfg, problem = Config.load_or_defaults()
    if problem and not tolerant:
        raise ApiError(f"Configuration error: {problem}")
    return cfg


def _commands() -> dict:
    """name → (handler, takes an ID, reads stdin). Handlers get (args, payload) and return a dict."""
    from idle_agent.api import settings, system, tasks
    return {
        "status": (system.status, False, False),
        "tasks": (tasks.list_tasks, False, False),
        "task": (tasks.show, True, False),
        "add": (tasks.add, False, True),
        "cancel": (tasks.cancel, True, False),
        "review": (tasks.review, True, True),
        "types": (tasks.types, False, False),
        "config": (settings.config, False, False),
        "config-set": (settings.config_set, False, True),
        "notion-token-set": (settings.notion_token_set, False, True),
        "notion-test": (settings.notion_test, False, False),
        "lessons": (system.lessons_list, False, False),
        "lessons-remove": (system.lessons_remove, True, False),
        "freeze-plan": (system.freeze_plan, False, False),
        "thaw": (system.thaw, False, False),
        "restart": (system.restart, False, True),
        "control": (system.control, False, True),
        "journal": (system.journal, False, False),
    }


def build_parser(commands: dict) -> argparse.ArgumentParser:
    parser = _Parser(prog="idle-agent api", add_help=False)
    sub = parser.add_subparsers(dest="command", parser_class=_Parser)
    for name, (_, takes_id, _stdin) in commands.items():
        p = sub.add_parser(name, add_help=False)
        if takes_id:
            p.add_argument("id")
        if name == "tasks":
            p.add_argument("--all", action="store_true")
        if name == "journal":
            p.add_argument("--since")
            p.add_argument("--limit", type=int)
    return parser


def _payload(stdin) -> dict:
    text = stdin.read()
    if not text.strip():
        return {}
    try:
        data = json.loads(text)
    except ValueError as e:
        raise ApiError(f"the input is not valid JSON: {e}") from e
    if not isinstance(data, dict):
        raise ApiError("the input must be one JSON object")
    return data


def run(argv: list[str], stdin) -> dict:
    commands = _commands()
    args = build_parser(commands).parse_args(argv)
    if args.command is None:
        raise ApiError("idle-agent api: which command? One of: " + ", ".join(commands))
    handler, _, reads_stdin = commands[args.command]
    return handler(args, _payload(stdin) if reads_stdin else {})


def main(argv: list[str] | None = None, stdin=None, stdout=None) -> int:
    stdin = stdin if stdin is not None else sys.stdin
    stdout = stdout if stdout is not None else sys.stdout
    code = 0
    with contextlib.redirect_stdout(sys.stderr):
        try:
            result = run(list(sys.argv[2:] if argv is None else argv), stdin)
        except ApiError as e:
            code, result = 1, {"error": str(e), **e.extra}
        except Exception as e:      # the app must always get JSON back, whatever went wrong
            code, result = 1, {"error": f"{type(e).__name__}: {e}"}
    stdout.write(json.dumps(result, ensure_ascii=False, default=str) + "\n")
    stdout.flush()
    return code
