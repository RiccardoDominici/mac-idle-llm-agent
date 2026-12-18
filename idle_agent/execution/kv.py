"""KV-cache checkpoints of the model server, so that a resumed task does not re-read its whole
conversation (docs/design.md §5-bis, docs/architecture.md "KV checkpoints").

llama.cpp only: llama-server started with `--slot-save-path DIR` can write the state of a slot to a
file (`POST /slots/0?action=save`) and load it back (`action=restore`). Measured on a 16 GB M1: a
3,932-token slot saved in 3.2 s (303 MB), restored in 0.26 s after a server restart; the resumed
conversation then re-processed 520 prompt tokens instead of 3,890 (5.9 s instead of 32 s).

While the harness works, the slot is saved at most every `model.kv_save_interval_s`, and only when the conversation
has grown by `model.kv_min_new_tokens`, to `<task id>.tmp.bin` and renamed
to `<task id>.bin` only after the server said it is complete. On resume the file is restored before the harness
starts. Everything here is best effort: a failed save or restore is written in the journal and
ignored, the harness then simply re-reads the conversation.

The server defers a save while the slot is generating and runs it when the slot is free (between two
requests of the harness; checked in llama.cpp's server source: `queue_tasks.defer`), so a save request can stay
open for a whole model answer: hence the long timeout and the background thread. `--slot-save-path`
must be an existing directory or llama-server refuses to start; without the flag the endpoints
answer 501.
"""
from __future__ import annotations

import json
import os
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Callable, Iterable

from idle_agent.config import Config
from idle_agent.journal import Journal

SLOT = 0                              # the agent runs one conversation at a time: the server's only slot
FLAG = "--slot-save-path"
LLAMA_SERVER = "llama-server"
SAVE_TIMEOUT_S = 900                  # waits for the answer being generated, then writes gigabytes
RESTORE_TIMEOUT_S = 120
DEFAULT_BYTES_PER_TOKEN = 80_000      # until a save has been measured (78 KB/token: a 35B model, q8_0 KV)
_measured = {"bytes_per_token": None}   # last measured, kept for the life of the process


# ---------------------------------------------------------------------- the server command
def _value(cmd: Iterable, names: tuple[str, ...]) -> str | None:
    """The value of the last `--flag VALUE` or `--flag=VALUE` among `names` in a command line."""
    args, found = [str(a) for a in cmd], None
    for i, a in enumerate(args):
        if a in names and i + 1 < len(args):
            found = args[i + 1]
        elif a.split("=", 1)[0] in names and "=" in a:
            found = a.split("=", 1)[1]
    return found


def is_llama_server(cmd: Iterable) -> bool:
    """Whether the executable of the server command is called llama-server (what "auto" looks at:
    another server would not know --slot-save-path and would refuse to start)."""
    cmd = list(cmd)
    return bool(cmd) and Path(str(cmd[0])).name == LLAMA_SERVER


def parallel_slots(cmd: Iterable) -> int | None:
    """What `-np` / `--parallel` says in the server command, None if absent or not a number."""
    try:
        return int(_value(cmd, ("-np", "--parallel")) or "")
    except ValueError:
        return None


def disabled_reason(cfg: Config) -> str:
    """Why checkpoints are off, "" when they are on."""
    if cfg.model.kv_resume is False:
        return "model.kv_resume is false"
    if cfg.model.kv_resume is not True and not is_llama_server(cfg.model.server_cmd):
        name = Path(str(cfg.model.server_cmd[0])).name if cfg.model.server_cmd else ""
        return (f"model.kv_resume is \"auto\" and the server executable is '{name}', not {LLAMA_SERVER}"
                if name else "no server command is configured")
    slots = parallel_slots(cfg.model.server_cmd)
    if slots is not None and slots > 1:
        return f"the server command has -np {slots}: a checkpoint is one slot, start the server with -np 1"
    return ""


def enabled(cfg: Config) -> bool:
    return not disabled_reason(cfg)


def own_directory(cfg: Config) -> bool:
    """False when the user's server command already names a --slot-save-path (then that folder is used,
    and files in it that are not ours are never touched)."""
    return _value(cfg.model.server_cmd, (FLAG,)) is None


def directory(cfg: Config) -> Path:
    given = _value(cfg.model.server_cmd, (FLAG,))
    return Path(given).expanduser() if given else Path(cfg.data_dir) / "kv"


def server_cmd(cfg: Config) -> list:
    """The command the agent really starts: model.server_cmd, plus `--slot-save-path <data_dir>/kv`
    when checkpoints are on and the command does not set one itself."""
    cmd = list(cfg.model.server_cmd)
    if cmd and enabled(cfg) and own_directory(cfg):
        cmd += [FLAG, str(directory(cfg))]
    return cmd


# ---------------------------------------------------------------------- files
def _safe(task_id: str) -> bool:
    return bool(task_id) and not task_id.startswith(".") and "/" not in task_id and "\\" not in task_id


def checkpoint_file(cfg: Config, task_id: str) -> Path:
    return directory(cfg) / f"{task_id}.bin"


def _tmp_file(cfg: Config, task_id: str) -> Path:
    return directory(cfg) / f"{task_id}.tmp.bin"


def remove(cfg: Config, task_id: str) -> None:
    """Forget the checkpoint of a task (attempt counted, task over). Never raises."""
    if not _safe(task_id):
        return
    for f in (checkpoint_file(cfg, task_id), _tmp_file(cfg, task_id)):
        try:
            f.unlink(missing_ok=True)
        except OSError:
            pass


def _task_of(f: Path) -> str:
    return f.name[:-len(".tmp.bin")] if f.name.endswith(".tmp.bin") else f.name[:-len(".bin")]


def _files(cfg: Config) -> list[Path]:
    try:
        return [f for f in directory(cfg).iterdir() if f.name.endswith(".bin") and f.is_file()]
    except OSError:
        return []


def sweep(cfg: Config, live: Iterable[str], finished: Iterable[str] = ()) -> list[str]:
    """At startup: delete the checkpoints of tasks that are no longer Queued or Running (`live`).
    In the agent's own folder that is every other .bin file; in a folder chosen by the user only the
    files named after a task known to be `finished`. Returns the names removed."""
    live, finished, removed = set(live), set(finished), []
    for f in _files(cfg):
        task = _task_of(f)
        if task in live or not (own_directory(cfg) or task in finished):
            continue
        try:
            f.unlink()
            removed.append(f.name)
        except OSError:
            pass
    return sorted(removed)


def disk_used(cfg: Config, except_task: str = "") -> int:
    """Bytes of checkpoints in the folder, without the files of `except_task`."""
    total = 0
    for f in _files(cfg):
        if _task_of(f) != except_task:
            try:
                total += f.stat().st_size
            except OSError:
                pass
    return total


# ---------------------------------------------------------------------- HTTP
def post(url: str, action: str, filename: str, timeout: float) -> dict:
    """POST /slots/0?action=save|restore. Raises on anything but a 2xx JSON answer."""
    request = urllib.request.Request(
        f"{url.rstrip('/')}/slots/{SLOT}?action={action}", data=json.dumps({"filename": filename}).encode(),
        headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(request, timeout=timeout) as r:
            answer = json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        e.close()                    # the error carries the open response
        raise
    if not isinstance(answer, dict):
        raise ValueError(f"unexpected answer: {answer!r}"[:200])
    return answer


def _error(e: BaseException) -> str:
    return repr(e)[:300]


# ---------------------------------------------------------------------- saving while the harness works
class Checkpointer:
    """Saves the slot of one task every `interval` seconds. `tick()` is called from run_harness's poll loop
    (only while no stop is pending) and never blocks: the save runs in a thread, one at a time."""

    def __init__(self, cfg: Config, task_id: str, journal: Journal, *,
                 saved_tokens: int = 0, clock: Callable[[], float] = time.monotonic,
                 post: Callable[..., dict] = post):
        """`saved_tokens`: size of the checkpoint the task already has (just restored), 0 if none."""
        self.cfg, self.task, self.journal, self._clock, self._post = cfg, task_id, journal, clock, post
        self.interval = float(cfg.model.kv_save_interval_s)
        self.active = enabled(cfg) and _safe(task_id) and self.interval > 0
        self._next = clock() + self.interval          # the first save after one interval, not at the start
        self.min_new_tokens = int(cfg.model.kv_min_new_tokens)
        self._saved_tokens = int(saved_tokens)        # tokens in the last successful checkpoint
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()
        self._closed = False
        self._skip_logged = False

    @property
    def saving(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def tick(self, tokens: int = 0) -> bool:
        """Start a save if one is due. `tokens`: size of the conversation at the last model call (from
        the harness's usage: llama-server's GET /slots has no such count). Returns True when a save was started.

        Due = at least `interval` since the last one, and the conversation has grown by at least
        model.kv_min_new_tokens since the last successful save. A full-context checkpoint is ~5 GB and
        about a minute of writing: not worth it (nor the SSD wear) for tokens the model re-reads in less."""
        if not self.active or self._closed or self.saving or self._clock() < self._next:
            return False
        if tokens < self._saved_tokens:      # the conversation shrank (compaction): the old checkpoint
            self._saved_tokens = 0           # no longer matches it, count from nothing again
        if tokens - self._saved_tokens < self.min_new_tokens:
            return False                     # checked again at the next poll: saved as soon as it has grown
        self._next = self._clock() + self.interval
        if not self._fits(tokens):
            return False
        self._thread = threading.Thread(target=self._save, name=f"kv-save-{self.task}", daemon=True)
        self._thread.start()
        return True

    def _fits(self, tokens: int) -> bool:
        """Whether the folder stays under model.kv_max_disk_mb once this checkpoint is written (it
        replaces the task's previous one). Estimate: tokens x the last measured bytes per token."""
        final = checkpoint_file(self.cfg, self.task)
        estimate = int(tokens * (_measured["bytes_per_token"] or DEFAULT_BYTES_PER_TOKEN))
        try:
            estimate = max(estimate, final.stat().st_size)
        except OSError:
            pass
        others = disk_used(self.cfg, except_task=self.task)
        limit = float(self.cfg.model.kv_max_disk_mb) * 1e6
        if others + estimate <= limit:
            return True
        if not self._skip_logged:        # once per run is enough: it would repeat every interval
            self._skip_logged = True
            self.journal.write("kv_save_skipped", task=self.task, estimate_mb=round(estimate / 1e6),
                               used_mb=round(others / 1e6), limit_mb=self.cfg.model.kv_max_disk_mb)
        return False

    def _save(self) -> None:
        tmp, final = _tmp_file(self.cfg, self.task), checkpoint_file(self.cfg, self.task)
        t0 = time.monotonic()
        try:
            tmp.parent.mkdir(parents=True, exist_ok=True)
            tmp.unlink(missing_ok=True)       # a save that timed out earlier may have left one
            answer = self._post(self.cfg.model.server_url, "save", tmp.name, SAVE_TIMEOUT_S)
            tokens = int(answer.get("n_saved") or 0)
            if tokens <= 0:
                raise ValueError("the server saved 0 tokens (empty slot)")
            size = tmp.stat().st_size
        except Exception as e:       # server busy, stopped or killed, 4xx/5xx, timeout, no file: best effort
            self._discard(tmp)
            if not self._closed:     # after a stop the server is being killed: that failure is expected
                self.journal.write("kv_save_failed", task=self.task, error=_error(e),
                                   seconds=round(time.monotonic() - t0, 1))
            return
        with self._lock:
            if self._closed:         # the harness already ended: the caller may have deleted the checkpoint
                self._discard(tmp)
                return
            try:
                os.replace(tmp, final)       # atomic: the real name is never a half-written file
            except OSError as e:
                self._discard(tmp)
                self.journal.write("kv_save_failed", task=self.task, error=_error(e))
                return
        _measured["bytes_per_token"] = size / tokens
        self._saved_tokens = tokens
        # `seconds`: the whole request, waiting for the slot to be free included; `write_ms`: the save alone
        self.journal.write("kv_saved", task=self.task, tokens=tokens, mb=round(size / 1e6, 1),
                           seconds=round(time.monotonic() - t0, 1),
                           write_ms=round(float((answer.get("timings") or {}).get("save_ms") or 0)))

    @staticmethod
    def _discard(tmp: Path) -> None:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass

    def close(self) -> None:
        """the harness ended: no new save, and a save still in flight is thrown away when it completes
        (it never blocks the caller, who is often stopping everything because the user is back)."""
        with self._lock:
            self._closed = True


# ---------------------------------------------------------------------- restoring before the harness resumes
def restore(cfg: Config, task_id: str, journal: Journal, should_stop: Callable[[], bool] = lambda: False, *,
            stop_interval: float = 2.0, post: Callable[..., dict] = post) -> int:
    """Load the task's checkpoint into the slot, if there is one. The server must be up. Returns the
    tokens restored, 0 if none; a failure is journalled and ignored (the harness re-reads the conversation).
    Gives up waiting, without an error, as soon as `should_stop` says yes."""
    if not enabled(cfg) or not _safe(task_id):
        return 0
    f = checkpoint_file(cfg, task_id)
    if not f.is_file():
        return 0
    result: dict = {}

    def work() -> None:
        try:
            result["answer"] = post(cfg.model.server_url, "restore", f.name, RESTORE_TIMEOUT_S)
        except Exception as e:
            result["error"] = e

    t0 = time.monotonic()
    thread = threading.Thread(target=work, name=f"kv-restore-{task_id}", daemon=True)
    thread.start()
    while thread.is_alive():
        thread.join(stop_interval)
        if thread.is_alive() and should_stop():
            return 0
    seconds = round(time.monotonic() - t0, 2)
    error = result.get("error")
    tokens = 0
    if error is None:
        tokens = int((result.get("answer") or {}).get("n_restored") or 0)
        if tokens <= 0:
            error = ValueError("the server restored 0 tokens")
    if error is not None:
        journal.write("kv_restore_failed", task=task_id, error=_error(error), seconds=seconds)
        if isinstance(error, (urllib.error.HTTPError, ValueError)):
            remove(cfg, task_id)     # the server refused this file: it would refuse it again
        return 0
    journal.write("kv_restored", task=task_id, tokens=tokens, seconds=seconds)
    return tokens
