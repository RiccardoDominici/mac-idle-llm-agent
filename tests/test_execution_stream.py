import json
import os
import unittest
from pathlib import Path

from idle_agent.execution.stream import HarnessStream

# optional: a JSONL log of a real harness run, to check the parser against the real thing
REAL = Path(os.environ.get("IDLE_AGENT_REAL_HARNESS_LOG") or "/nonexistent/harness.jsonl")


def line(event, **fields):
    return json.dumps({"type": event, **fields})


def answer(output=2, text=""):
    return line("message", text=text, thinking="", usage={"input": 15, "cached": 5, "output": output})


def tool(name, args):
    return line("tool_start", id="x", tool=name, args=args)


class TestHarnessStream(unittest.TestCase):
    def test_counts_steps_and_tokens(self):
        f = HarnessStream()
        f.line(answer())
        f.line(tool("terminal", {"command": "ls"}))
        f.line(tool("terminal", {"command": "pwd"}))          # two calls in one answer: its tokens count once
        f.line("non json")
        f.line("[1]")
        self.assertFalse(f.settled)
        f.line(b'{"type": "end"}')
        self.assertEqual((f.steps, f.tok_in, f.tok_out, f.context, f.settled), (2, 15, 2, 17, True))

    def test_tokens_per_second_rolling_over_the_last_messages(self):
        t = [0.0]
        f = HarnessStream(clock=lambda: t[0])

        def message(seconds, output):
            t[0] += 600                                  # prefill: not generation time
            f.line(line("delta", kind="thinking"))
            t[0] += seconds
            f.line(answer(output))
            t[0] += 30                                   # a tool runs: not generation time either
        self.assertIsNone(f.tokens_per_s)
        message(10, 100)
        self.assertEqual(f.tokens_per_s, 10.0)
        message(10, 300)
        self.assertEqual(f.tokens_per_s, 20.0)           # (100 + 300) / (10 + 10)
        for _ in range(5):
            message(4, 20)
        self.assertEqual(f.tokens_per_s, 5.0)            # only the last five messages count
        f.line(answer(50))                               # no delta seen: nothing to measure
        self.assertEqual(f.tokens_per_s, 5.0)

    def test_slow_generation_is_measured_on_the_deltas_of_the_current_message(self):
        t = [0.0]
        f = HarnessStream(clock=lambda: t[0])

        def delta(kind="text"):
            f.line(line("delta", kind=kind))
        t[0] = 900                                        # fifteen minutes of prefill: nothing to measure
        self.assertIsNone(f.slow_rate(1.0, 120))
        for kind in ("text", "tool", "thinking") * 20:    # 60 deltas in 60 s: 1 per 1 s
            delta(kind)
            t[0] += 1
        self.assertIsNone(f.slow_rate(2.0, 120))          # the window has not passed since the first delta
        for _ in range(60):
            delta()
            t[0] += 1
        self.assertEqual(f.slow_rate(2.0, 120), 1.0)      # 120 deltas in the last 120 s, wanted 2 per second
        self.assertIsNone(f.slow_rate(1.0, 120))          # exactly at the minimum is fine
        self.assertIsNone(f.slow_rate(0, 120))            # 0 disables the check
        t[0] += 60                                        # now nothing arrives at all: polled with the clock
        self.assertEqual(f.slow_rate(1.0, 120), 0.5)
        t[0] += 600
        self.assertEqual(f.slow_rate(1.0, 120), 0.0)
        f.line(answer())                                  # message over: a tool running for an hour is not slow
        f.line(tool("terminal", {"command": "make"}))
        t[0] += 3600
        self.assertIsNone(f.slow_rate(1.0, 120))
        for _ in range(130 * 10):                         # next message, 10 per second
            delta()
            t[0] += 0.1
        self.assertIsNone(f.slow_rate(1.0, 120))
        for _ in range(100):                              # then it starts thrashing: one every 2 s
            delta()
            t[0] += 2
        self.assertEqual(f.slow_rate(1.0, 120), 0.5)

    def test_loop_in_a_row(self):
        f = HarnessStream()
        for i in range(3):
            self.assertEqual(f.loop(3, 5), "")
            f.line(tool("read", {"path": "a"}))
        self.assertIn("in a row", f.loop(3, 5))

    def test_different_arguments_are_not_a_loop(self):
        f = HarnessStream()
        for i in range(10):
            f.line(tool("read", {"path": f"a{i}"}))
        self.assertEqual(f.loop(3, 5), "")

    def test_loop_total(self):
        f = HarnessStream()
        for i in range(5):
            f.line(tool("read", {"path": f"other{i}"}))
            self.assertEqual(f.loop(3, 5), "")
            f.line(tool("bash", {"command": "ls"}))
        self.assertIn("in total", f.loop(3, 5))

    def test_error_and_last_text(self):
        f = HarnessStream()
        f.line(answer(text="done"))
        f.line(line("error", message="boom"))
        self.assertEqual((f.error, f.last_text, f.settled), ("boom", "done", False))

    @unittest.skipUnless(REAL.exists(), "real harness log not available")
    def test_real_log(self):
        """A run that ended well, e.g. a log left by tests/manual_e2e.py."""
        f = HarnessStream()
        with REAL.open(errors="replace") as lines:
            for x in lines:
                f.line(x)
        self.assertGreater(f.steps, 0)
        self.assertGreater(f.tok_out, 0)
        self.assertGreater(f.tokens_per_s, 0)
        self.assertEqual((f.settled, f.error), (True, ""))


if __name__ == "__main__":
    unittest.main()
