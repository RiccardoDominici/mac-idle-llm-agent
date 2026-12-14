"""The time limit of one tool call: the watch (made-up clock, made-up kill) and the choice of the
processes to kill (made-up process table, recorded signals). No real process is signalled here; the
real kill is tested in tests/test_execution_pi.py on a command the fake pi starts itself."""
import json
import signal
import unittest

from idle_agent.execution import processes
from idle_agent.execution.toolwatch import COMMAND_MAX, ToolWatch, describe


def start(ident, name="bash", **args):
    return json.dumps({"type": "tool_execution_start", "toolCallId": ident, "toolName": name, "args": args})


def end(ident, name="bash"):
    return json.dumps({"type": "tool_execution_end", "toolCallId": ident, "toolName": name, "isError": False})


class TestToolWatch(unittest.TestCase):
    def setUp(self):
        self.now = [0.0]
        self.events, self.killed = [], []

    def watch(self, limit_s=60, there=3, **kw):
        def kill(pid):
            self.killed.append(pid)
            return there
        return ToolWatch(limit_s, lambda name, **f: self.events.append((name, f)),
                         clock=lambda: self.now[0], kill=kill, **kw)

    def test_every_started_call_is_reported(self):
        w = self.watch()
        w.line(start("a", command="ls -la"))
        w.line(b'{"type": "message_update", "assistantMessageEvent": {"type": "text_delta"}}')
        w.line("not JSON, with \"tool_execution_ in it")
        w.line(start("b", "read", path="x.md").encode())
        self.assertEqual(self.events, [("tool_call", {"tool": "bash", "command": "ls -la"}),
                                       ("tool_call", {"tool": "read", "command": '{"path": "x.md"}'})])
        self.assertEqual(len(w.running()), 2)
        w.line(end("a"))
        self.assertEqual([c.name for c in w.running()], ["read"])

    def test_a_call_within_the_limit_or_ended_in_time_is_left_alone(self):
        w = self.watch()
        w.line(start("a", command="make"))
        self.now[0] = 59
        self.assertEqual(w.poll(100), "")
        w.line(end("a"))
        self.now[0] = 5000
        self.assertEqual(w.poll(100), "")
        self.assertEqual(self.killed, [])

    def test_a_call_over_the_limit_is_killed_once_and_reported(self):
        w = self.watch()
        w.line(start("a", command="find ~ -name x"))
        self.now[0] = 61
        self.assertEqual(w.poll(100), "")
        self.now[0] = 70
        self.assertEqual(w.poll(100), "")
        self.assertEqual(self.killed, [100])                      # the pid of pi is all the kill is told
        self.assertEqual(self.events[1], ("tool_call_timeout", {"tool": "bash", "command": "find ~ -name x",
                                                                "seconds": 61, "limit_s": 60, "killed": 3}))
        self.assertEqual(len(self.events), 2)
        w.line(end("a"))                                          # pi reported the failed command
        self.now[0] = 9999
        self.assertEqual(w.poll(100), "")

    def test_a_call_that_survives_the_kill_ends_the_run(self):
        w = self.watch(there=0, give_up_s=30)
        w.line(start("a", "read", path="cloud/file"))
        self.now[0] = 61
        self.assertEqual(w.poll(100), "")
        self.now[0] = 91
        self.assertEqual(w.poll(100), "")
        self.now[0] = 92
        detail = w.poll(100)
        self.assertIn("the read call", detail)
        self.assertIn("92 s", detail)
        self.assertEqual(self.killed, [100])

    def test_no_limit(self):
        w = self.watch(limit_s=0)
        w.line(start("a", command="sleep 99999"))
        self.now[0] = 10 ** 6
        self.assertEqual(w.poll(100), "")
        self.assertEqual((self.killed, len(self.events)), ([], 1))    # still reported when it started

    def test_a_journal_that_fails_does_not_stop_the_watch(self):
        def broken(name, **f):
            raise OSError("disk full")
        w = ToolWatch(60, broken, clock=lambda: self.now[0], kill=lambda pid: 1)
        w.line(start("a", command="ls"))
        self.now[0] = 100
        self.assertEqual(w.poll(1), "")

    def test_the_command_is_shortened_to_one_line(self):
        self.assertEqual(describe({"command": "a  &&\n  b"}), "a && b")
        long = describe({"command": "x" * 1000})
        self.assertEqual((len(long), long[-1]), (COMMAND_MAX, "…"))
        self.assertEqual(describe(None), "null")


#  pid ppid pgid: 10 = the agent, 100 = what the agent started (leader of its group), 110 = pi itself
#  behind a launcher, or a helper of pi; 200 = a shell command of the model; 50 = the model server
TABLE = """
   10     1    10
   50    10    50
  100    10   100
  110   100   100
  200   100   200
  201   200   200
  202   201   202
  300     1   200
  400     1   400
garbage line
"""


class TestToolProcesses(unittest.TestCase):
    def test_only_what_descends_from_pi(self):
        groups, pids = processes.tool_processes(100, TABLE)
        self.assertEqual(sorted(pids), [200, 201, 202])           # 110 is in pi's own group: it may be pi
        self.assertEqual(groups, [200, 202])                      # 300 left its parent but not group 200

    def test_nothing_running(self):
        self.assertEqual(processes.tool_processes(50, TABLE), ([], []))
        self.assertEqual(processes.tool_processes(999, TABLE), ([], []))

    def test_kill_stops_first_and_never_signals_pi_or_strangers(self):
        sent = []
        n = processes.kill_tools(100, kill=lambda pid, sig: sent.append(("pid", pid, sig)),
                                 killpg=lambda pg, sig: sent.append(("group", pg, sig)),
                                 read=lambda pid: processes.tool_processes(pid, TABLE))
        self.assertEqual(n, 3)
        self.assertEqual({target for _, target, _ in sent}, {200, 201, 202})
        self.assertNotIn(("group", 100, signal.SIGKILL), sent)
        signals = [sig for _, _, sig in sent]
        half = len(signals) // 2
        self.assertEqual(set(signals[:half]), {signal.SIGSTOP})
        self.assertEqual(set(signals[half:]), {signal.SIGKILL})

    def test_processes_that_are_gone_are_not_an_error(self):
        def gone(*_):
            raise ProcessLookupError
        self.assertEqual(processes.kill_tools(100, kill=gone, killpg=gone,
                                              read=lambda pid: ([200], [200, 201])), 2)


if __name__ == "__main__":
    unittest.main()
