"""The agent itself, for the app: is it running, restart it, the menu's four requests, the journal,
the lessons, and the freezing of apps (what would be frozen now; thaw)."""
from __future__ import annotations

import re
import subprocess
from pathlib import Path

from idle_agent import launchd, lessons, status as st
from idle_agent.api import configfile
from idle_agent.api.main import ApiError, load_config
from idle_agent.config import APP_NAME, LAUNCHD_LABELS, Config
from idle_agent.journal import Journal, default_folder, folder as journal_folder

AGENT_LABEL = LAUNCHD_LABELS[0]         # the LaunchAgent of the main loop, as install.sh installs it
JOURNAL_LIMIT = 200


def version() -> str:
    try:
        from importlib import metadata
        return metadata.version(APP_NAME)
    except Exception:
        pass
    try:                                    # a checkout that was not installed with pip
        text = (Path(__file__).resolve().parents[2] / "pyproject.toml").read_text(encoding="utf-8")
        return re.search(r'^version\s*=\s*"([^"]+)"', text, re.MULTILINE).group(1)
    except Exception:
        return "unknown"


def status(args, payload) -> dict:
    cfg, problem = Config.load_or_defaults()
    pid = launchd.pid(AGENT_LABEL)
    return {"status": st.read_raw(cfg.status_file), "agent_running": pid is not None, "agent_pid": pid,
            "app_version": version(), "config_path": str(configfile.path()), "data_dir": str(cfg.data_dir),
            "config_error": problem}


def restart(args, payload) -> dict:
    """`launchctl kickstart -k` of the main loop: launchd kills it and starts it again at once.
    Refused while it works, unless `force`. A forced restart loses nothing but the work in progress:
    when the agent starts it stops the model and the harness that the old one left, thaws the apps, and puts the
    task that was running back to Queued (Agent.recover)."""
    force = payload.get("force", False)
    if not isinstance(force, bool):
        raise ApiError("'force' must be true or false", field="force")
    cfg = load_config(tolerant=True)
    current = st.read(cfg.status_file)
    busy = st.busy(current)
    if busy and not force:
        task = (current.get("task") or {}).get("title", "")
        return {"ok": False, "message": f"The agent is {current['phase']}" + (f" ({task})" if task else "")
                + ": not restarted. Stop it first, or force the restart (the running task goes back to the queue)."}
    try:
        r = launchd.kickstart(AGENT_LABEL)
    except (OSError, subprocess.SubprocessError) as e:
        return {"ok": False, "message": f"launchctl could not be run: {e}"}
    if r.returncode != 0:
        detail = (r.stderr or r.stdout or "").strip() or f"exit code {r.returncode}"
        return {"ok": False, "message": f"launchctl refused ({detail}). Is the agent installed? Run ./install.sh."}
    return {"ok": True, "message": "Agent restarted" + (": the task that was running goes back to the queue."
                                                        if busy else ".")}


def control(args, payload) -> dict:
    action = payload.get("action")
    if action not in st.CONTROL_ACTIONS:
        raise ApiError(f"'action' must be one of: {', '.join(st.CONTROL_ACTIONS)}", field="action")
    st.control(load_config(tolerant=True).data_dir, action)
    return {"ok": True}


def journal(args, payload) -> dict:
    """The most recent events (200 unless --limit), oldest first, optionally only those since --since."""
    from idle_agent.timeutil import instant
    if args.since and instant(args.since) is None:
        raise ApiError(f"--since must be an ISO-8601 time, not '{args.since}'")
    if args.limit is not None and args.limit < 0:
        raise ApiError("--limit must be 0 or more")
    limit = JOURNAL_LIMIT if args.limit is None else args.limit
    return {"events": Journal(default_folder(load_config())).read_range(since=args.since, limit=limit)}


# ---------------------------------------------------------------- lessons
def lessons_list(args, payload) -> dict:
    cfg = load_config()
    rows = []
    for r in lessons.summary(cfg, default_folder(cfg)):
        s = r["stats"] or {}
        rows.append({"id": r["id"], "type": r["type"], "created": r["created"], "source_task": r["source_task"],
                     "text": r["text"], "active": bool(r["active"]),
                     "before": {"passed": s.get("before_passed", 0), "total": s.get("before_total", 0)},
                     "after": {"passed": s.get("after_passed", 0), "total": s.get("after_total", 0)},
                     "verdict": r["stats_text"]})
    return {"lessons": rows}


def lessons_remove(args, payload) -> dict:
    if not lessons.remove(load_config(), args.id):
        raise ApiError(f"Lesson not found: {args.id}")
    return {"ok": True}


# ---------------------------------------------------------------- freezing apps
def _freezer(cfg):
    from idle_agent.freeze.freezer import Freezer
    return Freezer(cfg)


def _app(a) -> dict:
    return {"app": a.name, "bundle_id": a.bundle_id, "processes": len(a.procs), "rss_mb": round(a.rss_kb / 1024)}


def freeze_plan(args, payload) -> dict:
    """Read-only: what a freeze would do right now. Nothing is ever stopped from here."""
    cfg = load_config()
    plan = _freezer(cfg).plan()
    return {"enabled": bool(cfg.freeze_apps),
            "freeze": [_app(a) for a in plan.freeze],
            "keep": [{**_app(a), "reason": a.reason, "source": a.source} for a in plan.excluded],
            "blocked": plan.blocked}


def thaw(args, payload) -> dict:
    """Safe at any time, and with a broken configuration too: frozen apps must never wait for a fix."""
    from idle_agent.freeze import freezer
    data_dir = load_config(tolerant=True).data_dir
    done = freezer.thaw(data_dir, "idle-agent api thaw", Journal(journal_folder(data_dir)))
    if done is None:
        return {"ok": True, "thawed": 0, "still_stopped": 0}
    return {"ok": not done["still_stopped"], "thawed": done["count"], "still_stopped": done["still_stopped"]}
