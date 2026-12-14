"""Fake process tables for the freeze tests. No real process is ever signalled from these."""
from idle_agent.freeze.snapshot import Proc, Snapshot

HOME = "/Users/someone"
START = "Sat Dec 12 01:00:00 2026"


def proc(pid, exe, ppid=1, uid=501, stat="S", rss_kb=1000, start=START):
    return Proc(pid, ppid, uid, stat, rss_kb, start, exe)


def app(name, pid, helpers=0, root="/Applications", **kw):
    """The main process of an app and `helpers` child helpers inside its bundle."""
    base = f"{root}/{name}.app/Contents"
    rows = [proc(pid, f"{base}/MacOS/{name}", **kw)]
    rows += [proc(pid + 1 + i, f"{base}/Frameworks/{name} Helper.app/Contents/MacOS/{name} Helper", ppid=pid, **kw)
             for i in range(helpers)]
    return rows


def snap(procs, foreground=(), background=(), taps=(), busy=(), bundle_ids=None):
    types = {**{p: "Foreground" for p in foreground}, **{p: "UIElement" for p in background}}
    return Snapshot(procs=list(procs), app_types=types, tap_pids=set(taps), busy_pids=set(busy),
                    bundle_ids=bundle_ids or {}, uid=501, home=HOME)


class FakeKill:
    """Records signals and keeps a process table in step: SIGSTOP -> stat T, SIGCONT -> stat S."""

    def __init__(self, procs):
        self.table = {p.pid: p for p in procs}
        self.sent = []

    def __call__(self, pid, sig):
        import dataclasses
        import signal
        if pid not in self.table:
            raise ProcessLookupError(pid)
        self.sent.append((pid, sig))
        if sig == signal.SIGSTOP:
            self.table[pid] = dataclasses.replace(self.table[pid], stat="T")
        elif sig == signal.SIGCONT:
            self.table[pid] = dataclasses.replace(self.table[pid], stat="S")

    def procs(self):
        return list(self.table.values())

    def stopped(self):
        return sorted(p.pid for p in self.table.values() if p.stopped)
