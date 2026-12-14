"""Environment that lets package managers and git work inside the sandbox (type "generic").

The sandbox allows writes only in the working copy and the temp dirs, and hides `~/.config`,
`~/.npmrc` and the like. Left alone, tools then fail or work badly: npm cannot write `~/.npm`,
pip and uv cannot keep a cache, Go and Cargo cannot write their home, git reads the user's global
configuration (which may ask for a signing key the sandbox hides). So every cache and every
per-user configuration is pointed at one hidden folder INSIDE the working copy, TOOLS_DIR: the
sandbox profile stays exactly as it is, and nothing is shared between tasks.

Measured under a generated profile (tests/test_generic_sandbox.py): with these variables
`python3 -m venv` + `pip install`, `npm install` and `git init` + `git commit` succeed; without
them npm fails on `~/.npm`.

HOME is not changed: toolchains installed in the user's home (pyenv, rustup, nvm) find themselves
through it.
"""
from __future__ import annotations

from pathlib import Path

TOOLS_DIR = ".idle-agent-tools"
GITCONFIG = "[user]\n\tname = idle-agent\n\temail = idle-agent@localhost\n[init]\n\tdefaultBranch = main\n"


def variables(work: Path) -> dict[str, str]:
    """The variables alone, without touching the disk."""
    t = Path(work) / TOOLS_DIR
    return {
        # Python
        "PIP_CACHE_DIR": str(t / "pip"),
        "PIP_DISABLE_PIP_VERSION_CHECK": "1",
        "UV_CACHE_DIR": str(t / "uv"),
        # Node
        "npm_config_cache": str(t / "npm"),
        "npm_config_userconfig": str(t / "npmrc"),          # ~/.npmrc is unreadable in the sandbox
        "npm_config_update_notifier": "false",
        # anything that follows the XDG convention (~/.config and ~/.cache are unreadable or read-only)
        "XDG_CACHE_HOME": str(t / "cache"),
        "XDG_CONFIG_HOME": str(t / "config"),
        "XDG_DATA_HOME": str(t / "data"),
        "XDG_STATE_HOME": str(t / "state"),
        # Rust and Go keep downloads and build caches in their home
        "CARGO_HOME": str(t / "cargo"),
        "GOPATH": str(t / "go"),
        "GOCACHE": str(t / "go-build"),
        # git: an identity of its own, no system or user configuration (credential helpers, signing), no prompts
        "GIT_CONFIG_GLOBAL": str(t / "gitconfig"),
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_TERMINAL_PROMPT": "0",
        "HOMEBREW_NO_AUTO_UPDATE": "1",
    }


def prepare(work: Path) -> dict[str, str]:
    """Create TOOLS_DIR (hidden from git by its own .gitignore) with the git identity, and return
    the variables. Call it ONCE, on a workspace the model has not touched yet: afterwards the folder
    is the model's (it could have put a link there), and the agent, which is not sandboxed, must not
    write into it again. On a resume use `variables`, which touches nothing."""
    t = Path(work) / TOOLS_DIR
    t.mkdir()
    (t / ".gitignore").write_text("*\n")
    (t / "gitconfig").write_text(GITCONFIG)
    return variables(work)
