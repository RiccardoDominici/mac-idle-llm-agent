"""Stopping the model server when macOS refuses the signal: a process group whose leader has already
exited answers EPERM to killpg, and that must be an ordinary "it is gone", not a crash."""
import signal
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from idle_agent import leftovers
from idle_agent.server import ModelServer


def _server(data_dir=None) -> ModelServer:
    srv = ModelServer(["/bin/sleep", "30"], "http://127.0.0.1:1", "/dev/null", data_dir=data_dir)
    srv.proc = subprocess.Popen(["/bin/sleep", "30"], start_new_session=True)
    return srv


class TestStopWithoutPermission(unittest.TestCase):
    def test_stop_falls_back_to_the_process_when_the_group_cannot_be_signalled(self):
        with tempfile.TemporaryDirectory() as d:
            srv = _server(Path(d))
            leftovers.record(Path(d), "server", srv.proc.pid, signature="/bin/sleep 30")
            proc = srv.proc
            with mock.patch("idle_agent.server.os.killpg", side_effect=PermissionError(1, "Operation not permitted")):
                srv.stop()                                 # no exception
            self.assertEqual(proc.poll(), -signal.SIGTERM)  # stopped through the process itself
            self.assertIsNone(srv.proc)
            self.assertFalse(srv.running)
            self.assertEqual(leftovers.clean_up(Path(d)), [])     # pid file removed

    def test_the_kill_after_a_timeout_is_guarded_too(self):
        """The real traceback: SIGTERM went through, the wait timed out, and the SIGKILL got EPERM
        inside the handler of the timeout, where the sibling except clause could not catch it."""
        srv = _server()
        proc = srv.proc
        calls = []

        def killpg(pid, sig):
            calls.append(sig)
            if sig == signal.SIGKILL:
                raise PermissionError(1, "Operation not permitted")
        waits = iter([subprocess.TimeoutExpired("llama-server", 8)])
        real_wait = proc.wait

        def wait(timeout=None):
            for exc in waits:
                raise exc
            return real_wait(timeout)
        with mock.patch("idle_agent.server.os.killpg", side_effect=killpg), mock.patch.object(proc, "wait", wait):
            srv.stop()
        self.assertEqual(calls, [signal.SIGTERM, signal.SIGKILL])
        self.assertEqual(proc.poll(), -signal.SIGKILL)
        self.assertIsNone(srv.proc)                        # a later stop() has nothing left to raise on
        srv.stop()

    def test_begin_stop_without_permission(self):
        srv = _server()
        proc = srv.proc
        with mock.patch("idle_agent.server.os.killpg", side_effect=PermissionError(1, "Operation not permitted")):
            srv.begin_stop()
        self.assertEqual(proc.wait(5), -signal.SIGTERM)


if __name__ == "__main__":
    unittest.main()
