"""The configuration file as the user wrote it: raw JSON in, raw JSON out. Nothing is expanded and no
default is filled in, so what is written back is the user's file with only the requested keys
changed: `_comment*` keys and the order of the keys are kept.

A change is written only after the whole result has been accepted by Config.from_dict, the same
validation the agent applies when it starts."""
from __future__ import annotations

import copy
import json
import os
import re
import stat
from pathlib import Path

from idle_agent import atomic
from idle_agent.api import fields
from idle_agent.config import Config, ConfigError, default_config_file

BACKUP_SUFFIX = ".bak-app"
NEW_FILE_MODE = 0o600


class ChangeError(Exception):
    """A change was refused; `field` is the dotted key at fault ("" when it cannot be told)."""

    def __init__(self, message: str, field: str = ""):
        super().__init__(message)
        self.field = field


def path() -> Path:
    return default_config_file()


def without_comments(data: dict) -> dict:
    """The same object without the keys starting with "_" (comments), at the top level and in the sections."""
    return {k: (without_comments(v) if isinstance(v, dict) and k in fields._CLASSES else v)
            for k, v in data.items() if not k.startswith("_")}


def apply(raw: dict, changes: dict) -> tuple[dict, list[str]]:
    """A copy of `raw` with `changes` ({"dotted.key": value}) applied, and the keys whose value really
    changed. A None value removes the key (back to its default). Raises ChangeError naming the key."""
    if not isinstance(changes, dict):
        raise ChangeError('"changes" must be an object of {"dotted.key": value}')
    out = copy.deepcopy(raw)
    changed: list[str] = []
    for key, value in changes.items():
        field = fields.BY_KEY.get(key) if isinstance(key, str) else None
        if field is None:
            raise ChangeError(f"unknown configuration key '{key}'", str(key))
        problem = fields.check_value(field, value)
        if problem:
            raise ChangeError(f"'{key}' {problem}", key)
        if field.type == "int" and isinstance(value, float):
            value = int(value)
        section, _, name = key.rpartition(".")
        target = out
        if section:
            if not isinstance(out.get(section, {}), dict):
                raise ChangeError(f"'{section}' must be an object", key)
            target = out.get(section, {})
        before = target.get(name, _MISSING)
        if value is None:
            if before is _MISSING:
                continue
            del target[name]
        else:
            if before is not _MISSING and before == value and type(before) is type(value):
                continue
            target[name] = value
            if section:
                out[section] = target
        changed.append(key)
    return out, changed


_MISSING = object()
_QUOTED_KEY = re.compile(r"'([A-Za-z_]+(?:\.[A-Za-z_]+)?)'")


def validate(data: dict, changed: list[str]) -> Config:
    """The Config the agent would build from `data`; ChangeError (with the key at fault, as far as
    the message tells) when it would refuse it."""
    try:
        return Config.from_dict(data)
    except ConfigError as e:
        text = str(e)
        named = [k for k in _QUOTED_KEY.findall(text) if k in fields.BY_KEY]
        named += [k for k in ("notion.mapping", "report.mapping") if text.startswith(k)]
        culprit = next((k for k in named if k in changed), "") or (named[0] if named else "") \
            or (changed[0] if len(changed) == 1 else "")
        raise ChangeError(text, culprit) from e


def write(data: dict, f: Path | None = None) -> Path:
    """Write `data` as the configuration file: temp file in the same folder + rename, with the mode
    the file had (600 for a new one). The previous file is first copied to `<name>.bak-app` (only
    the last one is kept). A symlinked configuration is written where the link points."""
    f = Path(f) if f else path()
    f = Path(os.path.realpath(f))
    mode = NEW_FILE_MODE
    if f.exists():
        mode = stat.S_IMODE(f.stat().st_mode)
        atomic.write(f.with_name(f.name + BACKUP_SUFFIX), f.read_bytes(), mode=mode)
    atomic.write(f, json.dumps(data, ensure_ascii=False, indent=2) + "\n", mode=mode, sync=True)
    return f
