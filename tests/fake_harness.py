#!/usr/bin/env python3
"""Fake harness for the tests: prints the same events as idle_agent/runner/openhands_runner.py and does
what HARNESS_FAKE says. It reads the same request on stdin and leaves the same session folder.

HARNESS_FAKE: ok | loop | loop_spread | slow | crawl | hang | hang_inside | error | silent
HARNESS_FAKE_WRITE: JSON {relative path: content} written in the current directory (mode ok)
HARNESS_FAKE_PID: file where modes `slow` and `hang` write the pid of the child they start
Mode `hang`: one command (`sleep 300; touch after-the-kill`, in a process group of its own, as the real
  terminal tool starts its shell) never returns by itself; when it has ended the call is reported as
  failed, HARNESS_FAKE_WRITE is written and the run ends well. Mode `hang_inside`: a tool call that
  never returns and has no process of its own.
HARNESS_FAKE_REQUESTS: file where every run appends its request as one JSON line
HARNESS_FAKE_CRAWL: JSON for mode `crawl` (one answer streamed delta by delta, then the end):
  {"deltas": how many, "every_s": seconds between two, "prefill_s": silence before the first one}
HARNESS_FAKE_COMPACT: if set, mode ok also reports one successful compaction
"""
import json
import os
import subprocess
import sys
import time

MODE = os.environ.get("HARNESS_FAKE", "ok")


def emit(event, **fields):
    sys.stdout.write(json.dumps({"type": event, **fields}) + "\n")
    sys.stdout.flush()


def message(text=""):
    emit("delta", kind="text")
    time.sleep(0.01)                                      # "generation" takes a little while
    emit("message", text=text, thinking="", usage={"input": 150, "cached": 50, "output": 20})


def call(name, arguments, n=[0], during=None):
    """`during`: what the tool "does" between its start and its end; returns whether it failed."""
    n[0] += 1
    ident = f"call{n[0]}"
    message()
    emit("tool_start", id=ident, tool=name, args=arguments)
    failed = bool(during()) if during else False
    emit("tool_end", id=ident, tool=name, error=failed, result="ok")


def end(text):
    message(text)
    emit("end")


REQUEST = json.loads(sys.stdin.read())
if os.environ.get("HARNESS_FAKE_REQUESTS"):
    with open(os.environ["HARNESS_FAKE_REQUESTS"], "a") as f:
        f.write(json.dumps(REQUEST) + "\n")
session = os.path.join(REQUEST["sessions_dir"], REQUEST["session"].replace("-", ""))
os.makedirs(session, exist_ok=True)
with open(os.path.join(session, "base_state.json"), "a") as f:
    f.write("{}")

emit("start", session=REQUEST["session"], resumed=False)
print("non-JSON line the parser must ignore", flush=True)


def write_files():
    for name, text in json.loads(os.environ.get("HARNESS_FAKE_WRITE", "{}")).items():
        os.makedirs(os.path.dirname(name) or ".", exist_ok=True)
        with open(name, "w") as f:
            f.write(text)
        call("file_editor", {"path": name, "content": text})


def hanging_command():
    child = subprocess.Popen(["/bin/sh", "-c", "/bin/sleep 300; touch after-the-kill"], start_new_session=True)
    with open(os.environ["HARNESS_FAKE_PID"], "w") as f:
        f.write(str(child.pid))
    return child.wait() != 0


if MODE == "ok":
    write_files()
    if os.environ.get("HARNESS_FAKE_COMPACT"):
        emit("compaction", ok=True, usage={"input": 0, "output": 0})
    end("Done.")
elif MODE == "loop":
    for _ in range(500):
        call("file_editor", {"path": "same.py"})
        time.sleep(0.05)
elif MODE == "loop_spread":
    for i in range(500):
        call("terminal", {"command": "ls"})
        call("file_editor", {"path": f"file{i}.py"})
        time.sleep(0.05)
elif MODE == "slow":
    child = subprocess.Popen(["/bin/sleep", "300"])
    with open(os.environ["HARNESS_FAKE_PID"], "w") as f:
        f.write(str(child.pid))
    call("terminal", {"command": "sleep 300"})
    time.sleep(300)
elif MODE == "hang":
    call("terminal", {"command": "sleep 300; touch after-the-kill"}, during=hanging_command)
    write_files()
    end("Done.")
elif MODE == "hang_inside":
    call("file_editor", {"path": "a-file-that-never-arrives"}, during=lambda: time.sleep(300))
elif MODE == "crawl":
    how = {"deltas": 10 ** 6, "every_s": 0.5, "prefill_s": 0.0, **json.loads(os.environ.get("HARNESS_FAKE_CRAWL", "{}"))}
    time.sleep(how["prefill_s"])                          # the model reads the prompt: no event at all
    for _ in range(how["deltas"]):
        emit("delta", kind="text")
        time.sleep(how["every_s"])
    end("Done.")
elif MODE == "error":
    emit("error", message="InternalServerError: Connection error.: connect ECONNREFUSED 127.0.0.1:8099")
    sys.exit(1)
elif MODE == "silent":
    sys.exit(3)
