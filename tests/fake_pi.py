#!/usr/bin/env python3
"""Fake pi for the tests: prints the same JSONL events as `pi --mode json` (shapes copied from a
real run) and does what PI_FAKE says. It ignores its arguments (the real pi flags).

PI_FAKE: ok | loop | loop_spread | slow | crawl | error | silent
PI_FAKE_WRITE: JSON {relative path: content} written in the current directory (mode ok)
PI_FAKE_PID: file where mode `slow` writes the pid of the child it leaves running
PI_FAKE_ARGV: file where every run appends its argv as one JSON line
PI_FAKE_CRAWL: JSON for mode `crawl` (one assistant message streamed delta by delta, then the end):
  {"deltas": how many, "every_s": seconds between two, "prefill_s": silence before the first one}
PI_FAKE_COMPACT: if set, mode ok also reports one successful automatic compaction
With --session-dir and --session-id it creates/extends the session file like pi does.
"""
import json
import os
import subprocess
import sys
import time

MODE = os.environ.get("PI_FAKE", "ok")


def emit(e):
    sys.stdout.write(json.dumps(e) + "\n")
    sys.stdout.flush()


def assistant(content, stop="toolUse", **extra):
    return {"role": "assistant", "content": content, "api": "openai-completions", "provider": "local",
            "model": "local-model", "usage": {"input": 100, "output": 20, "cacheRead": 50, "cacheWrite": 0,
                                        "reasoning": 0, "totalTokens": 170},
            "stopReason": stop, "timestamp": int(time.time() * 1000), **extra}


def call(name, arguments, n=[0]):
    n[0] += 1
    ident = f"call{n[0]}"
    m = assistant([{"type": "toolCall", "id": ident, "name": name, "arguments": arguments}])
    emit({"type": "turn_start"})
    emit({"type": "message_start", "message": assistant([], "pending")})
    time.sleep(0.01)                                      # "generation" takes a little while
    emit({"type": "message_end", "message": m})
    emit({"type": "tool_execution_start", "toolCallId": ident, "toolName": name, "args": arguments})
    emit({"type": "tool_execution_end", "toolCallId": ident, "toolName": name,
            "result": {"content": [{"type": "text", "text": "ok"}]}, "isError": False, "durationMs": 1})
    emit({"type": "turn_end", "message": m, "toolResults": []})     # same message again, as pi does


def end(text):
    m = assistant([{"type": "text", "text": text}], "stop")
    emit({"type": "turn_start"})
    emit({"type": "message_end", "message": m})
    emit({"type": "turn_end", "message": m, "toolResults": []})
    emit({"type": "agent_end", "messages": []})
    emit({"type": "agent_settled", "aborted": False})


if os.environ.get("PI_FAKE_ARGV"):
    with open(os.environ["PI_FAKE_ARGV"], "a") as f:
        f.write(json.dumps(sys.argv[1:]) + "\n")
if "--session-dir" in sys.argv and "--session-id" in sys.argv:
    folder = sys.argv[sys.argv.index("--session-dir") + 1]
    ident = sys.argv[sys.argv.index("--session-id") + 1]
    existing = [n for n in os.listdir(folder) if n.endswith(f"_{ident}.jsonl")]
    with open(os.path.join(folder, existing[0] if existing else f"2026-01-01_{ident}.jsonl"), "a") as f:
        f.write(json.dumps({"type": "message", "message": {"role": "user", "content": sys.argv[-1]}}) + "\n")

emit({"type": "session", "version": 3, "id": "fake", "cwd": os.getcwd()})
emit({"type": "agent_start"})
print("non-JSON line the parser must ignore", flush=True)

if MODE == "ok":
    for name, text in json.loads(os.environ.get("PI_FAKE_WRITE", "{}")).items():
        os.makedirs(os.path.dirname(name) or ".", exist_ok=True)
        with open(name, "w") as f:
            f.write(text)
        call("write", {"path": name, "content": text})
    if os.environ.get("PI_FAKE_COMPACT"):
        emit({"type": "compaction_start", "reason": "threshold"})
        emit({"type": "compaction_end", "reason": "threshold", "result": {"summary": "..."},
                "aborted": False, "willRetry": False})
    end("Done.")
elif MODE == "loop":
    for _ in range(500):
        call("read", {"path": "same.py"})
        time.sleep(0.05)
elif MODE == "loop_spread":
    for i in range(500):
        call("bash", {"command": "ls"})
        call("read", {"path": f"file{i}.py"})
        time.sleep(0.05)
elif MODE == "slow":
    child = subprocess.Popen(["/bin/sleep", "300"])
    with open(os.environ["PI_FAKE_PID"], "w") as f:
        f.write(str(child.pid))
    call("bash", {"command": "sleep 300"})
    time.sleep(300)
elif MODE == "crawl":
    how = {"deltas": 10 ** 6, "every_s": 0.5, "prefill_s": 0.0, **json.loads(os.environ.get("PI_FAKE_CRAWL", "{}"))}
    emit({"type": "turn_start"})
    emit({"type": "message_start", "message": assistant([], "pending")})
    time.sleep(how["prefill_s"])                          # the model reads the prompt: no event at all
    emit({"type": "message_update", "assistantMessageEvent": {"type": "text_start", "contentIndex": 0}})
    for _ in range(how["deltas"]):
        emit({"type": "message_update",
              "assistantMessageEvent": {"type": "text_delta", "contentIndex": 0, "delta": "x"}})
        time.sleep(how["every_s"])
    end("Done.")
elif MODE == "error":
    m = assistant([], "error", errorMessage="Connection error.: connect ECONNREFUSED 127.0.0.1:8099")
    emit({"type": "message_end", "message": m})
    emit({"type": "agent_end", "messages": []})
    emit({"type": "agent_settled", "aborted": False})
elif MODE == "silent":
    sys.exit(3)
