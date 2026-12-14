"""sandbox-exec profile for one task (docs/design.md §5).

Writes: only the working copy, temp dirs, /dev and the directories given by the caller.
Reads: everything except the secrets below (and any `.env` file, by regex). Network: allowed.
"""
from __future__ import annotations

import re
import subprocess
from pathlib import Path
from typing import Iterable, Sequence

from idle_agent.execution.processes import clean_env, kill_group

TEMPLATE = Path(__file__).resolve().parents[2] / "sandbox" / "pi.sb.tmpl"
SANDBOX_EXEC = "/usr/bin/sandbox-exec"


def secret_paths(home: Path | None = None) -> list[Path]:
    h = home or Path.home()
    # credentials, shell startup files (often export tokens), tool configs with tokens, browser and app
    # data (cookies, mail, messages), Claude Code config. Verified by tests/test_sandbox_boundaries.py.
    return [h / ".ssh", h / ".aws", h / ".gnupg", h / ".config", h / "Library/Keychains",
            h / ".pi/agent/auth.json", h / ".netrc", h / ".git-credentials", h / ".npmrc", h / ".pypirc",
            h / ".docker", h / ".kube", h / ".claude.json", h / ".claude", h / ".zshrc", h / ".zprofile",
            h / ".zshenv", h / ".bashrc", h / ".bash_profile", h / ".profile", h / ".zsh_history",
            h / ".bash_history", h / "Library/Application Support", h / "Library/Cookies",
            h / "Library/Mail", h / "Library/Messages", h / "Library/Containers",
            h / "Library/Group Containers", h / "Library/Safari"]


def _entries(paths: Iterable[Path]) -> str:
    """One `(subpath …)` line per path, both as given and resolved (/var → /private/var, symlinks).
    `subpath` also matches the path itself, so it works for single files too."""
    seen: list[str] = []
    for p in paths:
        p = Path(p).expanduser()
        for s in (str(p.absolute()), str(p.resolve())):
            if '"' in s or "\\" in s or "\n" in s:
                raise ValueError(f"path not allowed in the sandbox profile: {s!r}")
            if s not in seen:
                seen.append(s)
    return "\n".join(f'  (subpath "{s}")' for s in seen)


DEFAULT_MODEL_PORT = 8099


def profile_text(writable: Sequence[Path], extra_denied: Sequence[Path] = (),
                 home: Path | None = None, model_port: int = DEFAULT_MODEL_PORT) -> str:
    """`model_port` is the only localhost port the sandboxed process may connect to."""
    port = int(model_port)
    if not 0 < port < 65536:
        raise ValueError(f"invalid model port for the sandbox profile: {model_port!r}")
    t = TEMPLATE.read_text()
    return (t.replace("@@WRITABLE@@", _entries(writable))
             .replace("@@SECRETS@@", _entries([*secret_paths(home), *extra_denied]))
             .replace("@@MODEL_PORT@@", str(port)))


def write_profile(dest: Path, writable: Sequence[Path], extra_denied: Sequence[Path] = (),
                  home: Path | None = None, model_port: int = DEFAULT_MODEL_PORT) -> Path:
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(profile_text(writable, extra_denied, home, model_port))
    return dest


_WRITE_RULE = "(allow file-write*"
_SUBPATH = re.compile(r'^\s+\(subpath "([^"]+)"\)+\s*$')


def writable_roots(profile: Path | None) -> list[Path] | None:
    """The folders a written profile lets the sandboxed process write, read back from the profile
    itself. None when that cannot be told for sure: no profile, more than one write rule, or a
    write rule with anything but `subpath` lines (whoever asks must then assume the worst)."""
    try:
        lines = Path(profile).read_text().splitlines()
    except (OSError, TypeError):
        return None
    if sum(_WRITE_RULE in line for line in lines) != 1:
        return None
    roots: list[Path] = []
    for line in lines[next(i for i, line in enumerate(lines) if _WRITE_RULE in line) + 1:]:
        if not line[:1].isspace():
            break
        m = _SUBPATH.match(line)
        if not m:
            return None
        roots.append(Path(m.group(1)))
    return roots or None


def can_write(profile: Path | None, path: Path) -> bool:
    """Whether a process under this profile could write `path` or something inside it. True when
    unsure. Used by checks that must tell a change the model made from one it cannot have made."""
    roots = writable_roots(profile)
    if roots is None:
        return True
    target = Path(path).resolve()
    for root in roots:
        root = root.resolve()
        if target == root or root in target.parents or target in root.parents:
            return True
    return False


def command(profile: Path, cmd: Sequence[str]) -> list[str]:
    return [SANDBOX_EXEC, "-f", str(profile), *cmd]


def run(profile: Path, cmd: Sequence[str], cwd: Path, timeout: float = 300,
           env_extra: dict | None = None) -> tuple[int | None, str, bool]:
    """Run a short command inside the sandbox with the clean environment.
    Returns (exit code, stdout+stderr, timed_out). On timeout the whole process group is killed."""
    p = subprocess.Popen(command(profile, cmd), cwd=str(cwd), env=clean_env(env_extra),
                         stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                         text=True, errors="replace", start_new_session=True)
    try:
        out, _ = p.communicate(timeout=timeout)
        return p.returncode, out, False
    except subprocess.TimeoutExpired:
        kill_group(p, grace=2)
        out, _ = p.communicate()
        return None, out, True
