#!/usr/bin/env python3
"""Manual end-to-end smoke test with the REAL model. Not part of the unit suite.

    python3 tests/manual_e2e.py

Starts the configured model server only if no llama-server is running (otherwise it reuses the one answering on
cfg.model.server_url and leaves it alone), runs one small "cleanup" task through run_task
(real harness, real sandbox), prints the result and stops the server it started. Whole run capped at
about 10 minutes; nothing is retried.
"""
import json
import os
import shlex
import signal
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from idle_agent.config import Config                      # noqa: E402
from idle_agent.execution import harness               # noqa: E402
from idle_agent.execution.run_task import run_task   # noqa: E402
from idle_agent.execution.stream import HarnessStream           # noqa: E402
from idle_agent.model import Task, TaskType              # noqa: E402

TOTAL_LIMIT_S = 540
SERVER_WAIT_S = 330
# A few files worth a remark each: the cleanup check wants at least three suggestions naming real paths.
SAMPLE_FILES = {
    "report-2019.txt": "Quarterly report, 2019.\n" * 40,
    "report-2019 copy.txt": "Quarterly report, 2019.\n" * 40,
    "notes.md": "# Notes\nTODO: move these notes to the wiki\nFIXME: the address below is out of date\n",
    "build/output.tmp": "temporary build output\n" * 200,
    "backup/data.bak": "old backup\n" * 300,
    "src/main.py": "print('hello')  # TODO remove this greeting\n",
}


def healthy(url: str) -> bool:
    try:
        with urllib.request.urlopen(url + "/health", timeout=5) as r:
            return json.loads(r.read()).get("status") == "ok"
    except Exception:
        return False


def llama_running() -> str:
    return subprocess.run(["pgrep", "-lx", "llama-server"], capture_output=True, text=True).stdout.strip()


def main() -> int:
    t0 = time.time()
    deadline = t0 + TOTAL_LIMIT_S
    # under $HOME like in production: temp dirs are writable in the sandbox anyway and would prove less
    base = Path(tempfile.mkdtemp(prefix=".idle-agent-e2e-", dir=Path.home())).resolve()
    cfg = Config.load()
    # the installed SDK, whatever the data folder of this test
    os.environ.setdefault("IDLE_AGENT_HARNESS_CMD", shlex.join(harness.harness_command(cfg)))
    cfg.data_dir, cfg.work_dir = base / "data_dir", base / "working"
    server = None
    try:
        if llama_running():
            if not healthy(cfg.model.server_url):
                print("E2E RESULT: a llama-server is already running but does not answer on", cfg.model.server_url, "- leaving everything alone.")
                return 2
            print("llama-server already running: using it and not stopping it.")
        else:
            print("starting", " ".join(cfg.model.server_cmd), flush=True)
            server = subprocess.Popen(list(cfg.model.server_cmd), stdin=subprocess.DEVNULL, stderr=subprocess.STDOUT,
                                      stdout=open(base / "server.log", "w"), start_new_session=True)
            while not healthy(cfg.model.server_url):
                if server.poll() is not None or time.time() - t0 > SERVER_WAIT_S:
                    print(f"E2E RESULT: the server did not start within {time.time() - t0:.0f} s "
                          f"(rc={server.poll()}). End of the log:")
                    print((base / "server.log").read_text(errors="replace")[-1500:])
                    return 3
                time.sleep(3)
            print(f"server ready in {time.time() - t0:.0f} s", flush=True)
        folder = base / "sample"
        for name, text in SAMPLE_FILES.items():
            (folder / name).parent.mkdir(parents=True, exist_ok=True)
            (folder / name).write_text(text)
        c = Task("Cleanup of the sample folder", TaskType.CLEANUP,
                 "Report duplicates, temporary files and open TODOs.", folder=str(folder))
        t1 = time.time()
        c = run_task(c, cfg, should_stop=lambda: time.time() > deadline)
        f = HarnessStream()
        task_dir = cfg.data_dir / "journal" / "tasks" / c.id       # everything about a task is in its journal folder
        logs = sorted(task_dir.glob("harness-*.jsonl"))                  # one per attempt
        for log in logs:
            with log.open(errors="replace") as lines:
                for line in lines:
                    f.line(line)
        print(f"\nstate: {c.state.value}\noutcome: {c.outcome}\nresult: {c.result}\nattempts: {c.attempts}"
              f"\npi seconds: {time.time() - t1:.0f}  steps: {f.steps}  tokens in/out: {f.tok_in}/{f.tok_out}"
              f"\nlogs: {', '.join(map(str, logs)) or 'none in ' + str(task_dir)}")
        for w in sorted((cfg.work_dir / c.id).glob("work*/CLEANUP.md")):
            print(f"\n----- {w} -----\n{w.read_text(errors='replace')}\n-----")
        for err in sorted(task_dir.glob("harness-*.err")):
            if err.stat().st_size:
                print(f"harness stderr ({err.name}):", err.read_text(errors="replace")[-800:])
        print("E2E RESULT:", "OK" if c.state.value == "Done" else "FAILED")
        return 0 if c.state.value == "Done" else 1
    finally:
        if server is not None and server.poll() is None:
            os.killpg(server.pid, signal.SIGTERM)
            try:
                server.wait(30)
            except subprocess.TimeoutExpired:
                os.killpg(server.pid, signal.SIGKILL)
                server.wait()
            time.sleep(2)
            print("server stopped; llama-server processes left:", llama_running() or "none")
        print(f"total duration: {time.time() - t0:.0f} s")


if __name__ == "__main__":
    sys.exit(main())
