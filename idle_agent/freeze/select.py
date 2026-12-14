"""Which apps would be frozen, and why the others are not. Pure: a Snapshot and rules in, a Plan out.

Only GUI app bundles of the user under /Applications, ~/Applications and /System/Applications are
candidates, each as a whole (the main process, its helpers, its XPC services). Every doubt keeps
the app running."""
from __future__ import annotations

import dataclasses

from idle_agent.freeze.never import Rule
from idle_agent.freeze.snapshot import Proc, Snapshot


def roots(home: str) -> tuple[str, ...]:
    return ("/Applications", f"{home.rstrip('/')}/Applications", "/System/Applications")


def bundle_of(exe: str, app_roots: tuple[str, ...]) -> str | None:
    """The outermost .app folder under one of the roots that holds `exe`, None if there is none."""
    for root in app_roots:
        if not exe.startswith(root + "/"):
            continue
        parts = exe[len(root) + 1:].split("/")
        for i, part in enumerate(parts[:-1]):
            if part.endswith(".app"):
                return "/".join([root, *parts[:i + 1]])
    return None


def _extension(exe: str, bundle: str) -> bool:
    """App extensions (widgets, share and intent extensions) serve the system, not their app."""
    return ".appex/" in exe[len(bundle):]


def _helper(exe: str) -> bool:
    return ".app/" in exe or exe.startswith(("/System/", "/usr/libexec/", "/Library/Apple/"))


@dataclasses.dataclass
class App:
    name: str
    bundle: str
    bundle_id: str
    procs: list[Proc]            # in the order they would be stopped: parents first
    reason: str = ""             # empty = would be frozen
    source: str = ""             # of an app left running: the never-freeze list that spares it
                                 # ("builtin" | "config" | "app list"), or "rule" for every other reason
    spared: list[Proc] = dataclasses.field(default_factory=list)   # helpers of a protected program, left running

    @property
    def rss_kb(self) -> int:
        return sum(p.rss_kb for p in self.procs)


@dataclasses.dataclass
class Plan:
    freeze: list[App] = dataclasses.field(default_factory=list)
    excluded: list[App] = dataclasses.field(default_factory=list)
    blocked: str = ""            # non-empty: nothing may be frozen at all, and why

    @property
    def procs(self) -> list[tuple[App, Proc]]:
        seen: set[int] = set()        # a helper that sits in another app's bundle belongs to two groups
        return [(a, p) for a in self.freeze for p in a.procs if not (p.pid in seen or seen.add(p.pid))]


def _matches(patterns, names: set[str]) -> bool:
    return Rule("config", "", tuple(str(p) for p in patterns or [])).matches(names, set())


def plan(snap: Snapshot, rules: list[Rule], also=()) -> Plan:
    """`also`: patterns of menu bar / background apps to freeze although they have no Dock icon."""
    out = Plan()
    if snap.app_types is None:
        out.blocked = "the list of running apps cannot be read (lsappinfo)"
    elif snap.tap_pids is None:
        out.blocked = "the event taps cannot be read (CoreGraphics)"
    elif snap.busy_pids is None:
        out.blocked = "the power assertions cannot be read (pmset)"

    app_roots = roots(snap.home)
    children: dict[int, list[Proc]] = {}
    for p in snap.procs:
        children.setdefault(p.ppid, []).append(p)
    groups: dict[str, list[Proc]] = {}
    for p in snap.procs:
        b = bundle_of(p.exe, app_roots)
        if b and not _extension(p.exe, b):
            groups.setdefault(b, []).append(p)

    for bundle in sorted(groups, key=lambda b: b.rsplit("/", 1)[-1].lower()):
        members = groups[bundle]
        member_pids = {p.pid for p in members}
        tops = sorted((p for p in members if p.ppid not in member_pids), key=lambda p: p.pid)
        ordered, seen, queue = [], set(), list(tops)
        while queue:                                   # parents before children
            p = queue.pop(0)
            if p.pid in seen:
                continue
            seen.add(p.pid)
            ordered.append(p)
            queue.extend(sorted(children.get(p.pid, []), key=lambda c: c.pid))
        # A descendant outside the bundle is either a helper (it lives in the system or in another
        # app's bundle: a browser's native messaging hosts) or a job the app hosts (a shell, node…).
        # A helper that belongs to a protected program keeps running, with whatever it started; it
        # does not protect the app that runs it. Any other helper is frozen with the app.
        own_bundle = lambda p: bundle_of(p.exe, app_roots) == bundle
        outside = [p for p in ordered if not own_bundle(p) and not _helper(p.exe)]
        spared, spared_by = [], None
        for p in ordered:
            if own_bundle(p) or p in spared or not _helper(p.exe):
                continue
            other = bundle_of(p.exe, app_roots) or ""
            other_names = {p.name, other.rsplit("/", 1)[-1][:-len(".app")] if other else "", snap.bundle_ids.get(other, "")}
            hit = next((r for r in rules if r.match(other_names, {p.exe}, snap.bundle_ids.get(other, ""), other)), None)
            if hit is not None:
                spared_by = spared_by or hit
                tree, queue = [], [p]
                while queue:
                    q = queue.pop(0)
                    tree.append(q)
                    queue.extend(children.get(q.pid, []))
                spared += [q for q in tree if q not in spared]
        spared_pids = {p.pid for p in spared}
        ordered = [p for p in ordered if p.pid not in spared_pids]
        outside = [p for p in outside if p.pid not in spared_pids]
        app = App(bundle.rsplit("/", 1)[-1][:-len(".app")], bundle, snap.bundle_ids.get(bundle, ""), ordered, spared=spared)
        own = [p for p in ordered if own_bundle(p)]
        names = {app.name, app.bundle_id, *(p.name for p in own)}
        paths = {bundle + "/", *(p.exe for p in own)}
        pids = {p.pid for p in ordered}
        rule, matched = next(((r, m) for r in rules for m in [r.match(names, paths, app.bundle_id, bundle)] if m),
                             (None, ""))
        types = {snap.app_types[p.pid] for p in members if p.pid in (snap.app_types or {})}
        foreign = [p for p in tops if p.ppid != 1]

        if rule is not None:
            app.reason = f"never-freeze list ({rule})" + ("" if matched in (app.name, bundle + "/") else f", matched {matched}")
        elif out.blocked:
            app.reason = out.blocked
        elif any(p.uid != snap.uid for p in ordered):
            app.reason = "not owned by the user"
        elif not types:
            app.reason = "not registered as a GUI app"
        elif "Foreground" not in types and not _matches(also, names):
            app.reason = "menu bar or background app (no Dock icon); name it in freeze_also to freeze it"
        elif foreign:
            app.reason = f"not started by launchd (parent pid {foreign[0].ppid})"
        elif outside:
            app.reason = "runs other programs: " + ", ".join(sorted({p.name for p in outside})[:4])
        elif pids & snap.tap_pids:
            app.reason = "owns an active event tap: stopped, it would hold up keyboard and mouse"
        elif pids & snap.busy_pids:
            app.reason = "holds a power assertion (audio, a call, a download…): it is doing something"
        elif any(p.stopped for p in ordered):
            app.reason = "already stopped by something else"
        if app.reason:
            app.source = rule.source if rule is not None else "rule"
        (out.excluded if app.reason else out.freeze).append(app)
    return out
