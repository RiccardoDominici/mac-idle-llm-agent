"""Run pi once for one task, inside the sandbox, watching its JSON stream live (docs/design.md §5).

pi does not use ~/.pi/agent: it gets a private agent dir (cfg.data_dir/pi-agent) holding only a
models.json and a settings.json written from our config. Reason (measured): with read access to
~/.pi/agent/auth.json denied pi hangs at start, and with the private dir the sandbox does not have to
make ~/.pi/agent writable at all; and the agent runs the same way whatever the user's pi setup is.
"""
from __future__ import annotations

import dataclasses
import json
import os
import shlex
import subprocess
import threading
import time
from pathlib import Path
from typing import Callable, Sequence

from idle_agent import leftovers
from idle_agent.config import Config
from idle_agent.execution import sandbox
from idle_agent.execution.stream import PiStream
from idle_agent.execution.toolwatch import GIVE_UP_S, ToolWatch
from idle_agent.execution.processes import clean_env, kill_group
from idle_agent.journal import folder as journal_folder

PI_FLAGS = ("-p", "--mode", "json", "-nc", "-ne", "-ns", "-np", "--no-mcp", "--no-approve", "--no-themes")


@dataclasses.dataclass
class PiRun:
    end_reason: str            # "finished" | "time" | "loop" | "stopped" | "slow" | "tool" | "error"
    seconds: float
    steps: int
    tok_in: int
    tok_out: int
    last_text: str
    log: Path                   # raw JSONL of pi (appended at every attempt)
    detail: str = ""         # loop description or error message
    rc: int | None = None
    context: int = 0           # tokens in the context of the last model call
    compactions: int = 0
    compactions_failed: int = 0
    slow_tps: float | None = None   # deltas per second that made the run end as "slow"


def agent_dir(cfg: Config) -> Path:
    return Path(cfg.data_dir) / "pi-agent"


def sessions_dir(cfg: Config, task_id: str) -> Path:
    return Path(cfg.data_dir) / "pi-sessions" / task_id


def models_json(cfg: Config) -> dict:
    """pi's models.json for the configured local model: one OpenAI-compatible provider at
    <server_url>/v1 with one model (schema: pi's docs/models-configuration.md)."""
    m = cfg.model
    model = {"id": m.pi_model_id, "name": m.pi_model_name or m.pi_model_id, "contextWindow": int(m.context_window),
             "maxTokens": int(m.max_tokens), "reasoning": m.thinking != "off"}
    if m.sampling:
        model["samplingParams"] = dict(m.sampling)
    return {"providers": {m.pi_provider: {"baseUrl": m.server_url.rstrip("/") + "/v1", "api": "openai-completions",
                                          "apiKey": "none", "models": [model]}}}


def settings_json(cfg: Config) -> dict:
    """pi's settings.json: the configured model as default, its thinking level, and the compaction thresholds
    (docs/design.md §5-bis: pi's own defaults, reserve 16384 / keep 20000, suit much larger windows)."""
    reserve, keep_recent = cfg.compaction()
    return {"defaultProvider": cfg.model.pi_provider, "defaultModel": cfg.model.pi_model_id,
            "defaultThinkingLevel": cfg.model.thinking,
            "compaction": {"enabled": True, "reserveTokens": int(reserve), "keepRecentTokens": int(keep_recent)}}


def prepare_agent_dir(cfg: Config) -> Path:
    """(Re)write the private agent dir from the config alone: models.json and settings.json.
    The user's own ~/.pi/agent is never read, so it cannot change what the agent runs with."""
    dest = agent_dir(cfg)
    dest.mkdir(parents=True, exist_ok=True)
    (dest / "models.json").write_text(json.dumps(models_json(cfg), indent=1))
    (dest / "settings.json").write_text(json.dumps(settings_json(cfg), indent=1))
    return dest


def pi_command(cfg: Config) -> list[str]:
    """Overridable with IDLE_AGENT_PI_CMD (tests use a fake pi)."""
    return shlex.split(os.environ.get("IDLE_AGENT_PI_CMD", "")) or ["pi"]


def run_pi(task_id: str, prompt: str, work: Path, cfg: Config, profile: Path, *,
              limit_s: float, should_stop: Callable[[], bool] | None = None,
              pi_cmd: Sequence[str] | None = None, stop_interval: float = 2.0,
              kill_grace: float = 2.0, session: str | None = None,
           progress: Callable[[float | None], None] | None = None, checkpoint=None,
           env_extra: dict[str, str] | None = None,
           on_event: Callable[..., None] | None = None, tool_give_up_s: float = GIVE_UP_S) -> PiRun:
    """`profile` must allow writes to work, agent_dir(cfg) and sessions_dir(cfg, id).

    `session`: pi session id; the same id again continues that conversation (resume).
    `progress`: called from the reader thread with the rolling tokens/s whenever it changes.
    `checkpoint`: a kv.Checkpointer; ticked at every stop poll that said "go on", closed when pi ends.
    `env_extra`: variables the task type adds to the clean environment (tasks/base.py `environment`).
    `on_event`: called as on_event(name, **fields) with the journal events of the tool calls
    (execution/toolwatch.py: `tool_call`, `tool_call_timeout`), from the reader thread and from here.
    `tool_give_up_s`: how long after its tools were killed a call may still run before pi is ended."""
    # everything about a task lives in its journal folder (docs/design.md §8-bis)
    log_dir = journal_folder(cfg.data_dir) / "tasks" / task_id
    log_dir.mkdir(parents=True, exist_ok=True)
    n = 1
    while (log_dir / f"pi-{n}.jsonl").exists():   # one file per attempt, never overwritten
        n += 1
    log = log_dir / f"pi-{n}.jsonl"
    agent = prepare_agent_dir(cfg)
    sessions = sessions_dir(cfg, task_id)
    sessions.mkdir(parents=True, exist_ok=True)
    cmd = sandbox.command(profile, [*(pi_cmd or pi_command(cfg)), *PI_FLAGS, "--thinking", cfg.model.thinking,
                                    "--model", cfg.model.pi_model,
                                    "--session-dir", str(sessions),
                                    *(("--session-id", session) if session else ()), prompt])
    env = clean_env({**(env_extra or {}), "PI_CODING_AGENT_DIR": str(agent)})
    stream, in_loop = PiStream(), threading.Event()
    # one tool call may not run longer than this: its processes are killed, pi goes on (toolwatch.py)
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
        p = subprocess.Popen(cmd, cwd=str(work), env=env, stdin=subprocess.DEVNULL,
                             stdout=subprocess.PIPE, stderr=err, start_new_session=True)
        leftovers.record(cfg.data_dir, "pi", p.pid)
        reader = threading.Thread(target=read, args=(p, out), daemon=True)
        reader.start()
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
                kill_group(p, 0)        # leftovers of a pi that exited by itself
            leftovers.remove(cfg.data_dir, "pi")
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
            detail = stream.error or (f"pi exited with code {p.returncode}" if p.returncode
                                          else "pi exited without finishing")
        else:
            reason = "finished"
    return PiRun(reason, round(seconds, 1), stream.steps, stream.tok_in, stream.tok_out,
                      stream.last_text, log, detail, p.returncode, stream.context,
                      stream.compactions, stream.compactions_failed,
                      state["slow"] if reason == "slow" else None)
