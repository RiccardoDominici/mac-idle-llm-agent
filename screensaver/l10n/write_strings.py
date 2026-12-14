#!/usr/bin/env python3
"""Merges translations given as JSON ({english_or_id: translation}) into Resources/<lang>.lproj.

    python3 screensaver/l10n/write_strings.py it ui.it.json agent-texts.it.json

Existing entries are kept unless a JSON file gives a new value; the table is written sorted, UI texts
first, then the agent's texts (type., config., section.), escaped for the .strings format.
Run screensaver/l10n_check.py afterwards (build.sh does).
"""
import json
import subprocess
import sys
from pathlib import Path

RESOURCES = Path(__file__).resolve().parent.parent / "Resources"
AGENT_PREFIXES = ("type.", "config.", "section.")


def quote(text: str) -> str:
    return '"' + text.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n").replace("\t", "\\t") + '"'


def main() -> int:
    if len(sys.argv) < 3:
        print(__doc__.strip(), file=sys.stderr)
        return 2
    lang, sources = sys.argv[1], sys.argv[2:]
    path = RESOURCES / f"{lang}.lproj" / "Localizable.strings"
    table = {}
    if path.exists():
        out = subprocess.run(["plutil", "-convert", "json", "-o", "-", str(path)], capture_output=True, text=True, check=True)
        table = json.loads(out.stdout)
    for source in sources:
        table.update(json.loads(Path(source).read_text()))
    ui = sorted(k for k in table if not k.startswith(AGENT_PREFIXES))
    agent = sorted(k for k in table if k.startswith(AGENT_PREFIXES))
    lines = [f"/* Idle Agent: {lang}. Keys are the English texts (see Sources/Localization.swift). */", ""]
    lines += [f"{quote(k)} = {quote(table[k])};" for k in ui]
    lines += ["", "/* Texts written by the agent (screensaver/l10n/agent_texts.py) */", ""]
    lines += [f"{quote(k)} = {quote(table[k])};" for k in agent]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"{path}: {len(table)} entries")
    return 0


if __name__ == "__main__":
    sys.exit(main())
