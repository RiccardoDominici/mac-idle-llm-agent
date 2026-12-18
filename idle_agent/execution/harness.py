"""Run the harness (the OpenHands Software Agent SDK) once for one task, inside the sandbox, watching
its JSON events live (docs/design.md §5).

The SDK needs Python 3.12 and some 150 packages, the agent runs on the standard library of Python 3.10:
so the SDK lives in an environment of its own, `<data_dir>/openhands/venv` (install.sh creates it), and is
driven by one script, idle_agent/runner/openhands_runner.py. The request goes to its stdin, the events
come from its stdout; the script's docstring describes both. The user's own ~/.openhands is never read:
the SDK's home is `<data_dir>/openhands/home`.
"""
from __future__ import annotations

import dataclasses
import json
import os
import shlex
import subprocess
import threading
import time
import uuid
from pathlib import Path
from typing import Callable, Sequence

from idle_agent import leftovers
from idle_agent.config import Config
from idle_agent.execution import sandbox
from idle_agent.execution.stream import HarnessStream
from idle_agent.execution.toolwatch import GIVE_UP_S, ToolWatch
from idle_agent.execution.processes import clean_env, kill_group
from idle_agent.journal import folder as journal_folder

RUNNER = Path(__file__).resolve().parents[1] / "runner" / "openhands_runner.py"
REQUIREMENTS = RUNNER.with_name("requirements.txt")


@dataclasses.dataclass
class HarnessRun:
    end_reason: str            # "finished" | "time" | "loop" | "stopped" | "slow" | "tool" | "error"
    seconds: float
    steps: int
    tok_in: int
    tok_out: int
    last_text: str
    log: Path                   # raw JSONL of the harness (appended at every attempt)
    detail: str = ""         # loop description or error message
    rc: int | None = None
    context: int = 0           # tokens in the context of the last model call
    compactions: int = 0
    compactions_failed: int = 0
    slow_tps: float | None = None   # deltas per second that made the run end as "slow"


def home_dir(cfg: Config) -> Path:
    """What the SDK uses instead of ~/.openhands. Writable in the sandbox."""
    return Path(cfg.data_dir) / "openhands" / "home"


def venv_python(cfg: Config) -> Path:
    """The interpreter of the SDK's environment. Not writable in the sandbox."""
    return Path(cfg.data_dir) / "openhands" / "venv" / "bin" / "python"


def sessions_dir(cfg: Config, task_id: str) -> Path:
    return Path(cfg.data_dir) / "openhands" / "sessions" / task_id


def sdk_version() -> str:
    """The version of the SDK this code was written for, from the requirements install.sh installs."""
    for line in REQUIREMENTS.read_text().splitlines():
        name, _, version = line.partition("==")
        if name.strip() == "openhands-sdk":
            return version.strip()
    return ""


def session_exists(cfg: Config, task_id: str, session: str) -> bool:
    """Whether the SDK has saved this conversation (a folder named after the id, without dashes)."""
    return (sessions_dir(cfg, task_id) / session.replace("-", "") / "base_state.json").is_file()


def request(cfg: Config, task_id: str, prompt: str, work: Path, session: str) -> dict:
    """Everything the runner needs to know, from the configuration alone."""
    m = cfg.model
    return {"prompt": prompt, "session": session, "work": str(work), "home": str(home_dir(cfg)),
            "sessions_dir": str(sessions_dir(cfg, task_id)), "compact_at": cfg.compact_at(),
            "model": {"id": m.model_id, "base_url": m.server_url.rstrip("/") + "/v1", "max_tokens": int(m.max_tokens),
                      "sampling": dict(m.sampling), "thinking": m.thinking}}


def harness_command(cfg: Config) -> list[str]:
    """Overridable with IDLE_AGENT_HARNESS_CMD (tests use a fake harness). `-I`: the variables and the
    folder the model works in cannot change what Python imports."""
    return shlex.split(os.environ.get("IDLE_AGENT_HARNESS_CMD", "")) or [str(venv_python(cfg)), "-I", str(RUNNER)]


def run_harness(task_id: str, prompt: str, work: Path, cfg: Config, profile: Path, *,
              limit_s: float, should_stop: Callable[[], bool] | None = None,
              harness_cmd: Sequence[str] | None = None, stop_interval: float = 2.0,
              kill_grace: float = 2.0, session: str | None = None,
           progress: Callable[[float | None], None] | None = None, checkpoint=None,
           env_extra: dict[str, str] | None = None,
           on_event: Callable[..., None] | None = None, tool_give_up_s: float = GIVE_UP_S) -> HarnessRun:
    """`profile` must allow writes to work, home_dir(cfg) and sessions_dir(cfg, id).

    `session`: the harness session id; the same id again continues that conversation (resume).
    `progress`: called from the reader thread with the rolling tokens/s whenever it changes.
    `checkpoint`: a kv.Checkpointer; ticked at every stop poll that said "go on", closed when the harness ends.
    `env_extra`: variables the task type adds to the clean environment (tasks/base.py `environment`).
    `on_event`: called as on_event(name, **fields) with the journal events of the tool calls
    (execution/toolwatch.py: `tool_call`, `tool_call_timeout`), from the reader thread and from here.
    `tool_give_up_s`: how long after its tools were killed a call may still run before the harness is ended."""
    # everything about a task lives in its journal folder (docs/design.md §8-bis)
    log_dir = journal_folder(cfg.data_dir) / "tasks" / task_id
    log_dir.mkdir(parents=True, exist_ok=True)
    n = 1
    while (log_dir / f"harness-{n}.jsonl").exists():   # one file per attempt, never overwritten
        n += 1
    log = log_dir / f"harness-{n}.jsonl"
    home_dir(cfg).mkdir(parents=True, exist_ok=True)
    sessions_dir(cfg, task_id).mkdir(parents=True, exist_ok=True)
    cmd = sandbox.command(profile, harness_cmd or harness_command(cfg))
    asked = json.dumps(request(cfg, task_id, prompt, work, session or str(uuid.uuid4()))).encode()
    env = clean_env(env_extra)
    stream, in_loop = HarnessStream(), threading.Event()
    # one tool call may not run longer than this: its processes are killed, the harness goes on (toolwatch.py)
    tools = ToolWatch(cfg.tool_call_max_min * 60, on_event, give_up_s=tool_give_up_s)
    state: dict = {"loop": "", "slow": None, "tool": ""}
    rate: dict = {"value": None}

    def read(p: subprocess.Popen, out) -> None:
        for raw in p.stdout:
            out.write(raw)
            out.flush()
            stream.line(raw)
            tools.line(raw)
            if progress is not None and stream.tokens_per_s != rate["value"]:
                rate["value"] = stream.tokens_per_s
                progress(rate["value"])
            if not in_loop.is_set():
                d = stream.loop(cfg.loop_in_a_row, cfg.loop_total)
                if d:
                    state["loop"] = d
                    in_loop.set()

    reason = ""
    t0 = time.monotonic()
    with open(log, "ab") as out, open(log.with_suffix(".err"), "ab") as err:
        p = subprocess.Popen(cmd, cwd=str(work), env=env, stdin=subprocess.PIPE,
                             stdout=subprocess.PIPE, stderr=err, start_new_session=True)
        leftovers.record(cfg.data_dir, "harness", p.pid)
        reader = threading.Thread(target=read, args=(p, out), daemon=True)
        reader.start()
        try:
            p.stdin.write(asked)
            p.stdin.close()
        except OSError:          # it died before reading: the exit code and the .err file say why
            pass
        next_stop_check = t0
        try:
            while p.poll() is None:
                now = time.monotonic()
                if in_loop.is_set():
                    reason = "loop"
                elif now - t0 > limit_s:
                    reason = "time"
                elif now >= next_stop_check:
                    next_stop_check = now + stop_interval
                    if should_stop is not None and should_stop():
                        reason = "stopped"
                    elif checkpoint is not None:      # never started once a stop was seen
                        checkpoint.tick(stream.context)
                if not reason:
                    # thrashing under memory pressure: the model still answers, at a fraction of a token
                    # per second. Going on would take hours and keep the Mac unusable (docs/design.md §5)
                    state["slow"] = stream.slow_rate(cfg.min_generation_tps, cfg.slow_window_s)
                    if state["slow"] is not None:
                        reason = "slow"
                if not reason:
                    state["tool"] = tools.poll(p.pid)
                    if state["tool"]:
                        reason = "tool"
                if reason:
                    break
                in_loop.wait(0.1)
        finally:
            if checkpoint is not None:
                checkpoint.close()
            if p.poll() is None:
                kill_group(p, kill_grace)
            else:
                kill_group(p, 0)        # leftovers of a harness that exited by itself
            leftovers.remove(cfg.data_dir, "harness")
            reader.join(10)
            if not reader.is_alive():
                p.stdout.close()
    seconds = time.monotonic() - t0
    detail = ""
    if not reason and in_loop.is_set():
        reason = "loop"
    if reason == "loop":
        detail = state["loop"]
    elif reason == "tool":
        detail = state["tool"]
    elif reason == "slow":
        detail = (f"{state['slow']:.1f} tokens/s over the last {cfg.slow_window_s:.0f} s, "
                  f"minimum {cfg.min_generation_tps:g}")
    elif not reason:
        if p.returncode != 0 or stream.error or not stream.settled:
            reason = "error"
            detail = stream.error or (f"the harness exited with code {p.returncode}" if p.returncode
                                          else "the harness exited without finishing")
        else:
            reason = "finished"
    return HarnessRun(reason, round(seconds, 1), stream.steps, stream.tok_in, stream.tok_out,
                      stream.last_text, log, detail, p.returncode, stream.context,
                      stream.compactions, stream.compactions_failed,
                      state["slow"] if reason == "slow" else None)
