"""The configuration for the app: read it with the description of every key, change keys, save the
Notion token, test the Notion connection. The token itself is never returned, printed or logged:
the configuration only holds the path of its file."""
from __future__ import annotations

import os
from pathlib import Path

from idle_agent import atomic
from idle_agent.api import configfile, fields
from idle_agent.api.main import ApiError, load_config
from idle_agent.config import ConfigError, read_file


def _error(raw: dict) -> str | None:
    try:
        configfile.validate(raw, [])
    except configfile.ChangeError as e:
        return str(e)
    return None


def config(args, payload) -> dict:
    """The file as the user wrote it (no defaults filled in, nothing expanded; the defaults are in
    `fields`), without its comment keys. Works with an invalid file too: `config_error` says why."""
    try:
        raw = read_file()
        problem = _error(raw)
    except ConfigError as e:
        raw, problem = {}, str(e)
    return {"config": configfile.without_comments(raw), "fields": [f.to_dict() for f in fields.FIELDS],
            "path": str(configfile.path()), "config_error": problem}


def config_set(args, payload) -> dict:
    if "changes" not in payload:
        raise ApiError('the input must be {"changes": {"dotted.key": value, ...}}')
    try:
        raw = read_file()
    except ConfigError as e:
        raise ApiError(f"{e}. Fix the file by hand first: it cannot be changed key by key.") from e
    try:
        new, changed = configfile.apply(raw, payload["changes"])
        configfile.validate(new, changed)
    except configfile.ChangeError as e:
        raise ApiError(str(e), field=e.field) from e
    if changed:
        configfile.write(new)
    return {"ok": True, "config": configfile.without_comments(new),
            "restart_needed": any(fields.BY_KEY[k].restart_needed for k in changed), "changed": changed}


def notion_token_set(args, payload) -> dict:
    """Write the token to `notion.token_file` (mode 600; its folder, when created here, 700)."""
    token = payload.get("token")
    if not isinstance(token, str) or not token.strip():
        raise ApiError("'token' must be a non-empty string", field="token")
    token = token.strip()
    if any(c.isspace() for c in token):
        raise ApiError("the token must not contain spaces or line breaks", field="token")
    f = Path(os.path.realpath(Path(load_config().notion.token_file).expanduser()))
    f.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    atomic.write(f, token + "\n", mode=0o600)
    return {"ok": True}


NOTION_TRANSPORT = None          # None = the real HTTP transport; the tests put a fake one here


def notion_test(args, payload) -> dict:
    """One real, read-only call to Notion: the same check `idle-agent doctor` makes for the queue."""
    from idle_agent.doctor import probe_notion_queue
    probe = probe_notion_queue(load_config(), NOTION_TRANSPORT)
    check = probe.check
    if not probe.configured and probe.token_present:
        message = "Notion is not configured (notion.data_source_id is empty): the queue is local only."
    else:
        message = check.detail if check.ok or not check.hint else f"{check.detail}. Fix: {check.hint}"
    return {"ok": bool(check.ok and probe.configured), "token_present": probe.token_present,
            "database_title": probe.title, "missing_columns": probe.missing, "message": message}
