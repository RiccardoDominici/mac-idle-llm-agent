import json
import os
import unittest
from pathlib import Path

from idle_agent.execution.stream import PiStream

# optional: a JSONL log of a real pi run, to check the parser against the real thing
REAL = Path(os.environ.get("IDLE_AGENT_REAL_PI_LOG") or "/nonexistent/pi.jsonl")


def msg(name, arguments):
    return json.dumps({"type": "message_end", "message": {
        "role": "assistant", "stopReason": "toolUse", "usage": {"input": 10, "output": 2, "cacheRead": 5},
        "content": [{"type": "toolCall", "id": "x", "name": name, "arguments": arguments}]}})


class TestPiStream(unittest.TestCase):
    def test_counts_steps_and_tokens_without_duplicates(self):
        f = PiStream()
        line = msg("read", {"path": "a"})
        f.line(line)
        f.line(json.dumps({"type": "turn_end", "message": json.loads(line)["message"]}))
        f.line("non json")
        f.line(b'{"type": "agent_settled", "aborted": false}')
        self.assertEqual((f.steps, f.tok_in, f.tok_out, f.settled), (1, 15, 2, True))

    def test_tokens_per_second_rolling_over_the_last_messages(self):
        t = [0.0]
        f = PiStream(clock=lambda: t[0])
        start = json.dumps({"type": "message_start", "message": {"role": "assistant", "content": []}})

        def message(seconds, output):
            f.line(start)
            t[0] += seconds
            f.line(json.dumps({"type": "message_end", "message": {"role": "assistant", "usage": {"output": output}, "content": []}}))
            t[0] += 30                                   # a tool runs: not generation time
        self.assertIsNone(f.tokens_per_s)
        message(10, 100)
        self.assertEqual(f.tokens_per_s, 10.0)
        message(10, 300)
        self.assertEqual(f.tokens_per_s, 20.0)           # (100 + 300) / (10 + 10)
        for _ in range(5):
            message(4, 20)
        self.assertEqual(f.tokens_per_s, 5.0)            # only the last five messages count
        f.line(json.dumps({"type": "message_start", "message": {"role": "user"}}))     # users do not generate
        f.line(json.dumps({"type": "message_end", "message": {"role": "user"}}))
        self.assertEqual(f.tokens_per_s, 5.0)
        # no message_start in the stream: the time since the previous line is used
        t[0] = 0.0
        g = PiStream(clock=lambda: t[0])
        g.line(json.dumps({"type": "turn_start"}))
        t[0] = 2.0
        g.line(json.dumps({"type": "message_end", "message": {"role": "assistant", "usage": {"output": 50}, "content": []}}))
        self.assertEqual(g.tokens_per_s, 25.0)

    def test_slow_generation_is_measured_on_the_deltas_of_the_current_message(self):
        t = [0.0]
        f = PiStream(clock=lambda: t[0])
        start = json.dumps({"type": "message_start", "message": {"role": "assistant", "content": []}})
        end = json.dumps({"type": "message_end", "message": {"role": "assistant", "usage": {"output": 5}, "content": []}})

        def delta(kind="text_delta"):
            f.line(json.dumps({"type": "message_update", "assistantMessageEvent": {"type": kind, "delta": "x"}}))
        f.line(start)
        t[0] = 600                                        # ten minutes of prefill: nothing to measure
        self.assertIsNone(f.slow_rate(1.0, 120))
        f.line(json.dumps({"type": "message_update", "assistantMessageEvent": {"type": "toolcall_start"}}))
        t[0] = 900                                        # toolcall_start/text_start are not generation
        self.assertIsNone(f.slow_rate(1.0, 120))
        for kind in ("text_delta", "toolcall_delta", "thinking_delta") * 20:    # 60 deltas in 60 s: 1 per 1 s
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
        f.line(end)                                       # message over: a tool running for an hour is not slow
        t[0] += 3600
        self.assertIsNone(f.slow_rate(1.0, 120))
        f.line(start)                                     # next message: its prefill does not count either
        t[0] += 3600
        self.assertIsNone(f.slow_rate(1.0, 120))
        for _ in range(130 * 10):                         # 10 per second
            delta()
            t[0] += 0.1
        self.assertIsNone(f.slow_rate(1.0, 120))
        for _ in range(100):                              # then it starts thrashing: one every 2 s
            delta()
            t[0] += 2
        self.assertEqual(f.slow_rate(1.0, 120), 0.5)

    def test_loop_in_a_row(self):
        f = PiStream()
        for i in range(3):
            self.assertEqual(f.loop(3, 5), "")
            f.line(msg("read", {"path": "a"}))
        self.assertIn("in a row", f.loop(3, 5))

    def test_different_arguments_are_not_a_loop(self):
        f = PiStream()
        for i in range(10):
            f.line(msg("read", {"path": f"a{i}"}))
        self.assertEqual(f.loop(3, 5), "")

    def test_loop_total(self):
        f = PiStream()
        for i in range(5):
            f.line(msg("read", {"path": f"other{i}"}))
            self.assertEqual(f.loop(3, 5), "")
            f.line(msg("bash", {"command": "ls"}))
        self.assertIn("in total", f.loop(3, 5))

    def test_error_of_the_last_message(self):
        f = PiStream()
        f.line(json.dumps({"type": "message_end", "message": {"role": "assistant", "content": [],
                                                              "stopReason": "error", "errorMessage": "boom"}}))
        self.assertEqual(f.error, "boom")
        f.line(json.dumps({"type": "message_end", "message": {"role": "assistant", "stopReason": "stop",
                                                              "content": [{"type": "text", "text": "done"}]}}))
        self.assertEqual((f.error, f.last_text), ("", "done"))

    @unittest.skipUnless(REAL.exists(), "real pi log not available")
    def test_real_pi_log(self):
        f = PiStream()
        with REAL.open(errors="replace") as lines:
            for line in lines:
                f.line(line)
        self.assertEqual(f.steps, 3)                 # read, edit, bash
        self.assertEqual(f.tok_out, 25 + 77 + 145 + 134)
        self.assertTrue(f.settled)
        self.assertIn("off-by-one", f.last_text)
        self.assertEqual(f.loop(3, 5), "")


if __name__ == "__main__":
    unittest.main()
