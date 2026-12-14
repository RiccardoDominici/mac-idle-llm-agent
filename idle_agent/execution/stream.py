"""Live parser of pi's `--mode json` stream: steps, tokens, last text, loop detection.

Tool calls and tokens are read only from the assistant `message_end` events (`turn_end` repeats the
same message and would count twice).

Generation speed while a message is still being written comes from the `message_update` events: pi
forwards one text/tool-call/thinking delta per streamed chunk, about one per token (measured on real
logs: 596 tool-call deltas for a 627-token message)."""
from __future__ import annotations

import collections
import json
import threading
import time

GENERATION_DELTAS = ("text_delta", "toolcall_delta", "thinking_delta")


class PiStream:
    def __init__(self, clock=time.monotonic) -> None:
        self._clock = clock
        self._generation_start: float | None = None     # when the assistant message being generated started
        self._previous_line: float | None = None
        self._recent: collections.deque = collections.deque(maxlen=5)   # (output tokens, seconds) of the last messages
        # deltas of the assistant message being generated; written by the reader thread, read by the poll loop
        self._lock = threading.Lock()
        self._first_delta: float | None = None
        self._deltas: collections.deque = collections.deque(maxlen=100_000)
        self.steps = 0
        self.tok_in = 0
        self.tok_out = 0
        self.last_text = ""
        self.error = ""            # error of the LAST assistant message, "" if it was fine
        self.settled = False       # pi reached agent_settled / agent_end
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
        if t == "message_start" and (e.get("message") or {}).get("role") == "assistant":
            self._generation_start = now
            self._forget_deltas()
        elif t == "message_update":
            if (e.get("assistantMessageEvent") or {}).get("type") in GENERATION_DELTAS:
                with self._lock:
                    if self._first_delta is None:
                        self._first_delta = now
                    self._deltas.append(now)
        elif t == "message_end" and (e.get("message") or {}).get("role") == "assistant":
            # without a message_start (older pi), the time since the previous line is the best we have
            started = self._generation_start if self._generation_start is not None else self._previous_line
            out = int(((e["message"].get("usage") or {}).get("output")) or 0)
            if started is not None and now > started and out > 0:
                self._recent.append((out, now - started))
            self._generation_start = None
            self._forget_deltas()      # tool execution and the next prefill are not generation
        self._previous_line = now
        if t in ("agent_end", "agent_settled"):
            self.settled = True
        elif t == "compaction_end":
            if e.get("result"):
                self.compactions += 1
            elif not e.get("aborted"):
                self.compactions_failed += 1
        elif t == "message_end" and (e.get("message") or {}).get("role") == "assistant":
            self._assistant(e["message"])

    def _assistant(self, m: dict) -> None:
        u = m.get("usage") or {}
        self.tok_in += int(u.get("input") or 0) + int(u.get("cacheRead") or 0)
        self.tok_out += int(u.get("output") or 0)
        ctx = int(u.get("input") or 0) + int(u.get("cacheRead") or 0) + int(u.get("output") or 0)
        if ctx:
            self.context = ctx
        self.error = (str(m.get("errorMessage") or "model error")[:300]
                       if m.get("stopReason") in ("error", "aborted") else "")
        for c in m.get("content") or []:
            if c.get("type") == "toolCall":
                self._call(json.dumps([c.get("name"), c.get("arguments")], sort_keys=True))
            elif c.get("type") == "text" and c.get("text"):
                self.last_text = c["text"][-2000:]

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
