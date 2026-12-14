"""Lifecycle of the local model server (any command that serves GET /health and /v1 on the configured URL,
e.g. llama.cpp's llama-server) and the keep-awake assertion."""
from __future__ import annotations

import os
import signal
import subprocess
import time
import urllib.request
from pathlib import Path

from idle_agent import leftovers


class ModelServer:
    def __init__(self, cmd: tuple | list, url: str, log_path: Path, startup_max_s: float = 900,
                 data_dir: Path | None = None):
        self.cmd, self.url, self.log_path, self.startup_max_s = list(cmd), url, Path(log_path), startup_max_s
        self.data_dir = data_dir          # where the pid file goes, so a crashed agent's server can be found
        self.proc: subprocess.Popen | None = None
        self._caffeinate: subprocess.Popen | None = None

    @property
    def running(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def healthy(self) -> bool:
        try:
            with urllib.request.urlopen(self.url + "/health", timeout=5) as r:
                return r.status == 200
        except Exception:
            return False

    def start(self, should_stop=lambda: False) -> bool:
        """Start the server and wait for /health. Returns False if it dies, times out or we must stop,
        and at once when no server command is configured."""
        if not self.cmd:
            return False
        if self.running and self.healthy():
            return True
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        self._log = open(self.log_path, "ab")
        self.proc = subprocess.Popen(self.cmd, stdout=self._log, stderr=subprocess.STDOUT, start_new_session=True)
        if self.data_dir is not None:
            leftovers.record(self.data_dir, "server", self.proc.pid, signature=" ".join(map(str, self.cmd)))
        # keep the Mac awake only while our server lives (idle sleep; display may still sleep)
        self._caffeinate = subprocess.Popen(["caffeinate", "-i", "-w", str(self.proc.pid)])
        t0 = time.time()
        while time.time() - t0 < self.startup_max_s:
            if not self.running or should_stop():
                self.stop()
                return False
            if self.healthy():
                return True
            time.sleep(2)
        self.stop()
        return False

    def _signal_group(self, sig: int) -> None:
        """Signal the server's whole process group; never raises. macOS answers EPERM, not ESRCH, when
        the group leader has already exited and is only waiting to be reaped (seen on a real night:
        the uncaught PermissionError took the agent down with the user's apps still frozen). In that
        case the signal goes to the process itself, which is all that is left to signal."""
        try:
            os.killpg(self.proc.pid, sig)
        except ProcessLookupError:
            pass
        except PermissionError:
            try:
                self.proc.send_signal(sig)       # does nothing if the process has been reaped
            except (ProcessLookupError, PermissionError):
                pass

    def begin_stop(self) -> None:
        """Send SIGTERM to the server's process group without waiting (stop() then waits)."""
        if self.proc is not None and self.proc.poll() is None:
            self._signal_group(signal.SIGTERM)

    def stop(self) -> None:
        """Stop the whole process group (llama-server frees its memory only when it exits)."""
        gone = True
        try:
            if self.proc is not None and self.proc.poll() is None:
                self._signal_group(signal.SIGTERM)
                try:
                    self.proc.wait(8)          # llama-server exits in ~1 s; don't keep the user waiting
                except subprocess.TimeoutExpired:
                    self._signal_group(signal.SIGKILL)
                    try:
                        self.proc.wait(10)
                    except subprocess.TimeoutExpired:
                        gone = False           # keep its pid file: the next start-up cleans it up
        finally:
            if self._caffeinate is not None and self._caffeinate.poll() is None:
                self._caffeinate.terminate()
            if gone and self.data_dir is not None:
                leftovers.remove(self.data_dir, "server")
            self.proc = None
