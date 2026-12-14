"""Wiring of the real pieces (queue, sensors, model server, executor, journal) for the commands
`idle-agent run` (the main loop, started by launchd) and `idle-agent run-task ID` (one task now, by hand)."""
from __future__ import annotations

import logging
import os
from pathlib import Path

from idle_agent.agent import Agent, Dependencies
from idle_agent.queue.base import Queue
from idle_agent.queue.local import LocalQueue
from idle_agent.queue.notion import NotionQueue, client_from_config
from idle_agent.config import Config
from idle_agent.journal import Journal, folder as journal_folder
from idle_agent import memtop
from idle_agent.execution import kv
from idle_agent.execution.run_task import run_task
from idle_agent.freeze.freezer import Freezer
from idle_agent.model import State
from idle_agent.presence import idle_s, read_sensors
from idle_agent.server import ModelServer


def open_queue(cfg: Config) -> Queue:
    """IDLE_AGENT_DB (tests) → that SQLite file only. Otherwise the SQLite queue in the data dir, mirrored
    to Notion when a data source and a token are configured; without them everything works locally."""
    if os.environ.get("IDLE_AGENT_DB"):
        return LocalQueue(Path(os.environ["IDLE_AGENT_DB"]))
    Path(cfg.data_dir).mkdir(parents=True, exist_ok=True)
    mirror = LocalQueue(Path(cfg.data_dir) / "queue.sqlite")
    return NotionQueue(mirror, client=client_from_config(cfg), pending_file=Path(cfg.data_dir) / "notion-pending.json")


def _server(cfg: Config, journal: Journal) -> ModelServer:
    if kv.enabled(cfg) and kv.own_directory(cfg):
        kv.directory(cfg).mkdir(parents=True, exist_ok=True)     # llama-server wants --slot-save-path to exist
    return ModelServer(kv.server_cmd(cfg), cfg.model.server_url, journal.log_server(),
                       startup_max_s=cfg.model.start_timeout_s, data_dir=Path(cfg.data_dir))


def configure_logging(cfg: Config) -> None:
    d = journal_folder(cfg.data_dir)
    d.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(level=logging.INFO, filename=str(d / "agent.log"),
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")


def real_agent(cfg: Config) -> Agent:
    from idle_agent.report import Reporter, client_from_config as report_client
    journal = Journal(journal_folder(cfg.data_dir))
    queue = open_queue(cfg)
    reporter = Reporter(cfg, queue, journal, report_client(cfg))
    deps = Dependencies(sensors=lambda: read_sensors(cfg), run=run_task, server=_server(cfg, journal),
                     report=reporter.maybe_publish, idle=idle_s, freezer=Freezer(cfg, journal),
                     memory_top=memtop.begin)
    return Agent(cfg, queue, deps, journal)


def run_now(cfg: Config, id_: str) -> int:
    """Run one queued task now, ignoring the presence rules (manual test). Still stops if
    STOP_NOW appears, and frees the model at the end."""
    agent = real_agent(cfg)
    c = agent.queue.read(id_)
    if c is None:
        print(f"Task {id_} not found.")
        return 1
    if c.state not in (State.QUEUED, State.FAILED):
        print(f"The task is '{c.state.value}': only Queued or Failed tasks can be run.")
        return 1
    from idle_agent import lock, status as st
    current = st.read(cfg.status_file)
    if st.busy(current):
        print(f"The agent is busy right now ({current['phase']}): wait for it to finish, or press Stop now first.")
        return 1
    other = lock.acquire(cfg.data_dir)
    if other is not None:
        print(f"Another run-task is in progress (pid {other}).")
        return 1
    server = agent.deps.server

    def should_stop() -> bool:      # polled every couple of seconds: also keeps status.json fresh
        agent.heartbeat()
        idle = idle_s()
        if idle is not None and idle < 5:
            agent._thaw("user input")            # the run goes on; the apps are the user's again
        return st.stop_now_file(cfg.data_dir).exists()

    try:
        agent.journal.write("manual_run", task=c.id)
        agent.status["manual"] = True
        agent._publish("starting", f"manual run: starting the model for {c.title}", c)
        agent._freeze(read_sensors(cfg))          # only if the user is not typing (e.g. `sleep 30; idle-agent run-task ID`)
        print("Starting the model…", flush=True)
        if not server.start(should_stop):
            print("The model did not start: see", agent.journal.log_server())
            return 1
        c.state = State.RUNNING
        agent.queue.update(c)
        agent._publish("working", "manual run", c)
        print(f"Running {c.id} ({c.type.value}): {c.title}", flush=True)
        done = run_task(c, cfg, should_stop, progress=agent.set_rate)
        agent.queue.update(done)
        agent.journal.write("task_finished", task=done.id, state=done.state.value, outcome=done.outcome,
                             result=done.result, duration_min=done.duration_min, manual=True)
        print(f"State: {done.state.value}\nOutcome: {done.outcome}\nResult: {done.result}")
        return 0 if done.state in (State.DONE, State.NEEDS_REVIEW) else 2
    finally:
        agent._thaw("manual run finished")
        server.stop()
        agent.status["manual"] = False
        agent._publish("idle", "manual run finished")
        lock.release(cfg.data_dir)
        print("Model stopped.")

