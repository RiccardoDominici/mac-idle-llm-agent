#!/usr/bin/env python3
"""Checks the app's translations before a build; with --keys, prints the texts to translate.

Every L("…") text in Sources/ must be in every Resources/<lang>.lproj/Localizable.strings (English
excepted: its keys are the texts) with the same placeholders, so that no language shows English by
accident or crashes on a placeholder of the wrong kind. Texts that come from the agent (ids such as
"type.generic.label", "config.model.thinking.doc") are optional: when missing, the agent's English
is shown. Exit status 1 on any error; stale keys are reported but allowed.
"""
import json
import re
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
SOURCES = HERE / "Sources"
RESOURCES = HERE / "Resources"
AGENT_TEXT_PREFIXES = ("type.", "config.", "section.")

# a Swift string literal right after L( ; escapes are kept so they can be decoded below
CALL = re.compile(r'(?<![A-Za-z0-9_.])L\(\s*"((?:[^"\\\n]|\\.)*)"')
SPEC = re.compile(r"%(?:(\d+)\$)?[-+ 0#']*\d*(?:\.\d+)?(?:hh|h|ll|l|q|z|t|j|L)?([@dDiuUxXoOfFeEgGaAcCsSp%])")


def swift_unescape(text: str) -> str:
    simple = {"n": "\n", "t": "\t", '"': '"', "'": "'", "\\": "\\", "0": "\0", "r": "\r"}
    out, i = [], 0
    while i < len(text):
        if text[i] == "\\" and i + 1 < len(text):
            nxt = text[i + 1]
            if nxt in simple:
                out.append(simple[nxt]); i += 2; continue
            if nxt == "u":
                end = text.index("}", i)
                out.append(chr(int(text[i + 3:end], 16))); i = end + 1; continue
            if nxt == "(":
                raise ValueError("interpolation")
        out.append(text[i]); i += 1
    return "".join(out)


def source_keys() -> tuple[dict[str, str], list[str]]:
    keys, errors = {}, []
    for path in sorted(SOURCES.glob("*.swift")):
        for lineno, line in enumerate(path.read_text().splitlines(), 1):
            if line.lstrip().startswith("//"):
                continue
            for match in CALL.finditer(line):
                where = f"{path.name}:{lineno}"
                try:
                    keys.setdefault(swift_unescape(match.group(1)), where)
                except ValueError:
                    errors.append(f"{where}: L() takes a format string, not an interpolation: use %1$@ and arguments")
    return keys, errors


def placeholders(text: str) -> list[tuple[int, str]]:
    found, order = [], 0
    for match in SPEC.finditer(text):
        if match.group(2) == "%":
            continue
        order += 1
        conv = match.group(2).lower().replace("i", "d").replace("u", "d")
        found.append((int(match.group(1)) if match.group(1) else order, "@" if conv == "s" else conv))
    return sorted(found)


def load(path: Path) -> dict[str, str]:
    out = subprocess.run(["plutil", "-convert", "json", "-o", "-", str(path)], capture_output=True, text=True)
    if out.returncode != 0:
        raise ValueError(out.stderr.strip() or out.stdout.strip())
    return json.loads(out.stdout)


def main() -> int:
    keys, errors = source_keys()
    if "--keys" in sys.argv:
        print(json.dumps(sorted(keys), ensure_ascii=False, indent=1))
        return 1 if errors else 0
    warnings = []
    for lproj in sorted(RESOURCES.glob("*.lproj")):
        table_path = lproj / "Localizable.strings"
        lang = lproj.stem
        try:
            table = load(table_path)
        except (ValueError, FileNotFoundError) as problem:
            errors.append(f"{lang}: {table_path.name} does not parse: {problem}")
            continue
        if lang == "en":
            continue
        for key, where in keys.items():
            if key not in table:
                errors.append(f"{lang}: missing translation of {key!r} ({where})")
            elif placeholders(table[key]) != placeholders(key):
                errors.append(f"{lang}: placeholders differ for {key!r}: {table[key]!r}")
        for key, value in table.items():
            if key in keys:
                continue
            # agent texts are shown as they are, never used as a format: a "%" in them is just a percent sign
            if not key.startswith(AGENT_TEXT_PREFIXES):
                warnings.append(f"{lang}: unused key {key!r}")
    for line in warnings:
        print("warning:", line, file=sys.stderr)
    for line in errors:
        print("error:", line, file=sys.stderr)
    if not errors:
        langs = sorted(p.stem for p in RESOURCES.glob("*.lproj"))
        print(f"translations: {len(keys)} texts, languages {', '.join(langs)}: complete")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
