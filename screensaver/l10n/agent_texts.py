#!/usr/bin/env python3
"""Prints, as JSON, the agent's English texts that the app shows and can translate.

The task types (`idle-agent api types`) and the settings fields (`idle-agent api config`) are written
by the agent in English. The app looks each one up under a stable id ("type.generic.label",
"config.model.thinking.doc", "section.Model") in Localizable.strings and shows the English when the
id is missing. Run this after changing those texts in the agent, and translate what is new:

    python3 screensaver/l10n/agent_texts.py > /tmp/agent-texts.json
"""
import json
import subprocess
import sys

TYPE_FIELDS = ("label", "description", "output", "folder_help", "instructions_help", "instructions_example")


def api(command: str) -> dict:
    out = subprocess.run(["idle-agent", "api", command], input="{}", capture_output=True, text=True, check=True)
    return json.loads(out.stdout)


def main() -> int:
    texts = {}
    for kind in api("types")["types"]:
        for field in TYPE_FIELDS:
            if kind.get(field):
                texts[f"type.{kind['name']}.{field}"] = kind[field]
    sections = set()
    for field in api("config")["fields"]:
        texts[f"config.{field['key']}.label"] = field["label"]
        if field.get("doc"):
            texts[f"config.{field['key']}.doc"] = field["doc"]
        sections.add(field["section"])
    for section in sorted(sections):
        texts[f"section.{section}"] = section
    json.dump(texts, sys.stdout, ensure_ascii=False, indent=1)
    print()
    return 0


if __name__ == "__main__":
    sys.exit(main())
