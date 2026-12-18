"""Live reader of the harness's events (idle_agent/runner/openhands_runner.py describes them): steps,
tokens, last text, loop detection.

Generation speed while an answer is still being written comes from the `delta` events, one per streamed
chunk, about one per token."""
from __future__ import annotations

import collections
import json
import threading
import time


class HarnessStream:
    def __init__(self, clock=time.monotonic) -> None:
        self._clock = clock
        self._recent: collections.deque = collections.deque(maxlen=5)   # (output tokens, seconds) of the last messages
        # deltas of the assistant message being generated; written by the reader thread, read by the poll loop
        self._lock = threading.Lock()
        self._first_delta: float | None = None
        self._deltas: collections.deque = collections.deque(maxlen=100_000)
        self.steps = 0
        self.tok_in = 0
        self.tok_out = 0
        self.last_text = ""
        self.error = ""            # why the run failed, "" if it did not
        self.settled = False       # the harness said the model is done
        self.calls: list[str] = []
        self.context = 0           # tokens in the context of the LAST model call
        self.compactions = 0      # automatic compactions that succeeded
        self.compactions_failed = 0
        self._in_a_row = 0
        self._counts: dict[str, int] = {}

    def line(self, raw: bytes | str) -> None:
        if isinstance(raw, bytes):
            raw = raw.decode("utf-8", "replace")
        try:
            e = json.loads(raw)
        except json.JSONDecodeError:
            return
        if not isinstance(e, dict):
            return
        t = e.get("type")
        now = self._clock()
        if t == "delta":
            with self._lock:
                if self._first_delta is None:
                    self._first_delta = now
                self._deltas.append(now)
        elif t == "message":
            self._message(e, now)
        elif t == "tool_start":
            self._forget_deltas()
            self._call(json.dumps([e.get("tool"), e.get("args")], sort_keys=True))
        elif t == "compaction":
            # its tokens count; the size of the conversation is the one of the next answer
            self._count(e.get("usage") or {})
            if e.get("ok"):
                self.compactions += 1
            else:
                self.compactions_failed += 1
        elif t == "error":
            self.error = str(e.get("message") or "unknown error")[:300]
        elif t == "end":
            self.settled = True

    def _count(self, usage: dict) -> tuple[int, int]:
        """(input, output) tokens of one call to the model, added to the totals. `input` includes the cached ones."""
        read, written = int(usage.get("input") or 0), int(usage.get("output") or 0)
        self.tok_in += read
        self.tok_out += written
        return read, written

    def _message(self, e: dict, now: float) -> None:
        read, written = self._count(e.get("usage") or {})
        with self._lock:
            started = self._first_delta
        if started is not None and now > started and written > 0:
            self._recent.append((written, now - started))
        self._forget_deltas()          # tool execution and the next prefill are not generation
        if read + written:
            self.context = read + written
        if e.get("text"):
            self.last_text = e["text"][-2000:]

    def _call(self, key: str) -> None:
        self.steps += 1
        self._in_a_row = self._in_a_row + 1 if self.calls and self.calls[-1] == key else 1
        self.calls.append(key)
        self._counts[key] = self._counts.get(key, 0) + 1

    @property
    def tokens_per_s(self) -> float | None:
        """Output tokens per second of generation over the last few assistant messages, None before the
        first one ends."""
        seconds = sum(s for _, s in self._recent)
        return round(sum(n for n, _ in self._recent) / seconds, 1) if seconds > 0 else None

    def _forget_deltas(self) -> None:
        with self._lock:
            self._first_delta = None
            self._deltas.clear()

    def slow_rate(self, min_tps: float, window_s: float) -> float | None:
        """The deltas per second over the last `window_s`, if the message being generated is coming
        slower than `min_tps`; None when it is fast enough or nothing can be said yet. Meant to be
        polled with the clock (a stalled model sends no line at all). Prefill never counts: nothing is
        measured before the first delta of a message, nor until `window_s` has passed since it, nor
        between messages (tools running)."""
        if min_tps <= 0 or window_s <= 0:
            return None
        now = self._clock()
        with self._lock:
            if self._first_delta is None or now - self._first_delta < window_s:
                return None
            while self._deltas and self._deltas[0] < now - window_s:
                self._deltas.popleft()
            rate = len(self._deltas) / window_s
        return rate if rate < min_tps else None

    def loop(self, in_a_row: int, total: int) -> str:
        """Non-empty description if the LAST call tripped a limit (same name + same arguments)."""
        if not self.calls:
            return ""
        last = self.calls[-1]
        if self._in_a_row >= in_a_row:
            return f"same call {self._in_a_row} times in a row: {last[:160]}"
        if self._counts[last] >= total:
            return f"same call {self._counts[last]} times in total: {last[:160]}"
        return ""
